import json

from unittest import mock

import pytest
import requests

from bokeh.model import Model

from panel import compiler
from panel._extensions.codemirror._base import _PACKAGES
from panel._extensions.echarts.echarts import ECHARTS_VERSION, ECharts
from panel._extensions.terminal.terminal import XTERM_VERSION
from panel._extensions.vtk.panes import VTK_JS_VERSION, VTKVolume
from panel.config import config
from panel.custom import JSComponent
from panel.io.compile import extract_dependencies
from panel.io.resources import CDN_DIST, DIST_DIR
from panel.layout.float import DOMPURIFY_VERSION, JSPANEL_VERSION, FloatPanel
from panel.layout.gridstack import GRIDSTACK_VERSION, GridStack
from panel.models.tabulator import TABULATOR_VERSION
from panel.pane.deckgl import DECKGL_VERSION, MAPLIBRE_VERSION, DeckGL
from panel.pane.perspective import PERSPECTIVE_VERSION, Perspective
from panel.pane.vizzu import VIZZU_VERSION, Vizzu
from panel.theme.bootstrap import Bootstrap
from panel.widgets import Terminal
from panel.widgets.file_dropper import FILEPOND_PACKAGES, FileDropper

NPM_CDN = config.npm_cdn.rstrip('/')


@pytest.fixture
def no_download(monkeypatch):
    def _fail(url):
        raise AssertionError(f'Unexpected download of {url}')
    monkeypatch.setattr(compiler, '_download', _fail)


@pytest.fixture(autouse=True)
def clean_licenses():
    compiler._LICENSE_SOURCES.clear()
    yield
    compiler._LICENSE_SOURCES.clear()


@pytest.fixture
def session(monkeypatch):
    session = mock.Mock()
    monkeypatch.setattr(compiler, '_session', lambda: session)
    return session


def test_download_returns_response(monkeypatch, session):
    monkeypatch.delenv('PANEL_BUNDLE_INSECURE', raising=False)
    response, error = compiler._download('https://example.com/a.js')
    assert response is session.get.return_value
    assert error is None
    session.get.assert_called_once_with('https://example.com/a.js', timeout=10)


def test_download_does_not_retry_without_verification(monkeypatch, session):
    monkeypatch.delenv('PANEL_BUNDLE_INSECURE', raising=False)
    exc = requests.exceptions.SSLError('certificate verify failed')
    session.get.side_effect = exc
    response, error = compiler._download('https://example.com/a.js')
    assert response is None
    assert error is exc
    session.get.assert_called_once_with('https://example.com/a.js', timeout=10)


@pytest.mark.parametrize('value', ['', '0', 'false', 'no', 'off'])
def test_download_verifies_for_falsy_insecure_env(monkeypatch, session, value):
    monkeypatch.setenv('PANEL_BUNDLE_INSECURE', value)
    compiler._download('https://example.com/a.js')
    session.get.assert_called_once_with('https://example.com/a.js', timeout=10)


@pytest.mark.parametrize('value', ['1', 'true', 'True', 'YES'])
def test_download_insecure_env_disables_verification(monkeypatch, session, value):
    monkeypatch.setenv('PANEL_BUNDLE_INSECURE', value)
    with pytest.warns(UserWarning, match='certificate verification is disabled'):
        response, error = compiler._download('https://example.com/a.js')
    assert response is session.get.return_value
    assert error is None
    session.get.assert_called_once_with('https://example.com/a.js', timeout=10, verify=False)


def test_write_bundled_files_hints_at_ca_bundle_on_ssl_error(monkeypatch):
    error = requests.exceptions.SSLError('certificate verify failed')
    monkeypatch.setattr(compiler, '_download', lambda url: (None, error))
    with pytest.raises(ConnectionError, match='REQUESTS_CA_BUNDLE.*PANEL_BUNDLE_INSECURE'):
        compiler._write_bundled_files('Bootstrap', [f'{NPM_CDN}/jquery@3.7.1/dist/jquery.min.js'])


def test_write_bundled_files_skips_panel_cdn(no_download):
    compiler.write_bundled_files('Bootstrap', [f'{CDN_DIST}bundled/jquery/jquery.min.js'])


def test_write_bundled_files_rejects_error_response(monkeypatch):
    class Response:
        ok = False
        status_code = 404

    monkeypatch.setattr(compiler, '_download', lambda url: (Response(), None))
    with pytest.raises(ConnectionError, match='status 404'):
        compiler.write_bundled_files('KaTeX', [f'{NPM_CDN}/katex@0.16.22/dist/missing.css'])


@pytest.mark.parametrize('content, expected', [
    # The comment on its own line, and appended to the last rule, which is
    # what minified CSS does.
    ('code()\n//# sourceMappingURL=lib.min.js.map',
     'code()\n//# sourceMappingURL=https://cdn.example.org/a/lib.min.js.map'),
    ('a{}/*# sourceMappingURL=lib.css.map */',
     'a{}/*# sourceMappingURL=https://cdn.example.org/a/lib.css.map */'),
    ('code()\n//@ sourceMappingURL=lib.js.map',
     'code()\n//@ sourceMappingURL=https://cdn.example.org/a/lib.js.map'),
    # jsdelivr serves some maps from a hashed root path.
    ('code()\n//# sourceMappingURL=/sm/abc123.map',
     'code()\n//# sourceMappingURL=https://cdn.example.org/sm/abc123.map'),
    # An inline map needs nothing fetched, and an absolute url already
    # resolves wherever the file ends up.
    ('code()\n//# sourceMappingURL=data:application/json;base64,e30=',
     'code()\n//# sourceMappingURL=data:application/json;base64,e30='),
    ('code()\n//# sourceMappingURL=https://other.example/lib.js.map',
     'code()\n//# sourceMappingURL=https://other.example/lib.js.map'),
])
def test_rewrite_source_map_url(content, expected):
    base = 'https://cdn.example.org/a/lib.min.js'
    assert compiler._rewrite_source_map_url(content, base) == expected


@pytest.mark.parametrize('content', [
    # The strings and regexes bundlers carry in order to handle the comment
    # themselves must not be mistaken for the comment. Both of these are
    # real: the first is in ace's coffee worker, the second in babel.
    'var k="//# sourceMappingURL=data:application/json;base64,"+i,L=1',
    'return /(?:\\/\\/[@#][ \\t]+sourceMappingURL=([^\\s\'"]+?)[ \\t]*$)/gm',
    'var r="sourceMappingURL="+e;return"//# "+r',
])
def test_rewrite_source_map_url_ignores_code(content):
    assert compiler._rewrite_source_map_url(content, 'https://cdn.example.org/a/lib.js') == content


def test_rewrite_source_map_url_strips_without_base():
    """
    A file out of a tarball has no url to resolve against, and a comment
    pointing at a map that was not bundled is a 404 on every page load.
    """
    assert compiler._rewrite_source_map_url('a{}/*# sourceMappingURL=a.css.map */', None) == 'a{}'
    assert compiler._rewrite_source_map_url('code()\n//# sourceMappingURL=a.js.map', None) == 'code()\n'


@pytest.mark.parametrize('tarball, expected', [
    ({'tar': 'https://registry.npmjs.org/bootstrap/-/bootstrap-5.3.0-alpha1.tgz', 'src': 'package/dist'},
     'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0-alpha1/dist/'),
    ({'tar': 'https://registry.npmjs.org/ace-builds/-/ace-builds-1.40.1.tgz', 'src': 'package/src-min-noconflict/'},
     'https://cdn.jsdelivr.net/npm/ace-builds@1.40.1/src-min-noconflict/'),
    ({'tar': 'https://registry.npmjs.org/@scope/pkg/-/pkg-1.2.3.tgz', 'src': 'package'},
     'https://cdn.jsdelivr.net/npm/@scope/pkg@1.2.3/'),
    ({'zip': 'https://use.fontawesome.com/releases/v5.15.4/fontawesome-free-5.15.4-web.zip'}, None),
])
def test_npm_cdn_dir(tarball, expected):
    assert compiler._npm_cdn_dir(tarball) == expected


def test_bundled_resource_tarballs_have_a_cdn_dir():
    """
    Without one the sourcemap comments in bootstrap and jQuery are stripped
    rather than repointed, which loses in-browser debugging for the designs.
    """
    from panel.io.resources import RESOURCE_URLS
    tarballs = {
        name: resource for name, resource in RESOURCE_URLS.items() if 'tar' in resource
    }
    assert tarballs
    assert all(compiler._npm_cdn_dir(resource) for resource in tarballs.values())


@pytest.mark.parametrize('url, expected', [
    (f'{NPM_CDN}/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js', f'tabulator-tables@{TABULATOR_VERSION}'),
    (f'{NPM_CDN}/@perspective-dev/client@5.12.0/dist/cdn/perspective.js', '@perspective-dev/client@5.12.0'),
    # A range or a bare name is left as declared, so the license comes from
    # whichever release the CDN resolves the code from.
    (f'{NPM_CDN}/filepond@^4/dist/filepond.esm.min.js', 'filepond@^4'),
    (f'{NPM_CDN}/luxon/build/global/luxon.min.js', 'luxon'),
    (f'{NPM_CDN}/vega@6.1.2', 'vega@6.1.2'),
    ('https://esm.sh/gridstack@14.1.1?bundle', 'gridstack@14.1.1'),
    ('https://esm.sh/@scope/pkg@1.2.3#module', '@scope/pkg@1.2.3'),
    ('https://registry.npmjs.org/bootstrap/-/bootstrap-5.3.0-alpha1.tgz', 'bootstrap@5.3.0-alpha1'),
    ('https://registry.npmjs.org/@microsoft/fast-components/-/fast-components-2.30.6.tgz',
     '@microsoft/fast-components@2.30.6'),
    ('https://cdn.plot.ly/plotly-3.1.0.min.js', 'plotly.js-dist-min@3.1.0'),
])
def test_license_spec(url, expected):
    assert compiler._license_spec(url) == expected


def test_license_spec_rejects_unattributable_url():
    with pytest.raises(ValueError, match='LICENSE_PACKAGES'):
        compiler._license_spec('https://cdn.example.org/somelib/somelib.min.js')


def test_register_license_skips_panel_cdn(no_download):
    compiler._register_license(f'{CDN_DIST}bundled/jquery/jquery.min.js')
    assert not compiler._LICENSE_SOURCES


def test_register_license_ignores_cache_busting_query():
    compiler._register_license(f'{NPM_CDN}/katex@0.16.22/dist/katex.min.css?v=1.10.0')
    assert set(compiler._LICENSE_SOURCES) == {'katex@0.16.22'}


@pytest.fixture
def registered_models():
    """
    Puts Panel's models back into Bokeh's resolver.

    ``bundle_models`` reads the models off the resolver, having imported the
    modules that define them, which is enough in the fresh process a build
    runs in. Under the test suite the ``module_cleanup`` fixture has already
    stripped them out and the imports are no-ops, so it would otherwise walk
    a fraction of the models and collect a fraction of the resources.
    """
    from bokeh.core.has_props import _default_resolver

    from panel.config import panel_extension
    from panel.util import _descendents

    for imp in panel_extension._imports.values():
        if imp.startswith('panel.models'):
            __import__(imp)
    known = dict(_default_resolver._known_models)
    for cls in _descendents(Model):
        _default_resolver._known_models.setdefault(cls.__qualified_model__, cls)
    try:
        yield
    finally:
        _default_resolver._known_models.clear()
        _default_resolver._known_models.update(known)


def test_every_bundled_url_can_be_attributed(monkeypatch, tmp_path, registered_models):
    """
    ``_register_license`` raises for a url it cannot attribute to an npm
    release, so collecting the whole bundle is the check. A dependency taken
    from a CDN that is not npm shaped, or one whose pinned version moves out
    from under ``LICENSE_PACKAGES``, fails here rather than being shipped
    inside the wheel without the terms it is licensed under.
    """
    monkeypatch.setattr(compiler, 'BUNDLE_DIR', tmp_path)
    monkeypatch.setattr(compiler, 'ESM_COMPONENTS', (*compiler.ESM_COMPONENTS, JSComponent))
    # Templates and designs defined by other test modules (e.g. test_server's
    # CustomBootstrapTemplate) are BasicTemplate/Design subclasses too, and
    # linger in the process for the rest of the session. They are not part of
    # what Panel itself ships, and their relative asset paths are meant to be
    # resolved by the server, not by the bundler, so they are filtered out.
    _descendents = compiler._descendents
    monkeypatch.setattr(
        compiler, '_descendents',
        lambda cls, **kw: [
            c for c in _descendents(cls, **kw) if not c.__module__.startswith('panel.tests.')
        ]
    )
    download_list = []
    compiler.bundle_resource_urls(download_list=download_list)
    compiler.bundle_models(download_list=download_list)
    compiler.bundle_templates(download_list=download_list)
    compiler.bundle_themes(download_list=download_list)

    assert f'echarts@{ECHARTS_VERSION}' in compiler._LICENSE_SOURCES
    assert 'echarts-gl@2.1.0' in compiler._LICENSE_SOURCES
    assert f"@codemirror/view@{_PACKAGES['@codemirror/view']}" in compiler._LICENSE_SOURCES
    assert f'@deck.gl/core@{DECKGL_VERSION}' in compiler._LICENSE_SOURCES
    assert f'maplibre-gl@{MAPLIBRE_VERSION}' in compiler._LICENSE_SOURCES
    for package, version in FILEPOND_PACKAGES.items():
        assert f'{package}@{version}' in compiler._LICENSE_SOURCES
    _, dependencies = extract_dependencies(Perspective)
    for pkg in ('client', 'server', 'viewer', 'viewer-charts', 'viewer-datagrid'):
        assert dependencies[f'@perspective-dev/{pkg}'] == PERSPECTIVE_VERSION
        assert f'@perspective-dev/{pkg}@{PERSPECTIVE_VERSION}' in compiler._LICENSE_SOURCES
    assert f'vizzu@{VIZZU_VERSION}' in compiler._LICENSE_SOURCES
    assert f'@kitware/vtk.js@{VTK_JS_VERSION}' in compiler._LICENSE_SOURCES
    _, dependencies = extract_dependencies(Terminal)
    assert dependencies['@xterm/xterm'] == XTERM_VERSION
    for package, version in dependencies.items():
        assert f'{package}@{version}' in compiler._LICENSE_SOURCES
    assert f'gridstack@{GRIDSTACK_VERSION}' in compiler._LICENSE_SOURCES
    assert f'jspanel4@{JSPANEL_VERSION}' in compiler._LICENSE_SOURCES
    assert f'dompurify@{DOMPURIFY_VERSION}' in compiler._LICENSE_SOURCES
    assert len(compiler._LICENSE_SOURCES) > 40
    # A stale entry is as bad as a missing one, since it pins a version that
    # nothing is bundled from any more.
    assert set(compiler.LICENSE_PACKAGES.values()) <= set(compiler._LICENSE_SOURCES)


def test_codemirror_emacs_registers_commands():
    chunk = (DIST_DIR / 'codemirror/chunks/emacs.js').read_text(encoding='utf-8')
    assert '.bindKey(' in chunk
    assert '.addCommands(' in chunk


def test_deckgl_bundle_matches_license_version():
    _, dependencies = extract_dependencies(DeckGL)
    assert dependencies['@deck.gl/core'] == DECKGL_VERSION
    assert dependencies['maplibre-gl'] == MAPLIBRE_VERSION


def test_echarts_bundle_matches_license_versions():
    _, dependencies = extract_dependencies(ECharts)
    assert dependencies == {'echarts': ECHARTS_VERSION, 'echarts-gl': '2.1.0'}


def test_vizzu_bundle_matches_license_version():
    source, dependencies = extract_dependencies(Vizzu)
    assert dependencies['vizzu'] == VIZZU_VERSION
    assert source == Vizzu._esm.read_text(encoding='utf-8')


def test_vtk_bundle_matches_license_version():
    _, dependencies = extract_dependencies(VTKVolume)
    assert dependencies['@kitware/vtk.js'] == VTK_JS_VERSION


def test_filedropper_bundle_matches_license_versions():
    source, dependencies = extract_dependencies(FileDropper)
    assert dependencies == FILEPOND_PACKAGES
    for path in FileDropper._esm_css:
        assert f'import "{path}"' in source


def test_gridstack_bundle_matches_license_version():
    _, dependencies = extract_dependencies(GridStack)
    assert dependencies['gridstack'] == GRIDSTACK_VERSION


def test_floatpanel_bundle_matches_license_versions():
    _, dependencies = extract_dependencies(FloatPanel)
    assert dependencies['jspanel4'] == JSPANEL_VERSION
    assert dependencies['dompurify'] == DOMPURIFY_VERSION


def test_unminified_duplicates():
    names = [
        'tabulator.js', 'tabulator.min.js',
        'bootstrap.css', 'bootstrap.min.css',
        # Only one build published, so there is nothing to drop.
        'quill.js', 'example.min.css',
        # Not a build of the same file.
        'perspective.wasm', 'LICENSE',
    ]
    assert compiler._unminified_duplicates(names) == {'tabulator.js', 'bootstrap.css'}


def test_prune_unminified_duplicates(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, 'BUNDLE_DIR', tmp_path)
    (tmp_path / 'jquery').mkdir()
    for name in ('jquery/jquery.js', 'jquery/jquery.min.js', 'jquery/LICENSE'):
        (tmp_path / name).write_text('x')
    # The unminified build is only a duplicate of one sitting beside it.
    (tmp_path / 'quill').mkdir()
    (tmp_path / 'quill' / 'quill.js').write_text('x')

    compiler.prune_unminified_duplicates()

    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*') if p.is_file()) == [
        'jquery/LICENSE', 'jquery/jquery.min.js', 'quill/quill.js'
    ]


def _license_response(monkeypatch, files):
    class Response:
        def __init__(self, body):
            self.ok = body is not None
            self.content = self.text = body

    monkeypatch.setattr(
        compiler, '_download',
        lambda url: (Response(files.get(url.rsplit('/', 1)[-1])), None)
    )


def test_write_license(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, 'BUNDLE_DIR', tmp_path)
    monkeypatch.setattr(compiler, 'LICENSE_DIR', tmp_path / 'licenses')
    _license_response(monkeypatch, {
        'package.json': json.dumps({'name': 'notyf', 'version': '3.10.0', 'license': 'MIT'}),
        'LICENSE.md': 'MIT License\n',
    })
    index = []

    compiler._write_license('notyf@3', index)

    assert (tmp_path / 'licenses' / 'notyf@3.10.0.txt').read_text() == 'MIT License\n'
    assert index == [{
        'package': 'notyf',
        'version': '3.10.0',
        'specifier': 'notyf@3',
        'license': 'MIT',
        'source': f'{NPM_CDN}/notyf@3/LICENSE.md',
        'file': 'licenses/notyf@3.10.0.txt',
    }]


def test_write_license_falls_back_to_declared_identifier(monkeypatch, tmp_path):
    """
    npm does not require a package to include its license text, and two of
    the libraries Panel bundles do not.
    """
    monkeypatch.setattr(compiler, 'BUNDLE_DIR', tmp_path)
    monkeypatch.setattr(compiler, 'LICENSE_DIR', tmp_path / 'licenses')
    _license_response(monkeypatch, {'package.json': json.dumps(
        {'name': '@microsoft/fast-components', 'version': '2.30.6', 'license': 'MIT'}
    )})
    index = []

    compiler._write_license('@microsoft/fast-components@2.30.6', index)

    written = (tmp_path / 'licenses' / '@microsoft' / 'fast-components@2.30.6.txt').read_text()
    assert 'distributed under the MIT license' in written
    assert index[0]['source'] is None


def test_write_license_rejects_package_without_any_license(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, 'LICENSE_DIR', tmp_path / 'licenses')
    _license_response(monkeypatch, {'package.json': json.dumps({'name': 'x', 'version': '1.0.0'})})
    with pytest.raises(ConnectionError, match='nothing to redistribute it under'):
        compiler._write_license('x@1.0.0', [])


def test_design_cdn_resources_are_not_refetched(no_download):
    resources = Bootstrap._resources
    urls = [
        url for kind in ('css', 'js') for url in resources.get(kind, {}).values()
        if url.startswith(CDN_DIST)
    ]
    assert urls
    compiler.write_bundled_files('Bootstrap', urls)


def test_write_bundled_files_writes_binary_fonts(monkeypatch, tmp_path):
    font = b'wOF2\x00\x01\x00\x00\xac\xff\xfe'

    class Response:
        ok = True
        status_code = 200
        content = font

    monkeypatch.setattr(compiler, '_download', lambda url: (Response(), None))
    monkeypatch.setattr(compiler, 'BUNDLE_DIR', tmp_path)
    for ext in ('woff', 'woff2'):
        compiler.write_bundled_files(
            'KaTeX', [f'{NPM_CDN}/katex@0.16.22/dist/fonts/KaTeX_Main-Regular.{ext}']
        )
        written = tmp_path / 'katex' / 'katex@0.16.22' / 'dist' / 'fonts' / f'KaTeX_Main-Regular.{ext}'
        assert written.read_bytes() == font


def test_katex_resources_are_bundled_fonts():
    from panel.models.katex import KATEX_VERSION, KaTeX
    assert KaTeX.__resources__
    assert all(url.endswith('.woff2') for url in KaTeX.__resources__)
    assert all(f'katex@{KATEX_VERSION}/dist/fonts/' in url for url in KaTeX.__resources__)


def test_latex_pane_stylesheet_matches_katex_version():
    from panel.models.katex import KATEX_VERSION
    from panel.pane import LaTeX
    assert LaTeX._stylesheets == [
        f'{CDN_DIST}bundled/katex/katex@{KATEX_VERSION}/dist/katex.min.css'
    ]
