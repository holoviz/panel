"""
Utilities for creating bokeh Server instances.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import inspect
import json
import logging
import os
import pathlib
import re
import signal
import sys
import threading
import time
import typing as t
import uuid

from functools import partial, wraps
from html import escape
from urllib.parse import urlparse

import bokeh
import param
import tornado

# Bokeh imports
from bokeh.core.json_encoder import serialize_json
from bokeh.core.templates import AUTOLOAD_JS, FILE, MACROS
from bokeh.core.validation import silence
from bokeh.core.validation.warnings import EMPTY_LAYOUT
from bokeh.embed.bundle import Script
from bokeh.embed.elements import script_for_render_items
from bokeh.embed.util import RenderItem
from bokeh.embed.wrappers import wrap_in_script_tag
from bokeh.protocol.exceptions import ProtocolError
from bokeh.server.contexts import _RequestProxy as BkRequestProxy
from bokeh.server.server import Server as BokehServer
from bokeh.server.urls import per_app_patterns, toplevel_patterns
from bokeh.server.util import check_allowlist
from bokeh.server.views.auth_request_handler import AuthRequestHandler
from bokeh.server.views.autoload_js_handler import (
    AutoloadJsHandler as BkAutoloadJsHandler,
)
from bokeh.server.views.doc_handler import DocHandler as BkDocHandler
from bokeh.server.views.metadata_handler import (
    MetadataHandler as BkMetadataHandler,
)
from bokeh.server.views.root_handler import RootHandler as BkRootHandler
from bokeh.server.views.static_handler import StaticHandler
from bokeh.server.views.ws import WSHandler as BkWSHandler
from bokeh.settings import settings as bk_settings
from bokeh.util.serialization import make_id
from bokeh.util.token import (
    check_token_signature, generate_jwt_token, generate_session_id,
    get_session_id, get_token_payload,
)
# Tornado imports
from tornado.ioloop import IOLoop
from tornado.web import (
    HTTPError, RequestHandler, StaticFileHandler, authenticated,
)
from tornado.wsgi import WSGIContainer

# Internal imports
from ..config import config
from ..util import HTML_SANITIZER, edit_readonly, fullpath
from ..util.warnings import warn
from .application import build_applications
from .document import (  # noqa
    _cleanup_doc, init_doc, unlocked, with_lock,
)
from .liveness import LivenessHandler
from .loading import LOADING_INDICATOR_CSS_CLASS
from .logging import LOG_SESSION_CREATED
from .reload import record_modules
from .resources import (
    BASE_TEMPLATE, CDN_DIST, COMPONENT_PATH, DIST_DIR, ERROR_TEMPLATE,
    LOCAL_DIST, Resources, _env, bundle_resources, patch_model_css,
    resolve_custom_path,
)
from .session import generate_session
from .state import set_curdoc, state
from .threads import StoppableThread

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bokeh.application.application import (
        Application as BkApplication, SessionContext,
    )
    from bokeh.core.types import ID
    from bokeh.document.document import DocJson
    from bokeh.embed.bundle import Bundle
    from bokeh.server.session import ServerSession
    from jinja2 import Template

    from .application import TViewableFuncOrPath
    from .location import Location

    class TokenPayload(t.TypedDict):
        headers: dict[str, t.Any]
        cookies: dict[str, t.Any]
        arguments: dict[str, t.Any]


#---------------------------------------------------------------------
# Private API
#---------------------------------------------------------------------

INDEX_HTML = os.path.join(os.path.dirname(__file__), '..', '_templates', "index.html")
DEFAULT_TITLE = "Panel Application"
_PATH_TEMPLATE_PATTERN = re.compile(
    r'^\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::(?P<converter>str|path|int|float|uuid))?\}$'
)
_PATH_TEMPLATE_CONVERTERS = {
    'str': r'[^/]+',
    'path': r'.*',
    'int': r'[+-]?[0-9]+',
    'float': r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',
    'uuid': r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
}
_MAX_ROUTE_PARAMS = 32
_MAX_ROUTE_PARAM_KEY_CHARS = 128
_MAX_ROUTE_PARAM_VALUE_CHARS = 1024
_MAX_APP_PATH_CHARS = 2048


def _has_prefix_boundary(path: str, prefix: str) -> bool:
    if path == prefix:
        return True
    if prefix == '/':
        return path.startswith('/')
    return path.startswith(prefix + '/')


def _strip_prefixed_path(path: str, prefix: str) -> str:
    if not prefix:
        return path
    if _has_prefix_boundary(path, prefix):
        stripped = path[len(prefix):]
        return stripped or '/'
    return path


def _sanitize_route_context(
    route_params: dict[str, t.Any], app_path: str | None
) -> tuple[dict[str, str], str | None]:
    sanitized_params: dict[str, str] = {}
    for i, (key, value) in enumerate(route_params.items()):
        if i >= _MAX_ROUTE_PARAMS:
            break
        sanitized_key = str(key)[:_MAX_ROUTE_PARAM_KEY_CHARS]
        sanitized_value = str(value)[:_MAX_ROUTE_PARAM_VALUE_CHARS]
        sanitized_params[sanitized_key] = sanitized_value
    sanitized_app_path = None if app_path is None else str(app_path)[:_MAX_APP_PATH_CHARS]
    return sanitized_params, sanitized_app_path


def _validate_token_for_resign(token: str, secret_key: bytes | None, signed: bool) -> tuple[dict[str, t.Any], str, int]:
    if not check_token_signature(token, secret_key=secret_key, signed=signed):
        raise RuntimeError("Token signature validation failed before websocket re-sign.")
    payload = dict(get_token_payload(token))
    expiry = int(payload.get('session_expiry', 0) or 0)
    now = int(time.time())
    if expiry and expiry <= now:
        raise RuntimeError("Token expired before websocket re-sign.")
    expires_in = max(1, expiry - now) if expiry else 300
    return payload, get_session_id(token), expires_in

def _origin_url(url: str) -> str:
    if url.startswith("http"):
        url = url.split("//")[1]
    return url

def _server_url(url: str, port: int) -> str:
    if url.startswith("http"):
        return f"{url.rsplit(':', 1)[0]}:{port}/"
    else:
        return f"http://{url.split(':')[0]}:{port}/"


def _path_template_to_tornado_route(route: str) -> str:
    """
    Convert FastAPI-style route templates into Tornado-compatible regex routes.
    """
    if route == '/' or ('{' not in route and '}' not in route):
        return route
    segments = route.lstrip('/').split('/')
    converted_segments = []
    found_template = False
    for segment in segments:
        match = _PATH_TEMPLATE_PATTERN.fullmatch(segment)
        if match:
            found_template = True
            converter = match.group('converter') or 'str'
            converted_segments.append(
                f"(?P<{match.group('name')}>{_PATH_TEMPLATE_CONVERTERS[converter]})"
            )
            continue
        if '{' in segment or '}' in segment:
            raise ValueError(
                f"Invalid path template segment {segment!r} in route {route!r}."
            )
        converted_segments.append(re.escape(segment))
    if not found_template:
        return route
    return '/' + '/'.join(converted_segments)

_tasks: set = set()

def async_execute(func: Callable[..., None]) -> None:
    """
    Wrap async event loop scheduling to ensure that with_lock flag
    is propagated from function to partial wrapping it.
    """
    if not state.curdoc or not state.curdoc.session_context:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        # Avoid creating IOLoop if one is not already associated
        # with the asyncio loop or we're on a child thread
        if hasattr(IOLoop, '_ioloop_for_asyncio') and loop in IOLoop._ioloop_for_asyncio:
            ioloop = IOLoop._ioloop_for_asyncio[loop]
        elif threading.current_thread() is not threading.main_thread():
            ioloop = IOLoop.current()
        else:
            ioloop = None
        wrapper = state._handle_exception_wrapper(func)
        if loop.is_running():
            if ioloop is None:
                task = asyncio.ensure_future(wrapper())
                _tasks.add(task)
                task.add_done_callback(_tasks.discard)
            else:
                ioloop.add_callback(wrapper)
        else:
            loop.run_until_complete(wrapper())
        return

    if isinstance(func, partial) and hasattr(func.func, 'lock'):
        unlock = not func.func.lock # type: ignore
    else:
        unlock = not getattr(func, 'lock', False)
    curdoc = state.curdoc
    @wraps(func)
    async def wrapped(*args, **kw):
        with set_curdoc(curdoc):
            try:
                return await func(*args, **kw)
            except Exception as e:
                state._handle_exception(e)
    if unlock:
        wrapped.nolock = True # type: ignore
    state.curdoc.add_next_tick_callback(wrapped)  # type: ignore[arg-type]

param.parameterized.async_executor = async_execute

def _initialize_session_info(session_context: SessionContext):
    from ..config import config
    session_id = session_context.id
    sessions = state.session_info['sessions']
    history = -1 if config._admin else config.session_history
    if not config._admin and (history == 0 or session_id in sessions):
        return

    state.session_info['total'] += 1
    if history > 0 and len(sessions) >= history:
        old_history = list(sessions.items())
        sessions = dict(old_history[-(history-1):])
        state.session_info['sessions'] = sessions
    request = session_context.request
    user_agent = request.headers.get('User-Agent') if request else None
    sessions[session_id] = {
        'launched': dt.datetime.now().timestamp(),
        'started': None,
        'rendered': None,
        'ended': None,
        'user_agent': user_agent
    }
    state.param.trigger('session_info')

state._on_session_created_internal.append(_initialize_session_info)


def bind_request_user(request: t.Any, user: t.Any) -> None:
    """
    Records the user a request was authenticated as on the request, so
    that a session it creates is bound to that user.
    """
    # Only plain identifiers can be compared across requests, a provider
    # returning another kind of object leaves its sessions unbound.
    if isinstance(user, (str, bytes)):
        request._panel_session_user = user


def session_user_allowed(session: ServerSession, request: t.Any) -> bool:
    """
    Whether a request may connect to a session, i.e. it is authenticated
    as the user whose request created the session. Sessions created without
    an authenticated user, e.g. when authentication is not configured, are
    not bound to a user.
    """
    session_context = session.document.session_context
    owner = getattr(session_context and session_context.request, '_panel_session_user', None)
    return owner is None or owner == getattr(request, '_panel_session_user', None)


def _bind_handler_user(handler: t.Any) -> None:
    provider = handler.application.auth_provider
    if provider.get_user is not None or provider.get_user_async is not None:
        bind_request_user(handler.request, handler.current_user)


async def _get_owned_session(handler: t.Any, get_session: t.Callable[[], t.Awaitable[ServerSession]]) -> ServerSession:
    sanitize_token_argument(handler.application, handler.application_context, handler.request)
    session = await get_session()
    if not session_user_allowed(session, handler.request):
        raise HTTPError(403, reason='Not authorized to access this session')
    return session

#---------------------------------------------------------------------
# Bokeh patches
#---------------------------------------------------------------------

def html_page_for_render_items(
    bundle: Bundle | tuple[str, str], docs_json: dict[ID, DocJson],
    render_items: list[RenderItem], title: str, template: Template | str | None = None,
    template_variables: dict[str, t.Any] = {}
) -> str:
    """
    Render an HTML page from a template and Bokeh render items.

    Parameters
    ----------
    bundle (tuple):
        A tuple containing (bokehjs, bokehcss)
    docs_json (JSON-like):
        Serialized Bokeh Document
    render_items (RenderItems)
        Specific items to render from the document and where
    title (str or None)
        A title for the HTML page. If None, DEFAULT_TITLE is used
    template (str or Template or None, optional) :
        A Template to be used for the HTML page. If None, FILE is used.
    template_variables (dict, optional):
        Any Additional variables to pass to the template

    Returns
    -------
    str
    """
    if title is None:
        title = DEFAULT_TITLE

    bokeh_js, bokeh_css = bundle

    json_id = make_id()
    json = escape(serialize_json(docs_json), quote=False)
    json = wrap_in_script_tag(json, "application/json", json_id)

    script = wrap_in_script_tag(script_for_render_items(json_id, render_items))

    context = template_variables.copy()

    context.update(dict(
        title = title,
        bokeh_js = bokeh_js,
        bokeh_css = bokeh_css,
        plot_script = json + script,
        docs = render_items,
        base = BASE_TEMPLATE,
        macros = MACROS,
    ))
    if "app_favicon" not in context:
        context["app_favicon"] = (f"{state.rel_path}/" if state.rel_path else "./") + "favicon.ico"

    if len(render_items) == 1:
        context["doc"] = context["docs"][0]
        context["roots"] = context["doc"].roots

    if template is None:
        tmpl = BASE_TEMPLATE
    elif isinstance(template, str):
        tmpl = _env.from_string("{% extends base %}\n" + template)
    else:
        tmpl = template

    html = tmpl.render(context)
    return html

def server_html_page_for_session(
    session: ServerSession,
    resources: Resources,
    title: str,
    token: str | None = None,
    template: str | Template = BASE_TEMPLATE,
    template_variables: dict[str, t.Any] | None = None,
) -> str:

    # ALERT: Replace with better approach before Bokeh 3.x compatible release
    if resources.mode == 'server':
        with set_curdoc(session.document):
            dist_url = f'{state.rel_path}/{LOCAL_DIST}' if state.rel_path else LOCAL_DIST
    else:
        dist_url = CDN_DIST

    doc = session.document
    doc._template_variables['theme_name'] = config.theme
    doc._template_variables['dist_url'] = dist_url
    for root in doc.roots:
        patch_model_css(root, dist_url=dist_url)

    render_item = RenderItem(
        token = token or session.token,
        roots = doc.roots,
        use_for_title = False,
    )

    if template_variables is None:
        template_variables = {}

    if template is FILE:
        template = BASE_TEMPLATE

    with set_curdoc(doc):
        bundle = bundle_resources(doc.roots, resources)
        html = html_page_for_render_items(
            bundle, {}, [render_item], title, template=template,
            template_variables=template_variables
        )
        if config.global_loading_spinner:
            html = html.replace(
                '<body>', f'<body class="{LOADING_INDICATOR_CSS_CLASS} pn-{config.loading_spinner}">'
            )
    return html


def autoload_js_script(doc, resources, token, element_id, app_path, absolute_url, absolute=False):
    resources = Resources.from_bokeh(resources, absolute=absolute)
    bundle = bundle_resources(doc.roots, resources)

    render_items = [RenderItem(token=token, elementid=element_id, use_for_title=False)]
    bundle.add(Script(script_for_render_items({}, render_items, app_path=app_path, absolute_url=absolute_url)))

    return AUTOLOAD_JS.render(bundle=bundle, elementid=element_id)


# The headers kept in the session token of a request whose origin may not
# receive credentials. Proxies and gateways forward identities and tokens
# under many names, so anything not known to be harmless is dropped.
_PUBLIC_HEADERS = (
    'accept', 'accept-encoding', 'accept-language', 'cache-control',
    'connection', 'dnt', 'forwarded', 'host', 'origin', 'pragma', 'referer',
    'upgrade-insecure-requests', 'user-agent', 'x-forwarded-for',
    'x-forwarded-host', 'x-forwarded-port', 'x-forwarded-prefix',
    'x-forwarded-proto', 'x-forwarded-scheme', 'x-forwarded-server',
    'x-real-ip', 'x-script-name',
)
_PUBLIC_HEADER_PREFIXES = ('sec-ch-', 'sec-fetch-')

_DEFAULT_PORTS = (':80', ':443')


def _is_public_header(name: str) -> bool:
    name = name.lower()
    return name in _PUBLIC_HEADERS or name.startswith(_PUBLIC_HEADER_PREFIXES)


def credential_allowlist(websocket_origins: t.Iterable[str]) -> list[str]:
    """
    The hosts whose pages may receive credentials from ``autoload.js``, i.e.
    the hosts allowed to open a websocket (``--allow-websocket-origin`` or
    ``BOKEH_ALLOW_WS_ORIGIN``) except catch-all ``*`` entries, which allow
    connections from anywhere but do not vouch for any particular page.
    """
    hosts = bk_settings.allowed_ws_origin() or websocket_origins
    return [host.lower() for host in hosts if host.split(':')[0] != '*']


def _origin_host(origin: str) -> str | None:
    """
    The ``host[:port]`` of an ``Origin`` or ``Referer`` header value, or None
    if it is not a well-formed http(s) URL without credentials.
    """
    if not origin.isascii() or any(c.isspace() or not c.isprintable() for c in origin):
        return None
    try:
        parsed = urlparse(origin)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or not hostname or '@' in parsed.netloc:
        return None
    if ':' in hostname:
        hostname = f'[{hostname}]'
    return hostname if port is None else f'{hostname}:{port}'


def _strip_default_port(host: str) -> str:
    return host[:host.rindex(':')] if host.endswith(_DEFAULT_PORTS) else host


def origin_allowed(
    origin: str, request: t.Any, allowlist: t.Sequence[str], same_host: bool = True
) -> bool:
    """
    Whether ``origin``, the value of an ``Origin`` or ``Referer`` header, is
    one of the ``allowlist`` hosts or, if ``same_host``, the host of
    ``request`` itself.
    """
    origin_host = _origin_host(origin)
    if origin_host is None:
        return False
    request_host = (request.host or '').lower()
    if same_host and _strip_default_port(origin_host) == _strip_default_port(request_host):
        return True
    return check_allowlist(origin_host, allowlist)


def credentials_allowed(request: t.Any, allowlist: t.Sequence[str]) -> bool:
    """
    Whether the session token generated for ``request`` may carry the
    credentials it was sent with, i.e. its cookies and authorization headers.

    A browser attaches cookies to requests for scripts included by any page,
    so a script embedding a session token must only carry them when the page
    including it is allowed to connect to the websocket anyway. The page is
    identified by the ``Sec-Fetch-Site`` header when it reports a same-origin
    request, and otherwise by the ``Origin`` header or, for a plain
    ``<script>`` include which does not send one, the ``Referer`` header.
    Browsers omit ``Sec-Fetch-Site`` for plain http servers, so its absence
    does not prove anything. Requests without any of these headers do not
    identify a page, e.g. those of non-browser clients, and are allowed.
    """
    headers = request.headers
    fetch_site = (headers.get('Sec-Fetch-Site') or '').lower()
    if fetch_site in ('same-origin', 'none'):
        return True
    cross_origin = fetch_site in ('cross-site', 'same-site')
    origin = headers.get('Origin') or headers.get('Referer')
    if origin is None:
        return not cross_origin
    # A request the browser marks as cross-site comes from another origin
    # even if it names this host, e.g. from a sandboxed iframe.
    return origin_allowed(origin, request, allowlist, same_host=not cross_origin)


def strip_request_credentials(request: t.Any) -> None:
    """
    Removes the cookies and all headers that may carry credentials from a
    Tornado ``HTTPServerRequest`` so that a session created for it does not
    see them.
    """
    names = [name for name in request.headers if not _is_public_header(name)]
    for name in names:
        del request.headers[name]
    request.__dict__.pop('_cookies', None)


def autoload_cors_headers(
    request: t.Any, allowlist: t.Sequence[str], preflight: bool = False
) -> dict[str, str]:
    """
    The CORS headers of an ``autoload.js`` response. Credentialed requests,
    e.g. the XHR ``server_document`` issues when given ``headers``, are only
    allowed from the origin of the request itself and the credential allowlist.
    """
    cors = {'Vary': 'Origin'}
    origin = request.headers.get('Origin')
    if origin is None or not origin_allowed(origin, request, allowlist):
        cors['Access-Control-Allow-Origin'] = '*'
        if preflight:
            cors['Access-Control-Allow-Headers'] = '*'
        return cors
    cors['Access-Control-Allow-Origin'] = origin
    cors['Access-Control-Allow-Credentials'] = 'true'
    # A wildcard does not cover the headers of a credentialed request
    if preflight and (requested := request.headers.get('Access-Control-Request-Headers')):
        cors['Access-Control-Allow-Headers'] = requested
    return cors



# Patch Server to attach task factory to asyncio loop and handle Admin server context
class Server(BokehServer):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._autoreload_stop_event = None
        if state._admin_context:
            state._admin_context._loop = self._loop

    def start(self) -> None:
        super().start()
        if state._admin_context:
            self._loop.add_callback(state._admin_context.run_load_hook)
        if state._setup_module and state._setup_file_callback:
            self._loop.add_callback(state._setup_file_callback)
        if config.autoreload:
            from .reload import setup_autoreload_watcher
            self._autoreload_stop_event = stop_event = asyncio.Event()
            self._autoreload_task = self._loop.asyncio_loop.create_task(setup_autoreload_watcher(stop_event))

    def stop(self, wait: bool = True) -> None:
        if self._autoreload_stop_event:
            # For the stop event to be processed we have to restart
            # the IOLoop briefly, ensuring an orderly cleanup
            async def stop_autoreload():
                for event in state._watch_events:
                    event.set()
                state._watch_events = []
                self._autoreload_stop_event.set()
                await self._autoreload_task
            try:
                self._loop.asyncio_loop.run_until_complete(stop_autoreload())
            except RuntimeError:
                pass # Ignore if the event loop is still running
        super().stop(wait=wait)
        if state._admin_context:
            state._admin_context.run_unload_hook()

bokeh.server.server.Server = Server  # type: ignore

class LoginUrlMixin:
    """
    Overrides the AuthRequestHandler.get_login_url implementation to
    correctly handle prefixes.
    """

    def get_login_url(self):
        ''' Delegates to``get_login_url`` method of the auth provider, or the
        ``login_url`` attribute.

        '''
        if self.application.auth_provider.get_login_url is not None:
            return '.' + self.application.auth_provider.get_login_url(self)
        if self.application.auth_provider.login_url is not None:
            return '.' + self.application.auth_provider.login_url
        raise RuntimeError('login_url or get_login_url() must be supplied when authentication hooks are enabled')


class RequestProxy(BkRequestProxy):

    def __init__(self, request, *args, route_params=None, app_path=None, **kwargs):
        super().__init__(request, *args, **kwargs)
        # Every session context wraps its request in this proxy, whatever
        # the type of Application, so it records the session's owner.
        self._panel_session_user = getattr(request, '_panel_session_user', None)
        if route_params is None:
            route_params = getattr(request, 'route_params', None)
            if route_params is None and isinstance(request, dict):
                route_params = request.get('route_params')
        if app_path is None:
            app_path = getattr(request, 'app_path', None)
            if app_path is None and isinstance(request, dict):
                app_path = request.get('app_path')
        sanitized_params, sanitized_app_path = _sanitize_route_context(
            route_params if isinstance(route_params, dict) else {}, app_path
        )
        self._route_params = sanitized_params
        self._app_path = sanitized_app_path

    @property
    def route_params(self) -> dict[str, str]:
        return self._route_params

    @property
    def app_path(self) -> str | None:
        return self._app_path

    def __getattr__(self, name: str) -> t.Any:
        if not name.startswith("_") and isinstance(self._request, dict):
            if name in self._request:
                return self._request[name]
        return super().__getattr__(name)


bokeh.server.contexts._RequestProxy = RequestProxy


def _normalize_app_path(path: str, prefix: str, suffix: str = '') -> str:
    app_path = _strip_prefixed_path(path, prefix)
    if suffix and app_path.endswith(suffix):
        app_path = app_path[:-len(suffix)]
    if not app_path:
        app_path = '/'
    if not app_path.startswith('/'):
        app_path = '/' + app_path
    return app_path


def _route_params(args: tuple[t.Any, ...], kwargs: dict[str, t.Any]) -> dict[str, str]:
    route_params = {str(i): value for i, value in enumerate(args)}
    route_params.update({str(key): value for key, value in kwargs.items()})
    sanitized_params, _ = _sanitize_route_context(route_params, app_path=None)
    return sanitized_params


def _set_request_route_context(handler: t.Any, *args, suffix: str = '', **kwargs) -> None:
    request = handler.request
    raw_route_params = _route_params(args, kwargs)
    raw_app_path = _normalize_app_path(request.path, handler.application.prefix, suffix=suffix)
    request.route_params, request.app_path = _sanitize_route_context(raw_route_params, raw_app_path)


def _app_route_path(path: str, suffix: str) -> str:
    if suffix and path.endswith(suffix):
        return path[:-len(suffix)] or '/'
    return path


def _request_token_payload(app: t.Any, request: t.Any) -> TokenPayload:
    if app.include_headers is None:
        excluded_headers = (app.exclude_headers or [])
        allowed_headers = [header for header in request.headers
                           if header not in excluded_headers]
    else:
        allowed_headers = app.include_headers
    headers = {k: v for k, v in request.headers.items()
               if k in allowed_headers}

    if app.include_cookies is None:
        excluded_cookies = (app.exclude_cookies or [])
        allowed_cookies = [cookie for cookie in request.cookies
                           if cookie not in excluded_cookies]
    else:
        allowed_cookies = app.include_cookies
    cookies = {k: v.value for k, v in request.cookies.items()
               if k in allowed_cookies}

    if cookies and 'Cookie' in headers and 'Cookie' not in (app.include_headers or []):
        # Do not include Cookie header since cookies can be restored from cookies dict
        del headers['Cookie']

    arguments = {} if request.arguments is None else request.arguments
    return {'headers': headers, 'cookies': cookies, 'arguments': arguments}


# Unsigned tokens the server handed out for sessions it has not created
# yet, mapped to their expiry, see register_issued_token.
_issued_tokens: dict[str, float] = {}


def register_issued_token(token: str, expiration: int) -> None:
    """
    Records an unsigned token the server issued for a session that the
    websocket will create, so that its payload is trusted when it does.
    """
    now = time.time()
    for issued, expiry in list(_issued_tokens.items()):
        if expiry <= now:
            _issued_tokens.pop(issued, None)
    _issued_tokens[token] = now + expiration


def client_token_payload(
    app: t.Any, context: t.Any, session_id: str, request: t.Any, token: str,
    payload: dict[str, t.Any]
) -> dict[str, t.Any]:
    """
    Returns the payload a request presenting a session token creates or
    opens the session with.

    An unsigned token can be built by the client, so when it creates the
    session the headers and cookies are taken from the request itself
    rather than from the token, unless the server issued the token.

    Parameters
    ----------
    app:
        The ``BokehTornado`` application.
    context:
        The ``ApplicationContext`` the session belongs to.
    session_id:
        The id of the session the token refers to.
    request:
        The request presenting the token.
    token:
        The token the request presented.
    payload:
        The payload of the token.
    """
    if app.sign_sessions:
        return payload
    try:
        context.get_session(session_id)
    except ProtocolError:
        if _issued_tokens.pop(token, 0) > time.time():
            return payload
        request_payload = _request_token_payload(app, request)
        headers, cookies = request_payload['headers'], request_payload['cookies']
        # The same rule as autoload.js: a page that may not receive
        # credentials must not get a session built from them either.
        if not credentials_allowed(request, credential_allowlist(app.websocket_origins)):
            headers = {k: v for k, v in headers.items() if _is_public_header(k)}
            cookies = {}
        return {**payload, 'headers': headers, 'cookies': cookies}
    return payload


def client_token(app: t.Any, context: t.Any, request: t.Any, token: str) -> str:
    """
    Returns the token a request presenting ``token`` creates or opens its
    session with, see ``client_token_payload``.
    """
    if app.sign_sessions:
        return token
    try:
        session_id = get_session_id(token)
        payload = dict(get_token_payload(token))
    except Exception:
        # Malformed tokens are rejected when the session is resolved
        return token
    session_payload = client_token_payload(app, context, session_id, request, token, payload)
    if session_payload is payload:
        return token
    expiry = session_payload.pop('session_expiry', None)
    expires_in = app.session_token_expiration
    if isinstance(expiry, int):
        expires_in = min(expires_in, max(1, expiry - int(time.time())))
    return generate_jwt_token(
        t.cast("ID", session_id), signed=False, expiration=expires_in,
        extra_payload=session_payload
    )


def sanitize_token_argument(app: t.Any, context: t.Any, request: t.Any) -> None:
    """
    Applies ``client_token`` to the ``bokeh-token`` argument of an HTTP
    request, which creates the session when it does not exist yet.
    """
    values = request.arguments.get('bokeh-token')
    if not values:
        return
    token = values[-1].decode('utf-8', errors='replace')
    request.arguments['bokeh-token'] = [client_token(app, context, request, token).encode('utf-8')]

def _is_authorized(path: str, session: bool = False) -> bool:
    """
    Whether the current user is authorized to access the app at the
    given path. A redirect returned by the callback denies access.
    """
    auth_cb = config.authorize_callback
    if not auth_cb or (session and auth_cb is config._param__private.values['authorize_callback']):
        return True
    if len(inspect.signature(auth_cb).parameters) == 1:
        auth_args: tuple[t.Any, ...] = (state.user_info,)
    else:
        auth_args = (state.user_info, path)
    try:
        authorized = auth_cb(*auth_args)
    except Exception:
        logger.warning(f'Authorization callback errored. Could not validate user {state.user}.')
        return False
    return bool(authorized) and not isinstance(authorized, str)


def _authorize_app_request(handler: t.Any, suffix: str) -> bool:
    """
    Runs the global authorization callback for a request to an
    application route other than its document, e.g. its autoload.js
    or websocket, passing the path of the application itself.
    """
    if not config.authorize_callback:
        return True
    payload = _request_token_payload(handler.application, handler.request)
    temp_session = generate_session(handler.application, handler.request, payload, initialize=False)
    with set_curdoc(temp_session.document):
        return _is_authorized(_app_route_path(handler.request.path, suffix))


class DocHandler(LoginUrlMixin, BkDocHandler):

    @authenticated  # type: ignore
    async def get_session(self) -> ServerSession:
        from ..config import config
        path = self.request.path
        session = None
        _bind_handler_user(self)
        if config.reuse_sessions and path in state._session_key_funcs:
            key = state._session_key_funcs[path](self.request)
            session = state._sessions.get(key)
        if session is None:
            session = await _get_owned_session(self, super().get_session)  # type: ignore
            with set_curdoc(session.document):
                if config.reuse_sessions:
                    key_func = config.session_key_func or (lambda r: (r.path, r.arguments.get('theme', [b'default'])[0].decode('utf-8', 'replace')))
                    state._session_key_funcs[path] = key_func
                    key = key_func(self.request)
                    state._sessions[key] = session
                    session.block_expiration()
        return session

    def _generate_token_payload(self) -> TokenPayload:
        payload = _request_token_payload(self.application, self.request)
        payload.update(self.application_context.application.process_request(self.request))  # type: ignore
        return payload

    def _authorize(self, session: bool = False) -> tuple[bool | None, str | None]:
        """
        Determine if user is authorized to access this application.
        """
        auth_cb = config.authorize_callback
        # If inside a session ensure the authorize callback is not global
        if not auth_cb or (session and auth_cb is config._param__private.values['authorize_callback']):
            return True, None
        authorized = False
        auth_params = inspect.signature(auth_cb).parameters
        auth_args: tuple[dict[str, t.Any] | None] | tuple[dict[str, t.Any] | None, str]
        if len(auth_params) == 1:
            auth_args = (state.user_info,)
        elif len(auth_params) == 2:
            auth_args = (state.user_info, self.request.path,)
        else:
            raise RuntimeError(
                'Authorization callback must accept either 1) a single argument '
                'which is the user name or 2) two arguments which includes the '
                'user name and the url path the user is trying to access.'
            )
        auth_error: str | None = f'{state.user} is not authorized to access this application.'
        try:
            authorized = auth_cb(*auth_args)
            if isinstance(authorized, str):
                self.redirect(authorized)
                return None, None
            elif not authorized:
                auth_error = (
                    f'Access denied! User {state.user!r} is not authorized '
                    f'for the given app {self.request.path!r}.'
                )
            if authorized:
                auth_error = None
        except Exception:
            auth_error = f'Authorization callback errored. Could not validate user {state.user}.'
            logger.warning(auth_error)
        return authorized, auth_error

    def _render_auth_error(self, auth_error: str) -> str:
        if config.auth_template:
            with open(config.auth_template) as f:
                template = _env.from_string(f.read())
        else:
            template = ERROR_TEMPLATE
        return template.render(
            npm_cdn=config.npm_cdn,
            title='Panel: Authorization Error',
            error_type='Authorization Error',
            error='User is not authorized.',
            error_msg=HTML_SANITIZER.clean(auth_error)
        )

    @authenticated
    async def get(self, *args, **kwargs):
        # Prevent the browser from caching the document page. The page embeds
        # a short-lived Bokeh session token; a cached page served after a
        # logout/login cycle would carry a stale token and the subsequent
        # WebSocket connection would fail (see e.g. holoviz/panel#8634).
        self.set_header("Cache-Control", "no-store")
        prefix = self.application.prefix
        if prefix and self.request.path == prefix and not prefix.endswith('/'):
            query_string = self.request.query if self.request.query else ''
            redirect_url = f'{prefix}/' + (f'?{query_string}' if query_string else '')
            self.redirect(redirect_url)
            return
        _set_request_route_context(self, *args, **kwargs)

        # Run global authorization callback
        payload = self._generate_token_payload()
        if config.authorize_callback:
            temp_session = generate_session(
                self.application, self.request, payload, initialize=False
            )
            with set_curdoc(temp_session.document):
                authorized, auth_error = self._authorize()
            if authorized is None:
                return
            elif not authorized:
                self.set_status(403)
                page = self._render_auth_error(auth_error)
                self.set_header("Content-Type", 'text/html')
                self.write(page)
                return

        app = self.application
        key_func = state._session_key_funcs.get(self.request.path, lambda r: r.path)
        old_request = key_func(self.request) in state._sessions
        session = await self.get_session()
        if old_request and state._sessions.get(key_func(self.request)) is session:
            session_id = generate_session_id(
                secret_key=self.application.secret_key,
                signed=self.application.sign_sessions
            )
            extra_payload = get_token_payload(session.token)
            extra_payload.pop('oauth_user_data', None)
            extra_payload.update(payload)
            del extra_payload['session_expiry']
            token = generate_jwt_token(
                session_id,
                secret_key=app.secret_key,
                signed=app.sign_sessions,
                expiration=app.session_token_expiration,
                extra_payload=extra_payload
            )
            if config.reuse_sessions == 'warm':
                state.execute(
                    partial(
                        self.application_context.create_session_if_needed,
                        session_id,
                        self.request,
                        token
                    )
                )
            elif not app.sign_sessions:
                register_issued_token(token, app.session_token_expiration)
        else:
            token = session.token
        logger.info(LOG_SESSION_CREATED, id(session.document))
        with set_curdoc(session.document):
            resources = Resources.from_bokeh(self.application.resources())
            # Session authorization callback
            authorized, auth_error = self._authorize(session=True)
            if authorized:
                page = server_html_page_for_session(
                    session, resources=resources, title=session.document.title,
                    token=token, template=session.document.template,
                    template_variables=session.document.template_variables,
                )
            elif authorized is None:
                return
            else:
                page = self._render_auth_error(auth_error)

        self.set_header("Content-Type", 'text/html')
        self.write(page)

# Patch Bokeh Autoload handler
class AutoloadJsHandler(BkAutoloadJsHandler):
    ''' Implements a custom Tornado handler for the autoload JS chunk

    '''

    def set_default_headers(self) -> None:
        self.set_header("Cache-Control", "no-store")
        for name, value in autoload_cors_headers(self.request, self._allowlist).items():
            self.set_header(name, value)

    @property
    def _allowlist(self) -> list[str]:
        return credential_allowlist(self.application.websocket_origins)

    async def options(self, *args, **kwargs) -> None:
        self.set_header('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
        for name, value in autoload_cors_headers(self.request, self._allowlist, preflight=True).items():
            self.set_header(name, value)

    async def get_session(self) -> ServerSession:  # type: ignore[override]
        _bind_handler_user(self)
        return await _get_owned_session(self, super().get_session)  # type: ignore[arg-type]

    @authenticated
    async def get(self, *args, **kwargs) -> None:
        _set_request_route_context(self, *args, suffix='/autoload.js', **kwargs)
        if not credentials_allowed(self.request, self._allowlist):
            strip_request_credentials(self.request)
        if not _authorize_app_request(self, '/autoload.js'):
            self.send_error(status_code=403, reason='Not authorized to access this application')
            return
        element_id = self.get_argument("bokeh-autoload-element", default=None)
        if not element_id:
            self.send_error(status_code=400, reason='No bokeh-autoload-element query parameter')
            return

        app_path = self.get_argument("bokeh-app-path", default="/")
        absolute_url = self.get_argument("bokeh-absolute-url", default=None)

        if absolute_url:
            server_url = f'{urlparse(absolute_url).scheme}://{urlparse(absolute_url).netloc}'
        else:
            server_url = None

        session = await self.get_session()  # type: ignore
        with set_curdoc(session.document):
            if not _is_authorized(_app_route_path(self.request.path, '/autoload.js'), session=True):
                self.send_error(status_code=403, reason='Not authorized to access this application')
                return
            resources = Resources.from_bokeh(
                self.application.resources(server_url), absolute=True
            )
            js = autoload_js_script(
                session.document, resources, session.token, element_id,
                app_path, absolute_url, absolute=True
            )

        self.set_header("Content-Type", 'application/javascript')
        self.write(js)


class WSHandler(BkWSHandler):

    async def prepare(self):
        await super().prepare()
        # A WebSocket upgrade cannot be redirected to a login page, so the
        # @authenticated check on Bokeh's open() (which runs after the
        # handshake) raises an uncaught RuntimeError ("Method not supported for
        # Web Sockets") for unauthenticated connections. Reject the handshake
        # cleanly with a 403 here instead, before it is performed.
        if self.current_user is None:
            logger.debug(
                "Rejecting unauthenticated WebSocket connection to %r with 403.",
                self.request.path
            )
            self.set_status(403)
            self.finish()
        # Session tokens are not bound to an application, so the
        # authorization callback must also run when the websocket connects.
        elif not _authorize_app_request(self, '/ws'):
            logger.debug(
                "Rejecting unauthorized WebSocket connection to %r with 403.",
                self.request.path
            )
            self.set_status(403)
            self.finish()

    def open(self, *args, **kwargs):
        _set_request_route_context(self, *args, suffix='/ws', **kwargs)
        return super().open()

    async def _async_open(self, token: str) -> None:
        payload, session_id, expires_in = _validate_token_for_resign(
            token, secret_key=self.application.secret_key, signed=self.application.sign_sessions
        )
        request_data = self.application_context.application.process_request(self.request)
        route_params, app_path = _sanitize_route_context(
            request_data.get('route_params', {}), request_data.get('app_path')
        )
        if route_params:
            request_data['route_params'] = route_params
        if app_path:
            request_data['app_path'] = app_path
        payload.update(request_data)
        payload.pop('session_expiry', None)
        payload = client_token_payload(
            self.application, self.application_context, session_id, self.request, token, payload
        )
        token = generate_jwt_token(
            t.cast("ID", session_id),
            secret_key=self.application.secret_key,
            signed=self.application.sign_sessions,
            expiration=min(self.application.session_token_expiration, expires_in),
            extra_payload=payload
        )
        _bind_handler_user(self)
        session = await self.application_context.create_session_if_needed(
            t.cast("ID", session_id), self.request, token
        )
        if not session_user_allowed(session, self.request):
            logger.debug("Closing WebSocket connection to %r, the session belongs to another user.", self.request.path)
            self.close(1008, 'Not authorized to access this session')
            return
        with set_curdoc(session.document):
            authorized = _is_authorized(_app_route_path(self.request.path, '/ws'), session=True)
        if not authorized:
            logger.debug("Closing unauthorized WebSocket connection to %r.", self.request.path)
            self.close(1008, 'Not authorized to access this application')
            return
        return await super()._async_open(token)


_metadata_handler = per_app_patterns[2][1] if len(per_app_patterns) > 2 else BkMetadataHandler
per_app_patterns[:] = [
    (r'/ws', WSHandler),
    (r'/metadata', _metadata_handler),
    (r'/autoload.js', AutoloadJsHandler),
    (r'/?', DocHandler),
]

class RootHandler(LoginUrlMixin, BkRootHandler):
    """
    Custom RootHandler that provides the CDN_DIST directory as a
    template variable.
    """

    _regex_tokens = ('(', ')', '[', ']', '{', '}', '?', '+', '*', '|', '\\', '^', '$')

    @classmethod
    def _is_concrete_route(cls, route: str) -> bool:
        return not any(token in route for token in cls._regex_tokens)

    @authenticated
    async def get(self, *args, **kwargs):
        if (
            self.use_redirect and len(self.applications) == 1 and
            self._is_concrete_route(next(iter(self.applications)))
        ):
            app_names = list(self.applications.keys())
            redirect_to = f".{app_names[0]}"
            self.redirect(redirect_to)
        else:
            if self.index is None:
                apps = sorted(self.applications.keys())
                index = "app_index.html"
            else:
                index = self.index
                apps = []
                for slug in self.applications.keys():
                    default_title = slug[1:]
                    slug = (
                        slug
                        if self.request.uri.endswith("/") or not self.prefix
                        else f"{self.prefix}{slug}"
                    )
                    # Try to get custom application page card title from config
                    # using as default value the application name
                    title = config.index_titles.get(slug, default_title)
                    apps.append((slug, title))
                apps = sorted(apps, key=lambda app: app[1])
            self.render(index, prefix=self.prefix, items=apps)

    def render(self, *args, **kwargs):
        kwargs['PANEL_CDN'] = CDN_DIST
        return super().render(*args, **kwargs)

toplevel_patterns[0] = (r'/?', RootHandler)
bokeh.server.tornado.RootHandler = RootHandler  # type: ignore


class AuthenticatedStaticFileHandler(StaticFileHandler):

    def get_login_url(self):
        ''' Delegates to``get_login_url`` method of the auth provider, or the
        ``login_url`` attribute.

        '''
        if self.application.auth_provider.get_login_url is not None:
            return self.application.auth_provider.get_login_url(self)
        if self.application.auth_provider.login_url is not None:
            return self.application.auth_provider.login_url
        raise RuntimeError('login_url or get_login_url() must be supplied when authentication hooks are enabled')

    def get_current_user(self):
        ''' Delegate to the synchronous ``get_user`` method of the auth
        provider

        '''
        if self.application.auth_provider.get_user is not None:
            return self.application.auth_provider.get_user(self)
        return "default_user"

    async def prepare(self):
        ''' Async counterpart to ``get_current_user``

        '''
        if self.application.auth_provider.get_user_async is not None:
            self.current_user = await self.application.auth_provider.get_user_async(self)

    @authenticated
    async def get(self, *args, **kwargs):
        return await super().get(*args, **kwargs)

def _to_non_capturing_groups(route: str) -> str:
    route = re.sub(r'\(\?P<[^>]+>', '(?:', route)
    return re.sub(r'(?<!\\)\((?!\?)', '(?:', route)

# Copied from bokeh 2.4.0, to fix directly in bokeh at some point.
def create_static_handler(prefix, key, app):
    # patch
    is_root = key == '/'
    key = '/__patchedroot' if is_root else key

    route = prefix
    if is_root:
        # Avoid matching /static/extensions/... here so Bokeh's top-level
        # MultiRootStaticHandler route can serve extension assets.
        route += "/static/(?!extensions/)(.*)"
    else:
        route += _to_non_capturing_groups(key) + "/static/(.*)"
    if app.static_path is not None:
        return (route, StaticFileHandler, {"path" : app.static_path})
    return (route, StaticHandler, {})

bokeh.server.tornado.create_static_handler = create_static_handler

#---------------------------------------------------------------------
# Async patches
#---------------------------------------------------------------------

# Bokeh 2.4.x patches the asyncio event loop policy but Tornado 6.1
# support the WindowsProactorEventLoopPolicy so we restore it,
# unless we detect we are running on jupyter_server.
# get_event_loop_policy, WindowsProactorEventLoopPolicy, WindowsProactorEventLoopPolicy
# is deprecated in Python 3.14.
if (
    sys.platform == 'win32' and
    sys.version_info < (3, 14, 0) and
    tornado.version_info >= (6, 1) and
    type(asyncio.get_event_loop_policy()) is asyncio.WindowsSelectorEventLoopPolicy and
    (('jupyter_server' not in sys.modules and
      'jupyter_client' not in sys.modules) or
     'pytest' in sys.modules)
):
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

#---------------------------------------------------------------------
# Public API
#---------------------------------------------------------------------

class ComponentResourceHandler(StaticFileHandler):
    """
    A handler that serves local resources relative to a Python module.
    The handler resolves a specific Panel component by module reference
    and name, then resolves an attribute on that component to check
    if it contains the requested resource path.

    /<endpoint>/<module>/<class>/<attribute>/<path>
    """

    _resource_attrs = [
        '__css__', '__javascript__', '__js_module__', '__javascript_modules__',  '_resources',
        '_css', '_js', 'base_css', 'css', '_stylesheets', 'modifiers', '_bundle_path', '_bundle_css'
    ]

    def initialize(self, path: str | t.Literal['root'] = 'root', default_filename: str | None = None):
        self.root = path
        self.default_filename = default_filename

    def parse_url_path(self, path: str) -> str:
        """
        Resolves the resource the URL pattern refers to.
        """
        parts = path.split('/')
        if len(parts) < 4:
            raise HTTPError(400, 'Malformed URL')
        mod, cls, rtype, *subpath = parts
        # Importing the module named in the URL would run arbitrary code
        module = sys.modules.get(mod)
        if module is None:
            raise HTTPError(404, 'Module not found')
        component = getattr(module, cls, None)
        if not isinstance(component, type):
            raise HTTPError(404, 'Component not found')

        # May only access resources listed in specific attributes
        if rtype not in self._resource_attrs:
            raise HTTPError(403, 'Requested resource type not valid.')

        try:
            resources = getattr(component, rtype)
        except AttributeError:
            raise HTTPError(404, 'Resource type not found') from None

        # Handle template resources
        if rtype == '_resources':
            rtype = subpath[0]
            subpath = subpath[1:]
            if rtype not in resources:
                raise HTTPError(404, 'Resource type not found')
            resources = resources[rtype]
            rtype = f'_resources/{rtype}'
        elif rtype == 'modifiers':
            resources = [
                st for rs in resources.values() for st in rs.get('stylesheets', [])
                if isinstance(st, str)
            ]

        if isinstance(resources, dict):
            resources = list(resources.values())
        elif isinstance(resources, (str, pathlib.PurePath)):
            resources = [resources]
        resources = [
            str(resolve_custom_path(component, resource, relative=True)).replace(os.path.sep, '/')
            for resource in resources
        ]

        rel_path = '/'.join(subpath)

        # Important: May only access resources explicitly listed on the component
        # Otherwise this potentially exposes all files to the web
        if rel_path not in resources:
            raise HTTPError(403, 'Requested resource was not listed.')

        if not module.__file__:
            raise HTTPError(404, 'Requested module does not reference a file.')

        return str(pathlib.Path(module.__file__).parent / rel_path)

    @classmethod
    def get_absolute_path(cls, root: str, path: str) -> str:
        return path

    def validate_absolute_path(self, root: str, absolute_path: str) -> str:
        if not os.path.exists(absolute_path):
            raise HTTPError(404)
        if not os.path.isfile(absolute_path):
            raise HTTPError(403, "%s is not a file", self.path)
        return absolute_path


def serve(
    panels: TViewableFuncOrPath | dict[str, TViewableFuncOrPath],
    port: int = 0,
    address: str | None = None,
    websocket_origin: str | list[str] | None = None,
    loop: IOLoop | None = None,
    show: bool = True,
    start: bool = True,
    title: str | None = None,
    verbose: bool = True,
    location: bool = True,
    threaded: bool = False,
    admin: bool = False,
    **kwargs
) -> StoppableThread | Server:
    """
    Allows serving one or more panel objects on a single server.
    The panels argument should be either a Panel object or a function
    returning a Panel object or a dictionary of these two. If a
    dictionary is supplied the keys represent the slugs at which
    each app is served, e.g. `serve({'app': panel1, 'app2': panel2})`
    will serve apps at /app and /app2 on the server.

    Reference: https://panel.holoviz.org/user_guide/Server_Configuration.html#serving-multiple-apps

    Parameters
    ----------
    panels: Viewable, function or {str: Viewable or function}
      A Panel object, a function returning a Panel object or a
      dictionary mapping from the URL slug to either.
    port: int (optional, default=0)
      Allows specifying a specific port
    address : str
      The address the server should listen on for HTTP requests.
    websocket_origin: str or list(str) (optional)
      A list of hosts that can connect to the websocket.

      This is typically required when embedding a server app in
      an external web site.

      If None, "localhost" is used.
    loop : tornado.ioloop.IOLoop (optional, default=IOLoop.current())
      The tornado IOLoop to run the Server on
    show : boolean (optional, default=True)
      Whether to open the server in a new browser tab on start
    start : boolean(optional, default=True)
      Whether to start the Server
    title: str or {str: str} (optional, default=None)
      An HTML title for the application or a dictionary mapping
      from the URL slug to a customized title
    verbose: boolean (optional, default=True)
      Whether to print the address and port
    location : boolean or panel.io.location.Location
      Whether to create a Location component to observe and
      set the URL location.
    threaded: boolean (default=False)
      Whether to start the server on a new Thread
    admin: boolean (default=False)
      Whether to enable the admin panel
    kwargs: dict
      Additional keyword arguments to pass to Server instance
    """
    kwargs = dict(kwargs, **dict(
        port=port, address=address, websocket_origin=websocket_origin,
        loop=loop, show=show, start=start, title=title, verbose=verbose,
        location=location, admin=admin
    ))
    if threaded:
        owns_loop = loop is None
        kwargs['loop'] = loop = IOLoop(make_current=False) if owns_loop else loop
        # To ensure that we have correspondence between state._threads and state._servers
        # we must provide a server_id here
        if 'server_id' not in kwargs:
            kwargs['server_id'] = uuid.uuid4().hex

        server = StoppableThread(
            target=get_server, io_loop=loop, args=(panels,), kwargs=kwargs, owns_loop=owns_loop
        )
        server_id = kwargs['server_id']
        state._threads[server_id] = server
        server.start()
    else:
        return get_server(panels, **kwargs)
    return server


class ProxyFallbackHandler(RequestHandler):
    """A `RequestHandler` that wraps another HTTP server callback and
    proxies the subpath.
    """

    def initialize(self, fallback, proxy=None):
        self.fallback = fallback
        self.proxy = proxy

    def prepare(self):
        if self.proxy:
            self.request.path = self.request.path.replace(self.proxy, '')
        self.fallback(self.request)
        self._finished = True
        self.on_finish()


def public_session_info() -> dict[str, t.Any]:
    """
    Returns ``state.session_info`` with each session keyed by a digest of
    its id, since a session id is all a client needs to connect to it.
    """
    info = state.session_info
    sessions = {
        hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:16]: session
        for session_id, session in info['sessions'].items()
    }
    return {**info, 'sessions': sessions}


class SessionInfoHandler(AuthRequestHandler):
    """
    Serves ``state.session_info`` on ``/rest/session_info``, nested under a
    ``session_info`` key as the param REST provider did.
    """

    @authenticated
    def get(self):
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps({'session_info': public_session_info()}))


def get_session_info_routes():
    """
    Returns the Tornado routes serving ``state.session_info``, which must
    precede the param REST provider routes.
    """
    return [(r"/rest/session_info/?", SessionInfoHandler)]


def get_static_routes(static_dirs):
    """
    Returns a list of tornado routes of StaticFileHandlers given a
    dictionary of slugs and file paths to serve.
    """
    patterns = []
    for slug, path in static_dirs.items():
        if not slug.startswith('/'):
            slug = '/' + slug
        if slug == '/static':
            raise ValueError("Static file route may not use /static "
                             "this is reserved for internal use.")
        path = fullpath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Cannot serve non-existent path {path}")
        patterns.append(
            (rf"{slug}/(.*)", AuthenticatedStaticFileHandler, {"path": path, "default_filename": "index.html"})
        )
    patterns.append((
        f'/{COMPONENT_PATH}(.*)', ComponentResourceHandler, {}
    ))
    return patterns

def get_server(
    panel: TViewableFuncOrPath | dict[str, TViewableFuncOrPath],
    port: int = 0,
    address: str | None = None,
    websocket_origin: str | list[str] | None = None,
    loop: IOLoop | None = None,
    show: bool = False,
    start: bool = False,
    title: str | dict[str, str] | None = None,
    verbose: bool = False,
    location: bool | Location = True,
    admin: bool = False,
    static_dirs: Mapping[str, str] = {},
    basic_auth: str | None = None,
    oauth_provider: str | None = None,
    oauth_key: str | None = None,
    oauth_secret: str | None = None,
    oauth_redirect_uri: str | None = None,
    oauth_extra_params: Mapping[str, str] = {},
    oauth_error_template: str | None = None,
    cookie_path: str  = "/",
    cookie_secret: str | None = None,
    oauth_encryption_key: str | None = None,
    oauth_jwt_user: str | None = None,
    oauth_refresh_tokens: str | None = None,
    oauth_guest_endpoints: list[str] | None = None,
    oauth_optional: bool | None = None,
    root_path: str | None = None,
    login_endpoint: str | None = None,
    logout_endpoint: str | None = None,
    login_template: str | None = None,
    logout_template: str | None = None,
    session_history: str | None = None,
    liveness: bool | str = False,
    warm: bool = False,
    **kwargs
) -> Server:
    """
    Returns a Server instance with this panel attached as the root
    app.

    Parameters
    ----------
    panel: Viewable, function or {str: Viewable}
      A Panel object, a function returning a Panel object or a
      dictionary mapping from the URL slug to either.
    port: int (optional, default=0)
      Allows specifying a specific port
    address : str
      The address the server should listen on for HTTP requests.
    websocket_origin: str or list(str) (optional)
      A list of hosts that can connect to the websocket.

      This is typically required when embedding a server app in
      an external web site.

      If None, "localhost" is used.
    loop : tornado.ioloop.IOLoop (optional, default=IOLoop.current())
      The tornado IOLoop to run the Server on.
    show : boolean (optional, default=False)
      Whether to open the server in a new browser tab on start.
    start : boolean(optional, default=False)
      Whether to start the Server.
    title : str or {str: str} (optional, default=None)
      An HTML title for the application or a dictionary mapping
      from the URL slug to a customized title.
    verbose: boolean (optional, default=False)
      Whether to report the address and port.
    location : boolean or panel.io.location.Location
      Whether to create a Location component to observe and
      set the URL location.
    admin: boolean (default=False)
      Whether to enable the admin panel
    static_dirs: dict (optional, default={})
      A dictionary of routes and local paths to serve as static file
      directories on those routes.
    basic_auth: str (optional, default=None)
      Password or filepath to use with basic auth provider.
    oauth_provider: str
      One of the available OAuth providers
    oauth_key: str (optional, default=None)
      The public OAuth identifier
    oauth_secret: str (optional, default=None)
      The client secret for the OAuth provider
    oauth_redirect_uri: Optional[str] = None,
      Overrides the default OAuth redirect URI
    oauth_extra_params: dict (optional, default={})
      Additional information for the OAuth provider
    oauth_error_template: str (optional, default=None)
      Jinja2 template used when displaying authentication errors.
    cookie_path: str (optional, default='/')
      The sub path of the domain the cookie is valid for.
    cookie_secret: str (optional, default=None)
      A random secret string to sign cookies (required for OAuth)
    oauth_encryption_key: str (optional, default=None)
      A random encryption key used for encrypting OAuth user
      information and access tokens.
    oauth_jwt_user: Optional[str] = None,
      Key that identifies the user in the JWT id_token.
    oauth_refresh_tokens: bool (optional, default=None)
      Whether to automatically refresh OAuth access tokens when they expire.
    oauth_guest_endpoints: list (optional, default=None)
      List of endpoints that can be accessed as a guest without authenticating.
    oauth_optional: bool (optional, default=None)
      Whether the user will be forced to go through login flow or if
      they can access all applications as a guest.
    root_path: str (optional, default=None)
      Root path the application is being served on when behind
      a reverse proxy.
    login_endpoint: str (optional, default=None)
      Overrides the default login endpoint `/login`
    logout_endpoint: str (optional, default=None)
      Overrides the default logout endpoint `/logout`
    logout_template: str (optional, default=None)
      Jinja2 template served when viewing the login endpoint when
      authentication is enabled.
    logout_template: str (optional, default=None)
      Jinja2 template served when viewing the logout endpoint when
      authentication is enabled.
    session_history: int (optional, default=None)
      The amount of session history to accumulate. If set to non-zero
      and non-None value will launch a REST endpoint at
      /rest/session_info, which returns information about the session
      history.
    liveness: bool | str (optional, default=False)
      Whether to add a liveness endpoint. If a string is provided
      then this will be used as the endpoint, otherwise the endpoint
      will be hosted at /liveness.
    warm: bool (optional, default=False)
      Whether to run the applications before serving them to ensure
      all imports and caches are fully warmed up before serving the app.
    kwargs: dict
      Additional keyword arguments to pass to Server instance.

    Returns
    -------
    server : panel.io.server.Server
      Bokeh Server instance running this panel
    """
    from ..config import config
    from .rest import REST_PROVIDERS

    silence(EMPTY_LAYOUT, True)
    server_id = kwargs.pop('server_id', uuid.uuid4().hex)
    kwargs['extra_patterns'] = extra_patterns = list(kwargs.get('extra_patterns', []))
    wsgi_slugs: list[str] = []

    def flask_handler(slug, app):
        if 'flask' not in sys.modules:
            return
        from flask import Flask
        if not isinstance(app, Flask):
            return
        wsgi = WSGIContainer(app)
        if slug == '/':
            raise ValueError('Flask apps must be served on a subpath.')
        if not slug.endswith('/'):
            slug += '/'
        extra_patterns.append((
            f'^{slug}.*', ProxyFallbackHandler, dict(fallback=wsgi, proxy=slug)
        ))
        wsgi_slugs.append(slug)
        return True

    apps = build_applications(
        panel, title=title, location=location, admin=admin, custom_handlers=(flask_handler,)
    )
    normalized_apps: dict[str, BkApplication] = {}
    normalized_sources: dict[str, str] = {}
    for endpoint, app in apps.items():
        normalized_endpoint = _path_template_to_tornado_route(endpoint)
        if normalized_endpoint in normalized_apps:
            raise ValueError(
                f"Application routes {endpoint!r} and {normalized_sources[normalized_endpoint]!r} "
                "normalize to the same Tornado route."
            )
        normalized_apps[normalized_endpoint] = app
        normalized_sources[normalized_endpoint] = endpoint
    apps = normalized_apps

    if warm or config.autoreload:
        for endpoint, app in apps.items():
            if endpoint == '/admin':
                continue
            if config.autoreload:
                with record_modules(list(apps.values())):
                    session = generate_session(app)
            else:
                session = generate_session(app)
            with set_curdoc(session.document):
                state._on_load(None)
            _cleanup_doc(session.document, destroy=True)

    extra_patterns += get_static_routes(static_dirs)

    if session_history is not None:
        config.session_history = session_history
    if config.session_history != 0:
        pattern = REST_PROVIDERS['param']([], 'rest')
        extra_patterns.extend(get_session_info_routes() + pattern)
        state.publish('session_info', state, ['session_info'])

    if liveness:
        liveness_endpoint = 'liveness' if isinstance(liveness, bool) else liveness
        extra_patterns += [(rf"/{liveness_endpoint}", LivenessHandler, dict(applications=apps))]

    opts = dict(kwargs)
    if loop:
        asyncio.set_event_loop(loop.asyncio_loop)
        opts['io_loop'] = loop
    elif opts.get('num_procs', 1) == 1:
        opts['io_loop'] = IOLoop.current()

    if 'index' not in opts:
        opts['index'] = INDEX_HTML

    if 'ico_path' not in opts:
        opts['ico_path'] = DIST_DIR / "images" / "favicon.ico"

    if address is not None:
        opts['address'] = address

    if websocket_origin:
        if not isinstance(websocket_origin, list):
            websocket_origin = [websocket_origin]
        opts['allow_websocket_origin'] = websocket_origin

    # Configure OAuth
    from ..config import config
    server_config = {}
    login_template = kwargs.pop('basic_login_template', login_template)
    if basic_auth or oauth_provider:
        from ..auth import BasicAuthProvider, OAuthProvider
        if basic_auth:
            server_config['basic_auth'] = basic_auth
            provider = BasicAuthProvider
        else:
            config.oauth_provider = oauth_provider  # type: ignore
            provider = OAuthProvider
        opts['auth_provider'] = provider(
            login_endpoint=login_endpoint,
            logout_endpoint=logout_endpoint,
            login_template=login_template,
            logout_template=logout_template,
            error_template=oauth_error_template,
            guest_endpoints=oauth_guest_endpoints,
        )
    if oauth_key:
        config.oauth_key = oauth_key # type: ignore
    if oauth_secret:
        config.oauth_secret = oauth_secret # type: ignore
    if oauth_extra_params:
        config.oauth_extra_params = oauth_extra_params # type: ignore
    if cookie_path:
        config.cookie_path = cookie_path # type: ignore
    if cookie_secret:
        config.cookie_secret = cookie_secret # type: ignore
    if oauth_redirect_uri:
        config.oauth_redirect_uri = oauth_redirect_uri # type: ignore
    if oauth_refresh_tokens is not None:
        config.oauth_refresh_tokens = oauth_refresh_tokens  # type: ignore
    if oauth_optional is not None:
        config.oauth_optional = oauth_optional  # type: ignore
    if oauth_guest_endpoints is not None:
        config.oauth_guest_endpoints = oauth_guest_endpoints  # type: ignore
    if oauth_jwt_user is not None:
        config.oauth_jwt_user = oauth_jwt_user  # type: ignore
    if wsgi_slugs and opts.get('auth_provider') is not None:
        raise ValueError(
            f"WSGI applications ({', '.join(wsgi_slugs)}) cannot be served with "
            "authentication enabled: apps mounted through pn.serve are not "
            "covered by Panel's authentication and would be accessible without "
            "logging in. Serve them separately or protect them with their own "
            "authentication."
        )
    if root_path:
        with edit_readonly(state):
            state.base_url = root_path  # type: ignore
    opts['cookie_path'] = config.cookie_path
    opts['cookie_secret'] = config.cookie_secret

    server = Server(apps, port=port, **opts)
    if verbose:
        address = server.address or 'localhost'
        url = f"http://{address}:{server.port}{server.prefix}"
        print(f"Launching server at {url}")  # noqa: T201

    state._servers[server_id] = (server, panel, [])
    state._server_config[server._tornado] = server_config

    if show:
        login_endpoint = login_endpoint or '/login'
        def show_callback():
            server.show(login_endpoint if config.oauth_provider or basic_auth else '/')
        server.io_loop.add_callback(show_callback)

    def sig_exit(*args, **kwargs):
        server.io_loop.asyncio_loop.call_soon_threadsafe(do_stop)

    def do_stop(*args, **kwargs):
        server.io_loop.stop()

    try:
        signal.signal(signal.SIGINT, sig_exit)
    except ValueError:
        pass # Can't use signal on a thread

    if start:
        server.start()
        try:
            server.io_loop.start()
        except RuntimeError:
            pass
        except TypeError:
            warn(
                "IOLoop couldn't be started. Ensure it is started by "
                "process invoking the panel.io.server.serve."
            )
    return server
