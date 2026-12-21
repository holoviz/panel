import asyncio

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from bokeh.protocol import Protocol
from bokeh.protocol.receiver import Receiver
from bokeh.server.core import BokehServerCore
from bokeh.util.token import generate_jwt_token, generate_session_id
from tornado.httpclient import AsyncHTTPClient
from tornado.httputil import HTTPServerRequest
from tornado.websocket import websocket_connect

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    SingleRun, release_server, require, runner, server_registry, session_hooks,
)


def app():
    return pn.Column('# App', pn.widgets.IntSlider())


def synced_app():
    slider = pn.widgets.IntSlider(end=100)
    pn.state.location.sync(slider, ['value'])
    return slider


class Sessions(SingleRun):
    params = ['function', 'script', 'query']
    param_names = ['app_type']

    def setup(self, app_type):
        self.runner = asyncio.Runner()
        self.directory = TemporaryDirectory()
        if app_type == 'script':
            target = Path(self.directory.name) / 'app.py'
            target.write_text("import panel as pn\npn.Column('# App', pn.widgets.IntSlider()).servable()\n")
        else:
            target = synced_app if app_type == 'query' else app
        build = require('panel.io.application', 'build_applications')
        self.core = BokehServerCore(build(target))
        self.runner.run(self.core.start())
        self.request = HTTPServerRequest(method='GET', uri='/?value=42', host='localhost')

    def time_create(self, app_type):
        self.session = self.runner.run(self.core.create_session(self.core.applications['/'], self.request))

    def teardown(self, app_type):
        if not hasattr(self, 'session'):
            return
        assert self.session.document.roots
        if app_type == 'query':
            assert self.session.document.roots[0].value == 42
        self.runner.run(self.core.stop())
        self.runner.close()
        self.directory.cleanup()


class Lifecycle(SingleRun):
    params = [10, 100]
    param_names = ['widgets']

    def setup(self, widgets):
        self.runner = asyncio.Runner()
        self.sliders = [pn.widgets.IntSlider() for _ in range(widgets)]
        build = require('panel.io.application', 'build_applications')
        self.core = BokehServerCore(build(pn.Column(*self.sliders)))
        self.runner.run(self.core.start())
        self.context = self.core.applications['/']
        self.onload, self.destroy = session_hooks(self.context)
        request = HTTPServerRequest(method='GET', uri='/', host='localhost')
        self.session = self.runner.run(self.core.create_session(self.context, request))
        with set_curdoc(self.session.document):
            for slider in self.sliders:
                pn.state.onload(lambda s=slider: s.param.update(value=1))

    def time_onload(self, widgets):
        self.runner.run(self.session.with_document_locked(self.onload, self.session.document))

    def time_destroy(self, widgets):
        self.runner.run(self.destroy())

    def teardown(self, widgets):
        if not hasattr(self, 'session'):
            return
        if not self.session.destroyed:
            assert all(slider.value == 1 for slider in self.sliders)
        self.runner.run(self.core.stop())
        self.runner.close()


class Tornado(SingleRun):
    def setup(self, apps):
        self.registry = server_registry()
        self.apps = {f'/app{i}': app for i in range(apps)}
        self.stack = ExitStack()
        self.runner = runner()
        self.stack.callback(self.runner.close)

    async def start(self):
        self.server = pn.serve(
            self.apps, address='127.0.0.1', port=0, start=False, show=False,
            verbose=False, server_id='bench',
        )
        self.server.start()

    def teardown(self, apps):
        if not hasattr(self, 'server'):
            return
        release_server(self.server, self.registry)
        self.runner.run(self.server.stop_async())
        self.stack.close()


class Serve(Tornado):
    params = [1, 10]
    param_names = ['apps']

    def time_serve(self, apps):
        self.runner.run(self.start())


class Websocket(Tornado):
    params = [1, 4]
    param_names = ['apps']

    def setup(self, apps):
        super().setup(apps)
        self.runner.run(self.start())
        self.tokens = [generate_jwt_token(generate_session_id()) for _ in range(apps)]

    async def pull(self, i, token):
        url = f'ws://127.0.0.1:{self.server.port}/app{i}/ws'
        socket = await websocket_connect(url, subprotocols=['bokeh', token])
        protocol = Protocol()
        receiver = Receiver(protocol)
        try:
            for expected in ('ACK', 'PULL-DOC-REPLY'):
                message = None
                while message is None:
                    frame = await socket.read_message()
                    assert frame is not None
                    message = await receiver.consume(frame)
                assert message.header['msgtype'] == expected
                if expected == 'ACK':
                    request = protocol.create('PULL-DOC-REQ')
                    for part in (request.header_json, request.metadata_json, request.content_json):
                        await socket.write_message(part)
            assert message.content['doc']['roots']
        finally:
            socket.close()

    async def load(self):
        await asyncio.gather(*(self.pull(i, token) for i, token in enumerate(self.tokens)))

    def time_pull(self, apps):
        self.runner.run(self.load())


class Page(Tornado):
    repeat = 10
    params = ['first', 'reuse', 'autoload']
    param_names = ['request']

    def setup(self, request):
        super().setup(1)
        self.stack.enter_context(pn.config.set(reuse_sessions=request == 'reuse'))
        self.runner.run(self.start())
        self.client = AsyncHTTPClient()
        self.stack.callback(self.client.close)
        self.url = f'http://127.0.0.1:{self.server.port}/app0'
        if request == 'autoload':
            self.url += '/autoload.js?bokeh-autoload-element=target&bokeh-app-path=/app0'
        if request == 'reuse':
            self.runner.run(self.fetch())

    async def fetch(self):
        return await self.client.fetch(self.url)

    def time_request(self, request):
        self.response = self.runner.run(self.fetch())

    def teardown(self, request):
        if not hasattr(self, 'response'):
            return
        assert b'Bokeh' in self.response.body
        if request == 'reuse':
            assert len(self.server.get_sessions()) == 1
        super().teardown(1)
