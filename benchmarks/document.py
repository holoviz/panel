import gc

from io import StringIO
from weakref import WeakSet

from bokeh.document import Document
from bokeh.models import Column, Div

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    DocumentRun, SingleRun, document_cleanup, mock_document, register_views,
    render, require, synced,
)


class Children:
    params = ([50, 5000], ['end', 'middle', 'reverse'])
    param_names = ['size', 'operation']

    def setup(self, size, operation):
        self.freeze = require('panel.io.document', 'freeze_doc')
        self.doc = Document()
        self.base = [Div() for _ in range(size)]
        self.root = Column(children=self.base)
        self.doc.add_root(self.root)
        if operation == 'reverse':
            self.changed = self.base[::-1]
        else:
            self.changed = self.base.copy()
            self.changed.insert(size if operation == 'end' else size // 2, Div())
        self.time_replace(size, operation)

    def time_replace(self, size, operation):
        for children in (self.changed, self.base):
            with self.freeze(self.doc, self.root, {'children': children}):
                self.root.children = children


class Notebook(SingleRun):
    params = [0, 1000, 10000]
    param_names = ['other_views']

    def setup(self, other_views):
        self.cleanup = document_cleanup()
        self.hold = require('panel.io.document', 'hold')
        self.registry, self.views = register_views(other_views)
        self.pane = pn.pane.Str('test')
        # Notebook comms use a document without a server session.
        self.doc = render(self.pane)
        synced(self.doc)
        self.changes = []
        self.doc.on_change(self.changes.append)
        with self.hold(self.doc):
            pass

    def time_empty_hold(self, other_views):
        for _ in range(100):
            with self.hold(self.doc):
                pass

    def time_live_update(self, other_views):
        for i in range(100):
            with self.hold(self.doc):
                self.pane.object = str(i)
        assert self.changes

    def teardown(self, other_views):
        if not hasattr(self, 'views'):
            return
        for key in self.views:
            self.registry.pop(key)
        self.cleanup(self.doc)


class Embed(SingleRun):
    def setup(self):
        self.cleanup = document_cleanup()
        self.embed = require('panel.io.embed', 'embed_state')
        self.doc = Document()
        select = pn.widgets.Select(options=list('abcdefghijklmnopqrst'))
        out = pn.pane.Str()
        select.link(out, callbacks={'value': lambda target, event: setattr(target, 'object', event.new)})
        self.row = pn.Row(select, out)
        with pn.config.set(embed=True):
            self.model = self.row.get_root(self.doc)

    def time_embed(self):
        self.embedded = self.embed(self.row, self.model, self.doc, progress=False)

    def teardown(self):
        if not hasattr(self, 'embedded'):
            return
        assert len(self.embedded.state) == 20
        self.cleanup(self.doc)


class Cleanup(SingleRun):
    def setup(self):
        self.destroy = document_cleanup()
        self.doc = self.render()

    def render(self):
        doc = mock_document()
        with set_curdoc(doc):
            return render(pn.Column(*(pn.widgets.IntSlider() for _ in range(500))), doc)

    def time_cleanup(self):
        self.destroy(self.doc)

    def track_retained_models(self):
        models = WeakSet()
        for i in range(5):
            if i:
                self.doc = self.render()
            models.update(self.doc.models)
            self.destroy(self.doc)
        del self.doc
        gc.collect()
        return len(models)


class HTML(DocumentRun):
    def setup(self):
        self.cleanup = document_cleanup()
        self.save = require('panel.io.save', 'save')
        self.doc = render(pn.Column('# Title', pn.widgets.IntSlider()))
        self.output = StringIO()

    def time_save(self):
        self.save(self.doc, self.output, resources='cdn', title='Benchmark')

    def teardown(self):
        super().teardown()
        if hasattr(self, 'output'):
            assert '<title>Benchmark</title>' in self.output.getvalue()
