import asyncio
import json
import pathlib
import threading

import pandas as pd
import pytest

try:
    from playwright.sync_api import expect

    pytestmark = pytest.mark.ui
except ImportError:
    pytestmark = pytest.mark.skip("playwright not available")

pytest.importorskip("fastmcp", minversion="4.0.0b1")

from bokeh.plotting import figure
from fastmcp import Client, FastMCP
from fastmcp.apps import UI_EXTENSION_ID
from mcp.client import advertise

import panel as pn

from panel.io.mcp_static import SHELL_URI, MemoryDocumentStore, mcp_app
from panel.tests.util import wait_until

HERE = pathlib.Path(__file__).parent

HOST_JS = (HERE / 'mcp_host.js').read_text(encoding='utf-8')

# The View lives in a sandboxed srcdoc iframe, giving it an opaque origin like
# the sandbox origins real hosts mint, while the host proxies the View's
# tools/call requests to the FastMCP server through an exposed function.
HOST_HTML = (HERE / 'mcp_host.html').read_text(encoding='utf-8').replace('__HOST_JS__', HOST_JS)

# A subset of the style variables Claude Desktop sends.
CLAUDE_VARIABLES = {
    '--color-background-primary': 'light-dark(rgba(255, 255, 255, 1), rgba(48, 48, 46, 1))',
    '--color-text-primary': 'light-dark(rgba(20, 20, 19, 1), rgba(250, 249, 245, 1))',
    '--color-text-secondary': 'light-dark(rgba(61, 61, 58, 1), rgba(194, 192, 182, 1))',
    '--color-text-tertiary': 'light-dark(rgba(115, 114, 108, 1), rgba(156, 154, 146, 1))',
    '--color-border-secondary': 'light-dark(rgba(31, 30, 29, 0.3), rgba(222, 220, 209, 0.3))',
    '--color-border-tertiary': 'light-dark(rgba(31, 30, 29, 0.15), rgba(222, 220, 209, 0.15))',
    '--font-sans': 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    '--font-text-xs-size': '12px',
    '--font-heading-md-size': '15px',
    '--border-radius-md': '8px',
}

HOST_CONTEXT = {
    'theme': 'light',
    'displayMode': 'inline',
    'availableDisplayModes': ['inline', 'fullscreen'],
    'containerDimensions': {'width': 736, 'maxHeight': 5000},
}


CLAUDE_CONTEXT = dict(HOST_CONTEXT, styles={'variables': CLAUDE_VARIABLES})


class MCPServer:
    """
    Drives a FastMCP server through the in-memory client on a background
    event loop, so Playwright callbacks can call it synchronously.
    """

    def __init__(self, mcp):
        self.mcp = mcp
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.client = Client(mcp, extensions=[
            advertise(UI_EXTENSION_ID, {'mimeTypes': ['text/html;profile=mcp-app']})
        ])
        self._run(self.client.__aenter__())

    def _run(self, coro, timeout=60):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def call(self, name, arguments=None):
        result = self._run(self.client.call_tool_mcp(name, arguments or {}))
        return result.model_dump(by_alias=True, exclude_none=True, mode='json')

    def shell(self):
        (content,) = self._run(self.client.read_resource(SHELL_URI))
        return content.text

    def close(self):
        self._run(self.client.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()


@pytest.fixture
def server():
    servers = []

    def make(mcp):
        srv = MCPServer(mcp)
        servers.append(srv)
        return srv

    yield make
    for srv in servers:
        srv.close()


def open_view(page, srv, tool, arguments=None, host_context=None, result=None, csp=None):
    page.expose_function('callServerTool', srv.call)
    page.route('https://host.test/', lambda route: route.fulfill(content_type='text/html', body=HOST_HTML))
    page.goto('https://host.test/')
    if result is None:
        result = srv.call(tool, arguments)
    html = srv.shell()
    if csp:
        html = html.replace('<head>', f'<head><meta http-equiv="Content-Security-Policy" content="{csp}">', 1)
    page.evaluate(
        '([html, ctx, input, result]) => window.startView(html, ctx, input, result)',
        [html, host_context or HOST_CONTEXT, arguments or {}, result]
    )
    return page.frame_locator('#view')


def figure_server(threshold=900_000, **kwargs):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore(), threshold=threshold, **kwargs)
    def scatter(n: int = 50):
        p = figure(sizing_mode='stretch_width', height=300, title='Scatter')
        p.scatter(list(range(n)), list(range(n)))
        return p

    return mcp


def test_mcp_static_figure_renders_inline(page, server):
    srv = server(figure_server())
    result = srv.call('scatter')
    assert 'document' in result['_meta']['panel']

    frame = open_view(page, srv, 'scatter', result=result)

    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    expect(frame.locator('.bk-Figure')).to_have_count(1)
    expect(frame.locator('#pn-mcp-overlay')).to_be_hidden()
    assert page.evaluate('window.serverToolCalls') == []


def test_mcp_static_table(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp)
    def sales():
        return pn.widgets.Tabulator(pd.DataFrame({'city': ['London', 'Austin']}))

    frame = open_view(page, server(mcp), 'sales')
    cells = frame.locator('.tabulator-cell[tabulator-field="city"]')
    expect(cells).to_have_text(['London', 'Austin'])
    frame.get_by_text('city', exact=True).click()
    expect(cells).to_have_text(['Austin', 'London'])


def vega_server():
    mcp = FastMCP('test')

    @mcp_app(mcp, extensions=['vega'], link=('Lumen', 'https://example.org/chart'))
    def chart():
        return pn.pane.Vega({
            '$schema': 'https://vega.github.io/schema/vega-lite/v6.json',
            'data': {'values': [{'x': 'A', 'y': 1}, {'x': 'B', 'y': 2}]},
            'mark': 'bar', 'encoding': {
                'x': {'field': 'x', 'type': 'nominal'},
                'y': {'field': 'y', 'type': 'quantitative'},
            },
        })

    return mcp


def test_mcp_static_vega(page, server):
    frame = open_view(page, server(vega_server()), 'chart', host_context=dict(CLAUDE_CONTEXT, theme='dark'))
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    expect(frame.locator('.mark-rect.role-mark path')).to_have_count(2)
    expect(frame.locator('.role-axis-label text').first).to_have_css('fill', 'rgb(250, 249, 245)')
    frame.get_by_role('button', name='Open in Lumen').click()
    wait_until(lambda: page.evaluate('window.opened') == 'https://example.org/chart', page)


def test_mcp_static_vega_embed_config(page, server):
    from panel.custom import JSComponent

    class Chart(JSComponent):
        _esm = """
        export function render({el}) {
          const spec = {data: {values: [{x: 1}]}, mark: 'bar'}
          const config = {bar: {color: '#ff0000'}}
          window.vegaEmbed(el, spec, {config, renderer: 'svg', mode: 'vega-lite'})
        }
        """

    mcp = FastMCP('test')

    @mcp_app(mcp, extensions=['vega'])
    def chart():
        return Chart()

    frame = open_view(page, server(mcp), 'chart')
    expect(frame.locator('.mark-rect.role-mark path')).to_have_css('fill', 'rgb(255, 0, 0)')


def test_mcp_static_vega_csp_error(page, server):
    frame = open_view(page, server(vega_server()), 'chart', csp="script-src 'unsafe-inline' blob:")
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'error')
    expect(frame.locator('#pn-mcp-link')).to_be_hidden()
    expect(frame.get_by_role('alert')).to_contain_text('could not be rendered')


def test_mcp_static_bundles_offline(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp)
    def dashboard():
        grid = pn.GridStack(ncols=1, nrows=1, width=350, height=120)
        grid[0, 0] = pn.pane.Markdown('In the grid')
        floating = pn.layout.FloatPanel('Floating content', width=300, height=100)
        chart = pn.pane.Vizzu(
            {'name': ['A', 'B'], 'sales': [10, 20]}, width=350, height=200,
            config={'x': 'name', 'y': 'sales', 'geometry': 'rectangle'}, duration=0,
        )
        return pn.Column(grid, chart, floating)

    frame = open_view(page, server(mcp), 'dashboard', csp=(
        "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob:; "
        "style-src 'unsafe-inline'; connect-src data: blob:; img-src data: blob:"
    ))
    expect(frame.get_by_text('In the grid')).to_be_visible()
    expect(frame.get_by_text('Floating content')).to_be_visible()
    canvas = frame.locator('canvas')
    expect(canvas).to_be_visible()
    wait_until(lambda: canvas.evaluate('''canvas => {
      const {width, height} = canvas
      const pixels = canvas.getContext('2d').getImageData(0, 0, width, height).data
      return pixels.some((v, i) => i % 4 === 0 && Math.abs(v - pixels[i + 2]) > 30)
    }'''), page)


def test_mcp_static_external_bundle(page, server, tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    from panel.custom import JSComponent

    monkeypatch.setitem(extension_dirs, 'example', tmp_path)
    bundle = tmp_path / 'Greeting.bundle.js'
    bundle.write_text('export default {Greeting: {render({el}) { el.textContent = "Hello!" }}}')

    class Greeting(JSComponent):
        _bundle = bundle
        _esm = 'export function render() {}'

        def _get_properties(self, doc):
            props = super()._get_properties(doc)
            props.update(bundle='url', esm='./static/extensions/example/Greeting.bundle.js?v=1')
            return props

    mcp = FastMCP('test')

    @mcp_app(mcp)
    def greet():
        return Greeting()

    frame = open_view(page, server(mcp), 'greet')
    expect(frame.get_by_text('Hello!')).to_be_visible()


def test_mcp_static_text_stays_in_document(page, server):
    mcp = FastMCP('test')
    value = '</ScRiPt><script>window.injected=true</script>'

    @mcp_app(mcp, summary=value, compress=False, link=(value, 'https://example.org/'))
    def greeting():
        return pn.widgets.TextInput(value=value)

    frame = open_view(page, server(mcp), 'greeting')
    expect(frame.locator('input')).to_have_value(value)
    expect(frame.locator('#pn-mcp-link')).to_have_text(f'Open in {value}')
    assert frame.locator('html').evaluate('() => !window.injected')


def test_mcp_static_stretch_width_fills_container(page, server):
    srv = server(figure_server())
    frame = open_view(page, srv, 'scatter')

    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    wait_until(lambda: frame.locator('.bk-Figure').bounding_box()['width'] == 736, page)
    # The bridge reports the rendered height so the host can size the iframe.
    wait_until(lambda: page.locator('#view').bounding_box()['height'] >= 300, page)


def test_mcp_static_jslink_interaction(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore())
    def linked():
        slider = pn.widgets.IntSlider(label='Slider', start=0, end=10, value=2)
        number = pn.widgets.IntInput(label='Number', value=2)
        slider.jslink(number, value='value')
        return pn.Column(slider, number)

    srv = server(mcp)
    frame = open_view(page, srv, 'linked')
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')

    number = frame.locator('input.bk-input')
    expect(number).to_have_value('2')
    handle = frame.locator('.noUi-handle')
    handle.focus()
    handle.press('ArrowRight')
    handle.press('ArrowRight')
    expect(number).to_have_value('4')


def test_mcp_static_large_document_uses_handle(page, server):
    srv = server(figure_server(threshold=0))
    result = srv.call('scatter')
    meta = result['_meta']['panel']
    assert 'document' not in meta
    assert meta['handle']

    frame = open_view(page, srv, 'scatter', result=result)

    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    expect(frame.locator('.bk-Figure')).to_have_count(1)
    calls = page.evaluate('window.serverToolCalls')
    assert calls == [{'name': 'panel_document', 'arguments': {'handle': meta['handle']}}]


def test_mcp_static_expired_handle(page, server):
    srv = server(figure_server())
    result = {
        'content': [{'type': 'text', 'text': 'Rendered a plot.'}],
        '_meta': {'panel': {'version': 1, 'tool': 'panel_document', 'handle': 'x' * 32}},
    }
    frame = open_view(page, srv, 'scatter', result=result)

    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'expired')
    expect(frame.get_by_role('alert')).to_have_text(
        'This view has expired, re-run the tool to see it again.'
    )


def test_mcp_static_dark_host_theme(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore())
    def card():
        return pn.Column(pn.widgets.TextInput(label='Name'), styles={'padding': '10px'})

    srv = server(mcp)
    frame = open_view(page, srv, 'card', host_context=dict(HOST_CONTEXT, theme='dark'))
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')

    body_bg = frame.locator('body').evaluate('el => getComputedStyle(el).backgroundColor')
    assert body_bg not in ('rgb(255, 255, 255)', 'rgba(0, 0, 0, 0)')
    panel_bg = frame.locator('.bk-panel-models-layout-Column').evaluate(
        "el => getComputedStyle(el).getPropertyValue('--panel-background-color').trim()"
    )
    assert panel_bg not in ('', '#ffffff', 'white')


def figure_props(frame, model, *props):
    return frame.locator('html').evaluate(
        "(_, [type, props]) => { const doc = Bokeh.documents[Bokeh.documents.length - 1]; "
        "const m = [...doc.all_models].find(m => m.type === type); "
        "return props.map(p => p.split('.').reduce((o, k) => o[k], m)) }",
        [model, list(props)]
    )


def test_mcp_static_plot_blends_with_host(page, server):
    srv = server(figure_server())
    frame = open_view(page, srv, 'scatter', host_context=CLAUDE_CONTEXT)
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')

    assert figure_props(
        frame, 'Figure', 'background_fill_alpha', 'border_fill_alpha',
        'outline_line_color', 'toolbar_inner', 'toolbar.logo', 'toolbar.autohide'
    ) == [0, 0, None, True, None, True]
    color, font, size = figure_props(
        frame, 'Title', 'text_color', 'text_font', 'text_font_size'
    )
    assert color == 'rgb(20, 20, 19)'
    assert font.startswith('ui-sans-serif')
    assert size == '15px'
    (label,) = figure_props(frame, 'LinearAxis', 'major_label_text_color')
    assert label == 'rgb(61, 61, 58)'
    expect(frame.locator('.bk-logo')).to_have_count(0)


def test_mcp_static_explicit_plot_colors_are_kept(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore())
    def styled():
        p = figure(background_fill_color='#ffeedd', title='Styled')
        p.line([0, 1], [0, 1])
        return p

    srv = server(mcp)
    frame = open_view(page, srv, 'styled', host_context=CLAUDE_CONTEXT)
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    assert figure_props(frame, 'Figure', 'background_fill_color', 'border_fill_alpha') == ['#ffeedd', 0]


def test_mcp_static_follows_host_theme_change(page, server):
    srv = server(figure_server(link='https://example.org/'))
    frame = open_view(page, srv, 'scatter', host_context=CLAUDE_CONTEXT)
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')

    def label_color():
        return figure_props(frame, 'LinearAxis', 'major_label_text_color')[0]

    assert label_color() == 'rgb(61, 61, 58)'
    link = frame.get_by_role('button', name='Open in app')
    link.focus()
    page.evaluate("window.host.setHostContext({theme: 'dark'})")
    wait_until(lambda: label_color() == 'rgb(194, 192, 182)', page)
    expect(frame.locator('.bk-Figure')).to_have_count(1)
    expect(link).to_be_focused()


def route_material_bundle(page):
    """
    Serves the Material UI bundle the View loads from the CDN from the
    installed package, so the test does not depend on the network.
    """
    import panel_material_ui

    dist = pathlib.Path(panel_material_ui.__file__).parent / 'dist'

    def fulfill(route):
        name = route.request.url.split('?')[0].rsplit('/', 1)[-1]
        path = dist / name
        if not path.is_file():
            return route.fulfill(status=404, headers={'Access-Control-Allow-Origin': '*'})
        content_type = 'text/css' if name.endswith('.css') else 'application/javascript'
        route.fulfill(
            body=path.read_bytes(), content_type=content_type,
            headers={'Access-Control-Allow-Origin': '*'},
        )

    page.route('https://cdn.holoviz.org/panel-material-ui/**', fulfill)


def test_mcp_static_material_ui_follows_host(page, server, panel_ui):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore())
    def controls():
        slider = panel_ui.IntSlider(label='Slider', start=0, end=10, value=3)
        number = panel_ui.IntInput(label='Number', value=3)
        slider.jslink(number, value='value')
        return panel_ui.Column(slider, number)

    srv = server(mcp)
    result = srv.call('controls')
    # The bundle is referenced, never inlined into the document.
    assert len(json.dumps(result)) < 50_000

    route_material_bundle(page)
    frame = open_view(
        page, srv, 'controls', result=result, host_context=dict(CLAUDE_CONTEXT, theme='dark')
    )
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    number = frame.locator('input').last
    expect(number).to_have_value('3')
    # MUI renders its text in the palette's primary text color, taken from the host.
    wait_until(lambda: number.evaluate('el => getComputedStyle(el).color') == 'rgb(250, 249, 245)', page)
    data = frame.locator('html').evaluate(
        "() => { const doc = Bokeh.documents[Bokeh.documents.length - 1]; "
        "return [...doc.all_models].filter(m => m.data && 'dark_theme' in m.data.properties)"
        ".map(m => m.data.dark_theme) }"
    )
    assert data and all(data)


def test_mcp_static_denied_material_bundle(page, server, panel_ui):
    mcp = FastMCP('test')

    @mcp_app(mcp)
    def controls():
        return panel_ui.Button(label='Go')

    page.route('https://cdn.holoviz.org/**', lambda route: route.abort())
    frame = open_view(page, server(mcp), 'controls')
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'error')


def test_mcp_static_fullscreen_fixed_height(page, server):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=MemoryDocumentStore())
    def stretch():
        p = figure(sizing_mode='stretch_both')
        p.line([0, 1], [0, 1])
        return p

    srv = server(mcp)
    frame = open_view(page, srv, 'stretch')
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    # Layouts that stretch in height get a default height when inline.
    wait_until(lambda: frame.locator('.bk-Figure').bounding_box()['height'] == 500, page)

    page.evaluate("""() => {
      document.getElementById('view').style.height = '700px';
      window.host.setHostContext({
        displayMode: 'fullscreen', containerDimensions: {width: 736, height: 700}
      });
    }""")
    wait_until(lambda: frame.locator('.bk-Figure').bounding_box()['height'] == 700, page)


def test_mcp_static_fixed_height_link(page, server):
    srv = server(figure_server(link='https://example.org/'))
    context = dict(HOST_CONTEXT, containerDimensions={'width': 736, 'height': 200})
    frame = open_view(page, srv, 'scatter', host_context=context)
    link = frame.get_by_role('button', name='Open in app')
    expect(link).to_be_in_viewport(ratio=1)
    link.click()
    wait_until(lambda: page.evaluate('window.opened') == 'https://example.org/', page)


def test_mcp_static_link_retry(page, server):
    frame = open_view(page, server(figure_server(link='https://example.org/')), 'scatter')
    page.evaluate("window.host.onRequest('ui/open-link', () => ({isError: true}))")
    link = frame.locator('#pn-mcp-link')
    link.click()
    expect(link).to_have_text('Could not open app')
    expect(link).to_have_text('Open in app')
    expect(link).to_have_attribute('aria-live', 'polite')
    page.evaluate("window.host.onRequest('ui/open-link', ({url}) => { window.opened = url; return {} })")
    link.click()
    wait_until(lambda: page.evaluate('window.opened') == 'https://example.org/', page)


def test_mcp_static_fullscreen_button(page, server):
    srv = server(figure_server())
    frame = open_view(page, srv, 'scatter')
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')

    button = frame.locator('#pn-mcp-fullscreen')
    expect(button).to_have_attribute('aria-label', 'Enter fullscreen')
    button.click(force=True)
    wait_until(lambda: page.evaluate('window.host.hostContext.displayMode') == 'fullscreen', page)
    expect(button).to_have_attribute('aria-label', 'Exit fullscreen')
    button.click(force=True)
    wait_until(lambda: page.evaluate('window.host.hostContext.displayMode') == 'inline', page)


def test_mcp_static_no_fullscreen_button_without_support(page, server):
    srv = server(figure_server())
    context = {k: v for k, v in HOST_CONTEXT.items() if k != 'availableDisplayModes'}
    frame = open_view(page, srv, 'scatter', host_context=context)
    expect(frame.locator('html')).to_have_attribute('data-pn-mcp-state', 'rendered')
    expect(frame.locator('#pn-mcp-fullscreen')).to_be_hidden()
