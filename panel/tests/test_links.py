
try:
    import holoviews as hv
except ImportError:
    hv = None

import threading
import typing as t

import param
import pytest

from bokeh.models import Div
from bokeh.plotting import figure

from panel.custom import JSComponent
from panel.io.state import set_curdoc
from panel.layout import Row
from panel.links import Callback, CallbackGenerator, Link
from panel.pane import HTML, Bokeh, HoloViews
from panel.reactive import Reactive
from panel.tests.util import hv_available
from panel.util.warnings import PanelUserWarning
from panel.widgets import (
    Button, ColorPicker, CrossSelector, DatetimeInput, FloatInput, FloatSlider,
    RangeSlider, Tabulator, TextInput,
)


class MockJSComponent(JSComponent):

    value: t.Any = param.Parameter()  # type: ignore[assignment, ty:invalid-assignment]


def test_widget_link_bidirectional():
    t1 = TextInput()
    t2 = TextInput()

    t1.link(t2, value='value', bidirectional=True)

    t1.value = 'ABC'
    assert t1.value == 'ABC'
    assert t2.value == 'ABC'

    t2.value = 'DEF'
    assert t1.value == 'DEF'
    assert t2.value == 'DEF'

@pytest.mark.parametrize('value', [0, 1, -2.5])
def test_jslink_numeric_html_initial_value(document, comm, value):
    source = FloatInput(value=value)
    target = HTML('Initial')
    source.jslink(target, value='object')
    model = Row(source, target).get_root(document, comm)
    assert model.children[1].text == str(value)


def test_widget_jslink_bidirectional(document, comm):
    t1 = TextInput()
    t2 = TextInput()

    t1.jslink(t2, value='value', bidirectional=True)

    row = Row(t1, t2)

    model = row.get_root(document, comm)

    tm1, tm2 = model.children

    callbacks1 = tm1.js_property_callbacks['change:value']
    callbacks2 = tm2.js_property_callbacks['change:value']
    assert len(callbacks1) == 1
    assert len(callbacks2) == 1

    link1_customjs = callbacks1[0]
    link2_customjs = callbacks2[0]

    assert link1_customjs.args['source'] is tm1
    assert link2_customjs.args['source'] is tm2
    assert link1_customjs.args['target'] is tm2
    assert link2_customjs.args['target'] is tm1

    row[:] = row[::-1]

    assert len(callbacks1) == 1
    assert len(callbacks2) == 1

def test_widget_link_bidirectional_esm(document, comm):
    t1 = TextInput()
    t2 = MockJSComponent()

    t1.jslink(t2, value='value', bidirectional=True)

    row = Row(t1, t2)

    model = row.get_root(document, comm)

    tm1, tm2 = model.children

    callbacks1 = tm1.js_property_callbacks['change:value']
    callbacks2 = tm2.data.js_property_callbacks['change:value']
    assert len(callbacks1) == 1
    assert len(callbacks2) == 1

    link1_customjs = callbacks1[0]
    link2_customjs = callbacks2[0]

    assert link1_customjs.args['source'] is tm1
    assert link2_customjs.args['source'] is tm2.data
    assert link1_customjs.args['target'] is tm2.data
    assert link2_customjs.args['target'] is tm1

    row[:] = row[::-1]

    assert len(callbacks1) == 1
    assert len(callbacks2) == 1

def test_widget_link_source_param_not_found():
    t1 = TextInput()
    t2 = TextInput()

    with pytest.raises(ValueError) as excinfo:
        t1.jslink(t2, value1='value')
    assert "Could not jslink \'value1\' parameter" in str(excinfo)


def test_widget_link_target_param_not_found():
    t1 = TextInput()
    t2 = TextInput()

    with pytest.raises(ValueError) as excinfo:
        t1.jslink(t2, value='value1')
    assert "Could not jslink \'value1\' parameter" in str(excinfo)


def test_widget_link_no_transform_error():
    t1 = DatetimeInput()
    t2 = TextInput()

    with pytest.raises(ValueError) as excinfo:
        t1.jslink(t2, value='value')
    assert "Cannot jslink \'value\' parameter on DatetimeInput object" in str(excinfo)


def test_widget_link_no_target_transform_error():
    t1 = DatetimeInput()
    t2 = TextInput()

    with pytest.raises(ValueError) as excinfo:
        t2.jslink(t1, value='value')
    assert ("Cannot jslink 'value' parameter on TextInput object to 'value' parameter on DatetimeInput") in str(excinfo)


@hv_available
def test_pnwidget_hvplot_links(document, comm):
    size_widget = FloatSlider(value=5, start=1, end=10)
    points1 = hv.Points([1, 2, 3])

    size_widget.jslink(points1, value='glyph.size')

    row = Row(HoloViews(points1, backend='bokeh'), size_widget)
    model = row.get_root(document, comm=comm)
    hv_views = row.select(HoloViews)
    widg_views = row.select(FloatSlider)

    assert len(hv_views) == 1
    assert len(widg_views) == 1
    slider = widg_views[0]._models[model.ref['id']][0]
    scatter = hv_views[0]._plots[model.ref['id']][0].handles['glyph']

    link_customjs = slider.js_property_callbacks['change:value'][-1]
    assert link_customjs.args['source'] is slider
    assert link_customjs.args['target'] is scatter

    code = """
    var value = source['value'];
    value = value;
    value = value;
    try {
      var property = target.properties['size'];
      if (property !== undefined) { property.validate(value); }
    } catch(err) {
      console.log('WARNING: Could not set size on target, raised error: ' + err);
      return;
    }
    try {
      target['size'] = value;
    } catch(err) {
      console.log(err)
    }
    """
    assert link_customjs.code == code


@hv_available
def test_bkwidget_hvplot_links(document, comm):
    from bokeh.models import Slider
    bokeh_widget = Slider(value=5, start=1, end=10, step=1e-1)
    points1 = hv.Points([1, 2, 3])

    Link(bokeh_widget, points1, properties={'value': 'glyph.size'})

    row = Row(HoloViews(points1, backend='bokeh'), bokeh_widget)
    model = row.get_root(document, comm=comm)
    hv_views = row.select(HoloViews)

    assert len(hv_views) == 1
    slider = bokeh_widget
    scatter = hv_views[0]._plots[model.ref['id']][0].handles['glyph']

    link_customjs = slider.js_property_callbacks['change:value'][-1]
    assert link_customjs.args['source'] is slider
    assert link_customjs.args['target'] is scatter

    code = """
    var value = source['value'];
    value = value;
    value = value;
    try {
      var property = target.properties['size'];
      if (property !== undefined) { property.validate(value); }
    } catch(err) {
      console.log('WARNING: Could not set size on target, raised error: ' + err);
      return;
    }
    try {
      target['size'] = value;
    } catch(err) {
      console.log(err)
    }
    """
    assert link_customjs.code == code


def test_bkwidget_bkplot_links(document, comm):
    from bokeh.models import Slider
    bokeh_widget = Slider(value=5, start=1, end=10, step=1e-1)
    bokeh_fig = figure()
    scatter = bokeh_fig.scatter([1, 2, 3], [1, 2, 3])

    Link(bokeh_widget, scatter, properties={'value': 'glyph.size'})

    row = Row(bokeh_fig, bokeh_widget)
    row.get_root(document, comm=comm)

    slider = bokeh_widget

    link_customjs = slider.js_property_callbacks['change:value'][-1]
    assert link_customjs.args['source'] is slider
    assert link_customjs.args['target'] is scatter.glyph

    code = """
    var value = source['value'];
    value = value;
    value = value;
    try {
      var property = target.properties['size'];
      if (property !== undefined) { property.validate(value); }
    } catch(err) {
      console.log('WARNING: Could not set size on target, raised error: ' + err);
      return;
    }
    try {
      target['size'] = value;
    } catch(err) {
      console.log(err)
    }
    """
    assert link_customjs.code == code


def test_widget_bkplot_link(document, comm):
    widget = ColorPicker(value='#ff00ff')
    bokeh_fig = figure()
    scatter = bokeh_fig.scatter([1, 2, 3], [1, 2, 3])

    widget.jslink(scatter.glyph, value='fill_color')

    row = Row(bokeh_fig, widget)
    model = row.get_root(document, comm=comm)

    link_customjs = model.children[1].js_property_callbacks['change:color'][-1]
    assert link_customjs.args['source'] is model.children[1]
    assert link_customjs.args['target'] is scatter.glyph
    assert scatter.glyph.fill_color == '#ff00ff'

    code = """
    var value = source['color'];
    value = value;
    value = value;
    try {
      var property = target.properties['fill_color'];
      if (property !== undefined) { property.validate(value); }
    } catch(err) {
      console.log('WARNING: Could not set fill_color on target, raised error: ' + err);
      return;
    }
    try {
      target['fill_color'] = value;
    } catch(err) {
      console.log(err)
    }
    """
    assert link_customjs.code == code


def test_bokeh_figure_jslink(document, comm):
    fig = figure()
    fig.line(0, 0)

    pane = Bokeh(fig)
    t1 = FloatInput()

    pane.jslink(t1, **{'x_range.start': 'value'})
    row = Row(pane, t1)

    model = row.get_root(document, comm)

    link_customjs = fig.x_range.js_property_callbacks['change:start'][-1]
    assert link_customjs.args['source'] == fig.x_range
    assert link_customjs.args['target'] == model.children[1]
    assert link_customjs.code == """
    var value = source['start'];
    value = value;
    value = value;
    try {
      var property = target.properties['value'];
      if (property !== undefined) { property.validate(value); }
    } catch(err) {
      console.log('WARNING: Could not set value on target, raised error: ' + err);
      return;
    }
    try {
      target['value'] = value;
    } catch(err) {
      console.log(err)
    }
    """

def test_widget_jscallback(document, comm):
    widget = ColorPicker(value='#ff00ff')

    widget.jscallback(value='some_code')

    model = widget.get_root(document, comm=comm)

    customjs = model.js_property_callbacks['change:color'][-1]
    assert customjs.args['source'] is model
    assert customjs.code == "try { some_code } catch(err) { console.log(err) }"


def test_widget_jscallback_args_scalar(document, comm):
    widget = ColorPicker(value='#ff00ff')

    widget.jscallback(value='some_code', args={'scalar': 1})

    model = widget.get_root(document, comm=comm)

    customjs = model.js_property_callbacks['change:color'][-1]
    assert customjs.args['scalar'] == 1


def test_widget_jscallback_args_model(document, comm):
    widget = ColorPicker(value='#ff00ff')
    widget2 = ColorPicker(value='#ff00ff')

    widget.jscallback(value='some_code', args={'widget': widget2})

    model = Row(widget, widget2).get_root(document, comm=comm)

    customjs = model.children[0].js_property_callbacks['change:color'][-1]
    assert customjs.args['source'] is model.children[0]
    assert customjs.args['widget'] is model.children[1]
    assert customjs.code == "try { some_code } catch(err) { console.log(err) }"


@hv_available
def test_hvplot_jscallback(document, comm):
    points1 = hv.Points([1, 2, 3])

    hvplot = HoloViews(points1, backend='bokeh')

    hvplot.jscallback(**{'x_range.start': "some_code"})

    model = hvplot.get_root(document, comm=comm)
    x_range = hvplot._plots[model.ref['id']][0].handles['x_range']

    customjs = x_range.js_property_callbacks['change:start'][-1]
    assert customjs.args['source'] is x_range
    assert customjs.code == "try { some_code } catch(err) { console.log(err) }"


@hv_available
def test_link_with_customcode(document, comm):
    range_widget = RangeSlider(start=0., end=1.)
    curve = hv.Curve([])
    code = """
      x_range.start = source.value[0]
      x_range.end = source.value[1]
    """
    range_widget.jslink(curve, code={'value': code})
    row = Row(HoloViews(curve, backend='bokeh'), range_widget)

    range_widget.value = (0.5, 0.7)
    model = row.get_root(document, comm=comm)
    hv_views = row.select(HoloViews)
    widg_views = row.select(RangeSlider)

    assert len(hv_views) == 1
    assert len(widg_views) == 1
    range_slider = widg_views[0]._models[model.ref['id']][0]
    x_range = hv_views[0]._plots[model.ref['id']][0].handles['x_range']

    link_customjs = range_slider.js_property_callbacks['change:value'][-1]
    assert link_customjs.args['source'] is range_slider
    assert link_customjs.args['x_range'] is x_range
    assert link_customjs.code == f"try {{ {code} }} catch(err) {{ console.log(err) }}"


def test_callback_unwatch():
    button = Button(label="Test")
    cb = button.js_on_click(args=dict(url="google.com"), code="window.open(url, '_blank');")

    assert len(Callback.registry.get(button, [])) == 1
    assert cb in Callback.registry[button]

    cb.unwatch()

    assert len(Callback.registry.get(button, [])) == 0


def test_callback_unwatch_multiple_callbacks():
    button = Button(label="Test")
    cb1 = button.js_on_click(args=dict(url1="url1"), code="console.log('1');")
    cb2 = button.js_on_click(args=dict(url2="url2"), code="console.log('2');")

    assert len(Callback.registry.get(button, [])) == 2

    cb1.unwatch()

    assert len(Callback.registry.get(button, [])) == 1
    assert cb1 not in Callback.registry[button]
    assert cb2 in Callback.registry[button]

    cb2.unwatch()

    assert len(Callback.registry.get(button, [])) == 0


def test_crossselector_jscallback_skips_missing_value(document, comm):
    widget = CrossSelector(options=['a', 'b', 'c'])
    widget.jscallback(value="console.log('hello world')")

    with pytest.warns(PanelUserWarning, match="value"):
        model = widget.get_root(document, comm)

    assert 'change:value' not in model.js_property_callbacks
    assert 'value' not in model.js_property_callbacks


def test_crossselector_jslink_code_skips_missing_value(document, comm):
    cross = CrossSelector(options=['a', 'b', 'c'])
    other = TextInput()
    cross.jslink(other, code={'value': "console.log('x')"})
    row = Row(cross, other)

    with pytest.warns(PanelUserWarning, match="value"):
        root = row.get_root(document, comm)

    cross_model = cross._models[root.ref['id']][0]
    assert 'change:value' not in cross_model.js_property_callbacks
    assert 'value' not in cross_model.js_property_callbacks


def test_crossselector_jslink_keyword_skips_missing_value(document, comm):
    cross = CrossSelector(options=['a', 'b', 'c'])
    other = TextInput()
    cross.jslink(other, value='value')
    row = Row(cross, other)

    with pytest.warns(PanelUserWarning, match="value"):
        root = row.get_root(document, comm)

    cross_model = cross._models[root.ref['id']][0]
    assert 'change:value' not in cross_model.js_property_callbacks
    assert 'value' not in cross_model.js_property_callbacks


def test_crossselector_jscallback_width_registers(document, comm):
    widget = CrossSelector(options=['a', 'b', 'c'])
    widget.jscallback(width="console.log('width')")

    model = widget.get_root(document, comm)

    assert 'change:width' in model.js_property_callbacks


def test_tabulator_jslink_skips_missing_value(dataframe, document, comm):
    table = Tabulator(value=dataframe)
    other = TextInput()
    table.jslink(other, code={'value': "console.log('tab test')"})
    row = Row(table, other)

    with pytest.warns(PanelUserWarning, match="value"):
        root = row.get_root(document, comm)

    table_model = table._models[root.ref['id']][0]
    assert 'change:value' not in table_model.js_property_callbacks
    assert 'value' not in table_model.js_property_callbacks


def test_tabulator_jscallback_selection_registers_selection_event(dataframe, document, comm):
    table = Tabulator(value=dataframe)
    table.jscallback(selection="console.log('selected')")

    root = table.get_root(document, comm)

    model = table._models[root.ref['id']][0]
    assert 'selection-change' in model.js_event_callbacks


def test_jscallback_python_only_parameter_raises(dataframe, document, comm):
    table = Tabulator(value=dataframe)
    table.jscallback(row_height="console.log('height')")

    with pytest.raises(ValueError, match="only available in Python"):
        table.get_root(document, comm)


class RenamedPane(Reactive):

    selection = param.List(default=[])

    _rename = {'selection': 'indices'}

    def _get_model(self, doc, root=None, parent=None, comm=None):
        model = Div()
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        return model


def test_controls_jslink_tolerates_missing_renamed_property():
    pane = RenamedPane()
    controls = pane.controls(['selection'])

    with pytest.warns(PanelUserWarning, match="non-existent property 'indices'"):
        Row(controls, pane).get_root()


def test_user_jslink_raises_on_missing_renamed_property(monkeypatch):
    monkeypatch.setattr(CallbackGenerator, 'error', True)
    pane = RenamedPane()
    widget = TextInput()
    widget.jslink(pane, value='selection', bidirectional=True)

    with pytest.raises(ValueError, match="non-existent property 'indices'"):
        Row(widget, pane).get_root()


def test_jslink_deduplicates_only_matching_targets_and_parameters():
    source, target, other = TextInput(), TextInput(), TextInput()
    first = source.jslink(target, value='value')
    snapshot = Callback.registry[source]
    source.jslink(target, value='value')
    second = source.jslink(other, value='value')
    third = source.jslink(target, value='value', bidirectional=True)

    assert snapshot == [first]
    assert Callback.registry[source] == [first, second, third]


def test_targetless_callbacks_register_independently():
    source, target = TextInput(), TextInput()
    first = source.jscallback(value='console.log(cb_obj.value)')
    link = source.jslink(target, value='value')
    second = source.jscallback(value='console.log(cb_obj.value)')

    assert Callback.registry[source] == [first, link, second]


def test_unrelated_views_do_not_compare_link_targets(document, comm):
    comparisons = []

    class Target(TextInput):
        def __eq__(self, other):
            comparisons.append(other)
            return self is other

        __hash__ = object.__hash__

    source, target = TextInput(), Target()
    source.jslink(target, value='value')
    row = Row(TextInput())
    root = row.get_root(document, comm)
    comparisons.clear()
    Callback._process_callbacks(row, root, changed=row)

    assert not comparisons


def test_link_to_child_appended_to_layout(document, comm):
    from panel.widgets import IntSlider

    source, target = IntSlider(), IntSlider()
    source.jslink(target, value='value')
    row = Row(source)
    model = row.get_root(document, comm)
    with set_curdoc(document):
        row.append(target)

    ref = model.ref['id']
    assert 'change:value' in source._models[ref][0].js_property_callbacks


def test_appending_unlinked_children_skips_link_processing(document, comm, monkeypatch):
    from panel.widgets import IntSlider

    source, target = IntSlider(), IntSlider()
    source.jslink(target, value='value')
    row = Row(source, target)
    row.get_root(document, comm)
    processed = []
    monkeypatch.setattr(Callback, '_callbacks', {
        k: (lambda *args, cb=cb, **kwargs: processed.append(1) or cb(*args, **kwargs))
        for k, cb in Callback._callbacks.items()
    })
    with set_curdoc(document):
        row.append(Div(text='unlinked'))

    assert not processed


def test_process_callbacks_while_other_session_links(document, comm, monkeypatch):
    source, target, other = TextInput(), TextInput(), TextInput()
    row = Row(source, target)
    root = row.get_root(document, comm)
    link = source.jslink(target, value='value')

    def register_during_lookup():
        other.jslink(target, value='value')
        return target

    monkeypatch.setattr(link, '_target', register_during_lookup)
    Callback._process_callbacks(row, root, changed=row)

    assert other in Callback.registry
    callbacks = root.children[0].js_property_callbacks['change:value']
    assert callbacks[0].args['target'] is root.children[1]


def test_concurrent_jslink_on_shared_source_keeps_all_links():
    n_threads = 8
    for _ in range(50):
        source = TextInput()
        targets = [TextInput() for _ in range(n_threads)]
        barrier = threading.Barrier(n_threads, timeout=5)

        def link(target, source=source, barrier=barrier):
            barrier.wait()
            source.jslink(target, value='value')

        threads = [threading.Thread(target=link, args=(t,)) for t in targets]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        assert len(Callback.registry[source]) == n_threads


def test_widget_jscallback_multiple_specs(document, comm):
    widget = TextInput(value='hi')
    widget.jscallback(value='console.log("value")', visible='console.log("visible")')

    model = widget.get_root(document, comm=comm)

    assert sorted(model.js_property_callbacks) == ['change:value', 'change:visible']
    assert model.js_property_callbacks['change:value'][-1].code == 'try { console.log("value") } catch(err) { console.log(err) }'
    assert model.js_property_callbacks['change:visible'][-1].code == 'try { console.log("visible") } catch(err) { console.log(err) }'


def test_widget_jslink_multiple_code_specs(document, comm):
    source, target = TextInput(value='hi'), TextInput()
    source.jslink(target, code={'value': 'console.log("value")', 'disabled': 'console.log("disabled")'})

    root = Row(source, target).get_root(document, comm=comm)
    src_model, tgt_model = root.children[0], root.children[1]

    assert sorted(src_model.js_property_callbacks) == ['change:disabled', 'change:value']
    assert src_model.js_property_callbacks['change:value'][-1].args['target'] is tgt_model
    assert src_model.js_property_callbacks['change:disabled'][-1].args['target'] is tgt_model
    assert src_model.js_property_callbacks['change:value'][-1].code == 'try { console.log("value") } catch(err) { console.log(err) }'
    assert src_model.js_property_callbacks['change:disabled'][-1].code == 'try { console.log("disabled") } catch(err) { console.log(err) }'


def test_button_jscallback_event_and_property(document, comm):
    button = Button(label='Click')
    button.jscallback(clicks='console.log("clicks")', disabled='console.log("disabled")')

    model = button.get_root(document, comm=comm)

    assert 'button_click' in model.js_event_callbacks
    assert 'change:disabled' in model.js_property_callbacks
    assert model.js_event_callbacks['button_click'][-1].code == 'try { console.log("clicks") } catch(err) { console.log(err) }'
    assert model.js_property_callbacks['change:disabled'][-1].code == 'try { console.log("disabled") } catch(err) { console.log(err) }'


def test_jscallback_empty_code_does_not_raise(document, comm):
    widget = TextInput(value='hi')
    Callback(widget, code={})

    model = widget.get_root(document, comm=comm)

    assert model.js_property_callbacks == {}
    assert model.js_event_callbacks == {}
