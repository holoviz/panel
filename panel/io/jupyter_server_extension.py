"""
The Panel jupyter_server_extension implements Jupyter RequestHandlers
that allow a Panel application to run inside Jupyter kernels. This
allows Panel applications to be served in the kernel (and therefore
the environment) they were written for.

The `PanelJupyterHandler` may be given the path to a notebook, .py
file or Lumen .yaml file. It will then attempt to resolve the
appropriate kernel based on the kernelspec or a query parameter. Once
the kernel has been provisioned the handler will execute a code snippet
on the kernel which creates a `PanelExecutor`. The `PanelExecutor`
creates a `bokeh.server.session.ServerSession` and connects it to a
Jupyter Comm. The `PanelJupyterHandler` will then serve the result of
executor.render().

Once the frontend has rendered the HTML it will send a request to open
a WebSocket will be sent to the `PanelWSProxy`. This in turns forwards
any messages it receives via the kernel.shell_channel and the Comm to
the PanelExecutor. This way we proxy any WS messages being sent to and
from the server to the kernel.
"""

from __future__ import annotations

import asyncio
import calendar
import datetime as dt
import importlib.util
import inspect
import json
import logging
import os
import pathlib
import sys
import time
import typing as t

from queue import Empty
from urllib.parse import urljoin, urlparse

import tornado

from bokeh.embed.bundle import extension_dirs
from bokeh.protocol import Protocol
from bokeh.protocol.exceptions import ProtocolError
from bokeh.protocol.receiver import Receiver
from bokeh.server.tornado import DEFAULT_KEEP_ALIVE_MS
from bokeh.server.views.multi_root_static_handler import MultiRootStaticHandler
from bokeh.server.views.static_handler import StaticHandler
from bokeh.server.views.ws import WSHandler
from bokeh.util.token import (
    check_token_signature, generate_jwt_token, generate_session_id,
    get_session_id, get_token_payload,
)
from jupyter_server.base.handlers import JupyterHandler
from tornado.ioloop import PeriodicCallback
from tornado.web import StaticFileHandler

from ..config import config
from ..util import HTML_SANITIZER
from .resources import (
    DIST_DIR, ERROR_TEMPLATE, JUPYTER_ENDPOINT_ENV, _env,
)
from .server import COMPONENT_PATH, ComponentResourceHandler
from .state import state

if t.TYPE_CHECKING:
    from collections.abc import Awaitable

logger = logging.getLogger(__name__)

KERNEL_TIMEOUT = 60 # Timeout for kernel startup (including app startup)
CONNECTION_TIMEOUT = 30 # Timeout for WS connection to open

KERNEL_ERROR_TEMPLATE = _env.get_template('kernel_error.html')
CONFIRM_TEMPLATE = _env.get_template('jupyter_confirm.html')

try:
    from jupyter_server.base.websocket import WebSocketMixin
    _ws_check_origin = WebSocketMixin.check_origin
except ImportError:
    _ws_check_origin = JupyterHandler.check_origin

# Older jupyter_server versions neither accept this argument nor enforce
# authentication in prepare.
_PREPARE_REDIRECT_ARG = '_redirect_to_login' in inspect.signature(JupyterHandler.prepare).parameters

async def ensure_async(obj: Awaitable | t.Any) -> t.Any:
    """Convert a non-awaitable object to a coroutine if needed,
    and await it if it was not already awaited.
    """
    if inspect.isawaitable(obj):
        try:
            result = await obj
        except RuntimeError as e:
            if str(e) == 'cannot reuse already awaited coroutine':
                # obj is already the coroutine's result
                return obj
            raise
        return result
    # obj doesn't need to be awaited
    return obj

def url_path_join(*pieces):
    """Join components of url into a relative url
    Use to prevent double slash when joining subpath. This will leave the
    initial and final / in place
    """
    initial = pieces[0].startswith('/')
    final = pieces[-1].endswith('/')
    stripped = [s.strip('/') for s in pieces]
    result = '/'.join(s for s in stripped if s)
    if initial: result = '/' + result
    if final: result = result + '/'
    if result == '//': result = '/'
    return result

def find_extension_dist(name: str) -> pathlib.Path | None:
    """
    Locates the dist directory of an extension without importing it.

    Extensions register themselves in Bokeh's `extension_dirs` when they
    are imported, which happens in the kernel and not in the Jupyter
    server process. They conventionally register the `dist` directory of
    a package whose import name is the extension name with dashes
    replaced by underscores, e.g. `panel-material-ui` -> `panel_material_ui`.
    """
    module = name.replace('-', '_')
    if not module.isidentifier():
        return None
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return None
    # Namespace packages match any directory of that name on sys.path.
    if spec is None or spec.origin in (None, 'namespace') or not spec.submodule_search_locations:
        return None
    for location in spec.submodule_search_locations:
        location = pathlib.Path(location).resolve()
        if _implicit_cwd_package(location):
            continue
        dist = location / 'dist'
        if dist.is_dir():
            return dist
    return None


def _implicit_cwd_package(location: pathlib.Path) -> bool:
    """
    Whether a package was only importable because of the implicit ''
    sys.path entry, i.e. it is a directory in the cwd, which for a
    Jupyter server is usually the notebook root rather than an install.
    """
    cwd = pathlib.Path.cwd().resolve()
    if location.parent != cwd:
        return False
    implicit = explicit = False
    for entry in sys.path:
        if entry in ('', '.'):
            implicit = True
        elif pathlib.Path(entry).resolve() == cwd:
            explicit = True
    return implicit and not explicit


async def _require_jupyter_user(handler: JupyterHandler) -> None:
    """
    Authenticates the request with the Jupyter identity provider and
    refuses it with a 403 instead of redirecting to the login page,
    which neither assets nor WebSocket upgrades can follow.
    """
    if _PREPARE_REDIRECT_ARG:
        await JupyterHandler.prepare(handler, _redirect_to_login=False)
    else:
        await JupyterHandler.prepare(handler)
    if handler.current_user is None:
        raise tornado.web.HTTPError(403)


class _JupyterAuthMixin(JupyterHandler):
    """
    Applies Jupyter's host check and authentication to handlers that
    are not JupyterHandlers themselves.
    """

    async def prepare(self):
        await _require_jupyter_user(self)


class ExtensionStaticHandler(_JupyterAuthMixin, MultiRootStaticHandler):
    """
    Serves extension artifacts, resolving extensions the kernel registered
    but the server process never imported.
    """

    @classmethod
    def get_absolute_path(cls, root, path):
        if isinstance(root, dict):
            name = path.split(os.sep, 1)[0]
            if name not in root and (dist := find_extension_dist(name)):
                root[name] = dist
        return super().get_absolute_path(root, path)


class BokehStaticHandler(_JupyterAuthMixin, StaticHandler):
    """
    Serves BokehJS to authenticated Jupyter users.
    """


class JupyterComponentResourceHandler(_JupyterAuthMixin, ComponentResourceHandler):
    """
    Serves component resources to authenticated Jupyter users.
    """


def get_server_root_dir(settings):
    if 'server_root_dir' in settings:
        # notebook >= 5.0.0 has this in the settings
        root_dir = settings['server_root_dir']
    else:
        # This copies the logic added in the notebook in
        #  https://github.com/jupyter/notebook/pull/2234
        contents_manager = settings['contents_manager']
        root_dir = contents_manager.root_dir
    return os.path.expanduser(root_dir)

EXECUTION_TEMPLATE = """\
import os
import pathlib
import sys

app = {path}
os.chdir(str(pathlib.Path(app).parent))
sys.path = [os.getcwd()] + sys.path

from panel.io.jupyter_executor import PanelExecutor
executor = PanelExecutor(app, {token}, {root_url})
executor.render_mime()
"""

def generate_executor(path: str, token: str, root_url: str) -> str:
    """
    Generates the code to instantiate a PanelExecutor that is to
    be be run on the kernel to start a server session.

    Parameters
    ----------
    path: str
       The path of the Panel application to execute.
    token: str
       The Bokeh JWT token containing the session_id, request arguments,
       headers and cookies.
    root_url: str
        The root_url the server is running on.

    Returns
    -------
    The code to be executed inside the kernel.
    """
    # Values come from the request URL, so they must only ever enter the
    # source as Python literals.
    return EXECUTION_TEMPLATE.format(
        path=repr(str(path)), token=repr(str(token)), root_url=repr(str(root_url))
    )

class PanelBaseHandler(JupyterHandler):

    def _is_same_origin(self) -> bool:
        """
        Whether a page on this server initiated the request. Links from
        other sites, bookmarks and typed URLs do not count, since these
        GET endpoints read and execute files with the user's cookie.
        """
        fetch_site = self.request.headers.get('Sec-Fetch-Site')
        if fetch_site is None:
            same_origin = self.check_referer()
        else:
            same_origin = fetch_site == 'same-origin'
        return same_origin and not self._referred_by_login()

    def _referred_by_login(self) -> bool:
        # The login form redirects to a `next` URL any site can choose and
        # the browser reports that redirect as same-origin.
        referer = self.request.headers.get('Referer')
        if not referer:
            return False
        referer_path = urlparse(referer).path.rstrip('/')
        try:
            login_path = urlparse(self.get_login_url()).path.rstrip('/')
        except Exception:
            login_path = None
        return referer_path == login_path or referer_path.endswith('/login')

    @property
    def root_dir(self) -> str:
        root_dir = get_server_root_dir(self.application.settings)
        return os.path.normpath(os.path.abspath(root_dir))

    def nb_path(self, path: str | None = None, require_file: bool = False) -> pathlib.Path:
        """
        Resolves a request path within the server root.

        Like jupyter_server's contents manager the check is lexical, so
        symlinks inside the root may point elsewhere and the kernel runs
        in the symlinked directory.
        """
        path = path or ''
        root_dir = self.root_dir
        try:
            if '\0' in path:
                raise ValueError('embedded null byte')
            if os.path.isabs(path) or os.path.splitdrive(path)[0]:
                raise tornado.web.HTTPError(403, 'Absolute paths are not allowed.')
            notebook_path = os.path.normpath(os.path.join(root_dir, path))
            if os.path.commonpath([root_dir, notebook_path]) != root_dir:
                raise tornado.web.HTTPError(403, 'Path outside of the server root.')
            if require_file and not os.path.isfile(notebook_path):
                raise tornado.web.HTTPError(404, 'File not found.')
        except (ValueError, OSError) as e:
            raise tornado.web.HTTPError(400, 'Invalid path.') from e
        return pathlib.Path(notebook_path)


class PanelLayoutHandler(PanelBaseHandler):

    @tornado.web.authenticated
    async def get(self, path=None):
        # Only the JupyterLab preview fetches layouts, from a same-origin page.
        if not self._is_same_origin():
            raise tornado.web.HTTPError(403, 'Cross-origin request blocked.')
        nb_path = self.nb_path(path)
        layout_path = nb_path.parent / f'.{nb_path.name}.layout'
        if not layout_path.is_file():
            return {}
        with open(layout_path, encoding='utf-8') as f:
            layout = json.load(f)
        self.set_header('Content-Type', 'text/json')
        self.finish(layout)


class PanelJupyterHandler(PanelBaseHandler):
    """
    The PanelJupyterHandler expects to be given a path to a notebook,
    .py file or Lumen .yaml file. Based on the kernelspec in the
    notebook or the kernel query parameter it will then provision
    a Jupyter kernel to run the Panel application in.

    Once the kernel is launched it will instantiate a PanelExecutor
    inside the kernel and serve the HTML returned by it. If successful
    it will store the kernel and comm_id on `panel.state`.
    """

    def initialize(self, **kwargs):
        super().initialize()
        self.kernel_started = False

    async def _get_info(self, msg_id, timeout=KERNEL_TIMEOUT):
        deadline = time.monotonic() + timeout
        result, comm_id, extension_dirs = None, None, None
        while result is None or comm_id is None or extension_dirs is None:
            if time.monotonic() > deadline:
                raise TimeoutError('Timed out while waiting for kernel to open Comm channel to Panel application.')
            try:
                msg = await ensure_async(self.kernel.iopub_channel.get_msg(timeout=None))
            except Empty as e:
                if not await ensure_async(self.kernel.is_alive()):
                    raise RuntimeError("Kernel died before establishing Comm connection to Panel application.") from e
                continue
            if msg['parent_header'].get('msg_id') != msg_id:
                continue
            msg_type = msg['header']['msg_type']
            if msg_type == 'execute_result':
                data = msg['content']['data']
                if 'text/error' in data:
                    raise RuntimeError(data['text/error'])
                extension_dirs = data['application/bokeh-extensions']
                result = data['text/html']
            elif msg_type == 'comm_open' and msg['content']['target_name'] == self.session_id:
                comm_id = msg['content']['comm_id']
            elif msg_type == 'stream' and msg['content']['name'] == 'stderr':
                logger.error(msg['content']['text'])
            elif msg_type == "error":
                logger.error(msg['content']['traceback'])
        return result, comm_id, extension_dirs

    def _render_confirmation(self, notebook_path: pathlib.Path, root_url: str) -> None:
        # Matches the argument the confirmed request will start the kernel with.
        kernels = self.request.arguments.get('kernel')
        kernel = kernels[0].decode('utf-8', 'replace') if kernels else None
        html = CONFIRM_TEMPLATE.render(
            base_url=f'{root_url}/',
            path=os.path.relpath(notebook_path, self.root_dir),
            kernel=kernel,
            url=self.request.uri,
            title='Panel: Run application?'
        )
        self.finish(html)

    async def _kernel_error(self, requested_kernel: str, root_url: str) -> str | None:
        """
        Returns an error page unless the kernel exists and runs Python,
        which the executor code requires.
        """
        ksm = self.kernel_manager.kernel_spec_manager
        available: list[str] = []
        python_kernels = []
        # Without a spec manager no kernel can be verified, so fail closed
        if ksm is not None:
            available = list(await ensure_async(ksm.find_kernel_specs()))
            for name in available:
                try:
                    spec = await ensure_async(ksm.get_kernel_spec(name))
                except Exception:
                    continue
                if (getattr(spec, 'language', None) or '').lower() == 'python':
                    python_kernels.append(name)
        if requested_kernel not in available:
            error = f"No such kernel '{requested_kernel}'"
        elif requested_kernel not in python_kernels:
            error = f"Kernel '{requested_kernel}' is not a Python kernel"
        else:
            return None
        logger.error('Could not start server session: %s.', error)
        return KERNEL_ERROR_TEMPLATE.render(
            base_url=f'{root_url}/',
            kernels=python_kernels,
            error_type='Kernel Error',
            error=error,
            title='Panel: Kernel not found'
        )

    @tornado.web.authenticated
    async def get(self, path=None):
        notebook_path = self.nb_path(path, require_file=True)
        cwd = os.path.dirname(notebook_path)
        root_url = url_path_join(self.base_url, 'panel-preview')

        # Compose reply
        self.set_header('Content-Type', 'text/html')
        self.set_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.set_header('Pragma', 'no-cache')
        self.set_header('Expires', '0')

        # Any site can link here, so the user has to confirm before the
        # file is read or executed.
        if not self._is_same_origin():
            self._render_confirmation(notebook_path, root_url)
            return

        # Provision a kernel with the desired kernelspec
        if self.request.arguments.get('kernel'):
            requested_kernel = self.request.arguments.pop('kernel')[0].decode('utf-8')
        elif notebook_path.suffix == '.ipynb':
            with open(notebook_path, encoding='utf-8') as f:
                nb = json.load(f)
            requested_kernel = nb.get('metadata', {}).get('kernelspec', {}).get('name')
        else:
            requested_kernel = None

        if requested_kernel:
            error_html = await self._kernel_error(requested_kernel, root_url)
            if error_html is not None:
                self.finish(error_html)
                return

        kernel_env = {**os.environ}
        kernel_id = await ensure_async(
            self.kernel_manager.start_kernel(
                kernel_name=requested_kernel,
                path=cwd,
                env=kernel_env,
            )
        )
        kernel_future = self.kernel_manager.get_kernel(kernel_id)
        km = await ensure_async(kernel_future)
        self.kernel = km.client()
        await ensure_async(self.kernel.start_channels())
        await ensure_async(self.kernel.wait_for_ready(timeout=None))

        # Run PanelExecutor inside the kernel
        self.session_id = generate_session_id()
        args = {
            k: [v.decode('utf-8') for v in vs]
            for k, vs in self.request.arguments.items()
        }
        payload = {
            'arguments': args,
            'headers': dict(self.request.headers.items()),
            'cookies': dict(self.request.cookies.items())
        }
        token = generate_jwt_token(self.session_id, extra_payload=payload)
        source = generate_executor(notebook_path, token, root_url)
        msg_id = self.kernel.execute(source)

        # Wait for comm to open and rendered HTML to be returned by the kernel
        try:
            html, comm_id, ext_dirs = await self._get_info(msg_id)
        except (TimeoutError, RuntimeError) as e:
            await self.kernel_manager.shutdown_kernel(kernel_id, now=True)
            html = ERROR_TEMPLATE.render(
                npm_cdn=config.npm_cdn,
                base_url=f'{root_url}/',
                error_type="Kernel Error",
                error="Failed to start application",
                error_msg=HTML_SANITIZER.clean(str(e)),
                title="Panel: Kernel Error"
            )
            self.finish(html)
        else:
            # Sync extension_dirs from kernel to ensure dynamically loaded extensions are served
            extension_dirs.update(ext_dirs)
            state._kernels[self.session_id] = (self.kernel, comm_id, kernel_id, False)
            loop = tornado.ioloop.IOLoop.current()
            loop.call_later(CONNECTION_TIMEOUT, self._check_connected)
            self.finish(html)

    async def _check_connected(self):
        if self.session_id not in state._kernels:
            return
        _, _, kernel_id, connected = state._kernels[self.session_id]
        if not connected:
            await self.kernel_manager.shutdown_kernel(kernel_id, now=True)


class PanelWSProxy(WSHandler, JupyterHandler):  # type: ignore
    """
    The PanelWSProxy serves as a proxy between the frontend and the
    Jupyter kernel that is running the Panel application. It send and
    receives Bokeh protocol messages via a Jupyter Comm.
    """

    _tasks: set[asyncio.Task] = set()

    def __init__(self, tornado_app, *args, **kw) -> None:
        # Note: tornado_app is stored as self.application
        kw['application_context'] = None
        super().__init__(tornado_app, *args, **kw)
        self.kernel: t.Any = None
        self.comm_id: str | None = None
        self.kernel_id: str | None = None
        self.session_id: str | None = None

    def initialize(self, *args, **kwargs):
        self._ping_count = 0
        self._ping_job = PeriodicCallback(self._keep_alive, DEFAULT_KEEP_ALIVE_MS)

    def _keep_alive(self):
        self.ping(str(self._ping_count).encode("utf-8"))
        self._ping_count += 1

    # Bokeh's versions consult a Bokeh auth provider the Jupyter server lacks.
    get_current_user = JupyterHandler.get_current_user
    get_login_url = JupyterHandler.get_login_url

    check_origin = _ws_check_origin

    async def prepare(self):
        await _require_jupyter_user(self)

    @tornado.web.authenticated
    async def open(self, path, *args, **kwargs) -> None:
        ''' Initialize a connection to a client.

        Returns:
            None

        '''
        token = self._token

        if self.selected_subprotocol != 'bokeh':
            self.close()
            raise ProtocolError("Subprotocol header is not 'bokeh'")
        elif token is None:
            self.close()
            raise ProtocolError("No token received in subprotocol header")

        if not check_token_signature(token):
            self.close()
            raise ProtocolError("Invalid token signature")

        now = calendar.timegm(dt.datetime.utcnow().utctimetuple())
        payload = get_token_payload(token)
        if 'session_expiry' not in payload:
            self.close()
            raise ProtocolError("Session expiry has not been provided")
        elif now >= payload['session_expiry']:
            self.close()
            raise ProtocolError("Token is expired.")

        try:
            protocol = Protocol()
            self.receiver = Receiver(protocol)
        except ProtocolError as e:
            logger.error("Could not create new server session, reason: %s", e)
            self.close()
            raise e

        self.session_id = get_session_id(token)
        if self.session_id not in state._kernels:
            self.close()
            error = f"Session ID '{self.session_id}' does not correspond to any active kernel."
            raise RuntimeError(error)

        kernel_info: tuple[t.Any, str, str, bool] = state._kernels[self.session_id]
        self.kernel, self.comm_id, self.kernel_id, _ = kernel_info
        state._kernels[self.session_id] = kernel_info[:-1] + (True,)

        ack_msg = protocol.create('ACK')
        await self.send_message(ack_msg)

        self._ping_job.start()
        task = asyncio.create_task(self._check_for_message())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _check_for_message(self):
        while True:
            if self.kernel is None:
                break
            try:
                msg = await ensure_async(self.kernel.iopub_channel.get_msg(timeout=None))
            except Empty as e:
                if not await ensure_async(self.kernel.is_alive()):
                    raise RuntimeError("Kernel died before expected shutdown of Panel app.") from e
                continue

            msg_type = msg['header']['msg_type']
            if msg_type == 'stream' and msg['content']['name'] == 'stderr':
                logger.error(msg['content']['text'])
                continue
            elif not (msg_type == 'comm_msg' and msg['content']['comm_id'] == self.comm_id):
                continue
            content, metadata = msg['content'], msg['metadata']
            status = metadata.get('status')

            if status == 'protocol_error':
                return self._protocol_error(content['data'])
            elif status == 'internal_error':
                return self._internal_error(content['data'])
            binary = metadata.get('binary')
            if binary:
                fragment = msg['buffers'][0].tobytes()
            else:
                fragment = content['data']
                if isinstance(fragment, dict):
                    fragment = json.dumps(fragment)
            message = await self._receive(fragment)
            if message:
                await self.send_message(message)

    async def on_message(self, fragment: str | bytes) -> None:
        content = {
            'comm_id': self.comm_id,
            'data': fragment,
            'target_name': self.session_id
        }
        msg = self.kernel.session.msg("comm_msg", content)
        self.kernel.shell_channel.send(msg)

    def on_close(self) -> None:
        """
        Clean up when the connection is closed.
        """
        logger.info('WebSocket connection closed: code=%s, reason=%r', self.close_code, self.close_reason)
        if self.session_id in state._kernels:
            del state._kernels[self.session_id]
        self._ping_job.stop()
        self._shutdown_futures = [
            asyncio.ensure_future(self.kernel.shutdown(reply=True)),
            asyncio.ensure_future(self.kernel_manager.shutdown_kernel(self.kernel_id, now=True))
        ]
        self.kernel = None


def _load_jupyter_server_extension(notebook_app):
    base_url = notebook_app.web_app.settings["base_url"]

    # Set up handlers
    notebook_app.web_app.add_handlers(
        host_pattern=r".*$",
        host_handlers=[
            (urljoin(base_url, r"panel-preview/static/extensions/(.*)"),
             ExtensionStaticHandler, dict(root=extension_dirs)),
            (urljoin(base_url, r"panel-preview/static/(.*)"),
             BokehStaticHandler),
            (urljoin(base_url, r"panel-preview/render/(.*)/ws"),
             PanelWSProxy),
            (urljoin(base_url, r"panel-preview/render/(.*)"),
             PanelJupyterHandler, {}),
            (urljoin(base_url, r"panel-preview/layout/(.*)"),
             PanelLayoutHandler, {}),
            (urljoin(base_url, r"panel_dist/(.*)"),
             StaticFileHandler, dict(path=DIST_DIR)),
            (urljoin(base_url, f'panel-preview/{COMPONENT_PATH}(.*)'),
             JupyterComponentResourceHandler, {})
        ]
    )
    os.environ[JUPYTER_ENDPOINT_ENV] = '1'


# compat for older versions of Jupyter
load_jupyter_server_extension = _load_jupyter_server_extension
