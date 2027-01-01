from __future__ import annotations

import asyncio
import base64
import contextlib
import http.server
import json
import mimetypes
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import time
import uuid

from functools import partial
from itertools import count
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from urllib.parse import unquote, urlencode, urlparse

import bokeh
import numpy as np
import param
import pytest
import requests

from bokeh.util.paths import bokehjs_path
from packaging.version import Version
from tornado.httpclient import AsyncHTTPClient, HTTPRequest
from tornado.httpserver import HTTPServer
from tornado.netutil import bind_sockets
from tornado.web import Application, RequestHandler
from tornado.websocket import WebSocketHandler, websocket_connect

import panel as pn

from panel.io.resources import CDN_DIST, DIST_DIR
from panel.io.server import serve
from panel.io.state import state

# Ignore tests which are not yet working with Bokeh 3.
# Will begin to fail again when the first rc is released.
pnv = Version(pn.__version__)

not_osx = pytest.mark.skipif(sys.platform == 'darwin', reason="Sometimes fails on OSX")
not_windows = pytest.mark.skipif(sys.platform == 'win32', reason="Does not work on Windows")

try:
    import holoviews as hv
    hv_version: Version | None = Version(hv.__version__)
except Exception:
    hv, hv_version = None, None  # type: ignore
hv_available = pytest.mark.skipif(hv_version is None or hv_version < Version('1.13.0a23'),
                                  reason="requires holoviews")

try:
    import matplotlib as mpl
    mpl.use('Agg')
except Exception:
    mpl = None  # type: ignore
mpl_available = pytest.mark.skipif(mpl is None, reason="requires matplotlib")

try:
    import streamz
except Exception:
    streamz = None  # type: ignore
streamz_available = pytest.mark.skipif(streamz is None, reason="requires streamz")

try:
    import jupyter_bokeh
except Exception:
    jupyter_bokeh = None  # type: ignore
jb_available = pytest.mark.skipif(jupyter_bokeh is None, reason="requires jupyter_bokeh")

try:
    import polars
except Exception:
    polars = None  # type: ignore
polars_available = pytest.mark.skipif(polars is None, reason="requires polars")

try:
    import pyarrow
except Exception:
    pyarrow = None  # type: ignore
pyarrow_available = pytest.mark.skipif(pyarrow is None, reason="requires pyarrow")

APP_PATTERN = re.compile(r'Bokeh app running at: http://localhost:(\d+)/')
ON_POSIX = 'posix' in sys.builtin_module_names
# The tests that render WebGL in software can stall the others on CI for 20 seconds
CI = bool(os.environ.get('CI'))
LOAD_TIMEOUT = 60_000 if CI else 15_000
WAIT_TIMEOUT = 60_000 if CI else 5000
ACTION_TIMEOUT = 60_000 if CI else 20_000

linux_only = pytest.mark.skipif(platform.system() != 'Linux', reason="Only supported on Linux")
unix_only = pytest.mark.skipif(platform.system() == 'Windows', reason="Only supported on unix-like systems")

from panel.pane.alert import Alert
from panel.pane.markup import Markdown
from panel.widgets.button import _ButtonBase
from panel.widgets.indicators import BooleanStatus, LoadingSpinner


def _pmui_patched_globals():
    """
    Globals panel-material-ui patches on import, which would otherwise leak
    Material widgets and templates into every later test.
    """
    import panel.io.convert
    import panel.io.resources
    import panel.io.server

    from panel.io.state import _state
    from panel.pane import HoloViews
    from panel.param import Param

    return (
        (Param, 'mapping'),
        (Param, 'input_widgets'),
        (HoloViews, 'default_widgets'),
        (panel.io.convert, 'BASE_TEMPLATE'),
        (panel.io.resources, 'BASE_TEMPLATE'),
        (panel.io.server, 'BASE_TEMPLATE'),
        (_state, '_notification_type'),
    )


def _copy(value):
    # The mappings are patched in place, the templates cannot be copied.
    return dict(value) if isinstance(value, dict) else value


# Captured when the test suite loads, before any test can import panel.ui.
CLASSIC_GLOBALS = [
    (obj, attr, _copy(getattr(obj, attr))) for obj, attr in _pmui_patched_globals()
]


def restore_classic_globals() -> list[str]:
    """
    Undoes panel-material-ui's import-time patches, returning the names of
    the globals that had been patched.
    """
    patched = []
    for obj, attr, value in CLASSIC_GLOBALS:
        if getattr(obj, attr) != value:
            patched.append(f'{obj.__name__}.{attr}')
            setattr(obj, attr, _copy(value))
    return patched


def global_design():
    """The global design, bypassing the per-session lookup."""
    return param.Parameterized.__getattribute__(pn.config, 'design')


def set_global_design(design):
    param.Parameterized.__setattr__(pn.config, 'design', design)


def import_panel_ui():
    """
    Imports panel.ui without letting it change what the classic suite
    renders: the patches are undone and the design it selects is reverted,
    so tests opt into MaterialUIDesign explicitly.
    """
    prior_design = global_design()
    try:
        import panel.ui
    finally:
        restore_classic_globals()
        set_global_design(prior_design)
    return panel.ui


def mpl_figure():
    import matplotlib.pyplot as plt
    fig = plt.figure()
    ax = fig.add_subplot(111)
    ax.plot(np.random.rand(10, 2))
    plt.close(fig)
    return fig


def check_layoutable_properties(layoutable, model):
    layoutable.styles = {"background": '#fffff0'}
    assert model.styles["background"] == '#fffff0'

    layoutable.css_classes = ['custom_class']
    if isinstance(layoutable, Alert):
        assert model.css_classes == ['markdown', 'custom_class', 'alert', 'alert-primary']
    elif isinstance(layoutable, Markdown):
        assert model.css_classes == ['markdown', 'custom_class']
    elif isinstance(layoutable, _ButtonBase):
        assert model.css_classes == ['solid', 'custom_class']
    elif isinstance(layoutable, BooleanStatus):
        assert model.css_classes == ['dot', 'custom_class']
    elif isinstance(layoutable, LoadingSpinner):
        assert model.css_classes == ['loader', 'light', 'custom_class']
    else:
        assert model.css_classes == ['custom_class']

    layoutable.width = 500
    assert model.width == 500

    layoutable.height = 450
    assert model.height == 450

    layoutable.min_height = 300
    assert model.min_height == 300

    layoutable.min_width = 250
    assert model.min_width == 250

    layoutable.max_height = 600
    assert model.max_height == 600

    layoutable.max_width = 550
    assert model.max_width == 550

    layoutable.margin = 10
    assert model.margin == 10

    layoutable.sizing_mode = 'stretch_width'
    assert model.sizing_mode == 'stretch_width'

    layoutable.width_policy = 'max'
    assert model.width_policy == 'max'

    layoutable.height_policy = 'min'
    assert model.height_policy == 'min'


def open_jupyter_preview(page, url):
    """
    Navigates to a Jupyter preview URL and confirms the run prompt the
    server shows for navigations not initiated by one of its own pages.
    """
    page.goto(url)
    page.locator('#confirm-run').click()


def wait_until(fn, page=None, timeout=None, interval=100):
    """
    Exercise a test function in a loop until it evaluates to True
    or times out.

    The function can either be a simple lambda that returns True or False:
    >>> wait_until(lambda: x.values() == ['x'])

    Or a defined function with an assert:
    >>> def _()
    >>>    assert x.values() == ['x']
    >>> wait_until(_)

    In a Playwright context test you should pass the page fixture:
    >>> wait_until(lambda: x.values() == ['x'], page)

    Parameters
    ----------
    fn : callable
        Callback
    page : playwright.sync_api.Page, optional
        Playwright page
    timeout : int, optional
        Total timeout in milliseconds, by default 5000
    interval : int, optional
        Waiting interval, by default 100

    Adapted from pytest-qt.
    """
    # Hide this function traceback from the pytest output if the test fails
    __tracebackhide__ = True

    if timeout is None:
        timeout = WAIT_TIMEOUT
    start = time.time()

    def timed_out():
        elapsed = time.time() - start
        elapsed_ms = elapsed * 1000
        return elapsed_ms > timeout

    timeout_msg = f"wait_until timed out in {timeout} milliseconds"

    while True:
        try:
            result = fn()
        except AssertionError as e:
            if timed_out():
                raise TimeoutError(f"{timeout_msg}: {e}") from e
        else:
            if result not in (None, True, False):
                raise ValueError(
                    "`wait_until` callback must return None, True or "
                    f"False, returned {result!r}"
                )
            # None is returned when the function has an assert
            if result is None:
                return
            # When the function returns True or False
            if result:
                return
            if timed_out():
                raise TimeoutError(timeout_msg)
        if page:
            # Playwright recommends against using time.sleep
            # https://playwright.dev/python/docs/intro#timesleep-leads-to-outdated-state
            page.wait_for_timeout(interval)
        else:
            time.sleep(interval / 1000)


async def async_wait_until(fn, page=None, timeout=10000, interval=100):
    """
    Exercise a test function in a loop until it evaluates to True
    or times out.

    The function can either be a simple lambda that returns True or False:
    >>> await async_wait_until(lambda: x.values() == ['x'])

    Or a defined function with an assert:
    >>> async def _()
    >>>    assert x.values() == ['x']
    >>> await async_wait_until(_)

    In a Playwright context test, you should pass the page fixture:
    >>> await async_wait_until(lambda: x.values() == ['x'], page)

    Parameters
    ----------
    fn : callable
        Callback
    page : playwright.async_api.Page, optional
        Playwright page
    timeout : int, optional
        Total timeout in milliseconds, by default 10000
    interval : int, optional
        Waiting interval, by default 100

    Adapted from pytest-qt.
    """
    # Hide this function traceback from the pytest output if the test fails
    __tracebackhide__ = True

    start = time.monotonic()

    def timed_out():
        elapsed = time.monotonic() - start
        elapsed_ms = elapsed * 1000
        return elapsed_ms > timeout

    timeout_msg = f"async_wait_until timed out in {timeout} milliseconds"

    while True:
        try:
            result = fn()
            if asyncio.iscoroutine(result):
                result = await result
        except AssertionError as e:
            if timed_out():
                raise TimeoutError(timeout_msg) from e
            raise e
        else:
            if result not in (None, True, False):
                raise ValueError(
                    "`async_wait_until` callback must return None, True, or "
                    f"False, returned {result!r}"
                )
            # None is returned when the function has an assert
            if result is None:
                return
            # When the function returns True
            if result:
                return
            if timed_out():
                raise TimeoutError(timeout_msg)
        if page:
            # Playwright recommends against using time.sleep
            # https://playwright.dev/python/docs/intro#timesleep-leads-to-outdated-state
            await page.wait_for_timeout(interval)
        else:
            await asyncio.sleep(interval / 1000)


def get_ctrl_modifier():
    """
    Get the CTRL modifier on the current platform.
    """
    if sys.platform in ['linux', 'win32']:
        return 'Control'
    elif sys.platform == 'darwin':
        return 'Meta'
    else:
        raise ValueError(f'No control modifier defined for platform {sys.platform}')


# The system hands out ports above 32767 to any process, which can take one
# before the server under test binds it.
_ports = count(os.getpid() * 997)


def get_open_ports(n=1):
    ports = []
    while len(ports) < n:
        port = 20_000 + next(_ports) % 12_000
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(('127.0.0.1', port))
            except OSError:
                continue
        ports.append(port)
    return tuple(ports)


UVICORN_SHUTDOWN_TIMEOUT = 5


def bound_uvicorn_shutdown(server):
    """
    uvicorn waits indefinitely for open connections and running requests
    when it shuts down, so a connection a browser never closes blocks the
    test teardown until pytest-timeout kills the worker. Bound the wait;
    uvicorn reads the option when it starts shutting down.

    uvicorn < 0.24 waits for open connections before this timeout applies
    on Python 3.12+, so it is not bounded there.
    """
    if getattr(server.config, 'timeout_graceful_shutdown', 0) is None:
        server.config.timeout_graceful_shutdown = UVICORN_SHUTDOWN_TIMEOUT


def serve_and_wait(app, page=None, prefix=None, port=None, proxy=None, **kwargs):
    server_id = kwargs.pop('server_id', uuid.uuid4().hex)
    if serve_and_wait.server_implementation == 'fastapi':
        from panel.io.fastapi import serve as serve_app
    else:
        serve_app = serve
    if proxy:
        kwargs['websocket_origin'] = [f'localhost:{proxy}']
    # Tornado reuses the IPv4 port for IPv6, which another process may hold.
    kwargs.setdefault('address', '127.0.0.1')
    serve_app(app, port=port or 0, threaded=True, show=False, liveness=True, server_id=server_id, prefix=prefix or "", **kwargs)
    # The server registers within milliseconds, a coarse poll would dominate
    wait_until(lambda: server_id in state._servers, page, interval=10)
    server = state._servers[server_id][0]
    if hasattr(server, 'should_exit'):
        bound_uvicorn_shutdown(server)
    if proxy:
        # The proxy answers the paths it does not route itself
        wait_for_server(server.port, prefix=prefix)
    port = proxy if proxy else server.port
    if not proxy and hasattr(server, '_tornado'):
        server._tornado.websocket_origins.add(f'127.0.0.1:{port}')
    wait_for_server(port, prefix=prefix)
    if page:
        page.wait_for_function("document.readyState === 'complete'", timeout=5000)
    return port

serve_and_wait.server_implementation = 'tornado'

def serve_component(page, app, suffix='', wait=True, **kwargs):
    msgs = []
    page.on("console", lambda msg: msgs.append(msg))
    port = serve_and_wait(app, page, **kwargs)
    host = 'localhost' if kwargs.get('proxy') else '127.0.0.1'
    page.goto(f"http://{host}:{port}{suffix}", wait_until="domcontentloaded")

    if wait:
        wait_until(lambda: any("Websocket connection 0 is now open" in str(msg) for msg in msgs), page, interval=10)

    if page and wait:
        # Heavy bundles can take over 5s to load on a busy runner.
        page.wait_for_function("document.readyState === 'complete'", timeout=LOAD_TIMEOUT)
        # The views request their stylesheets only once they render.
        wait_until(lambda: any(
            "items were rendered successfully" in str(msg) or "Error rendering Bokeh items" in str(msg)
            for msg in msgs
        ), page, interval=10)
        page.wait_for_function(_STYLESHEETS_SETTLED, timeout=LOAD_TIMEOUT)
    return msgs, port


def is_remote(url):
    return urlparse(url).hostname not in (None, 'localhost', '127.0.0.1')


# Patterns rather than predicates, so Playwright only intercepts these
# requests instead of holding every request until the test next makes a
# Playwright call.
CDN_DIST_PATTERN = re.compile('^' + re.escape(CDN_DIST))
REMOTE_PATTERN = re.compile(rf'^(?!{re.escape(CDN_DIST)})https?://(?!(localhost|127\.0\.0\.1)[:/])')


def local_dist_file(url):
    """
    Returns the file in the local panel/dist that a URL on Panel's CDN
    refers to, or None if it is not there.
    """
    path = DIST_DIR / unquote(urlparse(url).path).removeprefix(urlparse(CDN_DIST).path)
    return path if path.is_file() else None


def serve_local_bokehjs(route):
    name = Path(urlparse(route.request.url).path).name.replace(f'-{bokeh.__version__}', '')
    return route.fulfill(path=bokehjs_path() / 'js' / name)


def _local_dist_response(route):
    path = local_dist_file(route.request.url)
    if path is None:
        return None
    # Bundled files such as vega@6.1.2 have no extension to guess from
    content_type = mimetypes.guess_type(path.name)[0] or 'text/javascript'
    return {'status': 200, 'path': path, 'content_type': content_type}


def serve_local_dist(route):
    """
    Answers requests to Panel's CDN with the local panel/dist, since a
    release commit points the CDN at a version that is not published yet.
    """
    if (response := _local_dist_response(route)) is None:
        route.fallback()
    else:
        route.fulfill(**response)


async def serve_local_dist_async(route):
    if (response := _local_dist_response(route)) is None:
        await route.fallback()
    else:
        await route.fulfill(**response)


class RemoteRequests:
    """
    Records the requests a browser context makes to remote hosts, so a
    test failing because a CDN such as esm.sh is slow or down says so
    instead of looking like a render that never finished.
    """

    def __init__(self, context):
        self._pending = {}
        self._failed = []
        self._fetch_errors = {}
        context.on("request", self._on_request)
        context.on("response", self._on_response)
        context.on("requestfinished", self._on_finished)
        context.on("requestfailed", self._on_failed)

    def fetch_failed(self, request, error):
        """
        Records why a route handler that fetches on the browser's behalf
        failed, since the request it aborts only reports a generic error.
        """
        self._fetch_errors[request] = str(error).splitlines()[0]

    def _on_request(self, request):
        if is_remote(request.url):
            self._pending[request] = time.monotonic()

    def _on_response(self, response):
        if response.status >= 400 and response.request in self._pending:
            self._failed.append(f"{response.url} (HTTP {response.status})")

    def _on_finished(self, request):
        self._pending.pop(request, None)

    def _on_failed(self, request):
        if self._pending.pop(request, None) is not None:
            failure = self._fetch_errors.pop(request, request.failure)
            self._failed.append(f"{request.url} ({failure})")

    def report(self):
        now = time.monotonic()
        lines = [f"failed: {failure}" for failure in self._failed]
        lines += [
            f"pending for {now - start:.1f}s: {request.url}"
            for request, start in self._pending.items()
        ]
        return "\n".join(lines)


# Chromium also gives a stylesheet that failed to load an empty sheet, so
# only one still in flight has none.
_STYLESHEETS_SETTLED = """() => {
    const settled = (root) => [...root.querySelectorAll('*')].every((el) => el.shadowRoot == null || (
        [...el.shadowRoot.querySelectorAll('link[rel="stylesheet"]')].every((link) => link.sheet != null)
        && settled(el.shadowRoot)
    ))
    return settled(document)
}"""


def serve_and_request(app, suffix="", n=1, port=None, proxy=None, **kwargs):
    port = serve_and_wait(app, port=port, proxy=proxy, **kwargs)
    if proxy:
        port = proxy
    reqs = [r for _ in range(n) if (r := requests.get(f"http://127.0.0.1:{port}{suffix}", timeout=30)).ok]
    assert len(reqs) == n, "Not all requests were successful"
    return reqs[0] if n == 1 else reqs


def wait_for_server(port, prefix=None, timeout=3):
    start = time.time()
    prefix = prefix or ""
    if not prefix.endswith('/'):
        prefix += '/'
    url = f"http://127.0.0.1:{port}{prefix}liveness"
    error = None
    while True:
        try:
            if requests.get(url, timeout=timeout).ok:
                return
        except Exception as e:
            error = e
        time.sleep(0.05)
        if (time.time()-start) > timeout:
            raise RuntimeError(f'{url} did not respond before timeout: {error}')


def terminate_panel_serve(p):
    pgid = None
    if ON_POSIX:
        try:
            pgid = os.getpgid(p.pid)
        except OSError:
            pass
    p.terminate()
    try:
        p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    if pgid is not None:
        # `--num-procs` forks children that outlive the process it started them from
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@contextlib.contextmanager
def run_panel_serve(args, cwd=None):
    cmd = [sys.executable, "-m", "panel", "serve", *map(str, args)]
    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, cwd=cwd,
        close_fds=ON_POSIX, start_new_session=ON_POSIX
    )
    try:
        yield p
    except BaseException as e:
        terminate_panel_serve(p)
        print("An error occurred: %s", e)  # noqa: T201
        try:
            out = p.stdout.read().decode()
            print("\n---- subprocess stdout follows ----\n")  # noqa: T201
            print(out)  # noqa: T201
        except Exception:
            pass
        raise
    else:
        terminate_panel_serve(p)


class NBSR:
    def __init__(self, stream) -> None:
        '''
        NonBlockingStreamReader

        stream: the stream to read from.
                Usually a process' stdout or stderr.
        '''

        self._s = stream
        self._q: Queue = Queue()

        def _populateQueue(stream, queue):
            '''
            Collect lines from 'stream' and put them in 'queue'.
            '''
            for line in iter(stream.readline, b''):
                queue.put(line)
            stream.close()

        self._t = Thread(target = _populateQueue,
                args = (self._s, self._q))
        self._t.daemon = True
        self._t.start() #start collecting lines from the stream

    def readline(self, timeout=None):
        try:
            return self._q.get(
                block=timeout is not None,
                timeout=timeout
            )
        except Empty:
            return None

def wait_for_regex(stdout, regex, count=1, return_output=False):
    if isinstance(stdout, NBSR):
        nbsr = stdout
    else:
        nbsr = NBSR(stdout)
    m = None
    output, found = [], []
    for _ in range(30):
        o = nbsr.readline(0.5)
        if not o:
            continue
        out = o.decode('utf-8')
        output.append(out)
        m = regex.search(out)
        if m is not None:
            found.append(m.group(1))
        if len(found) == count:
            break
    if len(found) < count:
        output = '\n    '.join(output)
        pytest.fail(
            "No matching log line in process output, following output "
            f"was captured:\n\n   {output}"
        )
    return (found, output) if return_output else found

def wait_for_port(stdout):
    return int(wait_for_regex(stdout, APP_PATTERN)[0])

def write_file(content, file_obj):
    file_obj.write(content)
    file_obj.flush()
    os.fsync(file_obj)
    file_obj.seek(0)


def http_serve_directory(directory=".", port=0):
    """Spawns an http.server.HTTPServer in a separate thread on the given port.
    The server serves files from the given *directory*. The port listening on
    will automatically be picked by the operating system to avoid race
    conditions when trying to bind to an open port that turns out not to be
    free after all. The hostname is always "localhost".

    Parameters
    -----------
    directory : str, optional
        The directory to server files from. Defaults to the current directory.
    port : int, optional
        Port to serve on, defaults to zero which assigns a random port.

    Returns
    -------
    http.server.HTTPServer
        The HTTP server which is serving files from a separate thread.
        It is not super necessary but you might want to call shutdown() on the
        returned HTTP server object. This will stop the infinite request loop
        running in the thread which in turn will then exit. The reason why this
        is only optional is that the thread in which the server runs is a daemon
        thread which will be terminated when the main thread ends.
        By calling shutdown() you'll get a cleaner shutdown because the socket
        is properly closed.
    str
        The address of the server as a string, e.g. "http://localhost:1234".
    """
    hostname = "localhost"
    directory = os.path.abspath(directory)
    handler = partial(_SimpleRequestHandler, directory=directory)
    httpd = http.server.HTTPServer((hostname, port), handler, False)
    # Block only for 0.5 seconds max
    httpd.timeout = 0.5
    try:
        httpd.server_bind()
    except Exception:
        httpd.server_close()
        raise

    address = f"http://{hostname}:{httpd.server_port}"

    httpd.server_activate()

    def serve_forever(httpd):
        with httpd:
            httpd.serve_forever()

    thread = Thread(target=serve_forever, args=(httpd, ), daemon=True)
    thread.start()

    return httpd, address

class _SimpleRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Same as SimpleHTTPRequestHandler with adjusted logging."""

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Embedder-Policy', 'credentialless')
        http.server.SimpleHTTPRequestHandler.end_headers(self)


_HOP_BY_HOP = {'connection', 'content-length', 'keep-alive', 'transfer-encoding', 'upgrade'}


class _PrefixProxyMixin:
    """
    Forwards requests below a path prefix to an upstream server with the
    prefix stripped, declaring it in the headers a proxy would set.
    """

    def initialize(self, proxy):
        self.proxy = proxy

    def _upstream(self, scheme, path):
        for public, internal in self.proxy.get('path_map', {}).items():
            if path == public or path.startswith(f'{public}/'):
                path = internal + path[len(public):]
                break
        query = f'?{self.request.query}' if self.request.query else ''
        return f"{scheme}://localhost:{self.proxy['upstream']}/{path}{query}"

    def _upstream_headers(self):
        headers = {
            name: value for name, value in self.request.headers.get_all()
            if name.lower() in ('cookie', 'content-type', 'origin', 'accept')
        }
        headers['Host'] = self.proxy.get('host') or self.request.host
        headers['X-Forwarded-Host'] = self.request.host
        headers['X-Forwarded-Proto'] = self.request.protocol
        if self.proxy.get('forward_prefix', True):
            headers['X-Forwarded-Prefix'] = self.proxy['prefix']
        if self.proxy.get('path_map'):
            headers['X-Forwarded-Uri'] = self.request.uri
        headers.update(self.proxy.get('headers', {}))
        return headers


class _PrefixProxyHandler(_PrefixProxyMixin, RequestHandler):

    async def get(self, path):
        response = await AsyncHTTPClient().fetch(
            self._upstream('http', path), method=self.request.method,
            headers=self._upstream_headers(), body=self.request.body or None,
            follow_redirects=False, raise_error=False, decompress_response=False,
        )
        self.proxy['requests'].append((response.code, self.request.uri))
        self.set_status(response.code)
        self.clear_header('Content-Type')
        for name, value in response.headers.get_all():
            if name.lower() not in _HOP_BY_HOP:
                self.add_header(name, value)
        self.finish(response.body)

    post = get


class _PrefixProxyWebSocket(_PrefixProxyMixin, WebSocketHandler):

    def check_origin(self, origin):
        return True

    def select_subprotocol(self, subprotocols):
        return subprotocols[0] if subprotocols else None

    async def open(self, path):
        protocols = self.request.headers.get('Sec-WebSocket-Protocol', '')
        self.upstream = await websocket_connect(
            HTTPRequest(self._upstream('ws', path), headers=self._upstream_headers()),
            subprotocols=[p.strip() for p in protocols.split(',') if p.strip()],
            max_message_size=2**28,
        )
        self.proxy['websockets'].append(self.request.path)
        self._forwarding = asyncio.ensure_future(self._forward_upstream())

    async def _forward_upstream(self):
        while (message := await self.upstream.read_message()) is not None:
            await self.write_message(message, binary=isinstance(message, bytes))
        self.close()

    async def on_message(self, message):
        await self.upstream.write_message(message, binary=isinstance(message, bytes))

    def on_close(self):
        self.upstream.close()


class _OAuthAuthorizeHandler(RequestHandler):

    def initialize(self, provider):
        self.provider = provider

    def get(self):
        redirect_uri = self.get_argument('redirect_uri')
        self.provider['redirect_uris'].append(redirect_uri)
        query = urlencode({'code': 'code', 'state': self.get_argument('state')})
        self.redirect(f'{redirect_uri}?{query}')


class _OAuthTokenHandler(RequestHandler):

    def initialize(self, provider):
        self.provider = provider

    def post(self):
        user = base64.urlsafe_b64encode(
            json.dumps({'email': self.provider['user']}).encode()
        ).rstrip(b'=').decode()
        token = f'e30.{user}.signature'
        self.write({'access_token': token, 'id_token': token, 'expires_in': 3600})


@contextlib.contextmanager
def proxied_oauth_provider(prefix='/proxy', **proxy):
    """
    Serves a reverse proxy, which strips the path ``prefix`` off the
    requests it forwards, next to an OAuth provider that signs every
    user in without asking.

    Yields a dictionary holding the ``port`` both are served on, the
    ``AUTHORIZE_URL`` and ``TOKEN_URL`` of the provider and the
    ``redirect_uris`` it was asked to return to. The proxy starts
    forwarding once the port of the ``upstream`` server is set and
    records the ``requests`` and ``websockets`` it forwards.
    """
    info = dict(
        proxy, prefix=prefix, upstream=None, user='proxy@panel.org',
        redirect_uris=[], requests=[], websockets=[]
    )
    started = Event()

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        app = Application([
            ('/oauth/authorize', _OAuthAuthorizeHandler, dict(provider=info)),
            ('/oauth/token', _OAuthTokenHandler, dict(provider=info)),
            (rf'{prefix}/(.*/ws)', _PrefixProxyWebSocket, dict(proxy=info)),
            (rf'{prefix}/?(.*)', _PrefixProxyHandler, dict(proxy=info)),
        ])
        sockets = bind_sockets(0, '127.0.0.1')
        server = HTTPServer(app)
        server.add_sockets(sockets)
        port = sockets[0].getsockname()[1]
        info.update(
            port=port, loop=loop,
            AUTHORIZE_URL=f'http://localhost:{port}/oauth/authorize',
            TOKEN_URL=f'http://localhost:{port}/oauth/token',
        )
        started.set()
        loop.run_forever()
        server.stop()
        loop.close()

    thread = Thread(target=run, daemon=True)
    thread.start()
    started.wait(10)
    try:
        yield info
    finally:
        info['loop'].call_soon_threadsafe(info['loop'].stop)
        thread.join(10)


@contextlib.contextmanager
def reverse_proxy(port=None, proxy_port=None):
    if port is None:
        port, = get_open_ports(1)
    # A free port can be taken again before caddy binds it
    for _ in range(5 if proxy_port is None else 1):
        process, bound_port = _start_reverse_proxy(port, proxy_port or get_open_ports(1)[0])
        if process.poll() is None:
            break
    else:
        raise RuntimeError('caddy could not bind a port')
    try:
        yield port, bound_port
    finally:
        process.terminate()
        process.wait()


def _start_reverse_proxy(port, proxy_port):
    headers = {
        "request": {
            "set": {
                "Connection": ["Upgrade"],
                "Upgrade": ["websocket"]
            }
        }
    }
    route_config = {
        "match": [
            {"path": ["/proxy/*"]},
            {"path_regexp": {
                "name": "proxy_path",
                "pattern": "^/proxy/([^/]+)"
            }}
        ],
        "handle": [
            {"handler": "rewrite", "strip_path_prefix": "/proxy"},
            {"handler": "reverse_proxy", "upstreams": [{"dial": f"localhost:{port}"}]}
        ]
    }
    ws_config = {
        "match": [
            {"path_regexp": {
                "name": "ws_path",
                "pattern": "^/proxy/([^/]+)/ws"
            }}
        ],
        "handle": [
            {"handler": "rewrite", "strip_path_prefix": "/proxy"},
            {"handler": "reverse_proxy", "upstreams": [{"dial": f"localhost:{port}"}], "headers": headers}
        ]
    }
    proxy_config = {
        "listen": [f"127.0.0.1:{proxy_port}"],
        "routes": [route_config, ws_config]
    }
    config = {
        "admin": {"disabled": True},
        "apps": {"http": {"servers": {"srv0": proxy_config}}},
    }
    process = subprocess.Popen(
        ['caddy', 'run', '--config', '-'],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=ON_POSIX, text=True
    )
    process.stdin.write(json.dumps(config))
    process.stdin.close()
    lines: Queue[str | None] = Queue()
    # Caddy logs after the test that started it, which only the stderr the
    # test captured at the start keeps out of the test run.
    log = os.fdopen(os.dup(2), 'w')

    def forward_log():
        with process.stderr, log:
            for line in process.stderr:
                log.write(line)
                log.flush()
                lines.put(line)
        lines.put(None)

    Thread(target=forward_log, daemon=True).start()
    # Whatever else holds the port would answer a probe of it, so only
    # caddy can tell whether it is serving.
    deadline = time.monotonic() + 10
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            line = lines.get(timeout=remaining)
        except Empty:
            break
        if line is None:
            process.wait()
            break
        if 'serving initial configuration' in line:
            break
    return process, proxy_port
