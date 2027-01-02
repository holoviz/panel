"""
Utilities for creating bokeh Server instances.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import gzip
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
from urllib.parse import quote, urlparse

import bokeh
import bokeh.server.session as bk_session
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
from bokeh.io.doc import patch_curdoc
from bokeh.protocol.exceptions import ProtocolError
from bokeh.server.contexts import _RequestProxy as BkRequestProxy
from bokeh.server.request import Headers
from bokeh.server.server import Server as BokehServer, _ServerOpts
from bokeh.server.session import (
    ServerSession, _needs_document_lock, _needs_document_lock_on_loop,
)
from bokeh.server.tornado import BokehTornado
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
from bokeh.server.views.multi_root_static_handler import MultiRootStaticHandler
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
from tornado.httputil import HTTPHeaders
from tornado.ioloop import IOLoop
from tornado.process import task_id
from tornado.web import (
    GZipContentEncoding, HTTPError, RequestHandler, StaticFileHandler,
    authenticated,
)
from tornado.wsgi import WSGIContainer

# Internal imports
from ..config import config, panel_extension
from ..util import HTML_SANITIZER, edit_readonly, fullpath
from ..util.warnings import PanelUserWarning, warn
from .admin_auth import (
    ADMIN_COOKIE, INVALID_PASSWORD, LOGIN_ENDPOINT, LOGOUT_ENDPOINT,
    AdminAccess, admin_cookie, admin_document_url, admin_protected,
    check_admin_access, create_admin_token, is_admin_application,
    relative_endpoint, render_admin_login, validate_admin_password,
)
from .application import build_applications
from .auth import configure_auth
from .document import (  # noqa
    _cleanup_doc, _owning_document_lock, _run_owning_document_lock,
    _send_pending_patches_tracked, init_doc, unlocked, with_lock,
)
from .liveness import LivenessHandler
from .loading import _loading_css_classes
from .logging import LOG_SESSION_CREATED
from .pages import page_theme
from .proxy import (
    login_redirect_url, normalize_root_path, relative_url,
    root_path as proxy_root_path,
)
from .reload import record_modules
from .resources import (
    BASE_TEMPLATE, CDN_DIST, COMPONENT_PATH, DIST_DIR, ERROR_TEMPLATE,
    LOCAL_DIST, Resources, _env, bundle_resources, dedupe_template_resources,
    patch_model_css, resolve_custom_path,
)
from .routes import (
    _SUBPATH_ROUTE, _SUBPATH_TEMPLATE, route_specificity, subpath_param,
)
from .session import generate_session
from .state import set_curdoc, state
from .threads import StoppableThread

logger = logging.getLogger(__name__)

if t.TYPE_CHECKING:
    from collections.abc import (
        Awaitable, Callable, Iterable, Mapping,
    )

    from bokeh.application.application import (
        Application as BkApplication, SessionContext,
    )
    from bokeh.core.types import ID
    from bokeh.document.document import DocJson
    from bokeh.document.events import DocumentPatchedEvent
    from bokeh.embed.bundle import Bundle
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

# The browser echoes the Bokeh session token back in the `Sec-WebSocket-Protocol`
# request header when opening the WebSocket connection. Many proxies reject
# request headers larger than 8 kB (e.g. nginx `large_client_header_buffers`),
# which surfaces as a cryptic "Could not open websocket". Warn once per app when
# the token approaches that size so the cause is discoverable. See
# https://panel.holoviz.org/how_to/authentication/trouble_shooting.html
WS_TOKEN_SIZE_WARNING_THRESHOLD = 7600
_ws_token_size_warned: set[str | None] = set()


def _warn_if_ws_token_too_large(route: str | None, token: str) -> None:
    """
    Warn (once per app route) when the session token is large enough to risk
    rejection by a proxy's request-header size limit.

    The browser sends this token in the ``Sec-WebSocket-Protocol`` header when
    opening the WebSocket connection; proxies such as nginx reject request
    headers larger than 8 kB by default, which surfaces as a cryptic
    "Could not open websocket".
    """
    if len(token) <= WS_TOKEN_SIZE_WARNING_THRESHOLD or route in _ws_token_size_warned:
        return
    _ws_token_size_warned.add(route)
    logger.warning(
        "The Bokeh session token for %r is %d bytes. The browser sends this "
        "token in the 'Sec-WebSocket-Protocol' header when opening the "
        "WebSocket connection. Some proxies reject request headers larger than "
        "8 kB (e.g. nginx 'large_client_header_buffers'); if yours does, the "
        "connection will fail with 'Could not open websocket'. This is only a "
        "problem if you actually see that error - if the app connects fine you "
        "can ignore this message. Otherwise, raise the proxy's request-header "
        "buffer or reduce the token size (e.g. `panel serve --exclude-cookies "
        "...`). See "
        "https://panel.holoviz.org/how_to/authentication/trouble_shooting.html",
        route, len(token),
    )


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


def compile_route_template(route: str) -> tuple[str, tuple[str, ...]]:
    """
    Translate a FastAPI-style route template into a regex source string
    and the tuple of parameter names it captures.

    Literal segments are escaped so that a mixed route such as
    ``/user/{name}/detail`` matches only the literal parts it declares.
    A trailing ``{name:path}`` segment is optional, so that an app served
    on ``/app/{subpath:path}`` handles ``/app`` itself as well as any
    path below it.
    """
    if route == '/':
        return '/', ()
    segments = route.lstrip('/').split('/')
    source, params = '', []
    for i, segment in enumerate(segments):
        match = _PATH_TEMPLATE_PATTERN.fullmatch(segment)
        if match:
            name = match.group('name')
            converter = match.group('converter') or 'str'
            params.append(name)
            group = f"(?P<{name}>{_PATH_TEMPLATE_CONVERTERS[converter]})"
            if converter == 'path' and i == len(segments) - 1:
                source += f"(?:/{group})?"
            else:
                source += f"/{group}"
            continue
        if '{' in segment or '}' in segment:
            raise ValueError(
                f"Invalid path template segment {segment!r} in route {route!r}."
            )
        source += '/' + re.escape(segment)
    return source, tuple(params)


def subpath_routes(
    apps: dict[str, t.Any], subpaths: bool | Iterable[str] | None, skip: Iterable[str] = ()
) -> dict[str, t.Any]:
    """
    Rewrite the routes of the selected applications, e.g. ``/app`` to
    ``/app/{subpath:path}``, so that each also handles every path below
    its route. ``subpaths`` is True to select every application or the
    names of the applications to select, where selecting an application
    also selects the root route if it serves the same application, as
    ``--index`` does.
    """
    if not subpaths:
        return dict(apps)
    names = None if subpaths is True else {str(name).strip('/') for name in subpaths}
    skip = set(skip)

    def selected(route: str) -> bool:
        return (
            route not in skip and subpath_param(route) is None and is_concrete_route(route)
            and (names is None or route.strip('/') in names)
        )

    chosen = {id(app) for route, app in apps.items() if selected(route)}
    sources: dict[str, str] = {}
    for source, app in apps.items():
        route = source
        if route not in skip and subpath_param(route) is None and is_concrete_route(route) and id(app) in chosen:
            route = f"{route.rstrip('/')}/{{subpath:path}}"
        if route in sources:
            raise ValueError(
                f"Application routes {source!r} and {sources[route]!r} resolve to the same subpath route."
            )
        sources[route] = source
    return {route: apps[source] for route, source in sources.items()}


def display_route(route: str) -> str:
    """
    The path an application route is reached on, i.e. without the
    subpath an application handling its subpaths captures.
    """
    if subpath_param(route) is None:
        return route
    return _SUBPATH_TEMPLATE.sub('', _SUBPATH_ROUTE.sub('', route)) or '/'


def _path_template_to_tornado_route(route: str) -> str:
    """
    Convert FastAPI-style route templates into Tornado-compatible regex routes.
    """
    if route == '/' or ('{' not in route and '}' not in route):
        return route
    pattern, params = compile_route_template(route)
    return pattern if params else route


_ASCII = ''.join(map(chr, range(128)))

def _quote_non_ascii(route: str) -> str:
    """
    Percent-encode non-ASCII characters in an application route.

    Tornado matches routes against the raw, still percent-encoded
    request path, which is what browsers send for non-ASCII URLs.
    """
    return quote(route, safe=_ASCII)


def _tornado_applications(
    apps: dict[str, BkApplication],
) -> tuple[dict[str, BkApplication], dict[str, str]]:
    sources: dict[str, str] = {}
    display_routes = {}
    for route in apps:
        pattern = _quote_non_ascii(_path_template_to_tornado_route(route))
        if pattern in sources:
            raise ValueError(
                f"Application routes {route!r} and {sources[pattern]!r} normalize to the same Tornado route."
            )
        sources[pattern] = route
        if (display := display_route(route)) != route:
            display_routes[pattern] = _quote_non_ascii(display)
    return {pattern: apps[route] for pattern, route in sources.items()}, display_routes


_tasks: set = set()


class _ThreadLoop:
    """
    Event loop owned by a thread, closed once the thread exits.
    """

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()

    def __del__(self) -> None:
        if not self.loop.is_running() and not self.loop.is_closed():
            self.loop.close()


_thread_loops = threading.local()

def async_execute(func: Callable[..., None]) -> None:
    """
    Wrap async event loop scheduling to ensure that with_lock flag
    is propagated from function to partial wrapping it.
    """
    if not state.curdoc or not state.curdoc.session_context:
        wrapper = state._handle_exception_wrapper(func)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Reuse the thread's loop, each new loop holds sockets until it is closed
            owner = getattr(_thread_loops, 'owner', None)
            if owner is None or owner.loop.is_closed():
                owner = _thread_loops.owner = _ThreadLoop()
            loop = owner.loop
            asyncio.set_event_loop(loop)
            loop.run_until_complete(wrapper())
            return
        # Avoid creating IOLoop if one is not already associated
        # with the asyncio loop or we're on a child thread
        if hasattr(IOLoop, '_ioloop_for_asyncio') and loop in IOLoop._ioloop_for_asyncio:
            ioloop = IOLoop._ioloop_for_asyncio[loop]
        elif threading.current_thread() is not threading.main_thread():
            ioloop = IOLoop.current()
        else:
            ioloop = None
        if ioloop is None:
            task = asyncio.ensure_future(wrapper())
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
        else:
            ioloop.add_callback(wrapper)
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
    history = -1 if config._admin else config.session_history
    with state._session_info_lock:
        info = state.session_info
        sessions = info['sessions']
        if not config._admin and (history == 0 or session_id in sessions):
            return

        if history > 0 and len(sessions) >= history:
            old_history = list(sessions.items())
            sessions = dict(old_history[-(history-1):])
        else:
            sessions = dict(sessions)
        request = session_context.request
        user_agent = request.headers.get('User-Agent') if request else None
        sessions[session_id] = {
            'launched': dt.datetime.now().timestamp(),
            'started': None,
            'rendered': None,
            'ended': None,
            'user_agent': user_agent
        }
        state.session_info = {**info, 'total': info['total'] + 1, 'sessions': sessions}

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

    from ..theme.base import design_template_variables
    context = {**design_template_variables(), **template_variables}
    if context.get('template_resources') and not isinstance(bundle, tuple):
        context['template_resources'] = dedupe_template_resources(
            context['template_resources'], bundle
        )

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
        if resources.mode in ('server', 'cdn') and state._is_server_session:
            for name in config._bundle_preloads:
                if component := panel_extension._bundled.get(name):
                    bundle.preloads.update(component._preload_urls())
        html = html_page_for_render_items(
            bundle, {}, [render_item], title, template=template,
            template_variables=template_variables
        )
        if config.global_loading_spinner:
            html = html.replace(
                '<body>', f'<body class="{" ".join(_loading_css_classes())}">'
            )
    return html


def autoload_js_script(doc, resources, token, element_id, app_path, absolute_url, absolute=False):
    resources = Resources.from_bokeh(resources, absolute=absolute)
    if resources.mode == 'server':
        # Load the stylesheets of the components from the same server as
        # the JS, including those of components that are added later on.
        dist_url = resources.adjust_paths([LOCAL_DIST])[0]
        doc._template_variables['dist_url'] = dist_url
        for root in doc.roots:
            patch_model_css(root, dist_url=dist_url)
    bundle = bundle_resources(doc.roots, resources)

    render_items = [RenderItem(token=token, elementid=element_id, use_for_title=False)]
    bundle.add(Script(script_for_render_items({}, render_items, app_path=app_path, absolute_url=absolute_url)))

    return AUTOLOAD_JS.render(bundle=bundle, elementid=element_id)


#---------------------------------------------------------------------
# Transport neutral request handling
#
# The helpers below implement the parts of request handling that are
# independent of the web framework, so that the Tornado handlers further
# down and the ASGI implementation in panel.io.asgi share one behavior.
#---------------------------------------------------------------------

class AuthorizationResult(t.NamedTuple):
    """
    Outcome of evaluating ``config.authorize_callback`` for a request.

    ``authorized`` is None when the callback asked for a redirect, in
    which case ``redirect`` holds the target URL.
    """

    authorized: bool | None
    error: str | None
    redirect: str | None = None


def authorize_request(path: str, session: bool = False) -> AuthorizationResult:
    """
    Determine whether the current user is authorized to access an app.

    Parameters
    ----------
    path: str
        The URL path the user is trying to access.
    session: bool
        Whether the check is being performed inside a session, in which
        case a globally configured callback is skipped since it already
        ran for the HTTP request.
    """
    auth_cb = config.authorize_callback
    # If inside a session ensure the authorize callback is not global
    if not auth_cb or (session and auth_cb is config._param__private.values['authorize_callback']):
        return AuthorizationResult(True, None)
    authorized = False
    auth_params = inspect.signature(auth_cb).parameters
    auth_args: tuple[dict[str, t.Any] | None] | tuple[dict[str, t.Any] | None, str]
    if len(auth_params) == 1:
        auth_args = (state.user_info,)
    elif len(auth_params) == 2:
        auth_args = (state.user_info, path,)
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
            return AuthorizationResult(None, None, authorized)
        elif not authorized:
            auth_error = (
                f'Access denied! User {state.user!r} is not authorized '
                f'for the given app {path!r}.'
            )
        if authorized:
            auth_error = None
    except Exception:
        auth_error = f'Authorization callback errored. Could not validate user {state.user}.'
        logger.warning(auth_error)
    return AuthorizationResult(bool(authorized), auth_error)


def _app_route_path(path: str, suffix: str) -> str:
    if suffix and path.endswith(suffix):
        return path[:-len(suffix)] or '/'
    return path


def authorize_app_request(
    application: t.Any, request: t.Any, payload: TokenPayload | dict[str, t.Any], suffix: str = ''
) -> AuthorizationResult:
    """
    Run the global authorization callback for a request to an application
    route, e.g. its document, ``autoload.js`` or websocket.

    The callback receives the path of the application itself, i.e. the
    request path without the route ``suffix``, and reads the user from a
    temporary session built from the request ``payload``.
    """
    if not config.authorize_callback:
        return AuthorizationResult(True, None)
    temp_session = generate_session(application, request, payload, initialize=False)
    with set_curdoc(temp_session.document):
        return authorize_request(_app_route_path(request.path, suffix))


def render_auth_error(auth_error: str) -> str:
    """
    Render the authorization error page for the given message.
    """
    if config.auth_template:
        with open(config.auth_template, encoding='utf-8') as f:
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


def token_payload_for_request(app: t.Any, request: t.Any) -> TokenPayload:
    """
    Build the session token payload for a request.

    Parameters
    ----------
    app:
        An object declaring the ``include_headers``, ``exclude_headers``,
        ``include_cookies`` and ``exclude_cookies`` filters, i.e. either a
        ``BokehTornado`` application or a ``BokehServerCore``.
    request:
        Any request exposing the ``bokeh.server.request.RequestLike``
        interface, i.e. a Tornado ``HTTPServerRequest`` or a
        ``bokeh.server.request.ServerRequest``.
    """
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
    payload: TokenPayload = {'headers': headers, 'cookies': cookies, 'arguments': arguments}
    return payload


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
    Removes the cookies, the authenticated user and all headers that may
    carry credentials from a Tornado ``HTTPServerRequest`` or a Bokeh
    ``ServerRequest`` so that a session created for it does not see them.
    """
    names = [name for name in request.headers if not _is_public_header(name)]
    if isinstance(request.headers, HTTPHeaders):
        for name in names:
            del request.headers[name]
        request.__dict__.pop('_cookies', None)
    else:
        request.headers = Headers({k: v for k, v in request.headers.items() if k not in names})
        request.cookies = {}
        request.user = None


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
        The ``BokehTornado`` application or ``BokehServerCore``.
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
        request_payload = token_payload_for_request(app, request)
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


# Sessions being created for reuse, by event loop and session key
_PENDING_SESSIONS: dict[tuple[asyncio.AbstractEventLoop, t.Any], asyncio.Future] = {}


def _default_session_key(request: t.Any) -> tuple[str, str]:
    return (request.path, request.arguments.get('theme', [b'default'])[0].decode('utf-8', 'replace'))


async def resolve_session(
    request: t.Any,
    create_session: Callable[[], Awaitable[ServerSession]],
    path: str | None = None, app_route: str | None = None
) -> ServerSession:
    """
    Resolve the session for a request, reusing an existing session if
    ``config.reuse_sessions`` is enabled.

    Parameters
    ----------
    request:
        The request the session is being created for.
    create_session:
        Zero-argument coroutine function creating a new session.
    path: str
        The application path, defaults to the request path.
    app_route: str
        The route of the application serving the request.
    """
    session, _ = await _resolve_session(request, create_session, path, app_route)
    return session


async def _resolve_session(
    request: t.Any,
    create_session: Callable[[], Awaitable[ServerSession]],
    path: str | None = None, app_route: str | None = None
) -> tuple[ServerSession, bool]:
    """
    Resolves the session like resolve_session and also returns whether
    it is a session reused from another request.
    """
    from ..config import config
    if not config.reuse_sessions:
        return await create_session(), False
    app_path: str = request.path if path is None else path
    # A reused session keeps the page it rendered first, and an app
    # handling its subpaths renders a different page on each of them,
    # which would each be cached for good, so only its root is reused.
    subpath = subpath_param(app_route)
    if subpath and getattr(request, 'route_params', {}).get(subpath):
        return await create_session(), False
    loop = asyncio.get_running_loop()
    while True:
        # The app may set its own session_key_func when the first session
        # is created, so the key is recomputed after waiting on one.
        key_func = state._session_key_funcs.get(app_path) or config.session_key_func or _default_session_key
        key = key_func(request)
        session = state._sessions.get(key)
        if session is not None:
            return session, True
        # Requests arriving while the session is created await it, rather
        # than each creating one that all but the last then leak.
        pending = _PENDING_SESSIONS.get((loop, key))
        if pending is None:
            break
        await asyncio.shield(pending)
    future = _PENDING_SESSIONS[(loop, key)] = loop.create_future()
    try:
        session = await create_session()
        with set_curdoc(session.document):
            app_key_func = config.session_key_func or key_func
            session_key = key if app_key_func is key_func else app_key_func(request)
            state._session_key_funcs[app_path] = app_key_func
            # Distinct initial keys can map to the same app-defined key.
            cached = state._sessions.setdefault(session_key, session)
            if cached is not session:
                return cached, True
            session.block_expiration()
    finally:
        del _PENDING_SESSIONS[(loop, key)]
        future.set_result(None)
    return session, False


_REGEX_TOKENS = ('(', ')', '[', ']', '{', '}', '?', '+', '*', '|', '\\', '^', '$')


def is_concrete_route(route: str) -> bool:
    """
    Whether a route is a literal path rather than a pattern or template.
    """
    return not any(token in route for token in _REGEX_TOKENS)


def index_redirect(app_paths: Mapping[str, t.Any] | Iterable[str], use_redirect: bool) -> str | None:
    """
    Return the relative redirect target for the root URL, if the root
    should redirect to the single served application instead of rendering
    an index page.
    """
    routes = [display_route(route) for route in app_paths]
    if use_redirect and len(routes) == 1 and is_concrete_route(routes[0]) and routes[0] != '/':
        return f'.{routes[0]}'
    return None


def index_page_items(
    app_paths: Iterable[str], prefix: str, index: str | None = None, uri: str = '/'
) -> list[str] | list[tuple[str, str]]:
    """
    Compute the items rendered on the index page.

    Without a custom index a sorted list of slugs is returned, matching
    Bokeh's default template. With a custom index a sorted list of
    ``(slug, title)`` tuples is returned, applying ``config.index_titles``.
    """
    app_paths = [display_route(route) for route in app_paths]
    if index is None:
        return sorted(app_paths)
    uri_path = urlparse(uri).path
    items = []
    for raw_slug in app_paths:
        default_title = raw_slug[1:]
        slug = (
            raw_slug
            if uri_path.endswith("/") or not prefix
            else f"{prefix}{raw_slug}"
        )
        title = config.index_titles.get(
            raw_slug, config.index_titles.get(slug, default_title)
        )
        items.append((slug, title))
    return sorted(items, key=lambda app: app[1])


def render_index_page(
    app_paths: Iterable[str], prefix: str, index: str | None = None, uri: str = '/'
) -> str:
    """
    Render the index page listing the available applications.

    Both the Bokeh default (``app_index.html``) and Panel's own index are
    Tornado templates, so they are rendered with a ``tornado.template``
    loader rooted at Bokeh's views directory. Absolute ``index`` paths
    resolve correctly since ``os.path.join`` ignores the root for them,
    which is the same resolution Tornado's ``RequestHandler.render``
    performs.
    """
    import bokeh.server.views

    from tornado.template import Loader
    items = index_page_items(app_paths, prefix, index=index, uri=uri)
    root = os.path.dirname(t.cast('str', bokeh.server.views.__file__))
    template = Loader(root).load(index or 'app_index.html')
    return template.generate(
        prefix=prefix, items=items, PANEL_CDN=CDN_DIST, page=page_theme
    ).decode('utf-8')


def resolve_component_resource(path: str) -> str:
    """
    Resolve a component resource URL path to a file on disk.

    ``ComponentResourceHandler.parse_url_path`` only ever accesses
    ``self._resource_attrs``, which is a class attribute, so it can be
    called without instantiating the handler.
    """
    self_ = t.cast('ComponentResourceHandler', ComponentResourceHandler)
    return ComponentResourceHandler.parse_url_path(self_, path)


def validate_static_dirs(static_dirs: Mapping[str, str]) -> dict[str, str]:
    """
    Validate a mapping of URL slugs to static directories and return it
    with normalized slugs and absolute paths.
    """
    static: dict[str, str] = {}
    for slug, path in static_dirs.items():
        if not slug.startswith('/'):
            slug = '/' + slug
        if slug == '/static':
            raise ValueError("Static file route may not use /static "
                             "this is reserved for internal use.")
        path = fullpath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Cannot serve non-existent path {path}")
        static[slug] = path
    return static


def _track_document_lock(func):
    if inspect.iscoroutinefunction(func):
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            with _owning_document_lock(self):
                return await func(self, *args, **kwargs)
    else:
        # An async callback is awaited after this returns, so its
        # coroutine has to own the lock while it runs too.
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            return _run_owning_document_lock(self, func, self, *args, **kwargs)
    wrapper._panel_tracks_lock = True  # type: ignore[attr-defined]
    return wrapper


def _tag_held_patch_events(func):
    """
    Records the connection a patch was received on on the frontend
    changes it leaves held on the Document. Bokeh only skips the
    originating connection while the patch is being applied, so when a
    hold dispatches the change later it would otherwise be echoed back
    to the client and revert anything changed there since.
    """
    @wraps(func)
    async def wrapper(self, message, connection):
        try:
            return await func(self, message, connection)
        finally:
            for event in list(self.document.callbacks._held_events):
                if getattr(event, 'setter', None) is self and getattr(event, '_panel_patch_connection', None) is None:
                    event._panel_patch_connection = connection
    return wrapper


def _skip_patch_connection(document_patched):
    @wraps(document_patched)
    def wrapper(self, event):
        connection = getattr(event, '_panel_patch_connection', None)
        if connection is None:
            return document_patched(self, event)
        current = self._current_patch_connection
        self._current_patch_connection = connection
        try:
            return document_patched(self, event)
        finally:
            self._current_patch_connection = current
    wrapper._panel_skips_patch_connection = True  # type: ignore[attr-defined]
    return wrapper


# Record which context holds the document lock so state._unblocked can
# tell the holder apart from other threads while the lock is taken.
if not getattr(ServerSession.with_document_locked.__wrapped__, '_panel_tracks_lock', False):  # type: ignore[attr-defined]
    ServerSession.with_document_locked = _needs_document_lock(  # type: ignore[method-assign]
        _track_document_lock(ServerSession.with_document_locked.__wrapped__)  # type: ignore[attr-defined]
    )
    ServerSession._handle_push = _needs_document_lock_on_loop(  # type: ignore[method-assign]
        _track_document_lock(ServerSession._handle_push.__wrapped__)  # type: ignore[attr-defined]
    )
    ServerSession._handle_patch = _needs_document_lock_on_loop(  # type: ignore[method-assign]
        _track_document_lock(_tag_held_patch_events(ServerSession._handle_patch.__wrapped__))  # type: ignore[attr-defined]
    )

def _serialize_patches(pending):
    """
    Serializes the changes a locked callback made into one message per
    run of consecutive changes written to the same connections, rather
    than Bokeh's one message per change, so changes Panel hands to Bokeh
    (e.g. a held batch that could not be written immediately) still
    reach the client together.
    """
    groups: list[tuple[t.Any, list[DocumentPatchedEvent]]] = []
    for patch in pending:
        if groups and groups[-1][0].connections == patch.connections and groups[-1][0].protocol is patch.protocol:
            groups[-1][1].append(patch.event)
        else:
            groups.append((patch, [patch.event]))
    messages = []
    for patch, events in groups:
        with patch_curdoc(patch.event.document):
            message = patch.protocol.create('PATCH-DOC', events)
            message.prepare()
        messages.append((message, patch.connections))
    return messages

if hasattr(bk_session, '_PendingPatch') and hasattr(bk_session, '_serialize_patches'):
    bk_session._serialize_patches = _serialize_patches

if not getattr(ServerSession._send_pending_patches, '_panel_tracks_unwritten', False):
    _bk_send_pending_patches = ServerSession._send_pending_patches

    @wraps(_bk_send_pending_patches)
    def _send_pending_patches(self, pending):
        return _send_pending_patches_tracked(_bk_send_pending_patches, self, pending)

    _send_pending_patches._panel_tracks_unwritten = True  # type: ignore[attr-defined]
    ServerSession._send_pending_patches = _send_pending_patches  # type: ignore[method-assign]

if not getattr(ServerSession._document_patched, '_panel_skips_patch_connection', False):
    ServerSession._document_patched = _skip_patch_connection(  # type: ignore[method-assign]
        ServerSession._document_patched
    )


def app_route_order(route: str) -> tuple[int, int, bool]:
    """
    The key ordering overlapping application routes, so that the more
    specific route is matched first, e.g. ``/app/{subpath:path}`` before
    ``/{user}``, and an application handling the subpaths of its route
    after one of the same specificity that does not.
    """
    count, length = route_specificity(route)
    return -count, -length, subpath_param(route) is not None


def _match_subpath_routes_last(app: tornado.web.Application) -> None:
    """
    Bokeh matches the routes of applications before all other routes, so
    an application handling the subpaths of its route, e.g. one served on
    ``/{subpath:path}``, would otherwise shadow the static files and other
    endpoints. When an application handles its subpaths the application
    routes are matched after those instead, ordered by how specific they
    are, followed only by the index page, which an application served on
    the root should replace.
    """
    rules = app.wildcard_router.rules
    apps, index, other = [], [], []
    for rule in rules:
        if rule.target_kwargs.get('application_context') is not None:
            apps.append(rule)
        elif rule.target is RootHandler:
            index.append(rule)
        else:
            other.append(rule)
    if any(subpath_param(rule.target_kwargs['application_context'].url) for rule in apps):
        apps.sort(key=lambda rule: app_route_order(rule.target_kwargs['application_context'].url))
        rules[:] = other + apps + index


# Patch Server to attach task factory to asyncio loop and handle Admin server context
class Server(BokehServer):

    def __init__(self, *args, num_loops=1, **kwargs):
        # Tornado application setting; gzips the pages, scripts and
        # stylesheets served to clients accepting it.
        kwargs.setdefault('compress_response', True)
        kwargs['websocket_nodelay'] = bool(kwargs.get('websocket_nodelay', False))
        self._loop_group = self._sticky_worker = None
        if num_loops != 1:
            from .loops import LoopGroup
            kwargs.pop('num_procs_mode', None)
            self._loop_group = LoopGroup(self, num_loops, *args, **kwargs)
        else:
            worker = self._sticky_worker = self._start_sticky_workers(args, kwargs)
            if worker is None:
                super().__init__(*args, **kwargs)
            else:
                with worker.without_binding():
                    super().__init__(*args, **{**kwargs, 'num_procs': 1})
                worker.attach(self)
            self._tornado.use_xheaders = bool(kwargs.get('use_xheaders'))  # type: ignore[attr-defined]
            _match_subpath_routes_last(self._tornado)
        self._autoreload_stop_event = None
        if state._admin_context:
            state._admin_context._loop = self._loop

    def get_session(self, app_path, session_id):
        if self._loop_group is not None:
            worker = self._loop_group.owners.get(session_id)
            if worker is not None:
                return worker.app.get_session(app_path, session_id)
        return super().get_session(app_path, session_id)

    def get_sessions(self, app_path=None):
        if self._loop_group is not None:
            return self._loop_group.get_sessions(app_path)
        return super().get_sessions(app_path)

    def unlisten(self):
        if self._loop_group is not None:
            self._loop_group.acceptor.stop()
        super().unlisten()

    @staticmethod
    def _start_sticky_workers(args, kwargs):
        """
        With ``num_procs > 1`` in sticky mode forks the workers behind a
        dispatcher. Returns the ``StickyWorker`` in each worker; the
        parent process stays in the dispatcher until it exits.
        """
        from collections.abc import Mapping

        from bokeh.server.server import _ServerOpts
        from bokeh.server.util import bind_sockets
        from tornado.process import cpu_count

        from .sticky import (
            StickyDispatcher, StickyWorker, start_workers, sticky_supported,
        )

        mode = kwargs.pop('num_procs_mode', None) or 'sticky'
        if mode not in ('sticky', 'shared'):
            raise ValueError(f"num_procs_mode must be 'sticky' or 'shared', got {mode!r}")
        num_procs = kwargs.get('num_procs', 1)
        if num_procs is None or num_procs <= 0:
            num_procs = cpu_count()
        if num_procs == 1 or mode == 'shared':
            return None
        io_loop = kwargs.get('io_loop', args[1] if len(args) > 1 else None)
        http_server_kwargs = kwargs.get(
            'http_server_kwargs', args[2] if len(args) > 2 else None
        )
        opts = _ServerOpts(dict(kwargs))
        reason = sticky_supported(
            {'ssl_certfile': opts.ssl_certfile, 'unix_socket': opts.unix_socket},
            io_loop, http_server_kwargs
        )
        if reason is not None:
            logger.warning(
                "Sticky --num-procs routing is disabled because %s; workers "
                "share the listening socket instead.", reason
            )
            return None
        applications = args[0] if args else kwargs.get('applications')
        if isinstance(applications, Mapping):
            apps = list(applications.values())
        else:
            apps = [applications]
        if not all(getattr(app, 'safe_to_fork', True) for app in apps):
            raise RuntimeError(
                'User application code has run before attempting to start '
                'multiple processes. This is considered an unsafe operation.'
            )
        sockets, port = bind_sockets(opts.address, opts.port)
        logger.info(
            "Starting %d workers behind a sticky dispatcher (process id: %d)",
            num_procs, os.getpid()
        )
        dispatcher = StickyDispatcher(sockets, num_procs)
        index = start_workers(dispatcher)
        assert dispatcher.control is not None
        return StickyWorker(index, dispatcher.control, port)

    def start(self) -> None:
        super().start()
        # Route Bokeh's asyncio.to_thread offloading (locked callbacks and
        # eligible Document initialization) through Panel's bounded thread
        # pool so --num-threads bounds it.
        if self._loop_group is None:
            state._install_thread_pool(self._loop.asyncio_loop)
        else:
            self._loop_group.start()
        if state._admin_context:
            self._loop.add_callback(state._admin_context.run_load_hook)
        if state._setup_module and state._setup_file_callback:
            self._loop.add_callback(state._setup_file_callback)
        if config.autoreload:
            from .reload import setup_autoreload_watcher
            self._autoreload_stop_event = stop_event = asyncio.Event()
            self._autoreload_task = self._loop.asyncio_loop.create_task(setup_autoreload_watcher(stop_event))

    async def _stop_autoreload(self) -> None:
        for event in state._watch_events:
            event.set()
        state._watch_events.clear()
        self._autoreload_stop_event.set()
        try:
            await self._autoreload_task
        except asyncio.CancelledError:
            pass
        except Exception:
            # A failed watcher must not keep the server from stopping.
            logger.exception('Autoreload watcher failed')

    def stop(self, wait: bool = True) -> None:
        if self._loop_group is not None:
            self._loop_group.stop(wait)
        if self._autoreload_stop_event:
            # For the stop event to be processed we have to restart
            # the IOLoop briefly, ensuring an orderly cleanup
            try:
                self._loop.asyncio_loop.run_until_complete(self._stop_autoreload())
            except RuntimeError:
                pass # Ignore if the event loop is still running
        if self._sticky_worker is not None:
            self._sticky_worker.detach()
        super().stop(wait=wait)
        if state._admin_context:
            state._admin_context.run_unload_hook()

    async def stop_async(self) -> None:
        if self._loop_group is not None:
            await self._loop_group.stop_async()
        if self._autoreload_stop_event:
            await self._stop_autoreload()
        if self._sticky_worker is not None:
            self._sticky_worker.detach()
        await super().stop_async()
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
            return login_redirect_url(self, self.application.auth_provider.get_login_url(self))
        if self.application.auth_provider.login_url is not None:
            return login_redirect_url(self, self.application.auth_provider.login_url)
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


bokeh.server.contexts._RequestProxy = RequestProxy  # type: ignore[misc]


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
    # Optional groups that did not participate in the match are None
    route_params = {str(i): value for i, value in enumerate(args) if value is not None}
    route_params.update({str(key): value for key, value in kwargs.items() if value is not None})
    sanitized_params, _ = _sanitize_route_context(route_params, app_path=None)
    return sanitized_params


def _set_request_route_context(handler: t.Any, *args, suffix: str = '', **kwargs) -> None:
    request = handler.request
    raw_route_params = _route_params(args, kwargs)
    raw_app_path = _normalize_app_path(request.path, handler.application.prefix, suffix=suffix)
    request.route_params, request.app_path = _sanitize_route_context(raw_route_params, raw_app_path)
    # The path a proxy serves the server on, which the request path lacks
    request.proxy_root_path = proxy_root_path(handler)


def _admin_access(handler: t.Any) -> AdminAccess:
    """
    Checks a request to an application route against the admin access
    configuration, which only restricts the admin application.
    """
    if not admin_protected() or not is_admin_application(handler.application_context.application):
        return AdminAccess(True)
    return check_admin_access(handler.current_user, handler.get_cookie(ADMIN_COOKIE))


def _bind_handler_user(handler: t.Any) -> None:
    provider = handler.application.auth_provider
    if provider.get_user is not None or provider.get_user_async is not None:
        bind_request_user(handler.request, handler.current_user)


async def _get_owned_session(
    handler: t.Any, get_session: Callable[[], Awaitable[ServerSession]]
) -> ServerSession:
    sanitize_token_argument(handler.application, handler.application_context, handler.request)
    session = await get_session()
    if not session_user_allowed(session, handler.request):
        raise HTTPError(403, reason='Not authorized to access this session')
    return session


class DocHandler(LoginUrlMixin, BkDocHandler):

    @authenticated  # type: ignore
    async def get_session(self) -> ServerSession:
        _bind_handler_user(self)
        session, self._reused_session = await _resolve_session(
            self.request, partial(_get_owned_session, self, super().get_session),  # type: ignore
            app_route=self.application_context.url
        )
        return session

    def _generate_token_payload(self) -> TokenPayload:
        payload = token_payload_for_request(self.application, self.request)
        payload.update(self.application_context.application.process_request(self.request))  # type: ignore
        return payload

    def _authorize(self, session: bool = False) -> tuple[bool | None, str | None]:
        """
        Determine if user is authorized to access this application.
        """
        result = authorize_request(self.request.path, session=session)
        if result.redirect is not None:
            self.redirect(result.redirect)
            return None, None
        return result.authorized, result.error

    def _render_auth_error(self, auth_error: str) -> str:
        return render_auth_error(auth_error)

    @authenticated
    async def get(self, *args, **kwargs):
        # Prevent the browser from caching the document page. The page embeds
        # a short-lived Bokeh session token; a cached page served after a
        # logout/login cycle would carry a stale token and the subsequent
        # WebSocket connection would fail (see e.g. holoviz/panel#8634).
        self.set_header("Cache-Control", "no-store")
        access = _admin_access(self)
        if access.login:
            self.redirect(relative_endpoint(self.request.path, LOGIN_ENDPOINT))
            return
        elif not access.allowed:
            self.set_status(403)
            self.set_header("Content-Type", 'text/html')
            self.write(self._render_auth_error(t.cast('str', access.error)))
            return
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
        self._reused_session = False
        session = await self.get_session()
        if self._reused_session:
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
        _warn_if_ws_token_too_large(self.application_context.url, token)
        logger.info(LOG_SESSION_CREATED, id(session.document))
        status = state._response_status.get(session.document, 200)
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
                status = 403

        self.set_status(status)
        self.set_header("Content-Type", 'text/html')
        self.write(page)

# Patch Bokeh Autoload handler
class AutoloadJsHandler(LoginUrlMixin, BkAutoloadJsHandler):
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
    async def get(self, *args, **kwargs) -> None:  # type: ignore[override]
        _set_request_route_context(self, *args, suffix='/autoload.js', **kwargs)
        if not _admin_access(self).allowed:
            self.send_error(status_code=403, reason='Not authorized to access the admin panel')
            return
        if not credentials_allowed(self.request, self._allowlist):
            strip_request_credentials(self.request)
        payload = token_payload_for_request(self.application, self.request)
        payload.update(self.application_context.application.process_request(self.request))  # type: ignore[attr-defined,typeddict-item]
        if not authorize_app_request(self.application, self.request, payload, '/autoload.js').authorized:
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
        _warn_if_ws_token_too_large(self.application_context.url, session.token)
        with set_curdoc(session.document):
            if not authorize_request(_app_route_path(self.request.path, '/autoload.js'), session=True).authorized:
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
        elif not _admin_access(self).allowed:
            logger.debug(
                "Rejecting unauthorized WebSocket connection to admin panel %r with 403.",
                self.request.path
            )
            self.set_status(403)
            self.finish()
        # Session tokens are not bound to an application, so the
        # authorization callback must also run when the websocket connects.
        elif not authorize_app_request(
            self.application, self.request,
            token_payload_for_request(self.application, self.request), '/ws'
        ).authorized:
            logger.debug(
                "Rejecting unauthorized WebSocket connection to %r with 403.",
                self.request.path
            )
            self.set_status(403)
            self.finish()

    def open(self, *args, **kwargs):
        _set_request_route_context(self, *args, suffix='/ws', **kwargs)
        result = super().open()
        if self.settings.get('websocket_nodelay', False):
            self.set_nodelay(True)
        return result

    async def _async_open(self, token: str) -> None:
        payload, session_id, expires_in = _validate_token_for_resign(
            token, secret_key=self.application.secret_key, signed=self.application.sign_sessions
        )
        request_data = self.application_context.application.process_request(self.request)  # type: ignore[arg-type]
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
            result = authorize_request(_app_route_path(self.request.path, '/ws'), session=True)
        if not result.authorized:
            logger.debug("Closing unauthorized WebSocket connection to %r.", self.request.path)
            self.close(1008, 'Not authorized to access this application')
            return
        return await super()._async_open(token)


_BaseMetadataHandler = per_app_patterns[2][1] if len(per_app_patterns) > 2 else BkMetadataHandler

class MetadataHandler(LoginUrlMixin, _BaseMetadataHandler):  # type: ignore[valid-type,misc]
    """
    Serves the metadata of an application with the route it is reached
    on rather than the regex the route compiles to.
    """

    @authenticated
    async def get(self, *args, **kwargs) -> None:
        data = self.application_context.application.metadata
        if callable(data):
            data = data()
        self.set_header("Content-Type", 'application/json')
        route = self.application_context.url
        url = self.settings.get('panel_display_routes', {}).get(route) or display_route(route)
        self.write(json.dumps({'url': url, 'data': data or {}}))


per_app_patterns[:] = [
    (r'/ws', WSHandler),
    (r'/metadata', MetadataHandler),
    (r'/autoload.js', AutoloadJsHandler),
    (r'/?', DocHandler),
]

class AdminLoginHandler(RequestHandler):
    """
    Serves the password login page of the admin panel.
    """

    def get(self):
        self.set_header("Cache-Control", "no-store")
        self.write(render_admin_login())

    def post(self):
        if validate_admin_password(self.get_argument('password', '')):
            secure = self.request.protocol == 'https'
            self.add_header('Set-Cookie', admin_cookie(create_admin_token(), secure=secure))
            self.redirect(admin_document_url(self.request.path))
            return
        self.set_status(401)
        self.write(render_admin_login(INVALID_PASSWORD))


class AdminLogoutHandler(RequestHandler):
    """
    Clears the admin cookie and returns to the admin login page.
    """

    def get(self):
        self.add_header('Set-Cookie', admin_cookie(None))
        self.redirect(LOGIN_ENDPOINT)


def admin_auth_patterns(admin_path: str) -> list[tuple[str, type[RequestHandler]]]:
    """
    The routes of the admin login and logout pages, if the admin panel is
    password protected.
    """
    if not config.admin_password:
        return []
    admin_path = admin_path.rstrip('/')
    return [
        (f'{admin_path}/{LOGIN_ENDPOINT}', AdminLoginHandler),
        (f'{admin_path}/{LOGOUT_ENDPOINT}', AdminLogoutHandler),
    ]


class RootHandler(LoginUrlMixin, BkRootHandler):
    """
    Custom RootHandler that provides the CDN_DIST directory as a
    template variable.
    """

    _regex_tokens = _REGEX_TOKENS

    @classmethod
    def _is_concrete_route(cls, route: str) -> bool:
        return is_concrete_route(route)

    @authenticated
    async def get(self, *args, **kwargs):
        display_routes = self.settings.get('panel_display_routes', {})
        routes = [display_routes.get(route, route) for route in self.applications]
        if (redirect := index_redirect(routes, self.use_redirect)) is not None:
            # The prefixed root may be requested without a trailing slash
            self.redirect(relative_url(self.request.path, f'{self.prefix}{redirect[1:]}'))
            return
        items = index_page_items(
            routes, self.prefix, index=self.index, uri=self.request.uri
        )
        self.render(self.index or 'app_index.html', prefix=self.prefix, items=items)

    def render(self, *args, **kwargs):
        kwargs['PANEL_CDN'] = CDN_DIST
        kwargs['page'] = page_theme
        return super().render(*args, **kwargs)

toplevel_patterns[0] = (r'/?', RootHandler)
bokeh.server.tornado.RootHandler = RootHandler  # type: ignore


# A directory named after an exact package version, e.g.
# bundled/datatabulator/tabulator-tables@6.7.1/, never changes its contents
# while a range such as @^1.10.0 may be upgraded in place.
# Tornado hands get_cache_time the path with native separators
_VERSIONED_PATH_RE = re.compile(r'@v?\d+\.\d+\.\d+[\w.+-]*[\\/]')


_GZIP_CACHE: dict[tuple[str, int, int], bytes] = {}

_GZIP_CACHE_SIZE = 256


class PrecompressedStaticMixin:
    """
    Serves compressible static files gzipped from an in-memory cache.

    Tornado's ``compress_response`` gzips every response again on the event
    loop, which for the megabytes of JavaScript a page loads costs more time
    than the smaller transfer saves, so each file is compressed once instead.
    Responses that already carry a ``Content-Encoding`` are left alone by
    Tornado's transform.
    """

    async def get(self, path: str, include_body: bool = True) -> None:
        handled, body = self._precompressed(path)
        if handled:
            return
        if body is None:
            return await super().get(path, include_body)  # type: ignore[misc]
        self.set_headers()  # type: ignore[attr-defined]
        if self.should_return_304():  # type: ignore[attr-defined]
            self.set_status(304)  # type: ignore[attr-defined]
            return
        self.set_header('Content-Length', len(body))  # type: ignore[attr-defined]
        if include_body:
            self.write(body)  # type: ignore[attr-defined]

    def _precompressed(self, path: str) -> tuple[bool, bytes | None]:
        handler = t.cast('StaticFileHandler', self)
        request = handler.request
        if not handler.settings.get('compress_response') or request.method != 'GET':
            return False, None
        if 'gzip' not in request.headers.get('Accept-Encoding', '') or request.headers.get('Range'):
            return False, None
        handler.path = handler.parse_url_path(path)
        absolute = handler.validate_absolute_path(
            handler.root, handler.get_absolute_path(handler.root, handler.path)
        )
        if absolute is None:
            # validate_absolute_path already redirected the request
            return True, None
        handler.absolute_path = absolute
        ctype = handler.get_content_type()
        if not (ctype.startswith('text/') or ctype in GZipContentEncoding.CONTENT_TYPES):
            return False, None
        stat = os.stat(absolute)
        handler.modified = handler.get_modified_time()
        if stat.st_size < GZipContentEncoding.MIN_LENGTH:
            # Streaming forces Tornado to start gzip even for tiny files, leaving
            # its writer open if the client disconnects before the final flush.
            return False, pathlib.Path(absolute).read_bytes()
        key = (absolute, stat.st_mtime_ns, stat.st_size)
        body = _GZIP_CACHE.get(key)
        if body is None:
            with open(absolute, 'rb') as f:
                body = gzip.compress(f.read(), compresslevel=GZipContentEncoding.GZIP_LEVEL, mtime=0)
            if len(_GZIP_CACHE) >= _GZIP_CACHE_SIZE:
                _GZIP_CACHE.clear()
            _GZIP_CACHE[key] = body
        handler.set_header('Content-Encoding', 'gzip')
        return False, body


class PanelStaticHandler(PrecompressedStaticMixin, StaticHandler):
    """
    Serves Bokeh's static resources, compressing each file once.
    """


class ExtensionStaticHandler(PrecompressedStaticMixin, MultiRootStaticHandler):
    """
    Serves the static/extensions/ resources of Panel and other extensions,
    caching versioned urls as long as Bokeh caches its own ``?v=`` urls.
    """

    def get_cache_time(self, path: str, modified, mime_type: str) -> int:
        if 'v' in self.request.arguments or _VERSIONED_PATH_RE.search(path):
            return self.CACHE_MAX_AGE
        return 0


for _i, _pattern in enumerate(toplevel_patterns):
    if _pattern[1] is MultiRootStaticHandler:
        toplevel_patterns[_i] = (
            (_pattern[0], ExtensionStaticHandler, _pattern[2])
            if len(_pattern) == 3 else
            (_pattern[0], ExtensionStaticHandler)
        )
    elif _pattern[1] is StaticHandler:
        toplevel_patterns[_i] = (
            (_pattern[0], PanelStaticHandler, _pattern[2])
            if len(_pattern) == 3 else
            (_pattern[0], PanelStaticHandler)
        )
del _i, _pattern


class AuthenticatedStaticFileHandler(LoginUrlMixin, StaticFileHandler):

    def compute_etag(self):
        # Tornado caches content hashes per path for the process lifetime,
        # so files rebuilt in place would be revalidated with a stale ETag.
        stat = os.stat(self.absolute_path)
        return f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'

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
    # An app handling the subpaths of its route serves its static files
    # below the route itself
    key = _SUBPATH_ROUTE.sub('', key) or '/'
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
    return (route, PanelStaticHandler, {})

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

class ComponentResourceHandler(PrecompressedStaticMixin, StaticFileHandler):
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

    def initialize(self, path: str | t.Literal['root'] = 'root', default_filename: str | None = None, *args: t.Any, **kwargs: t.Any):
        super().initialize(path, default_filename, *args, **kwargs)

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


# Only the <module>/<class>/<attribute>/<path> URLs the handler resolves, so
# that an app served on its subpaths still gets /components and its endpoints
COMPONENT_RESOURCE_PATH = r'[^/]+/[^/]+/(?:{})/.+'.format(
    '|'.join(map(re.escape, ComponentResourceHandler._resource_attrs))
)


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

    Reference: https://panel.holoviz.org/how_to/server/multiple.html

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
    compress: boolean (default=True)
      Whether to gzip HTTP responses for clients that accept it
    subpaths: boolean or list(str) (default=False)
      Whether the apps, or the apps with the given slugs, also handle
      every path below their route, e.g. ``/app/projects/alpha`` as well
      as ``/app``, so that an app can reflect the page it shows in the
      path with ``pn.state.location.sync_path``.
    websocket_nodelay: boolean (default=False)
      Whether to enable ``TCP_NODELAY`` on server websocket connections.
      Reduces small-message latency by avoiding Nagle/delayed-ACK stalls
      at the cost of sending more TCP segments during bulk transfers.
    kwargs: dict
      Additional keyword arguments to pass to Server instance, e.g.
      `prefix` to serve everything under a URL prefix or
      `use_xheaders=True` to trust the X-Forwarded-* headers of a
      reverse proxy for the client IP and the public URL of the server.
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
        fallback = self.fallback
        if self.proxy:
            # Mount the WSGI app at prefix + slug so PATH_INFO keeps its
            # leading slash and SCRIPT_NAME makes url_for generate full URLs.
            mount = self.application.prefix + self.proxy.rstrip('/')

            def mounted(environ, start_response, app=self.fallback.wsgi_application):
                environ['SCRIPT_NAME'] = mount
                environ['PATH_INFO'] = environ['PATH_INFO'][len(mount):] or '/'
                return app(environ, start_response)

            fallback = WSGIContainer(mounted)
        fallback(self.request)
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


class SessionInfoHandler(LoginUrlMixin, AuthRequestHandler):
    """
    Serves ``state.session_info`` as JSON, matching ``PanelASGI``'s
    ``/session_info`` endpoint.
    """

    def initialize(self, legacy: bool = False):
        # The deprecated /rest/session_info route was served by the param
        # REST provider, which nested the value under its parameter name.
        self.legacy = legacy

    def _check_access(self):
        if not check_admin_access(self.current_user, self.get_cookie(ADMIN_COOKIE)).allowed:
            raise HTTPError(403)

    @authenticated
    def get(self):
        self._check_access()
        info = public_session_info()
        if self.legacy:
            info = {'session_info': info}
        self.set_header('Content-Type', 'application/json')
        self.write(json.dumps(info))

    @authenticated
    def head(self):
        self._check_access()
        self.set_header('Content-Type', 'application/json')


def get_session_info_routes():
    """
    Returns the Tornado routes serving ``state.session_info``.
    """
    return [
        (r"/session_info/?", SessionInfoHandler, {}),
        (r"/rest/session_info/?", SessionInfoHandler, {'legacy': True}),
    ]


def get_static_routes(static_dirs):
    """
    Returns a list of tornado routes of StaticFileHandlers given a
    dictionary of slugs and file paths to serve.
    """
    patterns = []
    for slug, path in validate_static_dirs(static_dirs).items():
        patterns.append(
            (rf"{slug}/(.*)", AuthenticatedStaticFileHandler, {"path": path, "default_filename": "index.html"})
        )
    patterns.append((
        f'/{COMPONENT_PATH}({COMPONENT_RESOURCE_PATH})', ComponentResourceHandler, {}
    ))
    return patterns


# Options read by Panel and Tornado that are in no signature we can inspect
_EXTRA_SERVER_OPTIONS = {
    'autoescape', 'autoreload', 'basic_login_template', 'compiled_template_cache',
    'compress_response', 'cookie_secret', 'debug', 'default_handler_args',
    'default_handler_class', 'default_host', 'gzip', 'key_version', 'log_function',
    'login_url', 'num_loops', 'num_procs_mode', 'serve_traceback', 'server_id',
    'static_handler_args', 'static_handler_class', 'static_hash_cache',
    'static_path', 'static_url_prefix', 'template_loader', 'template_path',
    'template_whitespace', 'transforms', 'ui_methods', 'ui_modules',
    'use_forwarded_uri', 'websocket_max_message_size', 'websocket_ping_interval',
    'websocket_ping_timeout', 'xsrf_cookie_kwargs', 'xsrf_cookie_name',
    'xsrf_cookie_version',
}


def _warn_unknown_options(options: Iterable[str]) -> None:
    """
    Warns about keywords neither Panel, Bokeh nor Tornado know, since
    Tornado silently stores any keyword as an application setting.
    """
    known = _EXTRA_SERVER_OPTIONS | _ServerOpts.properties()
    for func in (get_server, BokehServer.__init__, BokehTornado.__init__):
        known.update(inspect.signature(func).parameters)
    known -= {'self', 'kwargs'}
    for option in options:
        if option in known:
            continue
        match = difflib.get_close_matches(option, known, n=1)
        hint = f" Did you mean {match[0]!r}?" if match else ""
        warn(
            f"Unknown server option {option!r} has no effect on Panel and is only "
            f"stored as a Tornado application setting.{hint}", PanelUserWarning
        )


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
    oauth_refresh_tokens: bool | None = None,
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
    compress: bool = True,
    subpaths: bool | list[str] = False,
    websocket_nodelay: bool = False,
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
      Overrides the default OAuth redirect URI, which is the public
      URL of the server including the `root_path` and `prefix`.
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
      List of endpoints that can be accessed as a guest without
      authenticating. End an endpoint with `/*` to also cover the paths
      below it.
    oauth_optional: bool (optional, default=None)
      Whether the user will be forced to go through login flow or if
      they can access all applications as a guest.
    root_path: str (optional, default=None)
      The path a reverse proxy serves the application on if it strips
      that path from the requests it forwards. Used to build the login
      redirects and the default OAuth redirect URI and takes precedence
      over the X-Forwarded-Prefix header read with `use_xheaders=True`.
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
      and non-None value will launch an endpoint at /session_info,
      which returns information about the session history.
    liveness: bool | str (optional, default=False)
      Whether to add a liveness endpoint. If a string is provided
      then this will be used as the endpoint, otherwise the endpoint
      will be hosted at /liveness.
    warm: bool (optional, default=False)
      Whether to run the applications before serving them to ensure
      all imports and caches are fully warmed up before serving the app.
    compress: bool (optional, default=True)
      Whether to gzip HTTP responses (pages, scripts, stylesheets and
      JSON) for clients that accept it. Disable when a reverse proxy
      compresses responses already.
    subpaths: bool or list(str) (optional, default=False)
      Whether the apps, or the apps with the given slugs, also handle
      every path below their route, e.g. to sync it with
      ``pn.state.location.sync_path``.
    websocket_nodelay: bool (optional, default=False)
      Whether to enable ``TCP_NODELAY`` on server websocket connections.
      Reduces small-message latency by avoiding Nagle/delayed-ACK stalls
      at the cost of sending more TCP segments during bulk transfers.
    kwargs: dict
      Additional keyword arguments to pass to Server instance.

    Returns
    -------
    server : panel.io.server.Server
      Bokeh Server instance running this panel
    """
    from ..config import config

    _warn_unknown_options(kwargs)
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
            f'{slug}.*', ProxyFallbackHandler, dict(fallback=wsgi, proxy=slug)
        ))
        wsgi_slugs.append(slug)
        return True

    apps = build_applications(
        panel, title=title, location=location, admin=admin, custom_handlers=(flask_handler,),
        subpaths=subpaths
    )
    apps, display_routes = _tornado_applications(apps)

    if warm or config.autoreload:
        for endpoint, app in apps.items():
            if endpoint == config._admin_path:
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
        extra_patterns += get_session_info_routes()

    if liveness:
        liveness_endpoint = 'liveness' if isinstance(liveness, bool) else liveness
        extra_patterns += [(rf"/{liveness_endpoint}", LivenessHandler, dict(applications=apps))]

    if admin:
        extra_patterns += admin_auth_patterns(config._admin_path)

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
    provider, server_config = configure_auth(
        basic_auth=basic_auth,
        oauth_provider=oauth_provider,
        oauth_key=oauth_key,
        oauth_secret=oauth_secret,
        oauth_redirect_uri=oauth_redirect_uri,
        oauth_extra_params=oauth_extra_params,
        oauth_error_template=oauth_error_template,
        cookie_path=cookie_path,
        cookie_secret=cookie_secret,
        oauth_encryption_key=oauth_encryption_key,
        oauth_jwt_user=oauth_jwt_user,
        oauth_refresh_tokens=oauth_refresh_tokens,
        oauth_guest_endpoints=oauth_guest_endpoints,
        oauth_optional=oauth_optional,
        login_endpoint=login_endpoint,
        logout_endpoint=logout_endpoint,
        login_template=kwargs.pop('basic_login_template', login_template),
        logout_template=logout_template,
    )
    if provider is not None:
        opts['auth_provider'] = provider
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
            state.base_url = f'{normalize_root_path(root_path)}/'  # type: ignore
    opts['cookie_path'] = config.cookie_path
    opts['cookie_secret'] = config.cookie_secret
    opts['compress_response'] = compress
    opts['websocket_nodelay'] = websocket_nodelay
    opts['panel_display_routes'] = display_routes

    server = Server(apps, port=port, **opts)
    if verbose:
        address = server.address or 'localhost'
        url = f"http://{address}:{server.port}{server.prefix}"
        print(f"Launching server at {url}")  # noqa: T201

    state._servers[server_id] = (server, panel, [])
    state._server_config[server._tornado] = server_config
    if server._loop_group is not None:
        for worker in server._loop_group.workers[1:]:
            state._server_config[worker.app] = server_config

    # Tornado's autoreload re-executes the script, so let the open tab
    # reconnect to the new process instead of opening another one.
    if opts.get('autoreload'):
        from tornado.autoreload import add_reload_hook
        config.reconnect = config.reconnect or True
        reload_var = f'_PANEL_RELOADED_{server.port}'
        show = show and not os.environ.pop(reload_var, None)
        add_reload_hook(partial(os.environ.__setitem__, reload_var, '1'))

    # Bokeh forks the workers inside Server.__init__; only one should open a tab
    if show and task_id() in (None, 0):
        login_endpoint = login_endpoint or '/login'
        def show_callback():
            server.show(login_endpoint if config.oauth_provider or basic_auth else '/')
        server.io_loop.add_callback(show_callback)

    def sig_exit(*args, **kwargs):
        server.io_loop.asyncio_loop.call_soon_threadsafe(do_stop)

    def do_stop(*args, **kwargs):
        server.io_loop.stop()

    if start:
        try:
            signal.signal(signal.SIGINT, sig_exit)
        except ValueError:
            pass # Can't use signal on a thread
        server.start()
        # starting an already running loop raises AssertionError on
        # ProactorEventLoop and RuntimeError on SelectorEventLoop
        if not server.io_loop.asyncio_loop.is_running():
            try:
                server.io_loop.start()
            except TypeError:
                warn(
                    "IOLoop couldn't be started. Ensure it is started by "
                    "process invoking the panel.io.server.serve."
                )
    return server
