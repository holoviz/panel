"""
Tests for authentication on ASGI transports, i.e. Panel's Tornado auth
handlers run headlessly by panel.io.auth.PanelAuthPolicy.
"""
import asyncio
import datetime as dt
import gc
import io
import json
import time
import typing as t
import weakref

from concurrent.futures import ThreadPoolExecutor, wait
from threading import Event
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("httpx")

import requests

from starlette.testclient import TestClient
from tornado.web import create_signed_value, decode_signed_value

from panel.auth import (
    AUTH_PROVIDERS, BasicAuthProvider, CodeChallengeLoginHandler,
    OAuthLoginHandler, OAuthProvider, _decode_expiry, _encode_expiry,
)
from panel.config import config
from panel.io.application import build_applications
from panel.io.asgi import PanelASGI, build_asgi_app
from panel.io.state import state
from panel.pane import Markdown
from panel.tests.util import serve_and_wait, wait_until
from panel.util import base64url_encode

COOKIE_SECRET = 'cookie-secret'
PASSWORD = 'secret-password'

# The config values configure_auth applies, all of which are global and
# therefore have to be restored between tests.
AUTH_CONFIG = (
    '_basic_auth', '_cookie_path', '_cookie_secret', '_oauth_encryption_key',
    '_oauth_expiry', '_oauth_extra_params', '_oauth_guest_endpoints',
    '_oauth_jwt_user', '_oauth_key', '_oauth_optional', '_oauth_provider',
    '_oauth_redirect_uri', '_oauth_refresh_tokens', '_oauth_secret',
)


@pytest.fixture(autouse=True)
def auth_config_cleanup():
    values = {name: getattr(config, name) for name in AUTH_CONFIG}
    try:
        yield
    finally:
        config.param.update(**values)
        state.encryption = None


@pytest.fixture
def auth_apps():
    apps = []

    def create(panel=None, **kwargs):
        kwargs.setdefault('cookie_secret', COOKIE_SECRET)
        asgi = build_asgi_app(panel or {'/app': lambda: Markdown('# Test app')}, **kwargs)
        apps.append(asgi)
        return asgi

    yield create
    for asgi in apps:
        state._server_config.pop(asgi, None)


@pytest.fixture
def basic_auth_client(auth_apps):
    def create(panel=None, **kwargs):
        kwargs.setdefault('basic_auth', PASSWORD)
        return TestClient(auth_apps(panel, **kwargs))
    try:
        yield create
    finally:
        state._active_users.clear()


def login(client, username='user', password=PASSWORD, endpoint='/login', next=None):
    if next is not None:
        # The destination is recorded in a cookie by the login page, which is
        # what the form submission redirects to.
        client.get(f'{endpoint}?next={next}', follow_redirects=False)
    return client.post(
        endpoint, data={'username': username, 'password': password},
        follow_redirects=False
    )


#---------------------------------------------------------------------
# Basic auth
#---------------------------------------------------------------------

def test_no_auth_does_not_serve_login(auth_apps):
    with TestClient(auth_apps()) as client:
        assert client.get('/app').status_code == 200
        assert client.get('/login').status_code == 404


def test_unauthenticated_document_redirects_to_login(basic_auth_client):
    with basic_auth_client() as client:
        r = client.get('/app', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/login?next=%2Fapp'


@pytest.mark.parametrize('enabled, expected', [(False, '/site/app'), (True, '/site/report')])
def test_forwarded_uri_requires_opt_in(basic_auth_client, enabled, expected):
    headers = {'X-Forwarded-Prefix': '/site', 'X-Forwarded-Uri': '/site/report'}
    with basic_auth_client(use_xheaders=True, use_forwarded_uri=enabled) as client:
        response = client.get('/app', headers=headers, follow_redirects=False)
    assert parse_qs(urlparse(response.headers['location']).query)['next'] == [expected]


def test_unauthenticated_endpoints_redirect_to_login(basic_auth_client, tmp_path):
    (tmp_path / 'file.txt').write_text('static content')
    with basic_auth_client(static_dirs={'assets': str(tmp_path)}) as client:
        for path in ('/', '/app/metadata', '/app/autoload.js', '/assets/file.txt'):
            r = client.get(path, follow_redirects=False)
            assert r.status_code == 302, path
            assert r.headers['location'].startswith('/login?next='), path


def test_unauthenticated_document_under_prefix_redirects_below_prefix(basic_auth_client):
    with basic_auth_client(prefix='/prefix') as client:
        r = client.get('/prefix/app', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/prefix/login?next=%2Fprefix%2Fapp'


def test_unauthenticated_document_under_root_path_redirects_below_root_path(auth_apps):
    asgi = auth_apps(basic_auth=PASSWORD)
    with TestClient(asgi, root_path='/mounted') as client:
        r = client.get('/mounted/app', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'] == '/mounted/login?next=%2Fmounted%2Fapp'


def test_basic_auth_login_page(basic_auth_client):
    with basic_auth_client() as client:
        r = client.get('/login?next=%2Fapp')
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('text/html')
    assert 'name="username"' in r.text
    # The login page records where to return to after authenticating
    assert client.cookies['next_url'].strip('"') == '/app'


def test_basic_auth_login_and_logout(basic_auth_client):
    with basic_auth_client() as client:
        r = login(client, next='%2Fapp')
        assert r.status_code == 302
        assert r.headers['location'] == '/app'
        assert 'user' in r.cookies

        assert client.get('/app').status_code == 200

        r = client.get('/logout', follow_redirects=False)
        assert r.status_code == 200
        assert 'user=""' in ''.join(r.headers.get_list('set-cookie'))

        r = client.get('/app', follow_redirects=False)
        assert r.status_code == 302


def test_basic_auth_invalid_credentials(basic_auth_client):
    with basic_auth_client() as client:
        r = login(client, password='wrong')
        assert r.status_code == 302
        assert 'error=Invalid' in r.headers['location']
        assert 'user' not in r.cookies


def set_cookies(response):
    """
    Maps the names of the cookies a response sets to their Set-Cookie header.
    """
    return {
        header.split('=', 1)[0]: header for header in response.headers.get_list('set-cookie')
    }


@pytest.mark.parametrize('scheme', ['http', 'https'])
def test_basic_auth_cookie_attributes(auth_apps, scheme):
    asgi = auth_apps(basic_auth=PASSWORD)
    with TestClient(asgi, base_url=f'{scheme}://testserver') as client:
        r = client.get('/login?next=%2Fapp')
        cookies = set_cookies(r)
        r = login(client)
        assert r.status_code == 302
        cookies.update(set_cookies(r))
        assert client.get('/app').status_code == 200
    for name in ('next_url', 'user', 'id_token'):
        attributes = cookies[name].split('; ')
        assert 'SameSite=Lax' in attributes, name
        assert 'HttpOnly' in attributes, name
        assert ('Secure' in attributes) == (scheme == 'https'), name


def test_basic_auth_cookies_respect_cookie_path(basic_auth_client):
    with basic_auth_client(cookie_path='/app') as client:
        cookies = set_cookies(login(client))
        assert 'Path=/app' in cookies['user'].split('; ')
        assert 'Path=/app' in cookies['is_guest'].split('; ')
        cookies = set_cookies(client.get('/logout', follow_redirects=False))
    for name in ('user', 'id_token', 'access_token', 'refresh_token', 'oauth_expiry'):
        assert 'Path=/app' in cookies[name].split('; '), name


def test_basic_auth_cookies_secure_behind_tls_proxy(auth_apps):
    asgi = auth_apps(basic_auth=PASSWORD, use_xheaders=True)
    with TestClient(asgi) as client:
        r = client.post(
            '/login', data={'username': 'user', 'password': PASSWORD},
            headers={'X-Forwarded-Proto': 'https'}, follow_redirects=False
        )
    assert 'Secure' in set_cookies(r)['user'].split('; ')


def test_autoload_js_from_disallowed_origin_hides_user(basic_auth_client):
    users = []

    def app():
        users.append(getattr(state.curdoc.session_context.request, 'user', None))
        return Markdown('# Test app')

    with basic_auth_client({'/app': app}) as client:
        login(client)
        for headers in ({'Sec-Fetch-Site': 'same-origin'}, {'Origin': 'http://evil.example'}):
            r = client.get(
                '/app/autoload.js', params={'bokeh-autoload-element': 'x'}, headers=headers
            )
            assert r.status_code == 200
    assert users == ['user', None]


OFFSITE_NEXT_URLS = [
    'https://evil.com', '//evil.com', '///evil.com', '////evil.com',
    ' ///evil.com', '/\\evil.com', '/\t//evil.com',
]


@pytest.mark.parametrize('next_url', OFFSITE_NEXT_URLS)
def test_basic_auth_rejects_offsite_next_url(basic_auth_client, next_url):
    with basic_auth_client() as client:
        r = client.get('/login', params={'next': next_url}, follow_redirects=False)
        assert r.status_code == 400
        assert 'next_url' not in client.cookies


@pytest.mark.parametrize('next_url', [url for url in OFFSITE_NEXT_URLS if url.isprintable()])
def test_basic_auth_rejects_offsite_next_url_cookie(basic_auth_client, next_url):
    with basic_auth_client() as client:
        client.cookies.set('next_url', next_url)
        r = client.post(
            '/login', data={'username': 'user', 'password': PASSWORD},
            follow_redirects=False
        )
    assert r.status_code == 400


def test_basic_auth_custom_endpoints(basic_auth_client):
    with basic_auth_client(login_endpoint='/signin', logout_endpoint='/signout') as client:
        r = client.get('/app', follow_redirects=False)
        assert r.headers['location'] == '/signin?next=%2Fapp'
        assert client.get('/signin').status_code == 200
        assert client.get('/login').status_code == 404
        assert login(client, endpoint='/signin').status_code == 302
        assert client.get('/app').status_code == 200
        assert client.get('/signout').status_code == 200


def test_auth_routes_are_handled(auth_apps):
    asgi = auth_apps(basic_auth=PASSWORD, prefix='/prefix')

    def scope(path):
        return {'type': 'http', 'path': path, 'root_path': '', 'method': 'GET'}

    assert asgi.handles(scope('/prefix/login'))
    assert asgi.handles(scope('/prefix/logout'))
    assert not asgi.handles(scope('/login'))


def test_authenticated_user_is_available_on_state(basic_auth_client):
    users = []

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    with basic_auth_client({'/app': app}) as client:
        login(client, username='alice')
        assert client.get('/app').status_code == 200
    assert users == ['alice']


#---------------------------------------------------------------------
# FastAPI
#---------------------------------------------------------------------

def test_fastapi_serves_auth_endpoints():
    fastapi = pytest.importorskip('fastapi')

    from panel.io.fastapi import add_applications

    app = fastapi.FastAPI()

    @app.get('/api')
    def api():
        return {'ok': True}

    panel_app = add_applications(
        {'/app': lambda: Markdown('# Test app')}, app=app,
        basic_auth=PASSWORD, cookie_secret=COOKIE_SECRET
    )
    try:
        with TestClient(app) as client:
            # Routes declared on the FastAPI app are never authenticated
            assert client.get('/api').status_code == 200
            r = client.get('/app', follow_redirects=False)
            assert r.status_code == 302
            assert r.headers['location'] == '/login?next=%2Fapp'
            login(client, next='%2Fapp')
            assert client.get('/app').status_code == 200
    finally:
        state._server_config.pop(panel_app.asgi, None)


#---------------------------------------------------------------------
# Websockets
#---------------------------------------------------------------------

def _token(client, path='/app'):
    """
    Extracts the session token the document page embeds.
    """
    from bokeh.util.token import get_session_id

    r = client.get(path)
    assert r.status_code == 200
    token = r.text.split('"token":')[1].split('"')[1]
    get_session_id(token)
    return token


def test_unauthenticated_websocket_is_rejected(basic_auth_client):
    from starlette.websockets import WebSocketDisconnect

    with basic_auth_client() as client:
        login(client)
        token = _token(client)
        client.cookies.clear()
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]):
                pass
    # A websocket upgrade cannot be redirected to a login page
    assert excinfo.value.code == 1008


def test_authenticated_websocket_connects(basic_auth_client):
    with basic_auth_client() as client:
        login(client)
        token = _token(client)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()


def _login_as(client, username):
    client.cookies.clear()
    login(client, username=username)


def _unsigned_token(session_id, **payload):
    from bokeh.util.token import generate_jwt_token
    return generate_jwt_token(
        session_id, signed=False,
        extra_payload={'headers': {}, 'cookies': {}, 'arguments': {}, **payload}
    )


def _ws_acks(client, token):
    from starlette.websockets import WebSocketDisconnect
    try:
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            return 'ACK' in ws.receive_text()
    except WebSocketDisconnect:
        return False


def test_websocket_rejects_session_of_other_user(basic_auth_client):
    from bokeh.util.token import get_session_id

    with basic_auth_client() as client:
        _login_as(client, 'alice')
        token = _token(client)
        forged = _unsigned_token(get_session_id(token))
        _login_as(client, 'bob')
        assert not _ws_acks(client, forged)
        _login_as(client, 'alice')
        assert _ws_acks(client, token)
        assert _ws_acks(client, forged)


def test_client_chosen_session_id_is_bound_to_creator(basic_auth_client):
    session_id = 'clientChosenSessionId000000000000000000000001'
    with basic_auth_client() as client:
        _login_as(client, 'bob')
        assert _ws_acks(client, _unsigned_token(session_id))
        _login_as(client, 'alice')
        r = client.get('/app', params={'bokeh-session-id': session_id})
        assert r.status_code == 403
        assert not _ws_acks(client, _unsigned_token(session_id))


@pytest.mark.parametrize('mode', [True, 'warm'])
def test_reuse_sessions_with_auth(basic_auth_client, mode):
    try:
        with config.set(reuse_sessions=mode), basic_auth_client() as client:
            for user in ('alice', 'bob'):
                _login_as(client, user)
                assert _ws_acks(client, _token(client))
    finally:
        state._sessions.clear()
        state._session_key_funcs.clear()


def test_guest_session_reconnects(basic_auth_client):
    with basic_auth_client(oauth_optional=True) as client:
        token = _token(client)
        assert _ws_acks(client, token)
        assert _ws_acks(client, token)


def test_reset_releases_auth_provider():
    provider = BasicAuthProvider()
    ref = weakref.ref(provider)
    del provider
    state.reset()
    gc.collect()
    assert ref() is None


def test_reset_clears_auth_sessions(server_implementation):
    internal = state._on_session_created_internal.copy()
    for _ in range(2):
        port = serve_and_wait({'/app': Markdown('Test')}, basic_auth=PASSWORD, cookie_secret=COOKIE_SECRET)
        hooks = [cb for cb in state._on_session_created if isinstance(getattr(cb, '__self__', None), BasicAuthProvider)]
        assert len(hooks) == 1
        with requests.Session() as client:
            client.post(
                f'http://localhost:{port}/login', data={'username': 'alice', 'password': PASSWORD},
                allow_redirects=False, timeout=10
            )
            _token(client, f'http://localhost:{port}/app')
            assert state._active_users['alice']
        state.reset()
        assert state._active_users == {}
        assert state._on_session_created_internal == internal


def test_expired_session_removes_active_user(basic_auth_client):
    with basic_auth_client(check_unused_sessions_milliseconds=100, unused_session_lifetime_milliseconds=500) as client:
        _login_as(client, 'alice')
        token = _token(client)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()
            assert state._active_users['alice']
        wait_until(lambda: not state._active_users)


def test_reconnecting_websocket_counts_session_once(basic_auth_client):
    from bokeh.util.token import get_session_id

    with basic_auth_client() as client:
        _login_as(client, 'alice')
        token = _token(client)
        assert _ws_acks(client, token)
        assert _ws_acks(client, token)
        assert state._active_users == {'alice': {get_session_id(token)}}
    # Shutting down the server destroys the session
    assert state._active_users == {}


def test_rejected_websocket_does_not_count_user(basic_auth_client):
    from bokeh.util.token import get_session_id

    with basic_auth_client() as client:
        _login_as(client, 'alice')
        token = _token(client)
        _login_as(client, 'bob')
        assert not _ws_acks(client, _unsigned_token(get_session_id(token)))
        client.cookies.clear()
        assert not _ws_acks(client, token)
        assert state._active_users == {'alice': {get_session_id(token)}}
    assert state._active_users == {}


def _session_context(session_id, user):
    from types import SimpleNamespace
    cookies = {'user': create_signed_value(COOKIE_SECRET, 'user', user).decode()}
    return SimpleNamespace(id=session_id, request=SimpleNamespace(cookies=cookies, uri='/app'))


def test_user_is_active_until_last_session_is_destroyed():
    provider = BasicAuthProvider.__new__(BasicAuthProvider)
    first, second = _session_context('s1', 'alice'), _session_context('s2', 'alice')
    try:
        with config.set(cookie_secret=COOKIE_SECRET):
            provider._add_user(first)
            provider._add_user(first)
            provider._add_user(second)
            assert provider._remove_user(first) is None
            assert provider._remove_user(first) is None
            assert state._active_users == {'alice': {'s2'}}
            assert provider._remove_user(second) == 'alice'
            assert provider._remove_user(second) is None
        assert state._active_users == {}
    finally:
        state._active_users.clear()


def test_session_without_request_has_no_user():
    session = _session_context('s1', 'alice')
    session.request = None
    assert BasicAuthProvider._session_user(session) is None


def test_removing_last_session_keeps_concurrent_session(monkeypatch):
    provider = BasicAuthProvider.__new__(BasicAuthProvider)
    first, second = _session_context('s1', 'alice'), _session_context('s2', 'alice')

    class Sessions(set):
        def __bool__(self):
            if len(self):
                return True
            # Another loop may add a session between the empty check and deletion.
            self.adding = pool.submit(provider._add_user, second)
            wait([self.adding], timeout=0.1)
            return False

    sessions = Sessions({first.id})
    monkeypatch.setattr(state, '_active_users', {'alice': sessions})
    with config.set(cookie_secret=COOKIE_SECRET), ThreadPoolExecutor(max_workers=1) as pool:
        provider._remove_user(first)
        sessions.adding.result(timeout=5)
    assert state._active_users == {'alice': {'s2'}}


def test_oauth_keeps_overrides_when_user_reconnects_before_cleanup(monkeypatch):
    provider = OAuthProvider.__new__(OAuthProvider)
    first, second = _session_context('s1', 'alice'), _session_context('s2', 'alice')
    remove_user = BasicAuthProvider._remove_user

    def remove_then_reconnect(self, session):
        user = remove_user(self, session)
        self._add_user(second)
        return user

    monkeypatch.setattr(BasicAuthProvider, '_remove_user', remove_then_reconnect)
    monkeypatch.setattr(state, '_active_users', {'alice': {first.id}})
    monkeypatch.setattr(state, '_oauth_user_overrides', {'alice': {'access_token': 'token'}})
    with config.set(cookie_secret=COOKIE_SECRET):
        assert provider._remove_user(first) is None
    assert state._oauth_user_overrides['alice']['access_token'] == 'token'


def _context_app(contexts):
    def app():
        contexts.append({
            'headers': {k.lower(): v for k, v in state.headers.items()},
            'cookies': dict(state.cookies), 'user': state.user,
            'access_token': state.access_token, 'args': dict(state.session_args),
        })
        return Markdown('# Test app')
    return {'/app': app}


@pytest.mark.parametrize('origin, stripped', [
    ('http://testserver', False), ('http://evil.example', True),
])
def test_websocket_session_from_disallowed_origin_has_no_credentials(
    basic_auth_client, origin, stripped
):
    # The rebuilt payload of a client-built token must follow the
    # autoload.js credential rules, also when '*' admits any websocket origin.
    contexts = []
    token = _unsigned_token('websocketCreatedSession0000000000000000000002')
    with basic_auth_client(_context_app(contexts), websocket_origin='*') as client:
        _login_as(client, 'alice')
        client.cookies.set('sid', 'real')
        with client.websocket_connect(
            '/app/ws', subprotocols=['bokeh', token],
            headers={'Origin': origin, 'X-Forwarded-Email': 'alice@example.com'}
        ) as ws:
            assert 'ACK' in ws.receive_text()
    [context] = contexts
    if stripped:
        assert context['cookies'] == {}
        assert 'x-forwarded-email' not in context['headers']
    else:
        assert context['cookies']['sid'] == 'real'
        assert context['headers']['x-forwarded-email'] == 'alice@example.com'


def test_websocket_session_takes_context_from_request(basic_auth_client):
    contexts = []
    token = _unsigned_token(
        'websocketCreatedSession0000000000000000000001',
        headers={'X-Forwarded-Email': 'ceo@example.com'}, cookies={'sid': 'forged'}
    )
    with basic_auth_client(_context_app(contexts)) as client:
        _login_as(client, 'alice')
        client.cookies.set('sid', 'real')
        with client.websocket_connect(
            '/app/ws', subprotocols=['bokeh', token],
            headers={'X-Forwarded-Email': 'alice@example.com'}
        ) as ws:
            assert 'ACK' in ws.receive_text()
    [context] = contexts
    assert context['headers']['x-forwarded-email'] == 'alice@example.com'
    assert context['cookies']['sid'] == 'real'
    assert context['user'] == 'alice'


@pytest.mark.parametrize('cookie_path', ['/', '/app'])
def test_websocket_creates_session_of_other_process(auth_apps, cookie_path):
    # Two applications sharing a cookie secret stand in for two processes,
    # the page request reaches one and the websocket the other.
    contexts = []
    page_app = auth_apps(_context_app([]), basic_auth=PASSWORD, cookie_path=cookie_path)
    ws_app = auth_apps(_context_app(contexts), basic_auth=PASSWORD, cookie_path=cookie_path)
    with TestClient(page_app) as page, TestClient(ws_app) as client:
        login(page, username='alice')
        token = _token(page, '/app?foo=bar')
        for cookie in page.cookies.jar:
            client.cookies.set(cookie.name, cookie.value, path=cookie.path)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()
    [context] = contexts
    assert context['user'] == 'alice'
    assert context['args']['foo'] == [b'bar']


#---------------------------------------------------------------------
# Cookie interoperability
#---------------------------------------------------------------------

def test_asgi_cookie_is_a_tornado_signed_value(basic_auth_client):
    with basic_auth_client() as client:
        login(client, username='alice')
        cookie = client.cookies['user']
    user = decode_signed_value(COOKIE_SECRET, 'user', cookie.strip('"'))
    assert user == b'alice'


def test_asgi_accepts_tornado_signed_cookie(basic_auth_client):
    cookie = create_signed_value(COOKIE_SECRET, 'user', 'alice').decode()
    with basic_auth_client() as client:
        client.cookies.set('user', cookie)
        assert client.get('/app').status_code == 200


def test_tornado_and_asgi_sessions_interoperate(basic_auth_client, port):
    """
    A user authenticated against the Tornado server must be accepted by an
    ASGI server sharing the cookie secret, and vice versa.
    """
    serve_and_wait(
        {'/app': Markdown('# Test app')}, port=port, basic_auth=PASSWORD,
        cookie_secret=COOKIE_SECRET
    )
    tornado_session = requests.Session()
    r = tornado_session.post(
        f'http://localhost:{port}/login',
        data={'username': 'alice', 'password': PASSWORD}
    )
    assert r.status_code == 200
    assert 'user' in tornado_session.cookies

    with basic_auth_client() as client:
        client.cookies.set('user', tornado_session.cookies['user'])
        assert client.get('/app').status_code == 200
        client.cookies.clear()
        login(client, username='alice')
        asgi_cookie = client.cookies['user']

    r = requests.get(
        f'http://localhost:{port}/app', cookies={'user': asgi_cookie},
        allow_redirects=False
    )
    assert r.status_code == 200


#---------------------------------------------------------------------
# Guest access
#---------------------------------------------------------------------

def test_guest_endpoints_allow_unauthenticated_access(basic_auth_client):
    users = []

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    apps = {'/app': app, '/private': lambda: Markdown('# Private')}
    with basic_auth_client(apps, oauth_guest_endpoints=['/app']) as client:
        r = client.get('/app')
        assert r.status_code == 200
        guest = client.cookies['is_guest'].strip('"')
        assert decode_signed_value(COOKIE_SECRET, 'is_guest', guest) == b'1'
        assert client.get('/private', follow_redirects=False).status_code == 302
    assert users == ['guest']


def test_unsigned_guest_cookie_is_replaced_on_guest_endpoint(basic_auth_client):
    users = []

    def app():
        users.append((state.user, decode_signed_value(COOKIE_SECRET, 'is_guest', state.cookies['is_guest'])))
        return Markdown('# Test app')

    with basic_auth_client({'/app': app}, oauth_guest_endpoints=['/app']) as client:
        client.cookies.set('is_guest', '1')
        assert client.get('/app').status_code == 200
    assert users == [('guest', b'1')]


@pytest.mark.parametrize('cookie_path', ['/', '/app'])
def test_guest_then_login_is_user(basic_auth_client, cookie_path):
    users = []

    def app():
        users.append((state.user, state.user_info))
        return Markdown('# Test app')

    with basic_auth_client({'/app': app}, oauth_optional=True, cookie_path=cookie_path) as client:
        assert client.get('/app').status_code == 200
        login(client, username='alice')
        assert client.get('/app').status_code == 200
    assert users == [
        ('guest', {'user': 'guest', 'username': 'guest'}),
        ('alice', {'user': 'alice'}),
    ]


@pytest.mark.parametrize('signed', [False, True])
def test_guest_cookie_does_not_override_authenticated_user(basic_auth_client, signed):
    authorized, users = [], []

    def authorize(user_info):
        authorized.append(user_info)
        return user_info['user'] != 'mallory'

    def app():
        users.append((state.user, state.user_info))
        return Markdown('# Test app')

    guest = create_signed_value(COOKIE_SECRET, 'is_guest', '1').decode() if signed else '1'
    with config.set(authorize_callback=authorize):
        with basic_auth_client({'/app': app}, oauth_optional=True) as client:
            login(client, username='mallory')
            client.cookies.set('is_guest', guest)
            assert client.get('/app').status_code == 403

            client.cookies.clear()
            login(client, username='alice')
            client.cookies.set('is_guest', guest)
            token = _token(client)
            with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
                assert 'ACK' in ws.receive_text()
    assert users == [('alice', {'user': 'alice'})]
    assert {info['user'] for info in authorized} == {'mallory', 'alice'}
    assert authorized[0] == {'user': 'mallory'}


def _user_cookies(user, age_days=0):
    clock = lambda: time.time() - age_days * 86400
    id_token = base64url_encode(json.dumps({'user': user}))
    return {
        'user': create_signed_value(COOKIE_SECRET, 'user', user, clock=clock).decode(),
        'id_token': create_signed_value(COOKIE_SECRET, 'id_token', id_token, clock=clock).decode(),
    }


def test_expired_user_on_guest_endpoint_is_guest(basic_auth_client):
    authorized, users = [], []

    def authorize(user_info):
        authorized.append(user_info)
        return True

    def app():
        users.append((state.user, state.user_info))
        return Markdown('# Test app')

    with config.set(authorize_callback=authorize):
        with basic_auth_client({'/app': app}, oauth_optional=True) as client:
            for name, value in _user_cookies('alice', age_days=2).items():
                client.cookies.set(name, value)
            assert client.get('/app').status_code == 200
    guest = {'user': 'guest', 'username': 'guest'}
    assert users == [('guest', guest)]
    assert authorized == [guest]


@pytest.mark.parametrize('sign_sessions', [False, True])
def test_guest_token_replayed_on_other_app_is_not_guest(basic_auth_client, sign_sessions):
    users = []

    def app(name):
        def create():
            users.append((name, state.user))
            return Markdown(name)
        return create

    apps = {'/public': app('public'), '/private': app('private')}
    extra = {'sign_sessions': True, 'secret_key': 'x' * 32} if sign_sessions else {}
    with basic_auth_client(apps, oauth_guest_endpoints=['/public'], **extra) as client:
        token = _token(client, '/public')
        client.cookies.clear()
        for name, value in _user_cookies('mallory').items():
            client.cookies.set(name, value)
        with client.websocket_connect('/private/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()
    assert users[0] == ('public', 'guest')
    assert users[1][0] == 'private' and users[1][1] != 'guest'


def test_directly_constructed_provider_guest_endpoints(auth_apps):
    users = []

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    config.cookie_secret = COOKIE_SECRET
    provider = BasicAuthProvider(guest_endpoints=['/app'])
    asgi = PanelASGI(
        build_applications({'/app': app}), auth_provider=provider,
        server_config={'basic_auth': PASSWORD}
    )
    try:
        with TestClient(asgi) as client:
            assert client.get('/app').status_code == 200
    finally:
        state._server_config.pop(asgi, None)
    assert users == ['guest']


def test_guest_endpoint_matches_query_string(basic_auth_client):
    apps = {'/app': lambda: Markdown('# Test app')}
    with basic_auth_client(apps, oauth_guest_endpoints=['/app']) as client:
        assert client.get('/app?foo=1').status_code == 200


def test_guest_endpoint_matches_static_sub_path(basic_auth_client, tmp_path):
    (tmp_path / 'logo.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    apps = {'/app': lambda: Markdown('# Test app')}
    with basic_auth_client(
        apps, oauth_guest_endpoints=['/assets/*'], static_dirs={'assets': str(tmp_path)}
    ) as client:
        r = client.get('/assets/logo.png')
        assert r.status_code == 200
        assert r.content.startswith(b'\x89PNG')


def test_guest_endpoint_requires_segment_boundary(basic_auth_client):
    apps = {'/app': lambda: Markdown('# Test app'), '/app-private': lambda: Markdown('# Private')}
    with basic_auth_client(apps, oauth_guest_endpoints=['/app/*']) as client:
        assert client.get('/app-private', follow_redirects=False).status_code == 302


def test_guest_endpoint_plain_entry_covers_no_sub_path(basic_auth_client, tmp_path):
    (tmp_path / 'logo.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    apps = {'/app': lambda: Markdown('# Test app')}
    with basic_auth_client(
        apps, oauth_guest_endpoints=['/assets'], static_dirs={'assets': str(tmp_path)}
    ) as client:
        assert client.get('/assets/logo.png', follow_redirects=False).status_code == 302


def test_guest_endpoint_root_allows_websocket_only():
    provider = BasicAuthProvider(guest_endpoints=['/'])
    assert provider._allow_guest('/')
    assert provider._allow_guest('/ws')
    assert provider._allow_guest('/?foo=1')
    assert not provider._allow_guest('/app')
    assert not provider._allow_guest('//app')


def test_guest_endpoint_sub_path_opt_in():
    provider = BasicAuthProvider(guest_endpoints=['/assets/*'])
    assert provider._allow_guest('/assets')
    assert provider._allow_guest('/assets/logo.png')
    assert provider._allow_guest('/assets?version=1')
    assert not provider._allow_guest('/assets-private')
    assert not provider._allow_guest('/')


def test_guest_endpoint_trailing_slash_is_exact():
    provider = BasicAuthProvider(guest_endpoints=['/assets/'])
    assert provider._allow_guest('/assets')
    assert provider._allow_guest('/assets/ws')
    assert not provider._allow_guest('/assets/logo.png')


def test_guest_endpoint_plain_entry_is_exact():
    provider = BasicAuthProvider(guest_endpoints=['/assets'])
    assert provider._allow_guest('/assets')
    assert provider._allow_guest('/assets/ws')
    assert not provider._allow_guest('/assets/logo.png')
    assert not provider._allow_guest('/assets-private')


def test_oauth_optional_allows_unauthenticated_access(basic_auth_client):
    with basic_auth_client(oauth_optional=True) as client:
        assert client.get('/app').status_code == 200


#---------------------------------------------------------------------
# OAuth
#---------------------------------------------------------------------

OAUTH_USER = 'alice@example.com'


class StubLoginHandler(OAuthLoginHandler):
    """
    Stands in for a real OAuth provider, replacing only the token endpoint
    request so that the authorization redirect, the state and PKCE cookies
    and the callback handling are all exercised as they are in production.
    """

    _OAUTH_AUTHORIZE_URL = 'https://auth.example.com/authorize'
    _OAUTH_ACCESS_TOKEN_URL = 'https://auth.example.com/token'
    _OAUTH_LOGOUT_URL = ''
    _USER_KEY = 'email'

    async def _fetch_access_token(
        self, client_id, redirect_uri=None, client_secret=None, code=None,
        refresh_token=None, username=None, password=None, user=None
    ):
        if refresh_token:
            return user, 'refreshed-access-token', 'refreshed-refresh-token', 3600
        user = OAuthLoginHandler.set_auth_cookies(
            self, {'email': OAUTH_USER}, 'access-token', 'refresh-token', 3600
        )
        return user, 'access-token', 'refresh-token', 3600


@pytest.fixture
def oauth_client(auth_apps):
    AUTH_PROVIDERS['stub'] = StubLoginHandler
    provider_param = config.param.objects(False)['_oauth_provider']
    provider_param.objects = list(AUTH_PROVIDERS)

    def create(panel=None, **kwargs):
        kwargs.setdefault('oauth_provider', 'stub')
        kwargs.setdefault('oauth_key', 'client-id')
        kwargs.setdefault('oauth_secret', 'client-secret')
        return TestClient(auth_apps(panel, **kwargs))

    try:
        yield create
    finally:
        del AUTH_PROVIDERS['stub']
        provider_param.objects = list(AUTH_PROVIDERS)
        state._oauth_user_overrides.clear()
        state._active_users.clear()
        state._scheduled.clear()


@pytest.fixture
def refreshes(monkeypatch):
    """
    Records the refresh token exchanges the stub provider performs, so that
    a redundant refresh is distinguishable from a reused one.
    """
    calls = []
    original = StubLoginHandler._fetch_access_token

    async def counting(self, *args, **kwargs):
        if kwargs.get('refresh_token'):
            calls.append(kwargs['refresh_token'])
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(StubLoginHandler, '_fetch_access_token', counting)
    return calls


def _cookie_access_token(cookies):
    signed = cookies['access_token'].strip('"')
    return state._decrypt_cookie(decode_signed_value(COOKIE_SECRET, 'access_token', signed))


def set_expiry_cookie(client, value):
    # Setting the cookie alongside the one issued at login would send both,
    # and which one the server reads depends on the client's cookie order.
    client.cookies.delete('oauth_expiry')
    client.cookies.set(
        'oauth_expiry', create_signed_value(COOKIE_SECRET, 'oauth_expiry', value).decode()
    )


def expire_access_token(client):
    expired = dt.datetime.now(dt.timezone.utc).timestamp() - 10
    set_expiry_cookie(client, _encode_expiry(expired, _cookie_access_token(client.cookies)))


def cookie_expiry(response):
    signed = response.cookies['oauth_expiry'].strip('"')
    value = decode_signed_value(COOKIE_SECRET, 'oauth_expiry', signed)
    return _decode_expiry(value, _cookie_access_token(response.cookies))


def oauth_login(client, next='%2Fapp'):
    """
    Runs the authorization code flow against the stub provider and returns
    the response to the callback request.
    """
    r = client.get(f'/login?next={next}', follow_redirects=False)
    assert r.status_code == 302
    location = urlparse(r.headers['location'])
    assert f'{location.scheme}://{location.netloc}{location.path}' == (
        StubLoginHandler._OAUTH_AUTHORIZE_URL
    )
    params = parse_qs(location.query)
    assert params['client_id'] == ['client-id']
    return client.get(
        f'/login?code=authorization-code&state={params["state"][0]}',
        follow_redirects=False
    )


def test_oauth_provider_is_configured(oauth_client):
    with oauth_client() as client:
        assert isinstance(client.app._auth_policy.provider, OAuthProvider)
        assert config.oauth_provider == 'stub'
        assert client.get('/app', follow_redirects=False).headers['location'] == (
            '/login?next=%2Fapp'
        )


def test_oauth_code_flow(oauth_client):
    users = []

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    with oauth_client({'/app': app}) as client:
        r = oauth_login(client)
        assert r.status_code == 302
        assert r.headers['location'] == '/app'
        assert 'user' in r.cookies
        assert 'access_token' in r.cookies
        assert client.get('/app').status_code == 200
    assert users == [OAUTH_USER]
    assert decode_signed_value(
        COOKIE_SECRET, 'user', client.cookies['user'].strip('"')
    ) == OAUTH_USER.encode()


@pytest.mark.parametrize('scheme', ['http', 'https'])
def test_oauth_cookie_attributes(oauth_client, auth_apps, scheme):
    # The oauth_client fixture registers the stub provider
    asgi = auth_apps(
        oauth_provider='stub', oauth_key='client-id', oauth_secret='client-secret'
    )
    with TestClient(asgi, base_url=f'{scheme}://testserver') as client:
        r = client.get('/login?next=%2Fapp', follow_redirects=False)
        cookies = set_cookies(r)
        r = oauth_login(client)
        assert r.status_code == 302
        assert r.headers['location'] == '/app'
        # The callback clears the state cookie the login redirect set
        cookies.update({k: v for k, v in set_cookies(r).items() if k != 'panel-oauth-state'})
        assert client.get('/app').status_code == 200
    assert 'Path=/' in cookies['panel-oauth-state'].split('; ')
    for name in (
        'panel-oauth-state', 'user', 'id_token', 'access_token', 'refresh_token', 'oauth_expiry'
    ):
        attributes = cookies[name].split('; ')
        assert 'SameSite=Lax' in attributes, name
        assert 'HttpOnly' in attributes, name
        assert ('Secure' in attributes) == (scheme == 'https'), name


class StubCodeChallengeLoginHandler(CodeChallengeLoginHandler):

    _OAUTH_AUTHORIZE_URL = 'https://auth.example.com/authorize'
    _USER_KEY = 'email'

    code_verifiers: t.ClassVar[list[str]] = []

    async def get_authenticated_user(self, redirect_uri, client_id, state, code=None):
        self.code_verifiers.append(self.get_code_cookie())
        return OAuthLoginHandler.set_auth_cookies(self, {'email': OAUTH_USER}, 'access-token')


@pytest.mark.parametrize('handler', [StubLoginHandler, StubCodeChallengeLoginHandler])
def test_oauth_callback_validates_state_destination(oauth_client, monkeypatch, handler):
    monkeypatch.setitem(AUTH_PROVIDERS, 'stub', handler)
    monkeypatch.setattr('panel.auth._deserialize_state', lambda state: {'next_url': '//example.org'})
    with oauth_client(use_xheaders=True, use_forwarded_uri=True) as client:
        client.headers['X-Forwarded-Uri'] = '/login'
        response = oauth_login(client)
    assert response.status_code == 400
    assert 'location' not in response.headers


def test_code_challenge_flow_with_cookie_path(auth_apps):
    AUTH_PROVIDERS['stub_pkce'] = StubCodeChallengeLoginHandler
    provider_param = config.param.objects(False)['_oauth_provider']
    provider_param.objects = list(AUTH_PROVIDERS)
    StubCodeChallengeLoginHandler.code_verifiers.clear()
    try:
        asgi = auth_apps(oauth_provider='stub_pkce', oauth_key='client-id', cookie_path='/app')
        with TestClient(asgi) as client:
            r = client.get('/login?next=%2Fapp', follow_redirects=False)
            assert 'Path=/' in set_cookies(r)['panel-oauth-code'].split('; ')
            params = parse_qs(urlparse(r.headers['location']).query)
            r = client.get(
                f'/login?code=authorization-code&state={params["state"][0]}',
                follow_redirects=False
            )
            assert r.status_code == 302
            assert client.get('/app').status_code == 200
    finally:
        del AUTH_PROVIDERS['stub_pkce']
        provider_param.objects = list(AUTH_PROVIDERS)
    assert len(StubCodeChallengeLoginHandler.code_verifiers) == 1
    assert StubCodeChallengeLoginHandler.code_verifiers[0]


def test_oauth_refreshes_expired_access_token(oauth_client):
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        expire_access_token(client)
        assert client.get('/app').status_code == 200
        access_token = client.cookies['access_token']
    assert decode_signed_value(
        COOKIE_SECRET, 'access_token', access_token.strip('"')
    ) == b'refreshed-access-token'


def _stub_tokens(monkeypatch, access='access-token', refresh='refresh-token', expires_in=3600, refreshed=None):
    """
    Makes the stub provider issue the given tokens at login and on refresh,
    returning the refresh tokens it is asked to exchange.
    """
    calls = []

    async def fetch(self, *args, refresh_token=None, user=None, **kwargs):
        if refresh_token:
            calls.append(refresh_token)
            return user, refreshed or f'refreshed-{access}', refresh, expires_in
        user = OAuthLoginHandler.set_auth_cookies(
            self, {'email': OAUTH_USER}, access, refresh, expires_in
        )
        return user, access, refresh, expires_in

    monkeypatch.setattr(StubLoginHandler, '_fetch_access_token', fetch)
    return calls


def _jwt(payload):
    header = base64url_encode(json.dumps({'alg': 'none'}))
    return f'{header}.{base64url_encode(json.dumps(payload))}.'


@pytest.mark.parametrize('expiry_cookie', [
    None, 'garbage', '123:é', 'legacy-timestamp', 'other-token',
], ids=['missing', 'malformed', 'invalid-digest', 'unbound', 'other-token'])
def test_oauth_unknown_expiry_refreshes_opaque_access_token(oauth_client, refreshes, expiry_cookie):
    """
    An opaque access token carries no expiry of its own, so a missing or
    unverifiable oauth_expiry cookie must not extend the login.
    """
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        state._oauth_user_overrides.clear()
        if expiry_cookie is None:
            client.cookies.delete('oauth_expiry')
        elif expiry_cookie == 'legacy-timestamp':
            later = dt.datetime.now(dt.timezone.utc).timestamp() + 7 * 86400
            set_expiry_cookie(client, str(int(later)))
        elif expiry_cookie == 'other-token':
            later = dt.datetime.now(dt.timezone.utc).timestamp() + 7 * 86400
            set_expiry_cookie(client, _encode_expiry(later, 'another-access-token'))
        else:
            set_expiry_cookie(client, expiry_cookie)
        r = client.get('/app')
        assert r.status_code == 200
        assert refreshes == ['refresh-token']
        assert _cookie_access_token(r.cookies) == 'refreshed-access-token'
        assert cookie_expiry(r) is not None


def test_oauth_encrypted_token_expiry_requires_cookie_secret(oauth_client):
    from cryptography.fernet import Fernet

    with oauth_client(oauth_refresh_tokens=True, oauth_encryption_key=Fernet.generate_key()) as client:
        response = oauth_login(client)
        assert cookie_expiry(response) is not None
        signed = response.cookies['oauth_expiry'].strip('"')
        value = decode_signed_value(COOKIE_SECRET, 'oauth_expiry', signed)
        with config.set(cookie_secret='different-secret'):
            assert _decode_expiry(value, 'access-token') is None


@pytest.mark.parametrize('refresh', [None, 'refresh-token'])
def test_oauth_valid_token_does_not_renew_cookies(oauth_client, monkeypatch, refresh):
    _stub_tokens(monkeypatch, refresh=refresh)
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        response = client.get('/app', follow_redirects=False)
        assert response.status_code == 200
        assert {'access_token', 'refresh_token', 'oauth_expiry'}.isdisjoint(set_cookies(response))


def test_oauth_missing_expiry_without_refresh_token_reauthenticates(oauth_client, monkeypatch):
    _stub_tokens(monkeypatch, refresh=None)
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        assert client.get('/app').status_code == 200
        client.cookies.delete('oauth_expiry')
        r = client.get('/app', follow_redirects=False)
    assert r.status_code == 302
    assert r.headers['location'].startswith('/login')


def test_oauth_login_without_expires_in_lasts_oauth_expiry(oauth_client, monkeypatch):
    refreshes = _stub_tokens(monkeypatch, expires_in=None)
    config.oauth_expiry = 2
    with oauth_client(oauth_refresh_tokens=True) as client:
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        assert cookie_expiry(oauth_login(client)) == pytest.approx(now + 2 * 86400, abs=5)
        assert client.get('/app').status_code == 200
        assert client.get('/app').status_code == 200
    assert refreshes == []


def test_oauth_refresh_without_expires_in_records_expiry(oauth_client, monkeypatch):
    _stub_tokens(monkeypatch, expires_in=None)
    config.oauth_expiry = 2
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        expire_access_token(client)
        r = client.get('/app')
        assert r.status_code == 200
        deadline = state._oauth_user_overrides[OAUTH_USER]['expiry']
        assert deadline == pytest.approx(now + 2 * 86400, abs=5)
        assert cookie_expiry(r) == int(deadline)


@pytest.mark.parametrize('expired', [False, True])
def test_oauth_jwt_access_token_expiry_ignores_cookie(oauth_client, monkeypatch, expired):
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    exp = now - 10 if expired else now + 3600
    refreshes = _stub_tokens(
        monkeypatch, access=_jwt({'email': OAUTH_USER, 'exp': exp}),
        refreshed=_jwt({'email': OAUTH_USER, 'exp': now + 3600}),
    )
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        state._oauth_user_overrides.clear()
        client.cookies.delete('oauth_expiry')
        assert client.get('/app').status_code == 200
    assert refreshes == (['refresh-token'] if expired else [])


@pytest.mark.parametrize('expired', [False, True])
def test_oauth_jwt_access_token_without_refresh_token(oauth_client, monkeypatch, expired):
    """
    A valid JWT access token is accepted without a refresh token, while
    an expired one sends the user back to login.
    """
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    exp = now - 10 if expired else now + 3600
    _stub_tokens(monkeypatch, access=_jwt({'email': OAUTH_USER, 'exp': exp}), refresh=None)
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        r = client.get('/app', follow_redirects=False)
    if expired:
        assert r.status_code == 302
        assert r.headers['location'].startswith('/login')
    else:
        assert r.status_code == 200


class _Clock(dt.datetime):
    """
    Replaces datetime in panel.auth so tests control the time Panel sees.
    """

    ts = 0.0

    @classmethod
    def now(cls, tz=None):
        return dt.datetime.fromtimestamp(cls.ts, tz)


@pytest.fixture
def clock(monkeypatch):
    import panel.auth
    _Clock.ts = dt.datetime.now(dt.timezone.utc).timestamp()
    monkeypatch.setattr(panel.auth, 'dt', Mock(
        datetime=_Clock, timezone=dt.timezone, timedelta=dt.timedelta
    ))
    return _Clock


@pytest.fixture
def token_endpoint(monkeypatch):
    """
    Serves token endpoint responses over the provider's HTTP client, so the
    real _fetch_access_token parses them. Each response is a dict merged
    into a default login or refresh body; a value of None omits the key.
    The refresh tokens exchanged are recorded in ``refreshes``.
    """
    from tornado.httpclient import HTTPResponse

    endpoint = Mock(refreshes=[], refresh_responses=[], login={}, on_refresh=None)

    class Client:
        async def fetch(self, request, **kwargs):
            params = parse_qs(request.body.decode())
            if 'refresh_token' in params:
                endpoint.refreshes.append(params['refresh_token'][0])
                if endpoint.on_refresh:
                    endpoint.on_refresh()
                n = len(endpoint.refreshes)
                body = {'access_token': f'access-token-{n}', 'expires_in': 3600}
                body.update(endpoint.refresh_responses.pop(0))
            else:
                body = {
                    'access_token': 'access-token', 'refresh_token': 'refresh-token',
                    'expires_in': 3600, 'id_token': _jwt({'email': OAUTH_USER}),
                }
                body.update(endpoint.login)
            body = {k: v for k, v in body.items() if v is not None}
            return HTTPResponse(request, 200, buffer=io.BytesIO(json.dumps(body).encode()))

    monkeypatch.setattr(StubLoginHandler, '_fetch_access_token', OAuthLoginHandler._fetch_access_token)
    monkeypatch.setattr(StubLoginHandler, 'get_auth_http_client', lambda self: Client())
    return endpoint


@pytest.mark.parametrize('expires_in, lifetime', [
    (None, 2 * 86400), ('0', 0), (0, 0), ('60', 60), (60, 60),
], ids=['omitted', 'zero-str', 'zero', 'sixty-str', 'sixty'])
def test_oauth_login_records_provider_lifetime(oauth_client, token_endpoint, clock, expires_in, lifetime):
    config.oauth_expiry = 2
    token_endpoint.login = {'expires_in': expires_in}
    with oauth_client(oauth_refresh_tokens=True) as client:
        r = oauth_login(client)
    assert cookie_expiry(r) == int(clock.ts + lifetime)


@pytest.mark.parametrize('token_data', [
    {'expires_in': 'invalid'}, {'expires_in': -1}, {'expires_in': 0}, {'expires_in': '0'},
    {'access_token': _jwt({'exp': 'Infinity'})}, {'access_token': _jwt({'exp': 'NaN'})},
], ids=['invalid', 'negative', 'zero', 'zero-str', 'jwt-infinite', 'jwt-nan'])
def test_oauth_login_rejects_expired_token_without_refresh(oauth_client, token_endpoint, token_data):
    """Redirecting to the app with an unusable token would restart login indefinitely."""
    token_endpoint.login = {'refresh_token': None, **token_data}
    with oauth_client(oauth_refresh_tokens=True) as client:
        response = oauth_login(client)
        assert response.status_code == 401
        assert 'access_token' not in client.cookies
        assert 'user' not in client.cookies


def test_oauth_websocket_accepts_long_provider_lifetime(oauth_client, token_endpoint):
    token_endpoint.login = {'expires_in': 10**20}
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        token = _token(client)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()
        assert not token_endpoint.refreshes


@pytest.mark.parametrize('expires_in, lifetime', [
    (None, 2 * 86400), ('0', None), (0, None), ('60', 60),
], ids=['omitted', 'zero-str', 'zero', 'sixty-str'])
def test_oauth_refresh_records_provider_lifetime(oauth_client, token_endpoint, clock, expires_in, lifetime):
    """
    An explicit zero lifetime is already expired, so the refreshed token is
    rejected rather than cached, while an omitted one lasts oauth_expiry days.
    """
    config.oauth_expiry = 2
    token_endpoint.refresh_responses = [{'expires_in': expires_in}]
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        clock.ts += 3601
        r = client.get('/app', follow_redirects=False)
        assert token_endpoint.refreshes == ['refresh-token']
        if lifetime is None:
            assert r.status_code == 302
            assert r.headers['location'].startswith('/login')
            assert OAUTH_USER not in state._oauth_user_overrides
        else:
            assert r.status_code == 200
            assert state._oauth_user_overrides[OAUTH_USER]['expiry'] == clock.ts + lifetime
            assert cookie_expiry(r) == int(clock.ts + lifetime)


def test_oauth_refresh_cookie_keeps_stored_deadline(oauth_client, token_endpoint, clock):
    """
    A slow token exchange must not push the cookie's deadline past the one
    cached for the refreshed token.
    """
    def slow_exchange():
        clock.ts += 3

    token_endpoint.on_refresh = slow_exchange
    token_endpoint.refresh_responses = [{}]
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        clock.ts += 3601
        r = client.get('/app')
        assert r.status_code == 200
        deadline = state._oauth_user_overrides[OAUTH_USER]['expiry']
    assert deadline == clock.ts + 3600
    assert cookie_expiry(r) == int(deadline)


@pytest.mark.parametrize('rotate', [False, True])
def test_oauth_consecutive_refreshes(oauth_client, token_endpoint, clock, rotate):
    """
    Providers that don't rotate refresh tokens omit one from the refresh
    response, so the original must be kept for the next exchange.
    """
    token_endpoint.refresh_responses = [
        {'refresh_token': 'refresh-token-1' if rotate else None},
        {'refresh_token': 'refresh-token-2' if rotate else None},
    ]
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        for _ in range(2):
            clock.ts += 3601
            assert client.get('/app').status_code == 200
        user_state = state._oauth_user_overrides[OAUTH_USER]
    expected = ['refresh-token', 'refresh-token-1'] if rotate else ['refresh-token'] * 2
    assert token_endpoint.refreshes == expected
    assert user_state['refresh_token'] == ('refresh-token-2' if rotate else 'refresh-token')


def test_oauth_state_mismatch_is_rejected(oauth_client):
    with oauth_client() as client:
        client.get('/login', follow_redirects=False)
        r = client.get('/login?code=code&state=tampered', follow_redirects=False)
    assert r.status_code == 401
    assert 'user' not in r.cookies


@pytest.mark.parametrize('next_url', OFFSITE_NEXT_URLS)
def test_oauth_rejects_offsite_next_url(oauth_client, next_url):
    with oauth_client() as client:
        r = client.get('/login', params={'next': next_url}, follow_redirects=False)
    assert r.status_code == 400


def test_oauth_error_is_reported(oauth_client):
    with oauth_client() as client:
        r = client.get(
            '/login?error=access_denied&error_description=Nope',
            follow_redirects=False
        )
    assert r.status_code == 401
    assert 'Nope' in r.text


def test_oauth_refreshes_expired_access_token_on_websocket(oauth_client, refreshes):
    """
    A websocket upgrade cannot be redirected to a login page, so an expired
    access token has to be refreshed while authenticating the connection.
    """
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        token = _token(client)
        expire_access_token(client)
        # Ensure the connection has to refresh rather than pick up the
        # tokens the document request already refreshed
        state._oauth_user_overrides.clear()

        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()

        assert refreshes == ['refresh-token']
        assert state._oauth_user_overrides[OAUTH_USER]['access_token'] == (
            'refreshed-access-token'
        )


def test_oauth_uses_matching_tokens_during_concurrent_refresh(oauth_client, monkeypatch):
    def start_refresh(token):
        state._oauth_user_overrides[OAUTH_USER] = {}
        return {'exp': time.time() + 3600}

    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        state._oauth_user_overrides[OAUTH_USER] = {
            'access_token': 'new-access', 'refresh_token': 'new-refresh', 'expiry': None,
        }
        monkeypatch.setattr('panel.auth.decode_token', start_refresh)
        response = client.get('/app', follow_redirects=False)
        assert response.status_code == 200
        assert decode_signed_value(
            COOKIE_SECRET, 'refresh_token', response.cookies['refresh_token'].strip('"')
        ) == b'new-refresh'


def test_oauth_failed_refresh_does_not_block_later_requests(oauth_client, monkeypatch):
    from tornado.web import HTTPError

    original = StubLoginHandler._fetch_access_token

    async def failing(self, *args, **kwargs):
        if kwargs.get('refresh_token'):
            raise HTTPError(400, 'invalid_grant')
        return await original(self, *args, **kwargs)

    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        expire_access_token(client)
        state._oauth_user_overrides.clear()
        monkeypatch.setattr(StubLoginHandler, '_fetch_access_token', failing)
        r = client.get('/app', follow_redirects=False)
        assert r.status_code == 302
        # An unfilled placeholder would make every later request for the
        # user wait for a refresh that is no longer running.
        assert OAUTH_USER not in state._oauth_user_overrides


async def test_oauth_concurrent_refresh_during_cleanup(monkeypatch):
    """A reconnect and a second request must share one refresh even as the last session closes."""
    provider = OAuthProvider.__new__(OAuthProvider)
    started, release = Event(), Event()
    calls = []

    async def fetch(**kwargs):
        calls.append(kwargs['refresh_token'])
        started.set()
        assert release.wait(5)
        return OAUTH_USER, 'access', 'rotated', 3600

    def refresh():
        return asyncio.run(provider._refresh_access_token(OAUTH_USER, 'refresh', None, None))

    class Overrides(dict):
        def pop(self, *args):
            # Start the reconnect between cleanup's check and deletion.
            self.reconnect = pool.submit(refresh)
            started.wait(0.1)
            return super().pop(*args)

        __delitem__ = pop

    session = _session_context('s1', OAUTH_USER)
    overrides = Overrides({OAUTH_USER: {'refresh_token': 'refresh'}})
    monkeypatch.setattr(state, '_oauth_user_overrides', overrides)
    monkeypatch.setattr(state, '_active_users', {OAUTH_USER: {session.id}})
    monkeypatch.setattr(OAuthProvider, 'login_handler', Mock(return_value=Mock(_fetch_access_token=fetch)))
    with config.set(cookie_secret=COOKIE_SECRET), ThreadPoolExecutor(max_workers=1) as pool:
        try:
            provider._remove_user(session)
            assert started.wait(5)
            assert overrides[OAUTH_USER] == {}
            asyncio.get_running_loop().call_soon(release.set)
            result = await provider._refresh_access_token(OAUTH_USER, 'refresh', None, None)
        finally:
            release.set()
        assert result == overrides.reconnect.result(timeout=5) == overrides[OAUTH_USER]
    assert calls == ['refresh']
    assert result['refresh_token'] == 'rotated'


@pytest.mark.parametrize('overrides', [{}, {OAUTH_USER: {}}], ids=['removed', 'refreshing'])
async def test_oauth_scheduled_refresh_uses_its_result(monkeypatch, overrides):
    provider = OAuthProvider.__new__(OAuthProvider)
    monkeypatch.setattr(state, '_oauth_user_overrides', overrides)

    async def refresh(*args):
        return {'access_token': 'access', 'refresh_token': 'rotated', 'expiry': 123}

    monkeypatch.setattr(provider, '_refresh_access_token', refresh)
    assert await provider._scheduled_refresh(OAUTH_USER, 'refresh', None, None, reschedule=False) == (
        'access', 'rotated', 123
    )


@pytest.mark.parametrize('outcome', ['success', 'missing_token', 'cancelled'])
async def test_oauth_superseded_refresh_preserves_newer_refresh(monkeypatch, outcome):
    provider = OAuthProvider.__new__(OAuthProvider)
    monkeypatch.setattr(state, '_oauth_user_overrides', {})
    newer = {}

    async def fetch(request):
        state._oauth_user_overrides[OAUTH_USER] = newer
        if outcome == 'cancelled':
            raise asyncio.CancelledError
        if outcome == 'missing_token':
            return Mock(body=b'{"error": "invalid_grant"}')
        return Mock(body=b'{"access_token": "access", "refresh_token": "rotated"}')

    handler = OAuthLoginHandler.__new__(OAuthLoginHandler)
    handler._OAUTH_ACCESS_TOKEN_URL = StubLoginHandler._OAUTH_ACCESS_TOKEN_URL
    handler.get_auth_http_client = Mock(return_value=Mock(fetch=fetch))
    monkeypatch.setattr(OAuthProvider, 'login_handler', Mock(return_value=handler))
    config.oauth_secret = 'client-secret'
    refresh = provider._refresh_access_token(OAUTH_USER, 'refresh', None, None)
    if outcome == 'cancelled':
        with pytest.raises(asyncio.CancelledError):
            await refresh
    else:
        assert await refresh is None
    assert state._oauth_user_overrides[OAUTH_USER] is newer


async def test_oauth_refresh_waiting_on_failed_refresh_gives_up():
    provider = OAuthProvider.__new__(OAuthProvider)
    state._oauth_user_overrides[OAUTH_USER] = {}

    async def fail():
        await asyncio.sleep(0.2)
        state._oauth_user_overrides.pop(OAUTH_USER, None)

    try:
        failure = asyncio.ensure_future(fail())
        result = await asyncio.wait_for(
            provider._scheduled_refresh(OAUTH_USER, 'refresh-token', None, None), 5
        )
        await failure
    finally:
        state._oauth_user_overrides.clear()
    assert result == (None, None, None)


@pytest.mark.parametrize('encrypted', [False, True])
def test_oauth_websocket_adopts_tokens_refreshed_over_http(oauth_client, refreshes, encrypted):
    """
    A websocket cannot receive cookies, so tokens refreshed while serving the
    document are handed over in the session token payload. Without that the
    connection would refresh a second time and invalidate the tokens the
    document page was served with.
    """
    kwargs = {}
    if encrypted:
        from cryptography.fernet import Fernet
        kwargs['oauth_encryption_key'] = Fernet.generate_key()
    with oauth_client(oauth_refresh_tokens=True, **kwargs) as client:
        oauth_login(client)
        expire_access_token(client)
        token = _token(client)
        assert refreshes == ['refresh-token']
        # The refreshed tokens are only reachable through the token payload
        state._oauth_user_overrides.clear()

        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()

        assert refreshes == ['refresh-token']
        assert state._oauth_user_overrides[OAUTH_USER] == {
            'access_token': 'refreshed-access-token',
            'refresh_token': 'refreshed-refresh-token',
            'expiry': state._oauth_user_overrides[OAUTH_USER]['expiry'],
        }


async def test_oauth_websocket_waits_for_newer_refresh(monkeypatch):
    from panel.auth import _encode_user_data

    provider = OAuthProvider.__new__(OAuthProvider)
    handler = Mock(_is_websocket=True)
    handler.get_secure_cookie.return_value = OAUTH_USER.encode()
    handler.request.headers = {'Sec-Websocket-Protocol': 'bokeh, token'}
    expiry = time.time() + 3600
    older = {'access_token': 'old', 'refresh_token': 'old-refresh', 'expiry': expiry}
    newer = {'access_token': 'new', 'refresh_token': 'new-refresh', 'expiry': expiry}
    monkeypatch.setattr(state, '_oauth_user_overrides', {OAUTH_USER: {}})
    monkeypatch.setattr(provider, '_schedule_refresh', Mock())
    with config.set(cookie_secret=COOKIE_SECRET, oauth_refresh_tokens=True):
        payload = {'oauth_user_data': _encode_user_data(OAUTH_USER, older)}
        monkeypatch.setattr('panel.auth.get_token_payload', lambda token: payload)
        asyncio.get_running_loop().call_soon(state._oauth_user_overrides.update, {OAUTH_USER: newer})
        assert await provider.get_user_async(handler) == OAUTH_USER
    provider._schedule_refresh.assert_called_once_with(
        expiry, OAUTH_USER, 'new-refresh', handler.application, handler.request
    )


def _replace_user_data(token, user_data, key='oauth_user_data'):
    from bokeh.util.token import (
        generate_jwt_token, get_session_id, get_token_payload,
    )
    payload = get_token_payload(token)
    payload[key] = user_data
    return generate_jwt_token(get_session_id(token), extra_payload=payload)


@pytest.mark.parametrize('encrypted', [False, True])
def test_oauth_user_data_is_bound_to_user(encrypted):
    from panel.auth import _decode_user_data, _encode_user_data

    config.cookie_secret = COOKIE_SECRET
    if encrypted:
        from cryptography.fernet import Fernet
        state.encryption = Fernet(Fernet.generate_key())
    user_data = {'access_token': 'a', 'refresh_token': 'r', 'expiry': None}
    encoded = _encode_user_data(OAUTH_USER, user_data)
    assert _decode_user_data(encoded, OAUTH_USER) == user_data
    assert _decode_user_data(encoded, 'mallory@example.com') is None
    assert _decode_user_data(encoded, 'guest') is None
    assert _encode_user_data('guest', user_data) is None
    assert _encode_user_data(OAUTH_USER, {}) is None


def test_oauth_user_data_with_binary_encryption():
    from panel.auth import _decode_user_data, _encode_user_data

    class XorEncryption:
        def encrypt(self, value):
            return bytes(b ^ 0xAA for b in value)

        def decrypt(self, value):
            return bytes(b ^ 0xAA for b in value)

    config.cookie_secret = COOKIE_SECRET
    state.encryption = XorEncryption()
    user_data = {'access_token': 'a', 'refresh_token': 'r', 'expiry': None}
    encoded = _encode_user_data(OAUTH_USER, user_data)
    assert _decode_user_data(encoded, OAUTH_USER) == user_data


@pytest.mark.parametrize('value', [
    '\ud800',
    '2|1:0|10:1700000000|15:oauth_user_data|4:\ud800|' + '0' * 64,
    None, 12, ['a'], {'a': 1},
], ids=['surrogate', 'signed-shape-surrogate', 'none', 'int', 'list', 'dict'])
def test_oauth_decode_user_data_ignores_malformed_values(value):
    from panel.auth import _decode_user_data

    config.cookie_secret = COOKIE_SECRET
    assert _decode_user_data(value, OAUTH_USER) is None


def test_oauth_unsigned_user_cookie_does_not_select_user_data():
    from types import SimpleNamespace

    from panel.auth import _decode_user_data
    from panel.io.application import Application

    class Request:
        def __init__(self, user):
            self.cookies = {'user': SimpleNamespace(value=user)}

    config.cookie_secret = COOKIE_SECRET
    state._oauth_user_overrides[OAUTH_USER] = {
        'access_token': 'a', 'refresh_token': 'r', 'expiry': None
    }
    try:
        app = Application()
        assert 'oauth_user_data' not in app._extra_request_data(Request(OAUTH_USER))
        forged = create_signed_value('wrong-secret', 'user', OAUTH_USER).decode()
        assert 'oauth_user_data' not in app._extra_request_data(Request(forged))
        signed = create_signed_value(COOKIE_SECRET, 'user', OAUTH_USER).decode()
        request_data = app._extra_request_data(Request(signed))
        assert 'user_data' not in request_data
        assert _decode_user_data(request_data['oauth_user_data'], OAUTH_USER)['access_token'] == 'a'
    finally:
        state._oauth_user_overrides.clear()


@pytest.mark.parametrize('encrypted', [False, True])
def test_oauth_websocket_rejects_user_data_issued_for_another_user(oauth_client, encrypted):
    from starlette.websockets import WebSocketDisconnect

    kwargs = {}
    if encrypted:
        from cryptography.fernet import Fernet
        kwargs['oauth_encryption_key'] = Fernet.generate_key()
    with oauth_client(oauth_refresh_tokens=True, **kwargs) as client:
        oauth_login(client)
        expire_access_token(client)
        token = _token(client)
        state._oauth_user_overrides.clear()

        client.cookies.delete('user')
        client.cookies.set(
            'user', create_signed_value(COOKIE_SECRET, 'user', 'mallory@example.com').decode()
        )
        # The session is bound to the user that created it
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
                ws.receive_text()
        assert excinfo.value.code == 1008

        assert 'mallory@example.com' not in state._oauth_user_overrides


@pytest.mark.parametrize('user_data', [
    '{}',
    '{"access_token": "forged", "refresh_token": "forged", "expiry": null}',
    create_signed_value(
        'wrong-secret', 'oauth_user_data',
        f'{{"user": "{OAUTH_USER}", "user_data": {{"access_token": "forged"}}}}'
    ).decode(),
], ids=['empty', 'unsigned', 'wrong-secret'])
def test_oauth_websocket_ignores_forged_user_data(oauth_client, refreshes, user_data):
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        token = _replace_user_data(_token(client), user_data)
        expire_access_token(client)

        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()

        assert refreshes == ['refresh-token']
        assert state._oauth_user_overrides[OAUTH_USER]['access_token'] == (
            'refreshed-access-token'
        )


@pytest.mark.parametrize('user_data', [
    'not-json',
    '2|1:0|10:1700000000|15:oauth_user_data|4:YQ==|' + '0' * 64,
], ids=['legacy-garbage', 'signed-format'])
def test_oauth_websocket_ignores_legacy_user_data_key(oauth_client, refreshes, user_data):
    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        token = _replace_user_data(_token(client), user_data, key='user_data')
        expire_access_token(client)

        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()

        assert refreshes == ['refresh-token']


def _signed_cookies(user='bob@example.com'):
    future = dt.datetime.now(dt.timezone.utc).timestamp() + 3600
    values = {
        'user': user, 'access_token': 'bob-access-token',
        'refresh_token': 'bob-refresh-token',
        'oauth_expiry': _encode_expiry(future, 'bob-access-token'),
    }
    return {
        name: create_signed_value(COOKIE_SECRET, name, value).decode()
        for name, value in values.items()
    }


@pytest.fixture
def reuse_sessions():
    reuse = config.reuse_sessions
    config.reuse_sessions = True
    try:
        yield
    finally:
        config.reuse_sessions = reuse
        state._sessions.clear()
        state._session_key_funcs.clear()


def test_oauth_reused_session_does_not_hand_out_user_data(oauth_client, reuse_sessions):
    from bokeh.util.token import get_token_payload

    with oauth_client(oauth_refresh_tokens=True) as client:
        oauth_login(client)
        expire_access_token(client)
        assert 'oauth_user_data' in get_token_payload(_token(client))

        client.cookies.clear()
        for name, value in _signed_cookies().items():
            client.cookies.set(name, value)
        assert 'oauth_user_data' not in get_token_payload(_token(client))


def test_oauth_reused_session_does_not_hand_out_user_data_tornado(oauth_client, reuse_sessions, port):
    from bokeh.util.token import get_token_payload

    serve_and_wait(
        {'/app': lambda: Markdown('# Test app')}, port=port, cookie_secret=COOKIE_SECRET,
        oauth_provider='stub', oauth_key='client-id', oauth_secret='client-secret',
        oauth_refresh_tokens=True,
    )
    alice = requests.Session()
    r = alice.get(f'http://localhost:{port}/login?next=%2Fapp', allow_redirects=False)
    state_param = parse_qs(urlparse(r.headers['location']).query)['state'][0]
    alice.get(
        f'http://localhost:{port}/login?code=authorization-code&state={state_param}',
        allow_redirects=False
    )
    expired = dt.datetime.now(dt.timezone.utc).timestamp() - 10
    alice.cookies.set(
        'oauth_expiry', create_signed_value(COOKIE_SECRET, 'oauth_expiry', str(expired)).decode()
    )

    def payload(**kwargs):
        r = requests.get(f'http://localhost:{port}/app', **kwargs)
        assert r.status_code == 200
        return get_token_payload(r.text.split('"token":')[1].split('"')[1])

    assert 'oauth_user_data' in payload(cookies=alice.cookies)
    assert 'oauth_user_data' not in payload(cookies=_signed_cookies())


@pytest.mark.parametrize('guest_kwargs', [
    {'oauth_optional': True}, {'oauth_guest_endpoints': ['/app']},
], ids=['optional', 'guest-endpoints'])
def test_oauth_guest_does_not_share_refreshed_tokens(oauth_client, refreshes, guest_kwargs):
    users = []

    def app():
        users.append((state.user, state.access_token))
        return Markdown('# Test app')

    with oauth_client({'/app': app}, oauth_refresh_tokens=True, **guest_kwargs) as client:
        # A visitor whose user cookie has lapsed while the token cookies remain
        for name, value in _signed_cookies().items():
            if name != 'user':
                client.cookies.set(name, value)
        expire_access_token(client)
        assert client.get('/app').status_code == 200
        assert refreshes == []
        assert 'guest' not in state._oauth_user_overrides

        client.cookies.clear()
        r = client.get('/app', follow_redirects=False)
        assert r.status_code == 200
        assert 'access_token=' not in ''.join(r.headers.get_list('set-cookie'))
    assert users[-1] == ('guest', None)


def test_oauth_websocket_creates_session_of_other_process(oauth_client):
    contexts = []
    with oauth_client(_context_app([]), oauth_refresh_tokens=True) as page, \
         oauth_client(_context_app(contexts), oauth_refresh_tokens=True) as client:
        oauth_login(page)
        expire_access_token(page)
        token = _token(page)
        state._oauth_user_overrides.clear()
        for cookie in page.cookies.jar:
            client.cookies.set(cookie.name, cookie.value, path=cookie.path)
        with client.websocket_connect('/app/ws', subprotocols=['bokeh', token]) as ws:
            assert 'ACK' in ws.receive_text()
    [context] = contexts
    assert context['user'] == OAUTH_USER
    assert context['access_token'] == 'refreshed-access-token'


def test_websocket_rejects_plain_bokeh_session_of_other_user(auth_apps):
    from bokeh.application import Application as BkApplication
    from bokeh.application.handlers.function import FunctionHandler
    from bokeh.models import Div
    from bokeh.util.token import get_session_id

    app = BkApplication(FunctionHandler(lambda doc: doc.add_root(Div(text='Test app'))))
    with TestClient(auth_apps({'/app': app}, basic_auth=PASSWORD)) as client:
        _login_as(client, 'alice')
        forged = _unsigned_token(get_session_id(_token(client)))
        _login_as(client, 'bob')
        assert not _ws_acks(client, forged)
        _login_as(client, 'alice')
        assert _ws_acks(client, forged)


def test_reuse_sessions_keeps_context_of_page_request(auth_apps):
    contexts = []
    try:
        with config.set(reuse_sessions=True), TestClient(auth_apps(_context_app(contexts))) as client:
            for visitor in ('first', 'second'):
                r = client.get('/app', headers={'X-Forwarded-Email': f'{visitor}@example.com'})
                token = r.text.split('"token":')[1].split('"')[1]
                with client.websocket_connect(
                    '/app/ws', subprotocols=['bokeh', token],
                    headers={'X-Forwarded-Email': 'websocket@example.com'}
                ) as ws:
                    assert 'ACK' in ws.receive_text()
    finally:
        state._sessions.clear()
        state._session_key_funcs.clear()
    assert [c['headers']['x-forwarded-email'] for c in contexts] == [
        'first@example.com', 'second@example.com'
    ]


def test_authorize_websocket_does_not_raise_on_expired_token(auth_apps):
    # Bokeh rejects expired tokens before authenticating the websocket, so
    # only a token expiring in between reaches the authorization.
    from bokeh.util.token import generate_jwt_token

    asgi = auth_apps()
    token = generate_jwt_token(
        'expiredSession00000000000000000000000000001', signed=False, expiration=-10,
        extra_payload={'headers': {}, 'cookies': {}, 'arguments': {}}
    )
    scope = {
        'type': 'websocket', 'path': '/app/ws', 'root_path': '', 'query_string': b'',
        'headers': [], 'subprotocols': ['bokeh', token],
    }
    with TestClient(asgi) as client:
        request = asgi._request(scope)
        context = asgi._core.applications['/app']
        assert isinstance(client.portal.call(asgi._authorize_websocket, context, request), bool)
