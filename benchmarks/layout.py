from bokeh.protocol import Protocol

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    SingleRun, document_cleanup, mock_document, render, synced,
)


class NamedLayout:
    params = (['Tabs', 'Accordion'], [10, 100, 1000])
    param_names = ['layout', 'children']

    def setup(self, layout, children):
        self.full = [pn.Spacer() for _ in range(children)]
        self.short = self.full[:-1]
        self.view = getattr(pn, layout)(*self.full)

    def time_replace(self, layout, children):
        self.view.objects = self.short
        self.view.objects = self.full


class Rendered(SingleRun):
    params = ['append', 'insert', 'replace', 'active']
    param_names = ['operation']

    def setup(self, operation):
        self.cleanup = document_cleanup()
        layout = pn.Tabs if operation == 'active' else pn.Column
        self.view = layout(*(pn.Spacer() for _ in range(50)))
        self.child = pn.widgets.IntSlider()
        self.doc = render(self.view, mock_document())
        synced(self.doc)
        self.changes = []
        self.doc.on_change(self.changes.append)
        self.protocol = Protocol()

    def time_patch(self, operation):
        with set_curdoc(self.doc):
            if operation == 'active':
                self.view.active = 1
            elif operation == 'append':
                self.view.append(self.child)
            elif operation == 'insert':
                self.view.insert(25, self.child)
            else:
                self.view[25] = self.child
        return self.protocol.create('PATCH-DOC', self.changes).content_json

    def teardown(self, operation):
        if not hasattr(self, 'changes'):
            return
        assert self.changes
        self.cleanup(self.doc)
