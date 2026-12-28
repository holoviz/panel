import base64
import gc
import os
import re
import weakref

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from urllib.parse import urljoin

import bokeh
import param
import pytest

from bokeh.document import Document
from bokeh.models import GlobalImportedStyleSheet, ImportedStyleSheet
from bokeh.settings import _Unset, settings
from packaging.version import Version

from panel.config import config, panel_extension as extension
from panel.custom import JSComponent, _BundledJSComponent
from panel.io.resources import (
    CDN_DIST, DIST_DIR, JS_RESOURCES, JS_VERSION, PANEL_DIR, Resources,
    bundle_resources, component_resource_path, get_resource_mode,
    imported_stylesheet, module_tags, resolve_custom_path,
    resolve_resource_cdn, resolve_stylesheet, set_resource_mode,
    stylesheet_scope,
)
from panel.io.server import server_html_page_for_session
from panel.io.state import set_curdoc, state
from panel.layout import (
    FloatPanel, GridStack, Row, Swipe,
)
from panel.models.tabulator import TABULATOR_VERSION
from panel.pane import (
    DeckGL, ECharts, Perspective, Vizzu, VTKVolume,
)
from panel.theme.native import Native
from panel.util import edit_readonly
from panel.widgets import (
    Button, CodeEditor, CodeMirror, CodeMirrorDiff, FileDropper, Gauge,
    Terminal,
)
from panel.widgets.debugger import DebuggerButtons
from panel.widgets.file_dropper import FILEPOND_PACKAGES

from ..conftest import TEST_DIR

bokeh_version = Version(bokeh.__version__)
if bokeh_version.is_devrelease or bokeh_version.is_prerelease:
    bk_prefix = 'dev'
else:
    bk_prefix = 'release'

def test_resolve_custom_path_relative_input():
    assert resolve_custom_path(Button, 'button.py') == (PANEL_DIR / 'widgets' / 'button.py')

def test_resolve_custom_path_relative_input_relative_to():
    assert str(resolve_custom_path(Button, 'button.py', relative=True)) == 'button.py'

def test_resolve_custom_path_relative_level_up_input():
    assert resolve_custom_path(Button, '../reactive.py') == (PANEL_DIR / 'reactive.py')

def test_resolve_custom_path_relative_input_level_up_relative_to():
    assert str(resolve_custom_path(Button, '../reactive.py', relative=True)) == f'..{os.path.sep}reactive.py'

def test_resolve_custom_path_abs_input():
    assert resolve_custom_path(Button, (PANEL_DIR / 'widgets' / 'button.py')) == (PANEL_DIR / 'widgets' / 'button.py')

def test_resolve_custom_path_abs_input_relative_to():
    assert str(resolve_custom_path(Button, (PANEL_DIR / 'widgets' / 'button.py'), relative=True)) == 'button.py'

def test_module_tags_pairs_exports_in_place():
    """
    A module with an export wrapper must not also get a bare module tag, and
    must keep the position it had, since that is its execution order.
    """
    tags = module_tags(
        ['perspective.js', 'perspective-viewer.js', 'datagrid.js'],
        {'perspective': 'perspective.js', 'perspective_viewer': 'perspective-viewer.js'}
    )
    assert tags == [
        ('perspective.js', 'perspective'),
        ('perspective-viewer.js', 'perspective_viewer'),
        ('datagrid.js', None),
    ]

def test_module_tags_appends_unlisted_exports():
    assert module_tags(['a.js'], {'B': 'b.js'}) == [('a.js', None), ('b.js', 'B')]

def test_render_js_emits_one_tag_per_module(document):
    resources = Resources(mode='cdn')
    with set_resource_mode('cdn'), set_curdoc(document):
        modules = ('filedropper', 'modal')
        extension(*modules)
        assert 'modal' in extension._loaded_extensions
        assert 'filedropper' not in extension._loaded_extensions
        rendered = resources.render_js
        tags = module_tags(resources.js_modules, resources.js_module_exports)
        assert tags
        for url, name in tags:
            assert rendered.count(f'src="{url}"') == (0 if name else 1)
            assert rendered.count(f'from "{url}"') == (1 if name else 0)

@pytest.mark.parametrize('url', [
    'static/extensions/panel/bundled/filedropper/filepond.esm.min.js',
    '../static/extensions/panel/bundled/filedropper/filepond.esm.min.js',
    '/user/foo/panel-preview/static/extensions/panel/bundled/filedropper/filepond.esm.min.js',
    'https://cdn.holoviz.org/panel/dist/bundled/filedropper/filepond.esm.min.js',
])
def test_module_import_specifier_resolves_like_a_src(url):
    """
    Panel emits resource urls relative to the page, which is what lets a
    prefixed server or a reverse proxy work without being told the prefix. An
    import specifier does not resolve like a ``src`` though: without a scheme,
    ``/``, ``./`` or ``../`` it is a bare package name only an import map can
    resolve. So the wrapper has to add ``./`` to the urls that lack one and to
    no others, and must land where the equivalent ``src`` would.
    """
    rendered = JS_RESOURCES.render(
        js_raw=[], js_files=[], js_modules=[(url, 'FilePond')], hashes={}
    )
    specifier = re.search(r'import \* as ns from "([^"]+)"', rendered).group(1)

    assert re.match(r'[a-z][a-z0-9+.-]*:|/|\.\.?/', specifier)
    page = 'http://localhost:5006/prefix/subpath/app'
    assert urljoin(page, specifier) == urljoin(page, url)

def test_resources_cdn():
    resources = Resources(mode='cdn', minified=True)
    assert resources.js_raw == ['Bokeh.set_log_level("info");']
    assert resources.js_files == [
        f'https://cdn.holoviz.org/panel/{JS_VERSION}/dist/bundled/reactiveesm/es-module-shims@^1.10.0/dist/es-module-shims.min.js',
        f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-{bokeh_version}.min.js',
        f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-gl-{bokeh_version}.min.js',
        f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-widgets-{bokeh_version}.min.js',
        f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-tables-{bokeh_version}.min.js',
        f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-mathjax-{bokeh_version}.min.js',
    ]


def _uses_bokeh_tables(bundle):
    return any('bokeh-tables' in str(url) for url in bundle.js_files)

def test_bundle_resources_tabulator_skips_bokeh_tables(document, comm, monkeypatch):
    pd = pytest.importorskip('pandas')
    from panel.widgets import Tabulator
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = Tabulator(pd.DataFrame({'a': [1, 2]})).get_root(document, comm)
    assert not _uses_bokeh_tables(bundle_resources([model], Resources(mode='cdn')))

def test_bundle_resources_nested_datatable_loads_bokeh_tables(document, comm, monkeypatch):
    from bokeh.models import DataTable

    from panel.layout import Column
    from panel.pane import Bokeh
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = Column(Bokeh(DataTable())).get_root(document, comm)
    assert _uses_bokeh_tables(bundle_resources([model], Resources(mode='cdn')))

def test_bundle_resources_tables_extension_loads_bokeh_tables(document, comm, monkeypatch):
    monkeypatch.setattr(extension, '_loaded_extensions', ['bokeh-tables'])
    model = Button().get_root(document, comm)
    assert _uses_bokeh_tables(bundle_resources([model], Resources(mode='cdn')))

def test_bundle_resources_notebook_loads_bokeh_tables(monkeypatch):
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    assert _uses_bokeh_tables(bundle_resources(None, Resources(mode='cdn')))


def test_notebook_resources_without_jupyter_endpoint_keep_cdn():
    """
    Embedders such as nteract render with notebook=True but have no Jupyter
    server serving Panel's endpoint, so CDN urls must stay untouched.
    """
    resource = f'{CDN_DIST}bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    assert Resources(mode='cdn', notebook=True).adjust_paths([resource]) == [resource]


def test_notebook_resources_respect_jupyterhub_base_url(jupyter_endpoint):
    resource = f'{CDN_DIST}bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    with edit_readonly(state):
        state.base_url = '/user/alice/'
    try:
        resolved = Resources(mode='cdn', notebook=True).adjust_paths([resource])
    finally:
        with edit_readonly(state):
            state.base_url = '/'

    assert resolved == [
        f'/user/alice/panel-preview/static/extensions/panel/bundled/datatabulator/'
        f'tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    ]


def test_notebook_resources_do_not_double_render_endpoint_root(jupyter_endpoint):
    """
    The render endpoint sets `rel_path` to its own `panel-preview` root
    already, so it must not be appended a second time on top of
    `base_url`, which the render endpoint also includes it in.
    """
    resource = f'{CDN_DIST}bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    with edit_readonly(state):
        state.base_url = '/user/alice/panel-preview/'
        state.rel_path = '/user/alice/panel-preview'
    try:
        resolved = Resources(mode='cdn', notebook=True).adjust_paths([resource])
    finally:
        with edit_readonly(state):
            state.base_url = '/'
            state.rel_path = ''

    assert resolved == [
        f'/user/alice/panel-preview/static/extensions/panel/bundled/datatabulator/'
        f'tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    ]


def test_resources_server_absolute():
    resources = Resources(mode='server', absolute=True, minified=True)
    assert resources.js_raw == ['Bokeh.set_log_level("info");']
    assert resources.js_files == [
        'http://localhost:5006/static/extensions/panel/bundled/reactiveesm/es-module-shims@^1.10.0/dist/es-module-shims.min.js',
        'http://localhost:5006/static/js/bokeh.min.js',
        'http://localhost:5006/static/js/bokeh-gl.min.js',
        'http://localhost:5006/static/js/bokeh-widgets.min.js',
        'http://localhost:5006/static/js/bokeh-tables.min.js',
        'http://localhost:5006/static/js/bokeh-mathjax.min.js'
    ]

def test_resources_server():
    resources = Resources(mode='server', minified=True)
    assert resources.js_raw == ['Bokeh.set_log_level("info");']
    assert resources.js_files == [
        'static/extensions/panel/bundled/reactiveesm/es-module-shims@^1.10.0/dist/es-module-shims.min.js',
        'static/js/bokeh.min.js',
        'static/js/bokeh-gl.min.js',
        'static/js/bokeh-widgets.min.js',
        'static/js/bokeh-tables.min.js',
        'static/js/bokeh-mathjax.min.js'
    ]

def test_resources_config_css_files(document):
    resources = Resources(mode='cdn')
    with set_curdoc(document):
        config.css_files = [Path(__file__).parent.parent / 'assets' / 'custom.css']
        assert resources.css_raw == ['/* Test */\n']

def test_resources_model_server(document):
    resources = Resources(mode='server')
    with set_resource_mode('server'):
        with set_curdoc(document):
            extension('tabulator')
            assert resources.js_files[1:3] == [
                f'static/extensions/panel/bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js',
                'static/extensions/panel/bundled/datatabulator/luxon/build/global/luxon.min.js',
            ]
            assert resources.css_files == [
                f'static/extensions/panel/bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/css/tabulator_simple.min.css?v={JS_VERSION}'
            ]

def test_resources_model_cdn(document):
    resources = Resources(mode='cdn')
    with set_resource_mode('cdn'):
        with set_curdoc(document):
            extension('tabulator')
            assert resources.js_files[1:3] == [
                f'{CDN_DIST}bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js',
                f'{CDN_DIST}bundled/datatabulator/luxon/build/global/luxon.min.js',
            ]
            assert resources.css_files == [
                f'{CDN_DIST}bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/css/tabulator_simple.min.css'
            ]

def test_resources_model_inline(document):
    resources = Resources(mode='inline')
    with set_resource_mode('inline'):
        with set_curdoc(document):
            extension('tabulator')
            tabulator_jsfile = f'bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
            luxon_jsfile = 'bundled/datatabulator/luxon/build/global/luxon.min.js'
            tabulator_cssfile = f'bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/css/tabulator_simple.min.css'
            assert resources.js_raw[-2:] == [
                (DIST_DIR / tabulator_jsfile).read_text(encoding='utf-8'),
                (DIST_DIR / luxon_jsfile).read_text(encoding='utf-8'),
            ]
            assert resources.css_raw == [(DIST_DIR / tabulator_cssfile).read_text(encoding='utf-8')]

def test_resources_reactive_html_server(document):
    with set_resource_mode('server'), set_curdoc(document):
        extension('notifications')
        resources = Resources(mode='server')
        base = 'static/extensions/panel/bundled/notificationarea/notyf@3'
        assert f'{base}/notyf.min.js' in resources.js_files
        assert f'{base}/notyf.min.css?v={JS_VERSION}' in resources.css_files


def test_resources_reactive_html_cdn(document):
    with set_resource_mode('cdn'), set_curdoc(document):
        extension('notifications')
        resources = Resources(mode='cdn')
        base = f'{CDN_DIST}bundled/notificationarea/notyf@3'
        assert f'{base}/notyf.min.js' in resources.js_files
        assert f'{base}/notyf.min.css' in resources.css_files


def test_resources_reactive_html_inline(document):
    with set_resource_mode('inline'), set_curdoc(document):
        extension('notifications')
        resources = Resources(mode='inline')
        base = DIST_DIR / 'bundled/notificationarea/notyf@3'
        assert (base / 'notyf.min.js').read_text(encoding='utf-8') in resources.js_raw
        assert (base / 'notyf.min.css').read_text(encoding='utf-8') in resources.css_raw


@pytest.mark.parametrize('mode', ['server', 'cdn'])
@pytest.mark.parametrize('autoreload', [False, True])
def test_bundle_preloads_match_server_models(server_document, mode, autoreload):
    with set_resource_mode(mode), config.set(autoreload=autoreload):
        state.rel_path = '../..'
        extension('gridstack', 'vizzu', 'gridstack')
        grid = GridStack().get_root(server_document)
        vizzu = Vizzu().get_root(server_document)
        html = server_html_page_for_session(
            Mock(document=server_document), Resources(mode=mode), 'App', token='test',
            template='{% block js_resources %}{{ bokeh_js }}{% endblock %}',
        )
    head = html.split('</head>')[0]
    wasm = '../../static/extensions/panel/cvizzu.wasm'
    for url in (vizzu.esm, wasm):
        assert head.count(f'<link rel="preload" as="fetch" crossorigin="anonymous" href="{url}">') == 1
    if autoreload:
        assert '?' in vizzu.esm
        assert 'gridstack.bundle.' not in head
    else:
        assert head.count(f'<link rel="preload" as="fetch" crossorigin="anonymous" href="{grid.esm}">') == 1
        assert head.count(f'<link rel="preload" as="style" href="{grid.css_bundle}">') == 1


def test_bundle_declared_before_component_import(server_document, monkeypatch):
    monkeypatch.delitem(extension._bundled, 'swipe')
    extension('swipe')

    class LateSwipe(_BundledJSComponent):
        _bundle = Swipe._bundle

    html = server_html_page_for_session(
        Mock(document=server_document), Resources(mode='server'), 'App', token='test',
    )
    assert 'rel="preload" as="fetch" crossorigin="anonymous" href="./static/extensions/panel/swipe.bundle.js"' in html


@pytest.mark.parametrize('name', ['ace', 'codeeditor'])
def test_codeeditor_alias_preloads_codemirror(server_document, name):
    with config.set(_bundle_preloads=[]):
        extension(name)
        html = server_html_page_for_session(
            Mock(document=server_document), Resources(mode='server'), 'App', token='test',
        )
    assert 'rel="preload" as="fetch" crossorigin="anonymous" href="./static/extensions/panel/codemirror.bundle.js"' in html


def test_bundle_preloads_inherit_module_declarations():
    with config.set(_bundle_preloads=[]):
        extension('swipe')
        with set_curdoc(Document()):
            extension('vizzu')
            assert set(config._bundle_preloads) == {'swipe', 'vizzu'}
        with set_curdoc(Document()):
            assert set(config._bundle_preloads) == {'swipe'}


@pytest.mark.parametrize('mode', ['inline', 'server'])
def test_no_bundle_preloads_for_inline_or_notebook(server_document, mode):
    if mode == 'server':
        server_document.session_context.server_context = None
    extension('vizzu')
    html = server_html_page_for_session(
        Mock(document=server_document), Resources(mode=mode), 'App', token='test',
    )
    assert 'rel="preload"' not in html


@pytest.mark.parametrize('autoreload', [False, True])
@pytest.mark.parametrize('component', [DeckGL, Perspective, Vizzu, VTKVolume])
def test_bundled_component_server(component, server_document, autoreload):
    with config.set(autoreload=autoreload):
        model = component().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm.split('?')[0] == f'./static/extensions/panel/{component._bundle.name}'
    if component is DeckGL:
        assert model.css_bundle.split('?')[0] == 'static/extensions/panel/deckgl.bundle.css'
    assert not model.importmap
    assert 'files' not in model.data.esm_constants


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
@pytest.mark.parametrize('component', [Perspective, Vizzu])
def test_bundled_component_save(component, mode, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    output = StringIO()
    Row(component(), component()).save(output, resources=mode)
    html = output.getvalue()
    assert (f'{CDN_DIST}{component._bundle.name}' in html) == (mode == 'cdn')
    for name in component._bundle_files:
        encoded = base64.b64encode((DIST_DIR / name).read_bytes()).decode('ascii')
        assert html.count(encoded) == (1 if mode == 'inline' else 0)
    assert f'/panel-preview/static/extensions/panel/{component._bundle.name}' not in html
    assert 'vizzu@' not in html
    assert '/bundled/perspective/' not in html
    if mode == 'cdn':
        assert '@perspective-dev/' not in html
        assert len(html) < 50_000


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_vtk_save(mode, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    output = StringIO()
    VTKVolume().save(output, resources=mode)
    html = output.getvalue()
    assert (f'{CDN_DIST}vtk.bundle.js' in html) == (mode == 'cdn')
    assert ('vtkOpenGLRenderWindow' in html) == (mode == 'inline')
    assert '/panel-preview/static/extensions/panel/vtk.bundle' not in html


@pytest.mark.parametrize('component', [DeckGL, ECharts, Gauge, Perspective, Vizzu, VTKVolume])
def test_pyodide_without_local_bundle(component, document, monkeypatch, tmp_path):
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))
    monkeypatch.setattr('panel.custom.DIST_DIR', tmp_path)
    monkeypatch.setattr(component._bundle_owner(), '_bundle', tmp_path / component._bundle.name)

    class Custom(component):
        __abstract = True  # Keep the test subclass out of automatic pane selection.

    with set_resource_mode('cdn'):
        model = Custom().get_root(document)
    assert model.bundle == 'url'
    assert model.class_name == component.__name__
    assert model.esm == f'{CDN_DIST}{component._bundle.name}'
    if component is DeckGL:
        assert model.css_bundle == f'{CDN_DIST}deckgl.bundle.css'
    assert not model.importmap


@pytest.mark.parametrize('component', [DeckGL, Perspective, Vizzu, VTKVolume])
def test_bundled_component_files_notebook(component, document, comm, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    with config.set(inline=False):
        model = component().get_root(document, comm)
    assert model.bundle == 'url'
    assert model.esm == f'/panel-preview/static/extensions/panel/{component._bundle.name}'
    if component is DeckGL:
        assert model.css_bundle == '/panel-preview/static/extensions/panel/deckgl.bundle.css'
    assert 'files' not in model.data.esm_constants


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
@pytest.mark.parametrize('gl', [False, True])
def test_echarts_save(mode, gl, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    output = StringIO()
    option = {'grid3D': {}} if gl else {'title': {'text': '2D'}}
    Row(Gauge(), ECharts(), ECharts(option), ECharts(option)).save(output, resources=mode)
    html = output.getvalue()
    assert (f'{CDN_DIST}echarts.bundle.js' in html) == (mode == 'cdn')
    assert ('--x_x--0_0--' in html) == (mode == 'inline')
    plugin = base64.b64encode((DIST_DIR / 'echarts-gl.js').read_bytes()).decode('ascii')
    assert html.count(plugin) == (1 if gl and mode == 'inline' else 0)


def test_echarts_notebook(document, comm, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    with config.set(inline=False):
        model = ECharts({'grid3D': {}}).get_root(document, comm)
    assert model.bundle == 'url'
    assert model.esm == '/panel-preview/static/extensions/panel/echarts.bundle.js'
    assert model.data._gl
    assert not model.importmap


@pytest.mark.parametrize('autoreload', [False, True])
def test_optional_bundle_file(document, autoreload):
    with set_resource_mode('inline'), config.set(autoreload=autoreload):
        pane = ECharts()
        model = pane.get_root(document)
        document.add_root(model)
        assert model.esm.files == {}
        changes = []
        document.on_change(lambda event: changes.append((event.attr, model.data._gl)))
        pane.object = {'grid3D': {}}
        assert ('files', True) in changes
        assert model.esm.files['echarts-gl.js'].startswith('data:text/javascript;base64,')
        assert ECharts({'globe': {}}).get_root(document).esm is model.esm
        assert Gauge().get_root(document).esm is model.esm
        pane.object = {}
        assert not model.data._gl
        assert ECharts().get_root(Document()).esm.files == {}


def test_optional_file_relative_to_resolved_bundle(tmp_path, document):
    class Local(_BundledJSComponent):
        use_plugin = param.Boolean(default=False)
        _bundle = tmp_path / 'original' / 'local.bundle.js'
        _bundle_files = {'plugin.js': ('text/javascript', 'use_plugin')}

        @classmethod
        def _resolve_bundle_path(cls):
            return tmp_path / 'local.bundle.js'

    (tmp_path / 'local.bundle.js').write_text('export function render() {}', encoding='utf-8')
    (tmp_path / 'plugin.js').write_bytes(b'js')
    with set_resource_mode('inline'):
        component = Local()
        model = component.get_root(document)
        component.use_plugin = True
        assert model.esm.files == {'plugin.js': 'data:text/javascript;base64,anM='}


@pytest.mark.parametrize('autoreload', [False, True])
def test_codemirror_server(server_document, autoreload):
    with config.set(autoreload=autoreload):
        model = CodeEditor().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm.split('?')[0] == './static/extensions/panel/codemirror.bundle.js'
    assert not model.importmap


def test_codemirror_notebook(document, comm, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    with config.set(inline=False):
        model = CodeMirrorDiff().get_root(document, comm)
    assert model.bundle == 'url'
    assert model.esm == '/panel-preview/static/extensions/panel/codemirror.bundle.js'
    assert not model.importmap


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_codemirror_save(mode, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    output = StringIO()
    Row(CodeEditor(), CodeMirror(keymap='vim'), CodeMirrorDiff(keymap='vim')).save(output, resources=mode)
    html = output.getvalue()
    assert (f'{CDN_DIST}codemirror.bundle.js' in html) == (mode == 'cdn')
    for keymap in ('vim', 'emacs'):
        plugin = base64.b64encode((DIST_DIR / f'codemirror/chunks/{keymap}.js').read_bytes()).decode('ascii')
        assert html.count(plugin) == int(keymap == 'vim' and mode == 'inline')
    assert 'ace-builds@' not in html


def test_codemirror_inline_keymap_update(document):
    with set_resource_mode('inline'):
        widget = CodeMirror()
        model = widget.get_root(document)
        assert not model.esm.files
        widget.language = 'ace/mode/py'
        assert set(model.esm.files) == {'codemirror/chunks/lang-python.js'}
        widget.keymap = 'emacs'
        assert model.esm.files['codemirror/chunks/emacs.js'].startswith('data:text/javascript;base64,')
        assert CodeEditor().get_root(document).esm is model.esm
        assert 'codemirror/chunks/emacs.js' not in CodeMirror().get_root(Document()).esm.files


def test_codemirror_lite(document, monkeypatch, tmp_path):
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))
    monkeypatch.setattr('panel.custom.DIST_DIR', tmp_path)
    monkeypatch.setattr(CodeMirror._bundle_owner(), '_bundle', tmp_path / 'codemirror.bundle.js')

    class CustomEditor(CodeMirror):
        pass

    with set_resource_mode('cdn'):
        model = CustomEditor().get_root(document)
    assert model.bundle == 'url'
    assert model.esm == f'{CDN_DIST}codemirror.bundle.js'
    assert not model.importmap


def test_perspective_inline_notebook(document, comm):
    with config.set(inline=True):
        first = Perspective().get_root(document, comm)
        second = Perspective().get_root(document, comm)
    assert first.esm is second.esm
    assert first.esm.files.keys() == Perspective._bundle_files.keys()


def test_inline_bundle_cache_releases_document():
    doc = Document()
    esm = Perspective._bundle.read_text(encoding='utf-8')
    doc.add_root(Perspective._bundle_esm(doc, 'inline', esm, Perspective()._get_properties(doc)['data']))
    reference = weakref.ref(doc)
    del doc
    gc.collect()
    assert reference() is None


def test_inline_bundle_files(tmp_path, document):
    class Local(_BundledJSComponent):
        _bundle = tmp_path / 'local.bundle.js'
        _bundle_files = {'a.wasm': 'application/wasm', 'b.js': 'text/javascript'}
        _constants = {'title': 'Chart'}

    Local._bundle.write_text('export function render() {}', encoding='utf-8')
    wasm = tmp_path / 'a.wasm'
    wasm.write_bytes(b'first')
    (tmp_path / 'b.js').write_bytes(b'js')
    with set_resource_mode('inline'):
        model = Local().get_root(document)
        assert model.data.esm_constants == {'title': 'Chart'}
        assert model.esm.files == {
            'a.wasm': 'data:application/wasm;base64,Zmlyc3Q=',
            'b.js': 'data:text/javascript;base64,anM=',
        }
        assert Local().get_root(document).esm is model.esm
        assert Local().get_root(Document()).esm is not model.esm
        mtime = wasm.stat().st_mtime + 1
        wasm.write_bytes(b'second')
        os.utime(wasm, (mtime, mtime))
        assert Local().get_root(document).esm.files['a.wasm'].endswith('c2Vjb25k')


def test_swipe_server(server_document):
    model = Swipe().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm == './static/extensions/panel/swipe.bundle.js'
    assert model.css_bundle is None


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_swipe_save(mode):
    output = StringIO()
    Swipe().save(output, resources=mode)
    html = output.getvalue()
    assert (f'{CDN_DIST}swipe.bundle.js' in html) == (mode == 'cdn')
    assert ('swipe-container' in html) == (mode == 'inline')
    assert 'swipe.bundle.css' not in html


def test_filedropper_server(server_document):
    model = FileDropper().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm == './static/extensions/panel/filedropper.bundle.js'
    assert model.css_bundle == 'static/extensions/panel/filedropper.bundle.css'
    resources = Resources(mode='server')
    assert not any('filepond' in url for url in resources.js_files + resources.css_files)


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_filedropper_save(mode):
    output = StringIO()
    FileDropper().save(output, resources=mode)
    html = output.getvalue()
    for suffix in ('js', 'css'):
        assert (f'{CDN_DIST}filedropper.bundle.{suffix}' in html) == (mode == 'cdn')
    for marker in ('Drop your files', '.filepond--image-preview-wrapper', '.filepond--pdf-preview-wrapper'):
        assert (marker in html) == (mode == 'inline')
    assert 'filepond@' not in html


def test_filedropper_source(document, tmp_path):
    class SourceFileDropper(FileDropper):
        _bundle = tmp_path / 'missing.bundle.js'

    model = SourceFileDropper().get_root(document)
    assert model.bundle is None
    assert model.importmap['imports'] == {
        pkg: f'https://esm.sh/{pkg}@{version}' for pkg, version in FILEPOND_PACKAGES.items()
    }
    for pkg in ('filepond', 'filepond-plugin-image-preview', 'filepond-plugin-pdf-preview'):
        url = f'{config.npm_cdn}/{pkg}@{FILEPOND_PACKAGES[pkg]}/dist/{pkg}.css'
        assert f'@import url("{url}");' in model.css_bundle


def test_floatpanel_server(server_document):
    extension('floatpanel')
    model = FloatPanel().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm == './static/extensions/panel/floatpanel.bundle.js'
    assert model.css_bundle == f'./static/extensions/panel/floatpanel.bundle.css?v={JS_VERSION}'
    resources = Resources(mode='server')
    assert not any('jspanel' in url for url in resources.js_files + resources.css_files)


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_floatpanel_save(mode):
    output = StringIO()
    FloatPanel().save(output, resources=mode)
    html = output.getvalue()
    for suffix in ('js', 'css'):
        assert (f'{CDN_DIST}floatpanel.bundle.{suffix}' in html) == (mode == 'cdn')
    assert ('jsPanel-titlebar' in html) == (mode == 'inline')
    assert 'jspanel4@' not in html


@pytest.mark.parametrize('mode', ['server', 'inline'])
def test_overlapping_server_resource_modes(monkeypatch, mode):
    monkeypatch.setattr('panel.io.resources.RESOURCE_MODE', 'cdn')
    monkeypatch.setattr(settings.resources, '_user_value', _Unset)
    monkeypatch.setenv('BOKEH_RESOURCES', 'inline')
    entered, finish = Event(), Event()

    def render():
        with set_resource_mode('server'):
            entered.set()
            assert finish.wait(5)
            return settings.resources(), get_resource_mode()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with set_resource_mode(mode):
            future = pool.submit(render)
            assert entered.wait(5)
        finish.set()
        active_modes = future.result()
    assert settings.resources() == 'inline'
    assert get_resource_mode() == 'cdn'
    assert active_modes == ('server', 'server')


@pytest.mark.parametrize('component', [Terminal, DebuggerButtons])
def test_terminal_server(server_document, component):
    extension('terminal')
    model = component().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm == './static/extensions/panel/terminal.bundle.js'
    assert model.css_bundle == 'static/extensions/panel/terminal.bundle.css'
    assert not model.importmap
    resources = Resources(mode='server')
    assert not any('xterm' in url for url in resources.js_files + resources.css_files)


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
@pytest.mark.parametrize('component', [Terminal, DebuggerButtons])
def test_terminal_save(mode, component):
    output = StringIO()
    component().save(output, resources=mode)
    html = output.getvalue()
    for suffix in ('js', 'css'):
        assert (f'{CDN_DIST}terminal.bundle.{suffix}' in html) == (mode == 'cdn')
    assert ('terminal-container' in html) == (mode == 'inline')
    assert ('.xterm-screen' in html) == (mode == 'inline')


def test_gridstack_server(server_document):
    extension('gridstack')
    model = GridStack().get_root(server_document)
    assert model.bundle == 'url'
    assert model.esm == './static/extensions/panel/gridstack.bundle.js'
    assert model.css_bundle == 'static/extensions/panel/gridstack.bundle.css'
    resources = Resources(mode='server')
    assert not any('gridstack' in url for url in resources.js_files + resources.css_files)


@pytest.mark.parametrize('component', [DebuggerButtons, FileDropper, FloatPanel, GridStack, Terminal])
def test_bundled_component_notebook(document, comm, monkeypatch, jupyter_endpoint, component):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    with config.set(inline=False):
        model = component().get_root(document, comm)
    assert model.bundle == 'url'
    prefix = f'/panel-preview/static/extensions/panel/{component._bundle.stem}'
    assert model.esm == f'{prefix}.js'
    assert model.css_bundle == f'{prefix}.css'


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
@pytest.mark.parametrize('inline', [True, False])
def test_gridstack_save(mode, inline, monkeypatch, jupyter_endpoint):
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    output = StringIO()
    with config.set(inline=inline):
        GridStack().save(output, resources=mode)
    html = output.getvalue()
    for suffix in ('js', 'css'):
        assert (f'{CDN_DIST}gridstack.bundle.{suffix}' in html) == (mode == 'cdn')
    assert ('--gs-cell-height' in html) == (mode == 'inline')
    assert 'gridstack@' not in html
    assert '/panel-preview/static/extensions/panel/gridstack.bundle' not in html


@pytest.mark.parametrize('inline', [True, False])
@pytest.mark.parametrize(('component', 'marker'), [
    (GridStack, '--gs-cell-height'), (FileDropper, '.filepond--pdf-preview-wrapper'),
])
def test_bundled_component_notebook_inline(document, comm, monkeypatch, jupyter_endpoint, inline, component, marker):
    monkeypatch.setattr(settings.resources, '_user_value', _Unset)
    monkeypatch.setenv('BOKEH_RESOURCES', 'inline')
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', True)
    monkeypatch.setattr('panel.io.resources.RESOURCE_MODE', 'cdn')
    with config.set(inline=inline):
        model = component().get_root(document, comm)
    assert model.bundle != 'url'
    assert model.esm.source == component._bundle.read_text(encoding='utf-8')
    assert marker in model.css_bundle


@pytest.mark.parametrize('mode', ['inline', 'cdn'])
def test_js_only_bundle(document, tmp_path, monkeypatch, mode):
    monkeypatch.setattr('panel.custom.DIST_DIR', tmp_path)

    class JSOnly(_BundledJSComponent):
        _bundle = tmp_path / 'subdir' / 'js-only.bundle.js'
        _esm_externals = ['shared']
        _importmap = {'imports': {'shared': 'https://esm.sh/shared', 'local': 'https://esm.sh/local'}}
        _esm = 'export function render() {}'

    JSOnly._bundle.parent.mkdir()
    JSOnly._bundle.write_text(JSOnly._esm, encoding='utf-8')
    assert JSOnly._render_esm('compiling') == JSOnly._esm
    with set_resource_mode(mode):
        model = JSOnly().get_root(document)
    assert model.importmap == {'imports': {'shared': 'https://esm.sh/shared'}}
    assert model.css_bundle is None
    if mode == 'cdn':
        assert model.esm == f'{CDN_DIST}subdir/js-only.bundle.js'
    else:
        assert model.esm.source == JSOnly._esm


@pytest.mark.parametrize('component', [GridStack, FileDropper])
def test_bundled_component_notebook_cdn(document, comm, monkeypatch, component):
    monkeypatch.delenv('BOKEH_RESOURCES', raising=False)
    monkeypatch.setattr('panel.io.resources.NOTEBOOK_RESOURCES', False)
    monkeypatch.setattr('panel.io.resources.RESOURCE_MODE', 'cdn')
    with config.set(inline=False):
        model = component().get_root(document, comm)
    assert model.bundle == 'url'
    prefix = f'{CDN_DIST}{component.__name__.lower()}.bundle'
    assert model.esm == f'{prefix}.js'
    assert model.css_bundle == f'{prefix}.css'


def test_gridstack_subclass_esm(document):
    class CustomGridStack(GridStack):
        _esm = 'export function render({el}) { el.textContent = "Custom" }'

    model = CustomGridStack().get_root(document)
    assert model.bundle is None
    assert model.esm == CustomGridStack._esm


@pytest.mark.parametrize('layout', [GridStack, FloatPanel])
def test_layout_external_bundle_cdn(document, tmp_path, layout):
    class ExternalLayout(layout):
        _bundle = tmp_path / 'external.bundle.js'

    source = 'export function render() {}'
    ExternalLayout._bundle.write_text(source, encoding='utf-8')
    with set_resource_mode('cdn'):
        model = ExternalLayout().get_root(document)
    assert model.esm.source == source
    assert model.css_bundle is None


def test_floatpanel_source(document, tmp_path):
    class SourceFloat(FloatPanel):
        _bundle = tmp_path / 'missing.bundle.js'

    model = SourceFloat().get_root(document)
    assert model.bundle is None
    assert 'jspanel4' in model.importmap['imports']
    sheets = [s for s in model.stylesheets if isinstance(s, ImportedStyleSheet) and 'jspanel.min.css' in s.url]
    assert {type(s) for s in sheets} == {ImportedStyleSheet, GlobalImportedStyleSheet}


def test_gridstack_source(document, tmp_path):
    class SourceGrid(GridStack):
        _bundle = tmp_path / 'missing.bundle.js'

    model = SourceGrid().get_root(document)
    assert model.bundle is None
    assert model.importmap['imports']['gridstack'].startswith('https://esm.sh/gridstack@14.')
    assert 'from "gridstack"' in model.esm
    assert 'gridstack.min.css' in model.css_bundle


def test_resources_design_server(document):
    resources = Resources(mode='server')
    with set_resource_mode('server'):
        with set_curdoc(document):
            extension(design='bootstrap')
            assert resources.js_files[-1:] == [
                f'static/extensions/panel/bundled/bootstrap5/js/bootstrap.bundle.min.js?v={JS_VERSION}'
            ]

def test_resources_design_cdn(document):
    resources = Resources(mode='cdn')
    with set_resource_mode('cdn'):
        with set_curdoc(document):
            extension(design='bootstrap')
            assert resources.js_files[-1:] == [
                f'{CDN_DIST}bundled/bootstrap5/js/bootstrap.bundle.min.js'
            ]

def test_resources_design_inline(document):
    resources = Resources(mode='inline')
    with set_resource_mode('inline'):
        with set_curdoc(document):
            extension(design='bootstrap')
            assert resources.js_raw[-1:] == [
                (DIST_DIR / 'bundled/bootstrap5/js/bootstrap.bundle.min.js').read_text(encoding='utf-8')
            ]

def test_resolve_stylesheet_long_css():
    cls = Native
    stylesheet="""
.styled-button {
    display: inline-block;
    padding: 10px 20px;
    font-size: 16px;
    font-weight: bold;
    text-align: center;
    text-decoration: none;
    background-color: #4CAF50;
    color: white;
    border: none;
    border-radius: 5px;
    cursor: pointer;
    transition: background-color 0.3s;
}

.styled-button:hover {
    background-color: #45a049;
}
"""
    assert resolve_stylesheet(cls, stylesheet, "_stylesheets")==stylesheet

def test_resources_global_loading_indicator_server():
    nspinners = len(config.param['loading_spinner'].objects)
    resources = Resources(mode='server')
    with config.set(global_loading_spinner=True):
        assert len(resources.css_raw) == 2
        assert resources.css_raw[0].count('static/extensions/panel/assets') == nspinners

def test_resources_global_loading_indicator_cdn():
    nspinners = len(config.param['loading_spinner'].objects)
    resources = Resources(mode='cdn')
    with config.set(global_loading_spinner=True):
        assert len(resources.css_raw) == 2
        assert resources.css_raw[0].count('https://cdn.holoviz.org/panel/') == nspinners
        assert resources.css_raw[0].count('/dist/assets/') == nspinners

def test_component_resource_path_ext_dir():
    assert component_resource_path(
        Button, '_stylesheets', DIST_DIR / 'css' / 'button.css'
    ) == 'static/extensions/panel/css/button.css'

def test_component_resource_path_ext_dir_rel_path():
    with edit_readonly(state):
        with state.param.update(_rel_path='..'):
            assert component_resource_path(
                Button, '_stylesheets', DIST_DIR / 'css' / 'button.css'
            ) == '../static/extensions/panel/css/button.css'

def test_resolve_resource_cdn(panel_test_cdn):
    assert resolve_resource_cdn(TEST_DIR / 'assets' / 'custom.css') == 'https://panel-test.holoviz.org/assets/custom.css'

def test_resolve_resource_cdn_custom_esm(panel_test_cdn):

    class CustomESM(JSComponent):

        __css__ = [str(TEST_DIR / 'assets' / 'custom.css')]

    resources = Resources(mode='cdn')

    assert resources.css_files == ['https://panel-test.holoviz.org/assets/custom.css']


def test_notebook_resources_load_bokeh_from_jupyter_endpoint(jupyter_endpoint):
    """
    BokehJS has to come from the endpoint's own static handler, using the
    versioned server urls rather than the CDN urls, whose path depends on
    the release channel and version string.
    """
    js_files = Resources(mode='cdn', notebook=True, minified=True).js_files
    bokeh_files = [url for url in js_files if '/bokeh' in url]

    assert bokeh_files
    assert not any('cdn.bokeh.org' in url for url in js_files)
    for url in bokeh_files:
        assert re.match(r'/panel-preview/static/js/bokeh(-\w+)?\.min\.js\?v=\w+$', url)


def test_notebook_resources_rewrite_extension_paths_to_jupyter_endpoint(jupyter_endpoint):
    resources = Resources(mode='cdn', notebook=True)
    assert resources.adjust_paths(['static/extensions/panel-foo/foo.bundle.js']) == [
        '/panel-preview/static/extensions/panel-foo/foo.bundle.js'
    ]


def test_jupyter_cdn_map(tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    from panel.io.resources import EXTENSION_CDN

    monkeypatch.setitem(extension_dirs, 'panel-foo', tmp_path)
    monkeypatch.setitem(EXTENSION_CDN, tmp_path, 'https://cdn.holoviz.org/panel-foo/v1.0.0')

    cdn_map = dict(Resources(mode='cdn', notebook=True, minified=True).jupyter_cdn_map())

    assert cdn_map['static/extensions/panel/'] == CDN_DIST
    assert cdn_map['static/extensions/panel-foo/'] == 'https://cdn.holoviz.org/panel-foo/v1.0.0/'
    assert cdn_map['static/js/bokeh.min.js'] == f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-{bokeh_version}.min.js'
    assert cdn_map['static/js/bokeh-widgets.min.js'] == f'https://cdn.bokeh.org/bokeh/{bk_prefix}/bokeh-widgets-{bokeh_version}.min.js'


def _uses_bundle(bundle, name):
    return any(name in str(url) for url in bundle.js_files)

def test_bundle_resources_markdown_skips_mathjax(document, comm, monkeypatch):
    from panel.pane import Markdown
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = Markdown('# Title').get_root(document, comm)
    assert not _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-mathjax')

def test_bundle_resources_nested_markdown_math_loads_mathjax(document, comm, monkeypatch):
    from panel.layout import Column
    from panel.pane import Markdown
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = Column(Markdown('Euler $$e^{i\\pi}+1=0$$')).get_root(document, comm)
    assert _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-mathjax')

def test_bundle_resources_html_math_disabled_skips_mathjax(document, comm, monkeypatch):
    from panel.pane import HTML
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = HTML('$$x$$', disable_math=True).get_root(document, comm)
    assert not _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-mathjax')

def test_bundle_resources_html_math_enabled_loads_mathjax(document, comm, monkeypatch):
    from panel.pane import HTML
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = HTML('$$x$$', disable_math=False).get_root(document, comm)
    assert _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-mathjax')

def test_bundle_resources_mathjax_extension_loads_mathjax(document, comm, monkeypatch):
    monkeypatch.setattr(extension, '_loaded_extensions', ['mathjax'])
    model = Button().get_root(document, comm)
    assert _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-mathjax')

def test_bundle_resources_always_loads_bokeh_gl(document, comm, monkeypatch):
    # A plot added after the page loaded cannot render with webgl unless
    # the gl bundle was loaded up front, so it is never pruned.
    from bokeh.plotting import figure

    from panel.layout import Column
    from panel.pane import Bokeh
    monkeypatch.setattr(extension, '_loaded_extensions', [])
    model = Column(Button(), Bokeh(figure())).get_root(document, comm)
    assert _uses_bundle(bundle_resources([model], Resources(mode='cdn')), 'bokeh-gl')

def test_dedupe_template_resources():
    from bokeh.embed.bundle import URL

    from panel.io.resources import Bundle, dedupe_template_resources
    bundle = Bundle(
        js_files=[URL('./static/extensions/panel/bundled/lib/lib.min.js')],
        js_modules=['./static/extensions/panel/bundled/fast/js/fast_design.js'],
        css_files=[URL('https://fonts.googleapis.com/css?family=Open+Sans')],
        js_raw=[], css_raw=[], hashes={},
    )
    template_resources = {
        'js': {
            'lib': f'static/extensions/panel/bundled/lib/lib.min.js?v={JS_VERSION}',
            'other': 'static/extensions/panel/bundled/other/other.js',
        },
        'js_modules': {'fast': 'static/extensions/panel/bundled/fast/js/fast_design.js'},
        'css': {
            'font': '//fonts.googleapis.com/css?family=Open+Sans',
            'roboto': 'https://fonts.googleapis.com/css?family=Roboto',
            'roboto_again': 'https://fonts.googleapis.com/css?family=Roboto',
        },
        'raw_css': ['body {}'],
    }
    assert dedupe_template_resources(template_resources, bundle) == {
        'js': {'other': 'static/extensions/panel/bundled/other/other.js'},
        'js_modules': {},
        'css': {'roboto': 'https://fonts.googleapis.com/css?family=Roboto'},
        'raw_css': ['body {}'],
    }


def test_imported_stylesheet_reuses_document_stylesheet(document):
    url = 'https://example.com/custom.css'
    assert imported_stylesheet(url) is not imported_stylesheet(url)

    with stylesheet_scope(document):
        stylesheet = imported_stylesheet(url)
        assert stylesheet.url == url
        assert imported_stylesheet(url) is not stylesheet
        state._stylesheets[document][url] = stylesheet
        assert imported_stylesheet(url) is stylesheet
    assert imported_stylesheet(url) is not stylesheet

    with stylesheet_scope(Document()):
        assert imported_stylesheet(url) is not stylesheet


def test_imported_stylesheet_skips_stale_document_stylesheet(document):
    url = 'https://example.com/custom.css'
    other = Document()
    attached = ImportedStyleSheet(url=url)
    other.add_root(attached)
    state._stylesheets[document] = {url: attached}
    with stylesheet_scope(document):
        assert imported_stylesheet(url) is not attached

    destroyed = ImportedStyleSheet(url=url)
    destroyed.destroy()
    state._stylesheets[document] = {url: destroyed}
    with stylesheet_scope(document):
        stylesheet = imported_stylesheet(url)
    assert stylesheet is not destroyed
    assert stylesheet.url == url
