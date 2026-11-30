"""
Tests for authentication on ASGI transports, i.e. Panel's Tornado auth
handlers run headlessly by panel.io.auth.PanelAuthPolicy.
"""
import datetime as dt
import json
import time
import typing as t

from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("httpx")

import requests

from starlette.testclient import TestClient
from tornado.web import create_signed_value, decode_signed_value

from panel.auth import (
    AUTH_PROVIDERS, BasicAuthProvider, CodeChallengeLoginHandler,
    OAuthLoginHandler, OAuthProvider,
)
from panel.config import config
from panel.io.application import build_applications
from panel.io.asgi import PanelASGI, build_asgi_app
from panel.io.state import state
from panel.pane import Markdown
from panel.tests.util import serve_and_wait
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
    return create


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


def expire_access_token(client):
    expired = dt.datetime.now(dt.timezone.utc).timestamp() - 10
    # Setting the cookie alongside the one issued at login would send both,
    # and which one the server reads depends on the client's cookie order.
    client.cookies.delete('oauth_expiry')
    client.cookies.set(
        'oauth_expiry',
        create_signed_value(COOKIE_SECRET, 'oauth_expiry', str(expired)).decode()
    )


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


def test_oauth_websocket_adopts_tokens_refreshed_over_http(oauth_client, refreshes):
    """
    A websocket cannot receive cookies, so tokens refreshed while serving the
    document are handed over in the session token payload. Without that the
    connection would refresh a second time and invalidate the tokens the
    document page was served with.
    """
    with oauth_client(oauth_refresh_tokens=True) as client:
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
