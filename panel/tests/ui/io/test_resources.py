import pathlib

import param
import pytest

from bokeh.embed.bundle import URL

try:
    from playwright.sync_api import expect

    pytestmark = pytest.mark.ui
except ImportError:
    pytestmark = pytest.mark.skip("playwright not available")

from panel.config import panel_extension as extension
from panel.io.notebook import _autoload_js
from panel.io.resources import Bundle
from panel.layout import FloatPanel, GridStack
from panel.pane import Markdown, Vizzu
from panel.tests.util import _STYLESHEETS_SETTLED, serve_component, wait_until
from panel.theme import DefaultTheme, Design, Inherit


class RelativeTheme(DefaultTheme):

    css = param.Filename(default=pathlib.Path(__file__).parent / 'assets' / 'theme.css')


class RelativeThemeDesign(Design):

    modifiers = {
        Markdown: {
            'stylesheets': [Inherit]
        }
    }

    _themes = {'default': RelativeTheme}


class RelativeDesign(Design):

    modifiers = {
        Markdown: {
            'stylesheets': [Inherit, 'assets/design.css']
        }
    }


def _failed_requests(page):
    failed = []
    page.on('response', lambda r: failed.append((r.status, r.url)) if r.status >= 400 else None)
    page.on('requestfailed', lambda r: failed.append(('failed', r.url)))
    return failed


@pytest.mark.parametrize('path', ['/', '/foo/bar'])
def test_bundle_preloads_requested_once(page, path):
    def app():
        extension('gridstack', 'floatpanel', 'vizzu')
        grid = GridStack(width=500, height=300, ncols=1, nrows=1)
        grid[0, 0] = Vizzu({'x': ['A', 'B'], 'y': [1, 2]}, config={'x': 'x', 'y': 'y'})
        return FloatPanel(grid, width=550, height=400)

    # Routing disables the HTTP cache shared by FloatPanel's global and shadow stylesheets.
    page.context.unroute_all()
    requests = []
    page.on('request', lambda r: requests.append(r.url) if '.bundle.' in r.url or '.wasm' in r.url else None)
    serve_component(page, {path: app}, suffix=path)
    expect(page.locator('.grid-stack canvas')).to_be_visible()
    links = page.locator('head link[rel=preload]').evaluate_all('links => links.map(link => link.href)')
    assert len(links) == 6
    assert sorted(requests) == sorted(links)


def test_serve_page_on_nested_route(page):
    md = Markdown("Initial")

    msgs, _ = serve_component(page, {"/foo/bar": md})

    expect(page.locator(".markdown").locator("div")).to_have_text("Initial\n")

    md.object = "Updated"

    expect(page.locator(".markdown").locator("div")).to_have_text("Updated\n")

    assert [msg for msg in msgs if msg.type == "error"] == []


@pytest.mark.parametrize('design,filename', [
    (RelativeDesign, 'design.css'), (RelativeThemeDesign, 'theme.css')
], ids=['modifiers', 'theme'])
def test_design_stylesheets_resolve_against_each_route_depth(page, design, filename):
    def app():
        return Markdown("Styled", design=design)

    failed = _failed_requests(page)
    requested = []
    page.on('request', lambda r: requested.append(r.url) if filename in r.url else None)

    # The root page resolves the Design stylesheets first, the nested route
    # must not reuse urls computed relative to the root.
    _, port = serve_component(page, {"/": app, "/foo/bar": app})
    page.goto(f"http://127.0.0.1:{port}/foo/bar")
    expect(page.locator(".markdown").locator("div")).to_have_text("Styled\n")
    page.wait_for_function(_STYLESHEETS_SETTLED, timeout=15000)

    wait_until(lambda: len(requested) >= 2, page)
    assert all('/components/' in url and '/foo/' not in url for url in requested)
    assert failed == []


def test_serve_page_with_reactive_html_css_on_nested_route(page):
    def app():
        extension(notifications=True, template='material')
        Markdown("Initial").servable()

    msgs, _ = serve_component(page, {"/foo/bar": app})

    assert [msg for msg in msgs if msg.type == "error"] == []


def test_font_awesome_glyph_offline(page):
    page.context.set_offline(True)
    page.set_content(
        '<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/4.5.0/css/font-awesome.css">'
        '<i class="fa fa-check"></i>'
    )
    expect(page.locator('.fa-check')).to_be_visible()
    assert page.evaluate("async () => [...await document.fonts.ready].some(font => font.status === 'loaded')")


def test_lab_widget_waits_for_bootstrap_before_view_creation(page):
    url = 'https://example.org/bokeh.js'
    requests = []
    page.route(url, lambda route: requests.append(route))
    page.evaluate("""() => {
      class BokehModel { static serializers = {} }
      class BokehView {
        constructor() { window.Bokeh.require('protocol/receiver') }
      }
      window.widget = {BokehModel, BokehView}
      window._JUPYTERLAB = {'@bokeh/jupyter_bokeh': {get: async () => () => widget}}
    }""")
    page.add_script_tag(content=_autoload_js(
        bundle=Bundle(js_files=[URL(url)]), configs=[], requirements=[], exports={},
        error_id='error', skip_imports={}, require_skip=[], ipywidget=False,
    ))
    wait_until(lambda: bool(requests), page)
    page.evaluate("""() => {
      const {BokehModel, BokehView} = widget
      const serializer = BokehModel.serializers.render_bundle
      const bundle = serializer ? serializer.deserialize('bundle') : 'bundle'
      window.result = Promise.resolve(bundle).then(value => {
        new BokehView()
        return value
      }).catch(error => error.message)
    }""")
    requests[0].fulfill(content_type='application/javascript', body='window.Bokeh = {require() {}}')
    assert page.evaluate('window.result') == 'bundle'


def test_saved_inline_tabulator_renders_without_network(page, tmp_path):
    import pandas as pd

    from panel.widgets import Tabulator

    path = tmp_path / 'tabulator.html'
    Tabulator(pd.DataFrame({'a': [1, 2, 3]})).save(path, resources='inline')

    remote = []
    def block_remote(route):
        if route.request.url.startswith('file:'):
            route.continue_()
        else:
            remote.append(route.request.url)
            route.abort()
    page.route('**/*', block_remote)

    msgs = []
    page.on('console', lambda msg: msgs.append(msg))
    page.goto(path.as_uri())

    expect(page.locator('.tabulator-row')).to_have_count(3)
    # Padding only comes from the Tabulator stylesheet
    padding = page.locator('.tabulator-cell').first.evaluate(
        "el => getComputedStyle(el).paddingLeft"
    )
    assert padding != '0px'
    assert [url for url in remote if not url.endswith(('favicon.ico', 'apple-touch-icon.png'))] == []
