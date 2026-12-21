import numpy as np
import pandas as pd

import panel as pn

from panel.io.state import set_curdoc

from ._util import (
    DocumentRun, SingleRun, document_cleanup, mock_document, render,
)


def data(rows):
    rng = np.random.default_rng(42)
    return pd.DataFrame(rng.integers(0, 100, (rows, 2)), columns=['a', 'b'])


class Filter(SingleRun):
    params = ['single', 'twice']
    param_names = ['binding']

    def setup(self, binding):
        self.cleanup = document_cleanup()
        self.slider = pn.widgets.IntSlider(start=0, end=100)
        self.table = pn.widgets.Tabulator(data(100_000), pagination='remote', page_size=20)
        self.calls = 0
        kwargs = {'upper': self.slider} if binding == 'twice' else {}
        self.table.add_filter(pn.bind(self.predicate, lower=self.slider, **kwargs))
        self.doc = render(self.table, mock_document())
        self.calls = 0

    def predicate(self, df, lower, upper=None):
        self.calls += 1
        if upper is None:
            upper = lower
        return df[(df.a >= lower) & (df.b <= upper)]

    def time_filter(self, binding):
        with set_curdoc(self.doc):
            for value in range(25, 75):
                self.slider.value = value

    def track_predicate_calls(self, binding):
        self.time_filter(binding)
        return self.calls

    def teardown(self, binding):
        if not hasattr(self, 'doc'):
            return
        df = self.table.value
        expected = df[(df.a >= 74) & (df.b <= 74)].head(20)
        assert list(self.doc.roots[0].source.data['index']) == list(expected.index)
        self.cleanup(self.doc)


class Stream(DocumentRun):
    params = [100, 100_000]
    param_names = ['rows']

    def setup(self, rows):
        self.cleanup = document_cleanup()
        self.table = pn.widgets.Tabulator(data(rows), pagination='remote', page_size=20)
        self.batch = data(10)
        self.doc = render(self.table, mock_document())

    def time_stream(self, rows):
        with set_curdoc(self.doc):
            self.table.stream(self.batch)

    def teardown(self, rows):
        if self.doc is not None:
            assert len(self.table.value) == rows + len(self.batch)
        super().teardown(rows)
