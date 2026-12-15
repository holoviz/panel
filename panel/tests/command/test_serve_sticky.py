import asyncio
import os
import re
import signal
import socket
import time

import pytest
import requests

from bokeh.util.token import get_session_id
from tornado.httpclient import HTTPRequest
from tornado.websocket import websocket_connect

from panel.tests.util import NBSR, run_panel_serve, unix_only

pytestmark = unix_only

APP = """
import os
import panel as pn

print(f"SESSION {pn.state.curdoc.session_context.id} PID {os.getpid()}", flush=True)
pn.pane.Markdown('Hello').servable()
"""

PID_PATTERN = re.compile(r'Starting Bokeh server with process id: (\d+)')
PORT_PATTERN = re.compile(r'Bokeh app running at: http://localhost:(\d+)/')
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
        return run_panel_serve(['--port', '0', py, '--num-procs', 2, *args], cwd=tmp_path)
    return serve


def start(p):
    output = Output(p.stdout)
    pids = [int(pid) for pid, in output.wait_for(PID_PATTERN, 2)]
    port = int(output.wait_for(PORT_PATTERN)[0][0])
    return output, port, pids


def get_page(port, cookies=None):
    r = requests.get(f'http://localhost:{port}/app', cookies=cookies, timeout=10)
    assert r.status_code == 200
    token = TOKEN_PATTERN.search(r.text).group(1)
    return r, token


async def open_ws(port, token, cookies=None):
    headers = {}
    if cookies:
        headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in cookies.items())
    request = HTTPRequest(f'ws://localhost:{port}/app/ws', headers=headers)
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
        _, port, _ = start(p)
        slow = socket.create_connection(('localhost', port))
        slow.sendall(b'GET /app HTTP/1.1\r\nHost: localhost\r\n')
        get_page(port)
        time.sleep(0.3)
        slow.sendall(b'Cookie: panel_worker=1\r\n\r\n')
        slow.settimeout(10)
        response = slow.recv(65536)
        slow.close()
        assert response.startswith(b'HTTP/1.1 200')
        assert b'panel_worker=' not in response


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
        port = int(output.wait_for(re.compile(r'running at: http://localhost:(\d+)/sub/'))[0][0])
        r = requests.get(f'http://localhost:{port}/sub/app', timeout=10)
        assert r.status_code == 200
        assert 'Path=/sub;' in r.headers['Set-Cookie']
