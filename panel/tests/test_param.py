import asyncio
import datetime as dt
import gc
import os
import threading
import typing as t
import weakref

from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import param
import pytest

from bokeh.models import (
    AutocompleteInput as BkAutocompleteInput, Button as BkButton,
    Checkbox as BkCheckbox, Column as BkColumn, Div, MultiSelect,
    RangeSlider as BkRangeSlider, Row as BkRow, Select, Slider, Tabs as BkTabs,
    TextInput, TextInput as BkTextInput, Toggle,
)
from packaging.version import Version

from panel import config
from panel.depends import bind
from panel.io.state import set_curdoc, state
from panel.layout import Column, Row, Tabs
from panel.models import HTML as BkHTML
from panel.pane import (
    HTML, Bokeh, Markdown, Matplotlib, PaneBase, Str, panel,
)
from panel.param import (
    JSONInit, Param, ParamFunction, ParamMethod, ParamRef, Skip,
)
from panel.tests.util import async_wait_until, mpl_available, mpl_figure
from panel.widgets import (
    AutocompleteInput, Button, Checkbox, DatePicker, DatetimeInput,
    EditableFloatSlider, EditableRangeSlider, FloatInput, IntInput, IntSlider,
    LiteralInput, NumberInput, RangeSlider, Tabulator,
)


def Pane(obj, **kwargs):
    return PaneBase.get_pane_type(obj, **kwargs)(obj, **kwargs)


@pytest.mark.parametrize('kind', ['function', 'method', 'refs'])
def test_rx_pane_subscriptions(kind):
    slider = IntInput(value=1)
    cell = param.rx(slider.param.value) * 2
    before = len(slider.param.watchers['value']['value'])
    if kind == 'refs':
        pane = Markdown(refs=bind(lambda x: {'object': str(x)}, cell))
    elif kind == 'method':
        if not hasattr(param.parameterized, 'watch_ref'):
            pytest.skip('Requires Param support for rx dependencies on methods')

        class View(param.Parameterized):
            @param.depends(cell)
            def view(self):
                return str(cell.rx.value)

        pane = ParamMethod(View().view)
    else:
        pane = ParamFunction(bind(str, cell))

    if hasattr(param.parameterized, 'watch_ref'):
        assert len(slider.param.watchers['value']['value']) == before
    slider.value = 3
    assert (pane if kind == 'refs' else pane._pane).object == '6'
    if kind == 'function':
        pane.object = bind(str, slider.param.value)
        slider.value = 4
        assert pane._pane.object == '4'

    pane_ref = weakref.ref(pane)
    del pane
    gc.collect()
    assert pane_ref() is None
    assert len(slider.param.watchers['value']['value']) == before


def test_instantiate_from_class():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test), Param)


def test_instantiate_from_parameter():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test.param.a), Param)


def test_instantiate_from_parameters():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test.param), Param)


def test_instantiate_from_instance():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test()), Param)


def test_instantiate_from_parameter_on_instance():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test().param.a), Param)


def test_instantiate_from_parameters_on_instance():

    class Test(param.Parameterized):

        a = param.Number()

    assert isinstance(Pane(Test().param), Param)


def test_param_pane_repr(document, comm):

    class Test(param.Parameterized):
        pass

    assert repr(Param(Test())) == 'Param(Test)'


def test_param_pane_repr_with_params(document, comm):

    class Test(param.Parameterized):
        a = param.Number()
        b = param.Number()

    assert repr(Param(Test(), parameters=['a'])) == "Param(Test, parameters=['a'])"

    # With a defined name.
    test_pane = Param(Test(), parameters=['a'], name='Another')
    assert repr(test_pane) == "Param(Test, name='Another', parameters=['a'])"


def test_get_root(document, comm):

    class Test(param.Parameterized):
        pass

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 1

    html = model.children[0]
    assert isinstance(html, Div)
    assert html.text == '<b>'+test.name[:-5]+'</b>'


def test_single_param(document, comm):

    class Test(param.Parameterized):
        a = param.Parameter(default=0)

    test = Test()
    test_pane = Param(test.param.a)
    model = test_pane.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 1

    widget = model.children[0]
    assert isinstance(widget, TextInput)
    assert widget.value == '0'


def test_get_root_tabs(document, comm):

    class Test(param.Parameterized):
        pass

    test = Test()
    test_pane = Param(test, expand_layout=Tabs)
    model = test_pane.get_root(document, comm=comm)

    assert isinstance(model, BkTabs)
    assert len(model.tabs) == 1

    box = model.tabs[0].child
    assert isinstance(box, BkColumn)
    assert len(box.children) == 0


def test_number_param(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    slider = model.children[1]
    assert isinstance(slider, Slider)
    assert slider.value == 1.2
    assert slider.start == 0
    assert slider.end == 5
    assert slider.step == 0.1
    assert slider.disabled == False

    # Check changing param value updates widget
    test.a = 3.3
    assert slider.value == 3.3

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.bounds = (0.1, 5.5)
    assert slider.start == 0.1
    assert slider.end == 5.5

    a_param.constant = True
    assert slider.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    a_param.bounds = (-0.1, 3.8)
    test.a = 0.5
    assert slider.value == 3.3
    assert slider.start == 0.1
    assert slider.end == 5.5
    assert slider.disabled == True


def test_boolean_param(document, comm):
    class Test(param.Parameterized):
        a = param.Boolean(default=False)

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    checkbox = model.children[1]
    assert isinstance(checkbox, BkCheckbox)
    assert checkbox.label == 'A'
    assert checkbox.active == False
    assert checkbox.disabled == False

    # Check changing param value updates widget
    test.a = True
    assert checkbox.active == True

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.constant = True
    assert checkbox.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    test.a = False
    assert checkbox.active == True
    assert checkbox.disabled == True


@pytest.mark.parametrize('parameter_type,date_type', [
    (param.DateRange, dt.date),
    (param.DateRange, dt.datetime),
    (param.CalendarDateRange, dt.date),
])
def test_date_range_param_without_default(parameter_type, date_type, document, comm):
    start, end = date_type(2020, 1, 1), date_type(2020, 1, 5)

    class Test(param.Parameterized):
        value = parameter_type(bounds=(start, end))

    obj = Test()
    pane = Param(obj)
    pane.get_root(document, comm=comm)
    slider = pane._widgets['value']
    assert slider.value == (start, end)
    assert obj.value is None

    selected = (date_type(2020, 1, 2), date_type(2020, 1, 4))
    slider.value = selected
    assert obj.value == selected
    obj.value = (start, selected[1])
    assert slider.value == obj.value


@pytest.mark.parametrize('bounds', [None, (None, dt.date(2020, 1, 5)), (dt.date(2020, 1, 1), None)])
def test_date_range_param_without_complete_bounds(bounds):
    class Test(param.Parameterized):
        value = param.DateRange(bounds=bounds)

    obj = Test()
    widget = Param(obj)._widgets['value']
    assert isinstance(widget, LiteralInput)
    assert widget.value is None
    assert obj.value is None


@pytest.mark.parametrize('parameter_type', [param.DateRange, param.CalendarDateRange])
def test_date_range_param_preserves_explicit_default(parameter_type):
    bounds = (dt.date(2020, 1, 1), dt.date(2020, 1, 5))
    selected = (dt.date(2020, 1, 2), dt.date(2020, 1, 4))

    class Test(param.Parameterized):
        value = parameter_type(default=selected, bounds=bounds)

    obj = Test()
    assert Param(obj)._widgets['value'].value == selected
    assert obj.value == selected


def test_date_range_param_preserves_widget_override():
    class Test(param.Parameterized):
        value = param.DateRange(bounds=(dt.date(2020, 1, 1), dt.date(2020, 1, 5)))

    obj = Test()
    widget = Param(obj, widgets={'value': LiteralInput})._widgets['value']
    assert isinstance(widget, LiteralInput)
    assert widget.value is None
    selected = (dt.date(2020, 1, 2), dt.date(2020, 1, 4))
    widget = Param(obj, widgets={'value': {'value': selected}})._widgets['value']
    assert widget.value == selected
    assert obj.value is None


def test_date_range_param_exclusive_bounds_without_default():
    class Test(param.Parameterized):
        value = param.DateRange(
            bounds=(dt.date(2020, 1, 1), dt.date(2020, 1, 5)),
            inclusive_bounds=(False, False),
        )

    obj = Test()
    widget = Param(obj)._widgets['value']
    assert widget.value == obj.param.value.bounds
    assert obj.value is None
    widget.value = (dt.date(2020, 1, 2), dt.date(2020, 1, 4))
    assert obj.value == widget.value


def test_date_range_param_preserves_explicit_none_widget_value():
    class Test(param.Parameterized):
        value = param.DateRange(bounds=(dt.date(2020, 1, 1), dt.date(2020, 1, 5)))

    obj = Test()
    widget = Param(obj, widgets={'value': {'value': None}})._widgets['value']
    assert widget.value is None
    assert obj.value is None


def test_date_range_class_param_without_default():
    class Test(param.Parameterized):
        value = param.DateRange(bounds=(dt.date(2020, 1, 1), dt.date(2020, 1, 5)))

    widget = Param(Test)._widgets['value']
    assert widget.value == Test.param.value.bounds
    assert Test.value is None


def test_date_range_param_soft_bounds_without_default():
    bounds = (dt.date(2020, 1, 1), dt.date(2020, 1, 5))

    class Test(param.Parameterized):
        value = param.DateRange(softbounds=bounds)

    obj = Test()
    widget = Param(obj)._widgets['value']
    assert widget.value == bounds
    assert obj.value is None


def test_date_range_param_preserves_widget_instance():
    from panel.widgets import DateRangeSlider

    class Test(param.Parameterized):
        value = param.DateRange(bounds=(dt.date(2020, 1, 1), dt.date(2020, 1, 5)))

    obj = Test()
    custom = DateRangeSlider(value=None)
    widget = Param(obj, widgets={'value': custom})._widgets['value']
    assert widget is custom
    assert widget.value is None
    assert obj.value is None


def test_range_param(document, comm):
    class Test(param.Parameterized):
        a = param.Range(default=(0.1, 0.5), bounds=(0, 1.1))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    widget = model.children[1]
    assert isinstance(widget, BkRangeSlider)
    assert widget.start == 0
    assert widget.end == 1.1
    assert widget.value == (0.1, 0.5)

    # Check changing param value updates widget
    test.a = (0.2, 0.4)
    assert widget.value == (0.2, 0.4)

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.bounds = (0.1, 0.6)
    assert widget.start == 0.1
    assert widget.end == 0.6
    a_param.constant = True
    assert widget.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    a_param.bounds = (-1, 1)
    test.a = (0.05, 0.2)
    assert widget.value == (0.2, 0.4)
    assert widget.start == 0.1
    assert widget.end == 0.6
    assert widget.disabled == True


def test_integer_param(document, comm):
    class Test(param.Parameterized):
        a = param.Integer(default=2, bounds=(0, 5))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    slider = model.children[1]
    assert isinstance(slider, Slider)
    assert slider.value == 2
    assert slider.start == 0
    assert slider.end == 5
    assert slider.step == 1
    assert slider.disabled == False

    # Check changing param value updates widget
    test.a = 3
    assert slider.value == 3

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.bounds = (1, 6)
    assert slider.start == 1
    assert slider.end == 6

    a_param.constant = True
    assert slider.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    a_param.bounds = (-1, 7)
    test.a = 1
    assert slider.value == 3
    assert slider.start == 1
    assert slider.end == 6
    assert slider.disabled == True


def test_object_selector_param(document, comm):
    class Test(param.Parameterized):
        a: t.Literal[1, 'b', 'c'] = param.Selector(
            default='b', objects=[1, 'b', 'c'])  # type: ignore[assignment, ty:invalid-assignment]

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    select = model.children[1]
    assert isinstance(select, Select)
    assert select.options == [('1','1'), ('b','b'), ('c','c')]
    assert select.value == 'b'
    assert select.disabled == False

    # Check changing param value updates widget
    test.a = 1
    assert select.value == '1'

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.objects = ['c', 'd', 1]
    assert select.options == [('c','c'), ('d','d'), ('1','1')]

    a_param.constant = True
    assert select.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    a_param.objects = [1, 'c', 'd']
    test.a = 'd'
    assert select.value == '1'
    assert select.options == [('c','c'), ('d','d'), ('1','1')]
    assert select.disabled == True


def test_list_selector_param(document, comm):
    class Test(param.Parameterized):
        a = param.ListSelector(default=['b', 1], objects=[1, 'b', 'c'])

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    slider = model.children[1]
    assert isinstance(slider, MultiSelect)
    assert slider.options == ['1', 'b', 'c']
    assert slider.value == ['b', '1']
    assert slider.disabled == False

    # Check changing param value updates widget
    test.a = ['c', 1]
    assert slider.value == ['c', '1']

    # Check changing param attribute updates widget
    a_param = test.param['a']
    a_param.objects = ['c', 'd', 1]
    assert slider.options == ['c', 'd', '1']

    a_param.constant = True
    assert slider.disabled == True

    # Ensure cleanup works
    test_pane._cleanup(model)
    a_param.constant = False
    a_param.objects = [1, 'c', 'd']
    test.a = ['d']
    assert slider.value == ['c', '1']
    assert slider.options == ['c', 'd', '1']
    assert slider.disabled == True


def test_action_param(document, comm):
    class Test(param.Parameterized):
        a = param.Action(default=lambda x: setattr(x, 'b', 2))
        b = param.Number(default=1)

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    button = model.children[1]
    assert isinstance(button, BkButton)

    # Check that the action is actually executed
    pn_button = test_pane.layout[1]
    pn_button.param.trigger('value')

    assert test.b == 2


def test_action_param_triggers_once(document, comm):
    class Test(param.Parameterized):
        a = param.Action(default=lambda x: x.param.trigger('a'))
        b = param.List(default=[])

        @param.depends('a', watch=True)
        def _record_a(self):
            self.b.append(True)

    test = Test()
    test_pane = Param(test)

    pn_button = test_pane.layout[1]
    pn_button._process_event(None)

    assert len(test.b) == 1


def test_number_param_overrides(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=0.1, bounds=(0, 1.1))

    test = Test()
    test_pane = Param(test, widgets={'a': {'value': 0.3, 'start': 0.1, 'end': 1.0}})
    model = test_pane.get_root(document, comm=comm)

    widget = model.children[1]
    assert isinstance(widget, Slider)
    assert widget.start == 0.1
    assert widget.end == 1.
    assert widget.value == 0.3


def test_object_selector_param_overrides(document, comm):
    class Test(param.Parameterized):
        a: t.Literal[1, 'b', 'c'] = param.Selector(
            default='b', objects=[1, 'b', 'c'])  # type: ignore[assignment, ty:invalid-assignment]

    test = Test()
    test_pane = Param(test, widgets={'a': {'options': ['b', 'c'], 'value': 'c'}})
    model = test_pane.get_root(document, comm=comm)

    select = model.children[1]
    assert isinstance(select, Select)
    assert select.options == ['b', 'c']
    assert select.value == 'c'
    assert select.disabled == False


def test_integer_param_exclusive_bounds(document, comm):
    class Test(param.Parameterized):
        a = param.Integer(default=1, bounds=(0, 10), inclusive_bounds=(False, False))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    widget = model.children[1]
    assert isinstance(widget, Slider)
    assert widget.start == 1
    assert widget.end == 9
    assert widget.value == 1
    assert widget.disabled == False

def test_number_param_exclusive_bounds(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1, bounds=(0, 10), inclusive_bounds=(False, False))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    widget = model.children[1]
    assert isinstance(widget, Slider)
    assert widget.start == 0
    assert widget.end == 10
    assert widget.value == 1
    assert widget.disabled == False

    widget.value = 0.1
    assert test.a == 0.1

    widget.value = 0
    assert widget.value == 0.1

    widget.value = 10
    assert widget.value == 0.1

def test_range_param_exclusive_bounds(document, comm):
    class Test(param.Parameterized):
        a = param.Range(default=(1, 9), bounds=(0, 10), inclusive_bounds=(False, False))

    test = Test()
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    widget = model.children[1]
    assert isinstance(widget, BkRangeSlider)
    assert widget.start == 0
    assert widget.end == 10
    assert widget.value == (1, 9)
    assert widget.disabled == False

    widget.value = (0.1, 9.9)
    assert test.a == (0.1, 9.9)

    widget.value = (0, 9.9)
    assert widget.value == (0.1, 9.9)

    widget.value = (0.1, 10)
    assert widget.value == (0.1, 9.9)

def test_number_input_none_support():
    class Test(param.Parameterized) :
        number = param.Number(default=0, allow_None=True)
        none = param.Number(default=None, allow_None=True)

    test_widget = Param(Test())
    assert test_widget[1].value == 0
    assert test_widget[2].value is None


def test_bounded_number_none_default_uses_input_widget(document, comm):
    class Test(param.Parameterized):
        integer = param.Integer(default=None, bounds=(0, 10))
        number = param.Number(default=None, bounds=(0, 5))

    test_pane = Param(Test())
    assert isinstance(test_pane._widgets['integer'], IntInput)
    assert isinstance(test_pane._widgets['number'], FloatInput)
    assert test_pane._widgets['integer'].value is None
    assert test_pane._widgets['integer'].start == 0
    assert test_pane._widgets['integer'].end == 10

    model = test_pane.get_root(document, comm=comm)
    document.add_root(model)
    document.to_json()


def test_explicit_params(document, comm):
    class Test(param.Parameterized):
        a = param.Boolean(default=False)
        b = param.Integer(default=1)

    test = Test()
    test_pane = Param(test, parameters=['a'])
    model = test_pane.get_root(document, comm=comm)

    assert len(model.children) == 2
    assert isinstance(model.children[1], BkCheckbox)


def test_param_name_update(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5))

    test = Test(name='A')
    test_pane = Param(test)

    model = test_pane.get_root(document, comm=comm)
    assert model.children[0].text == '<b>A</b>'

    test_pane.object = Test(name='B')
    assert model.children[0].text == '<b>B</b>'


def test_param_precedence(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5))

    test = Test()
    test_pane = Param(test)

    # Check changing precedence attribute hides and shows widget
    a_param = test.param['a']
    a_param.precedence = -1
    assert test_pane._widgets['a'] not in test_pane._widget_box.objects

    a_param.precedence = 1
    assert test_pane._widgets['a'] in test_pane._widget_box.objects

    a_param.precedence = None
    assert test_pane._widgets['a'] in test_pane._widget_box.objects


def test_param_precedence_unpacked_widget():
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5))

    test = Test()
    widget = panel(test.param.a)
    assert widget.visible

    test.param.a.precedence = -1
    assert not widget.visible

    test.param.a.precedence = 1
    assert widget.visible

    test.param.a.precedence = -1
    test.param.a.precedence = None
    assert widget.visible


def test_param_precedence_preserves_user_visible():
    class Test(param.Parameterized):
        a = param.Number(default=1.2)

    test = Test()
    widget = panel(test.param.a)
    widget.visible = False

    test.param.a.precedence = 2
    assert not widget.visible

    test.param.a.precedence = -1
    test.param.a.precedence = 1
    assert not widget.visible

    widget.visible = True
    test.param.a.precedence = -1
    assert not widget.visible
    test.param.a.precedence = 1
    assert widget.visible


def test_hide_constant(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), constant=True)

    test = Test()
    test_pane = Param(test, parameters=['a'], hide_constant=True)
    model = test_pane.get_root(document, comm=comm)

    slider = model.children[1]
    assert not slider.visible

    test.param.a.constant = False

    assert slider.visible


def test_param_label(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), label='A')
        b = param.Action(label='B')

    test = Test()
    test_pane = Param(test)

    # Check updating label changes widget name
    a_param = test.param['a']
    a_param.label = 'B'
    assert test_pane._widgets['a'].name == 'B'

    b_param = test.param['b']
    b_param.label = 'C'
    assert test_pane._widgets['b'].name == 'C'


def test_param_widget_type(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), label='A')
        b = param.Number(default=1.2, bounds=(0, 5), label='B')

    test = Test()
    test_pane = Param(test, widgets={'b': {'widget_type': EditableFloatSlider}})


    # Check that b is displayed with an EditableFloatSlider
    wa = test_pane._widgets['a']
    wb = test_pane._widgets['b']
    assert not isinstance(wa, EditableFloatSlider)
    assert isinstance(wb, EditableFloatSlider)
    assert wb.value == 1.2
    assert (wb.fixed_start, wb.fixed_end) == (0, 5)
    assert wb.label == 'B'


def test_param_throttled(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), label='A')
        b = param.Number(default=1.2, bounds=(0, 5), label='B')

    test = Test()
    try:
        param.parameterized.warnings_as_exceptions = True
        test_pane = Param(test, widgets={'b': {'throttled': True}})
    finally:
        param.parameterized.warnings_as_exceptions = False

    model = test_pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    _, ma, mb = model.children

    ma.value = 1
    assert ma.value == 1
    assert ma.value_throttled == 1.2
    assert test.a == 1

    test.a = 2
    assert ma.value == 2
    assert ma.value_throttled == 1.2
    assert test.a == 2

    # `test.b` is linked to `mb.value_throttled` instead of `mb.value` when throttled
    test_pane._widgets['b']._process_events({'value_throttled': 3})
    assert mb.value != 3
    assert test.b == 3

    mb.value = 4
    assert test.b == 3
    assert mb.value == 4

    test.b = 5
    assert mb.value == 5
    assert test_pane._widgets['b'].value == 5
    assert test_pane._widgets['b'].value_throttled == 5


def test_param_onkeyup(document, comm):
    class Test(param.Parameterized):
        a = param.String(default='1.2', label='A')
        b = param.String(default='1.2', label='B')

    test = Test()
    try:
        param.parameterized.warnings_as_exceptions = True
        test_pane = Param(test, widgets={'b': {'onkeyup': True}})
    finally:
        param.parameterized.warnings_as_exceptions = False

    model = test_pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    _, ma, mb = model.children

    ma.value = '1'
    assert ma.value == '1'
    assert ma.value_input == '1.2'
    assert test.a == '1'

    test.a = '2'
    assert ma.value == '2'
    assert ma.value_input == '2'
    assert test.a == '2'

    # `test.b` is linked to `mb.value_input` instead of `mb.value` when onkeyup
    test_pane._widgets['b']._process_events({'value_input': '3'})
    assert mb.value != '3'
    assert test.b == '3'

    mb.value = '4'
    assert test.b == '3'
    assert mb.value == '4'


def test_param_event_parameter(document, comm):

    l = []
    class Test(param.Parameterized):
        e = param.Event()

        @param.depends('e', watch=True)
        def incr(self):
            l.append(1)

    test = Test()
    test_pane = Param(test)

    test_pane._widgets['e']._process_event({'clicks': 1})

    # Check that a watcher was set on the button that depends on e
    assert l == [1]


def test_param_precedence_ordering(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), precedence=-1)
        b = param.Boolean(default=True, precedence=1)

    test = Test()
    test_pane = Param(test)

    # Check changing precedence attribute hides and shows widget
    a_param = test.param['a']
    a_param.precedence = 2
    assert test_pane._widget_box.objects == [test_pane._widgets[w] for w in ('_title', 'b', 'a')]

    a_param.precedence = 1
    assert test_pane._widget_box.objects == [test_pane._widgets[w] for w in ('_title', 'a', 'b')]


def test_param_step(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1.2, bounds=(0, 5), step=0.1)

    test = Test()
    test_pane = Param(test)
    assert test_pane._widgets['a'].step == 0.1

    a_param = test.param['a']
    a_param.step = 0.25
    assert test_pane._widgets['a'].step == 0.25


def test_replace_param_object(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10))

    pane = Param()

    model = pane.get_root(document, comm=comm)

    assert model.children == []

    pane.object = Test()

    assert len(model.children) == 2
    title, widget = model.children

    assert isinstance(title, Div)
    assert title.text == '<b>Test</b>'

    assert isinstance(widget, Slider)
    assert widget.start == 0
    assert widget.end == 10

    # Check when object is from parameters
    pane.object = Test().param

    assert len(model.children) == 2
    title, widget = model.children

    assert isinstance(title, Div)
    assert title.text == '<b>Test</b>'

    assert isinstance(widget, Slider)
    assert widget.start == 0
    assert widget.end == 10

    # Check when object is None
    pane.object = None

    assert len(model.children) == 0


def test_set_name(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10))
        b = param.String(default='A')

    pane = Param(Test(), name='First')

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    title, slider, text = model.children
    assert isinstance(title, Div)
    # Check setting name displays in as a title
    assert title.text == '<b>First</b>'
    assert isinstance(slider, Slider)
    assert isinstance(text, TextInput)

    pane.name = 'Second'

    assert len(model.children) == 3
    title, _, _ = model.children
    assert isinstance(title, Div)
    # Check the title updates with name
    assert title.text == '<b>Second</b>'


def test_set_parameters(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10))
        b = param.String(default='A')

    pane = Param(Test())

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    title, slider, text = model.children
    assert isinstance(title, Div)
    assert isinstance(slider, Slider)
    assert isinstance(text, TextInput)

    pane.parameters = ['b']

    assert len(model.children) == 2
    title, text = model.children
    assert isinstance(title, Div)
    assert isinstance(text, TextInput)


def test_trigger_parameters(document, comm):
    class Test(param.Parameterized):
        a = param.ListSelector(objects=[1,2,3,4], default=list())

    t = Test()
    t.a.append(4)

    pane = Param(t.param.a)

    t.a.append(1)
    t.param.trigger('a')

    assert pane[0].value == [4, 1]


def test_set_display_threshold(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10), precedence=1)
        b = param.String(default='A', precedence=2)

    pane = Param(Test())

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    title, slider, text = model.children
    assert isinstance(title, Div)
    assert isinstance(slider, Slider)
    assert isinstance(text, TextInput)

    pane.display_threshold = 1.5

    assert len(model.children) == 2
    title, text = model.children
    assert isinstance(title, Div)
    assert isinstance(text, TextInput)


def test_set_widgets(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=1, bounds=(0, 10), precedence=1)
        b = param.String(default='A', precedence=2)

    pane = Param(Test())

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 3
    title, slider, text = model.children
    assert isinstance(title, Div)
    assert isinstance(slider, Slider)
    assert isinstance(text, TextInput)

    pane.widgets = {'a': LiteralInput(value=1, type=(float, int))}

    assert len(model.children) == 3
    title, number, text = model.children
    assert isinstance(title, Div)
    assert isinstance(number, TextInput)
    assert isinstance(text, TextInput)

    pane.widgets = {'a': {'height':100}}

    assert len(model.children) == 3
    title, number, text = model.children
    assert isinstance(title, Div)
    assert isinstance(number, Slider)
    assert number.height == 100
    assert isinstance(text, TextInput)

    pane.widgets = {'a': {'type': LiteralInput, 'height':100}}

    assert len(model.children) == 3
    title, number, text = model.children
    assert isinstance(title, Div)
    assert isinstance(number, TextInput)
    assert number.height == 100
    assert isinstance(text, TextInput)


def test_set_widgets_throttled(document, comm):
    class Test(param.Parameterized):
        a = param.Number(default=0, bounds=(0, 10), precedence=1)

    test = Test()
    pane = Param(test)
    model = pane.get_root(document, comm=comm)

    pane.widgets = {"a": {"throttled": False}}
    assert len(model.children) == 2
    _, number = model.children

    number.value = 1
    assert number.value == 1
    assert number.value_throttled != 1
    assert test.a == 1

    test.a = 2
    assert number.value == 2
    assert number.value_throttled != 2
    assert test.a == 2

    # By setting throttled to true,
    # `test.a` is linked to `number.value_throttled`
    # instead of `number.value`.
    pane.widgets = {"a": {"throttled": True}}
    assert len(model.children) == 2
    _, number = model.children

    pane._widgets['a']._process_events({'value_throttled': 3})
    assert number.value != 3
    assert test.a == 3

    number.value = 4
    assert test.a == 3
    assert number.value == 4

    test.a = 5
    assert number.value == 5
    assert pane._widgets['a'].value == 5
    assert pane._widgets['a'].value_throttled == 5


def test_set_show_name(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10))

    pane = Param(Test())

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 2
    title, widget = model.children
    assert isinstance(title, Div)
    assert isinstance(widget, Slider)

    pane.show_name = False

    assert len(model.children) == 1
    assert isinstance(model.children[0], Slider)


def test_set_show_labels(document, comm):
    class Test(param.Parameterized):
        a = param.Number(bounds=(0, 10))

    pane = Param(Test())

    model = pane.get_root(document, comm=comm)

    assert len(model.children) == 2
    title, widget = model.children
    assert isinstance(title, Div)
    assert isinstance(widget, Slider)
    assert widget.title == 'A'

    pane.show_labels = False

    assert len(model.children) == 2
    assert isinstance(model.children[1], Slider)
    assert model.children[1].title == ''


def test_expand_param_subobject(document, comm):
    class Test(param.Parameterized):
        a = param.Parameter()

    test = Test(a=Test(name='Nested'))
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    toggle = model.children[1].children[1]
    assert isinstance(toggle, Toggle)

    # Expand subpane
    test_pane._widgets['a'][1].value = True
    assert len(model.children) == 3
    _, _, subpanel = test_pane.layout.objects
    col = model.children[2]
    assert isinstance(col, BkColumn)
    assert isinstance(col, BkColumn)
    assert len(col.children) == 2
    div, widget = col.children
    assert div.text == '<b>Nested</b>'
    assert isinstance(widget, BkTextInput)

    # Collapse subpanel
    test_pane._widgets['a'][1].value = False
    assert len(model.children) == 2


def test_switch_param_subobject(document, comm):
    class Test(param.Parameterized):
        a: t.Any = param.Selector()  # type: ignore[assignment, ty:invalid-assignment]

    o1 = Test(name='Subobject 1')
    o2 = Test(name='Subobject 2')
    Test.param['a'].objects = [o1, o2, 3]
    test = Test(a=o1, name='Nested')
    test_pane = Param(test)
    model = test_pane.get_root(document, comm=comm)

    toggle = model.children[1].children[1]
    assert isinstance(toggle, Toggle)

    # Expand subpane
    test_pane._widgets['a'][1].value = True
    assert len(model.children) == 3
    _, _, subpanel = test_pane.layout.objects
    col = model.children[2]
    assert isinstance(col, BkColumn)
    assert len(col.children) == 2
    div, row = col.children
    assert div.text == '<b>Subobject 1</b>'
    assert isinstance(row.children[0], Select)

    # Switch subobject
    test_pane._widgets['a'][0].value = o2
    _, _, subpanel = test_pane.layout.objects
    col = model.children[2]
    assert isinstance(col, BkColumn)
    assert len(col.children) == 2
    div, row = col.children
    assert div.text == '<b>Subobject 2</b>'
    assert isinstance(row.children[0], Select)

    # Collapse subpanel
    test_pane._widgets['a'][1].value = False
    assert len(model.children) == 2
    assert subpanel._models == {}


def test_expand_param_subobject_into_row(document, comm):
    class Test(param.Parameterized):
        a = param.Parameter()

    test = Test(a=Test(name='Nested'))
    row = Row()
    test_pane = Param(test, expand_layout=row)
    layout = Row(test_pane, row)
    model = layout.get_root(document, comm=comm)

    toggle = model.children[0].children[1].children[1]
    assert isinstance(toggle, Toggle)

    # Expand subpane
    test_pane._widgets['a'][1].value = True
    assert len(model.children) == 2
    subpanel = row.objects[0]
    row = model.children[1]
    assert isinstance(row, BkRow)
    assert len(row.children) == 1
    box = row.children[0]
    assert isinstance(box, BkColumn)
    assert len(box.children) == 2
    div, widget = box.children
    assert div.text == '<b>Nested</b>'
    assert isinstance(widget, BkTextInput)

    # Collapse subpanel
    test_pane._widgets['a'][1].value = False
    assert len(row.children) == 0
    assert subpanel._models == {}


def test_expand_param_subobject_expand(document, comm):
    class Test(param.Parameterized):
        a = param.Parameter()

    test = Test(a=Test(name='Nested'))
    test_pane = Param(test, expand=True, expand_button=True)
    model = test_pane.get_root(document, comm=comm)

    toggle = model.children[1].children[1]
    assert isinstance(toggle, Toggle)

    # Expand subpane
    assert len(model.children) == 3
    _, _, subpanel = test_pane.layout.objects
    col = model.children[2]
    assert isinstance(col, BkColumn)
    assert len(col.children) == 2
    div, widget = col.children
    assert div.text == '<b>Nested</b>'
    assert isinstance(widget, BkTextInput)

    # Collapse subpanel
    test_pane._widgets['a'][1].value = False
    assert len(model.children) == 2
    assert subpanel._models == {}


def test_param_subobject_expand_no_toggle(document, comm):
    class Test(param.Parameterized):
        a = param.Parameter()

    test = Test(a=Test(name='Nested'))
    test_pane = Param(test, expand=True,
                     expand_button=False)
    model = test_pane.get_root(document, comm=comm)

    # Assert no toggle was added
    assert len(model.children) == 3

    # Expand subpane
    _, _, subpanel = test_pane.layout.objects
    div, widget = model.children[2].children
    assert div.text == '<b>Nested</b>'
    assert isinstance(widget, BkTextInput)


def test_expand_param_subobject_tabs(document, comm):
    class Test(param.Parameterized):
        abc = param.Parameter()

    test = Test(abc=Test(name='Nested'), name='A')
    test_pane = Param(test, expand_layout=Tabs)
    model = test_pane.get_root(document, comm=comm)

    toggle = model.tabs[0].child.children[0].children[1]
    assert isinstance(toggle, Toggle)

    # Expand subpanel
    test_pane._widgets['abc'][1].value = True
    assert len(model.tabs) == 2
    _, subpanel = test_pane.layout.objects
    subtabs = model.tabs[1].child
    assert model.tabs[1].title == 'Abc'
    assert isinstance(subtabs, BkTabs)
    assert len(subtabs.tabs) == 1
    assert subtabs.tabs[0].title == 'Nested'

    box = subtabs.tabs[0].child
    assert isinstance(box, BkColumn)
    assert len(box.children) == 1
    widget = box.children[0]
    assert isinstance(widget, BkTextInput)

    # Collapse subpanel
    test_pane._widgets['abc'][1].value = False
    assert len(model.tabs) == 1


def test_param_js_callbacks(document, comm):
    class JsButton(param.Parameterized):
        param_btn = param.Action(default=lambda self: print('Action Python Response'), label='Action')  # noqa: T201

    param_button = Param(JsButton())
    code = "console.log('Action button clicked')"
    param_button[1].js_on_click(code=code)

    model = param_button.get_root(document, comm=comm)

    button = model.children[1]
    assert len(button.js_event_callbacks) == 1
    callbacks = button.js_event_callbacks
    assert 'button_click' in callbacks
    assert len(callbacks['button_click']) == 1
    assert code in callbacks['button_click'][0].code


def test_param_calendar_date_mapping():

    class Test(param.Parameterized):

        a = param.CalendarDate()

    assert isinstance(Param(Test().param).layout[1], DatePicker)


def test_param_date_mapping():

    class Test(param.Parameterized):

        a = param.Date()

    assert isinstance(Param(Test().param).layout[1], DatetimeInput)


def test_param_dataframe_like_mapping():
    df = pd.DataFrame({'a': [1, 2]})

    class Test(param.Parameterized):

        a = param.DataFrameLike(default=df)

    widget = Param(Test().param).layout[1]
    assert isinstance(widget, Tabulator)
    assert widget.value.equals(df)


class View(param.Parameterized):

    a = param.Integer(default=0)

    b: t.Any = param.Parameter()  # type: ignore[assignment, ty:invalid-assignment]

    @param.depends('a')
    def view(self):
        return Div(text=str(int(self.a)))

    @param.depends('b.param')
    def subobject_view(self):
        return Div(text=str(int(self.b.a)))

    @param.depends('a')
    def mpl_view(self):
        return mpl_figure()

    @param.depends('a')
    def mixed_view(self):
        return self.view() if (self.a % 2) else self.mpl_view()


def test_get_param_function_pane_type():
    test = View()

    def view(a):
        return Div(text=str(int(a)))

    assert PaneBase.get_pane_type(view) is not ParamFunction
    assert PaneBase.get_pane_type(param.depends(test.param.a)(view)) is ParamFunction


@pytest.mark.parametrize('rendered', [False, True])
def test_discarded_param_functions_stop_watching(document, rendered):
    source = View()
    calls = []
    panes = []
    column = Column()
    if rendered:
        document.add_root(column.get_root(document))

    def view(value):
        calls.append(value)
        return str(value)

    for _ in range(5):
        column[:] = [panel(bind(view, source.param.a))]
        panes.append(weakref.ref(column[0]))
    column.clear()
    gc.collect()

    assert all(ref() is None for ref in panes)
    assert not source.param.watchers['a']['value']
    calls.clear()
    source.a = 1
    assert calls == []


def test_param_function_watches_multiple_owners_while_alive(document):
    left, right = View(), View()
    column = Column(bind(lambda a, b: str(a + b), left.param.a, right.param.a))
    document.add_root(column.get_root(document))
    gc.collect()
    left.a = 1
    assert column[0].current_pane.object == '1'

    pane = column.pop(0)
    gc.collect()
    right.a = 2
    assert pane.current_pane.object == '3'

    del pane
    gc.collect()
    assert not left.param.watchers['a']['value']
    assert not right.param.watchers['a']['value']


def test_discarded_param_function_releases_mixed_inputs():
    left, right = View(a=1), View(a=2)
    cell = left.param.a.rx() * 2
    pane = ParamFunction(bind(lambda a, b: str(a + b), cell, right.param.a))
    right.a = 3
    assert pane.current_pane.object == '5'

    pane_ref = weakref.ref(pane)
    del pane
    gc.collect()
    assert pane_ref() is None
    assert not right.param.watchers['a']['value']

    cell_ref = weakref.ref(cell)
    del cell
    gc.collect()
    assert cell_ref() is None
    assert not left.param.watchers['a']['value']


def test_param_ref_rebind_to_class_parameter():
    class Source(param.Parameterized):
        value = param.String('class')

    source = Source(value='instance')
    pane = ParamRef(source.param.value)
    pane.object = Source.param.value
    assert not source.param.watchers['value']['value']
    Source.value = 'updated'
    assert pane.current_pane.object == 'updated'

    del pane
    gc.collect()
    assert not Source.param.value.watchers['value']


def test_discarded_reactive_expr_releases_param_function():
    source = View()
    expr = source.param.a.rx() + 1
    layout = panel(expr, show_widgets=False)
    pane_ref = weakref.ref(layout[0])
    del layout
    gc.collect()

    assert pane_ref() is None
    source.a = 1
    assert expr.rx.value == 2


def test_param_function_does_not_root_its_owner():
    source = View()
    source.b = panel(bind(str, source.param.a))
    source_ref = weakref.ref(source)
    del source
    gc.collect()

    assert source_ref() is None


def test_param_function_pane(document, comm):
    test = View()

    @param.depends(test.param.a)
    def view(a):
        return Div(text=str(int(a)))

    pane = panel(view)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Bokeh)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    assert pane._models[row.ref['id']][0] is row
    assert isinstance(model, Div)
    assert model.text == '0'

    # Update pane
    test.a = 5
    new_model = row.children[0]
    assert inner_pane is pane._pane
    assert new_model.text == '5'
    assert pane._models[row.ref['id']][0] is row

    # Cleanup pane
    pane._cleanup(row)
    assert pane._models == {}
    assert inner_pane._models == {}


def test_param_function_inner_pane_uses_configured_design():
    from panel.theme import Material

    with config.set(design=Material):
        pane = ParamFunction(lambda: Div(text='blah'))
        assert isinstance(pane._pane._design, Material)


def test_param_function_inner_pane_inherits_explicit_design():
    from panel.theme import Material

    pane = ParamFunction(lambda: Div(text='blah'), design=Material)
    assert isinstance(pane._pane._design, Material)


def test_param_function_inner_pane_inherits_design_opt_out():
    from panel.theme import Material
    from panel.theme.native import Native

    with config.set(design=Material):
        pane = ParamFunction(lambda: Div(text='blah'), design=None)
        assert isinstance(pane._pane._design, Native)


def test_resolve_param_function_pane_when_defer_load(document, comm):
    def view():
        return Div(text='blah')

    panel(view, defer_load=True)


def test_param_function_pane_defer_load(document, comm):
    test = View()

    @param.depends(test.param.a)
    def view(a):
        return Div(text=str(int(a)))

    pane = panel(view, defer_load=True)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Str)

    # Ensure pane thinks page is not loaded
    state._loaded[document] = False

    # Create pane
    with set_curdoc(document):
        row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    assert pane._models[row.ref['id']][0] is row
    assert isinstance(model, BkHTML)
    assert model.text == '&lt;pre&gt; &lt;/pre&gt;'

    # Test on_load
    state._on_load(document)
    model = row.children[0]
    assert isinstance(model, Div)
    assert model.text == '0'

    # Cleanup pane
    pane._cleanup(row)
    assert pane._models == {}
    assert inner_pane._models == {}

class ParameterizedMock(param.Parameterized):
        run = param.Event()

        @param.depends("run")
        def click_view(self):
            return "click..."

def test_param_function_pane_config_defer_load():
    # When
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.defer_load == config.defer_load

    # When
    config.defer_load = not config.defer_load
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.defer_load == config.defer_load

    # When
    config.defer_load = not config.defer_load
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.defer_load == config.defer_load

    # Clean Up
    config.defer_load = config.param.defer_load.default

def test_param_function_pane_config_loading_indicator():
    # When
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.loading_indicator==config.loading_indicator

    # When
    config.loading_indicator=not config.loading_indicator
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.loading_indicator==config.loading_indicator

    # When
    config.loading_indicator=not config.loading_indicator
    app = ParameterizedMock()
    test = ParamMethod(app.click_view)
    # Then
    assert test.loading_indicator==config.loading_indicator

    # Clean Up
    config.loading_indicator=config.param.loading_indicator.default

def test_param_function_pane_update(document, comm):
    test = View()

    objs = {
        0: HTML("012"),
        1: HTML("123")
    }

    @param.depends(test.param.a)
    def view(a):
        return objs[a]

    pane = panel(view)
    inner_pane = pane._pane
    assert inner_pane is objs[0]
    assert inner_pane.object is objs[0].object
    assert not pane._internal

    test.a = 1

    assert pane._pane is not inner_pane
    assert not pane._internal

    objs[0].param.watch(print, ['object'])

    test.a = 0

    assert pane._pane is inner_pane
    assert not pane._internal


def test_get_param_method_pane_type():
    assert PaneBase.get_pane_type(View().view) is ParamMethod


def test_param_method_pane(document, comm):
    test = View()
    pane = panel(test.view)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Bokeh)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    assert pane._models[row.ref['id']][0] is row
    assert isinstance(model, Div)
    assert model.text == '0'

    # Update pane
    test.a = 5
    new_model = row.children[0]
    assert inner_pane is pane._pane
    assert new_model.text == '5'
    assert pane._models[row.ref['id']][0] is row

    # Cleanup pane
    pane._cleanup(row)
    assert pane._models == {}
    assert inner_pane._models == {}


@pytest.mark.skipif(not hasattr(param.parameterized, 'watch_ref'), reason='Requires rx dependencies on methods')
def test_param_method_relinks_nested_dependencies_with_rx():
    slider = IntInput(value=5)
    expr = slider.param.value.rx() * 10
    calls = []

    class Outer(param.Parameterized):
        sub = param.ClassSelector(class_=View)

        @param.depends('sub', 'sub.a', expr)
        def view(self):
            calls.append((self.sub.a, expr.rx.value))
            return f'{self.sub.a}: {expr.rx.value}'

    source = Outer(sub=View(a=1))
    before = len(slider.param.watchers['value']['value'])
    pane = panel(source.view, loading_indicator=True)
    for value in (10, 30):
        old = source.sub
        scaled = slider.value * 10
        calls.clear()
        source.sub = View(a=value)
        source.sub.a += 1
        assert pane.current_pane.object == f'{value+1}: {scaled}'
        old.a += 1
        slider.value += 1
        assert pane.current_pane.object == f'{value+1}: {scaled+10}'
        assert calls == [(value, scaled), (value+1, scaled), (value+1, scaled+10)]
        assert not old.param.watchers['a']['value']
        assert len(slider.param.watchers['value']['value']) == before
        (widget, link), = _loading_links(pane)
        assert widget is slider
        assert link.properties == {'value': 'loading'}


@pytest.mark.parametrize('dependency', ['sub.a', 'sub.a:bounds'])
def test_param_method_detaches_missing_owner(dependency):
    calls = []

    class Outer(param.Parameterized):
        sub = param.ClassSelector(class_=View, allow_None=True)

        @param.depends('sub', dependency)
        def view(self):
            value = self.sub.a if self.sub is not None else None
            calls.append(value)
            return str(value)

    old = View(a=1)
    source = Outer(sub=old)
    pane = ParamMethod(source.view, loading_indicator=False)
    watchers = source.param.watchers['sub']['value'].copy()
    source.sub = None
    old.a = 2
    old.param.a.bounds = (0, 5)
    assert calls == [1, None]
    ref = weakref.ref(old)
    del old
    gc.collect()
    assert ref() is None

    source.sub = View(a=3)
    source.sub.a = 4
    source.sub.param.a.bounds = (0, 6)
    assert calls == [1, None, 3, 4]
    assert pane.current_pane.object == '4'
    assert source.param.watchers['sub']['value'] == watchers


@pytest.mark.skipif(not hasattr(param.parameterized, 'watch_ref'), reason='Requires rx dependencies on methods')
@pytest.mark.parametrize('dependency', ['sub.a', 'sub.a:bounds'])
def test_param_method_relinks_nested_rx_with_missing_owner(dependency):
    slider = IntInput(value=5)
    expr = slider.param.value.rx() * 10

    class Outer(param.Parameterized):
        sub = param.ClassSelector(class_=View, allow_None=True)

        @param.depends('sub', dependency, expr)
        def view(self):
            value = self.sub.a if self.sub is not None else None
            return f'{value}: {expr.rx.value}'

    source = Outer(sub=View(a=1))
    pane = panel(source.view, loading_indicator=True)
    source.sub = None
    assert pane.current_pane.object == 'None: 50'
    (widget, link), = _loading_links(pane)
    assert widget is slider
    assert link.properties == {'value': 'loading'}
    slider.value = 6
    assert pane.current_pane.object == 'None: 60'
    source.sub = View(a=3)
    assert pane.current_pane.object == '3: 60'


@pytest.mark.skipif(not hasattr(param.parameterized, 'watch_ref'), reason='Requires rx dependencies on methods')
def test_param_method_relinks_nested_method_switching_to_rx():
    slider = IntInput(value=5)
    expr = slider.param.value.rx() * 10
    calls = []

    class Plain(param.Parameterized):
        x = param.Integer(1)

        @param.depends('x')
        def helper(self):
            return self.x

    class WithRx(Plain):
        @param.depends(expr)
        def helper(self):
            return expr.rx.value

    class Outer(param.Parameterized):
        sub = param.ClassSelector(class_=Plain)

        @param.depends('sub', 'sub.helper')
        def view(self):
            value = self.sub.helper()
            calls.append(value)
            return str(value)

    old = Plain()
    source = Outer(sub=old)
    pane = panel(source.view, loading_indicator=True)
    source.sub = WithRx()
    (widget, link), = _loading_links(pane)
    assert widget is slider
    assert link.properties == {'value': 'loading'}
    old.x = 2
    slider.value = 6
    source.sub = Plain(x=3)
    slider.value = 7
    source.sub.x = 4
    assert calls == [1, 50, 60, 3, 4]
    assert pane.current_pane.object == '4'
    assert not old.param.watchers['x']['value']


def test_discarded_param_method_unwatches_nested_dependencies():
    old, new = View(), View()
    source = View(b=old)
    pane = panel(source.subobject_view)
    source.b = new
    assert not old.param.watchers['a']['value']
    new.a = 1
    assert pane.current_pane.object.text == '1'

    pane_ref = weakref.ref(pane)
    del pane
    gc.collect()
    assert pane_ref() is None
    assert not source.param.watchers['b']['value']
    assert not new.param.watchers['a']['value']


def test_param_method_pane_subobject(document, comm):
    subobject = View(name='Nested', a=42)
    test = View(b=subobject)
    pane = panel(test.subobject_view)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Bokeh)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    assert isinstance(model, Div)
    assert model.text == '42'

    # Ensure that subobject is being watched
    watchers = pane._internal_callbacks
    assert any(w.inst is subobject for w in watchers)
    assert pane._models[row.ref['id']][0] is row

    # Ensure that switching the subobject triggers update in watchers
    new_subobject = View(name='Nested', a=42)
    test.b = new_subobject
    assert pane._models[row.ref['id']][0] is row
    watchers = pane._internal_callbacks
    assert not any(w.inst is subobject for w in watchers)
    assert any(w.inst is new_subobject for w in watchers)

    # Cleanup pane
    pane._cleanup(row)
    assert pane._models == {}
    assert inner_pane._models == {}


@mpl_available
def test_param_method_pane_mpl(document, comm):
    test = View()
    pane = panel(test.mpl_view)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Matplotlib)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    assert pane._models[row.ref['id']][0] is row
    text = model.text

    # Update pane
    test.a = 5
    new_model = row.children[0]
    assert inner_pane is pane._pane
    assert new_model is model
    assert new_model.text != text
    assert pane._models[row.ref['id']][0] is row

    # Cleanup pane
    pane._cleanup(row)
    assert pane._models == {}
    assert inner_pane._models == {}


@mpl_available
def test_param_method_pane_changing_type(document, comm):
    test = View()
    pane = panel(test.mixed_view)
    inner_pane = pane._pane
    assert isinstance(inner_pane, Matplotlib)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkColumn)
    assert len(row.children) == 1
    model = row.children[0]
    text = model.text
    assert text.startswith('&lt;img src=')

    # Update pane
    test.a = 5
    new_model = row.children[0]
    new_pane = pane._pane
    assert isinstance(new_pane, Bokeh)
    assert isinstance(new_model, Div)
    assert new_model.text != text

    # Cleanup pane
    new_pane._cleanup(row)
    assert new_pane._models == {}


def test_jsoninit_class_from_env_var():
    os.environ['PARAM_JSON_INIT'] = '{"a": 1}'

    json_init = JSONInit()

    class Test(param.Parameterized):
        a = param.Integer()

    json_init(Test)

    assert Test.a == 1
    del os.environ['PARAM_JSON_INIT']


def test_jsoninit_instance_from_env_var():
    os.environ['PARAM_JSON_INIT'] = '{"a": 2}'

    json_init = JSONInit()

    class Test(param.Parameterized):
        a = param.Integer()

    test = Test()
    json_init(test)

    assert test.a == 2
    del os.environ['PARAM_JSON_INIT']

def test_change_object_and_keep_parameters():
    """Test that https://github.com/holoviz/panel/issues/1581 is solved"""
    # Given
    class TextModel(param.Parameterized):
        text = param.String()
        param2 = param.String()

    class TextView(param.Parameterized):
        text = param.ClassSelector(class_=TextModel)
        text_pane = param.Parameter()

        def __init__(self, **params):
            params["text"] = TextModel(text="Original Text")
            super().__init__(**params)

            self.text_pane = Param(
                self.text, parameters=["text"]
            )

        @param.depends("text", watch=True)
        def _update_text_pane(self, *_):
            self.text_pane.object = self.text

    view = TextView()
    assert view.text_pane.parameters==["text"]

    # When
    view.text = TextModel(text="New TextModel")
    # Then
    assert view.text_pane.parameters==["text"]


def test_rerender_bounded_widget_when_bounds_set_and_unset():
    class Test(param.Parameterized):
        num = param.Range()

    test = Test()
    p = Param(test)

    assert isinstance(p._widgets['num'], LiteralInput)
    assert p._widgets['num'] in p._widget_box

    test.param.num.bounds = (0, 5)

    assert isinstance(p._widgets['num'], RangeSlider)
    assert p._widgets['num'] in p._widget_box

    test.param.num.bounds = (None, 5)

    assert isinstance(p._widgets['num'], LiteralInput)
    assert p._widgets['num'] in p._widget_box


def test_rerender_widget_does_not_accumulate_watchers():
    class Test(param.Parameterized):
        num = param.Integer(default=5, bounds=(0, 10))

    test = Test()
    p = Param(test)
    slider = p._widgets['num']
    assert isinstance(slider, IntSlider)
    n_callbacks = len(p._internal_callbacks)

    # Bounded so a regression fails instead of looping forever on param<2.6
    rerender, rerenders = p._rerender_widget, []

    def limited_rerender(p_name):
        rerenders.append(p_name)
        assert len(rerenders) <= 4
        rerender(p_name)

    p._rerender_widget = limited_rerender

    for i in range(1, 5):
        test.param.num.bounds = (0, None)
        assert len(rerenders) == i
        assert len(p._internal_callbacks) == n_callbacks
        test.param.num.bounds = (0, 10)

    widget = p._widgets['num']
    assert isinstance(widget, IntInput)
    assert p._widget_box.objects[1:] == [widget]

    # The current widget stays in sync in both directions
    test.num = 7
    assert widget.value == 7
    widget.value = 3
    assert test.num == 3
    test.param.num.label = 'Renamed'
    assert widget.label == 'Renamed'

    # The replaced widget is detached
    slider.value = 9
    assert test.num == 3
    assert widget.value == 3


def test_rerender_widget_calls_every_bounds_watcher():
    class Test(param.Parameterized):
        num = param.Integer(default=5, bounds=(0, 10))

    test = Test()
    first, second = Param(test), Param(test)
    bounds = []
    test.param.watch(lambda e: bounds.append(e.new), 'num', what='bounds')

    # Bounded so a regression fails instead of looping forever on param<2.6
    for p in (first, second):
        rerender, rerenders = p._rerender_widget, []

        def limited_rerender(p_name, rerender=rerender, rerenders=rerenders):
            rerenders.append(p_name)
            assert len(rerenders) <= 1
            rerender(p_name)

        p._rerender_widget = limited_rerender

    test.param.num.bounds = (0, None)

    assert bounds == [(0, None)]
    assert isinstance(first._widgets['num'], IntInput)
    assert isinstance(second._widgets['num'], IntInput)


def test_rerender_widget_links_step_of_new_widget():
    class Test(param.Parameterized):
        num = param.Range(default=(1, 2), step=1)

    test = Test()
    p = Param(test)
    assert isinstance(p._widgets['num'], LiteralInput)

    test.param.num.bounds = (0, 5)
    assert isinstance(p._widgets['num'], RangeSlider)

    test.param.num.step = 0.5
    assert p._widgets['num'].step == 0.5


def test_numberinput_bounds():

    class Test(param.Parameterized):
        num = param.Number(default=5, bounds=(0, 5))

    test = Test()
    p = Param(test, widgets={'num': NumberInput})

    numinput = p.layout[1]

    assert numinput.start == 0
    assert numinput.end == 5


def test_set_widget_autocompleteinput(document, comm):

    class Test(param.Parameterized):
        # Testing with default='' and check_on_set=False since this feels
        # like the most sensible default config for Selector -> AutocompleteInput
        choice: t.Literal['a', 'b'] = param.Selector(
            default='', objects=['a', 'b'], check_on_set=False)  # type: ignore[assignment, ty:invalid-assignment]

    test = Test()
    test_pane = Param(test, widgets={'choice': AutocompleteInput})

    model = test_pane.get_root(document, comm=comm)

    autocompleteinput = model.children[1]
    assert isinstance(autocompleteinput, BkAutocompleteInput)
    assert autocompleteinput.completions == ['a', 'b', '']
    assert autocompleteinput.value == ''
    assert autocompleteinput.disabled == False

    # Check changing param value updates widget
    test.choice = 'b'
    assert autocompleteinput.value == 'b'

    # Check changing param attribute updates widget
    test.param['choice'].objects = ['c', 'd']
    assert autocompleteinput.completions == ['c', 'd']
    assert autocompleteinput.value == ''


def test_set_widget_autocompleteinput_empty_objects(document, comm):

    class Test(param.Parameterized):
        # Testing with default='' and check_on_set=False since this feels
        # like the most sensible default config for Selector -> AutocompleteInput
        choice: t.Any = param.Selector(
            default='', objects=[], check_on_set=False)  # type: ignore[assignment, ty:invalid-assignment]

    test = Test()
    test_pane = Param(test, widgets={'choice': AutocompleteInput})

    model = test_pane.get_root(document, comm=comm)

    autocompleteinput = model.children[1]
    assert isinstance(autocompleteinput, BkAutocompleteInput)
    assert autocompleteinput.completions == ['']
    assert autocompleteinput.value == ''
    assert autocompleteinput.disabled == False


def test_sorted():
    class MyClass(param.Parameterized):
        valueb = param.Integer(label="zzz")
        valuez = param.String(label="aaa")
        valuea = param.Integer(label="bbb")

    my_class = MyClass()
    _, input1, input2, input3 = Param(my_class, sort=True)
    assert input1.label == "aaa"
    assert input2.label == "bbb"
    assert input3.label == "zzz"

def test_sorted_func():
    class MyClass(param.Parameterized):
        valueb = param.Integer(label="bac")
        valuez = param.String(label="acb")
        valuea = param.Integer(label="cba")

    my_class = MyClass()
    def sort_func(x):
        return x[1].label[::-1]
    _, input1, input2, input3 = Param(my_class, sort=sort_func)
    assert input1.label == "cba"
    assert input2.label == "acb"
    assert input3.label == "bac"


def test_sorted_dynamic_preserves_widgets_and_input(document, comm):
    class Options(param.Parameterized):
        z = param.String(default="")
        a = param.Integer(default=1, precedence=2)

    opts = Options()
    pane = Param(opts, show_name=False)
    model = pane.get_root(document, comm)
    assert [child.title for child in model.children] == ['Z', 'A']

    text_widget = pane._widgets['z']
    int_widget = pane._widgets['a']
    text_widget.value_input = 'draft'

    pane.sort = True
    assert [child.title for child in model.children] == ['A', 'Z']
    assert pane._widgets['z'] is text_widget
    assert pane._widgets['a'] is int_widget
    assert text_widget.value_input == 'draft'

    pane.sort = False
    assert [child.title for child in model.children] == ['Z', 'A']

    pane.default_precedence = 3
    assert [child.title for child in model.children] == ['A', 'Z']
    assert pane._widgets['z'] is text_widget
    assert text_widget.value_input == 'draft'

    tabs_pane = Param(opts, expand_layout=Tabs)
    tabs_pane.sort = True
    assert [w.label for w in tabs_pane._widget_box.objects] == ['A', 'Z']

    empty_pane = Param(None)
    empty_pane.sort = True


def test_reorder_preserves_expanded_subforms_and_input(document, comm):
    class Nested(param.Parameterized):
        z = param.String(default="")
        a = param.Integer(default=2, precedence=2)

    class Form(param.Parameterized):
        z = param.Parameter(default=None)
        a = param.Integer(default=1, precedence=2)

    form = Form(z=Nested())
    pane = Param(form, expand=True, expand_button=True)
    model = pane.get_root(document, comm)
    assert len(pane._widget_box.objects) == 4
    assert len(model.children) == 4

    subpane = pane._widget_box.objects[-1]
    submodel = model.children[-1]
    toggle = pane._widgets['z'][1]
    sub_z = subpane._widgets['z']
    sub_a = subpane._widgets['a']
    assert isinstance(subpane, Param)
    assert toggle.value is True
    assert subpane._widget_box.objects[1:] == [sub_z, sub_a]
    assert [child.title for child in submodel.children[1:]] == ['Z', 'A']
    sub_z.value_input = 'draft'

    pane.sort = True
    assert len(pane._widget_box.objects) == 4
    assert len(model.children) == 4
    assert pane._widget_box.objects[1] is pane._widgets['a']
    assert pane._widget_box.objects[2] is pane._widgets['z']
    assert pane._widget_box.objects[-1] is subpane
    assert model.children[-1] is submodel
    assert subpane._widgets['z'] is sub_z
    assert subpane._widgets['a'] is sub_a
    assert subpane._widget_box.objects[1:] == [sub_a, sub_z]
    assert [child.title for child in submodel.children[1:]] == ['A', 'Z']
    assert sub_z.value_input == 'draft'
    assert toggle.value is True

    pane.sort = False
    assert pane._widget_box.objects[1] is pane._widgets['z']
    assert pane._widget_box.objects[2] is pane._widgets['a']
    assert pane._widget_box.objects[-1] is subpane
    assert subpane._widget_box.objects[1:] == [sub_z, sub_a]
    assert [child.title for child in submodel.children[1:]] == ['Z', 'A']
    assert sub_z.value_input == 'draft'

    pane.default_precedence = 3
    assert len(pane._widget_box.objects) == 4
    assert len(model.children) == 4
    assert pane._widget_box.objects[1] is pane._widgets['a']
    assert pane._widget_box.objects[2] is pane._widgets['z']
    assert pane._widget_box.objects[-1] is subpane
    assert model.children[-1] is submodel
    assert subpane._widgets['z'] is sub_z
    assert subpane._widgets['a'] is sub_a
    assert subpane._widget_box.objects[1:] == [sub_a, sub_z]
    assert [child.title for child in submodel.children[1:]] == ['A', 'Z']
    assert sub_z.value_input == 'draft'
    assert toggle.value is True

    toggle.value = False
    assert len(pane._widget_box.objects) == 3
    assert len(model.children) == 3

    tabs_pane = Param(Form(z=Nested()), expand=True, expand_layout=Tabs)
    tabs_subpane = tabs_pane._expand_layout.objects[-1]
    tabs_sub_z = tabs_subpane._widgets['z']
    tabs_sub_a = tabs_subpane._widgets['a']
    tabs_sub_z.value_input = 'draft'
    tabs_pane.sort = True
    assert tabs_subpane._widget_box.objects == [tabs_sub_a, tabs_sub_z]
    assert tabs_subpane._widgets['z'] is tabs_sub_z
    assert tabs_sub_z.value_input == 'draft'


def test_reorder_sorts_sibling_expanded_subforms(document, comm):
    class Nested(param.Parameterized):
        z = param.String(default="")
        a = param.Integer(default=2, precedence=2)

    class Form(param.Parameterized):
        z = param.Parameter(default=None)
        a = param.Parameter(default=None, precedence=2)

    note_col = Markdown('note')
    col_pane = Param(Form(z=Nested(), a=Nested()), expand=True, expand_button=True)
    col_pane._widget_box.insert(len(col_pane._widget_box.objects) - 1, note_col)
    col_pane.get_root(document, comm)

    sub_z, _, sub_a = col_pane._widget_box.objects[-3:]
    sub_z._widgets['z'].value_input = 'draft-z'
    sub_a._widgets['z'].value_input = 'draft-a'

    col_pane.sort = True
    assert col_pane._widget_box.objects[-3:] == [sub_a, note_col, sub_z]
    assert sub_a._widget_box.objects[1:] == [sub_a._widgets['a'], sub_a._widgets['z']]
    assert sub_z._widget_box.objects[1:] == [sub_z._widgets['a'], sub_z._widgets['z']]
    assert sub_z._widgets['z'].value_input == 'draft-z'
    assert sub_a._widgets['z'].value_input == 'draft-a'

    col_pane.sort = False
    assert col_pane._widget_box.objects[-3:] == [sub_z, note_col, sub_a]

    col_pane.default_precedence = 3
    assert col_pane._widget_box.objects[-3:] == [sub_a, note_col, sub_z]

    note_tab = Markdown('extra')
    tabs_pane = Param(Form(z=Nested(), a=Nested()), expand=True, expand_layout=Tabs)
    tabs_pane._expand_layout.insert(2, ('Extra', note_tab))
    tabs_pane.get_root(document, comm)

    tabs = tabs_pane._expand_layout
    main_tab, tab_z, extra_tab, tab_a = tabs.objects
    assert tabs._names == [tabs._names[0], 'Z', 'Extra', 'A']
    tab_z._widgets['z'].value_input = 'tab-draft'

    tabs_pane.sort = True
    assert tabs.objects == [main_tab, tab_a, extra_tab, tab_z]
    assert tabs._names == [tabs._names[0], 'A', 'Extra', 'Z']
    assert tab_a._widget_box.objects == [tab_a._widgets['a'], tab_a._widgets['z']]
    assert tab_z._widget_box.objects == [tab_z._widgets['a'], tab_z._widgets['z']]
    assert tab_z._widgets['z'].value_input == 'tab-draft'

    tabs_pane.sort = False
    assert tabs.objects == [main_tab, tab_z, extra_tab, tab_a]
    assert tabs._names == [tabs._names[0], 'Z', 'Extra', 'A']


def test_param_editablerangeslider_with_bounds():
    class Test(param.Parameterized):
        i = param.Range(default=(1, 2), softbounds=(1, 5), bounds=(0, 10))

    t = Test()
    w = EditableRangeSlider.from_param(t.param.i)

    if Version(param.__version__) >= Version('2.0.0a3'):
        msg = r"Range parameter 'EditableRangeSlider\.value' lower bound must be in range \[0, 10\], not -1\."
    elif Version(param.__version__) >= Version('2.0.0a2'):
        msg = r"Attribute 'bound' of Range parameter 'EditableRangeSlider\.value' must be in range '\[0, 10\]'"
    else:
        msg = r"Range parameter 'value''s lower bound must be in range \[0, 10\]"
    with pytest.raises(ValueError, match=msg):
        w.value = (-1, 2)

    assert w.value == (1, 2)


def test_from_param_with_ref_as_option():
    class Test(param.Parameterized):
        s = param.String(default='A')

        @param.depends('s')
        def ref(self):
            return [self.s] + ['B']

    t = Test()
    w = AutocompleteInput.from_param(t.param.s, options=t.ref)

    assert w.options == ['A', 'B']

    t.s = 'C'

    assert w.options == ['C', 'B']


def test_paramfunction_bare_emits_warning(caplog):

    def foo():
        return 'bar'

    # Emits a Param warning
    ParamFunction(foo)

    log_record = caplog.records[0]

    assert log_record.levelname == 'WARNING'
    assert "The function 'foo' does not have any dependencies and will never update" in log_record.message


def test_paramfunction_bare_lazy_no_warning(caplog):

    def foo():
        return 'bar'

    # No warning should be emitted when the ParamFunction is lazy
    ParamFunction(foo, lazy=True)

    for log_record in caplog.records:
        assert "The function 'foo' does not have any dependencies and will never update" not in log_record.message


def test_param_editablefloatslider_with_bounds():
    class Test(param.Parameterized):
        i = param.Number(default=1, softbounds=(1, 5), bounds=(0, 10))


    t = Test()
    w = EditableFloatSlider.from_param(t.param.i)

    if Version(param.__version__) > Version('2.0.0a2'):
        msg = "Number parameter 'EditableFloatSlider.value' must be at least 0, not -1"
    else:
        msg = "Parameter 'value' must be at least 0, not -1"
    with pytest.raises(ValueError, match=msg):
        w.value = -1

    assert w.value == 1


def test_param_function_inplace_dataframe_update(document, comm):
    number = NumberInput(value=0)

    def layout(value):
        return pd.DataFrame({
            'x': [0, 1, 2],
            'y': [0, 1, value]
        })

    pane = ParamFunction(bind(layout, number), inplace=True)

    root = pane.get_root(document, comm)

    model = root.children[0]

    html_table = model.text
    assert html_table.startswith("&lt;table class=&quot;dataframe panel-df&quot;&gt;\n  &lt;thead&gt;\n")

    number.value = 314

    assert model is root.children[0]
    assert model.text != html_table
    assert '314' in model.text

    html_table = model.text
    number.param.trigger('value')
    assert model.text is html_table


def test_param_function_recursive_update(document, comm):
    checkbox = Checkbox(value=False)

    def layout(value):
        return Row(Markdown(f"{value}"))

    pane = ParamFunction(bind(layout, checkbox), inplace=True)

    root = pane.get_root(document, comm)

    layout = root.children[0]

    assert layout.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n'

    checkbox.value = True

    assert layout is root.children[0]
    assert layout.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n'


def test_param_function_recursive_update_multiple(document, comm):
    checkbox = Checkbox(value=False)

    def layout(value):
        return Row(Markdown(f"{value}"), Markdown(f"{not value}"))

    layout = ParamFunction(bind(layout, checkbox), inplace=True)

    root = layout.get_root(document, comm)

    layout = root.children[0]

    assert layout.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n'
    assert layout.children[1].text == '&lt;p&gt;True&lt;/p&gt;\n'

    checkbox.value = True

    assert layout is root.children[0]
    assert layout.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n'
    assert layout.children[1].text == '&lt;p&gt;False&lt;/p&gt;\n'


async def test_param_generator(document, comm):
    checkbox = Checkbox(value=False)

    def function(value):
        yield Markdown(f"{value}")

    pane = ParamFunction(bind(function, checkbox))

    root = pane.get_root(document, comm)

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n')

    checkbox.value = True

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n')


async def test_param_generator_append(document, comm):
    checkbox = Checkbox(value=False)

    def function(value):
        yield Markdown(f"{value}")
        yield Markdown(f"{not value}")

    pane = ParamFunction(bind(function, checkbox), generator_mode='append')

    root = pane.get_root(document, comm)

    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;False&lt;/p&gt;\n', '&lt;p&gt;True&lt;/p&gt;\n'])

    checkbox.value = True

    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;True&lt;/p&gt;\n', '&lt;p&gt;False&lt;/p&gt;\n'])


async def test_param_async_generator(document, comm):
    checkbox = Checkbox(value=False)

    async def function(value):
        yield Markdown(f"{value}")

    pane = ParamFunction(bind(function, checkbox))

    root = pane.get_root(document, comm)

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n')

    checkbox.value = True

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n')


async def test_param_async_function_loading_until_complete(document, comm):
    event = asyncio.Event()

    async def function():
        await event.wait()
        return Markdown("done")

    pane = ParamFunction(function, loading_indicator=True)
    pane.get_root(document, comm)

    await asyncio.sleep(0.05)
    assert pane._inner_layout.loading

    event.set()
    await async_wait_until(lambda: not pane._inner_layout.loading)
    assert pane._pane.object == "done"


async def test_param_async_function_loading_cleared_on_error(document, comm):
    event = asyncio.Event()

    async def function():
        await event.wait()
        raise ValueError("boom")

    pane = ParamFunction(function, loading_indicator=True)
    pane.get_root(document, comm)

    await asyncio.sleep(0.05)
    assert pane._inner_layout.loading

    event.set()
    await async_wait_until(lambda: not pane._inner_layout.loading)


@pytest.mark.parametrize('generator_type', ['sync', 'async'])
@pytest.mark.parametrize('generator_mode', ['replace', 'append'])
@pytest.mark.parametrize('output_loading', [False, True])
async def test_param_generator_loading_until_first_output(
    document, comm, generator_type, generator_mode, output_loading
):
    event_type = threading.Event if generator_type == 'sync' else asyncio.Event
    first, second = event_type(), event_type()

    def sync_function():
        first.wait()
        yield Markdown("first", loading=output_loading)
        second.wait()
        yield Markdown("second")

    async def async_function():
        await first.wait()
        yield Markdown("first", loading=output_loading)
        await second.wait()
        yield Markdown("second")

    function = sync_function if generator_type == 'sync' else async_function
    pane = ParamFunction(function, loading_indicator=True, generator_mode=generator_mode)
    pane.get_root(document, comm)

    try:
        await async_wait_until(lambda: pane._async_task is not None)
        assert pane._inner_layout.loading

        first.set()
        await async_wait_until(lambda: pane._pane.object == "first")
        assert not pane._inner_layout.loading
        assert pane._pane.loading is output_loading
        assert not pane._async_task.done()
    finally:
        first.set()
        second.set()
        await async_wait_until(lambda: pane._async_task is None)

    assert pane._pane.object == "second"
    assert not pane._inner_layout.loading


async def test_param_async_generator_error_clears_loading(document, comm):
    event = asyncio.Event()

    async def function():
        yield Markdown("first")
        await event.wait()
        raise ValueError("boom")

    pane = ParamFunction(function, loading_indicator=True)
    pane.get_root(document, comm)

    await async_wait_until(lambda: pane._pane.object == "first")
    task = pane._async_task
    event.set()
    with pytest.raises(ValueError, match="boom"):
        await task
    assert not pane._inner_layout.loading


async def test_param_async_generator_replaced_keeps_loading(document, comm):
    resume, finish, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    checkbox = Checkbox(value=False)

    async def function(value):
        if not value:
            try:
                yield Markdown("first")
                await finish.wait()
            finally:
                cancelled.set()
        else:
            await resume.wait()
            yield Markdown("second")
            await finish.wait()

    pane = ParamFunction(bind(function, checkbox), loading_indicator=True)
    pane.get_root(document, comm)

    try:
        await async_wait_until(lambda: pane._pane.object == "first")
        assert not pane._inner_layout.loading

        checkbox.value = True
        await cancelled.wait()
        assert pane._inner_layout.loading
        resume.set()
        await async_wait_until(lambda: pane._pane.object == "second")
        assert not pane._inner_layout.loading
        assert not pane._async_task.done()
    finally:
        resume.set()
        finish.set()
        await async_wait_until(lambda: pane._async_task is None)


async def test_param_busy_generator_replaced_keeps_loading(document, comm):
    resume = asyncio.Event()
    checkbox = Checkbox(value=False)

    async def function(value):
        if not value:
            i = 0
            while True:
                i += 1
                yield Markdown(f"old {i}")
                await asyncio.sleep(0)
        else:
            await resume.wait()
            yield Markdown("new")

    pane = ParamFunction(bind(function, checkbox), loading_indicator=True)
    pane.get_root(document, comm)

    await async_wait_until(lambda: str(pane._pane.object).startswith("old"))
    assert not pane._inner_layout.loading

    checkbox.value = True
    assert pane._inner_layout.loading
    for _ in range(5):
        await asyncio.sleep(0)
    assert pane._inner_layout.loading

    resume.set()
    await async_wait_until(lambda: pane._pane.object == "new")
    assert not pane._inner_layout.loading


async def test_param_async_function_replaced_keeps_loading(document, comm):
    event = asyncio.Event()
    checkbox = Checkbox(value=False)

    async def function(value):
        if not value:
            await asyncio.sleep(10)
        await event.wait()
        return Markdown(f"{value}")

    pane = ParamFunction(bind(function, checkbox), loading_indicator=True)
    pane.get_root(document, comm)
    await asyncio.sleep(0.05)

    checkbox.value = True
    await asyncio.sleep(0.05)
    assert pane._inner_layout.loading

    event.set()
    await async_wait_until(lambda: not pane._inner_layout.loading)
    assert pane._pane.object == "True"


async def test_param_async_generator_append(document, comm):
    checkbox = Checkbox(value=False)

    async def function(value):
        yield Markdown(f"{value}")
        await asyncio.sleep(0.01)
        yield Markdown(f"{not value}")

    pane = ParamFunction(bind(function, checkbox), generator_mode='append')

    root = pane.get_root(document, comm)

    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;False&lt;/p&gt;\n'], interval=10)
    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;False&lt;/p&gt;\n', '&lt;p&gt;True&lt;/p&gt;\n'], interval=10)

    checkbox.value = True

    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;True&lt;/p&gt;\n'], interval=10)
    await async_wait_until(lambda: [c.text for c in root.children] == ['&lt;p&gt;True&lt;/p&gt;\n', '&lt;p&gt;False&lt;/p&gt;\n'], interval=10)


async def test_param_generator_multiple(document, comm):
    checkbox = Checkbox(value=False)

    def function(value):
        yield Markdown(f"{value}")
        yield Markdown(f"{not value}")

    pane = ParamFunction(bind(function, checkbox))

    root = pane.get_root(document, comm)

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n', timeout=10_000)

    checkbox.value = True

    await async_wait_until(lambda: root.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n')

async def test_param_async_generator_multiple(document, comm):
    checkbox = Checkbox(value=False)

    async def function(value):
        yield Markdown(f"{value}")
        await asyncio.sleep(0.1)
        yield Markdown(f"{not value}")

    pane = ParamFunction(bind(function, checkbox))

    root = pane.get_root(document, comm)

    assert root.children[0].text == '&lt;pre&gt; &lt;/pre&gt;'
    await asyncio.sleep(0.1)
    assert root.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n'
    await asyncio.sleep(0.1)
    assert root.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n'

    checkbox.value = True

    assert root.children[0].text == '&lt;p&gt;True&lt;/p&gt;\n'
    await asyncio.sleep(0.2)
    assert root.children[0].text == '&lt;p&gt;False&lt;/p&gt;\n'

async def test_param_async_generator_abort(document, comm):
    number = NumberInput(value=0)

    async def function(value):
        yield Markdown(f"{value}")
        await asyncio.sleep(0.1)
        yield Markdown(f"{value + 1}")

    pane = ParamFunction(bind(function, number))

    root = pane.get_root(document, comm)

    assert root.children[0].text == '&lt;pre&gt; &lt;/pre&gt;'
    await asyncio.sleep(0.01)
    assert root.children[0].text == '&lt;p&gt;0&lt;/p&gt;\n'

    number.value = 5

    await asyncio.sleep(0.01)
    assert root.children[0].text == '&lt;p&gt;5&lt;/p&gt;\n'
    await asyncio.sleep(0.1)
    assert root.children[0].text == '&lt;p&gt;6&lt;/p&gt;\n'


@pytest.mark.parametrize('result', [Skip, param.Undefined, Skip(), None])
def test_param_function_skip_keeps_output(result):
    checkbox = Checkbox()

    def evaluate(checked):
        if not checked:
            return 'keep'
        if isinstance(result, Skip):
            raise result
        return result

    pane = ParamFunction(bind(evaluate, checkbox), loading_indicator=True)
    previous = pane.current_pane
    checkbox.value = True
    if result is None:
        assert pane.current_pane.object is None
    else:
        assert pane.current_pane is previous
        assert pane.current_pane.object == 'keep'
    assert not pane._inner_layout.loading


@pytest.mark.parametrize('result', [Skip, param.Undefined])
async def test_param_function_skip_keeps_newer_run_loading(result, monkeypatch):
    widget = LiteralInput(value='old')
    scheduled = []
    monkeypatch.setattr(param.parameterized, 'async_executor', scheduled.append)

    def evaluate(value):
        if value == 'old':
            return value
        if value == 'new':
            return asyncio.sleep(0, result=value)
        if value == 'overlap':
            widget.value = 'new'
        return result

    pane = ParamFunction(bind(evaluate, widget), loading_indicator=True)
    widget.value = 'skip'
    assert pane.current_pane.object == 'old'
    assert not pane._inner_layout.loading

    widget.value = 'overlap'
    loading = pane._inner_layout.loading
    await scheduled.pop()()
    assert loading
    assert pane.current_pane.object == 'new'
    assert not pane._inner_layout.loading


def test_skip_param(document, comm):
    checkbox = Checkbox(value=False)
    button = Button()

    def layout(value, click):
        if not click:
            raise Skip()
        return Markdown(f"{value}")

    layout = ParamFunction(bind(layout, checkbox, button))

    root = layout.get_root(document, comm)

    div = root.children[0]
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'
    checkbox.value = True
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'
    button.param.trigger('value')
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'

async def test_async_skip_param(document, comm):
    checkbox = Checkbox(value=False)
    button = Button()

    async def layout(value, click):
        if not click:
            raise Skip()
        return Markdown(f"{value}")

    layout = ParamFunction(bind(layout, checkbox, button))

    root = layout.get_root(document, comm)

    div = root.children[0]
    await asyncio.sleep(0.01)
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'
    checkbox.value = True
    await asyncio.sleep(0.01)
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'
    button.param.trigger('value')
    await asyncio.sleep(0.01)
    assert div.text == '&lt;pre&gt; &lt;/pre&gt;'


@pytest.mark.parametrize('param_type,initial_value,user_input,expected_value', [
    (param.Boolean, False, True, False),
    (param.Number, 0, 7, 5),
])
def test_param_widget_updates_from_own_callback(document, comm, param_type, initial_value, user_input, expected_value):
    class TestClass(param.Parameterized):
        value = param_type(default=initial_value)

        @param.depends('value', watch=True)
        def update(self):
            self.value = expected_value

    instance = TestClass()
    param_pane = Param(instance, parameters=['value'])
    widget = param_pane._widgets['value']

    widget.value = user_input

    assert instance.value == expected_value
    assert widget.value == expected_value


@pytest.mark.parametrize('bound', [0, 2])
def test_throttled_number_param_repeated_exclusive_boundary(document, comm, bound):
    class Test(param.Parameterized):
        a = param.Number(default=1, bounds=(0, 2), inclusive_bounds=(False, False))

    obj = Test()
    pane = Param(obj, widgets={'a': {'throttled': True}})
    model = pane.get_root(document, comm=comm).children[1]
    widget = pane._widgets['a']

    for _ in range(2):
        widget._process_events({'value': bound, 'value_throttled': bound})
        assert obj.a == 1
        assert widget.value == 1
        assert model.value == 1

    widget._process_events({'value': 1.5})
    assert obj.a == 1
    widget._process_events({'value_throttled': 1.5})
    assert obj.a == 1.5
    assert widget.value == 1.5


@pytest.mark.parametrize('value', [(0, 1.5), (0.5, 2)])
def test_throttled_range_param_repeated_exclusive_boundary(document, comm, value):
    class Test(param.Parameterized):
        a = param.Range(default=(0.5, 1.5), bounds=(0, 2), inclusive_bounds=(False, False))

    obj = Test()
    pane = Param(obj, widgets={'a': {'throttled': True}})
    model = pane.get_root(document, comm=comm).children[1]
    widget = pane._widgets['a']

    for _ in range(2):
        widget._process_events({'value': value, 'value_throttled': value})
        assert obj.a == (0.5, 1.5)
        assert widget.value == (0.5, 1.5)
        assert model.value == (0.5, 1.5)

    widget._process_events({'value': (0.7, 1.3)})
    assert obj.a == (0.5, 1.5)
    widget._process_events({'value_throttled': (0.7, 1.3)})
    assert obj.a == (0.7, 1.3)


def test_param_selector_objects_update_with_parameterized_options():
    class Option(param.Parameterized):
        pass

    class Test(param.Parameterized):
        sel = param.Selector(objects={'a': Option()}, check_on_set=False)

    test = Test()
    pane = Param(test)
    row = pane._widgets['sel']
    assert isinstance(row, Row)

    new = {'a': Option(), 'b': Option()}
    test.param.sel.objects = new

    assert row[0].options == new


class LoadingView(param.Parameterized):

    a = param.Integer(default=1)

    @param.depends('a')
    def view(self):
        return self.a


def _loading_links(method):
    from panel.links import Link
    return [
        (source, link) for source, links in Link.registry.items()
        for link in links if getattr(link, 'target', None) is method._inner_layout
    ]


def test_param_method_loading_indicator_linked(document, comm):
    obj = LoadingView()
    method = ParamMethod(obj.view, loading_indicator=True)
    widgets = Param(obj.param)

    Row(widgets, method).get_root(document, comm)

    (source, link), = _loading_links(method)
    assert source is widgets._widgets['a']
    assert link.properties == {'value': 'loading'}


@pytest.mark.parametrize('add_method', [True, False])
def test_param_method_loading_indicator_linked_after_adding_item(document, comm, add_method):
    obj = LoadingView()
    method = ParamMethod(obj.view, loading_indicator=True)
    widgets = Param(obj.param)

    layout = Row(widgets if add_method else method)
    layout.get_root(document, comm)
    assert not _loading_links(method)

    layout.append(Row(method if add_method else widgets))

    (source, _), = _loading_links(method)
    assert source is widgets._widgets['a']


def test_param_function_current_pane():
    calls = []
    w = NumberInput(value=1)

    def f(value):
        calls.append(value)
        return Markdown(f'# {value}')

    pane = ParamFunction(bind(f, w.param.value))
    assert isinstance(pane.current_pane, Markdown)
    assert pane.current_pane.object == '# 1'
    assert calls == [1]

    w.value = 2
    assert pane.current_pane.object == '# 2'
    assert calls == [1, 2]

    with pytest.raises(AttributeError):
        pane.current_pane = None


@pytest.mark.parametrize('outcome', ['success', 'error', 'cancel', 'generator'])
async def test_param_async_releases_finished_task(server_document, outcome):
    pane = ParamFunction(bind(str, IntInput()))
    callbacks = server_document.session_destroyed_callbacks.copy()

    async def evaluate():
        if outcome == 'error':
            raise ValueError('failed')
        if outcome == 'cancel':
            raise asyncio.CancelledError
        return 'done'

    async def generate():
        yield 'done'

    work = generate() if outcome == 'generator' else evaluate()
    task = asyncio.create_task(pane._eval_async(work, pane._run))
    ref = weakref.ref(task)
    if outcome == 'error':
        with pytest.raises(ValueError, match='failed'):
            await task
    elif outcome == 'cancel':
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
        assert pane.current_pane.object == 'done'
    del task
    await asyncio.sleep(0)
    gc.collect()
    assert server_document.session_destroyed_callbacks == callbacks
    assert ref() is None


async def test_param_async_replacement_remains_cancellable(server_document):
    pane = ParamFunction(bind(str, IntInput()))
    callbacks = server_document.session_destroyed_callbacks.copy()
    started = asyncio.Event()

    async def wait():
        started.set()
        await asyncio.Event().wait()

    first = asyncio.create_task(pane._eval_async(wait(), pane._run))
    await started.wait()
    pane._run += 1
    second = asyncio.create_task(pane._eval_async(wait(), pane._run))
    with pytest.raises(asyncio.CancelledError):
        await first
    pending = server_document.session_destroyed_callbacks - callbacks
    for callback in pending:
        callback(server_document.session_context)
    with pytest.raises(asyncio.CancelledError):
        await second
    assert len(pending) == 1
    assert server_document.session_destroyed_callbacks == callbacks


async def test_stale_coroutine_started_late_does_not_cancel_newer_result():
    pane = ParamFunction(bind(str, IntInput()))
    started, release = asyncio.Event(), asyncio.Event()

    async def current():
        started.set()
        await release.wait()
        return 'current'

    task = asyncio.create_task(pane._eval_async(current(), pane._run))
    await asyncio.wait_for(started.wait(), 5)
    try:
        await pane._eval_async(asyncio.sleep(0, result='stale'), pane._run - 1)
    finally:
        release.set()
        await task
    assert pane._pane.object == 'current'


@pytest.mark.parametrize('mode', ['coroutine', 'replace', 'append'])
async def test_param_function_newer_update_during_async_pane_construction(mode):
    widget = IntInput(value=0)
    pane = ParamFunction(bind(str, widget), generator_mode='append' if mode == 'append' else 'replace')

    class Output:
        def __panel__(self):
            widget.value = 2
            return Str('stale')

    async def generate():
        yield Output()

    result = asyncio.sleep(0, result=Output()) if mode == 'coroutine' else generate()
    await pane._eval_async(result, pane._run)
    assert pane.current_pane.object == '2'
    assert pane._inner_layout.objects == [pane.current_pane]


def test_param_function_slow_stale_evaluation_does_not_overwrite_newer():
    widget = IntInput(value=0)
    entered, release = threading.Event(), threading.Event()

    def render(value):
        if value == 1:
            entered.set()
            release.wait(5)
        return f'value: {value}'

    pane = ParamFunction(bind(render, widget))
    # A slow evaluation started by one thread is overtaken by a fast one
    thread = threading.Thread(target=widget.param.update, kwargs={'value': 1})
    thread.start()
    try:
        assert entered.wait(5)
        widget.value = 2
    finally:
        release.set()
        thread.join(5)

    assert pane._pane.object == 'value: 2'


@pytest.mark.parametrize('widget', [False, True])
def test_param_function_concurrent_inplace_child_watchers(widget):
    """Flushing one child must not strand another child's events in a batch."""
    source = IntInput(value=0)

    def render(value):
        first = IntInput(value=value) if widget else Markdown(str(value))
        return Column(first, Markdown(str(value)))

    pane = ParamFunction(bind(render, source), inplace=True)
    first, last = pane.current_pane
    entered, overlapping, release = threading.Event(), threading.Event(), threading.Event()

    def pause(event):
        if event.new == '1':
            entered.set()
            assert overlapping.wait(5)
        elif event.new == '2':
            overlapping.set()
            assert release.wait(5)

    last.param.watch(pause, 'object')
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(setattr, source, 'value', 1)
        try:
            assert entered.wait(5)
            two = pool.submit(setattr, source, 'value', 2)
            one.result(timeout=10)
        finally:
            release.set()
        two.result(timeout=10)

    assert not first.param._BATCH_WATCH
    values = []
    first.param.watch(lambda event: values.append(event.new), 'value' if widget else 'object')
    source.value = 3
    assert values == [3 if widget else '3']


@pytest.mark.parametrize('path', ['inplace', 'recursive', 'replace', 'construct', 'append', 'loading'])
def test_param_function_cross_updates_do_not_deadlock(path, monkeypatch):
    """Two simultaneous callbacks can each write to the other pane's input."""
    if path == 'recursive':
        source = View(b=0)
        left, right = source.param.a, source.param.b
    else:
        left, right = IntInput().param.value, IntInput().param.value
    barrier = threading.Barrier(2, timeout=5)

    def cross_update(other):
        barrier.wait()
        setattr(other.owner, other.name, 2)

    async def generate():
        yield Str('1')

    if path in ('append', 'loading'):
        monkeypatch.setattr(param.parameterized, 'async_executor', lambda fn: asyncio.run(fn()))

    def make_pane(widget, other):
        class Output:
            def __panel__(self):
                cross_update(other)
                return Str('1')

        def render(value):
            if path == 'recursive':
                return Column(Markdown(str(value)))
            if value != 1 or path == 'inplace':
                return str(value)
            if path in ('append', 'loading'):
                return generate()
            return Output() if path == 'construct' else Str('1')

        def changed(event):
            if event.name == 'objects':
                if event.new and isinstance(event.new[0], Str):
                    cross_update(other)
            elif event.new is False or event.new == '1':
                cross_update(other)

        pane = panel(
            bind(render, widget), inplace=path == 'recursive',
            generator_mode='append', loading_indicator=False,
        )
        if path in ('inplace', 'recursive'):
            pane.select(Markdown)[0].param.watch(changed, 'object')
        elif path in ('replace', 'append'):
            pane._inner_layout.param.watch(changed, 'objects')
        elif path == 'loading':
            pane._inner_layout.loading = True
            pane._inner_layout.param.watch(changed, 'loading')
        return pane

    panes = [make_pane(left, right), make_pane(right, left)]

    # A regression must not leave the test runner with permanently blocked threads.
    def bounded_enter(lock):
        assert lock._lock.acquire(timeout=3)

    monkeypatch.setattr(type(panes[0]._update_lock), '__enter__', bounded_enter)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(setattr, dep.owner, dep.name, 1) for dep in (left, right)]
        for future in futures:
            future.result(timeout=10)
    for pane in panes:
        assert pane.select(Markdown)[0].object == '2'
        assert pane._inner_layout.objects == [pane.current_pane]


def test_param_function_concurrent_update_does_not_modify_user_pane():
    """A text update must not reuse a user pane while it replaces an internal pane."""
    pane = ParamFunction(bind(int, IntInput()))
    user_pane = Markdown('user')
    update = threading.Thread(target=pane._update_inner, args=('text',))

    def update_during_replacement(event):
        if event.new[0] is user_pane:
            update.start()
            # Give an unprotected update time to mutate the user pane in place.
            update.join(0.5)

    pane._inner_layout.param.watch(update_during_replacement, 'objects')
    pane._update_inner(user_pane)
    update.join(5)

    assert user_pane.object == 'user'
    assert pane._inner_layout.objects == [pane.current_pane]
    assert pane.current_pane.object == 'text'
