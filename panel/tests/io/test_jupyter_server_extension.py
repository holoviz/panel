import ast
import json
import os
import socket
import sys

from unittest.mock import AsyncMock

import pytest

pytest.importorskip("jupyter_server")

from jupyter_server.serverapp import ServerApp
from tornado.httpclient import AsyncHTTPClient, HTTPClientError, HTTPRequest
from tornado.httputil import HTTPHeaders, HTTPServerRequest, RequestStartLine
from tornado.web import HTTPError
from tornado.websocket import websocket_connect

import panel.io.jupyter_server_extension as jse

from panel.io.jupyter_server_extension import (
    ExtensionStaticHandler, PanelJupyterHandler,
    _load_jupyter_server_extension, find_extension_dist, generate_executor,
)
from panel.io.resources import JUPYTER_ENDPOINT_ENV, jupyter_endpoint_available


class _WebApp:

    settings = {'base_url': '/'}

    def add_handlers(self, host_pattern, host_handlers):
        pass


class _App:

    web_app = _WebApp()


def test_server_extension_announces_endpoint_to_kernels(monkeypatch):
    # Registers the variable so monkeypatch removes it again afterwards.
    monkeypatch.setenv(JUPYTER_ENDPOINT_ENV, '')
    assert not jupyter_endpoint_available()

    _load_jupyter_server_extension(_App())

    assert os.environ[JUPYTER_ENDPOINT_ENV]
    assert jupyter_endpoint_available()


@pytest.fixture
def extension_package(tmp_path, monkeypatch):
    package = tmp_path / 'panel_test_ext'
    dist = package / 'dist'
    dist.mkdir(parents=True)
    (package / '__init__.py').write_text('raise RuntimeError("must not be imported")')
    (dist / 'panel-test-ext.bundle.js').write_text('export default {}')
    monkeypatch.syspath_prepend(str(tmp_path))
    return dist


def test_find_extension_dist_does_not_import(extension_package):
    assert find_extension_dist('panel-test-ext') == extension_package
    assert 'panel_test_ext' not in sys.modules


@pytest.mark.parametrize('name', ['panel-test-missing', '..', 'os.path', ''])
def test_find_extension_dist_unresolvable(name):
    assert find_extension_dist(name) is None


def test_extension_static_handler_resolves_unregistered_extension(extension_package):
    root = {}
    path = ExtensionStaticHandler.get_absolute_path(
        root, os.path.join('panel-test-ext', 'panel-test-ext.bundle.js')
    )

    assert root == {'panel-test-ext': extension_package}
    assert path == str(extension_package / 'panel-test-ext.bundle.js')


MALICIOUS = "x'+str(__import__('os').system('id>pwned'))+r'\\\n\"\"\"\r\n.py"


def _assigned_constants(source):
    assigned = {
        node.targets[0].id: node.value for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }
    return assigned['app'], assigned['executor'].args[1:]


def test_generate_executor_escapes_values():
    source = generate_executor(MALICIOUS, MALICIOUS + 'token', MALICIOUS + 'root')

    app, (token, root_url) = _assigned_constants(source)

    assert isinstance(app, ast.Constant) and app.value == MALICIOUS
    assert isinstance(token, ast.Constant) and token.value == MALICIOUS + 'token'
    assert isinstance(root_url, ast.Constant) and root_url.value == MALICIOUS + 'root'
    assert 'system' not in {
        node.func.attr for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }


class _Application:

    def __init__(self, root_dir):
        self.settings = {'server_root_dir': str(root_dir), 'login_url': '/login'}


def _handler(root_dir='.', headers=None):
    handler = PanelJupyterHandler.__new__(PanelJupyterHandler)
    handler.application = _Application(root_dir)
    handler.request = HTTPServerRequest(
        start_line=RequestStartLine('GET', '/panel-preview/render/app.py', 'HTTP/1.1'),
        headers=HTTPHeaders({'Host': 'localhost:8888', **(headers or {})}),
    )
    handler.skip_check_origin = lambda: False
    return handler


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Site': 'same-origin'},
    {'Sec-Fetch-Site': 'same-origin', 'Referer': 'http://localhost:8888/lab'},
    {'Referer': 'http://localhost:8888/lab'},
])
def test_is_same_origin(headers):
    assert _handler(headers=headers)._is_same_origin()


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Site': 'none'},
    {'Sec-Fetch-Site': 'cross-site'},
    {'Sec-Fetch-Site': 'same-site'},
    {'Sec-Fetch-Site': 'cross-site', 'Referer': 'http://localhost:8888/lab'},
    {'Sec-Fetch-Site': 'same-origin', 'Referer': 'http://localhost:8888/login?next=/x'},
    {'Sec-Fetch-Site': 'same-origin', 'Referer': 'http://localhost:8888/hub/login'},
    {'Referer': 'http://evil.example.com/'},
    {},
])
def test_is_not_same_origin(headers):
    assert not _handler(headers=headers)._is_same_origin()


@pytest.fixture
def server_root(tmp_path):
    root = tmp_path / 'root'
    (root / 'sub').mkdir(parents=True)
    (root / 'sub' / 'app.py').write_text('')
    (tmp_path / 'outside.py').write_text('')
    (tmp_path / 'linked').mkdir()
    (tmp_path / 'linked' / 'app.py').write_text('')
    (root / 'link').symlink_to(tmp_path / 'linked', target_is_directory=True)
    return root


def test_nb_path_inside_root(server_root):
    path = _handler(server_root).nb_path('sub/app.py', require_file=True)
    assert path == server_root / 'sub' / 'app.py'


def test_nb_path_keeps_symlink_inside_root(server_root):
    path = _handler(server_root).nb_path('link/app.py', require_file=True)
    assert path == server_root / 'link' / 'app.py'


@pytest.mark.parametrize('path, status', [
    ('{outside}', 403),
    ('../outside.py', 403),
    ('sub/../../outside.py', 403),
    ('link/../../outside.py', 403),
    ('sub/missing.py', 404),
    ('sub', 404),
    ('sub/app.py\0', 400),
])
def test_nb_path_rejected(server_root, path, status):
    path = path.format(outside=server_root.parent / 'outside.py')
    with pytest.raises(HTTPError) as excinfo:
        _handler(server_root).nb_path(path, require_file=True)
    assert excinfo.value.status_code == status


def test_nb_path_layout_does_not_require_file(server_root):
    path = _handler(server_root).nb_path('sub/missing.ipynb')
    assert path == server_root / 'sub' / 'missing.ipynb'


def test_find_extension_dist_ignores_namespace_package(tmp_path, monkeypatch):
    (tmp_path / 'panel_test_ns' / 'dist').mkdir(parents=True)
    monkeypatch.syspath_prepend(str(tmp_path))
    assert find_extension_dist('panel-test-ns') is None


def test_find_extension_dist_ignores_implicit_cwd_package(tmp_path, monkeypatch):
    (tmp_path / 'panel_test_cwd' / 'dist').mkdir(parents=True)
    (tmp_path / 'panel_test_cwd' / '__init__.py').write_text('')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'path', ['', *sys.path])
    assert find_extension_dist('panel-test-cwd') is None


TOKEN = 'panel-test-token'


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class _Server:

    def __init__(self, app, port, root):
        self.app = app
        self.url = f'http://127.0.0.1:{port}'
        self.root = root
        self.cookie = None

    async def fetch(self, path, headers=None, auth=True, **kwargs):
        headers = dict(headers or {})
        if auth:
            headers['Cookie'] = self.cookie
        return await AsyncHTTPClient().fetch(
            self.url + path, headers=headers, raise_error=False,
            follow_redirects=False, **kwargs
        )

    async def ws_connect(self, path, headers=None, auth=True):
        headers = dict(headers or {})
        if auth:
            headers['Cookie'] = self.cookie
        request = HTTPRequest(self.url.replace('http', 'ws') + path, headers=headers)
        return await websocket_connect(request, subprotocols=['bokeh', 'token'])


@pytest.fixture
async def jupyter_server(tmp_path, monkeypatch):
    for var in ('JUPYTER_RUNTIME_DIR', 'JUPYTER_CONFIG_DIR', 'JUPYTER_DATA_DIR'):
        monkeypatch.setenv(var, str(tmp_path / var.lower()))
    monkeypatch.setenv(JUPYTER_ENDPOINT_ENV, '')
    kernel_dir = tmp_path / 'jupyter_data_dir' / 'kernels' / 'not-python'
    kernel_dir.mkdir(parents=True)
    (kernel_dir / 'kernel.json').write_text(json.dumps({
        'argv': ['false', '{connection_file}'], 'display_name': 'R', 'language': 'R'
    }))
    root = tmp_path / 'root'
    (root / 'sub').mkdir(parents=True)
    (root / 'sub' / 'app.py').write_text('')
    (root / 'sub' / 'app.ipynb').write_text(json.dumps({
        'cells': [], 'nbformat': 4, 'nbformat_minor': 5,
        'metadata': {'kernelspec': {'name': 'python3'}},
    }))
    (root / 'sub' / 'r.ipynb').write_text(json.dumps({
        'cells': [], 'nbformat': 4, 'nbformat_minor': 5,
        'metadata': {'kernelspec': {'name': 'not-python'}},
    }))
    (tmp_path / 'outside.py').write_text('')
    (tmp_path / 'linked').mkdir()
    (tmp_path / 'linked' / 'app.py').write_text('')
    (root / 'link').symlink_to(tmp_path / 'linked', target_is_directory=True)

    port = _free_port()
    app = ServerApp.instance()
    app.init_signal = lambda: None
    # On Windows this swaps the global event loop policy, which leaks into
    # later tests and uses asyncio APIs deprecated in Python 3.14.
    app._init_asyncio_patch = lambda: None
    app.initialize(argv=[
        f'--port={port}', '--ip=127.0.0.1', f'--ServerApp.root_dir={root}',
        f'--IdentityProvider.token={TOKEN}', '--ServerApp.open_browser=False',
        '--ServerApp.jpserver_extensions', 'panel.io.jupyter_server_extension=True',
    ], new_httpserver=True)
    # Stops every request that gets as far as starting a kernel.
    app.kernel_manager.start_kernel = AsyncMock(side_effect=RuntimeError('no kernels in tests'))
    server = _Server(app, port, root)
    response = await server.fetch(f'/api/status?token={TOKEN}', auth=False)
    server.cookie = '; '.join(
        cookie.split(';', 1)[0] for cookie in response.headers.get_list('Set-Cookie')
    )
    try:
        yield server
    finally:
        app.http_server.stop()
        ServerApp.clear_instance()


@pytest.fixture
def open_spy(monkeypatch):
    calls = []

    def spy(*args, **kwargs):
        calls.append(args)
        return open(*args, **kwargs)
    monkeypatch.setattr(jse, 'open', spy, raising=False)
    return calls


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Site': 'cross-site'},
    {'Sec-Fetch-Site': 'same-site'},
    {'Sec-Fetch-Site': 'none'},
    {'Referer': 'http://evil.example.com/'},
    {},
])
@pytest.mark.parametrize('path', ['sub/app.py', 'sub/app.ipynb'])
async def test_render_requires_confirmation(jupyter_server, open_spy, headers, path):
    response = await jupyter_server.fetch(f'/panel-preview/render/{path}?kernel=python3&x=%22', headers)

    assert response.code == 200
    body = response.body.decode('utf-8')
    assert 'id="confirm-run"' in body
    assert f'<span id="confirm-path">{path.replace("/", os.sep)}</span>' in body
    assert '<span id="confirm-kernel">python3</span>' in body
    assert f'href="/panel-preview/render/{path}?kernel=python3&amp;x=%22"' in body
    assert "frame-ancestors 'self'" in response.headers['Content-Security-Policy']
    jupyter_server.app.kernel_manager.start_kernel.assert_not_called()
    assert open_spy == []


@pytest.mark.skipif(sys.platform == 'win32', reason='< and > are not allowed in Windows filenames')
async def test_render_confirmation_escapes_values(jupyter_server):
    name = '<img src=x onerror=alert(1)>.py'
    (jupyter_server.root / name).write_text('')
    response = await jupyter_server.fetch(
        '/panel-preview/render/%3Cimg%20src=x%20onerror=alert(1)%3E.py?kernel=%3Cb%3E"',
        {'Sec-Fetch-Site': 'cross-site'}
    )

    body = response.body.decode('utf-8')
    assert response.code == 200
    assert '<img' not in body and '<b>' not in body
    assert '&lt;img src=x onerror=alert(1)&gt;.py' in body
    assert '&lt;b&gt;&#34;' in body


async def test_render_confirmation_after_login_redirect(jupyter_server):
    response = await jupyter_server.fetch('/panel-preview/render/sub/app.py', {
        'Sec-Fetch-Site': 'same-origin',
        'Referer': f'{jupyter_server.url}/login?next=/panel-preview/render/sub/app.py',
    })

    assert response.code == 200
    assert b'id="confirm-run"' in response.body
    jupyter_server.app.kernel_manager.start_kernel.assert_not_called()


@pytest.mark.parametrize('path, status', [
    ('../outside.py', 403),
    ('sub/..%2F..%2Foutside.py', 403),
    ('%2Ftmp%2Foutside.py', 403),
    ('sub/missing.py', 404),
    ('sub/app.py%00', 400),
])
@pytest.mark.parametrize('fetch_site', ['same-origin', 'cross-site'])
async def test_render_rejects_invalid_paths(jupyter_server, path, status, fetch_site):
    response = await jupyter_server.fetch(
        f'/panel-preview/render/{path}', {'Sec-Fetch-Site': fetch_site}
    )

    assert response.code == status
    jupyter_server.app.kernel_manager.start_kernel.assert_not_called()


@pytest.mark.parametrize('path', ['sub/app.py', 'link/app.py'])
async def test_render_same_origin_starts_kernel(jupyter_server, path):
    response = await jupyter_server.fetch(
        f'/panel-preview/render/{path}', {'Sec-Fetch-Site': 'same-origin'}
    )

    assert response.code == 500
    start_kernel = jupyter_server.app.kernel_manager.start_kernel
    start_kernel.assert_called_once()
    assert start_kernel.call_args.kwargs['path'] == str((jupyter_server.root / path).parent)


async def test_render_same_origin_notebook_kernelspec(jupyter_server):
    await jupyter_server.fetch(
        '/panel-preview/render/sub/app.ipynb', {'Sec-Fetch-Site': 'same-origin'}
    )

    start_kernel = jupyter_server.app.kernel_manager.start_kernel
    assert start_kernel.call_args.kwargs['kernel_name'] == 'python3'


@pytest.mark.parametrize('url, error', [
    ('sub/app.py?kernel=not-python', "Kernel 'not-python' is not a Python kernel"),
    ('sub/r.ipynb', "Kernel 'not-python' is not a Python kernel"),
    ('sub/app.py?kernel=missing', "No such kernel 'missing'"),
])
async def test_render_rejects_non_python_kernels(jupyter_server, url, error):
    response = await jupyter_server.fetch(
        f'/panel-preview/render/{url}', {'Sec-Fetch-Site': 'same-origin'}
    )

    body = response.body.decode('utf-8')
    assert response.code == 200
    assert error.replace("'", '&#39;') in body
    assert '<option value="python3">' in body
    assert '<option value="not-python">' not in body
    jupyter_server.app.kernel_manager.start_kernel.assert_not_called()


async def test_render_unauthenticated_redirects_to_login(jupyter_server):
    response = await jupyter_server.fetch(
        '/panel-preview/render/sub/app.py', {'Sec-Fetch-Site': 'same-origin'}, auth=False
    )

    assert response.code == 302
    assert '/login' in response.headers['Location']


@pytest.mark.parametrize('headers, status', [
    ({'Sec-Fetch-Site': 'same-origin'}, 200),
    ({'Referer': 'http://127.0.0.1/lab'}, 403),
    ({'Sec-Fetch-Site': 'none'}, 403),
    ({'Sec-Fetch-Site': 'cross-site'}, 403),
    ({}, 403),
])
async def test_layout_requires_same_origin(jupyter_server, open_spy, headers, status):
    (jupyter_server.root / 'sub' / '.app.ipynb.layout').write_text('{"a": 1}')

    response = await jupyter_server.fetch('/panel-preview/layout/sub/app.ipynb', headers)

    assert response.code == status
    assert bool(open_spy) == (status == 200)


async def test_layout_rejects_outside_root(jupyter_server):
    response = await jupyter_server.fetch(
        '/panel-preview/layout/../outside.py', {'Sec-Fetch-Site': 'same-origin'}
    )
    assert response.code == 403


class _ResourceComponent:

    _stylesheets = ['__init__.py']


STATIC_PATHS = [
    '/panel-preview/static/js/bokeh.min.js',
    '/panel-preview/static/extensions/panel/panel.min.js',
    f'/panel-preview/components/{__name__}/_ResourceComponent/_stylesheets/__init__.py',
]


@pytest.mark.parametrize('path', STATIC_PATHS)
async def test_static_handlers_require_authentication(jupyter_server, path):
    response = await jupyter_server.fetch(path, auth=False)
    assert response.code == 403


@pytest.mark.parametrize('path', STATIC_PATHS)
async def test_static_handlers_serve_authenticated(jupyter_server, path):
    response = await jupyter_server.fetch(path)
    assert response.code == 200


async def test_ws_proxy_requires_authentication(jupyter_server):
    with pytest.raises(HTTPClientError) as excinfo:
        await jupyter_server.ws_connect(
            '/panel-preview/render/sub/app.py/ws', {'Origin': jupyter_server.url}, auth=False
        )
    assert excinfo.value.code == 403


async def test_ws_proxy_rejects_foreign_origin(jupyter_server):
    with pytest.raises(HTTPClientError) as excinfo:
        await jupyter_server.ws_connect(
            '/panel-preview/render/sub/app.py/ws', {'Origin': 'http://evil.example.com'}
        )
    assert excinfo.value.code == 403


async def test_ws_proxy_accepts_same_origin(jupyter_server):
    conn = await jupyter_server.ws_connect(
        '/panel-preview/render/sub/app.py/ws', {'Origin': jupyter_server.url}
    )
    # The bogus token is rejected only after the handshake succeeded.
    assert await conn.read_message() is None
    conn.close()
