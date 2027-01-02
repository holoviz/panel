import asyncio
import datetime as dt
import gzip
import importlib.util
import json
import logging
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import warnings
import weakref

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from unittest.mock import patch
from urllib.parse import urljoin

import param
import pytest
import requests

from bokeh.client import pull_session
from bokeh.events import ButtonClick
from bokeh.models import ImportedStyleSheet
from bokeh.util.token import (
    generate_jwt_token, generate_session_id, get_session_id,
)
from packaging.version import Version
from tornado.ioloop import IOLoop

from panel.config import config
from panel.io import state
from panel.io.application import Application
from panel.io.compile import check_cli_tool
from panel.io.resources import DIST_DIR, JS_VERSION
from panel.io.server import (
    _MAX_APP_PATH_CHARS, _MAX_ROUTE_PARAM_VALUE_CHARS, INDEX_HTML, RootHandler,
    _normalize_app_path, _path_template_to_tornado_route, async_execute,
    get_server, public_session_info, set_curdoc,
)
from panel.layout import Row
from panel.models import HTML as BkHTML
from panel.models.tabulator import TABULATOR_VERSION, TableEditEvent
from panel.pane import Bokeh, Markdown
from panel.param import ParamFunction
from panel.reactive import ReactiveHTML
from panel.template import BootstrapTemplate
from panel.tests import util as test_util
from panel.tests.util import (
    get_open_ports, reverse_proxy as reverse_proxy_ctx, serve_and_request,
    serve_and_wait, unix_only, wait_for_server, wait_until,
)
from panel.util.warnings import PanelUserWarning
from panel.widgets import (
    Button, Tabulator, TextEditor, TextInput,
)

PYTEST_VERSION = Version(pytest.__version__).release


@pytest.mark.xdist_group(name="server")
def test_get_server(html_server_session):
    html, server, session, port = html_server_session

    assert server.port == port
    root = session.document.roots[0]
    assert isinstance(root, BkHTML)
    assert root.text == '&lt;h1&gt;Title&lt;/h1&gt;'


@pytest.mark.parametrize(
    ('route', 'expected'),
    [
        ('/', '/'),
        ('/app', '/app'),
        ('/user/{name}', '/user/(?P<name>[^/]+)'),
        ('/files/{filepath:path}', '/files(?:/(?P<filepath>.*))?'),
        ('/measure/{value:int}', '/measure/(?P<value>[+-]?[0-9]+)'),
        (
            '/measure/{value:float}',
            '/measure/(?P<value>[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?)'
        ),
        (
            '/run/{uid:uuid}',
            '/run/(?P<uid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})'
        ),
        ('/assets.v1/{name}', '/assets\\.v1/(?P<name>[^/]+)'),
        ('/user/([^/]+)', '/user/([^/]+)'),
    ]
)
def test_path_template_to_tornado_route_mapping(route, expected):
    assert _path_template_to_tornado_route(route) == expected


@pytest.mark.parametrize(
    'route',
    [
        '/user/{name',
        '/user/name}',
        '/user/{name:bad}',
        '/user/prefix-{name}',
        '/user/{name}-suffix',
    ]
)
def test_path_template_to_tornado_route_invalid_templates(route):
    with pytest.raises(ValueError, match='Invalid path template segment'):
        _path_template_to_tornado_route(route)


def test_normalize_app_path_prefix_boundary():
    assert _normalize_app_path('/pre/user/alice', '/pre') == '/user/alice'
    assert _normalize_app_path('/prefix/user/alice', '/pre') == '/prefix/user/alice'
    assert _normalize_app_path('/pre/user/alice/ws', '/pre', suffix='/ws') == '/user/alice'


@pytest.mark.xdist_group(name="server")
def test_server_update(html_server_session):
    html, server, session, port = html_server_session

    html.object = '<h1>New Title</h1>'
    session.pull()
    root = session.document.roots[0]
    assert isinstance(root, BkHTML)
    assert root.text == '&lt;h1&gt;New Title&lt;/h1&gt;'

@pytest.mark.xdist_group(name="server")
def test_server_change_io_state(html_server_session):
    html, server, session, port = html_server_session

    def handle_event(event):
        assert state.curdoc is session.document

    html.param.watch(handle_event, 'object')
    html._server_change(session.document, None, None, 'text', '<h1>Title</h1>', '<h1>New Title</h1>')


def test_server_static_dirs():
    html = Markdown('# Title')

    static = {'tests': os.path.dirname(__file__)}

    r = serve_and_request(html, static_dirs=static, suffix="/tests/test_server.py")

    with open(__file__, encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_get_server_warns_on_unknown_option(tmp_path):
    with pytest.warns(PanelUserWarning, match="'static_dics'.*Did you mean 'static_dirs'"):
        server = get_server(
            Markdown('# Title'), address='127.0.0.1', static_dics={'assets': str(tmp_path)}
        )
    server.stop()


def test_get_server_known_passthrough_options_do_not_warn():
    # Options of Panel's Server, Bokeh's Server and BokehTornado, and Tornado
    with warnings.catch_warnings():
        warnings.simplefilter('error', PanelUserWarning)
        server = get_server(
            Markdown('# Title'), address='127.0.0.1', num_loops=1, use_xheaders=True,
            keep_alive_milliseconds=1000, http_server_kwargs={}, websocket_ping_interval=10,
            use_forwarded_uri=True
        )
    server.stop()


def test_server_non_ascii_route():
    r = serve_and_request({'/儀表板': Markdown('# Title')}, suffix='/%E5%84%80%E8%A1%A8%E6%9D%BF')

    assert r.status_code == 200


def test_server_non_ascii_route_index_link(port):
    r = serve_and_request(
        {'/儀表板': Markdown('# Title'), '/plain': Markdown('# Plain')},
        port=port, use_index=True, index=INDEX_HTML, redirect_root=False, suffix='/'
    )

    assert 'href="./%E5%84%80%E8%A1%A8%E6%9D%BF"' in r.content.decode('utf-8')


def test_server_static_dirs_etag_updates_when_file_changes(tmp_path):
    target = tmp_path / 'app.js'
    target.write_bytes(b'console.log(1)\n')

    port = serve_and_wait(Markdown('# Title'), static_dirs={'assets': str(tmp_path)})
    url = f'http://127.0.0.1:{port}/assets/app.js'

    r1 = requests.get(url, timeout=30)
    assert r1.status_code == 200
    etag = r1.headers['Etag']
    assert requests.get(url, headers={'If-None-Match': etag}, timeout=30).status_code == 304

    # A different size changes the ETag even where mtimes are coarse
    target.write_bytes(b'console.log("changed")\n')

    r2 = requests.get(url, headers={'If-None-Match': etag}, timeout=30)
    assert r2.status_code == 200
    assert r2.text == 'console.log("changed")\n'
    assert r2.headers['Etag'] != etag


def test_server_non_ascii_route_index_display(port):
    r = serve_and_request(
        {'/naïve': Markdown('# Title'), '/plain': Markdown('# Plain')},
        port=port, use_index=True, index=INDEX_HTML, redirect_root=False, suffix='/'
    )

    content = r.content.decode('utf-8')
    assert 'href="./na%C3%AFve"' in content
    assert 'data-search="naïve /naïve"' in content
    assert '<h2 class="pn-card-title">naïve</h2>' in content
    assert '<span class="pn-card-path">/naïve</span>' in content
    assert 'na%c3%afve /na%c3%afve' not in content

def test_server_prefix_root_redirect():
    html = Markdown('# Title')

    response = serve_and_request(html, prefix="/foo", suffix="/foo")

    assert len(response.history)
    redirect = response.history[0]
    assert redirect.status_code == 302
    assert redirect.url.endswith('/foo')

    assert response.status_code == 200
    assert response.url.endswith('/foo/')

@pytest.mark.parametrize('suffix', ['/foo', '/foo/'])
def test_server_prefix_root_redirects_to_single_app(suffix):
    response = serve_and_request({'app': Markdown('# Title')}, prefix='/foo', suffix=suffix)

    assert response.status_code == 200
    assert response.url.endswith('/foo/app')

@pytest.mark.parametrize('prefix', ['', '/sub'])
def test_server_wsgi_app_mounted_on_subpath(prefix, monkeypatch):
    import types

    # Flask is not a test dependency so a minimal WSGI app stands in for it
    class Flask:
        def __call__(self, environ, start_response):
            body = f"{environ['SCRIPT_NAME']}|{environ['PATH_INFO']}".encode()
            start_response('200 OK', [('Content-Type', 'text/plain')])
            return [body]

    monkeypatch.setitem(sys.modules, 'flask', types.SimpleNamespace(Flask=Flask))

    port = serve_and_wait({'/flask': Flask(), 'app': Markdown('# Title')}, prefix=prefix)
    base = f'http://127.0.0.1:{port}{prefix}'

    r = requests.get(f'{base}/flask/app', timeout=30)
    assert r.status_code == 200
    assert r.text == f'{prefix}/flask|/app'

    r = requests.get(f'{base}/flask/a/b?x=1', timeout=30)
    assert r.text == f'{prefix}/flask|/a/b'

    r = requests.get(f'{base}/flask/', timeout=30)
    assert r.text == f'{prefix}/flask|/'

    r = requests.get(f'{base}/app', timeout=30)
    assert r.status_code == 200

@pytest.mark.parametrize('auth', [
    {'basic_auth': 'secret-password'},
    {'oauth_provider': 'github', 'oauth_key': 'key', 'oauth_secret': 'secret'},
])
def test_server_wsgi_app_with_authentication_raises(auth, monkeypatch):
    import types

    from panel.config import config

    class Flask:
        def __call__(self, environ, start_response):
            start_response('200 OK', [('Content-Type', 'text/plain')])
            return [b'']

    monkeypatch.setitem(sys.modules, 'flask', types.SimpleNamespace(Flask=Flask))
    monkeypatch.setattr(config, 'oauth_provider', None)
    monkeypatch.setattr(config, 'oauth_key', None)
    monkeypatch.setattr(config, 'oauth_secret', None)
    monkeypatch.setattr(config, 'cookie_secret', None)

    with pytest.raises(ValueError, match=r"WSGI applications \(/flask/\) cannot be served with authentication"):
        get_server(
            {'/flask': Flask(), 'app': Markdown('# Title')},
            port=0, address='127.0.0.1', cookie_secret='cookie-secret', **auth
        )

def test_server_doc_page_is_not_cached():
    # The document page embeds a short-lived Bokeh session token, so it must
    # not be cached by the browser (a stale token breaks the WebSocket).
    html = Markdown('# Title')

    r = serve_and_request(html)

    assert r.status_code == 200
    assert r.headers.get('Cache-Control') == 'no-store'

def test_warn_if_ws_token_too_large():
    from panel.io import server as _server

    _server._ws_token_size_warned.clear()
    path = "/big-token-app"
    small = "x" * 100
    big = "x" * (_server.WS_TOKEN_SIZE_WARNING_THRESHOLD + 1)

    try:
        with patch.object(_server, "logger") as mock_logger:
            # A small token does not warn.
            _server._warn_if_ws_token_too_large(path, small)
            assert mock_logger.warning.call_count == 0

            # A large token warns once.
            _server._warn_if_ws_token_too_large(path, big)
            assert mock_logger.warning.call_count == 1

            # The same app path does not warn again.
            _server._warn_if_ws_token_too_large(path, big)
            assert mock_logger.warning.call_count == 1
    finally:
        _server._ws_token_size_warned.clear()


def test_guest_endpoint_serves_static_asset_before_login(port):
    # A login template may reference assets from a --static-dirs directory, so
    # that directory has to be reachable before the user is authenticated.
    static = {'tests': os.path.dirname(INDEX_HTML)}
    serve_and_wait(
        Markdown('# Title'), port=port, basic_auth="secret-password",
        cookie_secret="cookie-secret", oauth_guest_endpoints=['/tests/*'],
        static_dirs=static,
    )
    r = requests.get(f"http://127.0.0.1:{port}/tests/index.html", allow_redirects=False)
    assert r.status_code == 200


def test_unauthenticated_websocket_returns_403(port):
    # An unauthenticated WebSocket upgrade cannot be redirected to a login page,
    # so it must be rejected with a clean 403 rather than raising server-side.
    import asyncio

    from tornado.httpclient import HTTPClientError
    from tornado.websocket import websocket_connect

    html = Markdown('# Title')
    serve_and_wait(
        html, port=port, basic_auth="secret-password", cookie_secret="cookie-secret"
    )

    async def _connect():
        url = f"ws://localhost:{port}/ws"
        try:
            await websocket_connect(url, connect_timeout=10)
            return None  # handshake unexpectedly succeeded
        except HTTPClientError as e:
            return e.code

    assert asyncio.run(_connect()) == 403

def _autoload_args(port, app):
    return (
        f"bokeh-autoload-element=1002&bokeh-app-path=/{app}"
        f"&bokeh-absolute-url=http://localhost:{port}/{app}"
    )


AUTH_PASSWORD = 'secret-password'
AUTH_COOKIE_SECRET = 'cookie-secret'


def _login_user(port, user):
    client = requests.Session()
    client.post(
        f"http://localhost:{port}/login", data={'username': user, 'password': AUTH_PASSWORD},
        timeout=10
    )
    assert 'user' in client.cookies
    return client


def _page_token(port, app, client=requests, **params):
    r = client.get(f"http://localhost:{port}/{app}", params=params, timeout=10)
    assert r.status_code == 200
    return r.text.split('"token":')[1].split('"')[1]


async def _ws_open(port, app, token, client=None, headers=None):
    """
    Opens the websocket of an app with the given session token and returns
    the HTTP status of a rejected handshake, 'ACK' if the session was opened
    or None if the server closed the connection.
    """
    from tornado.httpclient import HTTPClientError, HTTPRequest
    from tornado.websocket import websocket_connect

    headers = dict(headers or {})
    if client is not None:
        headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in client.cookies.items())
    try:
        ws = await websocket_connect(
            HTTPRequest(f"ws://localhost:{port}/{app}/ws", headers=headers, connect_timeout=10),
            subprotocols=['bokeh', token]
        )
    except HTTPClientError as e:
        return e.code
    header = await ws.read_message()
    ws.close()
    return None if header is None else json.loads(header)['msgtype']


def _session_denied_admin():
    config.authorize_callback = lambda user_info: False
    return Markdown('# Admin')


def test_authorize_callback_applies_to_autoload_js(port):
    paths = []

    def authorize(user_info, path):
        paths.append(path)
        return path == '/user'

    with config.set(authorize_callback=authorize):
        serve_and_wait({'user': Markdown('user'), 'admin': Markdown('admin')}, port=port)
        r = requests.get(f"http://localhost:{port}/admin/autoload.js?{_autoload_args(port, 'admin')}", timeout=10)
        assert r.status_code == 403
        r = requests.get(f"http://localhost:{port}/user/autoload.js?{_autoload_args(port, 'user')}", timeout=10)
        assert r.status_code == 200
    assert paths == ['/admin', '/user']


def test_authorize_callback_applies_to_websocket(port):
    with config.set(authorize_callback=lambda user_info, path: path == '/user'):
        serve_and_wait({'user': Markdown('user'), 'admin': Markdown('admin')}, port=port)
        token = _page_token(port, 'user')
        assert asyncio.run(_ws_open(port, 'admin', token)) == 403
        assert asyncio.run(_ws_open(port, 'user', token)) == 'ACK'


def test_session_authorize_callback_applies_to_autoload_js(port):
    serve_and_wait({'admin': _session_denied_admin}, port=port)
    r = requests.get(f"http://localhost:{port}/admin/autoload.js?{_autoload_args(port, 'admin')}", timeout=10)
    assert r.status_code == 403


def test_session_authorize_callback_applies_to_websocket(port):
    serve_and_wait({'user': Markdown('user'), 'admin': _session_denied_admin}, port=port)
    token = _page_token(port, 'user')
    assert asyncio.run(_ws_open(port, 'admin', token)) is None
    assert asyncio.run(_ws_open(port, 'user', token)) == 'ACK'


@pytest.mark.parametrize('websocket_nodelay,expected', [
    (None, False),
    (False, False),
    (True, True),
])
def test_server_websocket_tcp_nodelay(port, websocket_nodelay, expected):
    """Ensure TCP_NODELAY stays off by default and is enabled when opted in."""
    from tornado.httpclient import HTTPRequest
    from tornado.websocket import websocket_connect

    server_id = f'test-ws-nodelay-{port}'
    kwargs = {} if websocket_nodelay is None else {'websocket_nodelay': websocket_nodelay}
    serve_and_wait({'app': Markdown('# App')}, port=port, server_id=server_id, **kwargs)
    server = state._servers[server_id][0]
    token = _page_token(port, 'app')

    async def _check():
        ws = await websocket_connect(
            HTTPRequest(f"ws://127.0.0.1:{port}/app/ws", connect_timeout=10),
            subprotocols=['bokeh', token],
        )
        try:
            header = await asyncio.wait_for(ws.read_message(), 10)
            assert header is not None and json.loads(header)['msgtype'] == 'ACK'
            clients = list(server._tornado._clients)
            assert len(clients) == 1
            sock = clients[0]._socket.ws_connection.stream.socket
            return sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
        finally:
            ws.close()

    assert bool(asyncio.run(_check())) is expected


def test_server_static_dirs_index():
    html = Markdown('# Title')

    static = {'tests': os.path.dirname(INDEX_HTML)}

    r = serve_and_request(html, static_dirs=static, suffix="/tests/")

    with open(INDEX_HTML, encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_server_root_handler():
    html = Markdown('# Title')

    r = serve_and_request(
        {'app': html}, use_index=True, index=INDEX_HTML, redirect_root=False
    )

    assert 'href="./app"' in r.content.decode('utf-8')

@pytest.mark.parametrize(
    'route',
    [
        '/user/([^/]+)',
        '/org/([^/]+)/user/([^/]+)',
        '/api/v1/projects/([^/]+)/runs/([^/]+)',
    ],
)
def test_server_root_handler_does_not_redirect_wildcard(port, route):
    html = Markdown('# Title')

    r = serve_and_request(
        {route: html}, port=port, use_index=True, index=INDEX_HTML, suffix='/'
    )

    assert not r.history
    assert r.status_code == 200
    assert f'href=".{route}"' in r.content.decode('utf-8')


def test_root_handler_concrete_route_detection():
    assert RootHandler._is_concrete_route('/app')
    assert RootHandler._is_concrete_route('/a/b/c/app')
    assert not RootHandler._is_concrete_route('/user/([^/]+)')
    assert not RootHandler._is_concrete_route('/a/b/([^/]+)/c')
    assert not RootHandler._is_concrete_route('/user/{name}')
    assert not RootHandler._is_concrete_route('/a/b/{name}/c')


@pytest.mark.parametrize('path', ["/app", "/nested/app"])
def test_server_ico_handling(path, port):
    md = Markdown('# Favicon test')

    ico_path = DIST_DIR / "images" / "icon-32x32.png"
    r = serve_and_request(
        {path: md}, ico_path=ico_path, port=port, suffix=path
    )

    dots = path.count('/')*'.'
    assert f'<link rel="icon" href="{dots}/favicon.ico"' in r.content.decode('utf-8')
    ico = requests.get(f"http://localhost:{port}/favicon.ico", timeout=30)
    assert ico.content == ico_path.read_bytes()

def test_server_ico_handling_with_prefix(port):
    md = Markdown('# Favicon test')

    ico_path = DIST_DIR / "images" / "icon-32x32.png"
    r = serve_and_request(
        {'app': md}, ico_path=ico_path, port=port, prefix='/prefix', suffix='/prefix/app'
    )

    assert '<link rel="icon" href="./favicon.ico"' in r.content.decode('utf-8')
    ico = requests.get(f"http://localhost:{port}/favicon.ico", timeout=30)
    assert ico.content == ico_path.read_bytes()

@pytest.mark.parametrize('path', ["/app", "/nested/app"])
def test_server_template_ico_handling(path, port):
    def app():
        return BootstrapTemplate()

    ico_path = DIST_DIR / "images" / "icon-32x32.png"
    r = serve_and_request(
        {path: app}, ico_path=ico_path, port=port, suffix=path
    )

    dots = path.count('/')*'.'
    assert f'<link rel="icon" href="{dots}/favicon.ico"' in r.content.decode('utf-8')
    ico = requests.get(f"http://localhost:{port}/favicon.ico", timeout=30)
    assert ico.content == ico_path.read_bytes()

def test_server_template_static_resources(server_implementation):
    template = BootstrapTemplate()

    r = serve_and_request({'template': template}, suffix="/static/extensions/panel/bundled/bootstraptemplate/bootstrap.css")

    with open(DIST_DIR / 'bundled' / 'bootstraptemplate' / 'bootstrap.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')


@pytest.mark.parametrize('server_implementation', ["tornado", "fastapi"], indirect=True)
def test_server_template_static_resources_with_prefix(server_implementation):
    template = BootstrapTemplate()

    r = serve_and_request({'template': template}, prefix="/prefix", suffix="/prefix/static/extensions/panel/bundled/bootstraptemplate/bootstrap.css")

    with open(DIST_DIR / 'bundled' / 'bootstraptemplate' / 'bootstrap.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')


@pytest.mark.parametrize('server_implementation', ["tornado", "fastapi"], indirect=True)
def test_server_template_static_resources_with_prefix_relative_url(server_implementation):
    template = BootstrapTemplate()

    r = serve_and_request({'template': template}, prefix='/prefix', suffix="/prefix/template")

    assert f'href="static/extensions/panel/bundled/bootstraptemplate/bootstrap.css?v={JS_VERSION}"' in r.content.decode('utf-8')


def test_server_template_static_resources_with_subpath_and_prefix_relative_url():
    template = BootstrapTemplate()

    r = serve_and_request({'/subpath/template': template}, prefix='/prefix', suffix="/prefix/subpath/template")

    assert f'href="../static/extensions/panel/bundled/bootstraptemplate/bootstrap.css?v={JS_VERSION}"' in r.content.decode('utf-8')


def test_server_bokeh_pane_servable_with_global_template():
    from bokeh.plotting import figure

    panes = []

    def app():
        pane = Bokeh(figure())
        panes.append(pane)
        pane.servable()

    with config.set(template='fast'):
        serve_and_request(app)

    wait_until(lambda: len(panes) == 1 and bool(panes[0]._models))


def test_server_template_resources_not_duplicated():
    from panel.template import FastListTemplate, MaterialTemplate
    apps = {
        'fast': lambda: FastListTemplate(title='Fast', main=[Markdown('# Title')]),
        'material': lambda: MaterialTemplate(title='Material', main=[Markdown('# Title')]),
    }
    port = serve_and_wait(apps)
    for app in apps:
        html = requests.get(f"http://127.0.0.1:{port}/{app}", timeout=30).text
        urls = re.findall(r'<(?:script|link)[^>]*(?:src|href)="([^"]+)"', html)
        assert urls
        assert len(urls) == len(set(urls)), f"Duplicated resources in {app}: {urls}"


def test_server_template_local_component_stylesheet_no_404(tmp_path, monkeypatch):
    (tmp_path / 'counter_button.js').write_text(
        "export function render({ el }) { el.innerHTML = '<button class=\"counter-button\">0</button>'; }\n",
        encoding='utf-8',
    )
    (tmp_path / 'counter_button.css').write_text(
        ".counter-button { background-color: #d32f2f; }\n",
        encoding='utf-8',
    )
    mod_name = '_panel_test_server_local_css_8020'
    mod_file = tmp_path / f'{mod_name}.py'
    mod_file.write_text(
        "from pathlib import Path\n"
        "from panel.custom import JSComponent\n"
        "class CounterButton(JSComponent):\n"
        "    _esm = Path(__file__).parent / 'counter_button.js'\n"
        "    _stylesheets = [Path('counter_button.css')]\n",
        encoding='utf-8',
    )
    spec = importlib.util.spec_from_file_location(mod_name, mod_file)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, mod_name, module)
    spec.loader.exec_module(module)

    from panel.template import FastListTemplate
    components = []

    def _app():
        comp = module.CounterButton()
        components.append(comp)
        return FastListTemplate(title='Test', main=[comp])

    port = serve_and_wait({'app': _app})
    app_url = f"http://127.0.0.1:{port}/app"
    resp = requests.get(app_url, timeout=30)
    assert resp.status_code == 200
    link_hrefs = re.findall(r'<link[^>]*href="([^"]+)"', resp.text)
    assert not any('counter_button.css' in href for href in link_hrefs), link_hrefs

    assert len(components) == 1
    model = next(iter(components[0]._models.values()))[0]
    sheet_urls = [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]
    expected_suffix = f'components/{mod_name}/CounterButton/_stylesheets/counter_button.css'
    matched = [url for url in sheet_urls if url.endswith(expected_suffix)]
    assert matched, sheet_urls

    comp_css = requests.get(urljoin(app_url, matched[0]), timeout=30)
    assert comp_css.status_code == 200
    assert '#d32f2f' in comp_css.text


def test_server_compresses_responses():
    port = serve_and_wait(Markdown('# Title'))
    base = f"http://127.0.0.1:{port}"

    page = requests.get(base, headers={'Accept-Encoding': 'gzip'}, timeout=30)
    assert page.headers['Content-Encoding'] == 'gzip'
    assert '<h1>Title</h1>' not in page.text and 'Bokeh' in page.text

    url = f"{base}/static/extensions/panel/panel.min.js"
    with requests.get(url, headers={'Accept-Encoding': 'gzip'}, stream=True, timeout=30) as js:
        assert js.headers['Content-Encoding'] == 'gzip'
        compressed = b''.join(js.raw.stream(65536, decode_content=False))
    identity = requests.get(url, headers={'Accept-Encoding': 'identity'}, timeout=30)
    assert 'Content-Encoding' not in identity.headers
    assert identity.content == (DIST_DIR / 'panel.min.js').read_bytes()
    assert len(compressed) < len(identity.content) / 2


def test_server_compress_disabled():
    port = serve_and_wait(Markdown('# Title'), compress=False)
    page = requests.get(f"http://127.0.0.1:{port}", headers={'Accept-Encoding': 'gzip'}, timeout=30)
    assert 'Content-Encoding' not in page.headers


def test_server_static_etag_and_range_with_compression():
    port = serve_and_wait(Markdown('# Title'))
    url = f"http://127.0.0.1:{port}/static/extensions/panel/panel.min.js"

    r = requests.get(url, headers={'Accept-Encoding': 'gzip'}, timeout=30)
    assert r.status_code == 200
    etag = r.headers['ETag']
    cached = requests.get(url, headers={'Accept-Encoding': 'gzip', 'If-None-Match': etag}, timeout=30)
    assert cached.status_code == 304

    partial = requests.get(url, headers={'Range': 'bytes=0-99', 'Accept-Encoding': 'identity'}, timeout=30)
    assert partial.status_code == 206
    assert partial.headers['Content-Range'].startswith('bytes 0-99/')
    assert partial.content == (DIST_DIR / 'panel.min.js').read_bytes()[:100]


def test_server_caches_versioned_resources():
    static = {'tests': os.path.dirname(__file__)}
    port = serve_and_wait(Markdown('# Title'), static_dirs=static)
    base = f"http://127.0.0.1:{port}"

    def cache_control(path):
        r = requests.get(f"{base}/{path}", timeout=30)
        assert r.ok, path
        return r.headers.get('Cache-Control')

    long_lived = f'max-age={10*365*86400}'
    # A ?v= cache buster and an exact package version in the path both pin the content
    assert cache_control(f'static/extensions/panel/css/markdown.css?v={JS_VERSION}') == long_lived
    assert cache_control(
        f'static/extensions/panel/bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js'
    ) == long_lived
    # A path that may change its contents on upgrade is revalidated by ETag
    assert cache_control('static/extensions/panel/bundled/datatabulator/luxon/build/global/luxon.min.js') is None
    assert cache_control('static/extensions/panel/panel.min.js') is None
    # User resources are not versioned
    assert cache_control('tests/test_server.py') is None


@pytest.mark.parametrize('path', [
    f'bundled/datatabulator/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js',
    f'bundled\\datatabulator\\tabulator-tables@{TABULATOR_VERSION}\\dist\\js\\tabulator.min.js',
])
def test_versioned_path_matches_native_separators(path):
    from panel.io.server import _VERSIONED_PATH_RE
    assert _VERSIONED_PATH_RE.search(path)


def test_server_sends_small_stylesheet_in_one_uncompressed_response():
    port = serve_and_wait(Markdown('# Title'))
    url = f'http://127.0.0.1:{port}/static/extensions/panel/css/layout.css'
    response = requests.get(url, headers={'Accept-Encoding': 'gzip'}, timeout=30)
    assert response.content == (DIST_DIR / 'css' / 'layout.css').read_bytes()
    assert 'Content-Encoding' not in response.headers
    assert int(response.headers['Content-Length']) == len(response.content)
    cached = requests.get(url, headers={'If-None-Match': response.headers['ETag']}, timeout=30)
    assert cached.status_code == 304


def test_server_serves_static_files_precompressed():
    from panel.io.server import _GZIP_CACHE
    port = serve_and_wait(Markdown('# Title'))
    url = f"http://127.0.0.1:{port}/static/extensions/panel/panel.min.js"
    plain = requests.get(url, headers={'Accept-Encoding': 'identity'}, timeout=30)
    assert 'Content-Encoding' not in plain.headers

    r = requests.get(url, headers={'Accept-Encoding': 'gzip'}, stream=True, timeout=30)
    body = r.raw.read(decode_content=False)
    assert r.headers['Content-Encoding'] == 'gzip'
    assert int(r.headers['Content-Length']) == len(body)
    assert gzip.decompress(body) == plain.content
    assert any(key[0].endswith('panel.min.js') for key in _GZIP_CACHE)

    etag = r.headers['Etag']
    assert requests.get(url, headers={'Accept-Encoding': 'gzip', 'If-None-Match': etag}, timeout=30).status_code == 304
    partial = requests.get(url, headers={'Accept-Encoding': 'gzip', 'Range': 'bytes=0-99'}, timeout=30)
    assert partial.status_code == 206
    assert partial.content == plain.content[:100]


def test_server_extensions_on_root(server_implementation):
    md = Markdown('# Title')
    assert serve_and_request(md).ok


def test_server_extension_static_on_root(server_implementation):
    md = Markdown('# Title')
    r = serve_and_request(md, suffix='/static/extensions/panel/panel.min.js')
    assert r.ok
    assert 'Bokeh' in r.content.decode('utf-8')


def test_autoload_js(port):
    html = Markdown('# Title')
    app_name = 'test'
    args = f"bokeh-autoload-element=1002&bokeh-app-path=/{app_name}&bokeh-absolute-url=http://localhost:{port}/{app_name}"
    r = serve_and_request({app_name: html}, port=port, suffix=f"/{app_name}/autoload.js?{args}")

    assert r.status_code == 200
    assert f"http://localhost:{port}/static/extensions/panel/panel.min.js" in r.content.decode('utf-8')


TRUSTED = 'http://trusted.example'
EVIL = 'http://evil.example'

# The headers of an autoload.js request and whether the token may carry the
# credentials of the request.
AUTOLOAD_CREDENTIAL_CASES = [
    ({}, True),
    ({'Sec-Fetch-Site': 'same-origin'}, True),
    ({'Sec-Fetch-Site': 'none'}, True),
    ({'Origin': TRUSTED, 'Sec-Fetch-Site': 'cross-site'}, True),
    ({'Sec-Fetch-Site': 'cross-site', 'Referer': f'{TRUSTED}/page'}, True),
    ({'Referer': f'{TRUSTED}/page'}, True),
    ({'Origin': EVIL, 'Sec-Fetch-Site': 'cross-site'}, False),
    ({'Origin': EVIL}, False),
    ({'Origin': 'null', 'Sec-Fetch-Site': 'cross-site'}, False),
    ({'Sec-Fetch-Site': 'cross-site', 'Referer': f'{EVIL}/page'}, False),
    # Browsers omit Sec-Fetch-Site for plain http servers
    ({'Referer': f'{EVIL}/page'}, False),
    ({'Sec-Fetch-Site': 'cross-site'}, False),
    ({'Sec-Fetch-Site': 'same-site', 'Referer': 'http://sub.trusted.example/'}, False),
    ({'Origin': 'http://[', 'Sec-Fetch-Site': 'cross-site'}, False),
    ({'Referer': 'http://['}, False),
    ({'Origin': 'http://trusted.example@evil.example'}, False),
    ({'Origin': 'http://evil.example@trusted.example'}, False),
    ({'Origin': 'ftp://trusted.example'}, False),
]

# Cases depending on the host the request was made to, i.e. localhost:5006
SAME_HOST_CASES = [
    ({'Origin': 'http://localhost:5006', 'Sec-Fetch-Site': 'same-site'}, False),
    ({'Origin': 'http://localhost:5006'}, True),
    ({'Referer': 'http://localhost:5006/page'}, True),
    ({'Origin': 'https://app.example', 'host': 'app.example:443'}, True),
    ({'Origin': 'http://trusted\t.example'}, False),
    # A sandboxed iframe on this host is a cross-site context
    ({'Sec-Fetch-Site': 'cross-site', 'Referer': 'http://localhost:5006/page'}, False),
]


@pytest.mark.parametrize('headers, allowed', AUTOLOAD_CREDENTIAL_CASES + SAME_HOST_CASES)
def test_credentials_allowed(headers, allowed):
    from types import SimpleNamespace

    from bokeh.server.request import Headers

    from panel.io.server import credentials_allowed

    headers = dict(headers)
    host = headers.pop('host', 'localhost:5006')
    request = SimpleNamespace(headers=Headers(headers), host=host)
    assert credentials_allowed(request, ['trusted.example:80']) is allowed


@pytest.mark.parametrize('origins, expected', [
    (['trusted.example:80', '*', '*:5006', '*.example.com:80'], ['trusted.example:80', '*.example.com:80']),
    (['*'], []),
])
def test_credential_allowlist_ignores_catch_all(origins, expected):
    from panel.io.server import credential_allowlist

    assert credential_allowlist(origins) == expected


def _token_payload(response):
    from bokeh.util.token import get_token_payload

    assert response.status_code == 200
    return get_token_payload(re.search(r'"token":"([^"]+)"', response.text).group(1))


def _login(port):
    session = requests.Session()
    r = session.post(
        f"http://localhost:{port}/login",
        data={'username': 'alice', 'password': 'secret-password'}
    )
    assert r.status_code == 200
    return session


@pytest.mark.parametrize('endpoint', ['metadata', 'autoload.js'])
def test_server_app_endpoint_login_redirect_with_prefix(endpoint):
    port = serve_and_wait(
        {'app': Markdown('# App')}, prefix='/prefix', basic_auth='secret-password',
        cookie_secret='cookie-secret', use_xheaders=True
    )
    url = f'http://127.0.0.1:{port}/prefix/app/{endpoint}'
    response = requests.get(url, headers={'X-Forwarded-Prefix': '/proxy'}, allow_redirects=False, timeout=10)
    assert response.status_code == 302
    assert response.headers['Location'] == f'/proxy/prefix/login?next=%2Fproxy%2Fprefix%2Fapp%2F{endpoint}'


def test_autoload_js_credentials_follow_websocket_allowlist(port, server_implementation):
    from panel.io.server import _is_public_header

    serve_and_wait(
        {'app': Markdown('# App')}, port=port, basic_auth="secret-password",
        cookie_secret="cookie-secret", websocket_origin=['trusted.example']
    )
    session = _login(port)
    url = f"http://localhost:{port}/app/autoload.js?{_autoload_args(port, 'app')}"
    credentials = {
        'Authorization': 'Bearer token', 'X-Forwarded-User': 'alice',
        'X-Amzn-Oidc-Accesstoken': 'token', 'X-Goog-Iap-Jwt-Assertion': 'token',
        'Remote-User': 'alice', 'X-Api-Key': 'key', 'X-Forwarded-For': '10.0.0.1',
    }
    state._oauth_user_overrides['alice'] = {'access_token': 'token'}
    try:
        for headers, allowed in AUTOLOAD_CREDENTIAL_CASES:
            r = session.get(url, headers={**headers, **credentials}, timeout=10)
            assert r.headers['Cache-Control'] == 'no-store'
            payload = _token_payload(r)
            assert ('user' in payload['cookies']) is allowed, headers
            assert ('oauth_user_data' in payload) is allowed, headers
            if not allowed:
                assert payload['cookies'] == {}, headers
                assert all(_is_public_header(h) for h in payload['headers']), headers
                assert 'x-forwarded-for' in {h.lower() for h in payload['headers']}, headers
    finally:
        state._oauth_user_overrides.pop('alice', None)


def test_autoload_js_wildcard_allowlist_does_not_grant_credentials(port, server_implementation):
    serve_and_wait(
        {'app': Markdown('# App')}, port=port, basic_auth="secret-password",
        cookie_secret="cookie-secret", websocket_origin=['*']
    )
    session = _login(port)
    url = f"http://localhost:{port}/app/autoload.js?{_autoload_args(port, 'app')}"
    r = session.get(url, headers={'Origin': EVIL, 'Sec-Fetch-Site': 'cross-site'}, timeout=10)
    assert r.headers['Access-Control-Allow-Origin'] == '*'
    assert 'Access-Control-Allow-Credentials' not in r.headers
    assert _token_payload(r)['cookies'] == {}
    r = session.get(url, headers={'Sec-Fetch-Site': 'same-origin'}, timeout=10)
    assert 'user' in _token_payload(r)['cookies']


def test_autoload_js_cors_headers(port, server_implementation):
    serve_and_wait(
        {'app': Markdown('# App')}, port=port, websocket_origin=['trusted.example']
    )
    url = f"http://localhost:{port}/app/autoload.js?{_autoload_args(port, 'app')}"

    for headers in ({}, {'Origin': EVIL}, {'Origin': 'http://['}):
        r = requests.get(url, headers=headers, timeout=10)
        assert r.status_code == 200, headers
        assert r.headers['Access-Control-Allow-Origin'] == '*'
        assert 'Access-Control-Allow-Credentials' not in r.headers
        assert 'Origin' in r.headers['Vary']

    r = requests.get(url, headers={'Origin': TRUSTED}, timeout=10)
    assert r.headers['Access-Control-Allow-Origin'] == TRUSTED
    assert r.headers['Access-Control-Allow-Credentials'] == 'true'
    assert 'Origin' in r.headers['Vary']

    r = requests.options(url, headers={
        'Origin': TRUSTED, 'Access-Control-Request-Method': 'GET',
        'Access-Control-Request-Headers': 'x-custom'
    }, timeout=10)
    assert r.status_code in (200, 204)
    assert r.headers['Access-Control-Allow-Origin'] == TRUSTED
    assert r.headers['Access-Control-Allow-Credentials'] == 'true'
    assert r.headers['Access-Control-Allow-Headers'] == 'x-custom'
    assert r.headers['Cache-Control'] == 'no-store'
    assert 'Origin' in r.headers['Vary']

    for origin in (EVIL, 'http://['):
        r = requests.options(url, headers={
            'Origin': origin, 'Access-Control-Request-Method': 'GET'
        }, timeout=10)
        assert r.status_code in (200, 204), origin
        assert r.headers['Access-Control-Allow-Origin'] == '*'
        assert 'Access-Control-Allow-Credentials' not in r.headers
        assert r.headers['Cache-Control'] == 'no-store'
        assert 'Origin' in r.headers['Vary']


def test_auth_cookies_secure_behind_tls_proxy(port, server_implementation):
    serve_and_wait(
        {'app': Markdown('# App')}, port=port, basic_auth="secret-password",
        cookie_secret="cookie-secret", use_xheaders=True
    )
    for proto, secure in (('http', False), ('https', True)):
        r = requests.post(
            f"http://localhost:{port}/login", allow_redirects=False,
            data={'username': 'alice', 'password': 'secret-password'},
            headers={'X-Forwarded-Proto': proto}, timeout=10
        )
        assert r.status_code == 302
        user = next(c for c in r.raw.headers.getlist('Set-Cookie') if c.startswith('user='))
        attributes = user.split('; ')
        assert 'SameSite=Lax' in attributes
        assert ('Secure' in attributes) is secure


def test_server_async_callbacks(server_implementation):
    button = Button(label='Click')

    counts = []

    async def cb(event, count=[0]):
        count[0] += 1
        counts.append(count[0])
        await asyncio.sleep(1)
        count[0] -= 1

    button.on_click(cb)

    serve_and_request(button)

    doc = list(button._models.values())[0][0].document
    with set_curdoc(doc):
        for _ in range(5):
            button.clicks += 1

    # Checks whether Button on_click callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_async_local_state(server_implementation, bokeh_curdoc):
    docs = {}

    async def task():
        await asyncio.sleep(0.5)
        docs[state.curdoc] = []
        for _ in range(5):
            await asyncio.sleep(0.1)
            docs[state.curdoc].append(state.curdoc)

    def app():
        state.execute(task)
        return 'My app'

    serve_and_request(app, n=3)

    # Ensure state.curdoc was consistent despite asyncio context switching
    wait_until(lambda: len(docs) == 3)
    wait_until(lambda: all([len(set(docs)) == 1 and docs[0] is doc for doc, docs in docs.items()]))


def test_server_async_local_state_nested_tasks(server_implementation, bokeh_curdoc):
    docs = {}
    _tasks = set()

    async def task(depth=1):
        await asyncio.sleep(0.5)
        if depth > 0:
            _task = asyncio.ensure_future(task(depth-1))
            _tasks.add(_task)
            _task.add_done_callback(_tasks.discard)
        docs[state.curdoc] = []
        for _ in range(10):
            await asyncio.sleep(0.1)
            docs[state.curdoc].append(state.curdoc)

    def app():
        state.execute(task)
        return 'My app'

    serve_and_request(app, n=3)

    # Ensure state.curdoc was consistent despite asyncio context switching
    wait_until(lambda: len(docs) == 3)
    wait_until(lambda: all(len(set(docs)) == 1 and docs[0] is doc for doc, docs in docs.items()))


def test_serve_config_per_session_state(server_implementation):
    CSS1 = 'body { background-color: red }'
    CSS2 = 'body { background-color: green }'
    def app1():
        config.raw_css = [CSS1]
    def app2():
        config.raw_css = [CSS2]

    port1, port2 = get_open_ports(n=2)
    serve_and_wait(app1, port=port1)
    serve_and_wait(app2, port=port2)

    r1 = requests.get(f"http://localhost:{port1}/", timeout=30).content.decode('utf-8')
    r2 = requests.get(f"http://localhost:{port2}/", timeout=30).content.decode('utf-8')

    assert CSS1 not in config.raw_css
    assert CSS2 not in config.raw_css
    assert CSS1 in r1
    assert CSS2 not in r1
    assert CSS1 not in r2
    assert CSS2 in r2


def test_server_on_session_created(server_implementation):
    session_contexts = []
    def append_session(session_context):
        session_contexts.append(session_context)
    state.on_session_created(append_session)

    html = Markdown('# Title')

    serve_and_request(html, n=3)

    assert len(session_contexts) == 3


@pytest.mark.parametrize('server_implementation', ["tornado", "fastapi"], indirect=True)
def test_server_on_session_destroyed(server_implementation):
    session_contexts = []
    def append_session(session_context):
        session_contexts.append(session_context)
    state.on_session_destroyed(append_session)

    html = Markdown('# Title')

    serve_and_request(html, n=3, check_unused_sessions_milliseconds=500, unused_session_lifetime_milliseconds=500)

    wait_until(lambda: len(session_contexts) == 3)


# This test seem to fail if run after:
# - test_server_async_local_state_nested_tasks
# - test_server_async_local_state
def test_server_session_info():
    with config.set(session_history=-1):
        html = Markdown('# Title')

        serve_and_request(html)

        assert state.session_info['total'] == 1
        assert len(state.session_info['sessions']) == 1
        sid, session = list(state.session_info['sessions'].items())[0]
        assert session['user_agent'].startswith('python-requests')
        assert state.session_info['live'] == 0

        doc = list(html._documents.keys())[0]
        session_context = param.Parameterized()
        request = param.Parameterized()
        request.arguments = {}
        session_context.request = request
        session_context._document = doc
        session_context.id = sid
        doc._session_context = weakref.ref(session_context)
        with set_curdoc(doc):
            state._init_session(None)
            assert state.session_info['live'] == 1

    html._server_destroy(session_context)
    state._destroy_session(session_context)
    assert state.session_info['live'] == 0


def test_server_session_info_endpoint(server_implementation):
    try:
        port = serve_and_wait(Markdown('# Title'), session_history=5)
        r = requests.get(f"http://127.0.0.1:{port}/session_info", timeout=10)
    finally:
        config.session_history = 0
    assert r.status_code == 200
    assert r.headers['Content-Type'].startswith('application/json')
    assert r.json() == public_session_info()


def test_server_session_info_legacy_endpoint():
    try:
        port = serve_and_wait(Markdown('# Title'), session_history=5)
        r = requests.get(f"http://127.0.0.1:{port}/rest/session_info", timeout=10)
    finally:
        config.session_history = 0
    assert r.status_code == 200
    assert r.json() == {'session_info': public_session_info()}


def test_server_no_session_info_endpoint_by_default(server_implementation):
    port = serve_and_wait(Markdown('# Title'))
    r = requests.get(f"http://127.0.0.1:{port}/session_info", timeout=10)
    assert r.status_code == 404


def test_server_session_info_endpoint_hides_session_ids(server_implementation):
    try:
        port = serve_and_wait({'app': Markdown('# Title')}, session_history=5)
        session_id = get_session_id(_page_token(port, 'app'))
        r = requests.get(f"http://127.0.0.1:{port}/session_info", timeout=10)
    finally:
        config.session_history = 0
    assert r.status_code == 200
    assert session_id in state.session_info['sessions']
    assert session_id not in r.text
    sessions = r.json()['sessions']
    assert len(sessions) == 1
    assert list(sessions.values()) == list(state.session_info['sessions'].values())


@pytest.mark.parametrize('path', ['/session_info', '/rest/session_info'])
def test_server_session_info_endpoint_requires_authentication(server_implementation, path):
    if server_implementation == 'fastapi' and path == '/rest/session_info':
        pytest.skip('The legacy route is only served by Tornado')
    try:
        port = serve_and_wait(
            {'app': Markdown('# Title')}, session_history=5,
            basic_auth=AUTH_PASSWORD, cookie_secret=AUTH_COOKIE_SECRET
        )
        r = requests.get(f"http://localhost:{port}{path}", timeout=10, allow_redirects=False)
        assert r.status_code == 302
        assert 'login' in r.headers['location']
        r = _login_user(port, 'alice').get(f"http://localhost:{port}{path}", timeout=10)
    finally:
        config.session_history = 0
    assert r.status_code == 200
    assert r.headers['Content-Type'].startswith('application/json')


def test_server_session_info_endpoint_applies_admin_users(server_implementation):
    try:
        with config.set(admin_users=['alice']):
            port = serve_and_wait(
                {'app': Markdown('# Title')}, session_history=5,
                basic_auth=AUTH_PASSWORD, cookie_secret=AUTH_COOKIE_SECRET
            )
            bob = _login_user(port, 'bob').get(f"http://localhost:{port}/session_info", timeout=10)
            alice = _login_user(port, 'alice').get(f"http://localhost:{port}/session_info", timeout=10)
    finally:
        config.session_history = 0
    assert bob.status_code == 403
    assert alice.status_code == 200


def _serve_with_auth(**kwargs):
    return serve_and_wait(
        {'app': Markdown('# Title')}, basic_auth=AUTH_PASSWORD,
        cookie_secret=AUTH_COOKIE_SECRET, **kwargs
    )


def _unsigned_token(session_id, **payload):
    return generate_jwt_token(
        session_id, signed=False,
        extra_payload={'headers': {}, 'cookies': {}, 'arguments': {}, **payload}
    )


def test_server_websocket_rejects_session_of_other_user():
    port = _serve_with_auth()
    alice, bob = _login_user(port, 'alice'), _login_user(port, 'bob')
    token = _page_token(port, 'app', alice)
    forged = _unsigned_token(get_session_id(token))
    assert asyncio.run(_ws_open(port, 'app', forged, bob)) != 'ACK'
    assert asyncio.run(_ws_open(port, 'app', token, alice)) == 'ACK'
    assert asyncio.run(_ws_open(port, 'app', forged, alice)) == 'ACK'


def test_server_document_rejects_session_of_other_user(server_implementation):
    port = _serve_with_auth()
    alice, bob = _login_user(port, 'alice'), _login_user(port, 'bob')
    session_id = get_session_id(_page_token(port, 'app', alice))
    url = f"http://localhost:{port}/app"
    r = bob.get(url, params={'bokeh-session-id': session_id}, timeout=10)
    assert r.status_code == 403
    r = bob.get(
        f"{url}/autoload.js?{_autoload_args(port, 'app')}&bokeh-session-id={session_id}",
        timeout=10
    )
    assert r.status_code == 403
    token = _page_token(port, 'app', alice, **{'bokeh-session-id': session_id})
    assert get_session_id(token) == session_id


def test_server_client_chosen_session_id_is_bound_to_creator():
    port = _serve_with_auth()
    alice, bob = _login_user(port, 'alice'), _login_user(port, 'bob')
    session_id = 'clientChosenSessionId000000000000000000000001'
    assert asyncio.run(_ws_open(port, 'app', _unsigned_token(session_id), bob)) == 'ACK'
    r = alice.get(f"http://localhost:{port}/app", params={'bokeh-session-id': session_id}, timeout=10)
    assert r.status_code == 403


def test_server_session_is_not_bound_without_auth():
    port = serve_and_wait({'app': Markdown('# Title')})
    token = _unsigned_token(get_session_id(_page_token(port, 'app')))
    assert asyncio.run(_ws_open(port, 'app', token)) == 'ACK'


def test_server_guest_session_reconnects():
    with config.set():
        port = _serve_with_auth(oauth_optional=True)
        guest = requests.Session()
        token = _page_token(port, 'app', guest)
        assert asyncio.run(_ws_open(port, 'app', token, guest)) == 'ACK'


FORGED_CONTEXT = {
    'headers': {'X-Forwarded-Email': 'ceo@example.com'},
    'cookies': {'sid': 'forged'},
}


def _context_app(contexts):
    def app():
        contexts.append({
            'headers': dict(state.headers), 'cookies': dict(state.cookies),
            'user': state.user, 'args': dict(state.session_args),
        })
        return Markdown('# Title')
    return app


def test_server_websocket_session_takes_context_from_request():
    contexts = []
    port = serve_and_wait({'app': _context_app(contexts)})
    token = _unsigned_token('websocketCreatedSession0000000000000000000001', **FORGED_CONTEXT)
    headers = {'X-Forwarded-Email': 'alice@example.com', 'Cookie': 'sid=real'}
    assert asyncio.run(_ws_open(port, 'app', token, headers=headers)) == 'ACK'
    [context] = contexts
    assert context['headers']['X-Forwarded-Email'] == 'alice@example.com'
    assert context['cookies'] == {'sid': 'real'}


def test_server_websocket_session_trusts_signed_token():
    contexts = []
    secret_key = 'a-signing-secret-of-at-least-32-bytes'
    port = serve_and_wait(
        {'app': _context_app(contexts)}, sign_sessions=True, secret_key=secret_key
    )
    token = generate_jwt_token(
        generate_session_id(secret_key=secret_key.encode(), signed=True),
        secret_key=secret_key.encode(), signed=True,
        extra_payload={'arguments': {}, **FORGED_CONTEXT}
    )
    headers = {'X-Forwarded-Email': 'alice@example.com'}
    assert asyncio.run(_ws_open(port, 'app', token, headers=headers)) == 'ACK'
    [context] = contexts
    assert context['headers']['X-Forwarded-Email'] == 'ceo@example.com'
    assert context['cookies'] == {'sid': 'forged'}


def test_server_websocket_keeps_context_of_page_request():
    contexts = []
    port = serve_and_wait({'app': _context_app(contexts)})
    r = requests.get(
        f"http://localhost:{port}/app", headers={'X-Forwarded-Email': 'page@example.com'},
        timeout=10
    )
    token = r.text.split('"token":')[1].split('"')[1]
    headers = {'X-Forwarded-Email': 'websocket@example.com'}
    assert asyncio.run(_ws_open(port, 'app', token, headers=headers)) == 'ACK'
    [context] = contexts
    assert context['headers']['X-Forwarded-Email'] == 'page@example.com'


def test_server_websocket_creates_session_of_other_process(port):
    # Two servers sharing a cookie secret stand in for two processes, the
    # page request reaches one and the websocket the other.
    contexts = []
    page_port = serve_and_wait(
        {'app': _context_app([])}, basic_auth=AUTH_PASSWORD, cookie_secret=AUTH_COOKIE_SECRET
    )
    ws_port = serve_and_wait(
        {'app': _context_app(contexts)}, port=port, basic_auth=AUTH_PASSWORD,
        cookie_secret=AUTH_COOKIE_SECRET
    )
    alice = _login_user(page_port, 'alice')
    token = _page_token(page_port, 'app', alice, foo='bar')
    assert asyncio.run(_ws_open(ws_port, 'app', token, alice)) == 'ACK'
    [context] = contexts
    assert context['user'] == 'alice'
    assert context['args']['foo'] == [b'bar']
    assert 'user' in context['cookies']


@pytest.mark.parametrize('mode', [True, 'warm'])
def test_server_reuse_sessions_with_auth(reuse_sessions, mode):
    config.reuse_sessions = mode
    port = _serve_with_auth()
    for user in ('alice', 'bob'):
        client = _login_user(port, user)
        token = _page_token(port, 'app', client)
        assert asyncio.run(_ws_open(port, 'app', token, client)) == 'ACK'


def test_server_reuse_sessions_keeps_context_of_page_request(reuse_sessions):
    contexts = []
    port = serve_and_wait({'app': _context_app(contexts)})
    for visitor in ('first', 'second'):
        r = requests.get(
            f"http://localhost:{port}/app", headers={'X-Forwarded-Email': f'{visitor}@example.com'},
            timeout=10
        )
        token = r.text.split('"token":')[1].split('"')[1]
        headers = {'X-Forwarded-Email': 'websocket@example.com'}
        assert asyncio.run(_ws_open(port, 'app', token, headers=headers)) == 'ACK'
    assert [c['headers']['X-Forwarded-Email'] for c in contexts] == [
        'first@example.com', 'second@example.com'
    ]


@pytest.mark.parametrize('route', ['', '/autoload.js'])
def test_server_token_argument_takes_context_from_request(server_implementation, route):
    contexts = []
    port = serve_and_wait({'app': _context_app(contexts)})
    token = _unsigned_token('httpCreatedSession00000000000000000000000001', **FORGED_CONTEXT)
    query = f"{_autoload_args(port, 'app')}&" if route else ''
    r = requests.get(
        f"http://localhost:{port}/app{route}?{query}bokeh-token={token}",
        headers={'X-Forwarded-Email': 'alice@example.com'}, cookies={'sid': 'real'}, timeout=10
    )
    assert r.status_code == 200
    [context] = contexts
    assert {k.lower(): v for k, v in context['headers'].items()}['x-forwarded-email'] == 'alice@example.com'
    assert context['cookies'] == {'sid': 'real'}


def _bokeh_app(doc):
    from bokeh.models import Div
    doc.add_root(Div(text='Title'))


def test_server_plain_bokeh_application_session_is_bound(server_implementation):
    from bokeh.application import Application as BkApplication
    from bokeh.application.handlers.function import FunctionHandler

    port = serve_and_wait(
        {'app': BkApplication(FunctionHandler(_bokeh_app))}, basic_auth=AUTH_PASSWORD,
        cookie_secret=AUTH_COOKIE_SECRET
    )
    alice, bob = _login_user(port, 'alice'), _login_user(port, 'bob')
    session_id = get_session_id(_page_token(port, 'app', alice))
    r = bob.get(f"http://localhost:{port}/app", params={'bokeh-session-id': session_id}, timeout=10)
    assert r.status_code == 403
    if server_implementation == 'tornado':
        assert asyncio.run(_ws_open(port, 'app', _unsigned_token(session_id), bob)) != 'ACK'


def test_server_session_info_endpoint_with_admin_password(server_implementation):
    try:
        with config.set(admin_password='admin-password'):
            port = serve_and_wait({'app': Markdown('# Title')}, session_history=5, admin=True)
            url = f"http://localhost:{port}/session_info"
            assert requests.get(url, timeout=10).status_code == 403
            client = requests.Session()
            client.post(
                f"http://localhost:{port}/admin/login", data={'password': 'admin-password'},
                allow_redirects=False, timeout=10
            )
            # The admin cookie is scoped to the admin panel
            assert client.get(url, timeout=10).status_code == 403
            r = requests.get(url, cookies={'panel_admin': client.cookies['panel_admin']}, timeout=10)
    finally:
        config.session_history = 0
    assert r.status_code == 200


def test_server_periodic_async_callback(server_implementation, threads):
    counts = []

    async def cb(count=[0]):
        counts.append(count[0])
        count[0] += 1

    def app():
        button = Button(label='Click')
        state.add_periodic_callback(cb, 100)
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)
        return button

    serve_and_request(app)

    wait_until(lambda: len(counts) >= 5 and counts == list(range(len(counts))))


def test_server_cancel_task(server_implementation):
    state.cache['count'] = 0
    def periodic_cb():
        state.cache['count'] += 1

    def app():
        state.schedule_task('periodic', periodic_cb, period='0.1s')
        return '# state.schedule test'

    serve_and_request(app)

    wait_until(lambda: state.cache['count'] > 0)
    state.cancel_task('periodic')
    count = state.cache['count']
    time.sleep(0.5)
    # Callbacks dispatched before cancellation may still finish.
    settled_count = state.cache['count']
    assert settled_count >= count
    time.sleep(0.5)
    assert state.cache['count'] == settled_count


async def _async_erroring_cb():
    raise ValueError("An erroring callback")

def _sync_erroring_cb():
    raise ValueError("An erroring callback")

@pytest.mark.parametrize(
    'threadpool, cb', [
        (2, _async_erroring_cb),
        (None, _async_erroring_cb),
        (2, _sync_erroring_cb),
        (None, _sync_erroring_cb)
])
def test_server_periodic_callback_error_logged(caplog, server_implementation, threadpool, cb):
    """Ensure errors in periodic callbacks appear in the logs"""
    loggers_to_check = [logging.getLogger(x) for x in ('panel','bokeh')]
    orig_level_propagate = [(l.level,l.propagate) for l in loggers_to_check]
    orig_threads = config.nthreads
    repeats = 3

    try:
        config.nthreads = threadpool
        for l in loggers_to_check:
            if PYTEST_VERSION < (9, 1, 0):
                # https://github.com/pytest-dev/pytest/issues/14603
                l.propagate = True
            l.setLevel(logging.WARNING)

        def app():
            state.add_periodic_callback(cb, 100, repeats)
            def loaded():
                state._schedule_on_load(state.curdoc, None)
            state.execute(loaded, schedule=True)
            return Row()

        serve_and_request(app)
        time.sleep(1)
        num_errors_logged = caplog.text.count('ValueError: An erroring callback')
        assert num_errors_logged == repeats
    finally:
        for l,level_prop in zip(loggers_to_check,orig_level_propagate):
            l.setLevel(level_prop[0])
            l.propagate = level_prop[1]
        config.nthreads = orig_threads


def test_server_schedule_repeat(server_implementation):
    state.cache['count'] = 0
    def periodic_cb():
        state.cache['count'] += 1

    def app():
        state.schedule_task('periodic', periodic_cb, period='0.5s')
        return '# state.schedule test'

    serve_and_request(app)

    wait_until(lambda: state.cache['count'] > 0)


def test_server_schedule_threaded(server_implementation, threads):
    counts = []
    def periodic_cb(count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] += -1

    def app():
        state.schedule_task('periodic1', periodic_cb, period='0.5s', threaded=True)
        state.schedule_task('periodic2', periodic_cb, period='0.5s', threaded=True)
        return '# state.schedule test'

    serve_and_request(app)

    # Checks whether scheduled callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_schedule_at(server_implementation):
    def periodic_cb():
        state.cache['at'] = dt.datetime.now()

    scheduled = []
    served = []

    def app():
        served.append(None)
        if len(served) > 1:
            scheduled.append(dt.datetime.now() + dt.timedelta(seconds=0.57))
            state.schedule_task('periodic', periodic_cb, at=scheduled[0])
        return '# state.schedule test'

    # A cold first request delays the callback on slow runners
    serve_and_request(app, n=2)

    # Check callback was executed within small margin of error
    wait_until(lambda: 'at' in state.cache)
    assert abs(state.cache['at'] - scheduled[0]) < dt.timedelta(seconds=0.2)
    # The one-shot task must clean itself up (other tasks such as the
    # scheduled gc.collect may still be pending).
    wait_until(lambda: 'periodic' not in {k.split('_', 1)[-1] for k in state._scheduled})


def test_server_schedule_at_iterator(server_implementation):
    state.cache['at'] = []
    def periodic_cb():
        state.cache['at'].append(dt.datetime.now())

    scheduled = []

    def schedule():
        yield from scheduled

    served = []

    def app():
        served.append(None)
        if len(served) > 1:
            scheduled.extend([
                dt.datetime.now() + dt.timedelta(seconds=0.57),
                dt.datetime.now() + dt.timedelta(seconds=0.86)
            ])
            state.schedule_task('periodic', periodic_cb, at=schedule())
        return '# state.schedule test'

    # A cold first request delays the callback on slow runners
    serve_and_request(app, n=2)

    # Check callbacks were executed within small margin of error
    wait_until(lambda: len(state.cache['at']) == 2)
    assert abs(state.cache['at'][0] - scheduled[0]) < dt.timedelta(seconds=0.2)
    assert abs(state.cache['at'][1] - scheduled[1]) < dt.timedelta(seconds=0.2)
    wait_until(lambda: 'periodic' not in {k.split('_', 1)[-1] for k in state._scheduled})


def test_server_schedule_at_callable(server_implementation):
    state.cache['at'] = []
    def periodic_cb():
        state.cache['at'].append(dt.datetime.now())

    scheduled = []

    def schedule(siter, utcnow):
        return next(siter)

    served = []

    def app():
        served.append(None)
        if len(served) > 1:
            scheduled[:] = [
                dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=s)
                for s in (0.57, 0.86)
            ]
            state.schedule_task('periodic', periodic_cb, at=partial(schedule, iter(scheduled)))
        return '# state.schedule test'

    # A cold first request delays the callback on slow runners
    serve_and_request(app, n=2)

    # Check callbacks were executed within small margin of error
    wait_until(lambda: len(state.cache['at']) == 2)

    # Convert scheduled times to local time
    converted = [s.replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None) for s in scheduled]
    assert abs(state.cache['at'][0] - converted[0]) < dt.timedelta(seconds=0.2)
    assert abs(state.cache['at'][1] - converted[1]) < dt.timedelta(seconds=0.2)
    wait_until(lambda: 'periodic' not in {k.split('_', 1)[-1] for k in state._scheduled})


def test_server_schedule_from_thread_while_loop_idle(server_implementation):
    docs = []
    fired = {}

    def app():
        docs.append(state.curdoc)
        return '# state.schedule test'

    serve_and_request(app)

    def record(name):
        fired[name] = time.monotonic()

    with set_curdoc(docs[0]):
        loop = state._ioloop
        if isinstance(loop, IOLoop):
            loop = loop.asyncio_loop
        delay = 0.3
        deadline = loop.time() + delay
        at = dt.datetime.now() + dt.timedelta(seconds=delay)
        # The reference timer must not supply a wakeup that Panel missed.
        with patch.object(loop, 'call_soon_threadsafe', wraps=loop.call_soon_threadsafe) as wakeup:
            state.schedule_task('periodic', partial(record, 'panel'), at=at)
            wakeup.assert_called()
        loop.call_soon_threadsafe(loop.call_at, deadline, record, 'reference')

    wait_until(lambda: len(fired) == 2)
    assert abs(fired['panel'] - fired['reference']) < 0.2


@pytest.mark.xdist_group(name="server")
def test_server_reuse_sessions(reuse_sessions):
    def app(counts=[0]):
        content = f'# Count {counts[0]}'
        counts[0] += 1
        return content

    r1, r2 = serve_and_request(app, n=2)

    assert len(state._sessions) == 1
    assert ('/', 'default') in state._sessions

    session = state._sessions[('/', 'default')]

    assert session.token in r1.content.decode('utf-8')
    assert session.token not in r2.content.decode('utf-8')

def test_server_session_args(port, server_implementation):
    session_args = []
    def app():
        arg = state.session_args.get("arg", [b"baz"])[0].decode('utf-8')
        session_args.append(arg)
        return arg

    serve_and_wait(app, port=port)

    requests.get(f"http://localhost:{port}/?arg=foo", timeout=30)
    requests.get(f"http://localhost:{port}/?arg=bar", timeout=30)

    assert session_args == ["foo", "bar"]


def test_server_route_params(port, server_implementation):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    route = '/user/{name}' if server_implementation == 'fastapi' else '/user/([^/]+)'
    serve_and_wait({route: app}, port=port)
    requests.get(f"http://localhost:{port}/user/alice", timeout=30)
    requests.get(f"http://localhost:{port}/user/bob", timeout=30)

    if server_implementation == 'fastapi':
        assert route_params == [{'name': 'alice'}, {'name': 'bob'}]
    else:
        assert route_params == [{'0': 'alice'}, {'0': 'bob'}]
    assert app_urls == ['/user/alice', '/user/bob']


@pytest.mark.parametrize(
    ('route', 'requests_and_expected'),
    [
        (
            '/user/{name}',
            [
                ('/user/alice', {'name': 'alice'}),
                ('/user/bob', {'name': 'bob'}),
            ],
        ),
        (
            '/org/{org}/team/{team}/user/{name}',
            [
                ('/org/acme/team/eng/user/alice', {'org': 'acme', 'team': 'eng', 'name': 'alice'}),
                ('/org/holoviz/team/viz/user/bob', {'org': 'holoviz', 'team': 'viz', 'name': 'bob'}),
            ],
        ),
        (
            '/v1/projects/{project}/runs/{run}/artifacts/{artifact}',
            [
                (
                    '/v1/projects/panel/runs/123/artifacts/report',
                    {'project': 'panel', 'run': '123', 'artifact': 'report'}
                ),
                (
                    '/v1/projects/hvplot/runs/456/artifacts/metrics',
                    {'project': 'hvplot', 'run': '456', 'artifact': 'metrics'}
                ),
            ],
        ),
    ],
)
def test_server_route_params_path_templates(port, server_implementation, route, requests_and_expected):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    serve_and_wait({route: app}, port=port)
    for suffix, _expected in requests_and_expected:
        requests.get(f"http://localhost:{port}{suffix}", timeout=30)

    assert route_params == [expected for _, expected in requests_and_expected]
    assert app_urls == [suffix for suffix, _ in requests_and_expected]


def test_server_route_params_path_converter_path(port, server_implementation):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    serve_and_wait({'/files/{filepath:path}': app}, port=port)
    requests.get(f"http://localhost:{port}/files/a/b/c.txt", timeout=30)

    assert route_params == [{'filepath': 'a/b/c.txt'}]
    assert app_urls == ['/files/a/b/c.txt']


def test_server_route_context_size_is_capped(port, server_implementation):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    overlong = 'a' * (_MAX_ROUTE_PARAM_VALUE_CHARS + 300)
    serve_and_wait({'/files/{filepath:path}': app}, port=port)
    requests.get(f"http://localhost:{port}/files/{overlong}", timeout=30)

    assert route_params == [{'filepath': overlong[:_MAX_ROUTE_PARAM_VALUE_CHARS]}]
    assert app_urls == [f"/files/{overlong}"[:_MAX_APP_PATH_CHARS]]


def test_server_route_params_autoload_js(port, server_implementation):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port)
    args = (
        "bokeh-autoload-element=1002"
        "&bokeh-app-path=/user/alice"
        f"&bokeh-absolute-url=http://localhost:{port}/user/alice"
    )
    r = requests.get(f"http://localhost:{port}/user/alice/autoload.js?{args}", timeout=30)
    assert r.status_code == 200
    wait_until(lambda: route_params == [{'name': 'alice'}])
    assert app_urls == ['/user/alice']


def test_server_dynamic_ws_endpoint_resolution(port, server_implementation):
    def app():
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port)
    ws = requests.get(f"http://localhost:{port}/user/alice/ws", timeout=30)
    assert ws.status_code == 400


def test_server_dynamic_metadata_endpoint_resolution(port, server_implementation):
    def app():
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port)
    metadata = requests.get(f"http://localhost:{port}/user/alice/metadata", timeout=30)
    assert metadata.status_code == 200


def test_server_dynamic_static_file_route(port, server_implementation):
    def app():
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port)
    static = requests.get(f"http://localhost:{port}/user/alice/static/does-not-exist.css", timeout=30)
    assert static.status_code == 404


def test_server_dynamic_routes_with_prefix_endpoint_access(port, server_implementation):
    def app():
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port, prefix='/prefix')
    app_page = requests.get(f"http://localhost:{port}/prefix/user/alice", timeout=30)
    assert app_page.status_code == 200
    duplicate_prefix = requests.get(f"http://localhost:{port}/prefix/prefix/user/alice", timeout=30)
    assert duplicate_prefix.status_code == 404
    metadata = requests.get(f"http://localhost:{port}/prefix/user/alice/metadata", timeout=30)
    assert metadata.status_code == 200


def test_fastapi_prefixed_route_registration_no_double_prefix():
    fastapi = pytest.importorskip("fastapi")
    from panel.io.fastapi import add_applications

    app = fastapi.FastAPI()

    def panel_app():
        return 'route'

    application = add_applications({'/user/{name}': panel_app}, app=app, prefix='/prefix')

    # The applications are served by the ASGI application, not registered as
    # FastAPI routes, so the prefix must only be applied once when routing.
    assert set(application.applications) == {'/user/{name}'}
    asgi = application.asgi
    resolved = asgi._resolve_route(asgi._route_path({'path': '/prefix/user/alice'}))
    assert resolved is not None
    assert resolved[1] == ''
    assert resolved[2] == {'name': 'alice'}
    assert asgi._resolve_route(asgi._route_path({'path': '/prefix/prefix/user/alice'})) is None
    assert asgi._route_path({'path': '/user/alice'}) == ''


@pytest.mark.parametrize('server_implementation', ["tornado", "fastapi"], indirect=True)
def test_server_request_preserves_cookies(monkeypatch, port, server_implementation):
    seen_cookie_values = []
    original = Application._extra_request_data

    def wrapped(self, request):
        user_cookie = request.cookies.get('user')
        seen_cookie_values.append(None if user_cookie is None else user_cookie.value)
        return original(self, request)

    monkeypatch.setattr(Application, '_extra_request_data', wrapped)

    def app():
        return 'route'

    serve_and_wait({'/user/{name}': app}, port=port)
    response = requests.get(f"http://localhost:{port}/user/alice", cookies={'user': 'alice'}, timeout=30)
    assert response.status_code == 200
    wait_until(lambda: len(seen_cookie_values) > 0)
    assert seen_cookie_values[-1] == 'alice'


@pytest.mark.parametrize(
    ('route', 'suffix', 'expected_app_url'),
    [
        ('/user/{name}', '/user/alice', '/user/alice'),
        ('/nested/app/{name}', '/nested/app/alice', '/nested/app/alice'),
        (
            '/org/{org}/team/{team}/user/{name}',
            '/org/acme/team/eng/user/alice',
            '/org/acme/team/eng/user/alice'
        ),
        (
            '/v1/projects/{project}/runs/{run}/artifacts/{artifact}',
            '/v1/projects/panel/runs/123/artifacts/report',
            '/v1/projects/panel/runs/123/artifacts/report'
        ),
    ]
)
def test_server_app_url_context(port, server_implementation, route, suffix, expected_app_url):
    app_urls = []

    def app():
        app_urls.append(state.app_url)
        return 'route'

    serve_and_wait({route: app}, port=port)
    requests.get(f"http://localhost:{port}{suffix}", timeout=30)

    assert app_urls == [expected_app_url]


@pytest.mark.parametrize(
    ('route', 'suffix', 'expected_app_url'),
    [
        ('/nested/app/{name}', '/prefix/nested/app/alice', '/prefix/nested/app/alice'),
        (
            '/org/{org}/team/{team}/user/{name}',
            '/prefix/org/acme/team/eng/user/alice',
            '/prefix/org/acme/team/eng/user/alice'
        ),
        (
            '/v1/projects/{project}/runs/{run}/artifacts/{artifact}',
            '/prefix/v1/projects/panel/runs/123/artifacts/report',
            '/prefix/v1/projects/panel/runs/123/artifacts/report'
        ),
    ],
)
def test_server_app_url_context_with_prefix(port, server_implementation, route, suffix, expected_app_url):
    app_urls = []

    def app():
        app_urls.append(state.app_url)
        return 'route'

    serve_and_wait({route: app}, port=port, prefix='/prefix')
    requests.get(f"http://localhost:{port}{suffix}", timeout=30)

    assert app_urls == [expected_app_url]


@pytest.mark.parametrize(
    ('route', 'suffix', 'expected_app_url'),
    [
        ('/user/{name}', '/proxy/user/alice', '/user/alice'),
        ('/nested/app/{name}', '/proxy/nested/app/alice', '/nested/app/alice'),
        (
            '/org/{org}/team/{team}/user/{name}',
            '/proxy/org/acme/team/eng/user/alice',
            '/org/acme/team/eng/user/alice'
        ),
        (
            '/v1/projects/{project}/runs/{run}/artifacts/{artifact}',
            '/proxy/v1/projects/panel/runs/123/artifacts/report',
            '/v1/projects/panel/runs/123/artifacts/report'
        ),
    ]
)
def test_server_app_url_context_on_proxy(
    reverse_proxy, server_implementation, route, suffix, expected_app_url
):
    app_urls = []

    def app():
        app_urls.append(state.app_url)
        return 'route'

    port, proxy = reverse_proxy
    serve_and_wait({route: app}, port=port, proxy=proxy)
    requests.get(f"http://localhost:{proxy}{suffix}", timeout=30)

    assert app_urls == [expected_app_url]


@pytest.mark.parametrize(
    ('route', 'suffix', 'expected_app_url'),
    [
        (
            '/nested/app/{name}',
            '/proxy/prefix/nested/app/alice',
            '/prefix/nested/app/alice'
        ),
        (
            '/org/{org}/team/{team}/user/{name}',
            '/proxy/prefix/org/acme/team/eng/user/alice',
            '/prefix/org/acme/team/eng/user/alice'
        ),
        (
            '/v1/projects/{project}/runs/{run}/artifacts/{artifact}',
            '/proxy/prefix/v1/projects/panel/runs/123/artifacts/report',
            '/prefix/v1/projects/panel/runs/123/artifacts/report'
        ),
    ],
)
def test_server_app_url_context_on_proxy_with_prefix(
    reverse_proxy, server_implementation, route, suffix, expected_app_url
):
    app_urls = []

    def app():
        app_urls.append(state.app_url)
        return 'route'

    port, proxy = reverse_proxy
    serve_and_wait({route: app}, port=port, proxy=proxy, prefix='/prefix')
    requests.get(f"http://localhost:{proxy}{suffix}", timeout=30)

    assert app_urls == [expected_app_url]


@pytest.mark.xdist_group(name="server")
def test_server_reuse_sessions_with_session_key_func(port, reuse_sessions):
    config.session_key_func = lambda r: (r.path, r.arguments.get('arg', [''])[0])
    def app(counts=[0]):
        if 'arg' in state.session_args:
            title = state.session_args['arg'][0].decode('utf-8')
        else:
            title = 'Empty'
        content = f"# Count {counts[0]}"
        tmpl = BootstrapTemplate(title=title)
        tmpl.main.append(content)
        counts[0] += 1
        return tmpl

    serve_and_wait(app, port=port)

    r1 = requests.get(f"http://localhost:{port}/?arg=foo", timeout=30)
    r2 = requests.get(f"http://localhost:{port}/?arg=bar", timeout=30)

    assert len(state._sessions) == 2
    assert ('/', b'foo') in state._sessions
    assert ('/', b'bar') in state._sessions

    session1, session2 = state._sessions.values()
    assert session1.token in r1.content.decode('utf-8')
    assert session2.token in r2.content.decode('utf-8')


@pytest.mark.xdist_group(name="server")
def test_show_server_info(html_server_session, markdown_server_session):
    *_, html_port = html_server_session
    *_, markdown_port = markdown_server_session
    server_info = repr(state)
    assert f"127.0.0.1:{html_port} - HTML" in server_info
    assert f"127.0.0.1:{markdown_port} - Markdown" in server_info


@pytest.mark.xdist_group(name="server")
def test_kill_all_servers(html_server_session, markdown_server_session):
    _, server_1, *_ = html_server_session
    _, server_2, *_ = markdown_server_session
    state.kill_all_servers()
    assert server_1._stopped
    assert server_2._stopped


def test_serve_start_false_preserves_sigint_handler(asyncio_loop):
    handler = lambda *args: None
    previous = signal.signal(signal.SIGINT, handler)
    try:
        server = get_server(Markdown('foo'), port=0, address='127.0.0.1', show=False, start=False)
        try:
            assert signal.getsignal(signal.SIGINT) is handler
        finally:
            server.stop()
    finally:
        signal.signal(signal.SIGINT, previous)


def test_async_execute_without_running_loop_reuses_thread_loop():
    loops = []

    async def cb():
        loops.append(asyncio.get_running_loop())

    def run():
        async_execute(cb)
        async_execute(cb)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()

    assert len(loops) == 2
    assert loops[0] is loops[1]
    assert loops[0] not in getattr(IOLoop, '_ioloop_for_asyncio', {})


def test_async_execute_without_running_loop_survives_asyncio_run(monkeypatch):
    import gc

    unraisable = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)
    loops = []

    async def cb():
        loops.append(asyncio.get_running_loop())

    def run():
        async_execute(cb)
        # asyncio.run resets the thread's current loop to None on exit
        asyncio.run(asyncio.sleep(0))
        gc.collect()
        async_execute(cb)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    del thread
    gc.collect()

    assert len(loops) == 2
    assert loops[0] is loops[1]
    assert loops[0].is_closed()
    assert not unraisable


def test_threaded_server_stop_does_not_leave_unstarted_tasks(monkeypatch):
    import gc
    import sys

    unraisable = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)

    serve_and_wait(Markdown('# Title'))
    thread = next(iter(state._threads.values()))
    loop = thread.asyncio_loop

    async def respawn():
        loop.create_task(respawn())

    def create_task_and_stop():
        loop.create_task(respawn())
        loop.stop()

    loop.call_soon_threadsafe(create_task_and_stop)
    thread.join(timeout=5)
    assert not thread.is_alive()
    thread = loop = None
    gc.collect()

    assert [u.object for u in unraisable] == []


@pytest.mark.parametrize('server_implementation', ['fastapi'], indirect=True)
def test_threaded_server_finishes_transport_close_on_last_loop_turn(server_implementation, monkeypatch):
    """A transport closed as serve() finishes still needs its connection_lost callback."""
    serve_and_wait(Markdown('# Title'), server_id='last-turn')
    thread = state._threads['last-turn']
    server = state._servers['last-turn'][0]
    shutdown = server.shutdown
    loop = thread.asyncio_loop
    sock, peer = socket.socketpair()
    with sock, peer:
        connection = loop.create_connection(asyncio.Protocol, sock=sock)
        transport, _ = asyncio.run_coroutine_threadsafe(connection, loop).result(5)

        async def close_on_shutdown(*args, **kwargs):
            await shutdown(*args, **kwargs)
            loop.call_soon(transport.close)

        monkeypatch.setattr(server, 'shutdown', close_on_shutdown)
        thread.stop()
        assert sock.fileno() == -1


def test_threaded_server_stop_closes_tornado_loop():
    serve_and_wait(Markdown('# Title'))
    server_id = next(iter(state._threads))
    io_loop = state._servers[server_id][0].io_loop

    state.kill_all_servers()

    assert io_loop.closing


@pytest.mark.xdist_group(name="server")
def test_multiple_titles(multiple_apps_server_sessions):
    """Serve multiple apps with a title per app."""
    session1, session2 = multiple_apps_server_sessions(
        slugs=('app1', 'app2'), titles={'app1': 'APP1', 'app2': 'APP2'})
    assert session1.document.title == 'APP1'
    assert session2.document.title == 'APP2'

    # Slug names and title keys should match
    with pytest.raises(KeyError):
        session1, session2 = multiple_apps_server_sessions(
            slugs=('app1', 'app2'), titles={'badkey': 'APP1', 'app2': 'APP2'})


def test_serve_can_serve_panel_app_from_file(server_implementation, asyncio_loop):
    path = pathlib.Path(__file__).parent / "io"/"panel_app.py"
    server = get_server({"panel-app": path})
    assert "/panel-app" in server._tornado.applications


def test_serve_can_serve_bokeh_app_from_file(server_implementation, asyncio_loop):
    path = pathlib.Path(__file__).parent / "io"/"bk_app.py"
    server = get_server({"bk-app": path})
    assert "/bk-app" in server._tornado.applications



def test_server_on_load_after_init_with_threads(server_implementation, threads):
    loaded = []

    def cb():
        loaded.append((state.curdoc, state.loaded))

    def app():
        state.onload(cb)
        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)
        return 'App'

    serve_and_request(app)

    wait_until(lambda: len(loaded) == 1)

    doc = loaded[0][0]
    with set_curdoc(doc):
        state.onload(cb)

    wait_until(lambda: len(loaded) == 2)
    assert loaded == [(doc, False), (doc, True)]


def test_server_on_load_after_init(server_implementation):
    loaded = []

    def cb():
        loaded.append((state.curdoc, state.loaded))

    def app():
        state.onload(cb)
        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)
        return 'App'

    serve_and_request(app)

    wait_until(lambda: len(loaded) == 1)

    doc = loaded[0][0]
    with set_curdoc(doc):
        state.onload(cb)

    wait_until(lambda: len(loaded) == 2)
    assert loaded == [(doc, False), (doc, True)]


def test_server_on_load_during_load(server_implementation, threads):
    loaded = []

    def cb():
        loaded.append(state.loaded)

    def cb2():
        state.onload(cb)

    def app():
        state.onload(cb)
        state.onload(cb2)
        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)
        return 'App'

    serve_and_request(app)

    # Checks whether onload callback was executed twice once before and once during load
    wait_until(lambda: loaded == [False, False])


def test_server_thread_pool_on_load(server_implementation, threads):
    counts = []

    def cb(count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] -= 1

    def app():
        state.onload(cb, threaded=True)
        state.onload(cb, threaded=True)

        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)

        return 'App'

    serve_and_request(app)

    # Checks whether onload callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_thread_pool_execute(server_implementation, threads):
    counts = []

    def cb(count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] -= 1

    def app():
        state.execute(cb, schedule='thread')
        state.execute(cb, schedule='thread')
        return 'App'

    serve_and_request(app)

    # Checks whether execute was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_thread_pool_defer_load(server_implementation, threads):
    counts = []
    completed = []

    def cb(count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        value = counts[-1]
        count[0] -= 1
        completed.append(1)
        return value

    def app():
        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)

        return Row(
            ParamFunction(cb, defer_load=True),
            ParamFunction(cb, defer_load=True),
        )

    serve_and_request(app)

    # Checks whether defer_load callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)
    # Ensure both deferred callbacks have fully finished processing before the
    # server and thread pool are torn down, otherwise in-flight work can try
    # to schedule a callback on the session's event loop after it is closed.
    wait_until(lambda: len(completed) == 2, timeout=10000)


async def test_server_text_input_update_before_click_event(server_implementation):
    button = Button(label='Click')
    text_input = TextInput()

    called = []

    def cb(event):
        called.append(event)
        # cb would be called before `value` is set would the Bokeh event
        # not be debounced.
        assert text_input.value == 'foo'

    button.on_click(cb)
    layout = Row(button, text_input)

    serve_and_request(layout)

    model = list(layout._models.values())[0][0]
    doc = model.document
    with set_curdoc(doc):
        text_input._server_change(doc, ref=None, subpath=None, attr='value', old='', new='foo')
        # Give a chance to the event to propagate
        await asyncio.sleep(0.01)
        button._server_event(doc, ButtonClick(model=model.children[0]))

    wait_until(lambda: bool(called))


def test_server_thread_pool_change_event(server_implementation, threads):
    button = Button(label='Click')
    button2 = Button(label='Click')

    counts = []

    def cb(event, count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] -= 1

    button.on_click(cb)
    button2.on_click(cb)
    layout = Row(button, button2)

    serve_and_request(layout)

    model = list(layout._models.values())[0][0]
    doc = model.document
    with set_curdoc(doc):
        button._server_change(doc, model.ref['id'], None, 'clicks', 0, 1)
        button2._server_change(doc, model.ref['id'], None, 'clicks', 0, 1)

    # Checks whether Button on_click callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_thread_pool_bokeh_event(server_implementation, threads):
    import pandas as pd

    df = pd.DataFrame({'A': range(5), 'B': range(5)})

    tabulator = Tabulator(df)

    counts = []
    completed = []

    def cb(event, count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] -= 1
        completed.append(1)

    tabulator.on_edit(cb)

    serve_and_request(tabulator)

    ref, (model, _) = list(tabulator._models.items())[0]
    doc = model.document
    for row in range(5):
        # on_edit only fires once the edit's value lands in tabulator.value,
        # via the ColumnDataSource patch below - a distinct row is used per
        # iteration so each is independently dispatched (and can overlap on
        # the thread pool) rather than all firing from a single patch.
        event = TableEditEvent(model, 'A', row, value=row + 10, old=row)
        tabulator._server_event(doc, event)
    wait_until(lambda: len(tabulator._pending_edits) == 5)

    for row in range(5):
        new_data = dict(model.source.data)
        new_data['A'][row] = row + 10
        tabulator._server_change(doc, ref, None, 'data', model.source.data, new_data)
        wait_until(lambda row=row: ('A', row) not in tabulator._pending_edits)

    # Checks whether Tabulator on_edit callback was executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)
    # Ensure all dispatched events have fully finished processing before the
    # server and thread pool are torn down, otherwise in-flight work can try
    # to schedule a callback on the session's event loop after it is closed.
    wait_until(lambda: len(completed) == 5, timeout=10000)


def test_server_thread_pool_periodic(server_implementation, threads):
    counts = []

    def cb(count=[0]):
        count[0] += 1
        counts.append(count[0])
        time.sleep(0.5)
        count[0] -= 1

    def app():
        button = Button(label='Click')
        state.add_periodic_callback(cb, 100)
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)
        return button

    serve_and_request(app)

    # Checks whether periodic callbacks were executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_thread_pool_is_loop_default_executor(threads):
    """
    With --num-threads set, the shared thread pool must be installed as the
    server loop's default executor so Bokeh's asyncio.to_thread offloading is
    bounded by the same pool.
    """
    executors = {}

    def app():
        loop = state.curdoc.session_context.server_context.application_context.io_loop
        executors['default'] = loop.asyncio_loop._default_executor
        return Button(label='Click')

    serve_and_request(app)

    wait_until(lambda: 'default' in executors)
    assert executors['default'] is state._thread_pool


def test_server_concurrent_session_init_isolated(threads):
    """
    Multiple sessions initializing concurrently on worker threads must each
    observe their own curdoc, without cross-contamination from the shared
    thread pool.
    """
    seen = []

    def app():
        doc = state.curdoc
        # Hold in the init body so multiple sessions overlap on the pool.
        time.sleep(0.2)
        # curdoc must still be this session's document after the sleep.
        seen.append(doc is state.curdoc and doc is not None)
        return Button(label='Click')

    serve_and_request(app, n=4)

    wait_until(lambda: len(seen) == 4)
    assert all(seen)


def test_server_thread_pool_onload(threads):
    counts = []

    def app(count=[0]):
        button = Button(label='Click')
        def onload():
            count[0] += 1
            counts.append(count[0])
            time.sleep(2)
            count[0] -= 1

        state.onload(onload)

        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)

        return button

    serve_and_request(app, n=2)

    # Checks whether onload callbacks were executed concurrently
    wait_until(lambda: len(counts) > 0 and max(counts) > 1)


def test_server_thread_pool_busy(server_implementation, threads):
    button = Button(label='Click')
    clicks = []

    def cb(event):
        time.sleep(0.5)

    def simulate_click():
        click = ButtonClick(model=None)
        clicks.append(click)
        button._comm_event(state.curdoc, click)

    button.on_click(cb)

    def app():
        state.curdoc.add_next_tick_callback(simulate_click)
        state.curdoc.add_next_tick_callback(simulate_click)
        state.curdoc.add_next_tick_callback(simulate_click)
        return button

    serve_and_request(app, suffix="/")

    wait_until(lambda: len(clicks) == 3 and not state._busy_counter and not state.busy)


def test_server_async_onload(threads):
    counts = []

    def app(count=[0]):
        button = Button(label='Click')
        async def onload():
            count[0] += 1
            counts.append(count[0])
            await asyncio.sleep(2)
            count[0] -= 1

        state.onload(onload)

        # Simulate rendering
        def loaded():
            state._schedule_on_load(state.curdoc, None)
        state.execute(loaded, schedule=True)

        return button

    serve_and_request(app, n=2)

    # Checks whether onload callbacks were executed concurrently
    wait_until(lambda: len(counts) and max(counts) >= 2)


class CustomBootstrapTemplate(BootstrapTemplate):

    _css = ['./assets/custom.css']


def test_server_template_custom_resources(port):
    template = CustomBootstrapTemplate()

    r = serve_and_request({'template': template}, suffix="/components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css")

    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_server_template_custom_resources_on_proxy(reverse_proxy):
    template = CustomBootstrapTemplate()

    port, proxy = reverse_proxy
    r = serve_and_request(
        {'template': template}, port=port, proxy=proxy,
        suffix="/proxy/components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"
    )

    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_server_ico_path_on_proxy(reverse_proxy):
    md = Markdown('# Favicon test')

    ico_path = DIST_DIR / "images" / "icon-32x32.png"
    port, proxy = reverse_proxy
    r = serve_and_request(
        {'app': md}, port=port, proxy=proxy, ico_path=ico_path,
        suffix="/proxy/app"
    )

    assert '<link rel="icon" href="./favicon.ico"' in r.content.decode('utf-8')
    ico = requests.get(f"http://localhost:{proxy}/proxy/favicon.ico", timeout=30)
    assert ico.content == ico_path.read_bytes()


def test_server_route_params_on_proxy(reverse_proxy, server_implementation):
    route_params = []
    app_urls = []

    def app():
        route_params.append(state.route_params)
        app_urls.append(state.app_url)
        return 'route'

    port, proxy = reverse_proxy
    serve_and_request(
        {'/user/{name}': app},
        port=port,
        proxy=proxy,
        suffix='/proxy/user/alice'
    )

    assert route_params == [{'name': 'alice'}]
    assert app_urls == ['/user/alice']


def test_server_template_custom_resources_with_prefix(port):
    template = CustomBootstrapTemplate()

    path = "/prefix/components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"
    r = serve_and_request({'template': template}, prefix='/prefix', suffix=path)
    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_server_template_custom_resources_with_prefix_and_proxy(reverse_proxy):
    (port, proxy) = reverse_proxy
    template = CustomBootstrapTemplate()

    path = "/proxy/prefix/components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"
    r = serve_and_request({'template': template}, port=port, proxy=proxy, prefix='/prefix', suffix=path)

    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')

def test_server_template_custom_resources_with_prefix_relative_url(port):
    template = CustomBootstrapTemplate()

    r = serve_and_request({'template': template}, prefix='/prefix', port=port, suffix='/prefix/template')

    assert 'href="components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"' in r.content.decode('utf-8')

def test_server_template_custom_resources_with_prefix_and_proxy_relative_url(reverse_proxy):
    template = CustomBootstrapTemplate()

    (port, proxy) = reverse_proxy
    r = serve_and_request({'template': template}, prefix='/prefix', port=port, proxy=proxy, suffix='/proxy/prefix/template')

    assert 'href="components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"' in r.content.decode('utf-8')

def test_server_template_custom_resources_with_subpath_and_prefix_relative_url(port):
    template = CustomBootstrapTemplate()

    r = serve_and_request({'/subpath/template': template}, port=port, prefix='/prefix', suffix='/prefix/subpath/template')

    assert 'href="../components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"' in r.content.decode('utf-8')

def test_server_template_custom_resources_with_subpath_and_prefix_and_proxy_relative_url(reverse_proxy):
    template = CustomBootstrapTemplate()

    port, proxy = reverse_proxy
    r = serve_and_request({'/subpath/template': template}, port=port, proxy=proxy, prefix='/prefix', suffix='/proxy/prefix/subpath/template')

    assert 'href="../components/panel.tests.test_server/CustomBootstrapTemplate/_css/assets/custom.css"' in r.content.decode('utf-8')


class CustomComponent(ReactiveHTML):

    _extension_name = 'custom'

    __css__ = ['./assets/custom.css']


def test_server_component_custom_resources(port):
    component = CustomComponent()

    path = "/components/panel.tests.test_server/CustomComponent/__css__/assets/custom.css"
    r = serve_and_request({'component': component}, suffix=path, port=port)

    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')


def test_server_component_resource_does_not_import_module(port, tmp_path, monkeypatch):
    (tmp_path / 'panel_unimported_mod.py').write_text('raise SystemExit(1)\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    serve_and_wait({'component': CustomComponent()}, port=port)
    r = requests.get(f"http://127.0.0.1:{port}/components/panel_unimported_mod/x/__css__/y.css", timeout=10)
    assert r.status_code == 404
    assert 'panel_unimported_mod' not in sys.modules
    assert requests.get(f"http://127.0.0.1:{port}/liveness", timeout=10).ok


def test_server_component_resource_non_class(port):
    serve_and_wait({'component': CustomComponent()}, port=port)
    r = requests.get(f"http://127.0.0.1:{port}/components/panel.tests.test_server/pathlib/__css__/y.css", timeout=10)
    assert r.status_code == 404


def test_server_component_custom_resources_with_prefix(port):
    component = CustomComponent()

    r = serve_and_request(
        {'component': component}, prefix='/prefix', port=port,
        suffix="/prefix/components/panel.tests.test_server/CustomComponent/__css__/assets/custom.css"
    )

    with open(pathlib.Path(__file__).parent / 'assets' / 'custom.css', encoding='utf-8') as f:
        assert f.read() == r.content.decode('utf-8').replace('\r\n', '\n')


def test_server_component_custom_resources_with_prefix_relative_url(port):
    component = CustomComponent()

    r = serve_and_request({'component': component}, port=port, prefix='/prefix', suffix='/prefix/component')

    assert f'href="components/panel.tests.test_server/CustomComponent/__css__/assets/custom.css?v={JS_VERSION}"' in r.content.decode('utf-8')


def test_server_component_custom_resources_with_subpath_and_prefix_relative_url(port):
    component = CustomComponent()

    r = serve_and_request({'/subpath/component': component}, port=port, prefix='/prefix', suffix='/prefix/subpath/component')

    assert f'href="../components/panel.tests.test_server/CustomComponent/__css__/assets/custom.css?v={JS_VERSION}"' in r.content.decode('utf-8')


def test_server_component_css_with_prefix_relative_url(port):
    component = TextEditor()

    r = serve_and_request({'component': component}, suffix='/component', port=port)

    assert 'href="static/extensions/panel/bundled/quillinput/quill@2.0.2/dist/quill.snow.css' in r.content.decode('utf-8')


def test_server_component_css_with_subpath_and_prefix_relative_url(port):
    component = TextEditor()

    r = serve_and_request({'/subpath/component': component}, prefix='/prefix', suffix='/prefix/subpath/component', port=port)

    assert 'href="../static/extensions/panel/bundled/quillinput/quill@2.0.2/dist/quill.snow.css' in r.content.decode('utf-8')


def synchronous_handler(event=None):
    raise Exception()

async def async_handler(event=None):
    raise Exception()

@pytest.mark.parametrize(
    'threads, handler', [
        ('threads', synchronous_handler),
        ('nothreads', synchronous_handler),
        ('threads', async_handler),
        ('nothreads', async_handler)
])
def test_server_exception_handler_bokeh_event(threads, handler, request):
    request.getfixturevalue(threads)

    exceptions = []

    def exception_handler(e):
        exceptions.append(e)

    def simulate_click():
        button._comm_event(state.curdoc, ButtonClick(model=None))

    button = Button()
    button.on_click(handler)

    def app():
        config.exception_handler = exception_handler
        state.curdoc.add_next_tick_callback(simulate_click)
        return button

    serve_and_request(app)

    wait_until(lambda: len(exceptions) == 1)


def test_server_busy_cleanup_starts_from_locked_callback():
    button = Button()

    def app():
        state.curdoc.add_next_tick_callback(
            lambda: button._comm_event(state.curdoc, ButtonClick(model=None))
        )
        return button

    serve_and_request(app)

    wait_until(lambda: button.clicks == 1)
    wait_until(lambda: (
        type(state)._busy_cleanup_scheduled is not None and
        type(state)._busy_cleanup_scheduled._cb is not None
    ))


@pytest.mark.parametrize(
    'threads, handler', [
        ('threads', synchronous_handler),
        ('nothreads', synchronous_handler),
        ('threads', async_handler),
        ('nothreads', async_handler)
])
def test_server_exception_handler_async_change_event(threads, handler, request):
    request.getfixturevalue(threads)

    exceptions = []

    def exception_handler(e):
        exceptions.append(e)

    def simulate_input():
        text_input._server_change(state.curdoc, ref=None, subpath=None, attr='value', old='', new='foo')

    text_input = TextInput()
    text_input.param.watch(handler, 'value')

    def app():
        config.exception_handler = exception_handler
        state.curdoc.add_next_tick_callback(simulate_input)
        return text_input

    serve_and_request(app)

    wait_until(lambda: len(exceptions) == 1)


@pytest.mark.parametrize(
    'threads, handler', [
        ('threads', synchronous_handler),
        ('nothreads', synchronous_handler),
        ('threads', async_handler),
        ('nothreads', async_handler)
])
def test_server_exception_handler_async_onload_event(threads, handler, request):
    request.getfixturevalue(threads)

    exceptions = []

    def exception_handler(e):
        exceptions.append(e)

    def loaded():
        state._schedule_on_load(state.curdoc, None)

    text_input = TextInput()

    def app():
        config.exception_handler = exception_handler
        state.onload(handler)
        state.curdoc.add_next_tick_callback(loaded)
        return text_input

    serve_and_request(app)

    wait_until(lambda: len(exceptions) == 1)


def test_server_no_warning_empty_layout(caplog):

    bk_logger = logging.getLogger('bokeh')
    old_level = bk_logger.level
    old_propagate = bk_logger.propagate
    try:
        # Test pretty dependent on how Bokeh sets up its logging system
        bk_logger.propagate = True
        bk_logger.setLevel(logging.WARNING)

        app = Row()

        serve_and_request(app)

        time.sleep(1)

        for rec in caplog.records:
            if rec.levelname == 'WARNING':
                assert 'EMPTY_LAYOUT' not in rec.message
    finally:
        bk_logger.setLevel(old_level)
        bk_logger.propagate = old_propagate


def test_server_threads_save(threads, tmp_path):
    # https://github.com/holoviz/panel/issues/5957

    button = Button()
    fsave = tmp_path / 'button.html'

    def cb(event):
        button.save(fsave)

    def simulate_click():
        button._comm_event(state.curdoc, ButtonClick(model=None))

    button.on_click(cb)

    def app():
        state.curdoc.add_next_tick_callback(simulate_click)
        return button

    serve_and_request(app)

    wait_until(lambda: fsave.exists())


def test_threaded_server_stop_finishes_locked_callbacks(monkeypatch):
    import gc
    import sys

    unraisable = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)
    started, finished = threading.Event(), []

    def app():
        doc = state.curdoc

        async def slow():
            started.set()
            await asyncio.sleep(0.2)
            finished.append('done')

        doc.add_next_tick_callback(slow)
        return Markdown('# Title')

    serve_and_request(app)
    assert started.wait(5)

    state.kill_all_servers()
    gc.collect()

    assert finished == ['done']
    assert [u.object for u in unraisable] == []


def test_threaded_server_stop_runs_unload_hook(monkeypatch):
    from unittest.mock import Mock

    admin_context = Mock()
    monkeypatch.setattr(state, '_admin_context', admin_context)

    serve_and_wait(Markdown('# Title'))
    state.kill_all_servers()

    admin_context.run_unload_hook.assert_called_once()


def test_threaded_server_stops_when_autoreload_failed(monkeypatch):
    from unittest.mock import Mock

    async def failing_watcher(stop_event=None):
        raise FileNotFoundError('Watched file was removed')

    monkeypatch.setattr('panel.io.reload.setup_autoreload_watcher', failing_watcher)
    admin_context = Mock()
    monkeypatch.setattr(state, '_admin_context', admin_context)

    with config.set(autoreload=True):
        serve_and_wait(Markdown('# Title'))
    state.kill_all_servers()

    admin_context.run_unload_hook.assert_called_once()


@pytest.mark.skipif(not check_cli_tool("caddy"), reason="caddy is not installed")
def test_reverse_proxy_picks_another_port_when_taken(monkeypatch):
    taken = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    taken.bind(('127.0.0.1', 0))
    taken.listen()
    taken_port = taken.getsockname()[1]
    ports = iter([(taken_port,)])
    open_ports = test_util.get_open_ports
    monkeypatch.setattr(test_util, 'get_open_ports', lambda n=1: next(ports, None) or open_ports(n))
    try:
        with reverse_proxy_ctx(port=1234) as (_, proxy_port):
            assert proxy_port != taken_port
            socket.create_connection(('127.0.0.1', proxy_port), timeout=5).close()
    finally:
        taken.close()


@unix_only
@pytest.mark.parametrize('num_procs', [1, 3])
def test_serve_show_opens_single_tab(num_procs):
    script = (
        "import os\n"
        "import panel as pn\n"
        "from bokeh.server.server import Server\n"
        "Server.show = lambda self, *a, **k: print(f'SHOW {os.getpid()}', flush=True)\n"
        f"server = pn.serve(lambda: pn.panel('x'), num_procs={num_procs}, show=True,\n"
        "                  port=0, start=False, verbose=False)\n"
        "server.io_loop.call_later(1, server.io_loop.stop)\n"
        "server.io_loop.start()\n"
        "os._exit(0)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60
    ).stdout
    assert out.count('SHOW') == 1


@pytest.mark.parametrize('interpreter', [[], ['-m', 'IPython', '--simple-prompt']], ids=['python', 'ipython'])
def test_serve_threaded_stops_when_leaving_prompt(interpreter):
    if 'IPython' in interpreter:
        pytest.importorskip('IPython')
    # https://github.com/holoviz/panel/issues/6776
    script = (
        "import panel as pn; "
        "pn.serve(lambda: pn.panel('x'), port=0, show=False, threaded=True)"
    )
    process = subprocess.run(
        [sys.executable, *interpreter, "-i", "-c", script],
        input="exit()\n", text=True, capture_output=True, timeout=60
    )
    assert process.returncode == 0
    assert "Launching server" in process.stdout


@pytest.mark.parametrize('interpreter', [[], ['-m', 'IPython']], ids=['python', 'ipython'])
def test_serve_threaded_after_main_thread_finishes(interpreter):
    if 'IPython' in interpreter:
        pytest.importorskip('IPython')
    # https://github.com/holoviz/panel/issues/9044
    port = get_open_ports()[0]
    script = (
        "import panel as pn\n"
        f"pn.serve(lambda: pn.panel('x'), port={port}, show=False, threaded=True,\n"
        "         liveness=True)\n"
    )
    process = subprocess.Popen([sys.executable, *interpreter, "-c", script])
    try:
        # The script's main thread finishes before the server responds
        wait_for_server(port, timeout=60)
        response = requests.get(f"http://127.0.0.1:{port}/", timeout=10)
        # Session replies are handed to a separate thread pool; a broken
        # pool leaves the client waiting forever, hence the timeout
        def pull_roots():
            with pull_session(url=f"http://127.0.0.1:{port}/") as session:
                return session.document.roots
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            roots = executor.submit(pull_roots).result(timeout=30)
        finally:
            executor.shutdown(wait=False)
    finally:
        process.kill()
        process.wait()
    assert response.status_code == 200
    assert roots


def test_subpath_route_matches_bare_prefix():
    import re

    from panel.io.server import compile_route_template, subpath_param
    pattern, params = compile_route_template('/app/{subpath:path}')
    assert params == ('subpath',)
    assert re.fullmatch(pattern, '/app').groupdict() == {'subpath': None}
    assert re.fullmatch(pattern, '/app/a/b').groupdict() == {'subpath': 'a/b'}
    assert re.fullmatch(pattern, '/application') is None
    assert subpath_param('/app/{subpath:path}') == 'subpath'
    assert subpath_param(pattern) == 'subpath'
    assert subpath_param('/files/{fp:path}/x') is None


def test_root_subpath_app_does_not_shadow_other_routes(server_implementation):
    import requests

    from panel.tests.util import serve_and_wait
    served = []

    def app(name):
        def view():
            served.append(name)
            return name
        return view

    port = serve_and_wait({'/other': app('other'), '/{subpath:path}': app('root')})
    get = lambda path: requests.get(f'http://127.0.0.1:{port}{path}', timeout=10)  # noqa: E731
    assert get('/static/extensions/panel/panel.min.js').headers['Content-Type'].startswith('application/javascript')
    assert get('/liveness').status_code == 200
    for path in ('/', '/a/b', '/other'):
        response = get(path)
        assert response.status_code == 200 and 'text/html' in response.headers['Content-Type']
    assert served == ['root', 'root', 'other']


def test_server_response_status_set_by_app(server_implementation):
    import requests

    from panel.tests.util import serve_and_wait

    def app():
        state.set_response_status(404)
        return Markdown('# Not found')

    port = serve_and_wait({'/missing': app, '/found': lambda: 'found'})
    missing = requests.get(f'http://127.0.0.1:{port}/missing', timeout=10)
    assert missing.status_code == 404 and 'text/html' in missing.headers['Content-Type']
    assert 'bokeh' in missing.text.lower()
    assert requests.get(f'http://127.0.0.1:{port}/found', timeout=10).status_code == 200


def test_server_sync_path_not_found_status(server_implementation):
    import requests

    from panel.tests.util import serve_and_wait

    class Nav(param.Parameterized):
        view = param.Selector(default='overview', objects=['overview', 'tasks'])

    def app():
        state.location.sync_path(Nav(), '/{view}')
        return 'app'

    port = serve_and_wait({'/app': app}, subpaths=True)
    get = lambda path: requests.get(f'http://127.0.0.1:{port}{path}', timeout=10).status_code  # noqa: E731
    assert [get(p) for p in ('/app', '/app/tasks', '/app/nonsense', '/app/tasks/extra')] == [200, 200, 404, 404]


@pytest.mark.parametrize('route', ['/sales-q4', '/sales.q4'])
def test_server_subpaths_metadata_reports_display_route(server_implementation, route):
    port = serve_and_wait({route: lambda: 'app'}, subpaths=True)
    metadata = requests.get(f'http://127.0.0.1:{port}{route}/x/metadata', timeout=10)
    assert metadata.status_code == 200
    assert metadata.json() == {'url': route, 'data': {}}


@pytest.mark.parametrize('route', ['/sales-q4', '/sales.q4'])
def test_server_subpaths_root_redirect(route):
    port = serve_and_wait({route: lambda: 'app'}, subpaths=True)
    response = requests.get(f'http://127.0.0.1:{port}/', allow_redirects=False, timeout=10)
    assert response.status_code == 302
    assert response.headers['Location'] == f'.{route}'


def test_server_subpaths_index_links():
    with config.set(index_titles={'/sales.q4': 'Quarterly sales'}):
        response = serve_and_request({'/sales-q4': Markdown('A'), '/sales.q4': Markdown('B')}, subpaths=True)
    assert 'href="./sales-q4"' in response.text
    assert 'href="./sales.q4"' in response.text
    assert '<h2 class="pn-card-title">Quarterly sales</h2>' in response.text


def test_server_uri_with_two_question_marks(server_implementation):
    import requests

    from panel.tests.util import serve_and_wait

    pathnames = []

    def app():
        pathnames.append((state.location.pathname, state.location.search))
        return 'app'

    port = serve_and_wait({'/app': app})
    response = requests.get(f'http://127.0.0.1:{port}/app?a=1?b=2', timeout=10)
    assert response.status_code == 200
    assert 'Traceback' not in response.text
    assert pathnames == [('/app', '?a=1?b=2')]


def test_set_response_status_validates():
    from bokeh.document import Document

    from panel.io.state import set_curdoc

    with pytest.raises(RuntimeError):
        state.set_response_status(404)
    doc = Document()
    with set_curdoc(doc):
        for bad in (99, 600, '404', True):
            with pytest.raises(ValueError, match='must be an HTTP status code'):
                state.set_response_status(bad)
        for bodyless in (100, 101, 199, 204, 205, 304):
            with pytest.raises(ValueError, match='does not allow a body'):
                state.set_response_status(bodyless)
        state.set_response_status(404)
    assert state._response_status[doc] == 404


@pytest.mark.parametrize('routes', [
    ('/sales', '/sales/{subpath:path}'),
    ('/sales/{subpath:path}', '/sales'),
])
def test_subpath_routes_reject_collisions(routes):
    from panel.io.server import subpath_routes

    with pytest.raises(ValueError) as exc:
        subpath_routes({route: object() for route in routes}, True)
    assert all(repr(route) in str(exc.value) for route in routes)


def test_subpath_routes_selects_apps_and_their_index():
    from panel.io.server import display_route, index_page_items, subpath_routes
    hub, other, admin = object(), object(), object()
    apps = {'/hub': hub, '/': hub, '/other': other, '/admin': admin, '/user/{name}': other}
    assert subpath_routes(apps, True, skip=['/admin']) == {
        '/hub/{subpath:path}': hub, '/{subpath:path}': hub, '/other/{subpath:path}': other,
        '/admin': admin, '/user/{name}': other,
    }
    assert subpath_routes(apps, ['other']) == {
        '/hub': hub, '/': hub, '/other/{subpath:path}': other, '/admin': admin, '/user/{name}': other,
    }
    assert subpath_routes(apps, False) == apps
    assert display_route('/hub/{subpath:path}') == '/hub'
    assert display_route('/hub(?:/(?P<subpath>.*))?') == '/hub'
    assert display_route('(?:/(?P<subpath>.*))?') == '/'
    assert index_page_items(['/hub(?:/(?P<subpath>.*))?', '/other'], '') == ['/hub', '/other']


def test_serve_subpaths_keyword():
    import requests

    from panel.tests.util import serve_and_wait
    port = serve_and_wait({'/hub': lambda: 'hub', '/other': lambda: 'other'}, subpaths=['hub'])
    get = lambda path: requests.get(f'http://127.0.0.1:{port}{path}', timeout=10).status_code  # noqa: E731
    assert [get(p) for p in ('/hub', '/hub/a/b', '/other', '/other/a')] == [200, 200, 200, 404]


@pytest.mark.parametrize('more,less', [
    ('/app/{subpath:path}', '/{user}/{subpath:path}'),
    ('/app/{subpath:path}', '/{subpath:path}'),
    ('/a/b/{subpath:path}', '/app/{subpath:path}'),
    ('/app(?:/(?P<subpath>.*))?', '/(?P<user>[^/]+)(?:/(?P<subpath>.*))?'),
    ('/a/b(?:/(?P<subpath>.*))?', '/app(?:/(?P<subpath>.*))?'),
])
def test_route_specificity_orders_overlapping_routes(more, less):
    from panel.io.routes import route_specificity
    assert route_specificity(more) > route_specificity(less)


def test_subpath_app_takes_precedence_over_less_specific_template(server_implementation):
    import requests

    from panel.tests.util import serve_and_wait
    served = []

    def user():
        served.append(('user', dict(state.route_params)))
        return 'user'

    def app():
        served.append(('app', dict(state.route_params)))
        return 'app'

    port = serve_and_wait({'/{user}': user, '/app': app}, subpaths=['app'])
    for path in ('/app', '/app/x', '/bob'):
        assert requests.get(f'http://127.0.0.1:{port}{path}', timeout=10).status_code == 200
    assert served == [('app', {}), ('app', {'subpath': 'x'}), ('user', {'user': 'bob'})]


def test_subpath_directory_app_serves_its_static_files(server_implementation, tmp_path):
    import requests

    from panel.tests.util import serve_and_wait
    app_dir = tmp_path / 'dirapp'
    (app_dir / 'static').mkdir(parents=True)
    (app_dir / 'main.py').write_text("import panel as pn\npn.panel('dir app').servable()\n")
    (app_dir / 'static' / 'style.css').write_text('.dirapp { color: red; }')
    from panel.io.application import build_single_handler_application
    port = serve_and_wait({'dirapp': build_single_handler_application(str(app_dir))}, subpaths=True)
    get = lambda path: requests.get(f'http://127.0.0.1:{port}{path}', timeout=10)  # noqa: E731
    response = get('/dirapp/static/style.css')
    assert response.status_code == 200
    assert response.text == '.dirapp { color: red; }'
    for path in ('/dirapp', '/dirapp/a/b'):
        response = get(path)
        assert response.status_code == 200 and 'text/html' in response.headers['Content-Type']


def _assert_bokeh_js_served(port, path):
    root = f'http://127.0.0.1:{port}'
    page = requests.get(f'{root}{path}', timeout=10, allow_redirects=False)
    assert page.status_code == 200 and 'text/html' in page.headers['Content-Type']
    src = re.search(r'src="([^"]*static/js/bokeh\.min\.js[^"]*)"', page.text)
    assert src is not None
    bokeh_js = urljoin(page.url, src.group(1))
    assert bokeh_js.partition('?')[0] == f'{root}/static/js/bokeh.min.js'
    response = requests.get(bokeh_js, timeout=10)
    assert response.status_code == 200 and 'javascript' in response.headers['Content-Type']


@pytest.mark.parametrize('path', ['/asset/abc', '/asset/abc/', '/asset/abc//'])
def test_subpath_app_resolves_resources_against_trailing_slash(path, server_implementation):
    port = serve_and_wait({'/': lambda: 'app'}, subpaths=True)
    _assert_bokeh_js_served(port, path)


def test_tornado_app_resolves_resources_against_trailing_slash():
    port = serve_and_wait({'/app': lambda: 'app'})
    _assert_bokeh_js_served(port, '/app/')


@pytest.mark.parametrize('page', ['/components', '/components/', '/components/x'])
def test_subpath_app_serves_the_components_page_endpoints(page, server_implementation):
    served = []

    def app():
        served.append(dict(state.route_params))
        return 'app'

    port = serve_and_wait({'/': app}, subpaths=True)
    root = f'http://127.0.0.1:{port}'
    url = f'{root}{page.rstrip("/")}'
    response = requests.get(f'{root}{page}', timeout=10)
    assert response.status_code == 200 and 'text/html' in response.headers['Content-Type']
    assert served[0] == {'subpath': page.lstrip('/')}
    assert requests.get(f'{url}/metadata', timeout=10).json() == {'url': '/', 'data': {}}
    autoload = requests.get(
        f'{url}/autoload.js', params={'bokeh-autoload-element': 'x', 'bokeh-absolute-url': url}, timeout=10
    )
    assert autoload.status_code == 200 and 'javascript' in autoload.headers['Content-Type']

    resource = f'{root}/components/panel.tests.test_server/CustomComponent/__css__'
    css = requests.get(f'{resource}/assets/custom.css', timeout=10)
    assert css.status_code == 200 and 'text/css' in css.headers['Content-Type']
    expected = (pathlib.Path(__file__).parent / 'assets' / 'custom.css').read_text(encoding='utf-8')
    assert css.text.replace('\r\n', '\n') == expected
    assert requests.get(f'{resource}/test_server.py', timeout=10).status_code == 403


@pytest.mark.parametrize('page', ['/components', '/components/x'])
def test_subpath_app_connects_the_components_page_websocket(page):
    port = serve_and_wait({'/': lambda: 'app'}, subpaths=True)

    def pull_roots():
        with pull_session(url=f'http://127.0.0.1:{port}{page}') as session:
            return session.document.roots

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        assert executor.submit(pull_roots).result(timeout=30)
    finally:
        executor.shutdown(wait=False)


def test_server_reuse_sessions_with_subpaths(reuse_sessions, server_implementation):
    from panel.tests.util import serve_and_wait
    served = []

    def app():
        served.append(dict(state.route_params))
        return 'app'

    port = serve_and_wait({'app': app}, subpaths=True)
    for path in ('/app', '/app', '/app/r0', '/app/r1', '/app/r1', '/app/r2'):
        assert requests.get(f'http://127.0.0.1:{port}{path}', timeout=10).status_code == 200
    assert list(state._sessions) == [('/app', 'default')]
    assert list(state._session_key_funcs) == ['/app']
    assert served == [{}, {'subpath': 'r0'}, {'subpath': 'r1'}, {'subpath': 'r1'}, {'subpath': 'r2'}]


@pytest.mark.parametrize('headers,root_path,root', [
    ({'X-Forwarded-Prefix': '/proxy'}, None, '/proxy/app'),
    ({}, '/proxy/', '/proxy/app'),
    ({}, None, '/app'),
])
def test_server_sync_path_initial_render_behind_proxy(headers, root_path, root):
    from panel.tests.util import serve_and_wait
    from panel.util import edit_readonly

    class Nav(param.Parameterized):
        project = param.String(default='')

    seen = []

    def app():
        nav = Nav()
        location = state.location
        location.sync_path(nav, '/projects/{project}')
        seen.append((location.root, location.path, location.url('/projects/x'), nav.project))
        return 'app'

    try:
        port = serve_and_wait({'app': app}, subpaths=True, use_xheaders=True, root_path=root_path)
        response = requests.get(f'http://127.0.0.1:{port}/app/projects/alpha', headers=headers, timeout=10)
    finally:
        with edit_readonly(state):
            state.base_url = '/'
    assert response.status_code == 200
    assert seen == [(root, '/projects/alpha', f'{root}/projects/x', 'alpha')]
