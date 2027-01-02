"""
A framework neutral ASGI implementation for serving Panel applications.

``PanelASGI`` extends Bokeh's :class:`~bokeh.server.asgi.BokehASGI` with the
routing, session and rendering behavior Panel's Tornado server provides,
i.e. wildcard routes, a custom index page, ``--static-dirs`` mounts,
component resources, liveness endpoints and session reuse. It is the shared
core behind :mod:`panel.io.fastapi`, :mod:`panel.io.django` and
``panel serve --server asgi``.
"""
from __future__ import annotations

import asyncio
import gzip
import inspect
import json
import logging
import mimetypes
import os
import pathlib
import re
import stat
import time
import typing as t

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache, partial
from hashlib import file_digest
from urllib.parse import parse_qs, urlparse

from bokeh.embed.bundle import extension_dirs
from bokeh.server.asgi import BokehASGI, _ASGIWebSocketTransport
from bokeh.server.core import SessionError
from bokeh.settings import settings
from bokeh.util.token import (
    generate_jwt_token, generate_session_id, get_session_id, get_token_payload,
)
from tornado.httputil import format_timestamp
from tornado.web import GZipContentEncoding, HTTPError, StaticFileHandler

from ..config import config
from .admin_auth import (
    ADMIN_COOKIE, INVALID_PASSWORD, LOGIN_ENDPOINT, LOGOUT_ENDPOINT,
    AdminAccess, admin_cookie, admin_document_url, admin_protected,
    check_admin_access, create_admin_token, is_admin_application,
    relative_endpoint, render_admin_login, validate_admin_password,
)
from .application import build_applications
from .auth import (
    PanelAuthPolicy, _is_websocket, _read_body, configure_auth,
    pop_auth_kwargs,
)
from .document import _cleanup_doc, extra_socket_handlers
from .logging import LOG_SESSION_CREATED
from .proxy import forwarded_prefix, forwarded_proto
from .reload import record_modules
from .resources import COMPONENT_PATH, DIST_DIR, Resources
from .server import (
    _VERSIONED_PATH_RE, COMPONENT_RESOURCE_PATH, INDEX_HTML, _app_route_path,
    _resolve_session, _sanitize_route_context, app_route_order,
    authorize_app_request, authorize_request, autoload_cors_headers,
    autoload_js_script, bind_request_user, client_token,
    compile_route_template, credential_allowlist, credentials_allowed,
    display_route, index_redirect, public_session_info, register_issued_token,
    render_auth_error, render_index_page, resolve_component_resource,
    sanitize_token_argument, server_html_page_for_session,
    session_user_allowed, strip_request_credentials, subpath_param,
    token_payload_for_request, validate_static_dirs,
)
from .session import generate_session
from .state import set_curdoc, state

if t.TYPE_CHECKING:
    from collections.abc import (
        Awaitable, Callable, Mapping, Sequence,
    )

    from bokeh.application.application import Application as BkApplication
    from bokeh.core.types import ID
    from bokeh.document.events import DocumentPatchedEvent
    from bokeh.protocol.message import Message
    from bokeh.server.auth import AuthPolicy
    from bokeh.server.auth_provider import AuthProvider
    from bokeh.server.contexts import ApplicationContext
    from bokeh.server.request import ServerRequest
    from bokeh.server.session import ServerSession

    from .application import TViewableFuncOrPath
    from .location import Location

    Scope: t.TypeAlias = dict[str, t.Any]
    Event: t.TypeAlias = dict[str, t.Any]
    Receive: t.TypeAlias = Callable[[], Awaitable[Event]]
    Send: t.TypeAlias = Callable[[Event], Awaitable[None]]
    Headers: t.TypeAlias = list[tuple[bytes, bytes]]

    # A Panel owned route handler. Receives the parsed request, the ASGI
    # receive and send callables and the named groups captured by the route.
    RouteHandler: t.TypeAlias = Callable[
        [ServerRequest, Receive, Send, dict[str, str]], Awaitable[None]
    ]

logger = logging.getLogger(__name__)

_BOKEH_STATIC_REQUEST = 'request' in inspect.signature(BokehASGI._serve_static).parameters
_BOKEH_JS_RE = re.compile(r'js/bokeh(?:-api|-gl|-mathjax|-tables|-widgets)?(?:\.min)?\.js')
_MAX_BUFFERED_STATIC_SIZE = 4 * 1024 * 1024
_WS_SCHEMES = {'http': 'ws', 'https': 'wss'}

__all__ = ("PanelASGI", "build_asgi_app", "dispatch_asgi")

# Application sub-routes, ordered so that ambiguous wildcard routes (e.g.
# /files/{path:path}) resolve as on Tornado, which matches the static
# files of an app handling its subpaths before the app itself.
_APP_SUFFIXES: tuple[str, ...] = (
    r'(?P<__suffix__>/ws)',
    r'(?P<__suffix__>/metadata)',
    r'(?P<__suffix__>/autoload\.js)',
    r'(?P<__suffix__>/static/.*)',
    r'(?P<__suffix__>/?)',
)


@lru_cache(maxsize=256)
def _content_version(path: pathlib.Path, mtime_ns: int, size: int) -> str:
    with path.open('rb') as stream:
        return file_digest(stream, 'sha512').hexdigest()


@lru_cache(maxsize=32)
def _gzip_static(path: pathlib.Path, mtime_ns: int, size: int) -> bytes:
    return gzip.compress(path.read_bytes(), compresslevel=GZipContentEncoding.GZIP_LEVEL, mtime=0)


def _accepts_gzip(request: ServerRequest) -> bool:
    if 'Range' in request.headers:
        return False
    for item in request.headers.get('Accept-Encoding', '').lower().split(','):
        coding, _, params = item.partition(';')
        if coding.strip() != 'gzip':
            continue
        if not params:
            return True
        key, _, quality = params.partition('=')
        try:
            return key.strip() == 'q' and 0 < float(quality) <= 1
        except ValueError:
            return False
    return False


def _static_file_info(
    root: str | pathlib.Path | None, relative: str, component: bool,
) -> tuple[pathlib.Path, os.stat_result, str, bool, str | None] | None:
    if root is None or not relative:
        return None
    root_path = pathlib.Path(root).resolve()
    path = (root_path / relative).resolve()
    if not path.is_relative_to(root_path):
        return None
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        return None
    content_type = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    compressible = (
        GZipContentEncoding.MIN_LENGTH <= info.st_size <= _MAX_BUFFERED_STATIC_SIZE and
        (content_type.startswith('text/') or content_type in GZipContentEncoding.CONTENT_TYPES)
    )
    # Request-aware Bokeh uses content hashes for all files it serves.
    content_hash = compressible if _BOKEH_STATIC_REQUEST else root == settings.bokehjs_path()
    version = _content_version(path, info.st_mtime_ns, info.st_size) if component or content_hash else None
    return path, info, content_type, compressible, version


def _versioned_headers() -> Headers:
    max_age = StaticFileHandler.CACHE_MAX_AGE
    return [
        (b'cache-control', f'max-age={max_age}'.encode()),
        (b'expires', format_timestamp(time.time() + max_age).encode()),
    ]


def _send_with_cache(send: Send, headers: Headers) -> Send:
    async def send_with_cache(event: Event) -> None:
        if event['type'] == 'http.response.start' and event['status'] in (200, 304):
            merged = list(event.get('headers', ()))
            existing = {name.lower() for name, _ in merged}
            if b'cache-control' in existing:
                existing.add(b'expires')
            merged.extend((name, value) for name, value in headers if name.lower() not in existing)
            event = {**event, 'headers': merged}
        await send(event)

    return send_with_cache


def _static_headers(
    request: ServerRequest, info: os.stat_result, version: str | None = None, *,
    compressed: bool = False,
) -> tuple[Headers, bool]:
    if version is None:
        version = f'{info.st_mtime_ns:x}-{info.st_size:x}'
    if compressed:
        version += '-gzip'
    etag = f'"{version}"'
    modified = int(info.st_mtime)
    headers = [(b'etag', etag.encode()), (b'last-modified', format_timestamp(modified).encode())]
    if compressed:
        headers.append((b'content-encoding', b'gzip'))
    if 'v' in request.arguments:
        headers.extend(_versioned_headers())

    if tags := request.headers.get('If-None-Match'):
        matched = tags.strip() == '*' or any(tag.strip().removeprefix('W/') == etag for tag in tags.split(','))
        return headers, matched
    if since := request.headers.get('If-Modified-Since'):
        try:
            date = parsedate_to_datetime(since)
        except (ValueError, OverflowError):
            return headers, False
        if date.tzinfo is None:
            date = date.replace(tzinfo=UTC)
        return headers, date >= datetime.fromtimestamp(modified, UTC)
    return headers, False


async def _write_unlocked(socket: _ASGIWebSocketTransport, msg: Message) -> None:
    try:
        await socket.write_message(msg.header_json, locked=False)
        await socket.write_message(msg.metadata_json, locked=False)
        await socket.write_message(msg.content_json, locked=False)
        for buffer in msg._buffers:
            await socket.write_message(json.dumps(buffer.ref), locked=False)
            await socket.write_message(buffer.to_bytes(), binary=True, locked=False)
    except OSError:
        # ASGI servers raise OSError when the peer has disconnected
        socket.closed = True


def dispatch_asgi(
    conn, events: list[DocumentPatchedEvent] | None = None, msg: Message | None = None
):
    """
    Dispatches a message or set of events to an ASGI websocket transport.

    Like ``dispatch_tornado`` the frames are written without acquiring the
    socket's write lock, which callers that serialize writes already hold.
    ``Message.send`` acquires the lock itself and since the lock wraps a
    non reentrant ``asyncio.Lock`` it would wait forever.
    """
    if msg is None:
        msg = conn.protocol.create("PATCH-DOC", events)
    return [_write_unlocked(conn._socket, msg)]

extra_socket_handlers[_ASGIWebSocketTransport] = dispatch_asgi


class PanelASGI(BokehASGI):
    """
    An ASGI3 application serving one or more Panel applications.

    Parameters
    ----------
    applications: Mapping[str, Application] | Application | callable | path
        The application(s) to serve, either already built Bokeh/Panel
        Application objects or anything ``BokehServerCore`` accepts.
    prefix: str
        URL prefix all routes are served under.
    index: str | None
        Path to a template rendered on the root URL when it is not itself
        an application. Defaults to Panel's own index page.
    index_enabled: bool
        Whether to render an index page on the root URL at all.
    ico_path: str | os.PathLike | None
        Path to the favicon served on ``/favicon.ico``. The string ``'none'``
        disables the endpoint.
    static_dirs: Mapping[str, str] | None
        Mapping from URL slug to a local directory to serve.
    liveness: bool | str
        Whether to serve a liveness endpoint and, if a string is given, the
        endpoint to serve it on.
    mem_log_frequency_milliseconds: int
        How often to log memory usage, 0 to disable. Requires psutil.
    session_history: int | None
        If set, enables session history tracking.
    session_info: bool | None
        Whether to serve ``state.session_info`` on ``/session_info``.
        Defaults to serving it whenever session history is enabled.
    extra_routes: Sequence[tuple[str, RouteHandler]] | None
        Additional routes as ``(pattern, handler)`` pairs. Patterns are
        regular expressions matched against the prefix-relative path.
    auth_provider: AuthProvider | None
        Provider implementing authentication, i.e. the login and logout
        endpoints and the user lookup. Ignored if an ``auth_policy`` is
        given.
    auth_policy: AuthPolicy | None
        Policy used to authenticate HTTP and websocket requests.
    server_config: dict[str, Any] | None
        Per-server configuration, e.g. the ``basic_auth`` credentials,
        looked up by the authentication handlers.
    use_xheaders: bool
        Whether to trust the ``X-Forwarded-Prefix`` and ``X-Forwarded-Host``
        headers of a reverse proxy to determine the external URL of the
        server. Only enable this behind a proxy which sets them.
    use_forwarded_uri: bool
        With use_xheaders, trust X-Forwarded-Uri for login redirects when
        a proxy renames the app.
    """

    def __init__(
        self,
        applications: t.Any,
        *,
        prefix: str = '',
        index: str | None = INDEX_HTML,
        index_enabled: bool = True,
        ico_path: str | os.PathLike | None = None,
        static_dirs: Mapping[str, str] | None = None,
        liveness: bool | str = False,
        mem_log_frequency_milliseconds: int = 0,
        session_history: int | None = None,
        session_info: bool | None = None,
        extra_routes: Sequence[tuple[str, RouteHandler]] | None = None,
        auth_provider: AuthProvider | None = None,
        auth_policy: AuthPolicy | None = None,
        server_config: dict[str, t.Any] | None = None,
        use_xheaders: bool = False,
        use_forwarded_uri: bool = False,
        **kwargs
    ) -> None:
        if auth_policy is None and auth_provider is not None:
            auth_policy = PanelAuthPolicy(
                auth_provider, server_config, prefix=prefix, use_xheaders=use_xheaders,
                use_forwarded_uri=use_forwarded_uri,
            )
        self._use_xheaders = use_xheaders
        super().__init__(applications, prefix=prefix, auth_policy=auth_policy, **kwargs)
        if isinstance(auth_policy, PanelAuthPolicy):
            # Ensure the login redirects apply the normalized prefix
            auth_policy.prefix = self._core.prefix
        self._index = index
        self._index_enabled = index_enabled
        self._icon = self._load_icon(ico_path)
        self._static_dirs = validate_static_dirs(static_dirs or {})
        self._app_routes = self._compile_app_routes()
        contexts = self._core.applications
        self._root_context = contexts.get('/') or next(
            (context for path, context in contexts.items() if display_route(path) == '/'), None
        )
        self._handles_subpaths = any(subpath_param(path) for path in contexts)
        self._extra_routes: list[tuple[re.Pattern[str], RouteHandler]] = []
        self._panel_started = False
        self._autoreload_stop_event: asyncio.Event | None = None
        self._autoreload_task: asyncio.Task | None = None
        self._mem_log_frequency = mem_log_frequency_milliseconds
        self._mem_log_task: asyncio.Task | None = None
        if session_history is not None:
            config.session_history = session_history
        if session_info is None:
            session_info = config.session_history != 0
        if session_info:
            self._add_route(r'/session_info/?$', self._session_info)
        if liveness:
            endpoint = liveness if isinstance(liveness, str) else '/liveness'
            if not endpoint.startswith('/'):
                endpoint = f'/{endpoint}'
            self._add_route(rf'{re.escape(endpoint)}/?$', self._liveness)
        self._add_route(rf'/{COMPONENT_PATH}(?P<path>{COMPONENT_RESOURCE_PATH})$', self._component_resource)
        for slug, path in self._static_dirs.items():
            self._add_route(
                rf'{re.escape(slug)}(?:/(?P<path>.*))?$', partial(self._static_dir, path)
            )
        for pattern, handler in (extra_routes or ()):
            self._add_route(pattern, handler)
        if isinstance(auth_policy, PanelAuthPolicy):
            for pattern, handler in auth_policy.routes:
                self._add_route(pattern, handler)
        if config.admin_password:
            for app_path, context in self._core.applications.items():
                if not is_admin_application(context.application):
                    continue
                base = re.escape(app_path.rstrip('/'))
                self._add_route(rf'{base}/{LOGIN_ENDPOINT}$', self._admin_login)
                self._add_route(rf'{base}/{LOGOUT_ENDPOINT}$', self._admin_logout)
        state._server_config[self] = server_config or {}

    #-----------------------------------------------------------------
    # Setup
    #-----------------------------------------------------------------

    @staticmethod
    def _load_icon(ico_path: str | os.PathLike | None) -> tuple[bytes, os.stat_result] | None:
        if ico_path is None:
            ico_path = DIST_DIR / 'images' / 'favicon.ico'
        elif ico_path == 'none':
            return None
        with open(ico_path, 'rb') as f:
            return f.read(), os.fstat(f.fileno())

    def _compile_app_routes(self) -> list[tuple[re.Pattern[str], str]]:
        """
        Compile the served application paths, which may contain
        ``{param}`` templates, into anchored regular expressions for each
        application sub-route.
        """
        routes = []
        for app_path in sorted(self._core.applications, key=app_route_order):
            pattern, _ = compile_route_template(app_path)
            base = '' if app_path == '/' else pattern
            # The static files of an app handling its subpaths are served
            # below its route, not below each of its subpaths.
            static_pattern, _ = compile_route_template(display_route(app_path))
            static_base = '' if static_pattern == '/' else static_pattern
            for suffix in _APP_SUFFIXES:
                prefix = static_base if 'static' in suffix else base
                routes.append((re.compile(f'^{prefix}{suffix}$'), app_path))
        return routes

    def _add_route(self, pattern: str, handler: RouteHandler) -> None:
        self._extra_routes.append((re.compile(pattern), handler))

    #-----------------------------------------------------------------
    # Lifecycle
    #-----------------------------------------------------------------

    def _owns_admin_context(self) -> bool:
        """
        Whether the admin application is served as one of our own
        applications, in which case ``BokehServerCore`` runs its lifecycle.
        """
        return state._admin_context in self._core.applications.values()

    async def _ensure_started(self) -> None:
        await super()._ensure_started()
        if self._panel_started:
            return
        self._panel_started = True
        loop = asyncio.get_running_loop()
        # Route Bokeh's asyncio.to_thread offloading through Panel's bounded
        # thread pool so --num-threads bounds it. BokehServerCore does not
        # pass an executor to the ApplicationContext, unlike BokehTornado.
        state._install_thread_pool(loop)
        if state._admin_context and not self._owns_admin_context():
            # The admin context was created outside the server, e.g. by
            # pn.serve(admin=True), so its lifecycle is ours to run.
            # BokehServerCore.start already ran the hook for a context it
            # holds itself.
            state._admin_context._loop = loop
            loop.call_soon(state._admin_context.run_load_hook)
        if state._setup_module and state._setup_file_callback:
            loop.call_soon(state._setup_file_callback)
        if config.autoreload:
            from .reload import setup_autoreload_watcher
            self._autoreload_stop_event = stop_event = asyncio.Event()
            self._autoreload_task = loop.create_task(setup_autoreload_watcher(stop_event))
        if self._mem_log_frequency > 0:
            self._start_mem_log(loop)

    def _start_mem_log(self, loop: asyncio.AbstractEventLoop) -> None:
        """
        Periodically logs memory usage, replicating the periodic callback
        BokehTornado sets up. The logging itself is reused from Bokeh so the
        output is identical, it does not depend on any Tornado state.
        """
        from bokeh.server.tornado import BokehTornado, psutil
        if psutil is None:
            logger.warning(
                "Memory logging requested, but is disabled. Optional dependency "
                "'psutil' is missing. Try 'pip install psutil' or 'conda install psutil'"
            )
            return
        interval = self._mem_log_frequency / 1000
        logger.info("Log memory usage every %d milliseconds", self._mem_log_frequency)

        async def log_mem() -> None:
            while True:
                await asyncio.sleep(interval)
                BokehTornado._log_mem(self)  # type: ignore[arg-type]

        self._mem_log_task = loop.create_task(log_mem())

    async def _panel_stop(self) -> None:
        if self._mem_log_task is not None:
            self._mem_log_task.cancel()
            self._mem_log_task = None
        if self._autoreload_stop_event is not None:
            for event in state._watch_events:
                event.set()
            state._watch_events.clear()
            self._autoreload_stop_event.set()
            if self._autoreload_task is not None:
                await self._autoreload_task
            self._autoreload_stop_event = None
            self._autoreload_task = None
        if state._admin_context and not self._owns_admin_context():
            state._admin_context.run_unload_hook()
        self._panel_started = False

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            event = await receive()
            if event['type'] == 'lifespan.startup':
                try:
                    await self._ensure_started()
                except Exception as error:
                    await send({'type': 'lifespan.startup.failed', 'message': str(error)})
                    return
                await send({'type': 'lifespan.startup.complete'})
            elif event['type'] == 'lifespan.shutdown':
                await self._panel_stop()
                await self._core.stop()
                self._start_lock = None
                await send({'type': 'lifespan.shutdown.complete'})
                return

    #-----------------------------------------------------------------
    # Routing
    #-----------------------------------------------------------------

    def handles(self, scope: Scope) -> bool:
        """
        Whether this application owns the given ASGI scope. Allows composing
        ``PanelASGI`` with another ASGI application, e.g. Django or FastAPI.
        """
        if scope['type'] not in ('http', 'websocket'):
            return False
        route = self._route_path(scope)
        if not route:
            return False
        if route == '/favicon.ico' or route.startswith('/static/'):
            return True
        if self._resolve_route(route) is not None:
            return True
        if any(pattern.match(route) for pattern, _ in self._extra_routes):
            return True
        return bool(self._index_enabled and route == '/')

    def _resolve_route(
        self, route: str
    ) -> tuple[ApplicationContext, str, dict[str, str]] | None:
        for pattern, app_path in self._app_routes:
            if (match := pattern.match(route)) is None:
                continue
            groups = match.groupdict()
            suffix = groups.pop('__suffix__')
            params = {k: v for k, v in groups.items() if v is not None}
            return self._core.applications[app_path], suffix, params
        return None

    def _resolve_application(self, route: str) -> tuple[ApplicationContext, str] | None:
        resolved = self._resolve_route(route)
        if resolved is None:
            return None
        context, suffix, _ = resolved
        return context, suffix

    def _request(self, scope: Scope) -> ServerRequest:
        request = super()._request(scope)
        if self._use_xheaders and (proto := forwarded_proto(request.headers)):
            # Matches Tornado, which takes the protocol from the proxy headers
            # when serving with xheaders.
            request.protocol = proto if scope['type'] == 'http' else _WS_SCHEMES[proto]
        if self._use_xheaders and not request.root_path.strip('/'):
            if root_path := forwarded_prefix(request.headers):
                # Matches a root path set on the ASGI server, which also
                # reports paths that include it.
                request.root_path = root_path
                request.path = root_path + request.path
                request.uri = root_path + request.uri
        params: dict[str, str] = {}
        app_path: str | None = None
        if route := self._route_path(scope):
            if (resolved := self._resolve_route(route)) is not None:
                _, suffix, params = resolved
                app_path = route if suffix in ('', '/') else _app_route_path(route, suffix)
        # ServerRequest is a plain dataclass, so the route context can be
        # attached to it directly for RequestProxy and Application to pick up.
        request.route_params, request.app_path = _sanitize_route_context(params, app_path)  # type: ignore[attr-defined]
        subprotocols = scope.get('subprotocols') or []
        request.websocket_token = subprotocols[1] if len(subprotocols) == 2 else None  # type: ignore[attr-defined]
        request.response_headers = []  # type: ignore[attr-defined]
        return request

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'http':
            await self._ensure_started()
            await self._http(scope, send, receive)
        else:
            await super().__call__(scope, receive, send)

    async def _http(self, scope: Scope, send: Send, receive: Receive | None = None) -> None:
        request = self._request(scope)
        route = self._route_path(scope)
        if not route:
            await self._not_found(request, send)
            return

        if route == '/favicon.ico':
            await self._favicon(request, send)
            return
        if route.startswith('/static/'):
            await self._static_route(route, request, send)
            return

        resolved = self._resolve_route(route)
        if resolved is not None and self._handles_subpaths:
            # As on Tornado, other endpoints, e.g. the liveness check, take
            # precedence over the apps when an app handles its subpaths.
            for pattern, handler in self._extra_routes:
                if (match := pattern.match(route)) is not None:
                    await handler(request, t.cast('Receive', receive), send, match.groupdict())
                    return
        if resolved is not None:
            context, suffix, _ = resolved
            if suffix in ('', '/'):
                await self._document(context, request, send)
            elif suffix == '/metadata':
                await self._metadata(context, request, send)
            elif suffix == '/autoload.js':
                await self._autoload(context, request, send)
            elif suffix.startswith('/static/'):
                await self._static_route(suffix, request, send, context)
            elif suffix == '/ws':
                # Match Tornado's response to a plain GET on the websocket URL.
                await self._respond(
                    request, send, 400, b'Can "Upgrade" only to "WebSocket".', 'text/plain'
                )
            else:
                await self._not_found(request, send)
            return

        for pattern, handler in self._extra_routes:
            if (match := pattern.match(route)) is not None:
                await handler(request, t.cast('Receive', receive), send, match.groupdict())
                return

        if route == '/' and self._index_enabled:
            await self._root(request, send)
            return
        await self._not_found(request, send)

    #-----------------------------------------------------------------
    # Responses
    #-----------------------------------------------------------------

    async def _respond(
        self,
        request: ServerRequest,
        send: Send,
        status: int,
        body: bytes,
        content_type: str,
        *,
        head: bool = False,
        extra_headers: Headers | None = None,
    ) -> None:
        """
        Send a response, merging in any headers accumulated on the request,
        e.g. refreshed authentication cookies.
        """
        headers: Headers = list(getattr(request, 'response_headers', None) or ())
        headers += list(extra_headers or ())
        await self._response(send, status, body, content_type, head=head, extra_headers=headers)

    async def _redirect(self, request: ServerRequest, send: Send, location: str) -> None:
        await self._respond(
            request, send, 302, b'', 'text/plain',
            head=request.method.upper() == 'HEAD',
            extra_headers=[(b'location', location.encode())]
        )

    async def _check_method(
        self, request: ServerRequest, send: Send, allowed: tuple[str, ...] = ('GET', 'HEAD')
    ) -> bool:
        if request.method.upper() not in allowed:
            await self._method_not_allowed(send, allowed)
            return False
        return True

    #-----------------------------------------------------------------
    # Panel routes
    #-----------------------------------------------------------------

    async def _static_route(
        self, route: str, request: ServerRequest, send: Send, context: ApplicationContext | None = None,
    ) -> None:
        relative = route.removeprefix('/static/')
        extension = relative.startswith('extensions/')
        versioned = extension and 'v' not in request.arguments and bool(_VERSIONED_PATH_RE.search(relative))
        bokeh_static = getattr(self, '_is_bokeh_static', _BOKEH_JS_RE.fullmatch)(relative)
        if context is None and not extension and not bokeh_static:
            if self._root_context is not None and self._root_context.application.static_path:
                context = self._root_context
        # Bokeh looks up BokehJS and extension files in the static directory of
        # the application, or of the root application for global URLs.
        root = self._root_context
        hidden = (extension or bokeh_static) and (
            context is not None or
            (root is not None and bool(root.application.static_path))
        )
        if _BOKEH_STATIC_REQUEST and not hidden:
            if versioned:
                send = _send_with_cache(send, _versioned_headers())
            if context is None:
                await self._global_static(route, request, send)
            else:
                await self._application_static(context, route, request, send)
            return

        if not await self._check_method(request, send):
            return
        if extension:
            name, _, artifact = relative.removeprefix('extensions/').partition('/')
            await self._serve_static(send, extension_dirs.get(name), artifact, request, versioned=versioned)
        elif bokeh_static or context is None:
            await self._serve_static(send, settings.bokehjs_path(), relative, request)
        else:
            await self._serve_static(send, context.application.static_path, relative, request)

    async def _serve_static(
        self, send: Send, root: str | pathlib.Path | None, relative: str,
        request: ServerRequest | None = None, *, head: bool | None = None,
        component: bool = False, versioned: bool = False,
    ) -> None:
        if request is None:
            await super()._serve_static(send, root, relative, head=bool(head))
            return
        if head is None:
            head = request.method.upper() == 'HEAD'
        try:
            result = await asyncio.to_thread(_static_file_info, root, relative, component)
        except OSError:
            result = None
        if result is None:
            await self._not_found(request, send)
            return
        path, info, content_type, compressible, version = result
        if not compressible and _BOKEH_STATIC_REQUEST and not component:
            if versioned:
                send = _send_with_cache(send, _versioned_headers())
            await super()._serve_static(send, root, relative, request=request, head=head)  # type: ignore[call-arg]
            return
        compressed = compressible and _accepts_gzip(request)
        headers, cached = _static_headers(request, info, version, compressed=compressed)
        if compressible:
            headers.append((b'vary', b'Accept-Encoding'))
        if versioned:
            headers.extend(_versioned_headers())
        if cached:
            await self._respond(request, send, 304, b'', '', extra_headers=headers)
            return
        if info.st_size > _MAX_BUFFERED_STATIC_SIZE or (_BOKEH_STATIC_REQUEST and not compressible):
            await super()._serve_static(_send_with_cache(send, headers), root, relative, head=head)
            return
        if compressed:
            body = await asyncio.to_thread(_gzip_static, path, info.st_mtime_ns, info.st_size)
        else:
            body = b'' if head else await asyncio.to_thread(path.read_bytes)
        size = info.st_size if head and not compressed else len(body)
        headers.extend([(b'content-type', content_type.encode()), (b'content-length', str(size).encode())])
        await send({'type': 'http.response.start', 'status': 200, 'headers': headers})
        await send({'type': 'http.response.body', 'body': b'' if head else body})

    async def _favicon(self, request: ServerRequest, send: Send) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if self._icon is None:
            await self._respond(request, send, 404, b'Not found', 'text/plain', head=head)
            return
        icon, info = self._icon
        headers, cached = _static_headers(request, info)
        await self._respond(
            request, send, 304 if cached else 200, b'' if cached else icon,
            'image/x-icon', head=head, extra_headers=headers,
        )

    async def _liveness(
        self, request: ServerRequest, receive: Receive, send: Send, params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        endpoint = self._argument(request, 'endpoint')
        if endpoint is None:
            body = json.dumps({request.path: True}).encode()
            await self._respond(request, send, 200, body, 'application/json', head=head)
            return
        context = self._core.applications.get(endpoint)
        if context is None:
            body = f'Endpoint {endpoint!r} does not exist.'.encode()
            await self._respond(request, send, 400, body, 'text/plain', head=head)
            return
        try:
            doc = context.application.create_document()
            _cleanup_doc(doc)
        except Exception as e:
            body = (
                f'Endpoint {endpoint!r} could not be served. '
                f'Application raised error: {e}'
            ).encode()
            await self._respond(request, send, 500, body, 'text/plain', head=head)
            return
        body = json.dumps({endpoint: True}).encode()
        await self._respond(request, send, 200, body, 'application/json', head=head)

    async def _session_info(
        self, request: ServerRequest, receive: Receive, send: Send, params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        token = request.cookies.get(ADMIN_COOKIE)
        if not check_admin_access(request.user, token.value if token else None).allowed:
            await self._respond(request, send, 403, b'Forbidden', 'text/plain', head=head)
            return
        body = json.dumps(public_session_info()).encode()
        await self._respond(request, send, 200, body, 'application/json', head=head)

    async def _component_resource(
        self, request: ServerRequest, receive: Receive, send: Send, params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        try:
            resolved = resolve_component_resource(params.get('path', ''))
        except HTTPError as e:
            reason = e.log_message or e.reason or 'Error'
            await self._respond(request, send, e.status_code, reason.encode(), 'text/plain', head=head)
            return
        path = pathlib.Path(resolved)
        await self._serve_static(send, path.parent, path.name, request, component=True)

    async def _static_dir(
        self, root: str, request: ServerRequest, receive: Receive, send: Send,
        params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        relative = params.get('path') or ''
        if not relative or relative.endswith('/'):
            relative += 'index.html'
        elif (pathlib.Path(root) / relative).is_dir():
            relative = f'{relative}/index.html'
        await self._serve_static(send, root, relative, request)

    async def _admin_login(
        self, request: ServerRequest, receive: Receive, send: Send, params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send, ('GET', 'HEAD', 'POST')):
            return
        method = request.method.upper()
        if method != 'POST':
            page = render_admin_login()
            await self._respond(
                request, send, 200, page.encode(), 'text/html; charset=UTF-8',
                head=method == 'HEAD', extra_headers=[(b'cache-control', b'no-store')]
            )
            return
        form = parse_qs((await _read_body(receive)).decode('utf-8', errors='replace'))
        if validate_admin_password(form.get('password', [''])[0]):
            secure = request.protocol == 'https'
            cookie = admin_cookie(create_admin_token(), secure=secure)
            await self._respond(
                request, send, 302, b'', 'text/plain',
                extra_headers=[(b'set-cookie', cookie.encode()), (b'location', admin_document_url(request.path).encode())]
            )
            return
        page = render_admin_login(INVALID_PASSWORD)
        await self._respond(request, send, 401, page.encode(), 'text/html; charset=UTF-8')

    async def _admin_logout(
        self, request: ServerRequest, receive: Receive, send: Send, params: dict[str, str]
    ) -> None:
        if not await self._check_method(request, send):
            return
        await self._respond(
            request, send, 302, b'', 'text/plain',
            extra_headers=[
                (b'set-cookie', admin_cookie(None).encode()),
                (b'location', LOGIN_ENDPOINT.encode()),
            ]
        )

    #-----------------------------------------------------------------
    # Application handlers
    #-----------------------------------------------------------------

    def _admin_access(self, context: ApplicationContext, request: ServerRequest) -> AdminAccess:
        if not admin_protected() or not is_admin_application(context.application):
            return AdminAccess(True)
        token = request.cookies.get(ADMIN_COOKIE)
        return check_admin_access(request.user, token.value if token else None)

    async def _authenticate(self, request: ServerRequest) -> bool:
        if not await super()._authenticate(request):
            return False
        if self._auth_policy is not None:
            bind_request_user(request, request.user)
        # HTTP routes check admin access themselves, so that they can
        # redirect to the admin login page.
        if not _is_websocket(request) or not (route := self._route_path_of(request)):
            return True
        if (resolved := self._resolve_route(route)) is None:
            return True
        context = resolved[0]
        if not self._admin_access(context, request).allowed:
            return False
        return await self._authorize_websocket(context, request)

    async def _authorize_websocket(self, context: ApplicationContext, request: ServerRequest) -> bool:
        # Session tokens are not bound to an application, so the
        # authorization callback must also run when the websocket connects.
        payload = t.cast('dict[str, t.Any]', token_payload_for_request(self._core, request))
        if not authorize_app_request(context.application, request, payload, '/ws').authorized:
            return False
        token = getattr(request, 'websocket_token', None)
        if token is None:
            return True
        token = client_token(self._core, context, request, token)
        session = await self._core.create_session_if_needed(
            context, get_session_id(token), request, token
        )
        if not session_user_allowed(session, request):
            return False
        with set_curdoc(session.document):
            result = authorize_request(_app_route_path(request.path, '/ws'), session=True)
        return bool(result.authorized)

    async def _create_session(
        self, context: ApplicationContext, request: ServerRequest
    ) -> ServerSession:
        sanitize_token_argument(self._core, context, request)
        session = await self._core.create_session(context, request)
        if not session_user_allowed(session, request):
            raise SessionError(403, 'Not authorized to access this session')
        return session

    def _route_path_of(self, request: ServerRequest) -> str | None:
        return self._route_path({'path': request.path, 'root_path': request.root_path})

    def _authorize(
        self, request: ServerRequest, session: bool = False
    ) -> tuple[bool | None, str | None, str | None]:
        result = authorize_request(request.path, session=session)
        return result.authorized, result.error, result.redirect

    async def _document(
        self, context: ApplicationContext, request: ServerRequest, send: Send
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        access = self._admin_access(context, request)
        if access.login:
            await self._redirect(request, send, relative_endpoint(request.path, LOGIN_ENDPOINT))
            return
        elif not access.allowed:
            page = render_auth_error(t.cast('str', access.error))
            await self._respond(
                request, send, 403, page.encode(), 'text/html; charset=UTF-8', head=head
            )
            return

        # Prevent the browser from caching the document page. The page embeds
        # a short-lived Bokeh session token; a cached page served after a
        # logout/login cycle would carry a stale token and the subsequent
        # WebSocket connection would fail (see e.g. holoviz/panel#8634).
        request.response_headers.append((b'cache-control', b'no-store'))  # type: ignore[attr-defined]

        core = self._core
        prefix = core.prefix
        root_path = request.root_path.rstrip('/')
        path = request.path[len(root_path):] if root_path else request.path
        if prefix and path == prefix:
            # Resources are resolved relative to the document URL, so the
            # prefixed root must be served with a trailing slash.
            query = f'?{request.query}' if request.query else ''
            await self._redirect(request, send, f'{root_path}{prefix}/{query}')
            return

        payload = t.cast('dict[str, t.Any]', token_payload_for_request(core, request))
        payload.update(await context.application.process_request_async(request))

        # Run global authorization callback
        if config.authorize_callback:
            temp_session = generate_session(
                context.application, request, payload, initialize=False
            )
            with set_curdoc(temp_session.document):
                authorized, auth_error, redirect = self._authorize(request)
            if redirect is not None:
                await self._redirect(request, send, redirect)
                return
            elif not authorized:
                page = render_auth_error(t.cast('str', auth_error))
                await self._respond(
                    request, send, 403, page.encode(), 'text/html; charset=UTF-8', head=head
                )
                return

        try:
            session, reused = await _resolve_session(
                request, partial(self._create_session, context, request),
                app_route=context.url
            )
        except SessionError as error:
            await self._respond(
                request, send, error.status, error.reason.encode(), 'text/plain', head=head
            )
            return

        if reused:
            session_id = generate_session_id(
                secret_key=core.secret_key, signed=core.sign_sessions
            )
            extra_payload = dict(get_token_payload(session.token))
            extra_payload.pop('oauth_user_data', None)
            extra_payload.update(payload)
            extra_payload.pop('session_expiry', None)
            token = generate_jwt_token(
                session_id,
                secret_key=core.secret_key,
                signed=core.sign_sessions,
                expiration=core.session_token_expiration,
                extra_payload=extra_payload
            )
            if config.reuse_sessions == 'warm':
                state.execute(
                    partial(
                        core.create_session_if_needed,
                        context, t.cast('ID', session_id), request, token
                    )
                )
            elif not core.sign_sessions:
                register_issued_token(token, core.session_token_expiration)
        else:
            token = session.token

        logger.info(LOG_SESSION_CREATED, id(session.document))
        status = state._response_status.get(session.document, 200)
        with set_curdoc(session.document):
            resources = Resources.from_bokeh(core.resources(root_path=request.root_path))
            authorized, auth_error, redirect = self._authorize(request, session=True)
            if authorized:
                page = server_html_page_for_session(
                    session, resources=resources, title=session.document.title,
                    token=token, template=session.document.template,
                    template_variables=session.document.template_variables,
                )
            elif redirect is not None:
                await self._redirect(request, send, redirect)
                return
            else:
                page = render_auth_error(t.cast('str', auth_error))
                status = 403

        await self._respond(
            request, send, status, page.encode(), 'text/html; charset=UTF-8', head=head
        )

    async def _metadata(
        self, context: ApplicationContext, request: ServerRequest, send: Send
    ) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        data = context.application.metadata
        if callable(data):
            data = data()
        url = None if context.url is None else display_route(context.url)
        body = json.dumps({'url': url, 'data': data or {}}).encode()
        await self._respond(request, send, 200, body, 'application/json', head=head)

    async def _autoload(
        self, context: ApplicationContext, request: ServerRequest, send: Send
    ) -> None:
        method = request.method.upper()
        if method == 'OPTIONS':
            await self._respond(
                request, send, 204, b'', 'text/plain',
                extra_headers=[
                    *self._cors_headers(request, preflight=True),
                    (b'cache-control', b'no-store'),
                ]
            )
            return
        if not await self._check_method(request, send, ('GET', 'HEAD', 'OPTIONS')):
            return
        head = method == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        if not self._admin_access(context, request).allowed:
            await self._respond(
                request, send, 403, b'Not authorized to access the admin panel',
                'text/plain', head=head
            )
            return
        allowlist = credential_allowlist(self._core.websocket_origins)
        if not credentials_allowed(request, allowlist):
            strip_request_credentials(request)

        element_id = self._argument(request, 'bokeh-autoload-element')
        if not element_id:
            await self._respond(
                request, send, 400, b'No bokeh-autoload-element query parameter',
                'text/plain', head=head
            )
            return
        payload = t.cast('dict[str, t.Any]', token_payload_for_request(self._core, request))
        payload.update(await context.application.process_request_async(request))
        if not authorize_app_request(context.application, request, payload, '/autoload.js').authorized:
            await self._respond(
                request, send, 403, b'Not authorized to access this application',
                'text/plain', head=head
            )
            return

        app_path = self._argument(request, 'bokeh-app-path') or '/'
        absolute_url = self._argument(request, 'bokeh-absolute-url')
        server_url = None
        if absolute_url:
            uri = urlparse(absolute_url)
            server_url = f'{uri.scheme}://{uri.netloc}'

        try:
            session = await self._create_session(context, request)
        except SessionError as error:
            await self._respond(
                request, send, error.status, error.reason.encode(), 'text/plain', head=head
            )
            return

        with set_curdoc(session.document):
            result = authorize_request(_app_route_path(request.path, '/autoload.js'), session=True)
        if not result.authorized:
            await self._respond(
                request, send, 403, b'Not authorized to access this application',
                'text/plain', head=head
            )
            return
        with set_curdoc(session.document):
            resources = Resources.from_bokeh(
                self._core.resources(server_url, root_path=request.root_path), absolute=True
            )
            js = autoload_js_script(
                session.document, resources, session.token, element_id,
                app_path, absolute_url, absolute=True
            )
        await self._respond(
            request, send, 200, js.encode(), 'application/javascript',
            head=head, extra_headers=[
                *self._cors_headers(request), (b'cache-control', b'no-store')
            ]
        )

    def _cors_headers(  # type: ignore[override]
        self, request: ServerRequest, preflight: bool = False
    ) -> list[tuple[bytes, bytes]]:
        allowlist = credential_allowlist(self._core.websocket_origins)
        headers = autoload_cors_headers(request, allowlist, preflight=preflight)
        headers['Access-Control-Allow-Methods'] = 'GET, HEAD, OPTIONS'
        return [(name.lower().encode(), value.encode()) for name, value in headers.items()]

    async def _root(self, request: ServerRequest, send: Send) -> None:
        if not await self._check_method(request, send):
            return
        head = request.method.upper() == 'HEAD'
        if not await self._authenticate_http(request, send, head=head):
            return
        app_paths = list(self._core.applications)
        prefix = request.root_path.rstrip('/') + self._core.prefix
        if (redirect := index_redirect(app_paths, self._redirect_root)) is not None:
            # The prefixed root may be requested without a trailing slash
            await self._redirect(request, send, f'{prefix}{redirect[1:]}')
            return
        page = render_index_page(app_paths, prefix, index=self._index, uri=request.uri)
        await self._respond(
            request, send, 200, page.encode(), 'text/html; charset=UTF-8', head=head
        )


def build_asgi_app(
    panel: TViewableFuncOrPath | dict[str, TViewableFuncOrPath],
    title: str | dict[str, str] | None = None,
    location: bool | Location = True,
    admin: bool = False,
    warm: bool = False,
    websocket_origin: str | list[str] | None = None,
    subpaths: bool | list[str] = False,
    **kwargs
) -> PanelASGI:
    """
    Builds a ``PanelASGI`` application from one or more Panel objects.

    Parameters
    ----------
    panel: Viewable, function or {str: Viewable}
        A Panel object, a function returning a Panel object or a
        dictionary mapping from the URL slug to either.
    title: str or {str: str}
        An HTML title for the application or a dictionary mapping
        from the URL slug to a customized title.
    location: boolean or panel.io.location.Location
        Whether to create a Location component to observe and
        set the URL location.
    admin: boolean
        Whether to enable the admin panel.
    warm: boolean
        Whether to run the applications before serving them to ensure
        all imports and caches are fully warmed up.
    websocket_origin: str or list(str)
        A list of hosts that can connect to the websocket.
    subpaths: bool or list(str)
        Whether the applications, or the applications with the given
        slugs, also handle every path below their route.
    kwargs: dict
        Additional keyword arguments to pass to ``PanelASGI``, including
        the authentication arguments applied by
        ``panel.io.auth.configure_auth``, e.g. ``basic_auth`` or
        ``oauth_provider``.
    """
    auth_provider, server_config = configure_auth(**pop_auth_kwargs(kwargs))
    apps: dict[str, BkApplication] = build_applications(
        panel, title=title, location=location, admin=admin, subpaths=subpaths
    )
    if websocket_origin:
        if not isinstance(websocket_origin, list):
            websocket_origin = [websocket_origin]
        kwargs['extra_websocket_origins'] = websocket_origin
    if warm or config.autoreload:
        warm_applications(apps)
    return PanelASGI(
        apps, auth_provider=auth_provider, server_config=server_config, **kwargs
    )


def warm_applications(apps: Mapping[str, BkApplication]) -> None:
    """
    Runs each application once to warm up imports and caches.
    """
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
