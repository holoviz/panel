import panel as pn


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
