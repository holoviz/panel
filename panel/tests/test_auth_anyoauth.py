"""Tests for the built-in AnyOAuth OIDC/OAuth2 provider."""

import asyncio
import base64
import hashlib
import io
import json
import urllib.parse as urlparse

from unittest.mock import Mock, patch

import pytest

from tornado.httpclient import HTTPRequest, HTTPResponse

from panel.auth import (
    AUTH_PROVIDERS, AnyOAuthLoginHandler, CodeChallengeLoginHandler,
)
from panel.config import config
from panel.util import base64url_encode


def _handler(cls=AnyOAuthLoginHandler):
    with patch.object(cls, '__init__', lambda self, *args, **kwargs: None):
        return cls()


def _jwt(payload):
    header = base64url_encode(json.dumps({'alg': 'RS256'}))
    body = base64url_encode(json.dumps(payload))
    return f'{header}.{body}.signature'


class _FakeClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def fetch(self, request, **kwargs):
        if isinstance(request, HTTPRequest):
            url = request.url
            self.calls.append(('token', request))
        else:
            url = request
            self.calls.append(('userinfo', request, kwargs))
        body = self.responses[url]
        if isinstance(request, HTTPRequest):
            raw_request = request
        else:
            raw_request = HTTPRequest(url)
        return HTTPResponse(raw_request, 200, buffer=io.BytesIO(json.dumps(body).encode()))


def _fetch_handler(client):
    handler = _handler()
    handler.request = Mock(protocol='http')
    handler.get_auth_http_client = lambda: client
    handler.get_code_cookie = Mock(return_value='code-verifier')
    handler.set_secure_cookie = Mock()
    handler.clear_cookie = Mock()
    return handler


def _auth_config(**kwargs):
    return config.set(
        cookie_secret='cookie-secret',
        oauth_key='client-id',
        oauth_secret='client-secret',
        oauth_extra_params={},
        **kwargs
    )


def test_anyoauth_provider_registered_with_fixed_endpoints():
    assert AUTH_PROVIDERS['anyoauth'] is AnyOAuthLoginHandler
    assert issubclass(AnyOAuthLoginHandler, CodeChallengeLoginHandler)
    assert AnyOAuthLoginHandler._OAUTH_AUTHORIZE_URL == 'https://api.anyoauth.com/authorize'
    assert AnyOAuthLoginHandler._OAUTH_ACCESS_TOKEN_URL == 'https://api.anyoauth.com/oidc/token'
    assert AnyOAuthLoginHandler._OAUTH_USER_URL == 'https://api.anyoauth.com/userinfo'
    assert AnyOAuthLoginHandler._OAUTH_LOGOUT_URL == 'https://api.anyoauth.com/oidc/logout'
    assert AnyOAuthLoginHandler._USER_KEY == 'sub'
    assert AnyOAuthLoginHandler._access_token_header == 'Bearer {}'
    assert AnyOAuthLoginHandler._DEFAULT_SCOPES == [
        'openid', 'email', 'profile', 'offline_access'
    ]
    assert 'anyoauth' in config.param.objects(False)['_oauth_provider'].objects


@pytest.mark.parametrize('extra_params, expected_provider', [
    ({}, None),
    ({'provider': 'github'}, 'github'),
])
def test_anyoauth_authorization_redirect_uses_pkce(monkeypatch, extra_params, expected_provider):
    monkeypatch.delenv('PANEL_OAUTH_SCOPE', raising=False)
    handler = _handler()
    handler.get_state = Mock(return_value='state-123')
    handler.set_state_cookie = Mock()
    handler.set_code_cookie = Mock()
    handler.redirect = Mock()

    with config.set(
        oauth_key='client-id',
        oauth_redirect_uri='https://example.org/login',
        oauth_extra_params={**extra_params, 'tenant': 'ignored'}
    ):
        handler._authorize_redirect('https://example.org/login')

    handler.set_state_cookie.assert_called_once_with('state-123')
    redirect = handler.redirect.call_args.args[0]
    parsed = urlparse.urlparse(redirect)
    assert f'{parsed.scheme}://{parsed.netloc}{parsed.path}' == 'https://api.anyoauth.com/authorize'
    params = urlparse.parse_qs(parsed.query)
    assert params['client_id'] == ['client-id']
    assert params['response_type'] == ['code']
    assert params['redirect_uri'] == ['https://example.org/login']
    assert params['scope'] == ['openid email profile offline_access']
    assert params['state'] == ['state-123']
    assert params['response_mode'] == ['query']
    assert params['code_challenge_method'] == ['S256']

    verifier = handler.set_code_cookie.call_args.args[0]
    expected_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode('utf-8')).digest()
    ).decode('ascii').rstrip('=')
    assert params['code_challenge'] == [expected_challenge]
    assert params.get('provider') == ([expected_provider] if expected_provider else None)
    assert 'tenant' not in params


def test_anyoauth_token_endpoint_authenticates_sub_from_id_token():
    id_token = _jwt({'sub': 'user-123', 'email': 'user@example.org'})
    client = _FakeClient({
        'https://api.anyoauth.com/oidc/token': {
            'access_token': 'access-token',
            'refresh_token': 'refresh-token',
            'expires_in': 3600,
            'id_token': id_token,
        },
    })
    handler = _fetch_handler(client)

    with _auth_config():
        user, access_token, refresh_token, expires_in = asyncio.run(
            handler._fetch_access_token(
                client_id='client-id',
                redirect_uri='https://example.org/login',
                code='authorization-code',
            )
        )

    assert user == 'user-123'
    assert access_token == 'access-token'
    assert refresh_token == 'refresh-token'
    assert expires_in == 3600
    assert [call[0] for call in client.calls] == ['token']
    request = client.calls[0][1]
    assert request.url == 'https://api.anyoauth.com/oidc/token'
    assert request.method == 'POST'
    body = urlparse.parse_qs(request.body.decode('utf-8'))
    assert body['grant_type'] == ['authorization_code']
    assert body['code'] == ['authorization-code']
    assert body['redirect_uri'] == ['https://example.org/login']
    assert body['client_id'] == ['client-id']
    assert body['code_verifier'] == ['code-verifier']
    cookies = {call.args[0]: call.args[1] for call in handler.set_secure_cookie.call_args_list}
    assert cookies['user'] == 'user-123'
    assert cookies['id_token'] == id_token
    assert cookies['access_token'] == 'access-token'
    assert cookies['refresh_token'] == 'refresh-token'


def test_anyoauth_falls_back_to_userinfo_with_bearer_token():
    client = _FakeClient({
        'https://api.anyoauth.com/oidc/token': {
            'access_token': 'access-token',
            'expires_in': 3600,
        },
        'https://api.anyoauth.com/userinfo': {
            'sub': 'user-456',
            'email': 'user@example.org',
        },
    })
    handler = _fetch_handler(client)

    with _auth_config():
        user, access_token, _, _ = asyncio.run(
            handler._fetch_access_token(
                client_id='client-id',
                redirect_uri='https://example.org/login',
                code='authorization-code',
            )
        )

    assert user == 'user-456'
    assert access_token == 'access-token'
    assert [call[0] for call in client.calls] == ['token', 'userinfo']
    userinfo_url, kwargs = client.calls[1][1], client.calls[1][2]
    assert userinfo_url == 'https://api.anyoauth.com/userinfo'
    assert kwargs['headers']['Authorization'] == 'Bearer access-token'
    cookies = {call.args[0]: call.args[1] for call in handler.set_secure_cookie.call_args_list}
    assert cookies['user'] == 'user-456'
    assert cookies['access_token'] == 'access-token'
    assert cookies['id_token'] == base64url_encode(json.dumps({
        'sub': 'user-456',
        'email': 'user@example.org',
    }))
