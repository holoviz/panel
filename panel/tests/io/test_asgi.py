"""
Tests for the framework neutral ASGI application backing the FastAPI and
Django integrations as well as ``panel serve --server asgi``.
"""
import hashlib
import json
import pathlib
import re
import sys

from contextlib import contextmanager
from email.utils import parsedate_to_datetime

import pytest

pytest.importorskip("httpx")

import anyio

from bokeh.server.asgi import BokehASGI, _ASGIWebSocketTransport
from bokeh.settings import settings
from starlette.testclient import TestClient
from tornado.web import StaticFileHandler

from panel.config import config
from panel.io.application import (
    build_applications, build_single_handler_application,
)
from panel.io.asgi import PanelASGI, build_asgi_app, warm_applications
from panel.io.document import extra_socket_handlers, unlocked
from panel.io.resources import COMPONENT_PATH, DIST_DIR
from panel.io.state import set_curdoc, state
from panel.layout import Column
from panel.models.tabulator import TABULATOR_VERSION
from panel.pane import Markdown
from panel.tests.util import wait_until
from panel.widgets import IntSlider

ASSETS = pathlib.Path(__file__).parent / 'assets'


class CustomComponent:
    """
    Declares a CSS resource so the component resource endpoint has something
    it is allowed to serve. Deliberately not a Panel component, since a
    component subclass declared in a test module registers itself in the
    global pane and model registries for the rest of the session.
    """

    _css = ['./assets/custom.css']


def markdown_app():
    return Markdown('# Test app')


@pytest.fixture
def asgi_apps():
    """
    Builds PanelASGI applications and cleans up the global state they
    register themselves in.
    """
    apps = []

    def create(panel=None, **kwargs):
        asgi = build_asgi_app(panel or {'/app': markdown_app}, **kwargs)
        apps.append(asgi)
        return asgi

    yield create
    for asgi in apps:
        state._server_config.pop(asgi, None)


@pytest.fixture
def asgi_client(asgi_apps):
    def create(panel=None, **kwargs):
        return TestClient(asgi_apps(panel, **kwargs))
    return create


def test_asgi_serves_document(asgi_client):
    with asgi_client() as client:
        r = client.get('/app')
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('text/html')
    assert r.headers['cache-control'] == 'no-store'
    assert 'Bokeh.safely' in r.text


def test_asgi_document_head_request(asgi_client):
    with asgi_client() as client:
        r = client.head('/app')
    assert r.status_code == 200
    assert r.content == b''


def test_asgi_document_method_not_allowed(asgi_client):
    with asgi_client() as client:
        r = client.post('/app')
    assert r.status_code == 405


def test_asgi_serves_metadata(asgi_client):
    with asgi_client() as client:
        r = client.get('/app/metadata')
    assert r.status_code == 200
    assert 'data' in r.json()


def test_asgi_serves_autoload_js(asgi_client):
    with asgi_client() as client:
        r = client.get('/app/autoload.js?bokeh-autoload-element=1000')
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('application/javascript')
    assert 'bokeh.min.js' in r.text


def test_asgi_autoload_js_requires_element(asgi_client):
    with asgi_client() as client:
        r = client.get('/app/autoload.js')
    assert r.status_code == 400


def test_asgi_get_on_websocket_route(asgi_client):
    with asgi_client() as client:
        r = client.get('/app/ws')
    assert r.status_code == 400
    assert 'WebSocket' in r.text


def test_asgi_unknown_route(asgi_client):
    with asgi_client() as client:
        assert client.get('/nonexistent').status_code == 404
        assert client.get('/app/nonexistent').status_code == 404


def test_asgi_index_page(asgi_client):
    apps = {'/app1': markdown_app, '/app2': markdown_app}
    with asgi_client(apps) as client:
        r = client.get('/')
    assert r.status_code == 200
    assert '/app1' in r.text
    assert '/app2' in r.text


def test_asgi_index_disabled(asgi_client):
    apps = {'/app1': markdown_app, '/app2': markdown_app}
    with asgi_client(apps, index_enabled=False) as client:
        assert client.get('/').status_code == 404


def test_asgi_single_app_index_redirects(asgi_client):
    with asgi_client() as client:
        r = client.get('/', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'].endswith('/app')


def test_asgi_favicon(asgi_client):
    with asgi_client() as client:
        r = client.get('/favicon.ico')
    assert r.status_code == 200
    assert r.content == (DIST_DIR / 'images' / 'favicon.ico').read_bytes()


def test_asgi_favicon_custom(asgi_client):
    ico_path = DIST_DIR / 'images' / 'icon-32x32.png'
    with asgi_client(ico_path=ico_path) as client:
        r = client.get('/favicon.ico')
    assert r.status_code == 200
    assert r.content == ico_path.read_bytes()


def test_asgi_favicon_disabled(asgi_client):
    with asgi_client(ico_path='none') as client:
        assert client.get('/favicon.ico').status_code == 404


def test_asgi_global_static(asgi_client):
    with asgi_client() as client:
        r = client.get('/static/js/bokeh.min.js')
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('application/javascript')


@pytest.fixture
def directory_app(tmp_path):
    (tmp_path / 'main.py').write_text('')
    (tmp_path / 'static').mkdir()
    (tmp_path / 'static' / 'style.css').write_text('body {}')
    return build_single_handler_application(str(tmp_path))


@pytest.mark.parametrize('subpaths', [False, True])
@pytest.mark.parametrize('url', [
    '/static/js/bokeh.min.js',
    '/static/extensions/panel/css/markdown.css',
    '/app/static/js/bokeh.min.js',
    '/app/static/extensions/panel/css/markdown.css',
    f'/{COMPONENT_PATH}panel.tests.io.test_asgi/CustomComponent/_css/assets/custom.css',
    '/favicon.ico',
    '/assets/custom.css',
    '/app/static/style.css',
    '/static/style.css',
])
def test_asgi_static_cache(asgi_client, directory_app, url, subpaths):
    route = '/app' if url.startswith('/app/') else '/'
    with asgi_client({route: directory_app}, subpaths=subpaths, static_dirs={'assets': str(ASSETS)}) as client:
        client.headers['Accept-Encoding'] = 'identity'
        response = client.get(url)
        assert response.status_code == 200
        etag = response.headers['etag']
        modified = response.headers['last-modified']
        assert 'cache-control' not in response.headers
        assert 'expires' not in response.headers

        versioned = client.head(f'{url}?v=42')
        assert versioned.status_code == 200
        assert versioned.headers['etag'] == etag
        assert versioned.headers['last-modified'] == modified
        assert versioned.headers['content-length'] == str(len(response.content))
        assert versioned.headers['cache-control'] == f'max-age={StaticFileHandler.CACHE_MAX_AGE}'
        assert parsedate_to_datetime(versioned.headers['expires']) > parsedate_to_datetime(modified)

        for method in ('GET', 'HEAD'):
            for headers in ({'If-None-Match': etag}, {'If-Modified-Since': modified}):
                cached = client.request(method, url, headers=headers)
                assert cached.status_code == 304
                assert cached.content == b''
                assert cached.headers['etag'] == etag
                assert 'content-length' not in cached.headers


def test_asgi_bokehjs_etag(asgi_client):
    with asgi_client() as client:
        response = client.get('/static/js/bokeh.min.js', headers={'Accept-Encoding': 'identity'})
    assert response.headers['etag'] == f'"{hashlib.sha512(response.content).hexdigest()}"'


@pytest.mark.parametrize('delegated', [False, True])
def test_asgi_static_gzip(asgi_client, monkeypatch, delegated):
    """Bokeh's request-aware static routes must negotiate the same variants as Panel's."""
    async def global_static(self, route, request, send):
        await self._serve_static(send, settings.bokehjs_path(), route.removeprefix('/static/'), request)

    monkeypatch.setattr('panel.io.asgi._BOKEH_STATIC_REQUEST', delegated)
    if delegated:
        monkeypatch.setattr(BokehASGI, '_global_static', global_static)
    url = '/static/js/bokeh.min.js?v=42'
    with asgi_client() as client:
        plain = client.get(url, headers={'Accept-Encoding': 'identity'})
        client.headers['Accept-Encoding'] = 'br, GZip;q=0.8'
        compressed = client.get(url, headers={'If-None-Match': plain.headers['etag']})
        assert compressed.status_code == 200
        assert compressed.headers['content-encoding'] == 'gzip'
        assert int(compressed.headers['content-length']) < len(plain.content)
        assert compressed.content == plain.content
        assert compressed.headers['content-type'] == plain.headers['content-type']
        assert compressed.headers['etag'] != plain.headers['etag']
        head = client.head(url)
        assert head.content == b''
        assert head.headers['content-length'] == compressed.headers['content-length']
        assert head.headers['content-encoding'] == 'gzip'
        assert head.headers['etag'] == compressed.headers['etag']
        cached = client.get(url, headers={'If-None-Match': head.headers['etag']})
        assert cached.status_code == 304
        assert cached.content == b''
        assert 'content-length' not in cached.headers
        for response in (plain, compressed, head, cached):
            assert response.headers.get_list('vary') == ['Accept-Encoding']
            assert response.headers.get_list('cache-control') == [f'max-age={StaticFileHandler.CACHE_MAX_AGE}']


def test_asgi_static_gzip_invalidation(asgi_client, tmp_path, monkeypatch):
    path = tmp_path / 'style.css'
    path.write_bytes(b'body {}\r\n' * 200)
    with asgi_client(static_dirs={'assets': str(tmp_path)}) as client:
        client.headers['Accept-Encoding'] = 'gzip'
        url = '/assets/style.css'
        response = client.get(url)
        assert response.headers['content-encoding'] == 'gzip'
        with monkeypatch.context() as patch:
            patch.setattr('panel.io.asgi.gzip.compress', lambda *args, **kwargs: pytest.fail('recompressed'))
            assert client.get(url).content == response.content
        for headers in ({'Accept-Encoding': 'gzip;q=0, *;q=1'}, {'Accept-Encoding': 'notgzip'}, {'Range': 'bytes=0-10'}):
            assert 'content-encoding' not in client.get(url, headers=headers).headers
        path.write_bytes(b'div {}\r\n' * 200)
        updated = client.get(url, headers={'If-None-Match': response.headers['etag']})
        assert updated.content == path.read_bytes()
        assert updated.headers['etag'] != response.headers['etag']
        assert updated.headers['content-encoding'] == 'gzip'


@pytest.mark.parametrize(('name', 'size'), [('small.css', 80), ('image.png', 2048), ('large.js', 8192)])
def test_asgi_static_uncompressed(asgi_client, tmp_path, monkeypatch, name, size):
    monkeypatch.setattr('panel.io.asgi._MAX_BUFFERED_STATIC_SIZE', 4096)
    (tmp_path / name).write_bytes(b'x' * size)
    with asgi_client(static_dirs={'assets': str(tmp_path)}) as client:
        response = client.get(f'/assets/{name}', headers={'Accept-Encoding': 'gzip'})
        assert 'content-encoding' not in response.headers
        assert response.content == b'x' * size


def test_asgi_static_gzip_symlink(asgi_client, tmp_path):
    root = tmp_path / 'assets'
    root.mkdir()
    outside = tmp_path / 'outside.css'
    outside.write_text('body {}\n' * 200)
    (root / 'style.css').symlink_to(outside)
    with asgi_client(static_dirs={'assets': str(root)}) as client:
        headers = {'Accept-Encoding': 'gzip', 'If-None-Match': '*'}
        assert client.get('/assets/style.css', headers=headers).status_code == 404


@pytest.mark.parametrize('url', [
    '/static/js/bokeh.min.js?v=42',
    '/static/extensions/panel/css/markdown.css?v=42',
    '/static/style.css?v=42',
    '/app/static/style.css?v=42',
    '/assets/custom.css?v=42',
    '/static/extensions/panel/pkg@1.2.3/style.css',
])
def test_asgi_defers_static_cache_to_bokeh(asgi_client, directory_app, monkeypatch, url):
    modified = 'Thu, 05 Nov 2026 18:07:49 GMT'

    async def respond(self, request, send):
        headers = [(b'etag', b'"bokeh"'), (b'last-modified', modified.encode())]
        if 'v' in request.arguments:
            headers.append((b'cache-control', b'max-age=123'))
        cached = request.headers.get('If-None-Match') == '"bokeh"'
        await self._response(send, 304 if cached else 200, b'', 'text/plain', extra_headers=headers)

    async def global_static(self, route, request, send):
        assert route.startswith(('/static/js/', '/static/extensions/'))
        assert route == url.split('?')[0]
        await respond(self, request, send)

    async def application_static(self, context, suffix, request, send):
        assert context.application.static_path == directory_app.static_path
        if route == '/':
            assert suffix == '/static/style.css'
        else:
            assert f'/app{suffix}' == url.split('?')[0]
        await respond(self, request, send)

    async def serve_static(self, send, root, relative, request=None, *, head=None):
        assert pathlib.Path(root) == ASSETS
        assert relative == 'custom.css'
        await respond(self, request, send)

    monkeypatch.setattr(BokehASGI, '_global_static', global_static)
    monkeypatch.setattr(BokehASGI, '_application_static', application_static)
    monkeypatch.setattr(BokehASGI, '_serve_static', serve_static)
    monkeypatch.setattr('panel.io.asgi._BOKEH_STATIC_REQUEST', True, raising=False)
    route = '/' if url.startswith('/static/style.css') else '/app'
    with asgi_client({route: directory_app}, subpaths=True, static_dirs={'assets': str(ASSETS)}) as client:
        response = client.get(url)
        assert response.status_code == 200
        cached = client.head(url, headers={'If-None-Match': response.headers['etag']})
        assert cached.status_code == 304
        for result in (response, cached):
            assert result.headers.get_list('etag') == ['"bokeh"']
            assert result.headers.get_list('last-modified') == [modified]
            if '?v=' in url:
                assert result.headers.get_list('cache-control') == ['max-age=123']
                assert 'expires' not in result.headers
            else:
                assert result.headers.get_list('cache-control') == [f'max-age={StaticFileHandler.CACHE_MAX_AGE}']
                assert parsedate_to_datetime(result.headers['expires']) > parsedate_to_datetime(modified)


def test_asgi_component_preserves_inner_cache_headers(asgi_client, monkeypatch):
    etag = f'"{hashlib.sha512((ASSETS / "custom.css").read_bytes()).hexdigest()}"'

    async def serve_static(self, send, root, relative, *, head):
        headers = ((b'ETag', etag.encode()), (b'Cache-Control', b'private'))
        await send({'type': 'http.response.start', 'status': 200, 'headers': headers})
        await send({'type': 'http.response.body', 'body': b''})

    monkeypatch.setattr(BokehASGI, '_serve_static', serve_static)
    monkeypatch.setattr('panel.io.asgi._BOKEH_STATIC_REQUEST', True, raising=False)
    url = f'/{COMPONENT_PATH}panel.tests.io.test_asgi/CustomComponent/_css/assets/custom.css?v=42'
    with asgi_client() as client:
        response = client.get(url)
        assert response.headers.get_list('etag') == [etag]
        assert response.headers.get_list('cache-control') == ['private']
        assert 'expires' not in response.headers
        assert 'last-modified' in response.headers
        cached = client.get(url, headers={'If-None-Match': etag})
        assert cached.status_code == 304
        assert cached.headers['etag'] == etag


def test_asgi_versioned_extension_path(asgi_client):
    url = (
        '/static/extensions/panel/bundled/datatabulator/'
        f'tabulator-tables@{TABULATOR_VERSION}/dist/css/tabulator_fast.min.css'
    )
    with asgi_client() as client:
        response = client.get(url)
        assert response.headers['cache-control'] == f'max-age={StaticFileHandler.CACHE_MAX_AGE}'
        cached = client.get(url, headers={'If-None-Match': f'"old", W/{response.headers["etag"]}'})
        assert cached.status_code == 304
        assert cached.headers['cache-control'] == response.headers['cache-control']


def test_asgi_static_etag_takes_precedence(asgi_client, tmp_path):
    path = tmp_path / 'file.txt'
    path.write_text('first')
    with asgi_client(static_dirs={'assets': str(tmp_path)}) as client:
        response = client.get('/assets/file.txt')
        path.write_text('second')
        updated = client.get('/assets/file.txt', headers={
            'If-None-Match': response.headers['etag'],
            'If-Modified-Since': 'Fri, 31 Dec 9999 23:59:59 GMT',
        })
        assert updated.text == 'second'
        assert updated.headers['etag'] != response.headers['etag']
        assert client.get('/assets/file.txt', headers={'If-None-Match': '*'}).status_code == 304
        assert client.get('/assets/file.txt', headers={'If-Modified-Since': 'bad'}).status_code == 200
        stale = {'If-Modified-Since': 'Thu, 01 Jan 1970 00:00:00 GMT'}
        assert client.get('/assets/file.txt', headers=stale).status_code == 200
        naive = {'If-Modified-Since': updated.headers['last-modified'].removesuffix(' GMT')}
        assert client.get('/assets/file.txt', headers=naive).status_code == 304


def test_asgi_static_checks_before_revalidation(asgi_client, directory_app, tmp_path):
    (tmp_path / 'static' / 'subdir').mkdir()
    with asgi_client({'/app': directory_app}) as client:
        headers = {'If-None-Match': '*'}
        assert client.get('/app/static/style.css', headers=headers).status_code == 304
        assert client.get('/app/static/%2e%2e/main.py', headers=headers).status_code == 404
        assert client.get('/app/static/subdir', headers=headers).status_code == 404
        assert client.post('/app/static/style.css', headers=headers).status_code == 405


def test_asgi_component_resource(asgi_client):
    with asgi_client() as client:
        r = client.get(
            f'/{COMPONENT_PATH}panel.tests.io.test_asgi/CustomComponent'
            '/_css/assets/custom.css'
        )
    assert r.status_code == 200
    assert r.text.replace('\r\n', '\n') == (ASSETS / 'custom.css').read_text()


def test_asgi_component_resource_unlisted(asgi_client):
    with asgi_client() as client:
        # Only resources explicitly listed on the component may be served
        r = client.get(
            f'/{COMPONENT_PATH}panel.tests.io.test_asgi/CustomComponent'
            '/_css/assets/secret.css'
        )
    assert r.status_code == 403


def test_asgi_component_resource_not_found(asgi_client):
    with asgi_client() as client:
        assert client.get(f'/{COMPONENT_PATH}not.a.module/Nope/_css/x.css').status_code == 404
        assert client.get(f'/{COMPONENT_PATH}malformed').status_code == 404


def test_asgi_component_resource_does_not_import_module(asgi_client, tmp_path, monkeypatch):
    (tmp_path / 'panel_unimported_mod.py').write_text('raise SystemExit(1)\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    with asgi_client() as client:
        r = client.get(f'/{COMPONENT_PATH}panel_unimported_mod/x/_css/y.css')
    assert r.status_code == 404
    assert 'panel_unimported_mod' not in sys.modules


def test_asgi_liveness_endpoint(asgi_client):
    with asgi_client(liveness=True) as client:
        r = client.get('/liveness')
    assert r.status_code == 200
    assert r.json() == {'/liveness': True}


def test_asgi_liveness_custom_endpoint(asgi_client):
    with asgi_client(liveness='alive') as client:
        assert client.get('/alive').status_code == 200
        assert client.get('/liveness').status_code == 404


def test_asgi_liveness_checks_application(asgi_client):
    with asgi_client(liveness=True) as client:
        assert client.get('/liveness?endpoint=/app').json() == {'/app': True}
        assert client.get('/liveness?endpoint=/nope').status_code == 400


def test_asgi_no_liveness_endpoint_by_default(asgi_client):
    with asgi_client() as client:
        assert client.get('/liveness').status_code == 404


def test_asgi_session_info(asgi_client):
    try:
        with asgi_client(session_history=5) as client:
            r = client.get('/session_info')
    finally:
        config.session_history = 0
    assert r.status_code == 200
    info = r.json()
    assert info['total'] == 0
    assert info['live'] == 0


def test_asgi_static_dirs(asgi_client, tmp_path):
    (tmp_path / 'file.txt').write_text('static content')
    (tmp_path / 'index.html').write_text('<html>index</html>')
    with asgi_client(static_dirs={'assets': str(tmp_path)}) as client:
        assert client.get('/assets/file.txt').text == 'static content'
        assert client.get('/assets').text == '<html>index</html>'
        missing = client.get('/assets/missing.txt?v=42', headers={'If-None-Match': '*'})
        assert missing.status_code == 404
        assert 'cache-control' not in missing.headers


def test_asgi_prefix(asgi_client):
    with asgi_client(prefix='/prefix') as client:
        assert client.get('/prefix/app').status_code == 200
        assert client.get('/app').status_code == 404
        assert client.get('/prefix/liveness').status_code == 404


@pytest.mark.parametrize('path', ['/prefix', '/prefix/'])
def test_asgi_prefix_root_redirects_to_single_app(asgi_client, path):
    with asgi_client(prefix='/prefix') as client:
        r = client.get(path, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/prefix/app'


def test_asgi_root_path_redirects_to_single_app(asgi_apps):
    with TestClient(asgi_apps(prefix='/prefix'), root_path='/mounted') as client:
        r = client.get('/mounted/prefix', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/mounted/prefix/app'


def test_asgi_prefixed_root_app_redirects_to_trailing_slash(asgi_client):
    with asgi_client({'/': markdown_app}, prefix='/prefix') as client:
        r = client.get('/prefix', follow_redirects=False)
        assert r.status_code == 302
        assert r.headers['location'] == '/prefix/'
        assert client.get('/prefix/').status_code == 200


def test_asgi_prefix_resources_are_relative(asgi_client):
    # Resources are resolved relative to the document URL so that both the
    # prefix and any proxy root path are applied by the browser.
    with asgi_client(prefix='/prefix') as client:
        r = client.get('/prefix/app')
        assert re.search(r'src="static/js/bokeh\.min\.js(\?v=[^"]*)?"', r.text)
        assert client.get('/prefix/static/js/bokeh.min.js').status_code == 200


def test_asgi_root_path(asgi_apps):
    with TestClient(asgi_apps(), root_path='/mounted') as client:
        r = client.get('/mounted/app')
        assert r.status_code == 200
        assert re.search(r'src="static/js/bokeh\.min\.js(\?v=[^"]*)?"', r.text)
        assert client.get('/mounted/static/js/bokeh.min.js').status_code == 200


@pytest.mark.parametrize('root_path, prefix', [('', '/p'), ('/mounted', ''), ('/mounted', '/p')])
def test_asgi_document_trailing_slash(asgi_apps, root_path, prefix):
    paths = []

    def app():
        paths.append((state.base_url, state.rel_path))
        return markdown_app()

    base = f'{root_path}{prefix}/'
    asgi = asgi_apps({'/sales': app}, prefix=prefix)
    with TestClient(asgi, root_path=root_path) as client:
        assert client.get(f'{base}sales').status_code == 200
        token = _token(client, f'{base}sales/')
        with client.websocket_connect(f'{base}sales/ws', subprotocols=['bokeh', token]) as ws:
            assert _receive(ws)[0] == 'ACK'
    assert paths == [(base, ''), (base, '..')]


def test_asgi_wildcard_route_params(asgi_client):
    params = []

    def app():
        params.append(dict(state.route_params))
        return Markdown('# Wildcard')

    with asgi_client({'/user/{name}': app}) as client:
        assert client.get('/user/alice').status_code == 200
        assert client.get('/user/alice/extra').status_code == 404
    assert params == [{'name': 'alice'}]


def test_asgi_handles_scope(asgi_apps):
    asgi = asgi_apps(prefix='/prefix')

    def scope(path, type='http'):
        return {'type': type, 'path': path, 'root_path': '', 'method': 'GET'}

    assert asgi.handles(scope('/prefix/app'))
    assert asgi.handles(scope('/prefix/app/ws', type='websocket'))
    assert asgi.handles(scope('/prefix/favicon.ico'))
    assert asgi.handles(scope('/prefix/static/js/bokeh.min.js'))
    assert asgi.handles(scope('/prefix/'))
    assert not asgi.handles(scope('/app'))
    assert not asgi.handles(scope('/prefix/other'))
    assert not asgi.handles({'type': 'lifespan'})


@pytest.fixture
def reuse_sessions():
    def enable(value=True):
        config.reuse_sessions = value
    try:
        yield enable
    finally:
        config.reuse_sessions = False
        state._sessions.clear()
        state._session_key_funcs.clear()


def test_asgi_reuse_sessions(asgi_client, reuse_sessions):
    docs = []

    def app():
        docs.append(state.curdoc)
        return Markdown('# Reused')

    reuse_sessions()
    with asgi_client({'/app': app}) as client:
        statuses = [client.get('/app').status_code for _ in range(2)]
    assert statuses == [200, 200]
    # The session (and therefore the Document) is created once and handed
    # out to both requests.
    assert len(docs) == 1


def test_asgi_reuse_sessions_regenerates_token(asgi_client, reuse_sessions):
    """
    A reused session hands the same Document to multiple requests, so each
    request must be given its own session id, otherwise the second browser
    would attach to the websocket of the first.
    """
    from bokeh.util.token import get_session_id, get_token_payload

    reuse_sessions()
    with asgi_client() as client:
        first, second = _token(client), _token(client)

    assert get_session_id(first) != get_session_id(second)
    # The payload of the reused session is carried over to the new token,
    # only the expiry is computed per token and may fall in the next second.
    first_payload, second_payload = get_token_payload(first), get_token_payload(second)
    assert first_payload.pop('session_expiry') == pytest.approx(second_payload.pop('session_expiry'), abs=1)
    assert first_payload == second_payload


def test_asgi_reuse_sessions_warm(asgi_apps, reuse_sessions):
    """
    In 'warm' mode the session the regenerated token refers to is created
    ahead of the websocket connection rather than on connect.
    """
    reuse_sessions('warm')
    asgi = asgi_apps()
    with TestClient(asgi) as client:
        _token(client)
        assert len(asgi.core.get_sessions('/app')) == 1
        token = _token(client)
        # Warming is scheduled on the event loop, so let it run
        wait_until(lambda: len(asgi.core.get_sessions('/app')) == 2)
        session_ids = [session.id for session in asgi.core.get_sessions('/app')]

    from bokeh.util.token import get_session_id
    assert get_session_id(token) in session_ids


def test_asgi_session_error_is_reported(asgi_client):
    with asgi_client() as client:
        r = client.get('/app?bokeh-session-id=abc&bokeh-token=xyz')
    assert r.status_code == 403
    assert 'Both token and session ID were provided' in r.text


def test_asgi_autoload_session_error_is_reported(asgi_client):
    with asgi_client() as client:
        r = client.get(
            '/app/autoload.js?bokeh-autoload-element=1000&bokeh-session-id=abc'
            '&bokeh-token=xyz'
        )
    assert r.status_code == 403
    assert 'Both token and session ID were provided' in r.text


def test_asgi_lifespan_starts_and_stops(asgi_apps):
    asgi = asgi_apps()
    assert not asgi._panel_started
    with TestClient(asgi) as client:
        client.get('/app')
        assert asgi._panel_started
    assert not asgi._panel_started


@pytest.mark.asyncio
async def test_asgi_lifespan_reports_startup_failure(asgi_apps, monkeypatch):
    """
    An ASGI server relies on the startup failure event to abort the boot,
    so a failing application must not report a successful startup.
    """
    asgi = asgi_apps()
    events, sent = [{'type': 'lifespan.startup'}], []

    async def receive():
        return events.pop(0)

    async def send(message):
        sent.append(message)

    async def failing_start():
        raise RuntimeError('boom')

    monkeypatch.setattr(asgi.core, 'start', failing_start)
    await asgi({'type': 'lifespan'}, receive, send)

    assert sent == [{'type': 'lifespan.startup.failed', 'message': 'boom'}]
    assert not asgi._panel_started


def test_asgi_registers_server_config(asgi_apps):
    assert asgi_apps() in state._server_config


def test_asgi_warm_applications():
    apps = build_applications({'/app': markdown_app})
    warm_applications(apps)


def test_asgi_build_websocket_origins(asgi_apps):
    asgi = asgi_apps(websocket_origin='example.com')
    assert isinstance(asgi, PanelASGI)
    assert 'example.com' in asgi.core.websocket_origins


#---------------------------------------------------------------------
# Websockets
#---------------------------------------------------------------------

# The event BokehJS sends once it has built the document, which is what
# makes a session connected and runs the onload callbacks.
DOCUMENT_READY = [{
    'kind': 'MessageSent',
    'msg_type': 'bokeh_event',
    'msg_data': {
        'type': 'event',
        'name': 'document_ready',
        'values': {'type': 'map', 'entries': []}
    }
}]


def _token(client, path='/app'):
    """
    Extracts the session token embedded in the rendered document.
    """
    r = client.get(path)
    assert r.status_code == 200
    return r.text.split('"token":')[1].split('"')[1]


def _receive_frame(ws, binary=False, timeout=10):
    """
    Receives a single websocket frame.

    ``WebSocketTestSession.receive_text`` blocks indefinitely if the server
    never writes, so the read is bounded by awaiting the session's message
    stream directly, turning a lost message into a failure rather than a
    hanging test.
    """
    async def receive():
        with anyio.fail_after(timeout):
            return await ws._send_rx.receive()

    message = ws.portal.call(receive)
    ws._raise_on_close(message)
    return message['bytes'] if binary else message['text']


def _receive(ws):
    """
    Reassembles one Bokeh protocol message from its wire fragments.
    """
    header = json.loads(_receive_frame(ws))
    _receive_frame(ws)  # metadata
    content = json.loads(_receive_frame(ws))
    for _ in range(header.get('num_buffers', 0)):
        _receive_frame(ws)
        _receive_frame(ws, binary=True)
    return header['msgtype'], content


def _receive_patch(ws, tries=3):
    """
    Returns the events of the next PATCH-DOC, skipping the protocol
    replies, whose ordering relative to a patch is not guaranteed.
    """
    for _ in range(tries):
        msgtype, content = _receive(ws)
        if msgtype == 'PATCH-DOC':
            return content['events']
    raise AssertionError('Expected a PATCH-DOC message')


def _send_patch(ws, events):
    ws.send_text(json.dumps({'msgid': '1', 'msgtype': 'PATCH-DOC'}))
    ws.send_text('{}')
    ws.send_text(json.dumps({'events': events}))


@contextmanager
def _connect(client, path='/app'):
    """
    Connects a websocket to a new session and reports the document as
    ready, leaving the session in the state a live browser session is in.
    """
    subprotocols = ['bokeh', _token(client, path)]
    with client.websocket_connect(f'{path}/ws', subprotocols=subprotocols) as ws:
        assert _receive(ws)[0] == 'ACK'
        _send_patch(ws, DOCUMENT_READY)
        assert _receive(ws)[0] == 'OK'
        yield ws


def test_asgi_websocket_acks(asgi_client):
    with asgi_client() as client:
        token = _token(client)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert _receive(ws)[0] == 'ACK'


def test_asgi_websocket_requires_subprotocol(asgi_client):
    from starlette.websockets import WebSocketDisconnect

    with asgi_client() as client:
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/app/ws'):
                pass
    assert excinfo.value.code == 1002


def test_asgi_websocket_rejects_invalid_token(asgi_client):
    from starlette.websockets import WebSocketDisconnect

    with asgi_client() as client:
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/app/ws', subprotocols=['bokeh', 'not-a-token']):
                pass
    assert excinfo.value.code == 1008


def test_asgi_websocket_rejects_disallowed_origin(asgi_client):
    from starlette.websockets import WebSocketDisconnect

    with asgi_client() as client:
        token = _token(client)
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect(
                '/app/ws', subprotocols=['bokeh', token],
                headers={'origin': 'http://evil.example.com'}
            ):
                pass
    assert excinfo.value.code == 1008


def test_asgi_websocket_allows_configured_origin(asgi_client):
    with asgi_client(websocket_origin='evil.example.com') as client:
        token = _token(client)
        with client.websocket_connect(
            '/app/ws', subprotocols=['bokeh', token],
            headers={'origin': 'http://evil.example.com'}
        ) as ws:
            assert _receive(ws)[0] == 'ACK'


def test_asgi_websocket_document_ready_connects_session(asgi_client):
    docs, loaded = [], []

    def app():
        docs.append(state.curdoc)
        state.onload(lambda: loaded.append(state.curdoc))
        return Markdown('# Test app')

    with asgi_client({'/app': app}) as client:
        with _connect(client):
            doc = docs[0]
            assert loaded == [doc]
            assert state._connected[doc]
            assert state._loaded[doc]


def test_asgi_websocket_writes_server_side_changes(asgi_client, monkeypatch):
    """
    Changes made on the server outside a locked callback are written to the
    socket by Panel itself, i.e. via the dispatcher registered for the ASGI
    transport, batched into a single message.
    """
    objs = {}

    def app():
        one, two = Markdown('one'), Markdown('two')
        objs.update(doc=state.curdoc, one=one, two=two)
        return Column(one, two)

    dispatched = []
    dispatch_asgi = extra_socket_handlers[_ASGIWebSocketTransport]
    monkeypatch.setitem(
        extra_socket_handlers, _ASGIWebSocketTransport,
        lambda conn, **kwargs: dispatched.append(conn) or dispatch_asgi(conn, **kwargs)
    )

    async def push():
        with set_curdoc(objs['doc']):
            with unlocked():
                objs['one'].object = 'first'
                objs['two'].object = 'second'

    with asgi_client({'/app': app}) as client:
        with _connect(client) as ws:
            client.portal.call(push)
            events = _receive_patch(ws)

    assert len(dispatched) == 1
    assert [event['kind'] for event in events] == ['ModelChanged', 'ModelChanged']
    assert 'first' in events[0]['new']
    assert 'second' in events[1]['new']


def test_asgi_websocket_applies_client_events(asgi_client):
    objs, values = {}, []

    def app():
        slider = IntSlider(value=1)
        text = Markdown('1')

        def sync(event):
            values.append(event.new)
            text.object = str(event.new)

        slider.param.watch(sync, 'value')
        objs.update(slider=slider, text=text)
        return Column(slider, text)

    with asgi_client({'/app': app}) as client:
        with _connect(client) as ws:
            model_id = list(objs['slider']._models.values())[0][0].id
            _send_patch(ws, [{
                'kind': 'ModelChanged', 'model': {'id': model_id},
                'attr': 'value', 'new': 7
            }])
            events = _receive_patch(ws)

    # The client event was applied to the parameter and the resulting
    # server side change was written back to the client
    assert values == [7]
    assert objs['slider'].value == 7
    assert '7' in events[0]['new']


#---------------------------------------------------------------------
# Authorization
#---------------------------------------------------------------------

@pytest.fixture
def authorize_callback():
    def set_callback(callback):
        config.authorize_callback = callback
    try:
        yield set_callback
    finally:
        config.authorize_callback = None


def test_asgi_authorize_callback_denies_document(asgi_client, authorize_callback):
    paths = []
    authorize_callback(lambda user_info, path: paths.append(path) or False)
    with asgi_client() as client:
        r = client.get('/app')
    assert r.status_code == 403
    assert r.headers['content-type'].startswith('text/html')
    assert 'Authorization Error' in r.text
    assert paths == ['/app']


def test_asgi_authorize_callback_grants_document(asgi_client, authorize_callback):
    authorize_callback(lambda user_info, path: True)
    with asgi_client() as client:
        assert client.get('/app').status_code == 200


def test_asgi_authorize_callback_redirects(asgi_client, authorize_callback):
    authorize_callback(lambda user_info: '/denied')
    with asgi_client() as client:
        r = client.get('/app', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/denied'


def test_asgi_authorize_callback_errors_are_not_authorized(asgi_client, authorize_callback):
    def failing(user_info):
        raise ValueError('boom')

    authorize_callback(failing)
    with asgi_client() as client:
        r = client.get('/app')
    assert r.status_code == 403
    # The exception is not leaked to the user
    assert 'boom' not in r.text


def test_asgi_authorize_callback_declared_in_session(asgi_client):
    """
    A callback declared by the application itself is scoped to the session,
    so it is only applied on the second, session level authorization check.
    """
    def app():
        config.authorize_callback = lambda user_info: False
        return Markdown('# Test app')

    with asgi_client({'/app': app}) as client:
        r = client.get('/app')
    assert r.status_code == 403
    assert 'Authorization Error' in r.text


def _allow_only(*allowed):
    def authorize(user_info, path):
        return path in allowed
    return authorize


def test_asgi_authorize_callback_denies_autoload(asgi_client, authorize_callback):
    paths = []
    authorize_callback(lambda user_info, path: paths.append(path) or False)
    with asgi_client() as client:
        r = client.get('/app/autoload.js', params={'bokeh-autoload-element': 'x'})
    assert r.status_code == 403
    assert paths == ['/app']


def test_asgi_authorize_callback_grants_autoload(asgi_client, authorize_callback):
    authorize_callback(_allow_only('/app'))
    with asgi_client() as client:
        r = client.get('/app/autoload.js', params={'bokeh-autoload-element': 'x'})
    assert r.status_code == 200


def test_asgi_authorize_callback_denies_websocket_with_token_of_other_app(asgi_client, authorize_callback):
    from starlette.websockets import WebSocketDisconnect

    authorize_callback(_allow_only('/user'))
    apps = {'/user': markdown_app, '/admin': markdown_app}
    with asgi_client(apps) as client:
        token = _token(client, '/user')
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/admin/ws', subprotocols=['bokeh', token]):
                pass
    assert excinfo.value.code == 1008


def test_asgi_authorize_callback_grants_websocket(asgi_client, authorize_callback):
    authorize_callback(_allow_only('/app'))
    with asgi_client() as client:
        token = _token(client)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert _receive(ws)[0] == 'ACK'


def _session_denied_admin():
    config.authorize_callback = lambda user_info: False
    return Markdown('# Admin')


def test_asgi_session_authorize_callback_denies_autoload(asgi_client):
    with asgi_client({'/admin': _session_denied_admin}) as client:
        r = client.get('/admin/autoload.js', params={'bokeh-autoload-element': 'x'})
    assert r.status_code == 403


def test_asgi_session_authorize_callback_denies_websocket(asgi_client):
    from starlette.websockets import WebSocketDisconnect

    with asgi_client({'/user': markdown_app, '/admin': _session_denied_admin}) as client:
        token = _token(client, '/user')
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/admin/ws', subprotocols=['bokeh', token]):
                pass
    assert excinfo.value.code == 1008
