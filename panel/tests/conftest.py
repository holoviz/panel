"""
A module containing testing utilities and fixtures.
"""
import asyncio
import atexit
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import sys
import tempfile
import time
import unittest

from contextlib import contextmanager, suppress
from functools import cache
from subprocess import PIPE, Popen

import pandas as pd
import pytest

from bokeh.client import pull_session
from bokeh.document import Document
from bokeh.io.doc import _PATCHED_CURDOCS, curdoc, set_curdoc as set_bkdoc
from bokeh.io.state import _STATE
from pyviz_comms import Comm

from panel import config, serve
from panel.config import panel_extension
from panel.io.compile import check_cli_tool
from panel.io.reload import (
    _local_modules, _modules, _watched_files, async_file_watcher, watch,
)
from panel.io.resource_spec import _DECLARED_CACHE, _SPEC_CACHE
from panel.io.resources import (
    _BUNDLE_CACHE, EXTENSION_CDN, JUPYTER_ENDPOINT_ENV,
)
from panel.io.state import set_curdoc, state
from panel.pane import HTML, Markdown
from panel.tests.util import (
    CDN_DIST_PATTERN, REMOTE_PATTERN, RemoteRequests, get_open_ports,
    global_design, import_panel_ui, restore_classic_globals,
    reverse_proxy as reverse_proxy_ctx, serve_and_wait, serve_local_dist,
    set_global_design,
)
from panel.theme import Design

CUSTOM_MARKS = ('ui', 'jupyter', 'subprocess', 'docs')
TEST_DIR = pathlib.Path(__file__).parent

config.apply_signatures = False

JUPYTER_PORT = 8887
JUPYTER_TIMEOUT = 15 # s
JUPYTER_PROCESS = None

if os.name != 'nt':
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))


for e in os.environ:
    if e.startswith(('BOKEH_', "PANEL_")) and e not in ("PANEL_LOG_LEVEL", "PANEL_TEST_AUTH"):
        os.environ.pop(e, None)

# The IPython shells of parallel test processes would otherwise share one history database
IPYTHON_DIR = tempfile.mkdtemp(prefix="panel-ipython-")
os.environ["IPYTHONDIR"] = IPYTHON_DIR
atexit.register(shutil.rmtree, IPYTHON_DIR, ignore_errors=True)

@cache
def internet_available(host="8.8.8.8", port=53, timeout=3):
    """Check if the internet connection is available."""
    try:
        socket.setdefaulttimeout(timeout)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
            conn.connect((host, port))
        return True
    except OSError:
        return False

def port_open(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    is_open = sock.connect_ex(("127.0.0.1", port)) == 0
    sock.close()
    return is_open


def get_default_port():
    worker_count = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
    worker_id = os.environ.get("PYTEST_XDIST_WORKER", "0")
    worker_idx = int(re.sub(r"\D", "", worker_id))
    return 9001 + (worker_idx * worker_count * 10)

def start_jupyter():
    global JUPYTER_PORT, JUPYTER_PROCESS
    args = [
        'jupyter', 'server', '--port', str(JUPYTER_PORT), '--ip', '127.0.0.1',
        "--NotebookApp.token=''", "--ServerApp.jpserver_extensions={'nbclassic': True}",
    ]
    JUPYTER_PROCESS = process = Popen(args, stdout=PIPE, stderr=PIPE, bufsize=1, encoding='utf-8')
    deadline = time.monotonic() + JUPYTER_TIMEOUT
    while True:
        line = process.stderr.readline()
        time.sleep(0.02)
        if "http://127.0.0.1:" in line:
            host = "http://127.0.0.1:"
            break
        if "http://localhost:" in line:
            host = "http://localhost:"
            break
        if time.monotonic() > deadline:
            raise TimeoutError(
                f'jupyter server did not start within {JUPYTER_TIMEOUT} seconds.'
            )
    JUPYTER_PORT = int(line.split(host)[-1][:4])

def cleanup_jupyter():
    if JUPYTER_PROCESS is not None:
        os.kill(JUPYTER_PROCESS.pid, signal.SIGTERM)

@pytest.fixture
def jupyter_preview(request):
    path = pathlib.Path(request.fspath.dirname)
    rel = str(path.relative_to(pathlib.Path(request.config.invocation_dir).absolute())).replace(os.sep, "/")
    return f'http://127.0.0.1:{JUPYTER_PORT}/panel-preview/render/{rel}'

atexit.register(cleanup_jupyter)

ON_WINDOWS = sys.platform == 'win32'

# How Chromium and Python report WSAENOBUFS
WINDOWS_SOCKET_ERRORS = ['ERR_NO_BUFFER_SPACE', 'WinError 10055']

optional_markers = {
    "ui": {
        "help": "Runs UI related tests",
        "marker-descr": "UI test marker",
        "skip-reason": "Test only runs with the --ui option."
    },
    "jupyter": {
        "help": "Runs Jupyter related tests",
        "marker-descr": "Jupyter test marker",
        "skip-reason": "Test only runs with the --jupyter option."
    },
    "subprocess": {
        "help": "Runs tests that fork the process",
        "marker-descr": "Subprocess test marker",
        "skip-reason": "Test only runs with the --subprocess option."
    },
    "docs": {
        "help": "Runs docs specific tests",
        "marker-descr": "Docs test marker",
        "skip-reason": "Test only runs with the --docs option."
    }
}


def pytest_addoption(parser):
    for marker, info in optional_markers.items():
        parser.addoption(f"--{marker}", action="store_true",
                         default=False, help=info['help'])
    parser.addoption('--repeat', action='store',
        help='Number of times to repeat each test')

def pytest_configure(config):
    for marker, info in optional_markers.items():
        config.addinivalue_line("markers",
                                "{}: {}".format(marker, info['marker-descr']))
    if config.option.jupyter and not port_open(JUPYTER_PORT):
        start_jupyter()

    config.addinivalue_line("markers", "internet: mark test as requiring an internet connection")
    config.addinivalue_line("markers", "panel_ui: mark test as importing panel.ui")


def pytest_sessionfinish(session):
    is_xdist_worker = hasattr(session.config, 'workerinput')
    if not is_xdist_worker and (cache_dir := _remote_cache_dir(session.config)) is not None:
        _prune_remote_cache(cache_dir)


def pytest_generate_tests(metafunc):
    repeat = getattr(metafunc.config.option, 'repeat', None)
    if repeat is not None:
        count = int(repeat)

        # We're going to duplicate these tests by parametrizing them,
        # which requires that each test has a fixture to accept the parameter.
        # We can add a new fixture like so:
        metafunc.fixturenames.append('tmp_ct')

        # Now we parametrize. This is what happens when we do e.g.,
        # @pytest.mark.parametrize('tmp_ct', range(count))
        # def test_foo(): pass
        metafunc.parametrize('tmp_ct', range(count))

def pytest_collection_modifyitems(config, items):
    skipped, selected = [], []
    markers = [m for m in optional_markers if config.getoption(f"--{m}")]
    not_markers = [m for m in optional_markers if not config.getoption(f"--{m}")]
    empty = not markers
    for item in items:
        if empty and any(m in item.keywords for m in optional_markers):
            skipped.append(item)
        elif empty:
            selected.append(item)
        elif any(m in item.keywords for m in markers) and not any(m in item.keywords for m in not_markers):
            selected.append(item)
        else:
            skipped.append(item)

    for item in selected:
        if item.get_closest_marker("internet") and not item.get_closest_marker("flaky"):
            item.add_marker(pytest.mark.flaky(reruns=3, reason="Downloads remote files, which can fail on a bad connection"))
        elif ON_WINDOWS and item.get_closest_marker("ui") and not item.get_closest_marker("flaky"):
            item.add_marker(pytest.mark.flaky(
                reruns=2, only_rerun=WINDOWS_SOCKET_ERRORS,
                reason="A loaded Windows runner can run out of socket buffers"
            ))

    if 'panel_material_ui' in sys.modules:
        raise pytest.UsageError(
            'panel.ui was imported while collecting tests, which adds the Material '
            'widgets to every test parametrized over Widget subclasses. Import it '
            'inside the test or through the panel_ui fixture.'
        )

    for item in selected:
        if 'panel_ui' in getattr(item, 'fixturenames', ()):
            item.add_marker(pytest.mark.panel_ui)

    config.hook.pytest_deselected(items=skipped)
    # Tests importing panel.ui run last: its components cannot be unregistered,
    # and every later render on the same worker would include their resources.
    items[:] = (
        [item for item in selected if not item.get_closest_marker('panel_ui')] +
        [item for item in selected if item.get_closest_marker('panel_ui')]
    )


def pytest_runtest_setup(item):
    if "internet" in item.keywords and not internet_available():
        pytest.skip("Skipping test: No internet connection")


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args, browser_name):
    if browser_name != "chromium":
        return browser_type_launch_args
    args = [*browser_type_launch_args.get("args", []), "--host-resolver-rules=MAP localhost 127.0.0.1"]
    return {**browser_type_launch_args, "args": args}


_REMOTE_RESPONSES: dict[str, tuple[int, dict[str, str], bytes]] = {}

# Playwright hands back the decoded body
_DROPPED_HEADERS = ('content-encoding', 'content-length', 'transfer-encoding')

# Entries no test has read for this long belong to dependency versions the
# tests no longer load.
REMOTE_CACHE_MAX_AGE = dt.timedelta(days=14)

# Package index pages list every release, so a cached copy would hide releases
# published since and lock micropip to older versions. They are only served
# from the cache when the index can't be reached.
_LIVE_FIRST_PATTERN = re.compile(r'^https://pypi\.org/(simple|pypi)/')


def _remote_cache_dir(config):
    cache = getattr(config, 'cache', None)
    return None if cache is None else cache.mkdir('remote-requests')


def _read_remote_cache(cache_dir, url):
    key = hashlib.sha256(url.encode()).hexdigest()
    meta_path = cache_dir / f'{key}.json'
    try:
        meta = json.loads(meta_path.read_text())
        body = (cache_dir / f'{key}.body').read_bytes()
    except (OSError, ValueError):
        return None
    if meta.get('url') != url:
        return None
    with suppress(OSError):
        os.utime(meta_path)
    return meta['status'], meta['headers'], body


def _write_remote_cache(cache_dir, url, status, headers, body):
    key = hashlib.sha256(url.encode()).hexdigest()
    # Written to a temporary file and renamed, so another xdist worker never
    # reads a partial entry; the metadata goes last since readers look it up first.
    for suffix, data in (('body', body), ('json', json.dumps({'url': url, 'status': status, 'headers': headers}).encode())):
        tmp = cache_dir / f'{key}.{suffix}.{os.getpid()}.tmp'
        with suppress(OSError):
            tmp.write_bytes(data)
            os.replace(tmp, cache_dir / f'{key}.{suffix}')


def _prune_remote_cache(cache_dir):
    cutoff = time.time() - REMOTE_CACHE_MAX_AGE.total_seconds()
    for meta_path in cache_dir.glob('*.json'):
        with suppress(OSError):
            if meta_path.stat().st_mtime < cutoff:
                meta_path.unlink()
                meta_path.with_suffix('.body').unlink(missing_ok=True)


def _serve_cached(route, remote_requests, cache_dir):
    request = route.request
    if request.method != 'GET':
        route.fallback()
        return
    url = request.url
    live_first = bool(_LIVE_FIRST_PATTERN.match(url))
    if url not in _REMOTE_RESPONSES and cache_dir is not None and not live_first:
        if (cached := _read_remote_cache(cache_dir, url)) is not None:
            _REMOTE_RESPONSES[url] = cached
    if url not in _REMOTE_RESPONSES:
        try:
            response = route.fetch()
        except Exception as e:
            if live_first and cache_dir is not None and (cached := _read_remote_cache(cache_dir, url)) is not None:
                _REMOTE_RESPONSES[url] = cached
                route.fulfill(status=cached[0], headers=cached[1], body=cached[2])
                return
            remote_requests.fetch_failed(request, e)
            # Fail the request as the browser would on a network error
            with suppress(Exception):
                route.abort()
            return
        if response.status != 200:
            route.fulfill(response=response)
            return
        headers = {k: v for k, v in response.headers.items() if k.lower() not in _DROPPED_HEADERS}
        _REMOTE_RESPONSES[url] = (response.status, headers, response.body())
        if cache_dir is not None:
            _write_remote_cache(cache_dir, url, *_REMOTE_RESPONSES[url])
    status, headers, body = _REMOTE_RESPONSES[url]
    route.fulfill(status=status, headers=headers, body=body)


@pytest.fixture
def context(context, request):
    # Set the default timeout to 20 secs
    context.set_default_timeout(20_000)
    context.route(CDN_DIST_PATTERN, serve_local_dist)
    request.node._remote_requests = RemoteRequests(context)
    if ON_WINDOWS:
        # A script or websocket that fails to load surfaces only as a timeout
        errors = request.node._windows_socket_errors = []
        pattern = re.compile('|'.join(WINDOWS_SOCKET_ERRORS))

        def on_request_failed(req):
            if pattern.search(req.failure or ''):
                errors.append(f"{req.url}: {req.failure}")

        def on_console(msg):
            if pattern.search(msg.text):
                errors.append(msg.text)

        context.on("requestfailed", on_request_failed)
        context.on("console", on_console)
    yield context


@pytest.fixture
def cache_remote_requests(context, request):
    """
    Serves remote GET requests from a cache kept in the pytest cache
    directory, which CI restores between runs.

    Every test gets a fresh browser context, which otherwise downloads CDN
    resources such as the Pyodide runtime and esm.sh modules again, and an
    outage of one of these hosts would fail every test that loads from it.
    Requests are only answered while the test is in a Playwright call, so
    tests that block in time.sleep while the page loads must not use it.
    """
    remote_requests = request.node._remote_requests
    cache_dir = _remote_cache_dir(request.config)
    context.route(REMOTE_PATTERN, lambda route: _serve_cached(route, remote_requests, cache_dir))
    yield
    # A fetch still in flight would fail the next test's context
    context.unroute_all(behavior='ignoreErrors')


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        return (yield)
    except Exception as e:
        remote = getattr(item, '_remote_requests', None)
        if remote is not None and (report := remote.report()):
            # A note also reaches the CI annotations of failures that pass on rerun
            e.add_note(f"Remote requests:\n{report}")
        errors = getattr(item, '_windows_socket_errors', None)
        if errors and not re.search('|'.join(WINDOWS_SOCKET_ERRORS), str(e)):
            raise RuntimeError(f"The browser hit {errors[0]!r}, then: {e}") from e
        raise

PORT = [get_default_port()]

@pytest.fixture
def document():
    return Document()

@pytest.fixture
def server_document():
    doc = Document()
    session_context = unittest.mock.Mock()
    doc._session_context = lambda: session_context
    try:
        with set_curdoc(doc):
            yield doc
    finally:
        doc._session_context = None

@pytest.fixture
def bokeh_curdoc():
    old_doc = curdoc()
    doc = Document()
    session_context = unittest.mock.Mock()
    doc._session_context = lambda: session_context
    set_bkdoc(doc)
    try:
        yield doc
    finally:
        set_bkdoc(old_doc)

@pytest.fixture
def comm():
    return Comm()

@pytest.fixture
def stop_event():
    event = asyncio.Event()
    try:
        yield event
    finally:
        event.set()

@pytest.fixture
def asyncio_loop():
    try:
        previous = asyncio.get_event_loop()
    except Exception:
        previous = None
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        yield loop
    finally:
        # A server on this loop cannot be stopped once it is closed
        state.kill_all_servers()
        # Closing the loop leaves the threads of its default executor behind
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.stop()
        loop.close()
        asyncio.set_event_loop(previous)

@pytest.fixture
async def watch_files():
    tasks = []
    stop_event = asyncio.Event()
    def watch_files(*files):
        watch(*files)
        tasks.append(asyncio.create_task(async_file_watcher(stop_event)))
    try:
        yield watch_files
    finally:
        if tasks:
            try:
                stop_event.set()
                await tasks[0]
            except FileNotFoundError:
                # Watched files may be deleted before autoreloader
                # is shut down, therefore we catch the error on deletion.
                pass

@pytest.fixture
def port():
    return get_open_ports()[0]


@pytest.fixture
def dataframe():
    return pd.DataFrame({
        'int': [1, 2, 3],
        'float': [3.14, 6.28, 9.42],
        'str': ['A', 'B', 'C']
    }, index=[1, 2, 3], columns=['int', 'float', 'str'])


@pytest.fixture
def df_mixed():
    df = pd.DataFrame({
        'int': [1, 2, 3, 4],
        'float': [3.14, 6.28, 9.42, -2.45],
        'str': ['A', 'B', 'C', 'D'],
        'bool': [True, True, True, False],
        'date': [dt.date(2019, 1, 1), dt.date(2020, 1, 1), dt.date(2020, 1, 10), dt.date(2019, 1, 10)],
        'datetime': [dt.datetime(2019, 1, 1, 10), dt.datetime(2020, 1, 1, 12), dt.datetime(2020, 1, 10, 13), dt.datetime(2020, 1, 15, 13)]
    }, index=['idx0', 'idx1', 'idx2', 'idx3'])
    df["datetime"] = df["datetime"].astype("datetime64[ms]")
    return df


@pytest.fixture
def df_multiindex(df_mixed):
    df_mi = df_mixed.copy()
    df_mi.index = pd.MultiIndex.from_tuples([
        ('group0', 'subgroup0'),
        ('group0', 'subgroup1'),
        ('group1', 'subgroup0'),
        ('group1', 'subgroup1'),
    ], names=['groups', 'subgroups'])
    return df_mi


@pytest.fixture
def hv_bokeh():
    import holoviews as hv
    hv.renderer('bokeh')
    prev_backend = hv.Store.current_backend
    hv.Store.current_backend = 'bokeh'
    yield
    hv.Store.current_backend = prev_backend


@pytest.fixture
def get_display_handle():
    cleanup = []
    def display_handle(model):
        cleanup.append(model.ref['id'])
        handle = {}
        state._handles[model.ref['id']] = (handle, [])
        return handle
    yield display_handle
    for ref in cleanup:
        if ref in state._handles:
            del state._handles[ref]


@pytest.fixture
def hv_plotly():
    import holoviews as hv
    hv.renderer('plotly')
    prev_backend = hv.Store.current_backend
    hv.Store.current_backend = 'plotly'
    yield
    hv.Store.current_backend = prev_backend


@pytest.fixture
def hv_mpl():
    import holoviews as hv
    hv.renderer('matplotlib')
    prev_backend = hv.Store.current_backend
    hv.Store.current_backend = 'matplotlib'
    yield
    hv.Store.current_backend = prev_backend


@pytest.fixture
def tmpdir(request, tmpdir_factory):
    name = request.node.name
    name = re.sub(r"[\W]", "_", name)
    MAXVAL = 30
    if len(name) > MAXVAL:
        name = name[:MAXVAL]
    tmp_dir = tmpdir_factory.mktemp(name, numbered=True)
    yield tmp_dir
    shutil.rmtree(str(tmp_dir))

@pytest.fixture
def html_server_session(asyncio_loop):
    html = HTML('<h1>Title</h1>')
    server = serve(html, port=0, address='127.0.0.1', show=False, start=False)
    session = pull_session(
        session_id='Test',
        url=f"http://127.0.0.1:{server.port:d}/",
        io_loop=server.io_loop
    )
    yield html, server, session, server.port
    try:
        server.stop()
    except AssertionError:
        pass  # tests may already close this

@pytest.fixture()
def markdown_server_session():
    html = Markdown('#Title')
    server = serve(html, port=0, address='127.0.0.1', show=False, start=False)
    session = pull_session(
        session_id='Test',
        url=f"http://127.0.0.1:{server.port:d}/",
        io_loop=server.io_loop
    )
    yield html, server, session, server.port
    try:
        server.stop()
    except AssertionError:
        pass  # tests may already close this


@pytest.fixture
def multiple_apps_server_sessions(asyncio_loop, port):
    """Serve multiple apps and yield a factory to allow
    parameterizing the slugs and the titles."""
    servers = []
    def create_sessions(slugs, titles):
        app1_slug, app2_slug = slugs
        apps = {
            app1_slug: Markdown('First app'),
            app2_slug: Markdown('Second app')
        }
        server = serve(apps, port=port, title=titles, show=False, start=False)
        servers.append(server)
        session1 = pull_session(
            url=f"http://localhost:{server.port:d}/app1",
            io_loop=server.io_loop
        )
        session2 = pull_session(
            url=f"http://localhost:{server.port:d}/app2",
            io_loop=server.io_loop
        )
        return session1, session2
    yield create_sessions
    for server in servers:
        try:
            server.stop()
        except AssertionError:
            continue  # tests may already close this


@pytest.fixture
def with_curdoc():
    old_curdoc = state.curdoc
    state.curdoc = Document()
    try:
        yield
    finally:
        state.curdoc = old_curdoc


@contextmanager
def set_env_var(env_var, value):
    old_value = os.environ.get(env_var)
    os.environ[env_var] = value
    yield
    if old_value is None:
        del os.environ[env_var]
    else:
        os.environ[env_var] = old_value

@pytest.fixture(autouse=True)
def module_cleanup():
    """
    Cleanup Panel extensions after each test.
    """
    from bokeh.core.has_props import _default_resolver

    from panel.reactive import ReactiveMetaBase

    to_reset = list(panel_extension._imports.values())
    _default_resolver._known_models = {
        name: model for name, model in _default_resolver._known_models.items()
        if not any(model.__module__.startswith(tr) for tr in to_reset)
    }
    ReactiveMetaBase._loaded_extensions = set()

def _diagnose_hung_uvicorn():
    # TEMPORARY diagnostic for the Windows FastAPI teardown hang
    import io
    import traceback
    reports = []
    for server_id, (server, _, _) in list(state._servers.items()):
        thread = state._threads.get(server_id)
        if thread is None or not hasattr(server, 'should_exit') or not thread.is_alive():
            continue
        server.should_exit = True
        thread.join(30)
        if not thread.is_alive():
            continue
        loop = thread.asyncio_loop

        async def collect(server=server):
            out = io.StringIO()
            ss = server.server_state
            out.write(f'connections={len(ss.connections)} tasks={len(ss.tasks)} force_exit={server.force_exit}\n')
            for conn in list(ss.connections):
                transport = getattr(conn, 'transport', None)
                out.write(f'  conn {conn!r} transport={transport!r} closing={transport.is_closing() if transport else None}\n')
                for attr in ('handshake_completed_event', 'closed_event', 'close_sent', 'cycle'):
                    if hasattr(conn, attr):
                        out.write(f'    {attr}={getattr(conn, attr)!r}\n')
            for srv in getattr(server, 'servers', []):
                out.write(f'  asyncio server active={getattr(srv, "_active_count", "?")} waiters={getattr(srv, "_waiters", "?")!r} serving={srv.is_serving()}\n')
            for task in asyncio.all_tasks():
                if task is asyncio.current_task():
                    continue
                out.write(f'--- {task!r}\n')
                coro = task.get_coro()
                while coro is not None:
                    frame = getattr(coro, 'cr_frame', None) or getattr(coro, 'gi_frame', None) or getattr(coro, 'ag_frame', None)
                    if frame is not None:
                        out.write(f'    {frame.f_code.co_filename}:{frame.f_lineno} in {frame.f_code.co_name}\n')
                    else:
                        out.write(f'    {coro!r}\n')
                    coro = getattr(coro, 'cr_await', None) or getattr(coro, 'gi_yieldfrom', None) or getattr(coro, 'ag_await', None)
            return out.getvalue()

        try:
            text = asyncio.run_coroutine_threadsafe(collect(), loop).result(10)
        except Exception:
            text = traceback.format_exc()
        server.force_exit = True
        thread.join(10)
        if thread.is_alive():
            state._threads.pop(server_id, None)
        reports.append(f'uvicorn server thread did not stop within 30s (stopped after force_exit: {not thread.is_alive()})\n{text}')
    return '\n'.join(reports)

@pytest.fixture(autouse=True)
def server_cleanup():
    """
    Clean up server state after each test.
    """
    try:
        yield
    finally:
        _PATCHED_CURDOCS.set(())
        _STATE.document = Document()
        hung = _diagnose_hung_uvicorn()
        state.reset()
        _watched_files.clear()
        _modules.clear()
        _local_modules.clear()
        if hung:
            pytest.fail(hung, pytrace=False)

@pytest.fixture
def panel_ui():
    """
    panel.ui with the classic suite shielded from its import side effects.
    Tests wanting the Material design have to select it explicitly.
    """
    return import_panel_ui()

@pytest.fixture(autouse=True)
def classic_isolation():
    """
    Fails a test that imports panel.ui without the panel_ui fixture, since the
    patches would silently switch every later test on the worker to Material.
    """
    yield
    if 'panel_material_ui' not in sys.modules:
        return
    patched = restore_classic_globals()
    design = global_design()
    leaked = getattr(design, '__module__', '').startswith(('panel_material_ui', 'panel.ui'))
    if leaked:
        set_global_design(None)
    if patched or leaked:
        pytest.fail(
            'Test imported panel.ui without the panel_ui fixture, leaking '
            f'{patched + ["config.design"] * leaked} into the classic suite.'
        )

@pytest.fixture(autouse=True)
def no_jupyter_endpoint(monkeypatch):
    # A test run from a Jupyter terminal inherits the server's endpoint flag.
    monkeypatch.delenv(JUPYTER_ENDPOINT_ENV, raising=False)

@pytest.fixture
def jupyter_endpoint(monkeypatch):
    monkeypatch.setenv(JUPYTER_ENDPOINT_ENV, '1')

@pytest.fixture(autouse=True)
def cache_cleanup():
    state.clear_caches()
    Design._resolve_modifiers_cached.cache_clear()
    Design._cache.clear()
    # Their keys cover the global state a request depends on but not what
    # tests monkeypatch, e.g. the list of classes with resources.
    _SPEC_CACHE.clear()
    _DECLARED_CACHE.clear()
    _BUNDLE_CACHE.clear()

@pytest.fixture
def autoreload():
    config.autoreload = True
    def watch(files):
        if isinstance(files, (str, os.PathLike)):
            files = [files]
        _watched_files.update({str(f) for f in files})
    try:
        yield watch
    finally:
        config.autoreload = False

@pytest.fixture
def py_file():
    tf = tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False)
    try:
        yield tf
    finally:
        tf.close()
        os.unlink(tf.name)

@pytest.fixture
def js_file():
    tf = tempfile.NamedTemporaryFile(mode='w', suffix='.js', delete=False)
    try:
        yield tf
    finally:
        tf.close()
        os.unlink(tf.name)

@pytest.fixture
def py_files():
    tf = tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False)
    tf2 = tempfile.NamedTemporaryFile(mode='w', suffix='.py', dir=os.path.split(tf.name)[0], delete=False)
    try:
        yield tf, tf2
    finally:
        tf.close()
        tf2.close()
        os.unlink(tf.name)
        os.unlink(tf2.name)

@pytest.fixture
def html_file():
    tf = tempfile.NamedTemporaryFile(mode='w', suffix='.html')
    try:
        yield tf
    finally:
        tf.close()

@pytest.fixture
def threads():
    config.nthreads = 4
    try:
        yield 4
    finally:
        # A server still stopping needs the thread pool to discard its sessions
        state.kill_all_servers()
        config.nthreads = None

@pytest.fixture
def reuse_sessions():
    config.reuse_sessions = True
    try:
        yield
    finally:
        config.reuse_sessions = False
        config.session_key_func = None
        state._sessions.clear()
        state._session_key_funcs.clear()

@pytest.fixture
def nothreads():
    yield

@pytest.fixture
def change_test_dir(request):
    os.chdir(request.fspath.dirname)
    yield
    os.chdir(request.config.invocation_dir)

@pytest.fixture
def exception_handler_accumulator():
    exceptions = []

    def eh(exception):
        exceptions.append(exception)

    old_eh = config.exception_handler
    config.exception_handler = eh
    try:
        yield exceptions
    finally:
        config.exception_handler = old_eh


@pytest.fixture
def df_strings():
    descr = [
        'Under the Weather',
        'Top Drawer',
        'Happy as a Clam',
        'Cut To The Chase',
        'Knock Your Socks Off',
        'A Cold Day in Hell',
        'All Greek To Me',
        'A Cut Above',
        'Cut The Mustard',
        'Up In Arms',
        'Playing For Keeps',
        'Fit as a Fiddle',
    ]

    code = [f'{i:02d}' for i in range(len(descr))]

    return pd.DataFrame(dict(code=code, descr=descr))


@pytest.fixture
def reverse_proxy():
    if not check_cli_tool("caddy"):
        pytest.skip(reason="caddy is not installed")
    with reverse_proxy_ctx() as (port, proxy):
        yield port, proxy

@pytest.fixture
def panel_test_cdn():
    EXTENSION_CDN[TEST_DIR] = 'https://panel-test.holoviz.org'
    try:
        yield TEST_DIR
    except Exception:
        del EXTENSION_CDN[TEST_DIR]


@pytest.fixture(params=["tornado", "fastapi"])
def server_implementation(request):
    if request.param == "fastapi":
        pytest.importorskip("fastapi", reason='fastapi is not installed')
        pytest.importorskip("uvicorn", reason='uvicorn is not installed')
    old = serve_and_wait.server_implementation
    serve_and_wait.server_implementation = request.param
    try:
        yield request.param
    finally:
        serve_and_wait.server_implementation = old
