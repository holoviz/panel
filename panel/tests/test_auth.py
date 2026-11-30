"""
This module contains tests for handling OAuth login and response decoding
using the Tornado HTTP client and Panel's OAuthLoginHandler.
"""

import asyncio
import json

from unittest.mock import Mock, patch

import pytest
import requests

from tornado.httpclient import HTTPRequest, HTTPResponse
from tornado.web import HTTPError, create_signed_value

from panel.auth import (
    BasicAuthProvider, OAuthLoginHandler, cookie_options, decode_response_body,
)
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


def test_basic_auth_provider_reads_custom_templates_as_utf8(tmp_path):
    templates = {}
    for name in ('login', 'logout', 'error'):
        path = tmp_path / f'{name}.html'
        path.write_text(f'<p>{name}: 안녕하세요 ✅</p>', encoding='utf-8')
        templates[f'{name}_template'] = path

    provider = BasicAuthProvider(**templates)

    assert provider._login_template.render() == '<p>login: 안녕하세요 ✅</p>'
    assert provider._logout_template.render() == '<p>logout: 안녕하세요 ✅</p>'
    assert provider._error_template.render() == '<p>error: 안녕하세요 ✅</p>'


@pytest.mark.parametrize('protocol', ['http', 'https'])
def test_cookie_options(protocol):
    handler = Mock()
    handler.request.protocol = protocol
    with config.set(cookie_path='/app/'):
        options = cookie_options(handler)
        assert cookie_options(handler, path='/')['path'] == '/'
    assert options == {
        'httponly': True, 'samesite': 'Lax', 'path': '/app/',
        **({'secure': True} if protocol == 'https' else {})
    }
