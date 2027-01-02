"""
Extensions for Bokeh application handling.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import typing as t

from functools import partial
from types import FunctionType, MethodType
from urllib.parse import urljoin

import bokeh.command.util

from bokeh.application import Application as BkApplication
from bokeh.application.handlers.directory import DirectoryHandler
from bokeh.application.handlers.document_lifecycle import (
    DocumentLifecycleHandler,
)
from bokeh.models import CustomJS

from ..config import config
from .admin_auth import mark_admin_application
from .document import _destroy_document
from .handlers import (
    FunctionHandler, MarkdownHandler, NotebookHandler, ScriptHandler,
)
from .loading import _loading_css_classes
from .logging import LOG_SESSION_DESTROYED, LOG_SESSION_LAUNCHING
from .state import set_curdoc, state

if t.TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bokeh.application.application import SessionContext
    from bokeh.application.handlers.handler import Handler
    from bokeh.document.document import Document

    from ..template.base import BaseTemplate
    from ..viewable import Viewable, Viewer
    from .location import Location

    TViewable: t.TypeAlias = Viewable | Viewer | BaseTemplate
    TViewableFuncOrPath: t.TypeAlias = TViewable | Callable[[], TViewable] | os.PathLike | str


logger = logging.getLogger('panel.io.application')


def _eval_panel(
    panel: TViewableFuncOrPath | None, server_id: str | None, title: str,
    location: bool | Location, admin: bool, doc: Document
):
    from ..pane import panel as as_panel
    from ..template import BaseTemplate

    if config.global_loading_spinner:
        doc.js_on_event(
            'document_ready', CustomJS(code=f"""
            const body = document.getElementsByTagName('body')[0]
            body.classList.remove(...{json.dumps(_loading_css_classes())})
            """)
        )

    with set_curdoc(doc):
        if isinstance(panel, (FunctionType, MethodType)):
            panel = panel()
        if panel is None and config.template:
            panel = state.template
        if isinstance(panel, BaseTemplate):
            doc = panel._modify_doc(server_id, title, doc, location)
        elif panel is not None:
            doc = as_panel(panel)._modify_doc(server_id, title, doc, location)
        return doc

def _on_session_destroyed(session_context: SessionContext) -> None:
    """
    Calls any on_session_destroyed callbacks defined on the Document
    """
    callbacks = session_context._document.session_destroyed_callbacks
    session_context._document.session_destroyed_callbacks = set()
    for callback in callbacks:
        try:
            callback(session_context)
        except Exception as e:
            logger.warning(
                "DocumentLifecycleHandler on_session_destroyed "
                f"callback {callback} failed with following error: {e}"
            )


class Application(BkApplication):
    """
    Extends Bokeh Application with ability to add global session
    creation callbacks, support for the admin dashboard and the
    ability to globally define a template.
    """

    def __init__(self, *args, **kwargs):
        self._admin = kwargs.pop('admin', None)
        super().__init__(*args, **kwargs)

    async def on_session_created(self, session_context):
        with set_curdoc(session_context._document):
            if self._admin is not None:
                config._admin = self._admin
            for cb in state._on_session_created_internal+state._on_session_created:
                cb(session_context)
        await super().on_session_created(session_context)

    def add(self, handler: Handler) -> None:
        """
        Override default DocumentLifeCycleHandler
        """
        if type(handler) is DocumentLifecycleHandler:
            handler._on_session_destroyed = _on_session_destroyed
        super().add(handler)

    def _set_session_prefix(self, doc):
        session_context = doc.session_context
        if not (session_context and session_context.server_context):
            return
        request = session_context.request
        if request is None:
            return
        app_context = session_context.server_context.application_context
        app_path = getattr(request, 'app_path', None) or app_context._url
        if app_path == app_context._url:
            try:
                app_path = session_context.token_payload.get('app_path', app_path)
            except AssertionError:
                pass
        if not app_path.startswith('/'):
            app_path = f'/{app_path}'

        request_path = getattr(request, 'path', None) or app_path
        prefix = ''
        if app_path != '/' and (request_path == app_path or request_path.endswith(app_path)):
            prefix = request_path[:-len(app_path)]
        elif app_path == '/' and request_path.endswith('/'):
            prefix = request_path[:-1]

        if prefix and not prefix.endswith('/'):
            prefix += '/'
        base_url = urljoin('/', prefix.lstrip('/'))
        rel_path = '/'.join(['..'] * app_path.lstrip('/').count('/'))

        # Handle autoload.js absolute paths
        abs_url = request.arguments.get('bokeh-absolute-url')
        if abs_url:
            rel_path = abs_url[0].decode('utf-8').replace(app_path, '')

        with set_curdoc(doc):
            state.base_url = base_url
            state.rel_path = rel_path

    def initialize_document(self, doc):
        logger.info(LOG_SESSION_LAUNCHING, id(doc))
        # Claim the Document for the current thread before user code runs,
        # so APIs that behave differently when invoked off the Document's
        # thread (e.g. hold) can tell the two cases apart during the build.
        state._thread_id_[doc] = threading.get_ident()
        self._set_session_prefix(doc)
        super().initialize_document(doc)
        if doc in state._templates and doc not in state._templates[doc]._documents:
            template = state._templates[doc]
            with set_curdoc(doc):
                template.server_doc(title=template.title, location=True, doc=doc)
        if doc.session_context and doc.roots and state._mcp_requested(doc):
            from .mcp import init_mcp_doc
            init_mcp_doc(doc)
        def _log_session_destroyed(session_context):
            logger.info(LOG_SESSION_DESTROYED, id(doc))
        doc.destroy = partial(_destroy_document, doc) # type: ignore
        doc.on_event('document_ready', partial(state._schedule_on_load, doc))
        doc.on_session_destroyed(_log_session_destroyed)

    def _extra_request_data(self, request) -> dict[str, t.Any]:
        """
        Panel specific additions to the token payload, i.e. the route
        parameters captured by a wildcard route, the path the application
        was served on and the OAuth user data associated with the request.
        """
        request_data: dict[str, t.Any] = {}
        route_params = getattr(request, 'route_params', {})
        if route_params:
            request_data['route_params'] = route_params
        app_path = getattr(request, 'app_path', None)
        if app_path:
            request_data['app_path'] = app_path
        user_cookie = request.cookies.get('user')
        if user_cookie and config.cookie_secret and state._oauth_user_overrides:
            from tornado.web import decode_signed_value

            from ..auth import _encode_user_data
            try:
                raw_user = decode_signed_value(
                    config.cookie_secret, 'user', user_cookie.value,
                    max_age_days=config.oauth_expiry
                )
            except Exception:
                raw_user = None
            if raw_user:
                user = raw_user.decode('utf-8')
                user_data = _encode_user_data(user, state._oauth_user_overrides.get(user, {}))
                if user_data:
                    request_data['oauth_user_data'] = user_data
        return request_data

    def process_request(self, request) -> dict[str, t.Any]:
        ''' Processes incoming HTTP request returning a dictionary of
        additional data to add to the session_context.

        Args:
            request: HTTP request

        Returns:
            A dictionary of JSON serializable data to be included on
            the session context.
        '''
        request_data = super().process_request(request)
        request_data.update(self._extra_request_data(request))
        return request_data

    async def process_request_async(self, request) -> dict[str, t.Any]:
        ''' Asynchronously processes an incoming HTTP request returning a
        dictionary of additional data to add to the session_context.

        Args:
            request: HTTP request

        Returns:
            A dictionary of JSON serializable data to be included on
            the session context.
        '''
        request_data = await super().process_request_async(request)
        request_data.update(self._extra_request_data(request))
        return request_data

bokeh.command.util.Application = Application # type: ignore


def build_single_handler_application(path: str | os.PathLike, argv=None) -> Application:
    argv = argv or []
    path = os.path.abspath(os.path.expanduser(path))
    handler: Handler

    # There are certainly race conditions here if the file/directory is deleted
    # in between the isdir/isfile tests and subsequent code. But it would be a
    # failure if they were not there to begin with, too (just a different error)
    if os.path.isdir(path):
        handler = DirectoryHandler(filename=path, argv=argv)
    elif os.path.isfile(path):
        if path.endswith(".ipynb"):
            handler = NotebookHandler(filename=path, argv=argv)
        elif path.endswith(".md"):
            handler = MarkdownHandler(filename=path, argv=argv)
        elif path.endswith(".py"):
            handler = ScriptHandler(filename=path, argv=argv)
        else:
            raise ValueError(f"Expected a '.py' script or '.ipynb' notebook, got: {path!r}")
    else:
        raise ValueError(f"Path for Bokeh server application does not exist: {path}")

    if handler.failed and not config.autoreload:
        raise RuntimeError(f"Error loading {path}:\n\n{handler.error}\n{handler.error_detail} ")

    application = Application(handler)

    return application

bokeh.command.util.build_single_handler_application = build_single_handler_application


def build_applications(
    panel: TViewableFuncOrPath | dict[str, TViewableFuncOrPath],
    title: str | dict[str, str] | None = None,
    location: bool | Location = True,
    admin: bool = False,
    server_id: str | None = None,
    custom_handlers: Sequence[Callable[[str, TViewableFuncOrPath], TViewableFuncOrPath]] | None = None,
    subpaths: bool | Sequence[str] = False
) -> dict[str, BkApplication]:
    """
    Converts a variety of objects into a dictionary of Applications.

    Parameters
    ----------
    panel: Viewable, function or {str: Viewable}
        A Panel object, a function returning a Panel object or a
        dictionary mapping from the URL slug to either.
    title : str or {str: str} (optional, default=None)
        An HTML title for the application or a dictionary mapping
        from the URL slug to a customized title.
    location : boolean or panel.io.location.Location
        Whether to create a Location component to observe and
        set the URL location.
    admin: boolean (default=False)
        Whether to enable the admin panel
    server_id: str
        ID of the server running the application(s)
    subpaths: bool or list(str)
        Whether the applications, or the applications with the given
        names, also handle every path below their route, e.g. to sync
        it with ``pn.state.location.sync_path``.
    """
    if not isinstance(panel, dict):
        panel = {'/': panel}

    apps: dict[str, BkApplication] = {}
    for slug, app in panel.items():
        if slug.endswith('/') and slug != '/':
            raise ValueError(f"Invalid URL: trailing slash '/' used for {slug!r} not supported.")
        if isinstance(title, dict):
            try:
                title_ = title[slug]
            except KeyError:
                raise KeyError(
                    "Keys of the title dictionary and of the apps "
                    f"dictionary must match. No {slug} key found in the "
                    "title dictionary.") from None
        elif title:
            title_ = title
        else:
            title_ = 'Panel Application'
        slug = slug if slug.startswith('/') else '/'+slug

        # Handle other types of apps using a custom handler
        for custom_handler in (custom_handlers or ()):
            new_app = custom_handler(slug, app)
            if app is not None:
                break
        else:
            new_app = app
        if new_app is not None:
            app = new_app
            if app is True:
                continue

        if isinstance(app, os.PathLike):
            app = str(app) # enables serving apps from Paths
        if (isinstance(app, str) and app.endswith(('.py', '.ipynb', '.md'))
            and os.path.isfile(app)):
            built_app = build_single_handler_application(app)
            apps[slug] = built_app
            built_app._admin = admin
        elif isinstance(app, BkApplication):
            apps[slug] = app
        else:
            handler = FunctionHandler(partial(_eval_panel, app, server_id, title_, location, admin))
            apps[slug] = Application(handler, admin=admin)

    if admin:
        admin_path = config._admin_path
        if admin_path in apps:
            raise ValueError(
                'Cannot enable admin panel because another app is being served '
                f'on the {admin_path} endpoint'
            )
        from .admin import admin_panel
        admin_handler = FunctionHandler(admin_panel)
        apps[admin_path] = mark_admin_application(Application(admin_handler))

    if subpaths:
        from .server import subpath_routes
        apps = subpath_routes(apps, subpaths, skip=[config._admin_path] if admin else [])
    return apps
