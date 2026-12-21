import asyncio

from contextlib import ExitStack
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from bokeh.document import Document

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    SingleRun, document_cleanup, mock_document, runner,
)


class Cache(SingleRun):
    params = ['memory', 'disk', 'ttl', 'bounded', 'session', 'array', 'dataframe']
    param_names = ['store']

    def setup(self, store):
        self.stack = ExitStack()
        directory = self.stack.enter_context(TemporaryDirectory())
        if store == 'session':
            self.doc = mock_document()
            self.stack.callback(document_cleanup(), self.doc)
            self.stack.enter_context(set_curdoc(self.doc))
        self.data = np.arange(10000) if store in ('array', 'dataframe') else 0
        if store == 'dataframe':
            self.data = pd.DataFrame({'x': self.data})
        self.calls = 0

        @pn.cache(
            to_disk=store == 'disk', cache_path=directory, per_session=store == 'session',
            ttl=60 if store == 'ttl' else None, max_items=10 if store == 'bounded' else None,
        )
        def cached(data, key):
            self.calls += 1
            return key

        self.cached = cached
        self.cached(self.data, 0)

    def time_hit(self, store):
        for _ in range(100):
            self.cached(self.data, 0)
        assert self.calls == 1

    def time_miss(self, store):
        for i in range(1, 101):
            self.cached(self.data, i)
        assert self.calls == 101

    def teardown(self, store):
        pn.state.clear_caches()
        self.stack.close()


class State:
    def setup(self):
        self.doc = Document()
        self.stack = ExitStack()
        self.stack.enter_context(set_curdoc(self.doc))
        pn.state.as_cached('bench', int)

    def time_curdoc(self):
        return pn.state.curdoc

    def time_loaded(self):
        return pn.state.loaded

    def time_as_cached(self):
        pn.state.as_cached('bench', int)

    def teardown(self):
        self.stack.close()
        pn.state.cache.pop(('bench', (), ()), None)


class Periodic(SingleRun):
    def setup(self):
        self.cleanup = document_cleanup()
        self.runner = runner()
        self.doc = mock_document()
        self.widget = pn.widgets.IntSlider(end=100)
        with set_curdoc(self.doc):
            self.periodic = pn.state.add_periodic_callback(self.tick)
        self.callback = self.doc.session_callbacks[0].callback

    def tick(self):
        self.widget.value += 1

    async def ticks(self):
        for _ in range(100):
            await self.callback()

    def time_tick(self):
        self.runner.run(self.ticks())

    def teardown(self):
        if not hasattr(self, 'periodic'):
            return
        assert self.widget.value == 100
        self.periodic.stop()
        self.runner.close()
        self.cleanup(self.doc)


class Execute(SingleRun):
    params = ['async', 'thread']
    param_names = ['mode']

    def setup(self, mode):
        self.stack = ExitStack()
        self.runner = self.stack.enter_context(asyncio.Runner())
        if mode == 'thread':
            self.stack.enter_context(pn.config.set(nthreads=1))
        self.runner.run(self.execute(mode))

    async def execute(self, mode):
        loop = asyncio.get_running_loop()
        done = loop.create_future()

        async def callback():
            done.set_result(True)

        if mode == 'thread':
            pn.state.execute(lambda: loop.call_soon_threadsafe(done.set_result, True), schedule='thread')
        else:
            pn.state.execute(callback)
        await done

    async def execute_many(self, mode):
        for _ in range(100):
            await self.execute(mode)

    def time_execute(self, mode):
        self.runner.run(self.execute_many(mode))

    def teardown(self, mode):
        self.stack.close()
