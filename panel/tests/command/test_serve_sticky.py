import asyncio
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

from http.client import HTTPResponse
from unittest.mock import Mock

import pytest
import requests

from bokeh.client import pull_session, show_session
from bokeh.util.token import get_session_id
from tornado.httpclient import HTTPRequest
from tornado.websocket import websocket_connect

from panel.tests.util import (
    NBSR, run_panel_serve, terminate_panel_serve, unix_only,
)

pytestmark = unix_only

APP = """
import os
import panel as pn

print(f"SESSION {pn.state.curdoc.session_context.id} PID {os.getpid()}", flush=True)
pn.pane.Markdown('Hello').servable()
"""

PID_PATTERN = re.compile(r'Starting Bokeh server with process id: (\d+)')
PORT_PATTERN = re.compile(r'Bokeh app running at: http://127[.]0[.]0[.]1:(\d+)/')
SESSION_PATTERN = re.compile(r'SESSION (\S+) PID (\d+)')
TOKEN_PATTERN = re.compile(r'"token":\s*"([^"]+)"')


class Output:

    def __init__(self, stdout):
        self._nbsr = NBSR(stdout)
        self.lines: list[str] = []

    def read(self, timeout=0.2):
        while (line := self._nbsr.readline(timeout)) is not None:
            self.lines.append(line.decode('utf-8'))

    def wait_for(self, pattern, count=1, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = [m.groups() for line in self.lines if (m := pattern.search(line))]
            if len(found) >= count:
                return found
            self.read(0.2)
        pytest.fail(f'{pattern.pattern!r} not found in output:\n' + ''.join(self.lines))

    def sessions(self):
        self.read()
        created: dict[str, list[int]] = {}
        for line in self.lines:
            if m := SESSION_PATTERN.search(line):
                created.setdefault(m.group(1), []).append(int(m.group(2)))
        return created


@pytest.fixture
def sticky_server(tmp_path):
    py = tmp_path / 'app.py'
    py.write_text(APP)

    def serve(*args):
        # A second bind for IPv6 can race another server using the same ephemeral port.
        return run_panel_serve(['--address', '127.0.0.1', '--port', '0', py, '--num-procs', 2, *args], cwd=tmp_path)
    return serve


def start(p):
    output = Output(p.stdout)
    pids = [int(pid) for pid, in output.wait_for(PID_PATTERN, 2)]
    port = int(output.wait_for(PORT_PATTERN)[0][0])
    return output, port, pids


def get_page(port, cookies=None):
    r = requests.get(f'http://127.0.0.1:{port}/app', cookies=cookies, timeout=10)
    assert r.status_code == 200
    token = TOKEN_PATTERN.search(r.text).group(1)
    return r, token


async def open_ws(port, token, cookies=None):
    headers = {}
    if cookies:
        headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in cookies.items())
    request = HTTPRequest(f'ws://127.0.0.1:{port}/app/ws', headers=headers)
    ws = await websocket_connect(request, subprotocols=['bokeh', token])
    # Bokeh acknowledges the connection once the session exists.
    assert '"ACK"' in await ws.read_message()
    return ws


def connect(port, token, cookies=None, reconnect=False):
    async def run():
        ws = await open_ws(port, token, cookies)
        ws.close()
        if reconnect:
            ws = await open_ws(port, token, cookies)
            ws.close()
    asyncio.run(run())


@pytest.mark.parametrize('send_cookie', [True, False], ids=['cookie', 'session-id'])
def test_sticky_page_and_websocket_reach_one_worker(sticky_server, send_cookie):
    with sticky_server() as p:
        output, port, _ = start(p)
        for _ in range(4):
            r, token = get_page(port)
            cookies = dict(r.cookies) if send_cookie else None
            connect(port, token, cookies, reconnect=True)
            session_id = get_session_id(token)
            assert len(output.sessions()[session_id]) == 1


def test_sticky_show_pulled_session_without_cookie(sticky_server):
    with sticky_server() as p:
        output, port, _ = start(p)
        with pull_session(url=f'http://127.0.0.1:{port}/app') as session:
            browser = Mock()
            show_session(session=session, controller=browser)
            response = requests.get(browser.open.call_args.args[0], timeout=10)
            assert response.status_code == 200
            assert len(output.sessions()[session.id]) == 1


def test_sticky_cookie_keeps_client_on_one_worker(sticky_server):
    with sticky_server() as p:
        output, port, pids = start(p)
        r, token = get_page(port)
        assert 'Set-Cookie' in r.headers
        cookies = {'panel_worker': r.cookies['panel_worker']}
        pid = output.sessions()[get_session_id(token)][0]
        for _ in range(4):
            r, token = get_page(port, cookies)
            assert 'Set-Cookie' not in r.headers
            assert output.sessions()[get_session_id(token)] == [pid]


def test_sticky_clients_without_cookie_spread_over_workers(sticky_server):
    with sticky_server() as p:
        output, port, pids = start(p)
        workers, served = set(), set()
        for _ in range(4):
            r, token = get_page(port)
            workers.add(r.cookies['panel_worker'])
            served.update(output.sessions()[get_session_id(token)])
        assert workers == {'0', '1'}
        assert served == set(pids)


def test_sticky_waits_for_a_slow_request_head(sticky_server):
    with sticky_server() as p:
        output, port, _ = start(p)
        with socket.create_connection(('127.0.0.1', port), timeout=10) as slow:
            slow.sendall(b'GET /app HTTP/1.1\r\nHost: 127.0.0.1\r\n')
            page, token = get_page(port)
            worker = page.cookies['panel_worker']
            slow.sendall(f'Cookie: panel_worker={worker}\r\n\r\n'.encode())
            with HTTPResponse(slow) as response:
                response.begin()
                assert response.status == 200
                assert 'panel_worker=' not in response.getheader('Set-Cookie', '')
                slow_token = TOKEN_PATTERN.search(response.read().decode()).group(1)
        sessions = output.sessions()
        assert sessions[get_session_id(slow_token)] == sessions[get_session_id(token)]


def test_sticky_waits_for_slow_setup(sticky_server, tmp_path):
    setup = tmp_path / 'setup.py'
    setup.write_text('import time\nprint("Starting setup", flush=True)\ntime.sleep(12)\n')
    with sticky_server('--setup', setup) as p:
        output, port, _ = start(p)
        output.wait_for(re.compile('Starting setup'), 2)
        response = requests.get(
            f'http://127.0.0.1:{port}/app', cookies={'panel_worker': '0'}, timeout=30
        )
        assert response.status_code == 200


def test_sticky_shutdown_reaps_stopped_worker(sticky_server):
    with sticky_server() as p:
        _, _, pids = start(p)
        os.kill(pids[0], signal.SIGSTOP)
        try:
            p.terminate()
            assert p.wait(timeout=10) == 0
            for pid in pids:
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
        finally:
            if p.poll() is None:
                os.kill(pids[0], signal.SIGCONT)


def test_sticky_invalid_config_does_not_restart(sticky_server):
    with sticky_server('--keep-alive', '-1') as p:
        output = bytearray()
        with p.stdout:
            for line in p.stdout:
                assert b'restarting' not in line
                output.extend(line)
        assert p.wait(timeout=10) != 0
        assert b'keep_alive_milliseconds must be >= 0' in output


def test_sticky_restarts_a_crashed_worker(sticky_server):
    with sticky_server() as p:
        output, port, pids = start(p)
        _, token = get_page(port, {'panel_worker': '0'})
        crashed = output.sessions()[get_session_id(token)][0]
        os.kill(crashed, signal.SIGKILL)
        restarted = {int(pid) for pid, in output.wait_for(PID_PATTERN, 3)} - set(pids)
        assert len(restarted) == 1
        _, token = get_page(port, {'panel_worker': '0'})
        assert output.sessions()[get_session_id(token)] == list(restarted)


def test_shared_mode_sets_no_worker_cookie(sticky_server):
    with sticky_server('--num-procs-mode', 'shared') as p:
        _, port, _ = start(p)
        r, _ = get_page(port)
        assert 'panel_worker' not in r.headers.get('Set-Cookie', '')


def test_sticky_cookie_is_scoped_to_prefix(sticky_server):
    with sticky_server('--prefix', 'sub') as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/sub/'))[0][0])
        r = requests.get(f'http://127.0.0.1:{port}/sub/app', timeout=10)
        assert r.status_code == 200
        assert 'Path=/sub;' in r.headers['Set-Cookie']
        assert 'Secure' not in r.headers['Set-Cookie']


def test_sticky_cookie_respects_root_path(sticky_server):
    """Worker cookie path combines explicit --root-path with --prefix and wins over forwarded headers."""
    with sticky_server('--prefix', '/app', '--root-path', '/proxy', '--use-xheaders') as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/app/'))[0][0])
        r = requests.get(
            f'http://127.0.0.1:{port}/app/app',
            headers={'X-Forwarded-Prefix': '/other'},
            timeout=10,
        )
        assert r.status_code == 200
        assert 'Path=/proxy/app;' in r.headers['Set-Cookie']
        assert 'Secure' not in r.headers['Set-Cookie']


def test_sticky_cookie_respects_forwarded_headers_with_xheaders(sticky_server):
    """Worker cookie uses X-Forwarded-Prefix and sets Secure for X-Forwarded-Proto=https when --use-xheaders is enabled."""
    with sticky_server('--prefix', '/app', '--use-xheaders') as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/app/'))[0][0])
        r = requests.get(
            f'http://127.0.0.1:{port}/app/app',
            headers={'X-Forwarded-Prefix': '/proxy', 'X-Forwarded-Proto': 'https'},
            timeout=10,
        )
        assert r.status_code == 200
        assert 'Path=/proxy/app;' in r.headers['Set-Cookie']
        assert 'Secure' in r.headers['Set-Cookie']


def test_sticky_cookie_ignores_forwarded_headers_without_xheaders(sticky_server):
    """Worker cookie ignores spoofed X-Forwarded-* headers when --use-xheaders is not enabled."""
    with sticky_server('--prefix', '/app') as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/app/'))[0][0])
        r = requests.get(
            f'http://127.0.0.1:{port}/app/app',
            headers={'X-Forwarded-Prefix': '/proxy', 'X-Forwarded-Proto': 'https'},
            timeout=10,
        )
        assert r.status_code == 200
        assert 'Path=/app;' in r.headers['Set-Cookie']
        assert 'Secure' not in r.headers['Set-Cookie']


@pytest.mark.parametrize(
    ('root_path', 'expected_path'),
    [
        ('/東京', '/%E6%9D%B1%E4%BA%AC/app'),
        ('/team{1}', '/team%7B1%7D/app'),
        ('/team%7B1%7D', '/team%7B1%7D/app'),
        ('/team^1', '/team%5E1/app'),
    ],
    ids=['non-ascii', 'raw-braces', 'encoded-braces', 'raw-caret'],
)
def test_sticky_cookie_encodes_root_path(sticky_server, root_path, expected_path):
    """Worker cookie percent-encodes browser-escaped root-path characters while keeping existing escapes."""
    with sticky_server('--prefix', '/app', '--root-path', root_path) as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/app/'))[0][0])
        r = requests.get(f'http://127.0.0.1:{port}/app/app', timeout=10)
        assert r.status_code == 200
        assert f'Path={expected_path};' in r.headers['Set-Cookie']
        assert next(iter(r.cookies)).path == expected_path


def test_sticky_cookie_semicolon_forwarded_prefix(sticky_server):
    """Unrepresentable ';' in X-Forwarded-Prefix skips Set-Cookie, while encoded '%3B' is preserved."""
    with sticky_server('--prefix', '/app', '--use-xheaders') as p:
        output = Output(p.stdout)
        output.wait_for(PID_PATTERN, 2)
        port = int(output.wait_for(re.compile(r'running at: http://127[.]0[.]0[.]1:(\d+)/app/'))[0][0])
        r_raw = requests.get(
            f'http://127.0.0.1:{port}/app/app',
            headers={'X-Forwarded-Prefix': '/proxy;v=1'},
            timeout=10,
        )
        assert r_raw.status_code == 200
        assert 'Set-Cookie' not in r_raw.headers

        r_encoded = requests.get(
            f'http://127.0.0.1:{port}/app/app',
            headers={'X-Forwarded-Prefix': '/proxy%3Bv=1'},
            timeout=10,
        )
        assert r_encoded.status_code == 200
        assert 'Path=/proxy%3Bv=1/app;' in r_encoded.headers['Set-Cookie']
        assert next(iter(r_encoded.cookies)).path == '/proxy%3Bv=1/app'


TLS_SCRIPT = """
import ssl
import sys

import panel as pn

context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
context.load_cert_chain(sys.argv[1], sys.argv[2])
pn.serve(
    {'app': lambda: pn.pane.Markdown('Hello')}, port=int(sys.argv[3]),
    num_procs=2, http_server_kwargs={'ssl_options': context}, show=False,
)
"""


@pytest.mark.skipif(shutil.which('openssl') is None, reason='requires openssl')
def test_programmatic_tls_falls_back_to_shared_mode(tmp_path):
    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run([
        'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
        '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost',
        '-keyout', str(key), '-out', str(cert),
    ], check=True, capture_output=True)
    script = tmp_path / 'serve_tls.py'
    script.write_text(TLS_SCRIPT)
    with socket.socket() as s:
        s.bind(('localhost', 0))
        port = s.getsockname()[1]
    p = subprocess.Popen(
        [sys.executable, str(script), str(cert), str(key), str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
    )
    try:
        output = Output(p.stdout)
        output.wait_for(re.compile(r'Sticky --num-procs routing is disabled .* TLS'))
        deadline = time.monotonic() + 30
        while True:
            try:
                requests.get(f'https://localhost:{port}/app', verify=str(cert), timeout=10)
                break
            except requests.ConnectionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        for _ in range(4):
            r = requests.get(f'https://localhost:{port}/app', verify=str(cert), timeout=10)
            assert r.status_code == 200
            assert 'panel_worker' not in r.headers.get('Set-Cookie', '')
    finally:
        terminate_panel_serve(p)
    with pytest.raises(requests.ConnectionError):
        requests.get(f'https://localhost:{port}/app', verify=str(cert), timeout=5)
