"""
End-to-end coverage for on-demand loading of component resources.

Every app here calls ``pn.extension()`` without arguments, which is what
puts the page on the lazy path: with an empty extension list nothing is
written into the page up front, so whatever renders got its libraries at
render time.
"""
import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

import panel as pn

from panel.config import panel_extension as extension
from panel.custom import JSComponent
from panel.tests.util import serve_component, wait_until

pytestmark = pytest.mark.ui


def _tabulator():
    import pandas as pd
    return pn.widgets.Tabulator(pd.DataFrame({'x': [1, 2, 3]}), height=200)


def _perspective():
    import pandas as pd
    return pn.pane.Perspective(pd.DataFrame({'x': [1, 2, 3]}), height=300)


def _plotly():
    return pn.pane.Plotly({
        'data': [{'type': 'scatter', 'x': [1, 2, 3], 'y': [1, 2, 3]}],
        'layout': {'width': 400, 'height': 300},
    })


def _vega():
    return pn.pane.Vega({
        '$schema': 'https://vega.github.io/schema/vega-lite/v5.json',
        'data': {'values': [{'a': 'A', 'b': 28}, {'a': 'B', 'b': 55}]},
        'mark': 'bar',
        'encoding': {'x': {'field': 'a', 'type': 'nominal'}, 'y': {'field': 'b', 'type': 'quantitative'}},
    })


def _echarts():
    return pn.pane.ECharts({
        'xAxis': {'type': 'category', 'data': ['A', 'B', 'C']},
        'yAxis': {'type': 'value'},
        'series': [{'data': [1, 2, 3], 'type': 'bar'}],
    }, height=300, width=400)


def _vizzu():
    return pn.pane.Vizzu(
        {'Name': ['Alice', 'Bob'], 'Weight': [50, 60]},
        config={'geometry': 'rectangle', 'x': 'Name', 'y': 'Weight'},
        height=300, width=400,
    )


def _jsoneditor():
    return pn.widgets.JSONEditor(value={'a': 1}, height=300)


def _codeeditor():
    return pn.widgets.CodeEditor(value='x = 1', height=200)


def _texteditor():
    return pn.widgets.TextEditor(value='<p>text</p>', height=200)


def _katex():
    return pn.pane.LaTeX(r'$\frac{1}{2}$', renderer='katex')


def _filedropper():
    return pn.widgets.FileDropper()


def _terminal():
    return pn.widgets.Terminal(height=200, width=400)


def _modal():
    return pn.layout.Modal(pn.pane.Markdown('in modal'), open=True)


# name -> (factory, selector that only exists once the library ran)
COMPONENTS = {
    'codeeditor': (_codeeditor, '.ace_editor'),
    'echarts': (_echarts, 'canvas'),
    'filedropper': (_filedropper, '.filepond--root'),
    'jsoneditor': (_jsoneditor, '.jsoneditor'),
    'katex': (_katex, '.katex'),
    'modal': (_modal, '.pnx-dialog-close'),
    'perspective': (_perspective, 'perspective-viewer'),
    'plotly': (_plotly, '.js-plotly-plot'),
    'tabulator': (_tabulator, '.pnx-tabulator.tabulator'),
    'terminal': (_terminal, '.xterm'),
    'texteditor': (_texteditor, '.ql-container'),
    'vega': (_vega, '.vega-embed'),
    'vizzu': (_vizzu, 'canvas'),
}


def _errors(msgs):
    return [
        msg for msg in msgs
        if msg.type == 'error' and 'favicon' not in msg.location['url']
    ]


def _script_count(page, fragment):
    return page.evaluate(
        """(fragment) => document.querySelectorAll(`script[src*="${fragment}"]`).length""",
        fragment
    )


def _assert_no_duplicates(page):
    urls = page.evaluate(
        """() => [
            ...[...document.querySelectorAll('script[src]')].map((el) => el.src),
            ...[...document.querySelectorAll('link[href]')].map((el) => el.href),
        ]"""
    )
    duplicates = {url for url in urls if urls.count(url) > 1}
    assert not duplicates, f'resources loaded more than once: {sorted(duplicates)}'


@pytest.mark.parametrize('name', list(COMPONENTS))
def test_undeclared_component_renders(page, name):
    factory, selector = COMPONENTS[name]

    def app():
        extension()
        factory().servable()

    msgs, _ = serve_component(page, app)

    expect(page.locator(selector).first).to_be_visible(timeout=20000)
    assert _errors(msgs) == []


@pytest.mark.parametrize('name', list(COMPONENTS))
def test_undeclared_component_renders_after_load(page, name):
    """
    The case the eager path cannot reach: the component does not exist
    when the page is built, so its libraries can only arrive at render
    time.
    """
    factory, selector = COMPONENTS[name]

    def app():
        extension()
        column = pn.Column()
        pn.state.onload(lambda: column.append(factory()))
        return column

    msgs, _ = serve_component(page, app)

    expect(page.locator(selector).first).to_be_visible(timeout=20000)
    assert _errors(msgs) == []


def test_component_renders_from_button_callback(page):
    def app():
        extension()
        column = pn.Column()
        button = pn.widgets.Button()
        button.on_click(lambda event: column.append(_tabulator()))
        return pn.Column(button, column)

    msgs, _ = serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)
    assert _script_count(page, 'tabulator.min.js') == 1
    assert _errors(msgs) == []


def test_two_components_share_one_script(page):
    def app():
        extension()
        return pn.Column(_tabulator(), _tabulator())

    msgs, _ = serve_component(page, app)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(2)
    assert _script_count(page, 'tabulator.min.js') == 1
    assert _script_count(page, 'luxon.min.js') == 1
    assert _errors(msgs) == []


def test_late_component_reuses_loaded_library(page):
    def app():
        extension()
        column = pn.Column(_tabulator())
        button = pn.widgets.Button()
        button.on_click(lambda event: column.append(_tabulator()))
        return pn.Column(button, column)

    msgs, _ = serve_component(page, app)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1, timeout=20000)

    page.click('.bk-btn')

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(2)
    assert _script_count(page, 'tabulator.min.js') == 1
    assert _errors(msgs) == []


def test_esm_components_share_one_shim(page):
    def app():
        extension()
        return pn.Column(_vizzu(), _perspective())

    msgs, _ = serve_component(page, app)

    expect(page.locator('canvas').first).to_be_visible(timeout=20000)
    expect(page.locator('perspective-viewer')).to_have_count(1, timeout=20000)
    assert _script_count(page, 'es-module-shims') == 1
    assert _errors(msgs) == []


def _prefixed(page, app):
    """
    Serves ``app`` the way a reverse proxy sees it: mounted under a prefix and
    at a subpath, so every resource url is page-relative with a ``../`` in it.
    Nothing about the deployment is communicated to the browser, so a url that
    is resolved against anything other than the page lands outside the prefix.
    """
    return serve_component(
        page, {'/subpath/app': app}, prefix='/prefix', suffix='/prefix/subpath/app'
    )


@pytest.mark.parametrize('name', ['filedropper', 'perspective', 'tabulator'])
def test_undeclared_component_renders_behind_prefix(page, name):
    factory, selector = COMPONENTS[name]

    def app():
        extension()
        factory().servable()

    msgs, _ = _prefixed(page, app)

    expect(page.locator(selector).first).to_be_visible(timeout=20000)
    assert _errors(msgs) == []


def test_declared_extension_renders_behind_prefix(page):
    """
    The eager path's module wrapper imports the same page-relative url the
    bare tag would have loaded, which needs a ``./`` to be a specifier at all
    and must not get one when it already starts with ``../``.
    """
    def app():
        extension('filedropper', 'perspective')
        pn.Column(_filedropper(), _perspective()).servable()

    msgs, _ = _prefixed(page, app)

    expect(page.locator('.filepond--root')).to_have_count(1, timeout=20000)
    expect(page.locator('perspective-viewer')).to_have_count(1, timeout=20000)
    assert _script_count(page, 'filepond.esm.min.js') == 0
    _assert_no_duplicates(page)
    assert _errors(msgs) == []


@pytest.mark.parametrize(
    'extensions', [(), ('filedropper', 'perspective', 'tabulator')], ids=['lazy', 'eager']
)
def test_components_render_behind_reverse_proxy(page, reverse_proxy, extensions):
    """
    The case Panel cannot be configured for: a proxy strips a path prefix the
    server never sees, so the only base a resource url can be resolved against
    is the page the browser actually loaded.
    """
    port, proxy = reverse_proxy

    def app():
        extension(*extensions)
        pn.Column(_filedropper(), _perspective(), _tabulator()).servable()

    msgs, _ = serve_component(page, {'/app': app}, port=port, proxy=proxy, suffix='/proxy/app')

    expect(page.locator('.filepond--root')).to_have_count(1, timeout=20000)
    expect(page.locator('perspective-viewer')).to_have_count(1, timeout=20000)
    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1, timeout=20000)
    assert _errors(msgs) == []


def test_declared_extension_loads_scripts_once(page):
    def app():
        extension('tabulator')
        pn.Column(_tabulator(), _tabulator()).servable()

    msgs, _ = serve_component(page, app)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(2)
    assert _script_count(page, 'tabulator.min.js') == 1
    assert _script_count(page, 'luxon.min.js') == 1
    _assert_no_duplicates(page)
    assert _errors(msgs) == []


def test_declared_extension_shared_with_late_component(page):
    """
    A preloaded library must be recognised as loaded, not fetched again.
    """
    def app():
        extension('tabulator')
        column = pn.Column()
        pn.state.onload(lambda: column.append(_tabulator()))
        return column

    msgs, _ = serve_component(page, app)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)
    assert _script_count(page, 'tabulator.min.js') == 1
    assert _errors(msgs) == []


class BrokenResources(JSComponent):
    """
    Component whose library cannot be fetched.

    ``_extension_name`` names an extension nobody declares, which keeps
    the unreachable url out of the eager path for the rest of the test
    session.
    """

    _extension_name = 'lazy-broken'

    _esm = """
    export function render() {
      const div = document.createElement('div')
      div.className = 'broken-rendered'
      return div
    }
    """

    __javascript__ = ['http://localhost:9/panel-missing-resource.js']


def test_failed_resource_renders_error_and_spares_siblings(page):
    def app():
        extension()
        pn.config.resource_timeout = 4000
        return pn.Column(
            BrokenResources(),
            pn.pane.Markdown('sibling', css_classes=['sibling']),
            _tabulator(),
        )

    serve_component(page, app)

    wait_until(lambda: page.locator('.pn-resource-error').count() == 1, page)
    expect(page.locator('.sibling').locator('div')).to_have_text('sibling\n')
    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)
    expect(page.locator('.broken-rendered')).to_have_count(0)


def test_declared_extension_renders_with_lazy_resources_disabled(page):
    """
    The pre-1.10 path: nothing loads on demand, so a declared extension
    has to be enough on its own.
    """
    def app():
        extension('tabulator')
        pn.config.lazy_resources = False
        pn.Column(_tabulator()).servable()

    try:
        msgs, _ = serve_component(page, app)

        expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)
        assert _script_count(page, 'tabulator.min.js') == 1
        _assert_no_duplicates(page)
        assert _errors(msgs) == []
    finally:
        pn.config.lazy_resources = True


def test_lazy_component_ignores_stale_notebook_default(page):
    """
    A server started from a notebook's kernel process (``pn.serve``,
    commonly with ``threaded=True``, exactly how ``serve_component``
    starts one here) must not inherit that notebook's resource default:
    it never registers the `panel-preview` endpoint, so every
    lazily-loaded resource would 404.
    """
    from panel.io import resources as resources_module
    old_notebook_resources = resources_module.NOTEBOOK_RESOURCES
    resources_module.NOTEBOOK_RESOURCES = True
    try:
        def app():
            extension()
            _tabulator().servable()

        msgs, _ = serve_component(page, app)

        expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1, timeout=20000)
        assert _errors(msgs) == []
        assert _script_count(page, 'panel-preview') == 0
    finally:
        resources_module.NOTEBOOK_RESOURCES = old_notebook_resources


@pytest.mark.parametrize('live_notebook', [False, True])
def test_notebook_resource_urls(page, live_notebook):
    """Exports use the CDN; live notebooks keep their server endpoint."""
    serve_component(page, lambda: pn.pane.Markdown('export'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/bundled/export-test/*', lambda route: route.fulfill(
        status=200,
        content_type='text/css' if route.request.url.endswith('.css') else 'text/javascript',
        body='window.exportTestLoaded = true' if route.request.url.endswith('.js') else 'body {}',
    ))
    result = page.evaluate("""async (liveNotebook) => {
        const endpoint = '/panel-preview/static/extensions/panel/bundled/export-test/'
        window.__panel_live_notebook__ = liveNotebook
        window.__panel_cdn_dist__ = location.origin + '/static/extensions/panel/'
        const registry = window.__panel_resources__
        await registry.ensure({v: 1, libs: [{name: 'export-test', js: [endpoint + 'script.js']}],
                               css: [endpoint + 'style.css']})
        return window.exportTestLoaded
    }""", live_notebook)
    assert result
    assert len([url for url in requests if '/bundled/export-test/' in url]) == 2
    shim = page.evaluate("""async () => {
        const importShim = window.importShim
        window.importShim = undefined
        const registry = new window.__panel_resources__.constructor()
        try {
            await registry.ensure_shim('/panel-preview/static/extensions/panel/bundled/export-test/shim.js')
            return document.querySelector('script[src*="/bundled/export-test/shim.js"]').src
        } finally {
            window.importShim = importShim
        }
    }""")
    prefix = '/panel-preview' if live_notebook else ''
    assert shim.endswith(f'{prefix}/static/extensions/panel/bundled/export-test/shim.js')
    assert all(f'{prefix}/static/extensions/panel/bundled/export-test/' in url
               for url in requests if '/bundled/export-test/' in url)


@pytest.mark.parametrize('state', ['export', 'endpoint_failed', 'live'])
def test_notebook_extension_resource_urls(page, state):
    """
    Extension and BokehJS urls on the endpoint map to their CDN through the
    bootstrap's map, in exports and once the endpoint was found unreachable.
    """
    serve_component(page, lambda: pn.pane.Markdown('export'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/cdn-test/**', lambda route: route.fulfill(
        status=200,
        content_type='text/css' if route.request.url.endswith('.css') else 'text/javascript',
        body='window.cdnTestLoaded = true' if route.request.url.endswith('.js') else 'body {}',
    ))
    page.route('**/panel-preview/**', lambda route: route.fulfill(
        status=200,
        content_type='text/css' if route.request.url.endswith('.css') else 'text/javascript',
        body='window.cdnTestLoaded = true' if route.request.url.endswith('.js') else 'body {}',
    ))
    result = page.evaluate("""async (state) => {
        const endpoint = '/panel-preview/static/extensions/panel-test/'
        window.__panel_live_notebook__ = state !== 'export'
        window.__panel_endpoint_failed__ = state === 'endpoint_failed'
        window.__panel_cdn_map__ = [['static/extensions/panel-test/', location.origin + '/cdn-test/']]
        const registry = window.__panel_resources__
        await registry.ensure({v: 1, libs: [{name: 'cdn-test', js: [endpoint + 'script.js']}],
                               css: [endpoint + 'style.css']})
        const {ImportedStyleSheet} = Bokeh.require('models/dom/stylesheets')
        const model = new ImportedStyleSheet({url: endpoint + 'model.css'})
        return [window.cdnTestLoaded, model.underlying().el.getAttribute('href')]
    }""", state)
    loaded, stylesheet = result
    assert loaded
    urls = [url for url in requests if 'script.js' in url or 'style.css' in url]
    assert len(urls) == 2
    if state == 'live':
        assert all('/panel-preview/static/extensions/panel-test/' in url for url in urls)
        assert stylesheet == '/panel-preview/static/extensions/panel-test/model.css'
    else:
        assert all('/cdn-test/' in url for url in urls)
        assert stylesheet.endswith('/cdn-test/model.css')


def test_library_loaded_by_host_under_rewritten_url(page):
    """
    A host that serves the extension files under its own routes (Shiny,
    through jupyter_bokeh) has already loaded the library, so the registry
    must not fetch it again from a server url nothing answers.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/host-lib/**', lambda route: route.fulfill(
        status=200, content_type='text/javascript',
        body='window.hostTestLoaded = (window.hostTestLoaded ?? 0) + 1',
    ))
    loaded = page.evaluate("""async () => {
        const path = 'bundled/echarts/host-test@1.0.0/dist/host-test.min.js'
        await new Promise((resolve, reject) => {
            const el = document.createElement('script')
            el.src = '/host-lib/' + path
            el.onload = resolve
            el.onerror = reject
            document.head.appendChild(el)
        })
        await window.__panel_resources__.ensure({
            v: 1, libs: [{name: 'host-test', js: ['static/extensions/panel/' + path]}],
        })
        return window.hostTestLoaded
    }""")
    assert loaded == 1
    assert not [url for url in requests if 'static/extensions/panel/bundled/echarts/host-test' in url]


def test_unbundled_extension_file_not_matched_by_name(page):
    """
    Only bundled paths carry a package and version, so an extension's
    own `index.js` must not be mistaken for a host file of the same name.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    page.route('**/host-lib/index.js', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='',
    ))
    page.route('**/static/extensions/panel-host-test/index.js', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='window.hostExtLoaded = true',
    ))
    loaded = page.evaluate("""async () => {
        await new Promise((resolve, reject) => {
            const el = document.createElement('script')
            el.src = '/host-lib/index.js'
            el.onload = resolve
            el.onerror = reject
            document.head.appendChild(el)
        })
        await window.__panel_resources__.ensure({
            v: 1, libs: [{name: 'host-ext-test', js: ['static/extensions/panel-host-test/index.js']}],
        })
        return window.hostExtLoaded
    }""")
    assert loaded


def test_server_url_falls_back_to_spec_cdn(page):
    """
    A host that does not serve Panel's extension routes at all gets the
    library from the CDN the spec maps the server path to.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/static/extensions/panel-host-test/**', lambda route: route.fulfill(status=404))
    page.route('**/cdn-host-test/**', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='window.hostCdnLoaded = true',
    ))
    loaded = page.evaluate("""async () => {
        await window.__panel_resources__.ensure({
            v: 1,
            libs: [{name: 'host-cdn-test', js: ['static/extensions/panel-host-test/lib.js']}],
            cdn: [['static/extensions/panel-host-test/', location.origin + '/cdn-host-test/']],
        })
        return window.hostCdnLoaded
    }""")
    assert loaded
    assert any(url.endswith('/cdn-host-test/lib.js') for url in requests)


def test_exported_module_falls_back_to_spec_cdn(page):
    serve_component(page, lambda: pn.pane.Markdown('host'))
    page.route('**/static/extensions/panel-host-test/**', lambda route: route.fulfill(status=404))
    page.route('**/cdn-host-test/**', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='export default 42',
    ))
    exported = page.evaluate("""async () => {
        await window.__panel_resources__.ensure({
            v: 1,
            libs: [{name: 'host-module-test', modules: [
                {url: 'static/extensions/panel-host-test/lib.js', export: 'HostModuleTest'},
            ]}],
            cdn: [['static/extensions/panel-host-test/', location.origin + '/cdn-host-test/']],
        })
        return window.HostModuleTest
    }""")
    assert exported == 42



@pytest.mark.parametrize('kind', ['js', 'module'])
def test_server_and_cdn_failure_rejects_promptly(page, kind):
    """
    When neither the server url nor its CDN equivalent answers, ensure
    rejects as soon as the retry failed, having asked each url once, and
    the error names both.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/static/extensions/panel-host-test/**', lambda route: route.fulfill(status=404))
    page.route('**/cdn-host-test/**', lambda route: route.fulfill(status=404))
    lib = (
        "{name: 'host-fail-test', js: ['static/extensions/panel-host-test/lib.js']}"
        if kind == 'js' else
        "{name: 'host-fail-test', modules: [{url: 'static/extensions/panel-host-test/lib.js', export: 'HostFailTest'}]}"
    )
    result = page.evaluate(f"""async () => {{
        const start = performance.now()
        try {{
            await window.__panel_resources__.ensure({{
                v: 1, timeout: 20000, libs: [{lib}],
                cdn: [['static/extensions/panel-host-test/', location.origin + '/cdn-host-test/']],
            }})
            return {{error: null, elapsed: performance.now() - start}}
        }} catch (e) {{
            return {{error: String(e), elapsed: performance.now() - start}}
        }}
    }}""")
    assert result['error'] is not None
    assert result['elapsed'] < 5000
    assert 'static/extensions/panel-host-test/lib.js' in result['error']
    assert '/cdn-host-test/lib.js' in result['error']
    assert len([url for url in requests if 'static/extensions/panel-host-test/lib.js' in url]) == 1
    assert len([url for url in requests if url.endswith('/cdn-host-test/lib.js')]) == 1



def test_shim_loaded_by_host_under_rewritten_url(page):
    """
    A host may have put es-module-shims on the page under its own route
    without it having run yet, and a second copy would break shim mode.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    path = 'bundled/reactiveesm/es-module-shims@9.9.9/dist/es-module-shims.min.js'
    page.evaluate(f"""async () => {{
        // Stands in for a shim that is on the page but has not run yet.
        const shim = window.importShim
        window.importShim = undefined
        const el = document.createElement('script')
        el.type = 'text/plain'
        el.src = '/host-lib/{path}'
        document.head.appendChild(el)
        try {{
            await window.__panel_resources__.ensure_shim('static/extensions/panel/{path}')
        }} finally {{
            window.importShim = shim
        }}
    }}""")
    assert not [url for url in requests if f'static/extensions/panel/{path}' in url]

def test_host_library_of_other_version_not_matched(page):
    """
    The bundled tail carries the version, so a host page that loaded a
    different version of the library does not satisfy the spec.
    """
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/host-lib/**', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='window.hostOldVersion = true',
    ))
    page.route('**/static/extensions/panel/bundled/echarts/host-version-test@2.0.9/**', lambda route: route.fulfill(
        status=200, content_type='text/javascript', body='window.hostNewVersion = true',
    ))
    loaded = page.evaluate("""async () => {
        await new Promise((resolve, reject) => {
            const el = document.createElement('script')
            el.src = '/host-lib/bundled/echarts/host-version-test@2.0.8/dist/lib.min.js'
            el.onload = resolve
            el.onerror = reject
            document.head.appendChild(el)
        })
        await window.__panel_resources__.ensure({
            v: 1, libs: [{name: 'host-version-test', js: [
                'static/extensions/panel/bundled/echarts/host-version-test@2.0.9/dist/lib.min.js',
            ]}],
        })
        return [window.hostOldVersion, window.hostNewVersion]
    }""")
    assert loaded == [True, True]
    assert [url for url in requests if 'host-version-test@2.0.9' in url]


def test_server_stylesheet_falls_back_to_spec_cdn(page):
    serve_component(page, lambda: pn.pane.Markdown('host'))
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.route('**/static/extensions/panel-host-test/**', lambda route: route.fulfill(status=404))
    page.route('**/cdn-host-test/**', lambda route: route.fulfill(
        status=200, content_type='text/css', body=':root { --host-css-test: loaded; }',
    ))
    value = page.evaluate("""async () => {
        await window.__panel_resources__.ensure({
            v: 1,
            css: ['static/extensions/panel-host-test/style.css'],
            cdn: [['static/extensions/panel-host-test/', location.origin + '/cdn-host-test/']],
        })
        return getComputedStyle(document.documentElement).getPropertyValue('--host-css-test').trim()
    }""")
    assert value == 'loaded'
    assert len([url for url in requests if url.endswith('/cdn-host-test/style.css')]) == 1


def test_component_renders_when_host_does_not_serve_extension_routes(page):
    """
    End to end through the Python side: the spec a real component gets in
    `server` mode has to carry the CDN map, or nothing loads on a host
    that does not serve Panel's bundled extension files.
    """
    from panel.io.resources import CDN_DIST, DIST_DIR

    def serve_dist(route):
        path = DIST_DIR / route.request.url[len(CDN_DIST):].split('?')[0]
        if path.is_file():
            route.fulfill(status=200, path=path)
        else:
            route.fulfill(status=404)

    responses = []
    page.on('response', lambda response: responses.append((response.url, response.status)))
    page.route('**/static/extensions/panel/bundled/**', lambda route: route.fulfill(status=404))
    page.route(f'{CDN_DIST}**', serve_dist)

    def app():
        extension()
        return _katex()

    msgs, _ = serve_component(page, app)

    expect(page.locator('.katex').first).to_be_visible()
    cdn_ok = [
        url for url, status in responses
        if status == 200 and url.startswith(f'{CDN_DIST}bundled/katex/')
    ]
    assert any(url.split('?')[0].endswith('.js') for url in cdn_ok)
    assert any(url.split('?')[0].endswith('.css') for url in cdn_ok)
    assert page.evaluate(
        '(prefix) => Array.from(document.styleSheets).some('
        's => s.href && s.href.startsWith(prefix) && s.href.split("?")[0].endsWith(".css"))',
        f'{CDN_DIST}bundled/katex/',
    )


def test_library_not_loaded_until_module_exports_assigned(page):
    def app():
        extension()
        return pn.pane.Markdown('text')

    serve_component(page, app)

    loaded = page.evaluate("""() => {
        window.PanelTestLib = {}
        const lib = {
            name: 'panel-test-lib',
            probe: {global: 'PanelTestLib'},
            modules: [
                {url: 'https://example.com/lib.js', export: 'PanelTestLib'},
                {url: 'https://example.com/plugin.js', export: 'PanelTestPlugin'},
            ],
        }
        const before = window.__panel_resources__.loaded(lib)
        window.PanelTestPlugin = () => {}
        const after = window.__panel_resources__.loaded(lib)
        return [before, after]
    }""")

    assert loaded == [False, True]
