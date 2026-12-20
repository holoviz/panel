import gzip
import json

from pathlib import Path

from bokeh.protocol import Protocol
from bokeh.settings import settings
from bokeh.util.token import generate_jwt_token, generate_session_id

from ._util import (
    SingleRun, asgi_cleanup, require, reset_gzip, runner,
)
from .server import synced_app


async def receive():
    return {'type': 'http.request', 'body': b''}


class Websocket(SingleRun):
    def setup(self):
        build = require('panel.io.asgi', 'build_asgi_app')
        self.runner = runner()
        self.app = build({'/app': synced_app})
        self.close = asgi_cleanup(self.app)
        self.scope = dict(
            type='websocket', path='/app/ws', scheme='ws', query_string=b'value=42',
            headers=[(b'host', b'localhost')], server=('localhost', 80),
            subprotocols=['bokeh', generate_jwt_token(generate_session_id())],
        )
        request = Protocol().create('PULL-DOC-REQ')
        frames = (request.header_json, request.metadata_json, request.content_json)
        self.events = iter([
            {'type': 'websocket.connect'},
            *({'type': 'websocket.receive', 'text': frame} for frame in frames),
            {'type': 'websocket.disconnect'},
        ])
        self.replies = []

    async def receive(self):
        return next(self.events)

    async def send(self, event):
        self.replies.append(event)

    def time_pull(self):
        self.runner.run(self.app(self.scope, self.receive, self.send))

    def teardown(self):
        if not hasattr(self, 'replies'):
            return
        self.runner.run(self.close())
        self.runner.close()
        assert self.replies[0]['type'] == 'websocket.accept'
        assert json.loads(self.replies[-3]['text'])['msgtype'] == 'PULL-DOC-REPLY'
        roots = json.loads(self.replies[-1]['text'])['doc']['roots']
        assert roots[0]['attributes']['value'] == 42


class Request(SingleRun):
    params = ['page', 'gzip first', 'gzip warm', 'gzip HEAD', 'gzip 304', 'identity', 'identity 304']
    param_names = ['request']

    def setup(self, request):
        build = require('panel.io.asgi', 'build_asgi_app')
        if request == 'gzip first':
            reset_gzip()
        self.runner = runner()
        self.app = build({'/app': lambda: 'hello'})
        self.close = asgi_cleanup(self.app)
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
                etag = dict(events[0]['headers']).get(b'etag')
                if etag is None:
                    raise NotImplementedError('Conditional static requests')
                headers.append((b'if-none-match', etag))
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
        if hasattr(self, 'close'):
            self.runner.run(self.close())
            self.runner.close()
        if not hasattr(self, 'events'):
            return
        assert self.events[0]['status'] == (304 if request.endswith('304') else 200)
        body = b''.join(event['body'] for event in self.events[1:])
        if request == 'page':
            assert b'Bokeh' in body
        elif request.endswith(('HEAD', '304')):
            assert not body
        else:
            # Older revisions return identity even when the client accepts gzip.
            if dict(self.events[0]['headers']).get(b'content-encoding') == b'gzip':
                body = gzip.decompress(body)
            assert body == (Path(settings.bokehjs_path()) / 'js/bokeh.min.js').read_bytes()
