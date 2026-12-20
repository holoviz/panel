import asyncio
import gzip

from pathlib import Path

from bokeh.settings import settings

import panel as pn

from panel.io.asgi import build_asgi_app

from ._util import SingleRun


async def receive():
    return {'type': 'http.request', 'body': b''}


class Request(SingleRun):
    params = ['page', 'gzip first', 'gzip warm', 'gzip HEAD', 'gzip 304', 'identity', 'identity 304']
    param_names = ['request']
    repeat = 1

    def setup(self, request):
        self.runner = asyncio.Runner()
        self.app = build_asgi_app({'/app': lambda: 'hello'})
        headers = [(b'host', b'localhost')]
        if request != 'page':
            encoding = b'gzip' if request.startswith('gzip') else b'identity'
            headers.append((b'accept-encoding', encoding))
        self.scope = dict(
            type='http', path='/app' if request == 'page' else '/static/js/bokeh.min.js',
            method='GET', scheme='http', query_string=b'v=42', headers=headers, server=('localhost', 80),
        )
        if request not in ('page', 'gzip first'):
            events = self.runner.run(self.fetch())
            if request.endswith('304'):
                headers.append((b'if-none-match', dict(events[0]['headers'])[b'etag']))
            elif request.endswith('HEAD'):
                self.scope['method'] = 'HEAD'

    async def fetch(self):
        events = []

        async def send(event):
            events.append(event)

        await self.app(self.scope.copy(), receive, send)
        return events

    def time_request(self, request):
        self.events = self.runner.run(self.fetch())

    def teardown(self, request):
        self.runner.run(self.app.core.stop())
        self.runner.close()
        pn.state._server_config.pop(self.app, None)
        assert self.events[0]['status'] == (304 if request.endswith('304') else 200)
        body = b''.join(event['body'] for event in self.events[1:])
        if request == 'page':
            assert b'Bokeh' in body
        elif request.endswith(('HEAD', '304')):
            assert not body
        else:
            if request.startswith('gzip'):
                body = gzip.decompress(body)
            assert body == (Path(settings.bokehjs_path()) / 'js/bokeh.min.js').read_bytes()
