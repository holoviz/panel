import asyncio
import base64
import codecs
import datetime as dt
import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import typing as t
import urllib.parse as urlparse
import uuid

from base64 import urlsafe_b64encode

import tornado

from bokeh.server.auth_provider import AuthProvider
from bokeh.util.token import get_token_payload
from tornado.auth import OAuth2Mixin
from tornado.httpclient import HTTPError as HTTPClientError, HTTPRequest
from tornado.web import (
    HTTPError, RequestHandler, create_signed_value, decode_signed_value,
)
from tornado.websocket import WebSocketHandler

from .config import config
from .entry_points import entry_points_for
from .io.proxy import (
    external_path, external_url, normalize_root_path, server_path,
)
from .io.resources import (
    BASIC_LOGIN_TEMPLATE, CDN_DIST, ERROR_TEMPLATE, LOGOUT_TEMPLATE, _env,
)
from .io.state import state
from .util import HTML_SANITIZER, base64url_encode, decode_token

log = logging.getLogger(__name__)

_active_users_lock = threading.Lock()

STATE_COOKIE_NAME = 'panel-oauth-state'
CODE_COOKIE_NAME = 'panel-oauth-code'
AUTH_COOKIES = ('user', 'id_token', 'access_token', 'refresh_token', 'oauth_expiry')

# Keys in ``config.oauth_extra_params`` that the provider implementations
# consume internally (to build provider URLs, scopes, etc.) and which must
# therefore NOT be forwarded as query parameters to the OAuth2/OIDC
# authorization endpoint.
RESERVED_OAUTH_PARAMS = {
    'scope',  # forwarded as a top-level param via _SCOPE, not in extra_params
    'tenant',  # Azure AD
    'subdomain',  # Auth0
    'url', 'server',  # Okta / GitLab
    'TOKEN_URL', 'AUTHORIZE_URL', 'USER_URL', 'LOGOUT_URL', 'USER_KEY',  # Generic
}


def decode_response_body(response):
    """
    Decodes the JSON-format response body

    Parameters
    ----------
    response: tornado.httpclient.HTTPResponse

    Returns
    -------
    Decoded response content
    """
    # Fix GitHub response.
    try:
        body = codecs.decode(response.body, 'ascii')
    except Exception:
        body = codecs.decode(response.body, 'utf-8')
    body = re.sub("\'", '\\"', body)
    body = re.sub('"', '\"', body)
    body = re.sub("'", '"', body)
    body = json.loads(body)
    return body


def extract_urlparam(args, key):
    """
    Extracts a request argument from a urllib.parse.parse_qs dict.
    """
    return args.get(key, args.get(f'/?{key}', [None]))[0]


def is_websocket(handler) -> bool:
    """
    Whether a request handler is serving a websocket connection.

    On ASGI transports the handlers are run headlessly, so the type of the
    request is declared with an ``_is_websocket`` attribute rather than
    being implied by the handler class.
    """
    is_ws = getattr(handler, '_is_websocket', None)
    if is_ws is not None:
        return is_ws
    return isinstance(handler, WebSocketHandler)


def _serialize_state(state):
    """Serialize OAuth state to a base64 string after passing through JSON"""
    json_state = json.dumps(state)
    return base64.urlsafe_b64encode(json_state.encode('utf8')).decode('ascii')


def _deserialize_state(b64_state):
    """Deserialize OAuth state as serialized in _serialize_state"""
    if isinstance(b64_state, str):
        b64_state = b64_state.encode('ascii')
    try:
        json_state = base64.urlsafe_b64decode(b64_state).decode('utf8')
    except ValueError:
        log.error("Failed to b64-decode state: %r", b64_state)
        return {}
    try:
        return json.loads(json_state)
    except ValueError:
        log.error("Failed to json-decode state: %r", json_state)
        return {}


def _parse_expires_in(value: t.Any) -> int | None:
    """
    Parses the expires_in a token endpoint returned. An omitted lifetime
    is None, while an invalid or negative one is treated as already expired.
    """
    if value is None:
        return None
    try:
        return max(int(float(value)), 0)
    except (TypeError, ValueError, OverflowError):
        log.warning("OAuth token endpoint returned an invalid expires_in, treating the token as expired.")
        return 0


def _jwt_expiry(token: str) -> float | None:
    """
    Returns the exp claim of a JWT, or None if the token has no readable one.
    """
    try:
        expiry = float(decode_token(token)['exp'])
        return expiry if math.isfinite(expiry) else 0
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError):
        return None


def _token_expiry(access_token: str, expires_in: float | None, now_ts: float) -> float:
    """
    Returns when an access token issued at now_ts expires. A JWT exp claim
    takes precedence, and a token without expires_in is given the lifetime
    of the auth cookies.
    """
    if (expiry := _jwt_expiry(access_token)) is not None:
        return expiry
    if expires_in is not None:
        return now_ts + expires_in
    return now_ts + config.oauth_expiry * 86400


def _encode_expiry(expiry: float, access_token: str) -> str:
    """
    Binds the expiry to the access token it was issued for, so an
    oauth_expiry cookie can't be paired with another access token.
    """
    deadline = int(expiry)
    message = f'oauth_expiry:{deadline}:{access_token}'.encode()
    digest = hmac.new(config.cookie_secret.encode(), message, hashlib.sha256).hexdigest()
    return f'{deadline}:{digest}'


def _decode_expiry(value: bytes | None, access_token: str) -> int | None:
    """
    Returns the expiry encoded by _encode_expiry, or None if the value is
    missing, malformed or was issued for a different access token.
    """
    if not value:
        return None
    try:
        expiry = int(value.partition(b':')[0])
    except ValueError:
        return None
    expected = _encode_expiry(expiry, access_token).encode()
    if not hmac.compare_digest(value, expected):
        return None
    return expiry


def _encode_user_data(user: str, user_data: dict[str, t.Any]) -> str | None:
    """
    Serializes the OAuth tokens refreshed for a user so they can be handed
    to the websocket connection through the session token. The payload is
    bound to the user and signed with the cookie secret, since the session
    token passes through the client.
    """
    if not (config.cookie_secret and user_data) or user == 'guest':
        return None
    payload = json.dumps({'user': user, 'user_data': user_data}).encode('utf-8')
    if state.encryption:
        payload = state.encryption.encrypt(payload)
    return create_signed_value(config.cookie_secret, 'oauth_user_data', payload).decode('ascii')


def _decode_user_data(value: t.Any, user: str) -> dict[str, t.Any] | None:
    """
    Validates and deserializes OAuth tokens encoded by _encode_user_data,
    returning None unless they were issued for the given user.
    """
    if not (config.cookie_secret and isinstance(value, str)) or user == 'guest':
        return None
    try:
        payload = decode_signed_value(
            config.cookie_secret, 'oauth_user_data', value, max_age_days=config.oauth_expiry
        )
        if payload is None:
            return None
        if state.encryption:
            payload = state.encryption.decrypt(payload)
        decoded = json.loads(payload)
    except Exception:
        return None
    if not isinstance(decoded, dict) or decoded.get('user') != user:
        return None
    user_data = decoded.get('user_data')
    if not isinstance(user_data, dict) or not user_data.get('access_token'):
        return None
    return user_data


def _check_next_url(next_url: str) -> str:
    if not isinstance(next_url, str):
        raise HTTPError(400, "Invalid next url")
    try:
        urlinfo = urlparse.urlsplit(next_url)
    except ValueError as exc:
        raise HTTPError(400, "Invalid next url") from exc
    # urlparse only finds a netloc after exactly two slashes, while browsers
    # skip any run of slashes, resolving '///evil.com' to https://evil.com.
    if (
        urlinfo.scheme or urlinfo.netloc or '\\' in next_url
        or not next_url.isprintable() or next_url.lstrip(' ').startswith('//')
    ):
        log.warning("Rejecting tampered next_url: %r", next_url)
        raise HTTPError(400, "Invalid next url")
    return next_url


@t.overload
def _validate_next_url(next_url: str, handler: RequestHandler | None = None) -> str: ...
@t.overload
def _validate_next_url(next_url: None, handler: RequestHandler | None = None) -> None: ...
def _validate_next_url(next_url: str | None, handler: RequestHandler | None = None) -> str | None:
    """
    Validate that next_url is a same-origin path. Raises HTTPError(400)
    if it carries a scheme, netloc, backslash (which some browsers
    treat as '/'), control characters, or starts with two or more
    slashes. Returns the value, prefixed with the root path the server
    is proxied on if it does not include it yet, or None when the input
    is empty. The root path a proxy declares in its headers is only
    known if the request ``handler`` is given.
    """
    if not next_url:
        return None
    _check_next_url(next_url)
    if handler is not None:
        return _check_next_url(external_path(handler, next_url))
    root = normalize_root_path(state.base_url)
    if root and next_url != root and not next_url.startswith((f'{root}/', f'{root}?')):
        return _check_next_url(root + next_url)
    return next_url


def _default_next_url(handler: RequestHandler) -> str:
    return f'{server_path(handler)}/'


def _oauth_next_url(handler: RequestHandler, url_state: str) -> str:
    next_url = _deserialize_state(url_state).get('next_url') or _default_next_url(handler)
    return _check_next_url(next_url)


def cookie_options(handler: RequestHandler, path: str | None = None) -> dict[str, t.Any]:
    """
    The attributes of the cookies set during authentication. Like the admin
    cookie they are HttpOnly, SameSite=Lax and Secure on https requests. The
    request protocol reflects the X-Forwarded-Proto header of a TLS
    terminating proxy when serving with ``--use-xheaders``.
    """
    options: dict[str, t.Any] = {
        'httponly': True, 'samesite': 'Lax',
        'path': config.cookie_path if path is None else path,
    }
    if handler.request.protocol == 'https':
        options['secure'] = True
    return options


class OAuthLoginHandler(tornado.web.RequestHandler, OAuth2Mixin):

    _API_BASE_HEADERS = {
        'Accept': 'application/json',
        'User-Agent': 'Tornado OAuth'
    }

    _DEFAULT_SCOPES = ['openid', 'email', 'profile', 'offline_access']

    _EXTRA_TOKEN_PARAMS = {
        'grant_type':    'authorization_code'
    }

    _access_token_header: t.ClassVar[str | None] = None

    _state_cookie: t.ClassVar[str | None] = None

    _error_template = ERROR_TEMPLATE

    _login_endpoint: t.ClassVar[str] = '/login'

    @property
    def _SCOPE(self):
        if 'scope' in config.oauth_extra_params:
            return config.oauth_extra_params['scope']
        elif 'PANEL_OAUTH_SCOPE' not in os.environ:
            return self._DEFAULT_SCOPES
        return [scope for scope in os.environ['PANEL_OAUTH_SCOPE'].split(',')]

    @property
    def _redirect_uri(self):
        if config.oauth_redirect_uri:
            return config.oauth_redirect_uri
        return external_url(self)

    async def get_authenticated_user(self, redirect_uri, client_id, state,
                                     client_secret=None, code=None):
        """
        Fetches the authenticated user

        Parameters
        ----------
        redirect_uri: (str)
          The OAuth redirect URI
        client_id: (str)
          The OAuth client ID
        state: (str)
          The unguessable random string to protect against
          cross-site request forgery attacks
        client_secret: (str, optional)
          The client secret
        code: (str, optional)
          The response code from the server
        """
        if code:
            user, _, _, _ = await self._fetch_access_token(
                client_id,
                redirect_uri,
                client_secret=client_secret,
                code=code
            )
            return user

        params = {
            'redirect_uri': redirect_uri,
            'client_id':    client_id,
            'client_secret': client_secret,
            'response_type': 'code',
            'extra_params': {
                'state': state,
            }
        }
        # Forward any additional user-provided OAuth parameters (e.g. prompt,
        # login_hint, domain_hint, audience) to the authorization endpoint.
        # Keys the providers consume internally are skipped (see
        # RESERVED_OAUTH_PARAMS); scope is applied separately below via _SCOPE.
        for key, value in config.oauth_extra_params.items():
            if key not in RESERVED_OAUTH_PARAMS:
                params['extra_params'][key] = value
        if self._SCOPE is not None:
            params['scope'] = self._SCOPE
        log.debug("%s making authorize request", type(self).__name__)
        self.authorize_redirect(**params)

    async def _fetch_access_token(
        self, client_id, redirect_uri=None, client_secret=None, code=None,
        refresh_token=None, username=None, password=None, user=None
    ):
        """
        Fetches the access token.

        Parameters
        ----------
        client_id:
          The client ID
        redirect_uri:
          The redirect URI
        code:
          The response code from the server
        client_secret:
          The client secret
        refresh_token:
          A token used for refreshing the access_token
        username:
          A username
        password:
          A password
        """
        log.debug("%s making access token request.", type(self).__name__)
        params = {
            'client_id': client_id,
            **self._EXTRA_TOKEN_PARAMS
        }
        if redirect_uri:
            params['redirect_uri'] = redirect_uri
        if self._SCOPE:
            params['scope'] = ' '.join(self._SCOPE)
        if code:
            params['code'] = code
        if refresh_token:
            refreshing = True
            params['refresh_token'] = refresh_token
            params['grant_type'] = 'refresh_token'
        else:
            refreshing = False
        if client_secret:
            params['client_secret'] = client_secret
        elif username:
            params.update(username=username, password=password)
        else:
            params['code_verifier'] = self.get_code_cookie()

        http = self.get_auth_http_client()

        # Request the access token.
        req = HTTPRequest(
            self._OAUTH_ACCESS_TOKEN_URL,
            method='POST',
            body=urlparse.urlencode(params),
            headers=self._API_BASE_HEADERS
        )
        try:
            response = await http.fetch(req)
        except HTTPClientError as e:
            log.debug("%s access token request failed.", type(self).__name__)
            self._raise_error(e.response, status=401)

        if not response.body or not (body:= decode_response_body(response)):
            log.debug("%s token endpoint did not return a valid access token.", type(self).__name__)
            self._raise_error(response)

        if 'access_token' not in body:
            if refresh_token:
                log.debug("%s token endpoint did not reissue an access token.", type(self).__name__)
                return None, None, None, None
            self._raise_error(response, body, status=401)

        expires_in = _parse_expires_in(body.get('expires_in'))

        access_token, refresh_token = body['access_token'], body.get('refresh_token')
        if refreshing:
            # When refreshing the tokens we do not need to re-fetch the id_token or user info
            return None, access_token, refresh_token, expires_in

        now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
        expiry = _token_expiry(access_token, expires_in, now_ts)
        if config.oauth_refresh_tokens and not refresh_token and expiry <= now_ts:
            log.warning("OAuth login returned an expired access token and no refresh token.")
            raise HTTPError(401, "The OAuth provider returned an expired access token.")

        if id_token := body.get('id_token'):
            try:
                user = OAuthLoginHandler.set_auth_cookies(self, id_token, access_token, refresh_token, expiry=expiry)
            except HTTPError:
                pass
            else:
                log.debug("%s successfully obtained access_token and id_token.", type(self).__name__)
                return user, access_token, refresh_token, expires_in

        user_headers = dict(self._API_BASE_HEADERS)
        if self._OAUTH_USER_URL:
            if self._access_token_header:
                user_url = self._OAUTH_USER_URL
                user_headers['Authorization'] = self._access_token_header.format(
                    body['access_token']
                )
            else:
                user_url = '{}{}'.format(self._OAUTH_USER_URL, body['access_token'])

            log.debug("%s requesting OpenID userinfo.", type(self).__name__)
            try:
                user_response = await http.fetch(user_url, headers=user_headers)
                id_token = decode_response_body(user_response)
            except HTTPClientError:
                id_token = None

        if not id_token:
            log.debug(
                "%s could not fetch user information, the token endpoint did not "
                "return an id_token and no OpenID user info endpoint was provided. "
                "Attempting to code access_token to resolve user information.",
                type(self).__name__
            )
            try:
                id_token = decode_token(body['access_token'])
            except Exception:
                log.debug("%s could not decode access_token.", type(self).__name__)
                self._raise_error(response, body, status=401)

        log.debug("%s successfully obtained access_token and userinfo.", type(self).__name__)
        user = OAuthLoginHandler.set_auth_cookies(self, id_token, access_token, refresh_token, expiry=expiry)
        return user, access_token, refresh_token, expires_in

    def get_state_cookie(self):
        """Get OAuth state from cookies
        To be compared with the value in redirect URL
        """
        if self._state_cookie is None:
            self._state_cookie = (
                self.get_secure_cookie(STATE_COOKIE_NAME, max_age_days=config.oauth_expiry) or b''
            ).decode('utf8', 'replace')
            self.clear_cookie(STATE_COOKIE_NAME)
        return self._state_cookie

    def set_state_cookie(self, state):
        self.set_secure_cookie(
            STATE_COOKIE_NAME, state, expires_days=config.oauth_expiry,
            **cookie_options(self, path='/')
        )

    def get_state(self):
        # Determine root url by removing login subpath and query parameters
        root_url = self.request.uri.replace(self._login_endpoint, '').split('?')[0]
        if not root_url.endswith('/'):
            root_url += '/'
        next_url = _validate_next_url(self.get_argument('next', root_url), self)
        return _serialize_state(
            {'state_id': uuid.uuid4().hex, 'next_url': next_url or _default_next_url(self)}
        )

    def get_code(self):
        code_verifier = uuid.uuid4().hex + uuid.uuid4().hex + uuid.uuid4().hex
        hashed_code_verifier = hashlib.sha256(code_verifier.encode("utf-8")).digest()
        code_challenge = urlsafe_b64encode(hashed_code_verifier).decode("utf-8").replace("=", "")
        return code_verifier, code_challenge

    def get_code_cookie(self):
        code = (self.get_secure_cookie(CODE_COOKIE_NAME, max_age_days=config.oauth_expiry) or b'').decode('utf8', 'replace')
        self.clear_cookie(CODE_COOKIE_NAME, path='/')
        return code

    def set_code_cookie(self, code):
        self.set_secure_cookie(
            CODE_COOKIE_NAME, code, expires_days=config.oauth_expiry,
            **cookie_options(self, path='/')
        )

    async def get(self):
        log.debug("%s received login request", type(self).__name__)
        params = {
            'redirect_uri': self._redirect_uri,
            'client_id':    config.oauth_key,
        }

        # Some OAuth2 backends do not correctly return code
        next_arg = self.get_argument('next', {})
        if next_arg:
            next_arg = urlparse.parse_qs(next_arg)
            next_arg = {arg.split('?')[-1]: value for arg, value in next_arg.items()}
        code = self.get_argument('code', extract_urlparam(next_arg, 'code'))
        url_state = self.get_argument('state', extract_urlparam(next_arg, 'state'))

        # Handle authentication error
        error = self.get_argument('error', extract_urlparam(next_arg, 'error'))

        if error is not None:
            error_msg = self.get_argument(
                'error_description', extract_urlparam(next_arg, 'error_description'))
            if not error_msg:
                error_msg = error
            log.error(
                "%s failed to authenticate with following error: %s",
                type(self).__name__, error
            )
            raise HTTPError(401, error_msg, reason=error)

        # Seek the authorization
        cookie_state = self.get_state_cookie()
        if code:
            if not cookie_state or cookie_state != url_state:
                log.warning("OAuth state mismatch: %s != %s", cookie_state, url_state)
                raise HTTPError(401, "OAuth state mismatch. Please restart the authentication flow.", reason='state mismatch')

            next_url = _oauth_next_url(self, url_state)
            # For security reason, the state value (cross-site token) will be
            # retrieved from the query string.
            params.update({
                'client_secret': config.oauth_secret,
                'code':  code,
                'state': url_state
            })
            user = await self.get_authenticated_user(**params)
            if user is None:
                raise HTTPError(403, "Permissions unknown.")
            log.debug("%s authorized user, redirecting to app.", type(self).__name__)
            self.redirect(next_url)
        else:
            # Redirect for user authentication
            params['state'] = decoded_state = self.get_state()
            self.set_state_cookie(decoded_state)
            await self.get_authenticated_user(**params)

    @staticmethod
    def set_auth_cookies(handler, id_token, access_token, refresh_token=None, expires_in=None, expiry=None):
        if id_token:
            if isinstance(id_token, str):
                decoded = decode_token(id_token)
            else:
                decoded = id_token
                id_token = base64url_encode(json.dumps(id_token))
            user_key = config.oauth_jwt_user or handler._USER_KEY
            if user_key in decoded:
                user = decoded[user_key]
            else:
                log.error("%s token payload did not contain expected %r.",
                          type(handler).__name__, user_key)
                raise HTTPError(401, "OAuth token payload missing user information")
            handler.clear_cookie('is_guest', path=config.cookie_path)
            handler.set_secure_cookie('user', user, expires_days=config.oauth_expiry, **cookie_options(handler))
        else:
            user = None

        if expiry is None:
            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            expiry = _token_expiry(access_token, expires_in, now_ts)
        expiry_value = _encode_expiry(expiry, access_token)
        if state.encryption:
            access_token = state.encryption.encrypt(access_token.encode('utf-8'))
            if id_token:
                id_token = state.encryption.encrypt(id_token.encode('utf-8'))
            if refresh_token:
                refresh_token = state.encryption.encrypt(refresh_token.encode('utf-8'))
        handler.set_secure_cookie('access_token', access_token, expires_days=config.oauth_expiry, **cookie_options(handler))
        if id_token:
            handler.set_secure_cookie('id_token', id_token, expires_days=config.oauth_expiry, **cookie_options(handler))
        handler.set_secure_cookie('oauth_expiry', expiry_value, expires_days=config.oauth_expiry, **cookie_options(handler))
        if refresh_token:
            handler.set_secure_cookie('refresh_token', refresh_token, expires_days=config.oauth_expiry, **cookie_options(handler))
        if user:
            with _active_users_lock:
                state._oauth_user_overrides.pop(user, None)
        return user

    def _raise_error(self, response, body=None, status=400):
        try:
            body = body or decode_response_body(response)
        except json.decoder.JSONDecodeError:
            body = body
        provider = self.__class__.__name__.replace('LoginHandler', '')
        if response.error:
            log.error(f"{provider} OAuth provider returned a {response.error} "
                      f"error. The full response was: {body}")
        else:
            log.warning(f"{provider} OAuth provider failed to fully "
                        f"authenticate returning the following response:"
                        f"{body}.")
        if hasattr(body, "get"):
            log_message = body.get('error_description', str(body))
            reason = body.get('error', 'Unknown error')
        else:
            log_message = str(response)
            reason = 'Unknown Error'

        raise HTTPError(
            status,
            log_message=log_message,
            reason=reason
        )

    def write_error(self, status_code, **kwargs):
        _, e, _ = kwargs['exc_info']
        self.clear_all_cookies()
        self.set_header("Content-Type", 'text/html')
        if isinstance(e, HTTPError):
            error, error_msg = e.reason, e.log_message
        else:
            provider = self.__class__.__name__.replace('LoginHandler', '')
            log.error(
                f'{provider} OAuth provider encountered unexpected '
                f'error: {e}'
            )
            error, error_msg = (
                '500: Internal Server Error',
                'Server encountered unexpected problem.'
            )
        self.write(self._error_template.render(
            npm_cdn=config.npm_cdn,
            title='Panel: Authentication Error',
            error_type='Authentication Error',
            error=error,
            error_msg=HTML_SANITIZER.clean(error_msg),
            oauth_logout_link=self._OAUTH_LOGOUT_URL,
        ))


class GenericLoginHandler(OAuthLoginHandler):

    _access_token_header = 'Bearer {}'

    _EXTRA_TOKEN_PARAMS = {
        'grant_type': 'authorization_code'
    }

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        return config.oauth_extra_params.get('TOKEN_URL', os.environ.get('PANEL_OAUTH_TOKEN_URL'))

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        return config.oauth_extra_params.get('AUTHORIZE_URL', os.environ.get('PANEL_OAUTH_AUTHORIZE_URL'))

    @property
    def _OAUTH_USER_URL(self):
        return config.oauth_extra_params.get('USER_URL', os.environ.get('PANEL_OAUTH_USER_URL'))

    @property
    def _OAUTH_LOGOUT_URL(self):
        return config.oauth_extra_params.get('LOGOUT_URL', os.environ.get('PANEL_OAUTH_LOGOUT_URL'))

    @property
    def _USER_KEY(self):
        return config.oauth_extra_params.get('USER_KEY', os.environ.get('PANEL_USER_KEY', 'email'))


class PasswordLoginHandler(GenericLoginHandler):

    _EXTRA_TOKEN_PARAMS = {
        'grant_type': 'password'
    }

    def get(self):
        try:
            errormessage = self.get_argument("error")
        except Exception:
            errormessage = ""

        next_url = _validate_next_url(self.get_argument('next', None), self)
        if next_url:
            self.set_cookie("next_url", next_url, **cookie_options(self, path='/'))
        html = self._login_template.render(
            errormessage=errormessage,
            PANEL_CDN=CDN_DIST
        )
        self.write(html)

    async def post(self):
        username = self.get_argument("username", "")
        password = self.get_argument("password", "")
        user, _, _, _ = await self._fetch_access_token(
            client_id=config.oauth_key,
            redirect_uri=self._redirect_uri,
            username=username,
            password=password
        )
        next_url = _validate_next_url(self.get_cookie("next_url", _default_next_url(self)), self)
        self.redirect(next_url)


class CodeChallengeLoginHandler(GenericLoginHandler):

    async def get(self):
        code = self.get_argument("code", "")
        url_state = self.get_argument("state", "")
        redirect_uri = self._redirect_uri
        if not code or not url_state:
            self._authorize_redirect(redirect_uri)
            return

        cookie_state = self.get_state_cookie()
        if cookie_state != url_state:
            log.warning("OAuth state mismatch: %s != %s", cookie_state, url_state)
            raise HTTPError(400, "OAuth state mismatch")

        next_url = _oauth_next_url(self, url_state)
        user = await self.get_authenticated_user(redirect_uri, config.oauth_key, url_state, code=code)
        if user is None:
            raise HTTPError(403)
        log.debug("%s authorized user, redirecting to app.", type(self).__name__)
        self.redirect(next_url)

    def _authorize_redirect(self, redirect_uri):
        state = self.get_state()
        self.set_state_cookie(state)
        code_verifier, code_challenge = self.get_code()
        self.set_code_cookie(code_verifier)
        params = {
            "client_id": config.oauth_key,
            "response_type": "code",
            "scope": ' '.join(self._SCOPE),
            "state": state,
            "response_mode": "query",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri
        }
        for key, value in config.oauth_extra_params.items():
            if key not in RESERVED_OAUTH_PARAMS:
                params[key] = value
        query_params = urlparse.urlencode(params)
        self.redirect(f"{self._OAUTH_AUTHORIZE_URL}?{query_params}")


class AnyOAuthLoginHandler(CodeChallengeLoginHandler):
    """AnyOAuth OpenID Connect Authentication

    Register an OAuth/OIDC application at https://anyoauth.com to obtain the
    client ID and secret. Optionally set ``provider`` in
    ``config.oauth_extra_params`` to choose an upstream provider.
    """

    _OAUTH_ACCESS_TOKEN_URL = 'https://api.anyoauth.com/oidc/token'
    _OAUTH_AUTHORIZE_URL = 'https://api.anyoauth.com/authorize'
    _OAUTH_USER_URL = 'https://api.anyoauth.com/userinfo'
    _OAUTH_LOGOUT_URL = 'https://api.anyoauth.com/oidc/logout'

    _access_token_header = 'Bearer {}'

    _USER_KEY = 'sub'


class GithubLoginHandler(OAuthLoginHandler):
    """GitHub OAuth2 Authentication
    To authenticate with GitHub, first register your application at
    https://github.com/settings/applications/new to get the client ID and
    secret.
    """

    _OAUTH_ACCESS_TOKEN_URL = 'https://github.com/login/oauth/access_token'
    _OAUTH_AUTHORIZE_URL = 'https://github.com/login/oauth/authorize'
    _OAUTH_USER_URL = 'https://api.github.com/user'
    _OAUTH_LOGOUT_URL = ''

    _access_token_header = 'token {}'

    _USER_KEY = 'login'


class BitbucketLoginHandler(OAuthLoginHandler):

    _API_BASE_HEADERS = {
        "Accept": "application/json",
    }

    _OAUTH_ACCESS_TOKEN_URL = "https://bitbucket.org/site/oauth2/access_token"
    _OAUTH_AUTHORIZE_URL = "https://bitbucket.org/site/oauth2/authorize"
    _OAUTH_USER_URL = "https://api.bitbucket.org/2.0/user?access_token="
    _OAUTH_LOGOUT_URL = ""

    _USER_KEY = 'username'


class Auth0Handler(OAuthLoginHandler):

    _access_token_header = 'Bearer {}'

    _OAUTH_ACCESS_TOKEN_URL_ = 'https://{0}.auth0.com/oauth/token'
    _OAUTH_AUTHORIZE_URL_ = 'https://{0}.auth0.com/authorize'
    _OAUTH_USER_URL_ = 'https://{0}.auth0.com/userinfo'
    _OAUTH_LOGOUT_URL_ = 'https://{0}.auth0.com/v2/logout?client_id={1}&returnTo={2}'

    _USER_KEY = 'email'

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        url = config.oauth_extra_params.get('subdomain', 'example')
        return self._OAUTH_ACCESS_TOKEN_URL_.format(url)

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        url = config.oauth_extra_params.get('subdomain', 'example')
        return self._OAUTH_AUTHORIZE_URL_.format(url)

    @property
    def _OAUTH_USER_URL(self):
        url = config.oauth_extra_params.get('subdomain', 'example')
        return self._OAUTH_USER_URL_.format(url)

    @property
    def _OAUTH_LOGOUT_URL(self):
        subdomain = config.oauth_extra_params.get('subdomain', 'example')
        client_id = config.oauth_key
        return_to = f'{external_url(self)}/logout'
        return self._OAUTH_LOGOUT_URL_.format(subdomain, client_id, return_to)


class GitLabLoginHandler(OAuthLoginHandler):

    _API_BASE_HEADERS = {
        'Accept': 'application/json',
    }

    _EXTRA_TOKEN_PARAMS = {
        'grant_type': 'authorization_code'
    }

    _OAUTH_ACCESS_TOKEN_URL_ = 'https://{0}/oauth/token'
    _OAUTH_AUTHORIZE_URL_ = 'https://{0}/oauth/authorize'
    _OAUTH_USER_URL_ = 'https://{0}/api/v4/user'
    _OAUTH_LOGOUT_URL_ = ''

    _access_token_header = 'Bearer {}'

    _USER_KEY = 'username'

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        url = config.oauth_extra_params.get('url', 'gitlab.com')
        return self._OAUTH_ACCESS_TOKEN_URL_.format(url)

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        url = config.oauth_extra_params.get('url', 'gitlab.com')
        return self._OAUTH_AUTHORIZE_URL_.format(url)

    @property
    def _OAUTH_USER_URL(self):
        url = config.oauth_extra_params.get('url', 'gitlab.com')
        return self._OAUTH_USER_URL_.format(url)

    @property
    def _OAUTH_LOGOUT_URL(self):
        return self._OAUTH_LOGOUT_URL_.format(**config.oauth_extra_params)


class AzureAdLoginHandler(OAuthLoginHandler):

    _API_BASE_HEADERS = {
        'Accept': 'application/json',
        'User-Agent': 'Tornado OAuth'
    }

    _OAUTH_ACCESS_TOKEN_URL_ = 'https://login.microsoftonline.com/{tenant}/oauth2/token'
    _OAUTH_AUTHORIZE_URL_ = 'https://login.microsoftonline.com/{tenant}/oauth2/authorize'
    _OAUTH_USER_URL_ = ''
    _OAUTH_LOGOUT_URL_ = ''

    _USER_KEY = 'unique_name'

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        tenant = os.environ.get('AAD_TENANT_ID', config.oauth_extra_params.get('tenant', 'common'))
        return self._OAUTH_ACCESS_TOKEN_URL_.format(tenant=tenant)

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        tenant = os.environ.get('AAD_TENANT_ID', config.oauth_extra_params.get('tenant', 'common'))
        return self._OAUTH_AUTHORIZE_URL_.format(tenant=tenant)

    @property
    def _OAUTH_USER_URL(self):
        return self._OAUTH_USER_URL_.format(**config.oauth_extra_params)

    @property
    def _OAUTH_LOGOUT_URL(self):
        return self._OAUTH_LOGOUT_URL_.format(**config.oauth_extra_params)


class AzureAdV2LoginHandler(OAuthLoginHandler):

    _API_BASE_HEADERS = {
        'Accept': 'application/json',
        'User-Agent': 'Tornado OAuth'
    }

    _OAUTH_ACCESS_TOKEN_URL_ = 'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token'
    _OAUTH_AUTHORIZE_URL_ = 'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize'
    _OAUTH_USER_URL_ = ''
    _OAUTH_LOGOUT_URL_ = ''

    _USER_KEY = 'email'

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        tenant = os.environ.get('AAD_TENANT_ID', config.oauth_extra_params.get('tenant', 'common'))
        return self._OAUTH_ACCESS_TOKEN_URL_.format(tenant=tenant)

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        tenant = os.environ.get('AAD_TENANT_ID', config.oauth_extra_params.get('tenant', 'common'))
        return self._OAUTH_AUTHORIZE_URL_.format(tenant=tenant)

    @property
    def _OAUTH_USER_URL(self):
        return self._OAUTH_USER_URL_.format(**config.oauth_extra_params)

    @property
    def _OAUTH_LOGOUT_URL(self):
        return self._OAUTH_LOGOUT_URL_.format(**config.oauth_extra_params)


class OktaLoginHandler(OAuthLoginHandler):
    """Okta OAuth2 Authentication

    To authenticate with Okta you first need to set up and configure
    in the Okta developer console.
    """

    _EXTRA_TOKEN_PARAMS = {
        'grant_type':    'authorization_code',
        'response_type': 'code,token,id_token'
    }

    _OAUTH_ACCESS_TOKEN_URL_ = 'https://{0}/oauth2/{1}/v1/token'
    _OAUTH_ACCESS_TOKEN_URL__ = 'https://{0}/oauth2/v1/token'
    _OAUTH_AUTHORIZE_URL_ = 'https://{0}/oauth2/{1}/v1/authorize'
    _OAUTH_AUTHORIZE_URL__ = 'https://{0}/oauth2/v1/authorize'
    _OAUTH_USER_URL_ = 'https://{0}/oauth2/{1}/v1/userinfo?access_token='
    _OAUTH_USER_URL__ = 'https://{0}/oauth2/v1/userinfo?access_token='
    _OAUTH_LOGOUT_URL_ = ''
    _OAUTH_LOGOUT_URL__ = ''

    _USER_KEY = 'email'

    @property
    def _OAUTH_ACCESS_TOKEN_URL(self):
        url = config.oauth_extra_params.get('url', 'okta.com')
        server = config.oauth_extra_params.get('server', 'default')
        if server:
            return self._OAUTH_ACCESS_TOKEN_URL_.format(url, server)
        else:
            return self._OAUTH_ACCESS_TOKEN_URL__.format(url)

    @property
    def _OAUTH_AUTHORIZE_URL(self):
        url = config.oauth_extra_params.get('url', 'okta.com')
        server = config.oauth_extra_params.get('server', 'default')
        if server:
            return self._OAUTH_AUTHORIZE_URL_.format(url, server)
        else:
            return self._OAUTH_AUTHORIZE_URL__.format(url)

    @property
    def _OAUTH_USER_URL(self):
        url = config.oauth_extra_params.get('url', 'okta.com')
        server = config.oauth_extra_params.get('server', 'default')
        if server:
            return self._OAUTH_USER_URL_.format(url, server)
        else:
            return self._OAUTH_USER_URL__.format(url, server)

    @property
    def _OAUTH_LOGOUT_URL(self):
        url = config.oauth_extra_params.get('url', 'okta.com')
        server = config.oauth_extra_params.get('server', 'default')
        if server:
            return self._OAUTH_LOGOUT_URL_.format(url, server)
        else:
            return self._OAUTH_LOGOUT_URL__.format(url, server)


class GoogleLoginHandler(OAuthLoginHandler):

    _API_BASE_HEADERS = {
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"
    }
    _DEFAULT_SCOPES = ['openid', 'email', 'profile']
    _OAUTH_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    _OAUTH_ACCESS_TOKEN_URL = "https://accounts.google.com/o/oauth2/token"
    _USER_KEY = 'email'
    _OAUTH_LOGOUT_URL = ''


class BasicLoginHandler(RequestHandler):

    _login_endpoint = '/login'

    _login_template = BASIC_LOGIN_TEMPLATE

    def get(self):
        try:
            errormessage = self.get_argument("error")
        except Exception:
            errormessage = ""
        next_url = _validate_next_url(self.get_argument('next', _default_next_url(self)), self)
        if next_url:
            self.set_cookie("next_url", next_url, **cookie_options(self, path='/'))
        html = self._login_template.render(
            login_endpoint=self._login_endpoint,
            errormessage=errormessage,
            PANEL_CDN=CDN_DIST
        )
        self.write(html)

    def _validate(self, username, password):
        if 'basic_auth' in state._server_config.get(self.application, {}):
            auth_info = state._server_config[self.application]['basic_auth']
        else:
            auth_info = config.basic_auth
        if isinstance(auth_info, str) and os.path.isfile(auth_info):
            with open(auth_info, encoding='utf-8') as auth_file:
                auth_info = json.loads(auth_file.read())
        if isinstance(auth_info, dict):
            if username not in auth_info:
                return False
            return password == auth_info[username]
        elif password == auth_info:
            return True
        return False

    def post(self):
        username = self.get_argument("username", "")
        password = self.get_argument("password", "")
        auth = self._validate(username, password)
        if auth:
            self.set_current_user(username)
            next_url = _validate_next_url(self.get_cookie("next_url", _default_next_url(self)), self)
            self.redirect(next_url)
        else:
            # A query-only reference resolves against the login page the
            # browser is on, whatever path the proxy serves it under.
            self.redirect("?error=" + tornado.escape.url_escape("Invalid username or password!"))

    def set_current_user(self, user):
        if not user:
            self.clear_cookie("is_guest", path=config.cookie_path)
            self.clear_cookie("user", path=config.cookie_path)
            return
        self.clear_cookie("is_guest", path=config.cookie_path)
        self.set_secure_cookie("user", user, expires_days=config.oauth_expiry, **cookie_options(self))
        id_token = base64url_encode(json.dumps({'user': user}))
        if state.encryption:
            id_token = state.encryption.encrypt(id_token.encode('utf-8'))
        self.set_secure_cookie('id_token', id_token, expires_days=config.oauth_expiry, **cookie_options(self))


class LogoutHandler(tornado.web.RequestHandler):

    _login_endpoint = '/login'

    _logout_template = LOGOUT_TEMPLATE

    def get(self):
        for cookie in ('user', 'id_token', 'access_token', 'refresh_token', 'oauth_expiry'):
            self.clear_cookie(cookie, path=config.cookie_path)
        self.clear_cookie(STATE_COOKIE_NAME)
        html = self._logout_template.render(
            PANEL_CDN=CDN_DIST,
            LOGIN_ENDPOINT=self._login_endpoint
        )
        self.write(html)


class BasicAuthProvider(AuthProvider):
    """
    An AuthProvider which serves a simple login and logout page.
    """

    def __init__(
        self, login_endpoint=None, logout_endpoint=None,
        login_template=None, logout_template=None, error_template=None,
        guest_endpoints=None
    ):
        if error_template is None:
            self._error_template = ERROR_TEMPLATE
        else:
            with open(error_template, encoding='utf-8') as f:
                self._error_template = _env.from_string(f.read())
        if logout_template is None:
            self._logout_template = LOGOUT_TEMPLATE
        else:
            with open(logout_template, encoding='utf-8') as f:
                self._logout_template = _env.from_string(f.read())
        if login_template is None:
            self._login_template = BASIC_LOGIN_TEMPLATE
        else:
            with open(login_template, encoding='utf-8') as f:
                self._login_template = _env.from_string(f.read())
        self._login_endpoint = login_endpoint or '/login'
        self._logout_endpoint = logout_endpoint or '/logout'
        self._guest_endpoints = guest_endpoints or []
        if guest_endpoints and not config.oauth_guest_endpoints:
            config.oauth_guest_endpoints = guest_endpoints  # type: ignore

        super().__init__()
        # Track users before application callbacks, but only until state.reset().
        state._on_session_created.insert(0, self._on_session_created)

    def _on_session_created(self, session_context) -> None:
        self._add_user(session_context)
        session_context._document.on_session_destroyed(self._remove_user)

    @staticmethod
    def _session_user(session_context) -> str | None:
        request = session_context.request
        if request is None:
            return None
        return 'guest' if state._is_guest(request) else state._signed_user(request.cookies)

    def _add_user(self, session_context) -> None:
        if user := self._session_user(session_context):
            with _active_users_lock:
                state._active_users.setdefault(user, set()).add(session_context.id)

    def _remove_user(self, session_context) -> str | None:
        """
        Removes the session from the user's active sessions and returns
        the user if it was their last one.
        """
        user = self._session_user(session_context)
        if not user:
            return None
        with _active_users_lock:
            if not (sessions := state._active_users.get(user)):
                return None
            sessions.discard(session_context.id)
            if sessions:
                return None
            del state._active_users[user]
            return user

    def _allow_guest(self, uri):
        if config.oauth_optional and not (uri == self._login_endpoint or '?code=' in uri):
            return True
        path = uri.split('?', 1)[0]
        return any(self._guest_endpoint_covers(gep, path) for gep in self._guest_endpoints)

    @staticmethod
    def _guest_endpoint_covers(gep, path):
        # Only a trailing `/*` opts the endpoint into covering the paths below it,
        # because a guest endpoint is an entry on an auth bypass list.
        gep = gep.split('?', 1)[0]
        subtree = gep.endswith('/*')
        gep = gep.rstrip('*').rstrip('/')
        if not gep:
            # The root endpoint covers the root app and its websocket only
            return path in ('/', '/ws')
        return path == gep or path == gep + '/ws' or (subtree and path.startswith(gep + '/'))

    @property
    def get_user(self):
        def get_user(request_handler):
            user = request_handler.get_secure_cookie("user", max_age_days=config.oauth_expiry)
            if user:
                user = user.decode('utf-8')
            elif self._allow_guest(request_handler.request.uri):
                user = "guest"
                for cookie in AUTH_COOKIES:
                    request_handler.request.cookies.pop(cookie, None)
                guest = request_handler.create_signed_value("is_guest", "1").decode('utf-8')
                request_handler.request.cookies["is_guest"] = guest
                if not is_websocket(request_handler):
                    request_handler.set_cookie(
                        "is_guest", guest, expires_days=config.oauth_expiry,
                        **cookie_options(request_handler)
                    )

            return user
        return get_user

    @property
    def login_url(self):
        return self._login_endpoint

    @property
    def login_handler(self):
        BasicLoginHandler._login_endpoint = self._login_endpoint
        BasicLoginHandler._login_template = self._login_template
        return BasicLoginHandler

    @property
    def logout_url(self):
        return self._logout_endpoint

    @property
    def logout_handler(self):
        if self._logout_template:
            LogoutHandler._logout_template = self._logout_template
        LogoutHandler._login_endpoint = self._login_endpoint
        return LogoutHandler


class OAuthProvider(BasicAuthProvider):
    """
    An AuthProvider using specific OAuth implementation selected via
    the global config.oauth_provider configuration.
    """

    @property
    def get_user(self):
        return None

    @property
    def get_user_async(self):
        async def get_user(handler):
            user = super(OAuthProvider, self).get_user(handler)
            # Guests share one name, so tokens refreshed for one guest
            # must never be stored where every other guest would read them.
            if not config.oauth_refresh_tokens or user is None or user == 'guest':
                return user

            # Try to obtain user oauth overrides from WS headers
            # in case the HTTP handler refreshed tokens
            is_ws = is_websocket(handler)
            user_data = None
            if is_ws and 'Sec-Websocket-Protocol' in handler.request.headers:
                protocol_header = handler.request.headers['Sec-Websocket-Protocol']
                _, token = protocol_header.split(', ')
                payload = get_token_payload(token)
                user_data = _decode_user_data(payload.get('oauth_user_data'), user)

            with _active_users_lock:
                user_state = state._oauth_user_overrides.get(user)
                if user_data is not None and user_state != {}:
                    state._oauth_user_overrides[user] = user_state = user_data

            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            if user_state is not None:
                if user_state == {}:
                    user_state = await self._wait_for_refresh(user)
                if user_state is None:
                    log.debug("Token refresh failed, forcing user to reauthenticate.")
                    return
                access_token = user_state['access_token']
            else:
                access_cookie = handler.get_secure_cookie('access_token', max_age_days=config.oauth_expiry)
                if not access_cookie:
                    log.debug("No access token available, forcing user to reauthenticate.")
                    return
                access_token = state._decrypt_cookie(access_cookie)

            expiry = _jwt_expiry(access_token)
            # Server state and signed websocket handoffs carry the token and expiry together.
            if expiry is None and user_state is not None and user_state.get('expiry') is not None:
                try:
                    expiry = float(user_state['expiry'])
                except (TypeError, ValueError, OverflowError):
                    expiry = None

            if expiry is None:
                expiry_cookie = handler.get_secure_cookie('oauth_expiry', max_age_days=config.oauth_expiry)
                expiry = _decode_expiry(expiry_cookie, access_token)
                if expiry is None:
                    # Login always records an expiry, so a missing or
                    # mismatched one must not keep the session alive.
                    log.debug("access_token expiry cannot be determined, treating it as expired.")
                    expiry = 0

            if user_state is not None:
                refresh_token = user_state['refresh_token']
            else:
                refresh_cookie = handler.get_secure_cookie('refresh_token', max_age_days=config.oauth_expiry)
                if refresh_cookie:
                    refresh_token = state._decrypt_cookie(refresh_cookie)
                else:
                    refresh_token = None

            if expiry > now_ts:
                log.debug("Fully authenticated and tokens still valid.")
                if is_ws and refresh_token:
                    self._schedule_refresh(expiry, user, refresh_token, handler.application, handler.request)
                if user_state is not None:
                    OAuthLoginHandler.set_auth_cookies(
                        handler, None, access_token, refresh_token, expiry=expiry
                    )
                return user

            # A refresh token that is not a JWT does not expire
            if refresh_token and (refresh_expiry := _jwt_expiry(refresh_token)) is not None:
                if refresh_expiry < now_ts:
                    refresh_token = None

            if refresh_token is None:
                handler.clear_cookie('state')
                log.debug("%s access_token is expired and refresh_token not available, forcing user to reauthenticate.", type(self).__name__)
                return

            log.debug("access_token has expired, %s using refresh_token to obtain new tokens.", type(self).__name__)
            access_token, refresh_token, expiry = await self._scheduled_refresh(
                user, refresh_token, handler.application, handler.request,
                reschedule=is_ws
            )
            if access_token is None:
                # Refresh failed, user needs to fully reauthenticate
                return

            OAuthLoginHandler.set_auth_cookies(
                handler, None, access_token, refresh_token, expiry=expiry
            )
            return user
        return get_user

    @property
    def login_handler(self):
        handler = AUTH_PROVIDERS[config.oauth_provider]
        if self._error_template:
            handler._error_template = self._error_template
        handler._login_template = self._login_template
        handler._login_endpoint = self._login_endpoint
        return handler

    def _remove_user(self, session_context):
        user = super()._remove_user(session_context)
        return user if user and self._cleanup_inactive_user(user) else None

    def _cleanup_inactive_user(self, user: str) -> bool:
        with _active_users_lock:
            if state._active_users.get(user):
                return False
            # An empty override means a refresh is in progress.
            if state._oauth_user_overrides.get(user):
                state._oauth_user_overrides.pop(user, None)
            return True

    def _schedule_refresh(self, expiry_ts, user, refresh_token, application, request):
        # A websocket that creates its session authenticates before the
        # session exists, so liveness is only checked when the refresh runs.
        now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
        expiry_seconds = expiry_ts - now_ts - 60
        try:
            expiry_date = dt.datetime.now() + dt.timedelta(seconds=expiry_seconds) # schedule_task is in local TZ
        except OverflowError:
            log.warning("OAuth token expiry is too far in the future to schedule a refresh.")
            return

        async def refresh_cb():
            # The task may have been scheduled while the user had an active
            # session but only fire after they have since disconnected, so
            # re-check liveness at execution time rather than schedule time.
            if self._cleanup_inactive_user(user):
                return
            await self._scheduled_refresh(user, refresh_token, application, request)

        if expiry_seconds <= 0:
            log.debug("%s token expired unexpectedly, refreshing immediately.", type(self).__name__)
            state.execute(refresh_cb)
            return
        log.debug("%s scheduling token refresh in %d seconds", type(self).__name__, expiry_seconds)
        task = f'{user}-refresh-access-tokens'
        try:
            state.cancel_task(task)
        except KeyError:
            pass
        finally:
            state.schedule_task(task, refresh_cb, at=expiry_date)

    async def _scheduled_refresh(self, user, refresh_token, application, request, reschedule=True):
        user_state = await self._refresh_access_token(user, refresh_token, application, request)
        if not user_state:
            return None, None, None
        access_token, refresh_token = user_state['access_token'], user_state['refresh_token']
        expiry = user_state.get('expiry')
        if expiry is None:
            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            expiry = _token_expiry(access_token, None, now_ts)
        if reschedule:
            self._schedule_refresh(expiry, user, refresh_token, application, request)
        return access_token, refresh_token, expiry

    @staticmethod
    async def _wait_for_refresh(user):
        while (user_state := state._oauth_user_overrides.get(user)) == {}:
            await asyncio.sleep(0.1)
        return user_state

    async def _refresh_access_token(self, user, refresh_token, application, request):
        pending: dict[str, t.Any] = {}
        with _active_users_lock:
            user_state = state._oauth_user_overrides.get(user)
            if user_state:
                refresh_token = user_state['refresh_token']
            refreshing = user_state == {}
            if not refreshing:
                state._oauth_user_overrides[user] = pending
        if refreshing:
            return await self._wait_for_refresh(user)

        result = None
        try:
            log.debug("%s refreshing tokens", type(self).__name__)
            auth_handler = self.login_handler(application=application, request=request)
            _, access_token, new_refresh_token, expires_in = await auth_handler._fetch_access_token(
                client_id=config.oauth_key,
                client_secret=config.oauth_secret,
                refresh_token=refresh_token,
                user=user
            )
            if not access_token:
                log.debug("%s failed to refresh access_token", type(self).__name__)
                return None
            log.debug("%s successfully refreshed access_token", type(self).__name__)
            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            expiry = _token_expiry(access_token, expires_in, now_ts)
            if expiry <= now_ts:
                log.debug("%s refreshed access_token is already expired", type(self).__name__)
                return None
            result = {
                'access_token': access_token,
                # Providers that don't rotate refresh tokens omit a new one
                'refresh_token': new_refresh_token or refresh_token,
                'expiry': expiry
            }
        finally:
            with _active_users_lock:
                # A fresh login may have superseded this refresh.
                if state._oauth_user_overrides.get(user) is not pending:
                    result = None
                elif result is None:
                    state._oauth_user_overrides.pop(user, None)
                else:
                    state._oauth_user_overrides[user] = result
        return result


class PAMLoginHandler(BasicLoginHandler):
    """
    A LoginHandler that authenticates users via PAM.
    """

    def _validate(self, username, password):
        try:
            import pamela
        except ImportError as e:
            log.error(
                "PAM authentication requires the pamela package. Please install it with e.g. 'pip install pamela'"
            )
            raise e
        try:
            pamela.authenticate(username, password)
        except pamela.PAMError:
            return False
        return True


AUTH_PROVIDERS = {
    'anyoauth': AnyOAuthLoginHandler,
    'auth0': Auth0Handler,
    'azure': AzureAdLoginHandler,
    'azurev2': AzureAdV2LoginHandler,
    'bitbucket': BitbucketLoginHandler,
    'generic': GenericLoginHandler,
    'google': GoogleLoginHandler,
    'github': GithubLoginHandler,
    'gitlab': GitLabLoginHandler,
    'okta': OktaLoginHandler,
    'password': PasswordLoginHandler,
    'auth_code': CodeChallengeLoginHandler,
    'pam': PAMLoginHandler,
}

# Populate AUTH Providers from external extensions
for entry_point in entry_points_for('panel.auth'):
    AUTH_PROVIDERS[entry_point.name] = entry_point.load()

config.param.objects(False)['_oauth_provider'].objects = list(AUTH_PROVIDERS.keys())
