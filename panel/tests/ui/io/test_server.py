import errno
import re
import socket
import threading
import time

from contextlib import contextmanager, suppress
from urllib.parse import quote

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect
from tornado.ioloop import IOLoop

from panel import config, state
from panel.layout import Column
from panel.pane import Markdown
from panel.template import BootstrapTemplate
from panel.tests.conftest import PROACTOR_SHUTDOWN_BUG
from panel.tests.util import (
    NBSR, run_panel_serve, serve_and_wait, serve_component, unix_only,
    wait_until,
)
from panel.widgets import Button, IntSlider

pytestmark = pytest.mark.ui


@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_redirect(page, prefix):
    serve_component(page, '### App', prefix=prefix, suffix=prefix)

    expect(page.locator("h3")).to_have_text('App')

@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_redirect_via_proxy(page, prefix, reverse_proxy):
    port, proxy = reverse_proxy
    serve_component(page, '### App', prefix=prefix, suffix=f"/proxy{prefix or '/'}", port=port, proxy=proxy)

    expect(page.locator("h3")).to_have_text('App')

@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_page_links(page, prefix):
    serve_component(page, {'app1': '### App1', 'app2': '### App2'}, prefix=prefix, suffix=prefix, wait=False)

    card = page.locator('.pn-card-link').nth(0)
    expect(card).to_be_attached()
    card.click()

    expect(page.locator("h3")).to_have_text('App1')

@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_page_links_via_proxy(page, prefix, reverse_proxy):
    port, proxy = reverse_proxy
    serve_component(page, {'app1': '### App1', 'app2': '### App2'}, prefix=prefix, suffix=f"/proxy{prefix or '/'}", port=port, proxy=proxy, wait=False)

    card = page.locator('.pn-card-link').nth(0)
    expect(card).to_be_attached()
    card.click()

    expect(page.locator("h3")).to_have_text('App1')


def test_server_reuse_sessions(page, reuse_sessions):
    def app(counts=[0]):
        content = f'### Count {counts[0]}'
        counts[0] += 1
        return content

    _, port = serve_component(page, app)

    expect(page.locator(".markdown h3")).to_have_text('Count 0')

    page.goto(f"http://localhost:{port}")

    expect(page.locator(".markdown h3")).to_have_text('Count 1')


def test_server_reuse_sessions_with_session_key_func(page, reuse_sessions):
    config.session_key_func = lambda r: (r.path, r.arguments.get('arg', [''])[0])
    def app(counts=[0]):
        title = state.session_args.get('arg', [b''])[0].decode('utf-8')
        content = f"### Count {counts[0]}"
        tmpl = BootstrapTemplate(title=title)
        tmpl.main.append(content)
        counts[0] += 1
        return tmpl

    _, port = serve_component(page, app, suffix='/?arg=foo')

    expect(page).to_have_title('foo')
    expect(page.locator(".markdown h3")).to_have_text('Count 0')

    page.goto(f"http://localhost:{port}/?arg=bar")

    expect(page).to_have_title('bar')
    expect(page.locator(".markdown h3")).to_have_text('Count 1')


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_fastapi_server(page, server_implementation):
    slider = IntSlider(label="Slider", start=0, end=10, value=3)
    serve_component(page, slider)
    expect(page.locator(".noUi-target")).to_be_visible()


@pytest.mark.skipif(not PROACTOR_SHUTDOWN_BUG, reason='Only affected Windows Proactor loops')
@pytest.mark.parametrize('server_implementation', ['fastapi'], indirect=True)
@pytest.mark.parametrize('error', [errno.ECONNRESET, errno.ENOTCONN])
def test_proactor_server_shutdown_closes_disconnected_socket(server_implementation, monkeypatch, error):
    """A failed shutdown must not leave the socket attached to the server (CPython #163645)."""
    port = serve_and_wait(Markdown('# Title'), server_id='proactor')
    server = state._servers['proactor'][0]
    connections = server.server_state.connections
    wait_until(lambda: not connections)
    with socket.create_connection(('127.0.0.1', port)):
        wait_until(lambda: len(connections) == 1)
        transport = next(iter(connections)).transport
        sock = transport._sock
        shutdown = socket.socket.shutdown
        attempts = []

        def disconnect(self, how):
            if self is sock:
                attempts.append(how)
                raise OSError(error, 'peer disconnected')
            return shutdown(self, how)

        monkeypatch.setattr(socket.socket, 'shutdown', disconnect)
        state._threads['proactor'].stop()
        assert attempts == [socket.SHUT_RDWR]
        assert sock.fileno() == -1
        assert transport._server is None


def test_server_dynamic_layout_with_bokeh_model_mutation(page):
    """
    Regression test for models being referenced before they are defined.

    Bokeh dispatches the events it collects at the end of a locked
    callback, so appending a new component to a layout and then mutating
    one of its Bokeh models in the same callback must not reorder the
    two patches, otherwise the client is asked to apply a change to a
    model it has never been sent.
    """
    from bokeh.models import ColumnDataSource
    from bokeh.plotting import figure

    def app():
        col = Column()
        button = Button(label='Add')

        def add(event, counter=[0]):
            counter[0] += 1
            source = ColumnDataSource(data={'x': [0, 1], 'y': [0, 1]})
            fig = figure(width=200, height=200, title=f'fig {counter[0]}')
            fig.line('x', 'y', source=source)
            col.append(Column(f'### Item {counter[0]}', fig))
            fig.title.text = f'fig {counter[0]} updated'
            source.data = {'x': [0, 1, 2], 'y': [2, 1, 0]}

        button.on_click(add)
        return Column(button, col)

    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))

    serve_component(page, app)

    for i in range(1, 6):
        page.click('button:has-text("Add")')
        expect(page.locator('.markdown h3')).to_have_count(i)
        expect(page.locator('.bk-Canvas')).to_have_count(i)

    assert not errors


# Loading this many pages at once starves the tests on the other workers.
@pytest.mark.xdist_group('many_pages')
@pytest.mark.parametrize('threaded', [False, True])
def test_server_session_owned_loops(context, threaded, request):
    builds = {}

    def app():
        doc = state.curdoc
        session = doc.session_context
        owner = session.server_context.application_context.io_loop
        builds[session.id] = owner
        button = Button(label='Click')

        async def clicked(event):
            if state.curdoc is doc and IOLoop.current() is owner:
                button.label = 'Same loop'

        button.on_click(clicked)
        return button

    if threaded:
        request.getfixturevalue('threads')
    assert (state._thread_pool is not None) is threaded
    port = serve_and_wait(app, num_loops=4)
    pages = [context.new_page() for _ in range(8)]
    try:
        for page in pages:
            # Start every navigation before waiting for any page to render.
            page.evaluate('url => location.assign(url)', f'http://localhost:{port}/')
        for page in pages:
            page.get_by_role('button', name='Click').click()
        for page in pages:
            expect(page.get_by_role('button', name='Same loop')).to_be_visible(timeout=15000)
        assert len(builds) == 8
        assert len(set(builds.values())) == 4
    finally:
        for page in pages:
            page.close()


@pytest.mark.parametrize('autoreload', [False, True])
def test_server_function_app_error_renders_as_text(page, autoreload):
    payload = '<img src=x onerror="document.title=\'XSS\'">'

    def app():
        key = state.session_args.get('item', [b''])[0].decode()
        return Markdown({}[key])

    with config.set(autoreload=autoreload):
        serve_component(page, app, suffix=f'/?item={quote(payload)}')

    alert = page.locator('.alert-danger pre')
    if autoreload:
        expect(alert).to_contain_text(f'KeyError: {payload!r}')
    else:
        expect(alert).to_have_text('An error occurred while loading the application.')
    expect(page.locator('.alert-danger img')).to_have_count(0)
    assert page.title() != 'XSS'


@pytest.mark.parametrize('path', ['/asset/abc/', '/components', '/components/'])
def test_server_subpath_app_renders_and_connects(page, path):
    clicks = []

    def app():
        button = Button(label='Click')
        button.on_click(lambda e: clicks.append(e))
        return Column(Markdown(f'Page {state.route_params.get("subpath")}'), button)

    error_responses = []
    page.on('response', lambda r: error_responses.append(r.url) if r.status >= 400 else None)
    serve_component(page, {'/': app}, suffix=path, subpaths=True)

    expect(page.locator('.markdown')).to_have_text(f'Page {path.lstrip("/")}')
    page.locator('.bk-btn').click()
    wait_until(lambda: len(clicks) == 1, page)
    assert error_responses == []


@contextmanager
def _prefix_stripping_proxy(prefix: str):
    """Minimal HTTP/WebSocket proxy that strips ``prefix`` and records Cookie headers on ``/app``."""
    server = socket.create_server(('127.0.0.1', 0))
    server.settimeout(0.2)
    proxy_port = server.getsockname()[1]
    stop = threading.Event()
    lock = threading.Lock()
    upstream_port: list[int] = []
    app_cookies: list[str] = []
    active: list[socket.socket] = []

    def relay(src: socket.socket, dst: socket.socket):
        try:
            while chunk := src.recv(65536):
                dst.sendall(chunk)
        except OSError:
            pass
        finally:
            with suppress(OSError):
                dst.shutdown(socket.SHUT_WR)

    def handle(client: socket.socket):
        upstream = None
        try:
            client.settimeout(5.0)
            data = bytearray()
            while b'\r\n\r\n' not in data:
                chunk = client.recv(65536)
                if not chunk:
                    return
                data.extend(chunk)
            head_end = data.index(b'\r\n\r\n')
            lines = data[:head_end].decode('latin-1').split('\r\n')
            rest = bytes(data[head_end + 4:])
            method, target, version = lines[0].split(' ', 2)
            if target == prefix or target.startswith((f'{prefix}/', f'{prefix}?')):
                target = target[len(prefix):] or '/'
            is_ws = any(
                line.partition(':')[0].strip().lower() == 'upgrade'
                and line.partition(':')[2].strip().lower() == 'websocket'
                for line in lines[1:]
                if ':' in line
            )
            cookie_val = ''
            out_headers = []
            for line in lines[1:]:
                name, sep, value = line.partition(':')
                if not sep:
                    continue
                lower = name.strip().lower()
                if lower == 'cookie':
                    cookie_val = value.strip()
                if not is_ws and lower == 'connection':
                    continue
                out_headers.append(line)
            if target == '/app':
                with lock:
                    app_cookies.append(cookie_val)
            if not is_ws:
                out_headers.append('Connection: close')
            upstream = socket.create_connection(('127.0.0.1', upstream_port[0]), timeout=5.0)
            with lock:
                active.append(upstream)
            client.settimeout(None)
            upstream.settimeout(None)
            rewritten = '\r\n'.join([f'{method} {target} {version}', *out_headers]).encode('latin-1') + b'\r\n\r\n' + rest
            upstream.sendall(rewritten)
            t = threading.Thread(target=relay, args=(client, upstream), daemon=True)
            t.start()
            relay(upstream, client)
            t.join(timeout=2.0)
        except OSError:
            pass
        finally:
            for sock in (client, upstream):
                if sock is not None:
                    with suppress(OSError):
                        sock.close()

    def accept_loop():
        while not stop.is_set():
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with lock:
                active.append(client)
            threading.Thread(target=handle, args=(client,), daemon=True).start()

    thread = threading.Thread(target=accept_loop, daemon=True)
    thread.start()
    try:
        yield proxy_port, upstream_port.append, app_cookies
    finally:
        stop.set()
        with suppress(OSError):
            server.close()
        with lock:
            sockets = list(active)
        for sock in sockets:
            with suppress(OSError):
                sock.close()
        thread.join(timeout=2.0)


@unix_only
@pytest.mark.parametrize(
    ('root_path', 'encoded_prefix'),
    [
        ('/team{1}', '/team%7B1%7D'),
        ('/team%7B1%7D', '/team%7B1%7D'),
        ('/team^1', '/team%5E1'),
        ('/team|1', '/team%7C1'),
        ('/team%7C1', '/team%7C1'),
    ],
    ids=['raw-braces', 'encoded-braces', 'raw-caret', 'raw-pipe', 'encoded-pipe'],
)
def test_sticky_cookie_browser_reload_with_encoded_root_path(page, tmp_path, root_path, encoded_prefix):
    """Browser sends the sticky worker cookie on reload when --root-path contains browser-escaped chars."""
    app_file = tmp_path / 'app.py'
    app_file.write_text(
        "import os\nimport panel as pn\npn.pane.Markdown(f'PID {os.getpid()}').servable()\n"
    )

    with _prefix_stripping_proxy(encoded_prefix) as (proxy_port, set_upstream, app_cookies):
        with run_panel_serve(
            [
                '--address', '127.0.0.1',
                '--port', '0',
                '--num-procs', '2',
                '--root-path', root_path,
                '--allow-websocket-origin', f'127.0.0.1:{proxy_port}',
                app_file,
            ],
            cwd=tmp_path,
        ) as proc:
            reader = NBSR(proc.stdout)
            lines: list[str] = []
            pid_re = re.compile(r'Starting Bokeh server with process id: (\d+)')
            port_re = re.compile(r'Bokeh app running at: http://127[.]0[.]0[.]1:(\d+)/')
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                while (line := reader.readline(0.2)) is not None:
                    lines.append(line.decode('utf-8'))
                ports = [int(m.group(1)) for l in lines if (m := port_re.search(l))]
                if len([m for l in lines if (m := pid_re.search(l))]) >= 2 and ports:
                    set_upstream(ports[0])
                    break
            else:
                pytest.fail('Sticky server did not start:\n' + ''.join(lines))

            page.goto(f'http://127.0.0.1:{proxy_port}{root_path}/app')
            md = page.locator('.markdown p')
            expect(md).to_have_text(re.compile(r'^PID \d+$'))
            initial_pid = (md.text_content() or '').strip()

            cookies = [c for c in page.context.cookies() if c['name'] == 'panel_worker']
            assert len(cookies) == 1
            worker_id = cookies[0]['value']

            for _ in range(2):
                page.reload()
                expect(md).to_have_text(initial_pid)

            assert len(app_cookies) >= 3
            assert f'panel_worker={worker_id}' in app_cookies[-2]
            assert f'panel_worker={worker_id}' in app_cookies[-1]
            assert cookies[0]['path'] == encoded_prefix
