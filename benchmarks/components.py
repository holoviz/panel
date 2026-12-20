from functools import partial

import pandas as pd
import param

from bokeh.plotting import figure

import panel as pn

from panel.custom import (
    AnyWidgetComponent, JSComponent, ReactComponent, ReactiveHTML,
)

from ._util import (
    DocumentRun, SingleRun, document_cleanup, render,
)


def grid():
    layout = pn.GridSpec()
    layout[0, 0] = pn.Spacer()
    layout[0, 1] = pn.Spacer()
    return layout


def nested(depth):
    view = pn.Spacer()
    for _ in range(depth):
        view = pn.Column(view)
    return view


def chat(cls, size):
    feed = cls()
    for i in range(size):
        feed.send(str(i), respond=False)
    return feed


def factory(component):
    if component in FACTORIES:
        return FACTORIES[component]
    if component == 'card':
        return lambda: pn.Card('hello', title='Details')
    if component == 'fast_list':
        return lambda: pn.template.FastListTemplate(main=['hello'])
    if component == 'holoviews':
        import holoviews as hv
        hv.extension('bokeh')
        return partial(pn.pane.HoloViews, hv.Curve([1, 2, 1]))
    if component == 'hvplot':
        from hvplot import hvPlotTabular
        plot = hvPlotTabular(pd.DataFrame({'x': range(100), 'y': range(100)})).scatter('x', 'y')
        return partial(pn.pane.HoloViews, plot)
    if component == 'mixed_table':
        frame = pd.DataFrame({
            'name': ['A', 'B'] * 500, 'active': [True, False] * 500,
            'price': [1.50, 2.75] * 500, 'date': pd.date_range('2020-01-01', periods=1000),
        })
        return partial(
            pn.widgets.Tabulator, frame, formatters={'price': {'type': 'money', 'precision': 2}},
            editors={'name': {'type': 'list', 'values': ['A', 'B']}, 'active': 'tickCross'},
        )
    if component == 'bokeh':
        plot = figure()
        plot.line([0, 1], [1, 0])
        return partial(pn.pane.Bokeh, plot)
    if component == 'matplotlib':
        from matplotlib.figure import Figure
        plot = Figure(figsize=(2, 2))
        plot.subplots().plot([0, 1])
        return partial(pn.pane.Matplotlib, plot)
    if component == 'plotly':
        from plotly.graph_objects import Figure
        return partial(pn.pane.Plotly, Figure(data=[{'y': [0, 1]}]))
    if component == 'dataframe':
        return partial(pn.pane.DataFrame, pd.DataFrame({'x': range(20)}))
    kind, size = component.split(':')
    n = int(size)
    if kind == 'tabulator':
        return partial(pn.widgets.Tabulator, pd.DataFrame({'x': range(n), 'y': range(n)}))
    if kind == 'param':
        params = {f'p{i}': param.Integer() for i in range(n)}
        owner = type('Controls', (param.Parameterized,), params)()
        return partial(pn.Param, owner)
    if kind == 'deep':
        return partial(nested, n)
    if kind == 'wide':
        return lambda: pn.Row(*(pn.Spacer() for _ in range(n)))
    return partial(chat, getattr(pn.chat, kind), n)


class Markup(ReactiveHTML):
    value = param.String('hello')
    _template = '<span id="label">${value}</span>'


class Javascript(JSComponent):
    _esm = 'export function render({el}) { el.textContent = "hello" }'


class React(ReactComponent):
    _esm = 'export function render() { return <span>hello</span> }'


class AnyWidget(AnyWidgetComponent):
    _esm = 'export default { render({el}) { el.textContent = "hello" } }'


class Counter(param.Parameterized):
    count = param.Integer()

    @param.depends('count')
    def label(self):
        return str(self.count)


FACTORIES = {
    'slider': pn.widgets.IntSlider,
    'select': partial(pn.widgets.Select, options=list('abcd')),
    'text': pn.widgets.TextInput,
    'button': pn.widgets.Button,
    'datetime': pn.widgets.DatetimeRangePicker,
    'markdown': partial(pn.pane.Markdown, '**hello**'),
    'html': partial(pn.pane.HTML, '<b>hello</b>'),
    'str': partial(pn.pane.Str, 'hello'),
    'json': partial(pn.pane.JSON, {'x': [1, 2]}),
    'row': lambda: pn.Row('A', 'B'),
    'column': lambda: pn.Column('A', 'B'),
    'tabs': lambda: pn.Tabs('A', 'B'),
    'accordion': lambda: pn.Accordion('A', 'B'),
    'grid': grid,
    'flex': lambda: pn.FlexBox('A', 'B'),
    'reactive_html': Markup,
    'javascript': Javascript,
    'react': React,
    'anywidget': AnyWidget,
    'bootstrap': lambda: pn.template.BootstrapTemplate(main=['hello']),
    'vanilla': lambda: pn.template.VanillaTemplate(main=['hello']),
    'bind': lambda: pn.panel(pn.bind(str, pn.widgets.IntSlider())),
    'rx': lambda: pn.panel(pn.rx(pn.widgets.IntSlider()) + 1),
    'depends': lambda: pn.panel(Counter().label),
}


class Components(SingleRun):
    params = [
        'slider', 'select', 'text', 'button', 'datetime', 'markdown', 'html', 'str', 'json',
        'row', 'column', 'tabs', 'accordion', 'grid', 'flex', 'reactive_html', 'javascript',
        'react', 'anywidget', 'bootstrap', 'vanilla', 'bind', 'rx', 'depends', 'dataframe', 'bokeh', 'matplotlib', 'plotly',
        'deep:5', 'deep:20', 'wide:10', 'wide:100', 'param:10', 'param:50',
        'tabulator:10', 'tabulator:1000', 'tabulator:100000',
        'ChatFeed:1', 'ChatFeed:10', 'ChatInterface:1', 'ChatInterface:10',
        'card', 'fast_list', 'holoviews', 'hvplot', 'mixed_table',
    ]
    param_names = ['component']

    def setup(self, component):
        self.create = factory(component)

    def time_create(self, component):
        self.create()


class Rendering(DocumentRun):
    # FastListTemplate.server_doc requires compiled assets missing from PANEL_LITE wheels.
    params = [name for name in Components.params if name != 'fast_list']
    param_names = Components.param_names

    def setup(self, component):
        self.cleanup = document_cleanup()
        self.view = factory(component)()

    def time_get_root(self, component):
        self.doc = render(self.view)


class Serialization(DocumentRun):
    params = Rendering.params
    param_names = Components.param_names

    def setup(self, component):
        self.cleanup = document_cleanup()
        self.doc = render(factory(component)())

    def time_to_json(self, component):
        self.doc.to_json()

    def track_models(self, component):
        return len(self.doc.models)
