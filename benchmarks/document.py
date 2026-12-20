from io import StringIO

from bokeh.document import Document
from bokeh.models import Column, Div

import panel as pn

from panel.io.document import freeze_doc, hold
from panel.io.embed import embed_state
from panel.io.save import save

from ._util import (
    SingleRun, cleanup, prime_refcounts, register_views, remove_views, render,
)


class Children:
    params = ([50, 5000], ['end', 'middle', 'reverse'])
    param_names = ['size', 'operation']

    def setup(self, size, operation):
        self.doc = Document()
        self.base = [Div() for _ in range(size)]
        self.root = Column(children=self.base)
        self.doc.add_root(self.root)
        prime_refcounts(self.doc)
        if operation == 'reverse':
            self.changed = self.base[::-1]
        else:
            self.changed = self.base.copy()
            self.changed.insert(size if operation == 'end' else size // 2, Div())

    def time_replace(self, size, operation):
        for children in (self.changed, self.base):
            with freeze_doc(self.doc, self.root, {'children': children}):
                self.root.children = children


class Notebook(SingleRun):
    params = [0, 1000, 10000]
    param_names = ['other_views']

    def setup(self, other_views):
        self.views = register_views(other_views)
        self.pane = pn.pane.Str('test')
        self.doc = render(self.pane)
        self.doc.models.flush_synced()
        self.changes = []
        self.doc.on_change(self.changes.append)
        with hold(self.doc):
            pass

    def time_empty_hold(self, other_views):
        with hold(self.doc):
            pass

    def time_live_update(self, other_views):
        with hold(self.doc):
            self.pane.object = 'changed'

    def time_embed(self, other_views):
        doc = Document()
        select = pn.widgets.Select(options=list('abcdefghijklmnopqrst'))
        out = pn.pane.Str()
        select.link(out, callbacks={'value': lambda target, event: setattr(target, 'object', event.new)})
        row = pn.Row(select, out)
        with pn.config.set(embed=True):
            model = row.get_root(doc)
        self.embedded = embed_state(row, model, doc, progress=False)
        self.embed_doc = doc

    def teardown(self, other_views):
        remove_views(self.views)
        if hasattr(self, 'embed_doc'):
            assert len(self.embedded.state) == 20
            cleanup(self.embed_doc)
        cleanup(self.doc)


class HTML(SingleRun):
    def setup(self):
        self.doc = render(pn.Column('# Title', pn.widgets.IntSlider()))

    def time_save(self):
        save(self.doc, StringIO(), resources='cdn')

    def teardown(self):
        cleanup(self.doc)
