from bokeh.models import Column

import panel as pn

from panel.links import Callback
from panel.viewable import Viewable

from ._util import SingleRun, process_callbacks
from .components import Javascript


class Registration(SingleRun):
    params = [10, 200]
    param_names = ['targets']

    def setup(self, targets):
        self.source = pn.widgets.IntSlider()
        self.targets = [pn.widgets.IntSlider() for _ in range(targets)]

    def time_jslink(self, targets):
        for target in self.targets:
            self.source.jslink(target, value='value')

    def time_jscallback(self, targets):
        for target in self.targets:
            self.source.jscallback(args={'target': target}, value='target.value = cb_obj.value')

    def teardown(self, targets):
        assert len(Callback.registry.pop(self.source)) == targets


class UnrelatedLinks:
    def setup(self):
        self.sources = [pn.widgets.IntSlider() for _ in range(10)]
        self.targets = [pn.widgets.IntSlider() for _ in range(2000)]
        for i, target in enumerate(self.targets):
            self.sources[i // 200].jslink(target, value='value')
        self.root = pn.Column(*(pn.Spacer() for _ in range(399)))
        self.model = Column()

    def time_process_callbacks(self):
        process_callbacks(self.root, self.model)

    def teardown(self):
        for source in self.sources:
            Callback.registry.pop(source)


class ESMSelection:
    def setup(self):
        self.leaves = pn.Column(*(Javascript() for _ in range(400)))

    def time_select(self):
        self.leaves.select(Viewable)
