"""
In-process tests for the ``panel serve --server asgi|fastapi`` argument
handling. The subprocess based tests in ``test_serve.py`` can only observe
the running server, so the mapping from commandline arguments onto the ASGI
application and the uvicorn configuration is asserted here instead.
"""
import argparse
import importlib
import sys

import pytest

pytest.importorskip('uvicorn')

import uvicorn

from bokeh.server.tornado import DEFAULT_WEBSOCKET_MAX_MESSAGE_SIZE_BYTES
from starlette.testclient import TestClient

from panel.command import serve as serve_module
from panel.command.serve import Serve
from panel.config import config
from panel.io.asgi import PanelASGI
from panel.io.server import public_session_info
from panel.io.state import state
from panel.util import edit_readonly


class _Config:
    """Stands in for uvicorn.Config, which reconfigures logging on init."""

    def __init__(self, app, **kwargs):
        self.app = app
        self.kwargs = kwargs


@pytest.fixture
def invoke_asgi(monkeypatch, tmp_path):
    """
    Runs ``panel serve`` up to the point uvicorn takes over and returns the
    captured uvicorn configuration.
    """
    py = tmp_path / 'app.py'
    py.write_text("import panel as pn; pn.Row('# Example').servable(title='A')")

    captured: dict = {}

    class _Server:
        def __init__(self, config, on_started):
            captured['config'] = config
            captured['on_started'] = on_started

        def run(self):
            captured['ran'] = True

    monkeypatch.setattr(uvicorn, 'Config', _Config)
    monkeypatch.setattr(serve_module, '_uvicorn_server', _Server)

    def run(*argv, server='asgi'):
        parser = argparse.ArgumentParser()
        subcommand = Serve(parser=parser)
        args = parser.parse_args(
            [str(py), '--port', '0', '--server', server, *argv]
        )
        subcommand.invoke(args)
        assert captured['ran']
        return captured['config']

    base_url = state.base_url
    try:
        yield run
    finally:
        with edit_readonly(state):
            state.base_url = base_url
        config.autoreload = False
        config.session_history = 0
        config.basic_auth = None
        config.cookie_path = '/'
        Serve._static_dirs = {}
        for app in list(state._server_config):
            if isinstance(app, PanelASGI):
                state._server_config.pop(app, None)


def _panel_asgi(uv_config):
    app = uv_config.app
    if isinstance(app, PanelASGI):
        return app
    return app.state._panel_asgi_apps[0]


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    """
    Writes a plugin module next to the application and makes it importable
    the way ``--plugins`` resolves it, i.e. relative to the current directory.
    """
    def write(name, source):
        (tmp_path / f'{name}.py').write_text(source)
        monkeypatch.chdir(tmp_path)
        monkeypatch.delitem(sys.modules, name, raising=False)
        # The finder for the relative './' path entry is cached across tests
        importlib.invalidate_caches()
        return name
    return write


def test_serve_asgi_rejects_tornado_only_args(invoke_asgi, capsys):
    with pytest.raises(SystemExit):
        invoke_asgi('--enable-xsrf-cookies')
    err = capsys.readouterr().err
    assert '--enable-xsrf-cookies' in err
    assert '--server tornado' in err


def test_serve_asgi_rejects_rest_provider(invoke_asgi, capsys):
    with pytest.raises(SystemExit):
        invoke_asgi('--rest-provider', 'param')
    err = capsys.readouterr().err
    assert '--rest-provider is deprecated' in err
    assert '--plugins' in err


@pytest.mark.parametrize('server', ['asgi', 'fastapi'])
def test_serve_asgi_mcp_views(invoke_asgi, server, reuse_sessions):
    with config.set(mcp=False):
        app = invoke_asgi('--mcp', '--reuse-sessions', '--warm', server=server).app
        with TestClient(app) as client:
            for path in ('/app', '/app?mcp=0', '/app'):
                response = client.get(path)
                assert response.status_code == 200
                assert ('pn-mcp-overlay' in response.text) == (path == '/app')


def test_serve_asgi_session_info(invoke_asgi):
    asgi = _panel_asgi(invoke_asgi('--rest-session-info', '--session-history', '5'))
    with TestClient(asgi) as client:
        r = client.get('/session_info')
    assert r.status_code == 200
    assert r.json() == public_session_info()


def test_serve_asgi_session_history_does_not_serve_session_info(invoke_asgi):
    asgi = _panel_asgi(invoke_asgi('--session-history', '5'))
    with TestClient(asgi) as client:
        assert client.get('/session_info').status_code == 404


def test_serve_asgi_rejects_num_procs(invoke_asgi, capsys):
    with pytest.raises(SystemExit):
        invoke_asgi('--num-procs', '2')
    assert '--num-procs is not supported' in capsys.readouterr().err


def test_serve_asgi_defaults(invoke_asgi):
    uv_config = invoke_asgi()
    asgi = _panel_asgi(uv_config)

    assert isinstance(asgi, PanelASGI)
    assert list(asgi.core.applications) == ['/app']
    assert uv_config.kwargs == {
        'host': '0.0.0.0',  # noqa: S104
        'port': 0,
        'ws_max_size': DEFAULT_WEBSOCKET_MAX_MESSAGE_SIZE_BYTES,
    }


def test_serve_asgi_server_arguments(invoke_asgi):
    asgi = _panel_asgi(invoke_asgi(
        '--prefix', 'sub/path',
        '--session-token-expiration', '20',
        '--keep-alive', '1000',
        '--unused-session-lifetime', '5000',
        '--allow-websocket-origin', 'example.com',
    ))
    core = asgi.core

    assert core.prefix == '/sub/path'
    assert core.session_token_expiration == 20
    assert core._keep_alive_milliseconds == 1000
    assert core._unused_session_lifetime_milliseconds == 5000
    assert 'example.com:80' in core.websocket_origins


def test_serve_asgi_filters_tornado_only_kwargs(invoke_asgi):
    """
    ``_configure_panel`` returns arguments only the Tornado server accepts,
    e.g. the cookie settings backing Tornado's secure cookies. Passing them
    on would raise a TypeError, so serving has to succeed without them.
    """
    asgi = _panel_asgi(invoke_asgi('--cookie-path', '/sub'))
    assert isinstance(asgi, PanelASGI)
    assert config.cookie_path == '/sub'


def test_serve_asgi_static_dirs_and_liveness(invoke_asgi, tmp_path):
    assets = tmp_path / 'assets'
    assets.mkdir()
    asgi = _panel_asgi(invoke_asgi(
        '--static-dirs', f'assets={assets}', '--liveness',
        '--liveness-endpoint', 'alive'
    ))

    assert asgi._static_dirs == {'/assets': str(assets)}
    patterns = [pattern.pattern for pattern, _ in asgi._extra_routes]
    assert any('alive' in pattern for pattern in patterns)


def test_serve_asgi_index_and_redirect_arguments(invoke_asgi):
    asgi = _panel_asgi(invoke_asgi('--disable-index', '--disable-index-redirect'))
    assert not asgi._index_enabled
    assert not asgi._redirect_root


def test_serve_asgi_uvicorn_arguments(invoke_asgi):
    uv_config = invoke_asgi(
        '--address', '127.0.0.1', '--root-path', '/proxy',
        '--websocket-max-message-size', '1000', '--use-xheaders'
    )
    assert uv_config.kwargs == {
        'host': '127.0.0.1',
        'port': 0,
        'root_path': '/proxy',
        'ws_max_size': 1000,
        'proxy_headers': True,
        'forwarded_allow_ips': '*',
    }


def test_serve_asgi_root_path_sets_base_url(invoke_asgi):
    invoke_asgi('--root-path', '/proxy')
    # Relative paths are resolved against the base URL, so the trailing
    # slash has to be added, i.e. /app must not become /proxyapp.
    assert state.base_url == '/proxy/'


def test_serve_asgi_root_path_must_be_absolute(invoke_asgi):
    with pytest.raises(ValueError, match='must start with a leading slash'):
        invoke_asgi('--root-path', 'proxy')


def test_serve_asgi_unix_socket(invoke_asgi, tmp_path):
    socket = str(tmp_path / 'panel.sock')
    uv_config = invoke_asgi('--unix-socket', socket)
    assert uv_config.kwargs == {
        'uds': socket, 'ws_max_size': DEFAULT_WEBSOCKET_MAX_MESSAGE_SIZE_BYTES
    }


def test_serve_asgi_basic_auth_installs_auth_policy(invoke_asgi):
    from panel.auth import BasicAuthProvider
    from panel.io.auth import PanelAuthPolicy

    asgi = _panel_asgi(invoke_asgi('--basic-auth', 'my_password'))

    assert isinstance(asgi._auth_policy, PanelAuthPolicy)
    assert isinstance(asgi._auth_policy.provider, BasicAuthProvider)
    assert config.basic_auth == 'my_password'


@pytest.fixture
def admin_access_cleanup():
    admin = {name: getattr(config, name) for name in ('_admin', '_admin_password', '_admin_users', '_admin_log_level')}
    try:
        yield
    finally:
        config.param.update(**admin)
        state._admin_context = None


def test_serve_asgi_admin(invoke_asgi, admin_access_cleanup):
    asgi = _panel_asgi(invoke_asgi('--admin'))
    assert '/admin' in asgi.core.applications
    # The admin dashboard depends on the periodic cleanup callback its own
    # ApplicationContext adds, so the context must not be the generic one.
    assert asgi.core._applications['/admin'] is state._admin_context


def test_serve_asgi_admin_password(invoke_asgi, admin_access_cleanup):
    from starlette.testclient import TestClient

    asgi = _panel_asgi(invoke_asgi('--admin', '--admin-password', 'pw'))
    assert config.admin_password == 'pw'
    with TestClient(asgi) as client:
        r = client.get('/admin', follow_redirects=False)
        assert r.status_code == 302
        assert r.headers['location'] == 'admin/login'
        assert client.get('/admin/login').status_code == 200


def test_serve_asgi_admin_users_requires_server_auth(invoke_asgi, admin_access_cleanup):
    with pytest.raises(ValueError, match='requires server authentication'):
        invoke_asgi('--admin', '--admin-users', 'alice')


def test_serve_asgi_admin_users(invoke_asgi, admin_access_cleanup):
    invoke_asgi(
        '--admin', '--admin-users', 'alice', 'bob', '--basic-auth', 'pw',
        '--cookie-secret', 'secret'
    )
    assert config.admin_users == ['alice', 'bob']


def test_serve_fastapi_wraps_panel_asgi(invoke_asgi):
    pytest.importorskip('fastapi')
    from fastapi import FastAPI

    uv_config = invoke_asgi(server='fastapi')

    assert isinstance(uv_config.app, FastAPI)
    assert isinstance(_panel_asgi(uv_config), PanelASGI)


SUM_PLUGIN = """
from fastapi import APIRouter

ROUTER = APIRouter()

@ROUTER.get('/sum')
def sum_values(a: int = 0, b: int = 0):
    return a + b
"""


def test_serve_asgi_rejects_plugins(invoke_asgi, capsys):
    with pytest.raises(SystemExit):
        invoke_asgi('--plugins', 'some.module')
    err = capsys.readouterr().err
    assert '--plugins is not supported with --server asgi' in err
    assert '--server fastapi' in err


def test_serve_fastapi_plugin_router(invoke_asgi, plugin):
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from starlette.testclient import TestClient

    name = plugin('sum_plugin', SUM_PLUGIN)
    app = invoke_asgi('--plugins', name, server='fastapi').app

    # The lifespan is not run, i.e. the Panel applications are not started,
    # since the plugin route must be dispatched to FastAPI without them.
    assert TestClient(app).get('/sum?a=3&b=39').json() == 42


def test_serve_fastapi_plugin_routers_list(invoke_asgi, plugin):
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from starlette.testclient import TestClient

    name = plugin('multi_plugin', """
from fastapi import APIRouter

first = APIRouter()
second = APIRouter()

@first.get('/first')
def first_route():
    return 1

@second.get('/second')
def second_route():
    return 2

ROUTER = [first, second]
""")
    client = TestClient(invoke_asgi('--plugins', name, server='fastapi').app)

    assert client.get('/first').json() == 1
    assert client.get('/second').json() == 2


def test_serve_fastapi_plugin_route_wins_over_panel_index(invoke_asgi, plugin):
    """
    Panel serves the index page as a convenience, so a plugin declaring the
    root route must take it over.
    """
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from starlette.testclient import TestClient

    name = plugin('index_plugin', """
from fastapi import APIRouter

ROUTER = APIRouter()

@ROUTER.get('/')
def index():
    return 'plugin index'
""")
    app = invoke_asgi('--plugins', name, server='fastapi').app

    assert TestClient(app).get('/').json() == 'plugin index'


def test_serve_fastapi_plugin_module_not_found(invoke_asgi):
    pytest.importorskip('fastapi')
    with pytest.raises(Exception, match='could not be found'):
        invoke_asgi('--plugins', 'not_a_module', server='fastapi')


def test_serve_fastapi_plugin_without_router(invoke_asgi, plugin):
    pytest.importorskip('fastapi')

    name = plugin('empty_plugin', 'X = 1\n')
    with pytest.raises(Exception, match='does not declare a ROUTER'):
        invoke_asgi('--plugins', name, server='fastapi')


def test_serve_fastapi_plugin_with_tornado_routes(invoke_asgi, plugin):
    pytest.importorskip('fastapi')

    name = plugin('tornado_plugin', """
from tornado.web import RequestHandler

class Handler(RequestHandler):
    def get(self):
        self.write('ok')

ROUTES = [('/sum', Handler, {})]
""")
    with pytest.raises(Exception, match='can only be served with --server tornado'):
        invoke_asgi('--plugins', name, server='fastapi')


def test_serve_fastapi_plugin_router_wrong_type(invoke_asgi, plugin):
    pytest.importorskip('fastapi')

    name = plugin('invalid_plugin', 'ROUTER = object()\n')
    with pytest.raises(Exception, match='must be a fastapi.APIRouter'):
        invoke_asgi('--plugins', name, server='fastapi')
