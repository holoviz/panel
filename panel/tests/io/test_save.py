import ast
import re
import textwrap
import threading

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from pathlib import Path

import numpy as np
import pytest

from bokeh.io import browser as bk_browser, webdriver as bk_webdriver
from bokeh.resources import CDN, INLINE, Resources
from PIL import Image

import panel as pn
import panel.io.save as save_module

from panel import bind
from panel.config import config
from panel.io.convert import (
    BOKEH_CDN_WHL, BOKEH_VERSION, PANEL_CDN_WHL, PYODIDE_MODULE_URL,
    PYODIDE_PYC_MODULE_URL, PYODIDE_VERSION, script_to_html,
)
from panel.io.resources import CDN_DIST
from panel.io.state import state
from panel.layout import Column
from panel.models.state import State
from panel.models.vega import VegaPlot
from panel.pane import Alert, Vega
from panel.template import (
    BootstrapTemplate, FastGridTemplate, FastListTemplate,
)
from panel.tests.util import hv_available
from panel.widgets import IntSlider

BACKEND_MODULES = {"browser": bk_browser, "webdriver": bk_webdriver}


vega_example = {
    'config': {
        'mark': {'tooltip': None},
        'view': {'height': 300, 'width': 400}
    },
    'data': {'values': [{'x': 'A', 'y': 5},
                        {'x': 'B', 'y': 3},
                        {'x': 'C', 'y': 6},
                        {'x': 'D', 'y': 7},
                        {'x': 'E', 'y': 2}]},
    'mark': 'bar',
    'encoding': {'x': {'type': 'ordinal', 'field': 'x'},
                 'y': {'type': 'quantitative', 'field': 'y'}},
    '$schema': 'https://vega.github.io/schema/vega-lite/v3.2.1.json'
}


def test_save_external():
    sio = StringIO()
    pane = Vega(vega_example)

    pane.save(sio)
    sio.seek(0)
    html = sio.read()
    for js in VegaPlot.__javascript_raw__:
        assert js.replace(config.npm_cdn, f'{CDN_DIST}bundled/vegaplot') in html


def test_pyodide_worker_uses_module_loader():
    """Pyodide 314 requires module workers for converted apps."""
    html, worker = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        runtime='pyodide-worker', prerender=False, compiled=False
    )

    assert "{type: 'module'}" in html
    assert f'import {{ loadPyodide }} from "{PYODIDE_MODULE_URL}"' in worker
    assert 'importScripts' not in worker


def test_pyodide_compiled_worker_uses_module_loader():
    """Compiled Pyodide workers load the matching precompiled module."""
    _, worker = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        runtime='pyodide-worker', prerender=False, compiled=True
    )

    assert f'import {{ loadPyodide }} from "{PYODIDE_PYC_MODULE_URL}"' in worker


def _install_code(source):
    """Extracts the Python code that installs the environment."""
    start = source.rindex('\n', 0, source.index('import micropip')) + 1
    return textwrap.dedent(source[start:source.index('`', start)])


@pytest.mark.parametrize('runtime', ['pyodide', 'pyodide-worker'])
def test_pyodide_falls_back_to_bokeh_from_pypi(runtime):
    """The CDN may not host a wheel for the installed Bokeh release."""
    html, worker = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        requirements=[BOKEH_CDN_WHL, PANEL_CDN_WHL],
        runtime=runtime, prerender=False
    )
    code = _install_code(worker if runtime == 'pyodide-worker' else html)

    ast.parse(code)
    assert f"await micropip.install([{BOKEH_CDN_WHL!r}, {PANEL_CDN_WHL!r}])" in code
    assert f"await micropip.install(['bokeh=={BOKEH_VERSION}', {PANEL_CDN_WHL!r}])" in code


@pytest.mark.parametrize('runtime', ['pyodide', 'pyodide-worker'])
def test_pyodide_without_bokeh_cdn_wheel_has_no_fallback(runtime):
    html, worker = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        requirements=[f'bokeh=={BOKEH_VERSION}', 'panel'],
        runtime=runtime, prerender=False
    )
    code = _install_code(worker if runtime == 'pyodide-worker' else html)

    ast.parse(code)
    assert 'try:' not in code


def test_pyodide_worker_uses_configured_cdn_root():
    """Air-gapped deployments can load Pyodide from a self-hosted CDN."""
    with config.set(pyodide_cdn_root='https://example.com/pyodide/'):
        _, worker = script_to_html(
            StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
            runtime='pyodide-worker', prerender=False, compiled=True
        )

    url = f'https://example.com/pyodide/{PYODIDE_VERSION}/pyc/pyodide.mjs'
    assert f'import {{ loadPyodide }} from "{url}"' in worker
    assert 'cdn.jsdelivr.net' not in worker


def test_pyodide_uses_cdn_root_from_env(monkeypatch):
    # A missing trailing slash must not be glued onto the version
    monkeypatch.setenv('PANEL_PYODIDE_CDN_ROOT', 'https://example.com/pyodide')
    html, _ = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        runtime='pyodide', prerender=False, compiled=False
    )

    url = f'https://example.com/pyodide/{PYODIDE_VERSION}/full/pyodide.js'
    assert f'<script src="{url}" defer></script>' in html
    assert 'cdn.jsdelivr.net/pyodide' not in html


@pytest.mark.parametrize('runtime', ['pyodide', 'pyodide-worker', 'pyscript'])
def test_pyodide_uses_page_loader(runtime):
    html, _ = script_to_html(
        StringIO("import panel as pn\npn.pane.Str('Ready').servable()"),
        runtime=runtime, prerender=True
    )

    assert '<div id="loader" style="display: flex;">' in html
    assert '<body>' in html
    assert '<body class=' not in html


def test_pyodide_template_uses_page_loader():
    html, _ = script_to_html(
        StringIO("import panel as pn\npn.template.BootstrapTemplate(main=['Ready']).servable()"),
        runtime='pyodide-worker', prerender=True
    )

    assert html.count('id="loader"') == 1
    assert '<body class=' not in html


def test_save_inline_resources():
    alert = Alert('# Save test')

    sio = StringIO()
    alert.save(sio, resources='inline')
    sio.seek(0)
    html = sio.read()
    assert 'alert-primary' in html


def test_save_inline_resources_inlines_component_stylesheets():
    import pandas as pd

    from panel.widgets import Tabulator

    sio = StringIO()
    Tabulator(pd.DataFrame({'a': [1, 2, 3]})).save(sio, resources='inline')
    html = sio.getvalue()
    assert '"name":"ImportedStyleSheet"' not in html


def test_save_cdn_resources():
    alert = Alert('# Save test')

    sio = StringIO()
    alert.save(sio, resources='cdn')
    sio.seek(0)
    html = sio.read()
    assert re.findall('https://cdn.holoviz.org/panel/(.*)/dist/panel.min.js', html)


@pytest.mark.parametrize('resources', ['cdn', 'inline'])
@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.parametrize('favicon', [
    pytest.param('favicon.ico', id='relative'),
    pytest.param('https://example.org/favicon.ico', id='url'),
    pytest.param(
        'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
        id='data-uri',
    ),
])
def test_save_custom_favicon(resources, embed, favicon):
    slider = IntSlider(start=0, end=2)
    layout = Column(slider, bind(str, slider))
    template_variables = {'app_favicon': favicon}
    sio = StringIO()

    layout.save(
        sio, title='My report', resources=resources, embed=embed,
        template_variables=template_variables, progress=False,
    )
    html = sio.getvalue()

    assert f'<link rel="icon" href="{favicon}">' in html
    assert html.count('rel="icon"') == 1
    assert f'{CDN_DIST}images/favicon.ico' not in html
    assert '<title>My report</title>' in html
    assert template_variables == {'app_favicon': favicon}
    assert (f'"name":"{State.__qualified_model__}"' in html) is embed


@pytest.mark.parametrize('embed', [False, True])
@pytest.mark.parametrize('favicon', [
    pytest.param('favicon.ico', id='relative'),
    pytest.param('https://example.org/favicon.ico', id='url'),
    pytest.param(
        'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
        id='data-uri',
    ),
])
def test_save_favicon_param(embed, favicon):
    slider = IntSlider(start=0, end=2)
    layout = Column(slider, bind(str, slider))
    template_variables = {'app_favicon': 'ignored.ico'}
    sio = StringIO()

    layout.save(
        sio, title='My report', resources='inline', embed=embed,
        template_variables=template_variables, progress=False,
        favicon=favicon,
    )
    html = sio.getvalue()

    assert f'<link rel="icon" href="{favicon}">' in html
    assert html.count('rel="icon"') == 1
    assert f'{CDN_DIST}images/favicon.ico' not in html
    assert template_variables == {'app_favicon': 'ignored.ico'}


@pytest.mark.parametrize('filename,mime', [
    ('custom.png', 'image/png'),
    ('custom.ico', 'image/x-icon'),
])
def test_save_favicon_local_file_embedded(tmp_path, filename, mime):
    import base64

    icon_bytes = b'fake-icon-bytes'
    icon_path = tmp_path / filename
    icon_path.write_bytes(icon_bytes)
    expected_uri = f'data:{mime};base64,{base64.b64encode(icon_bytes).decode("ascii")}'

    layout = Column('# Report')
    sio = StringIO()
    layout.save(sio, embed=True, resources='inline', progress=False, favicon=icon_path)
    html = sio.getvalue()

    assert f'<link rel="icon" href="{expected_uri}">' in html
    assert html.count('rel="icon"') == 1


@hv_available
def test_static_path_in_holoviews_save(tmpdir):
    import holoviews as hv
    hv.Store.set_current_backend('bokeh')
    plot = hv.Curve(np.random.seed(42))
    res = Resources(mode='server', root_url='/')
    out_file = Path(tmpdir) / 'plot.html'
    hv.save(plot, out_file, resources=res)
    content = out_file.read_text()

    assert 'src="/static/js/bokeh' in content and 'src="static/js/bokeh' not in content


def test_save_template():
    template = BootstrapTemplate(
        title="Hello World",
        sidebar=["# Hello Sidebar"],
        main=['# Hello Main'],
    )

    sio = StringIO()
    template.save(sio)

    sio.seek(0)
    html = sio.read()

    for doc in template._documents:
        for root in doc.roots:
            assert f"data-root-id=\"{root.ref['id']}\"" in html


def _font_links(html):
    return re.findall(r'href="([^"]*fonts\.googleapis\.com[^"]*)"', html)


@pytest.mark.parametrize('template', [FastListTemplate, FastGridTemplate])
@pytest.mark.parametrize('resources', ['cdn', 'inline'])
def test_save_fast_template_single_https_font_link(template, resources):
    sio = StringIO()
    template(title='Fast').save(sio, resources=resources)

    assert _font_links(sio.getvalue()) == ['https://fonts.googleapis.com/css?family=Open+Sans']


def test_save_template_scheme_relative_font_url():
    sio = StringIO()
    FastListTemplate(
        title='Fast', font_url='//fonts.googleapis.com/css?family=Lato'
    ).save(sio)

    assert _font_links(sio.getvalue()) == [
        'https://fonts.googleapis.com/css?family=Open+Sans',
        'https://fonts.googleapis.com/css?family=Lato',
    ]


@pytest.fixture
def screenshots(monkeypatch):
    """Record what save_png hands to Bokeh instead of launching a browser."""
    calls = []

    def fake_screenshot(model, **kwargs):
        calls.append({
            **kwargs,
            "html": {name: module.get_layout_html(model, resources=kwargs["resources"], width=None, height=None)
                     for name, module in BACKEND_MODULES.items()},
            "wait": {name: module._WAIT_SCRIPT for name, module in BACKEND_MODULES.items()},
        })
        return Image.new("RGB", (10, 10))

    monkeypatch.setattr(save_module, "get_screenshot_as_png", fake_screenshot)
    monkeypatch.setattr(state, "webdriver", None)
    monkeypatch.setattr(bk_webdriver.webdriver_control, "create", lambda *a, **k: pytest.fail("Selenium driver created"))
    return calls


@pytest.mark.parametrize("backend", ["argument", "setting"])
def test_save_png_playwright_does_not_need_selenium(screenshots, monkeypatch, backend):
    """Saving a PNG with Bokeh's Playwright backend must not create a Selenium driver."""
    if backend == "argument":
        Alert('Hello').save(BytesIO(), as_png=True, backend='playwright')
    else:
        monkeypatch.setenv("BOKEH_EXPORT_BACKEND", "playwright")
        Alert('Hello').save(BytesIO(), as_png=True)

    assert screenshots[0]["driver"] is None
    assert state.webdriver is None


def test_save_png_uses_state_webdriver(screenshots, monkeypatch):
    """A browser set on state.webdriver (Selenium or Playwright) is passed to Bokeh as is."""
    browser = object()
    monkeypatch.setattr(state, "webdriver", browser)

    Alert('Hello').save(BytesIO(), as_png=True)

    assert screenshots[0]["driver"] is browser


def test_save_png_template_reaches_export_backends(screenshots):
    """Panel's page template and wait script reach Bokeh's per-backend export modules, and are restored after."""
    originals = {name: module.get_layout_html for name, module in BACKEND_MODULES.items()}

    Alert('Hello').save(BytesIO(), as_png=True, backend='playwright')

    for name in BACKEND_MODULES:
        assert "overflow: hidden" in screenshots[0]["html"][name]
        assert screenshots[0]["wait"][name] == save_module._WAIT_SCRIPT
    assert {name: module.get_layout_html for name, module in BACKEND_MODULES.items()} == originals


def test_save_png_concurrent_exports_are_serialized(monkeypatch):
    """Concurrent save_png calls must not overlap: they share one browser and patch Bokeh's export modules."""
    originals = {name: module.get_layout_html for name, module in BACKEND_MODULES.items()}
    first_in, second_in, release = threading.Event(), threading.Event(), threading.Event()
    html = []

    def fake_screenshot(model, **kwargs):
        html.append(bk_webdriver.get_layout_html(model, resources=kwargs["resources"], width=None, height=None))
        if first_in.is_set():
            second_in.set()
        else:
            first_in.set()
            assert release.wait(5)
        return Image.new("RGB", (10, 10))

    monkeypatch.setattr(save_module, "get_screenshot_as_png", fake_screenshot)

    def export(name):
        Alert(name).save(BytesIO(), as_png=True, backend='playwright')

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(export, 'first')
        try:
            assert first_in.wait(5)
            second = pool.submit(export, 'second')
            overlapped = second_in.wait(0.5)
        finally:
            release.set()
            first.result(timeout=5)
        second.result(timeout=5)

    assert not overlapped
    assert len(html) == 2
    assert all("overflow: hidden" in page for page in html)
    assert {name: module.get_layout_html for name, module in BACKEND_MODULES.items()} == originals


@pytest.mark.parametrize('template_cls', [
    pn.template.FastListTemplate,
    pn.template.FastGridTemplate,
    pn.template.BootstrapTemplate,
    pn.template.MaterialTemplate,
    pn.template.VanillaTemplate,
    pn.template.ReactTemplate,
    pn.template.GoldenTemplate,
    pn.template.SlidesTemplate,
])
def test_save_template_inline_resources(tmp_path, template_cls):
    out = tmp_path / f'{template_cls.__name__}.html'
    tmpl = template_cls(title='Offline Test', main=[pn.pane.Markdown('# Hello')])
    tmpl.save(out, resources=INLINE)
    html = out.read_text(encoding='utf-8')

    cdn_links = [
        u for u in re.findall(r'<link\b[^>]*href=["\'](https?://[^"\']+)["\']', html)
        if u.startswith(CDN_DIST) and not u.endswith(('favicon.ico', 'apple-touch-icon.png'))
    ]
    cdn_scripts = [
        u for u in re.findall(r'<script\b[^>]*src=["\'](https?://[^"\']+)["\']', html)
        if u.startswith(CDN_DIST)
    ]
    assert cdn_links == []
    assert cdn_scripts == []
    assert 'data:image/svg+xml;base64,' in html


def test_save_fast_template_inline_rewrites_module_imports(tmp_path):
    out = tmp_path / 'fast_inline.html'
    tmpl = pn.template.FastListTemplate(title='Fast', main=[pn.pane.Markdown('# Hello')])
    tmpl.save(out, resources=INLINE)
    html = out.read_text(encoding='utf-8')

    assert 'window.fastDesignProvider' in html
    assert 'data:text/javascript;base64,' in html
    assert '../../@microsoft/fast-components' not in html
    # External third-party font stylesheets remain linked
    assert 'https://fonts.googleapis.com/' in html


def test_save_fast_template_cdn_unchanged(tmp_path):
    out = tmp_path / 'fast_cdn.html'
    tmpl = pn.template.FastListTemplate(title='Fast CDN', main=[pn.pane.Markdown('# Hello')])
    tmpl.save(out, resources=CDN)
    html = out.read_text(encoding='utf-8')

    assert f'{CDN_DIST}bundled/fastbasetemplate/fast.css' in html
    assert f'{CDN_DIST}bundled/fast/js/fast_design.js' in html


def test_save_design_fast_inline_resources(tmp_path):
    out = tmp_path / 'design_fast.html'
    with pn.config.set(design='fast'):
        pn.pane.Markdown('# Hello').save(out, resources=INLINE)
    html = out.read_text(encoding='utf-8')

    cdn_scripts = [
        u for u in re.findall(r'<script\b[^>]*src=["\'](https?://[^"\']+)["\']', html)
        if u.startswith(CDN_DIST)
    ]
    assert cdn_scripts == []
    assert 'data:text/javascript;base64,' in html


def test_escape_inline_script():
    assert save_module._escape_inline_script('var s = "</script></SCRIPT>";') == (
        r'var s = "<\/script><\/SCRIPT>";'
    )
