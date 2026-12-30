import datetime as dt
import threading

from concurrent.futures import ThreadPoolExecutor

import param
import pytest

from panel import widgets
from panel.io import block_comm, state
from panel.layout import Row
from panel.links import CallbackGenerator
from panel.tests.util import check_layoutable_properties
from panel.util import _descendents
from panel.widgets import (
    CompositeWidget, Dial, FileDownload, FloatSlider, LinearGauge,
    LoadingSpinner, RadioButtonGroup, Terminal, TextInput, ToggleGroup, Tqdm,
    Widget,
)
from panel.widgets.tables import BaseTable

excluded = (
    BaseTable, CompositeWidget, Dial, FileDownload, LinearGauge,
    LoadingSpinner, ToggleGroup, Terminal, Tqdm
)

all_widgets = [
    w for w in _descendents(Widget, concrete=True)
    if not w.__name__.startswith('_') and not issubclass(w, excluded)
]


@pytest.mark.parametrize(('material', 'kind'), [
    (False, 'RangeSlider'), (True, 'RangeSlider'),
    (False, 'DatetimeRangeSlider'), (True, 'DatetimeRangeSlider'),
    (True, 'CheckButtonGroup'), (True, 'Page'),
])
def test_concurrent_component_construction(monkeypatch, panel_ui, material, kind):
    """Constructors must not unlock a class parameter while initializing their own values."""
    cls = getattr(panel_ui if material else widgets, kind)
    if kind == 'Page':
        params = {}
        name, expected = 'busy', state.busy
    elif kind == 'CheckButtonGroup':
        params = {'options': ['a', 'b'], 'value': ['b']}
        name, expected = 'active', [1]
    else:
        value = (2, 4) if kind == 'RangeSlider' else (dt.datetime(2025, 1, 1), dt.datetime(2025, 1, 2))
        params = {'value': value}
        name, expected = 'value_start', value[0]

    descriptor = cls.param[name]
    set_value = type(descriptor).__set__
    barrier = threading.Barrier(8, timeout=10)

    def set_together(p, obj, value):
        if p is descriptor and isinstance(obj, cls):
            barrier.wait()
            assert p.readonly
        set_value(p, obj, value)

    monkeypatch.setattr(type(descriptor), '__set__', set_together)
    with ThreadPoolExecutor(max_workers=barrier.parties) as pool:
        futures = [pool.submit(cls, **params) for _ in range(barrier.parties)]
        for future in futures:
            widget = future.result()
            assert getattr(widget, name) == expected
            assert widget.param[name].readonly
            assert widget.param[name].allow_refs == descriptor.allow_refs
    assert descriptor.readonly


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_signature(widget):
    from inspect import signature
    parameters = signature(widget).parameters
    if getattr(getattr(widget, '_param__private', object), 'signature', None):
        pytest.skip('Signature already set by Param')
    assert len(parameters) == 1

@pytest.mark.parametrize('widget', all_widgets)
def test_widget_untracked_watchers(widget, document, comm):
    # Ensures internal code correctly detects
    try:
        widg = widget()
    except ImportError:
        pytest.skip("Dependent library could not be imported.")
    watchers = [
        w for pwatchers in widg.param.watchers.values()
        for awatchers in pwatchers.values() for w in awatchers
    ]
    assert len([wfn for wfn in watchers if wfn not in widg._internal_callbacks and not hasattr(wfn.fn, '_watcher_name')]) == 0

@pytest.mark.parametrize('widget', all_widgets)
def test_widget_linkable_params(widget, document, comm):
    w = widget()
    controls = w.controls(jslink=True)
    layout = Row(w, controls)

    try:
        CallbackGenerator.error = True
        layout.get_root(document, comm)
    finally:
        CallbackGenerator.error = False


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_layout_properties(widget, document, comm):
    w = widget()
    model = w.get_root(document, comm)
    check_layoutable_properties(w, model)


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_disabled_properties(widget, document, comm):
    w = widget(disabled=True)

    model = w.get_root(document, comm)

    assert model.disabled == True
    model.disabled = False
    assert model.disabled == False


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_clone(widget):
    w = widget()
    clone = w.clone()

    assert ([(k, v) for k, v in sorted(w.param.values().items()) if k != 'name'] ==
            [(k, v) for k, v in sorted(clone.param.values().items()) if k != 'name'])


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_clone_override(widget):
    w = widget()
    clone = w.clone(width=50)

    assert ([(k, v) for k, v in sorted(w.param.values().items()) if k not in ['name', 'width']] ==
            [(k, v) for k, v in sorted(clone.param.values().items()) if k not in ['name', 'width']])
    assert clone.width == 50
    assert w.width is widget.width


@pytest.mark.parametrize('widget', all_widgets)
def test_widget_model_cache_cleanup(widget, document, comm):
    w = widget()

    model = w.get_root(document, comm)

    assert model.ref['id'] in w._models
    assert w._models[model.ref['id']] == (model, None)

    w._cleanup(model)
    assert w._models == {}


def test_widget_triggers_events(document, comm):
    """
    Ensure widget events don't get swallowed in comm mode
    """
    text = TextInput(value='ABC', label='Text:')

    widget = text.get_root(document, comm=comm)
    document.add_root(widget)
    document.hold()

    # Simulate client side change
    document.callbacks._held_events = document.callbacks._held_events[:-1]

    # Set new value
    with block_comm():
        text.value = '123'

    assert len(document.callbacks._held_events) == 2
    event, input_event = document.callbacks._held_events
    assert event.attr == 'value'
    assert event.model is widget
    assert event.new == '123'
    assert input_event.attr == 'value_input'
    assert input_event.new == '123'


def test_widget_from_param_cls():
    class Test(param.Parameterized):

        a = param.Parameter()

    widget = TextInput.from_param(Test.param.a)
    assert isinstance(widget, TextInput)
    assert widget.label == 'A'

    Test.a = 'abc'
    assert widget.value == 'abc'

    widget.value = 'def'
    assert Test.a == 'def'


def test_widget_from_param_negative_precedence():
    class Test(param.Parameterized):

        a = param.Parameter(precedence=-1)

    widget = TextInput.from_param(Test.param.a)
    assert isinstance(widget, TextInput)
    assert widget.label == 'A'

    Test.a = 'abc'
    assert widget.value == 'abc'

    widget.value = 'def'
    assert Test.a == 'def'


def test_widget_from_param_instance():
    class Test(param.Parameterized):

        a = param.Parameter()

    test = Test()
    widget = TextInput.from_param(test.param.a)
    assert isinstance(widget, TextInput)
    assert widget.label == 'A'

    test.a = 'abc'
    assert widget.value == 'abc'

    widget.value = 'def'
    assert test.a == 'def'


def test_widget_from_param_instance_with_kwargs():
    class Test(param.Parameterized):

        a = param.Number(default=3.14)

    test = Test()
    widget = FloatSlider.from_param(test.param.a, start=0.3, end=5.2)
    assert isinstance(widget, FloatSlider)
    assert widget.label == 'A'
    assert widget.start == 0.3
    assert widget.end == 5.2
    assert widget.value == 3.14

    test.a = 1.57
    assert widget.value == 1.57

    widget.value = 4.3
    assert test.a == 4.3


def test_widget_from_param_name_overrides_label():
    class Test(param.Parameterized):

        a = param.Number(default=3.14)

    test = Test()
    widget = FloatSlider.from_param(test.param.a, name='Custom Name')
    assert widget.label == 'Custom Name'


def test_widget_from_param_label_overrides_name():
    class Test(param.Parameterized):

        a = param.Number(default=3.14)

    test = Test()
    widget = FloatSlider.from_param(test.param.a, label='Custom Label')
    assert widget.label == 'Custom Label'


def test_infer_params_attribute_error():
    class MyComponent(param.Parameterized):
        name = param.String(default='World', doc="Name to greet")

    with pytest.raises(ValueError) as excinfo:
        TextInput.from_param(MyComponent.name, label='Name Input')

    assert str(excinfo.value) == "TextInput.from_param only accepts Parameter types, provided value is of type <class 'str'>."


def test_widget_from_param_parameterized_selector_no_expand_button():
    class Sub(param.Parameterized):
        x = param.Number()

    class Test(param.Parameterized):
        a = param.Selector(objects=[Sub(), Sub()])

    widget = RadioButtonGroup.from_param(Test.param.a)
    assert isinstance(widget, RadioButtonGroup)


def test_widget_from_param_expand_button_kwarg():
    class Sub(param.Parameterized):
        x = param.Number()

    class Test(param.Parameterized):
        a = param.Selector(objects=[Sub(), Sub()])

    widget = RadioButtonGroup.from_param(Test.param.a, expand_button=True)
    assert isinstance(widget, Row)
    assert isinstance(widget[0], RadioButtonGroup)


@pytest.mark.filterwarnings('ignore:Widget.name is deprecated:PendingDeprecationWarning')
def test_widget_name_and_label_stay_in_sync():
    widget = TextInput(name='a')
    assert widget.label == 'a'

    widget.label = 'b'
    assert widget.name == 'b'

    widget.name = 'c'
    assert widget.label == 'c'

    widget.param.update(name='d', label='e')
    assert widget.name == 'd'
    assert widget.label == 'd'


def test_text_widget_embed_skips_draft_callbacks_and_scopes_cache(caplog):
    import logging

    from bokeh.embed import file_html
    from bokeh.resources import INLINE

    from panel.config import config
    from panel.widgets import PasswordInput

    assert not hasattr(FloatSlider(), '_pending_value_input')
    assert hasattr(PasswordInput(), '_pending_value_input')

    with caplog.at_level(logging.WARNING, logger='bokeh.embed.util'):
        with config.set(embed=True):
            model = PasswordInput().get_root()
            assert not model._callbacks
            file_html(model, INLINE)

    assert not caplog.records
