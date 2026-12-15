from datetime import date
from fractions import Fraction

import param
import pytest

from bokeh.models import Column as BkColumn, Div as BkDiv

from panel import widgets
from panel.config import config
from panel.interact import interactive
from panel.models import HTML as BkHTML
from panel.pane import HTML, Markdown
from panel.theme import Design
from panel.widgets.widget import _get_min_max_value, fixed


def _recording(cls):
    class Recording(cls):
        def __init__(self, **params):
            self.init_kwargs = dict(params)
            super().__init__(**params)
    return Recording


RecordingDesign = type('RecordingDesign', (Design,), {'component_mapping': {
    cls: _recording(cls) for cls in (widgets.Select, widgets.IntSlider, widgets.FloatSlider, widgets.DiscreteSlider)
}})


def test_fixed_widget_preserves_parameter_reference():
    """A fixed argument must keep the widget object, not resolve its value."""
    source = widgets.ColorPicker(value='#4f4fdf')
    result = fixed(source)
    assert result.value is source
    assert result.param.value.allow_refs is False


def test_interact_accepts_material_widget(panel_ui):
    """Material widgets implement WidgetBase but not the classic Widget class."""
    color = panel_ui.ColorPicker(value='#4f4fdf')
    result = interactive(lambda c: c, c=color)
    assert result._widgets['c'] is color


def test_interact_reuses_markdown_for_strings():
    result = interactive(lambda x: str(x), x='text')
    pane = result._pane
    assert isinstance(pane, Markdown)
    for value in ('logo.png', '<svg></svg>'):
        result._widgets['x'].value = value
        assert result._pane is pane
        assert pane.object == value


def test_interact_preserves_initial_pane_from_wrapper():
    explicit = Markdown('original')

    class Wrapper:
        def __panel__(self):
            return explicit

    result = interactive(lambda x: 'updated' if x else Wrapper(), x=False)
    assert result._pane is explicit
    result._widgets['x'].value = True
    assert explicit.object == 'original'
    assert result._pane is not explicit
    assert result._pane.object == 'updated'


def test_interact_title():
    def test(a):
        return a

    interact_pane = interactive(test, a=False, params={'name': 'Test'})
    html = interact_pane.widget_box[0]
    assert isinstance(html, HTML)
    assert html.object == '<h2>Test</h2>'

def test_boolean_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=False)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Checkbox)
    assert widget.value == False

def test_string_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a='')
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.TextInput)
    assert widget.value == ''

def test_integer_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=1)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 1
    assert widget.start == -1
    assert widget.step == 1
    assert widget.end == 3

def test_tuple_int_range_with_step_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, 2))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 2
    assert widget.start == 0
    assert widget.step == 2
    assert widget.end == 4

def test_tuple_int_range_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 2
    assert widget.start == 0
    assert widget.step == 1
    assert widget.end == 4

def test_tuple_float_range_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, 0.1))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.FloatSlider)
    assert widget.value == 2
    assert widget.start == 0
    assert widget.step == 0.1
    assert widget.end == 4

def test_tuple_float_range_interact_with_default():
    def test(a=3.1):
        return a

    interact_pane = interactive(test, a=(0, 4, 0.1))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.FloatSlider)
    assert widget.value == 3.1
    assert widget.start == 0
    assert widget.step == 0.1
    assert widget.end == 4

def test_tuple_range_interact_with_default_of_different_type():
    def test(a=3.1):
        return a

    interact_pane = interactive(test, a=(0, 4))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.FloatSlider)
    assert widget.value == 3.1
    assert widget.start == 0
    assert widget.end == 4

def test_interact_constructs_resolved_widgets_with_function_defaults():
    with config.set(design=RecordingDesign):
        pane = interactive(lambda x='b', y=3, z=4: x, x=['a', 'b'], y=(0, 10), z=[2, 4, 8])

    for name, expected in [('x', 'b'), ('y', 3), ('z', 4)]:
        widget = pane._widgets[name]
        assert widget.init_kwargs['value'] == expected
        assert widget.value == expected


def test_interact_ignores_invalid_function_default():
    with config.set(design=RecordingDesign):
        pane = interactive(lambda y='bad': y, y=(0, 10))
    widget = pane._widgets['y']
    assert widget.init_kwargs['value'] == 5
    assert widget.value == 5


@pytest.mark.parametrize('abbrev', [(0, 10), [1, 2, 3]], ids=['tuple', 'list'])
def test_interact_evaluates_reference_default_once(abbrev):
    source = widgets.IntSlider(value=1)
    calls = []

    def double(value):
        calls.append(value)
        return value

    ref = param.bind(double, source)
    with config.set(design=RecordingDesign):
        pane = interactive(lambda x=ref: x, x=abbrev)
    assert calls == [1]
    assert pane._widgets['x'].value == 1

    source.value = 2
    assert calls == [1, 2]
    assert pane._widgets['x'].value == 2


def test_interact_evaluates_one_shot_reference_default():
    values = iter([3])
    ref = param.bind(lambda _: next(values), widgets.IntSlider(value=1))
    pane = interactive(lambda x=ref: x, x=(0, 10))
    assert pane._widgets['x'].value == 3


def test_interact_propagates_widget_constructor_errors():
    class Failing(widgets.IntSlider):
        def __init__(self, **params):
            if params.get('value') == 3:
                raise RuntimeError('broken widget')
            super().__init__(**params)

    design = type('FailingDesign', (Design,), {'component_mapping': {widgets.IntSlider: Failing}})
    with config.set(design=design), pytest.raises(RuntimeError, match='broken widget'):
        interactive(lambda x=3: x, x=(0, 10))


def test_interact_generator_options():
    pane = interactive(lambda x='b': x, x=(v for v in 'abc'))
    widget = pane._widgets['x']
    assert widget.options == ['a', 'b', 'c']
    assert widget.value == 'b'


def test_tuple_range_interact_with_step_and_value():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, 1, 0))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 0
    assert widget.start == 0
    assert widget.step == 1
    assert widget.end == 4

def test_tuple_float_range_interact_with_step_and_value():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, .1, 0))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.FloatSlider)
    assert widget.value == 0
    assert widget.start == 0
    assert widget.step == .1
    assert widget.end == 4

def test_tuple_float_range_interact_with_step_and_float_value():
    def test(a, b):
        return a

    interact_pane = interactive(test, a=(-10, 10, 0.1, 2.2), b=(0, 10, 0.1, 3.7))
    assert interact_pane._widgets['a'].value == 2.2
    assert interact_pane._widgets['b'].value == 3.7

def test_tuple_float_range_interact_with_value_off_step():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, .5, 1.3))
    assert interact_pane._widgets['a'].value == 1.5

def test_tuple_int_range_interact_with_value_off_step():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 10, 3, 4))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 3

@pytest.mark.parametrize('args', [(0, 10, 11, 1), (0, 10, 10.5, 0.5), (0, 10, 11, 0.5)])
def test_get_min_max_value_rejects_value_above_max(args):
    with pytest.raises(ValueError, match='value must be between'):
        _get_min_max_value(*args)

def test_get_min_max_value_snaps_near_max():
    assert _get_min_max_value(0, 10, 9.9, 3) == (0, 10, 9)
    assert _get_min_max_value(0, 10, 10, 1) == (0, 10, 10)

def test_get_min_max_value_non_float_real():
    assert _get_min_max_value(0, 1, Fraction(1, 3), Fraction(1, 4)) == (0, 1, Fraction(1, 4))
    assert _get_min_max_value(Fraction(0), Fraction(1), Fraction(4, 5), Fraction(1, 3)) == (0, 1, Fraction(2, 3))

def test_get_min_max_value_non_float_real_out_of_range():
    with pytest.raises(ValueError, match='value must be between'):
        _get_min_max_value(0, 1, Fraction(3, 2), Fraction(1, 4))

def test_get_min_max_value_float_step_has_no_residue():
    assert _get_min_max_value(0, 5, 2.2, 0.1)[2] == 2.2

def test_tuple_range_interact_with_no_step_and_value():
    def test(a):
        return a

    interact_pane = interactive(test, a=(0, 4, None, 0))
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.IntSlider)
    assert widget.value == 0
    assert widget.start == 0
    assert widget.end == 4

def test_numeric_list_interact():
    def test(a):
        return a

    interact_pane = interactive(test, a=[1, 3, 5])
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.DiscreteSlider)
    assert widget.value == 1
    assert widget.options == [1, 3, 5]

def test_string_list_interact():
    def test(a):
        return a

    options = ['A', 'B', 'C']
    interact_pane = interactive(test, a=options)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Select)
    assert widget.value == 'A'
    assert widget.options == options

def test_manual_interact():
    def test(a):
        return a

    interact_pane = interactive(test, params={'manual_update': True}, a=False)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Checkbox)
    assert widget.value == False
    assert isinstance(interact_pane._widgets['manual'], widgets.Button)

def test_interact_updates_panel(document, comm):
    def test(a):
        return a

    interact_pane = interactive(test, a=False)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Checkbox)
    assert widget.value == False

    column = interact_pane.layout.get_root(document, comm=comm)
    assert isinstance(column, BkColumn)
    div = column.children[1].children[0]
    assert div.text == '&lt;pre&gt;False&lt;/pre&gt;'

    widget.value = True
    assert div.text == '&lt;pre&gt;True&lt;/pre&gt;'

def test_interact_replaces_panel(document, comm):
    def test(a):
        return a if a else BkDiv(text='Test')

    interact_pane = interactive(test, a=False)
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Checkbox)
    assert widget.value == False

    column = interact_pane.layout.get_root(document, comm=comm)
    assert isinstance(column, BkColumn)
    div = column.children[1].children[0]
    assert div.text == 'Test'

    widget.value = True
    div = column.children[1].children[0]
    assert div.text == '&lt;pre&gt;True&lt;/pre&gt;'

def test_interact_replaces_model(document, comm):
    def test(a):
        return 'ABC' if a else BkDiv(text='Test')

    interact_pane = interactive(test, a=False)
    pane = interact_pane._pane
    widget = interact_pane._widgets['a']
    assert isinstance(widget, widgets.Checkbox)
    assert widget.value == False

    column = interact_pane.layout.get_root(document, comm=comm)
    assert isinstance(column, BkColumn)
    div = column.children[1].children[0]
    assert isinstance(div, BkDiv)
    assert div.text == 'Test'
    assert pane._models[column.ref['id']][0] is div

    widget.value = True
    new_pane = interact_pane._pane
    assert new_pane is not pane
    new_div = column.children[1].children[0]
    assert isinstance(new_div, BkHTML)
    assert new_div.text.endswith('&lt;p&gt;ABC&lt;/p&gt;\n')
    assert new_pane._models[column.ref['id']][0] is new_div

    interact_pane._cleanup(column)
    assert len(interact_pane._internal_callbacks) == 5


def test_interact_throttled():
    slider_dict = {
        "DateSlider": dict(start=date(2018, 9, 1), end=date(2018, 9, 10)),
        "DateRangeSlider": dict(
            start=date(2018, 9, 1),
            end=date(2018, 9, 10),
            value=(date(2018, 9, 2), date(2018, 9, 4)),
        ),
        "DiscreteSlider": dict(
            options=[0.1, 1, 10, 100],
            value=1,
        ),
        "FloatSlider": dict(start=1, end=10, value=5),
        "IntSlider": dict(start=1, end=10, value=5),
        "IntRangeSlider": dict(start=1, end=10, value=(2, 5)),
        "RangeSlider": dict(start=1, end=10, value=(2, 5)),
    }

    func = lambda x: repr(x)
    throttled = True

    for slider, kwargs in slider_dict.items():
        widget = getattr(widgets, slider)(**kwargs)
        interactive(func, x=widget, throttled=throttled)
