import asyncio

from contextlib import ExitStack
from tempfile import TemporaryDirectory

from bokeh.document import Document

import panel as pn

from panel.io.state import set_curdoc

from ._util import SingleRun, cleanup, mock_document


class Cache(SingleRun):
    params = ['memory', 'disk']
    param_names = ['store']

    def setup(self, store):
        self.directory = TemporaryDirectory()

        @pn.cache(to_disk=store == 'disk', cache_path=self.directory.name)
        def square(x):
            return x * x

        self.square = square
        self.square(0)

    def time_hit(self, store):
        self.square(0)

    def time_miss(self, store):
        self.square(1)

    def teardown(self, store):
        pn.state.clear_caches()
        self.directory.cleanup()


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
        pn.state.cache.pop(('bench', (), ()))


class Periodic(SingleRun):
    def setup(self):
        self.runner = asyncio.Runner()
        self.doc = mock_document()
        self.widget = pn.widgets.IntSlider()
        with set_curdoc(self.doc):
            self.periodic = pn.state.add_periodic_callback(self.tick)
        self.callback = self.doc.session_callbacks[0].callback

    def tick(self):
        self.widget.value += 1

    def time_tick(self):
        self.runner.run(self.callback())

    def teardown(self):
        assert self.widget.value == 1
        self.periodic.stop()
        self.runner.close()
        cleanup(self.doc)
