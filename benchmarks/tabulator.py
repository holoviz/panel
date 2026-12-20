import numpy as np
import pandas as pd

import panel as pn

from ._util import SingleRun, cleanup, render


def data(rows):
    rng = np.random.default_rng(42)
    return pd.DataFrame(rng.integers(0, 100, (rows, 2)), columns=['a', 'b'])


class Filter(SingleRun):
    params = ['single', 'twice']
    param_names = ['binding']

    def setup(self, binding):
        self.slider = pn.widgets.IntSlider(start=0, end=100)
        self.table = pn.widgets.Tabulator(data(100_000), pagination='remote', page_size=20)
        self.calls = 0
        kwargs = {'upper': self.slider} if binding == 'twice' else {}
        self.table.add_filter(pn.bind(self.predicate, lower=self.slider, **kwargs))
        self.doc = render(self.table)
        self.calls = 0

    def predicate(self, df, lower, upper=None):
        self.calls += 1
        if upper is None:
            upper = lower
        return df[(df.a >= lower) & (df.b <= upper)]

    def time_filter(self, binding):
        for value in range(25, 75):
            self.slider.value = value

    def track_predicate_calls(self, binding):
        self.time_filter(binding)
        return self.calls

    def teardown(self, binding):
        df = self.table.value
        expected = df[(df.a >= 74) & (df.b <= 74)].head(20)
        assert list(self.doc.roots[0].source.data['index']) == list(expected.index)
        cleanup(self.doc)


class Stream(SingleRun):
    params = [100, 100_000]
    param_names = ['rows']

    def setup(self, rows):
        self.table = pn.widgets.Tabulator(data(rows), pagination='remote', page_size=20)
        self.batch = data(10)
        self.doc = render(self.table)

    def time_stream(self, rows):
        self.table.stream(self.batch)

    def teardown(self, rows):
        cleanup(self.doc)
