"""
This module contains tests for handling OAuth login and response decoding
using the Tornado HTTP client and Panel's OAuthLoginHandler.
"""

import asyncio
import json

from unittest.mock import AsyncMock, Mock, patch

import pytest
import requests

from tornado.httpclient import HTTPRequest, HTTPResponse
from tornado.web import HTTPError, create_signed_value

from panel.auth import OAuthLoginHandler, decode_response_body
from panel.config import config
from panel.io.state import state
from panel.pane import Markdown
from panel.tests.util import serve_and_wait
from panel.util import base64url_encode

COOKIE_SECRET = 'cookie-secret'
PASSWORD = 'secret-password'


def _create_mock_response(body, code=401):
    """
    Create a mock HTTPResponse object with the specified body and status code.

    Parameters
    ----------
    body : bytes
        The body content of the mock response.
    code : int, optional
        The HTTP status code of the mock response (default is 401).

    Returns
    -------
    Mock
        A mock HTTPResponse object with the specified attributes.
    """
    mock_request = Mock(spec=HTTPRequest)
    mock_response = Mock(spec=HTTPResponse)
    mock_response.body = body
    mock_response.request = mock_request
    mock_response.code = code
    return mock_response

def test_decode_invalid_response_body():
    """
    Test the decode_response_body function with an invalid JSON response body.

    Ensures that the function can handle and correct invalid JSON containing
    single quotes, which are not valid in JSON strings.
    """
    # The body below from azure contains \' which is not valid json.
    body = b'{"error_description":"... for a secret added to app \'some-value\'."}'
    invalid_response = _create_mock_response(body)
    result = decode_response_body(invalid_response)
    assert result == {'error_description': '... for a secret added to app "some-value".'}

def test_raise_error():
    """
    Test the _raise_error method of OAuthLoginHandler with an invalid JSON response.

    Mocks the OAuthLoginHandler to bypass initialization and verifies that
    an HTTPError is raised when the response contains invalid JSON.
    """
    response = _create_mock_response(b'{"invalid_json": "missing_end_quote}')
    with patch.object(OAuthLoginHandler, '__init__', lambda self, *args, **kwargs: None):
        handler = OAuthLoginHandler()
        with pytest.raises(HTTPError):
            handler._raise_error(response=response, body=None, status=401)


def test_get_authenticated_user_forwards_extra_oauth_params():
    """
    Extra OAuth parameters configured via ``config.oauth_extra_params``
    (e.g. ``prompt`` or ``login_hint``) should be forwarded to the
    authorization endpoint, while keys consumed internally by the provider
    (e.g. ``tenant``) must not be.
    """
    with patch.object(OAuthLoginHandler, '__init__', lambda self, *args, **kwargs: None):
        handler = OAuthLoginHandler()
        handler.authorize_redirect = Mock()
        original = config._oauth_extra_params
        config._oauth_extra_params = {
            'prompt': 'login',
            'login_hint': 'user@example.org',
            'tenant': 'my-tenant',  # reserved (Azure) -> must NOT be forwarded
            'audience': 'my-audience',
        }
        try:
            asyncio.run(handler.get_authenticated_user(
                redirect_uri='https://example.org',
                client_id='client-id',
                state='state-123',
            ))
        finally:
            config._oauth_extra_params = original

    assert handler.authorize_redirect.called
    extra_params = handler.authorize_redirect.call_args.kwargs['extra_params']
    assert extra_params['state'] == 'state-123'
    # New behaviour: arbitrary authorization params are forwarded
    assert extra_params['prompt'] == 'login'
    assert extra_params['login_hint'] == 'user@example.org'
    # Existing behaviour is preserved
    assert extra_params['audience'] == 'my-audience'
    # Provider-internal keys are not leaked to the authorize URL
    assert 'tenant' not in extra_params


@pytest.mark.parametrize('url_state', ['', 'state-123'])
def test_login_rejects_code_without_state_cookie(url_state):
    """
    A callback with a code must be rejected when there is no state cookie,
    including when the state argument is empty, so that a crafted link
    cannot complete the login of another account.
    """
    args = {'code': 'code-123', 'state': url_state}
    with patch.object(OAuthLoginHandler, '__init__', lambda self, *args, **kwargs: None), \
         patch.object(OAuthLoginHandler, '_redirect_uri', 'https://example.org/login'):
        handler = OAuthLoginHandler()
        handler.get_argument = lambda name, default=None: args.get(name, default)
        handler.get_state_cookie = lambda: ''
        handler.get_authenticated_user = AsyncMock(return_value=None)
        with pytest.raises(HTTPError) as excinfo:
            asyncio.run(handler.get())

    assert excinfo.value.status_code == 401
    assert not handler.get_authenticated_user.called


@pytest.fixture
def session_cookies(monkeypatch):
    cookies = {}
    monkeypatch.setattr(type(state), 'cookies', property(lambda self: cookies))
    with config.set(cookie_secret=COOKIE_SECRET):
        yield cookies


def _signed(name, value):
    return create_signed_value(COOKIE_SECRET, name, value).decode()


def test_state_user_ignores_unsigned_guest_cookie(session_cookies):
    session_cookies['is_guest'] = '1'
    with config.set(oauth_optional=True):
        assert state.user is None
        assert state.user_info is None


def test_state_user_ignores_guest_cookie_without_guest_access(session_cookies):
    session_cookies['is_guest'] = _signed('is_guest', '1')
    assert state.user is None
    assert state.user_info is None
    with config.set(oauth_guest_endpoints=['/app']):
        assert state.user == 'guest'
        assert state.user_info == {'user': 'guest', 'username': 'guest'}


def test_state_user_prefers_authenticated_user_over_guest_cookie(session_cookies):
    session_cookies['is_guest'] = _signed('is_guest', '1')
    session_cookies['user'] = _signed('user', 'alice')
    session_cookies['id_token'] = _signed('id_token', base64url_encode(json.dumps({'user': 'alice'})))
    with config.set(oauth_optional=True):
        assert state.user == 'alice'
        assert state.user_info == {'user': 'alice'}


def _login(port, username):
    session = requests.Session()
    r = session.post(
        f'http://localhost:{port}/login',
        data={'username': username, 'password': PASSWORD}, allow_redirects=False
    )
    assert r.status_code == 302
    return session


def test_tornado_guest_cookie_does_not_override_authenticated_user(port):
    authorized, users = [], []

    def authorize(user_info):
        authorized.append(user_info)
        return user_info['user'] != 'mallory'

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    with config.set(authorize_callback=authorize):
        serve_and_wait(
            {'app': app}, port=port, basic_auth=PASSWORD,
            cookie_secret=COOKIE_SECRET, oauth_optional=True
        )
        r = requests.get(f'http://localhost:{port}/app')
        assert r.status_code == 200
        guest = r.cookies['is_guest']
        for forged in ('1', guest):
            session = _login(port, 'mallory')
            session.cookies.set('is_guest', forged)
            assert session.get(f'http://localhost:{port}/app').status_code == 403
            session = _login(port, 'alice')
            session.cookies.set('is_guest', forged)
            assert session.get(f'http://localhost:{port}/app').status_code == 200
    assert users == ['guest', 'alice', 'alice']
    assert [info['user'] for info in authorized] == ['guest', 'mallory', 'alice', 'mallory', 'alice']


def test_tornado_guest_then_login_is_user(port):
    users = []

    def app():
        users.append(state.user)
        return Markdown('# Test app')

    with config.set():
        serve_and_wait(
            {'app': app}, port=port, basic_auth=PASSWORD,
            cookie_secret=COOKIE_SECRET, oauth_guest_endpoints=['/app']
        )
        session = requests.Session()
        assert session.get(f'http://localhost:{port}/app').status_code == 200
        r = session.post(
            f'http://localhost:{port}/login',
            data={'username': 'alice', 'password': PASSWORD}, allow_redirects=False
        )
        assert r.status_code == 302
        assert session.get(f'http://localhost:{port}/app').status_code == 200
        session.get(f'http://localhost:{port}/logout')
        assert session.get(f'http://localhost:{port}/app').status_code == 200
    assert users == ['guest', 'alice', 'guest']


@pytest.mark.parametrize('encrypted', [False, True])
def test_oauth_user_data_is_bound_to_user(encrypted, monkeypatch):
    from panel.auth import _decode_user_data, _encode_user_data

    if encrypted:
        from cryptography.fernet import Fernet
        monkeypatch.setattr(state, 'encryption', Fernet(Fernet.generate_key()))
    user_data = {'access_token': 'a', 'refresh_token': 'r', 'expiry': None}
    with config.set(cookie_secret=COOKIE_SECRET):
        encoded = _encode_user_data('alice', user_data)
        assert _decode_user_data(encoded, 'alice') == user_data
        assert _decode_user_data(encoded, 'mallory') is None
        assert _decode_user_data(encoded, 'guest') is None
        assert _encode_user_data('guest', user_data) is None
        assert _encode_user_data('alice', {}) is None
        forged = create_signed_value(
            'wrong-secret', 'oauth_user_data',
            json.dumps({'user': 'alice', 'user_data': {'access_token': 'forged'}})
        ).decode()
        assert _decode_user_data(forged, 'alice') is None
        assert _decode_user_data(json.dumps(user_data), 'alice') is None


def test_oauth_user_data_with_binary_encryption(monkeypatch):
    from panel.auth import _decode_user_data, _encode_user_data

    class XorEncryption:
        def encrypt(self, value):
            return bytes(b ^ 0xAA for b in value)

        def decrypt(self, value):
            return bytes(b ^ 0xAA for b in value)

    monkeypatch.setattr(state, 'encryption', XorEncryption())
    user_data = {'access_token': 'a', 'refresh_token': 'r', 'expiry': None}
    with config.set(cookie_secret=COOKIE_SECRET):
        encoded = _encode_user_data('alice', user_data)
        assert _decode_user_data(encoded, 'alice') == user_data


@pytest.mark.parametrize('value', [
    '\ud800',
    '2|1:0|10:1700000000|15:oauth_user_data|4:\ud800|' + '0' * 64,
    None, 12, ['a'], {'a': 1},
], ids=['surrogate', 'signed-shape-surrogate', 'none', 'int', 'list', 'dict'])
def test_oauth_decode_user_data_ignores_malformed_values(value):
    from panel.auth import _decode_user_data

    with config.set(cookie_secret=COOKIE_SECRET):
        assert _decode_user_data(value, 'alice') is None


def test_oauth_unsigned_user_cookie_does_not_select_user_data():
    from http.cookies import Morsel

    from panel.auth import _decode_user_data
    from panel.io.application import Application

    class Request:
        def __init__(self, user):
            cookie = Morsel()
            cookie.set('user', user, user)
            self.cookies = {'user': cookie}
            self.arguments = {}

    state._oauth_user_overrides['alice'] = {
        'access_token': 'a', 'refresh_token': 'r', 'expiry': None
    }
    try:
        with config.set(cookie_secret=COOKIE_SECRET):
            app = Application()
            assert 'oauth_user_data' not in app.process_request(Request('alice'))
            forged = create_signed_value('wrong-secret', 'user', 'alice').decode()
            assert 'oauth_user_data' not in app.process_request(Request(forged))
            signed = create_signed_value(COOKIE_SECRET, 'user', 'alice').decode()
            request_data = app.process_request(Request(signed))
            assert 'user_data' not in request_data
            assert _decode_user_data(request_data['oauth_user_data'], 'alice')['access_token'] == 'a'
    finally:
        state._oauth_user_overrides.clear()
