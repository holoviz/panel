from __future__ import annotations

import asyncio
import gc
import pickle
import threading
import unittest.mock
import weakref

from functools import partial

import bokeh.core.properties as bp
import param
import pytest

from bokeh.document import Document
from bokeh.io.doc import patch_curdoc
from bokeh.models import Div, ImportedStyleSheet, InlineStyleSheet

from panel.depends import bind, depends
from panel.io.document import _cleanup_doc
from panel.io.loading import loading_css
from panel.io.resources import stylesheet_url
from panel.io.state import set_curdoc, state
from panel.layout import Column, Tabs, WidgetBox
from panel.pane import (
    Bokeh, Markdown, Perspective, Plotly,
)
from panel.reactive import Reactive, ReactiveHTML, drop_default_properties
from panel.template import Template
from panel.util import edit_readonly
from panel.viewable import Viewable
from panel.widgets import (
    AutocompleteInput, Button, ButtonIcon, Checkbox, DateRangeSlider,
    DateSlider, DatetimeRangeSlider, DatetimeSlider, EditableFloatSlider,
    EditableIntSlider, FileDownload, FileInput, FloatSlider, IntInput,
    IntRangeSlider, IntSlider, RangeSlider, SpeechToText, StaticText,
    Tabulator, TextInput, ToggleIcon,
)


def test_reactive_default_title():
    doc = ReactiveHTML().server_doc()

    assert doc.title == 'Panel Application'


def test_reactive_servable_title():
    doc = Document()

    session_context = unittest.mock.Mock()

    with patch_curdoc(doc):
        doc._session_context = lambda: session_context
        ReactiveHTML().servable(title='A')
        ReactiveHTML().servable(title='B')

    assert doc.title == 'B'


def test_link():
    "Link two Reactive objects"

    class ReactiveLink(Reactive):

        a = param.Parameter()

    obj = ReactiveLink()
    obj2 = ReactiveLink()
    obj.link(obj2, a='a')
    obj.a = 1

    assert obj.a == 1
    assert obj2.a == 1


def test_link_change_from_other_thread_not_dropped():
    source, target = IntInput(value=0), IntInput(value=0)
    source.link(target, value='value')
    entered, release = threading.Event(), threading.Event()

    def block(event):
        if event.new == 1:
            entered.set()
            release.wait(5)

    target.param.watch(block, 'value')
    thread = threading.Thread(target=source.param.update, kwargs={'value': 1})
    thread.start()
    try:
        assert entered.wait(5)
        # The link is still propagating the first change on the other thread
        source.value = 2
    finally:
        release.set()
        thread.join(5)

    assert target.value == 2


def test_link_holoviews_stream():
    "Link a Reactive object to a HoloViews stream"
    try:
        import holoviews as hv
    except ImportError:
        pytest.skip("holoviews not available")

    class ReactiveLink(Reactive):
        selection = param.List(default=[])

    obj = ReactiveLink()
    stream = hv.streams.Selection1D()
    obj.link(stream, selection='index')
    obj.selection = [0, 1]
    assert stream.index == [0, 1]


def test_param_rename():
    "Test that Reactive renames params and properties"

    class ReactiveRename(Reactive):

        a = param.Parameter()

        _rename = {'a': 'b'}

    obj = ReactiveRename()

    params = obj._process_property_change({'b': 1})
    assert params == {'a': 1}

    properties = obj._process_param_change({'a': 1})
    assert properties == {'b': 1}


def test_link_properties_nb(document, comm):

    class ReactiveLink(Reactive):

        text = param.String(default='A')

    obj = ReactiveLink()
    div = Div()

    # Link property and check bokeh js property callback is defined
    obj._link_props(div, ['text'], document, div, comm)
    assert 'text' in div._callbacks

    # Assert callback is set up correctly
    cb = div._callbacks['text'][0]
    assert isinstance(cb, partial)
    assert cb.args == (document, div.ref['id'], comm, None)
    assert cb.func == obj._comm_change


def test_link_properties_server(document):

    class ReactiveLink(Reactive):

        text = param.String(default='A')

    obj = ReactiveLink()
    div = Div()

    # Link property and check bokeh callback is defined
    obj._link_props(div, ['text'], document, div)
    assert 'text' in div._callbacks

    # Assert callback is set up correctly
    cb = div._callbacks['text'][0]
    assert isinstance(cb, partial)
    assert cb.args == (document, div.ref['id'], None)
    assert cb.func == obj._server_change


def test_link_properties_shared_callback(document):

    class ReactiveLink(Reactive):

        text = param.String(default='A')

        visible = param.Boolean(default=True)

    obj = ReactiveLink()
    div = Div()

    obj._link_props(div, ['text', 'visible'], document, div)
    assert div._callbacks['text'] == div._callbacks['visible']
    assert len(div._callbacks['text']) == 1

    div.text = 'B'
    div.visible = False
    assert obj.text == 'B'
    assert not obj.visible


def test_register_events_shared_callback_without_signature_check(document, monkeypatch):
    import bokeh.util.callback_manager as callback_manager

    from bokeh.events import ButtonClick
    from bokeh.models import Button as BkButton

    def check(*args, **kwargs):
        raise AssertionError('Callback signature should not be inspected')

    obj = Reactive()
    model = BkButton()
    with monkeypatch.context() as m:
        m.setattr(callback_manager, '_nargs', check)
        m.setattr(callback_manager, '_check_callback', check)
        obj._register_events('button_click', 'menu_item_click', model=model, doc=document, comm=None)

    assert {'button_click', 'menu_item_click'} <= model.subscribed_events
    callbacks = model._event_callbacks['button_click']
    assert len(callbacks) == 1
    assert callbacks == model._event_callbacks['menu_item_click']
    assert callbacks[0].func == obj._server_event
    assert callbacks[0].args == (document,)

    events = []
    monkeypatch.setattr(obj, '_process_event', events.append, raising=False)
    event = ButtonClick(model)
    model._trigger_event(event)
    assert events == [event]


def test_link_properties_resolves_model_once_per_path(document, monkeypatch):
    obj = Reactive()
    child = Div()
    parent = Div()
    props = unittest.mock.Mock(wraps=Div.properties)
    with monkeypatch.context() as m:
        m.setattr(Div, 'properties', props)
        m.setattr(Div, 'nested', child, raising=False)
        obj._link_props(parent, ['text', 'visible', 'nested.text', 'nested.visible'], document, parent)

    assert props.call_count == 2
    for model, subpath in [(parent, None), (child, 'nested')]:
        assert model._callbacks['text'] == model._callbacks['visible']
        assert model._callbacks['text'][0].args[-1] == subpath


def test_link_properties_without_callback_registry(document):
    model = unittest.mock.Mock(spec=['on_change'])
    Reactive()._link_props(model, ['text', 'visible'], document, Div())

    text, visible = model.on_change.call_args_list
    assert text.args[0] == 'text'
    assert visible.args == ('visible', text.args[1])


def test_link_properties_unknown_property(document):
    obj = Reactive()
    div = Div()

    with pytest.raises(AttributeError):
        obj._link_props(div, ['does_not_exist'], document, div)


def test_synced_params_cached_until_parameter_added():

    class ReactiveSynced(Reactive):

        a = param.Number(default=1)

    obj = ReactiveSynced()
    synced = obj._synced_params
    assert 'a' in synced
    assert obj._synced_params is synced
    assert ReactiveSynced()._synced_params is synced

    ReactiveSynced.param.add_parameter('b', param.Number(default=2))
    assert 'b' in obj._synced_params
    assert 'b' in obj._linkable_params


def test_param_mapping_reuses_class_plan_across_instances():
    hashes = []

    class Name(str):
        def __hash__(self):
            hashes.append(self)
            return super().__hash__()

    class Identity(Reactive):
        _rename = {Name('unused'): 'unused', 'hidden': None}

    first, second = Identity(), Identity()
    params = {'value': 2, 'hidden': True}
    assert first._process_param_change(params) == {'value': 2}
    hashes.clear()
    assert second._process_param_change(params) == {'value': 2}
    assert not hashes

    second._property_mapping = {'value': None, 'hidden': 'visible'}
    assert second._process_param_change(params) == {'visible': True}
    second._property_mapping['value'] = 'count'
    assert second._process_param_change(params) == {'count': 2, 'visible': True}
    assert first._process_param_change(params) == {'value': 2}


def test_param_mapping_preserves_order_and_dynamic_inputs():
    class Identity(Reactive):
        _rename = {'hidden': None, 'width': 'width'}

    class Renamed(Identity):
        _rename = {'alias': 'width'}

    params = {'alias': 3, 'hidden': True, 'width': 7, 'extra': []}
    obj = Identity()
    props = obj._process_param_change(params)
    assert list(props) == ['alias', 'width', 'extra', 'min_width']
    assert props['min_width'] == 7
    assert params['hidden'] is True
    obj._manual_params = ['width']
    assert obj._process_param_change(params) == {'alias': 3, 'extra': []}
    assert Renamed()._process_param_change(params)['width'] == 7
    assert Renamed()._process_param_change(dict(reversed(params.items())))['width'] == 3


def test_drop_default_properties():
    properties = {
        'text': 'A', 'visible': True, 'disabled': False, 'width': 100,
        'css_classes': [], 'styles': {}, 'tags': ['tag'], 'sizing_mode': None,
    }
    assert drop_default_properties(Div, properties) == {
        'text': 'A', 'width': 100, 'tags': ['tag']
    }

    # Values must match the type of the default to be dropped, bokeh
    # validation decides what happens to them otherwise.
    assert drop_default_properties(Div, {'visible': 1}) == {'visible': 1}
    assert drop_default_properties(Div, {'css_classes': ()}) == {'css_classes': ()}


def test_drop_default_properties_matches_bokeh(document):
    widget = IntSlider(start=0, end=10)
    properties = widget._get_properties(document)
    dropped = drop_default_properties(widget._widget_type, properties)
    assert dropped != properties

    full = widget._widget_type(**properties)
    filtered = widget._widget_type(**dropped)
    assert full._property_values == filtered._property_values


@pytest.mark.parametrize('slider_type', [RangeSlider, IntRangeSlider])
@pytest.mark.parametrize('jslink', [True, False])
def test_range_slider_controls_json(slider_type, jslink):
    slider = slider_type(start=0, end=10, value=(2, 5))
    controls = slider.controls(['value'], jslink=jslink)
    value_input = controls[-1]
    value_input.serializer = 'json'

    value_input._process_events({'value': '[3, 7]'})

    assert slider.value == (3, 7)
    assert value_input.value == (3, 7)

    slider.value = (4, 8)
    assert value_input.value == (4, 8)


def test_text_input_controls():
    text_input = TextInput()

    controls = text_input.controls()

    assert isinstance(controls, Tabs)
    assert len(controls) == 2
    wb1, wb2 = controls
    assert isinstance(wb1, WidgetBox)
    assert len(wb1) == 8
    name, label, value, disabled, *(ws) = wb1

    assert isinstance(value, TextInput)
    text_input.value = "New value"
    assert value.value == "New value"
    assert isinstance(name, StaticText)
    assert isinstance(disabled, Checkbox)

    not_checked = []
    for w in ws:
        if w.label == 'Value input':
            assert isinstance(w, TextInput)
        elif w.label == 'Placeholder':
            assert isinstance(w, TextInput)
            text_input.placeholder = "Test placeholder..."
            assert w.value == "Test placeholder..."
        elif w.label == 'Max length':
            assert isinstance(w, IntInput)
        elif w.label == 'Description':
            assert isinstance(w, TextInput)
            text_input.description = "Test description..."
            assert w.value == "Test description..."
        elif w.label == 'Label':
            assert isinstance(w, TextInput)
            text_input.description = "Test label..."
            assert w.value == ""
        else:
            not_checked.append(w)

    assert not not_checked

    assert isinstance(wb2, WidgetBox)

    params1 = {w.label.replace(" ", "_").lower() for w in wb2 if len(w.label)}
    params2 = set(Viewable.param) - {"background", "design", "stylesheets", "loading", "name"}
    # Background should be moved when Layoutable.background is removed.

    assert not len(params1 - params2)
    assert not len(params2 - params1)

def test_pass_widget_by_reference():
    int_input = IntInput(start=0, end=400, value=42)
    text_input = TextInput(width=int_input)

    assert text_input.width == 42

    int_input.value = 101

    assert text_input.width == 101

def test_pass_param_by_reference():
    int_input = IntInput(start=0, end=400, value=42)
    text_input = TextInput(width=int_input.param.value)

    assert text_input.width == 42

    int_input.value = 101

    assert text_input.width == 101

def test_pass_bind_function_by_reference():
    int_input = IntInput(start=0, end=400, value=42)
    fn = bind(lambda v: v + 10, int_input)
    text_input = TextInput(width=fn)

    assert text_input.width == 52

    int_input.value = 101

    assert text_input.width == 111

async def test_pass_bind_async_func_by_reference():
    int_input = IntInput(start=0, end=400, value=42)

    async def gen(v):
        return v + 10

    text_input = TextInput(width=bind(gen, int_input))

    await asyncio.sleep(0.01)
    assert text_input.width == 52

    int_input.value = 101

    await asyncio.sleep(0.01)
    assert text_input.width == 111

async def test_pass_bind_async_generator_by_reference():
    int_input = IntInput(start=0, end=400, value=42)

    async def gen(v):
        yield v + 10

    text_input = TextInput(width=bind(gen, int_input))

    await asyncio.sleep(0.01)
    assert text_input.width == 52

    int_input.value = 101

    await asyncio.sleep(0.01)
    assert text_input.width == 111

async def test_pass_bind_multi_async_generator_by_reference():
    int_input = IntInput(start=0, end=400, value=42)

    async def gen(v):
        yield v + 10
        yield v + 20

    text_input = TextInput(width=bind(gen, int_input))

    widths = []
    text_input.param.watch(lambda e: widths.append(e.new), 'width')

    await asyncio.sleep(0.01)
    assert text_input.width == 62

    int_input.value = 101

    await asyncio.sleep(0.01)
    assert widths == [52, 62, 111, 121]
    assert text_input.width == 121

def test_pass_refs():
    slider = IntSlider(value=5, start=1, end=10, label='Number')
    size = IntSlider(value=12, start=6, end=24, label='Size')

    def refs(number, size):
        return {
            'object': '*' * number,
            'styles': {'font-size': f'{size}pt'}
        }

    irefs = bind(refs, slider, size)

    md = Markdown(refs=irefs)

    assert md.object == '*****'
    assert md.styles == {'font-size': '12pt'}

    slider.value = 3
    assert md.object == '***'

    size.value = 7
    assert md.styles == {'font-size': '7pt'}

async def test_pass_refs_async():
    async def refs():
        yield {
            'object': '*****',
            'styles': {'font-size': '12pt'}
        }
        await asyncio.sleep(0.1)
        yield {
            'object': '***',
            'styles': {'font-size': '7pt'}
        }

    md = Markdown(refs=refs)

    await asyncio.sleep(0.01)

    assert md.object == '*****'
    assert md.styles == {'font-size': '12pt'}

    await asyncio.sleep(0.1)

    assert md.object == '***'
    assert md.styles == {'font-size': '7pt'}

async def test_pass_bind_multi_async_generator_by_reference_and_abort():
    int_input = IntInput(start=0, end=400, value=42)

    async def gen(v):
        yield v + 10
        await asyncio.sleep(0.1)
        yield v + 20

    text_input = TextInput(width=bind(gen, int_input))

    await asyncio.sleep(0.01)
    assert text_input.width == 52
    int_input.value = 101
    await asyncio.sleep(0.01)
    assert text_input.width == 111
    await asyncio.sleep(0.1)
    assert text_input.width == 121

def test_pass_parameterized_method_by_reference():

    class Test(param.Parameterized):

        a = param.Parameter(default=1)
        b = param.Parameter(default=2)

        @param.depends('a')
        def dep_a(self):
            return self.a

        @param.depends('dep_a', 'b')
        def dep_ab(self):
            return self.dep_a() + self.b

    test = Test()
    int_input = IntInput(start=0, end=400, value=test.dep_ab)

    assert int_input.value == 3

    test.a = 3

    assert int_input.value == 5

    test.b = 5

    assert int_input.value == 8

def test_pass_depends_function_by_reference():
    int_input = IntInput(start=0, end=400, value=42)
    fn = depends(int_input)(lambda v: v + 10)
    text_input = TextInput(width=fn)

    assert text_input.width == 52

    int_input.value = 101

    assert text_input.width == 111

def test_text_input_controls_explicit():
    text_input = TextInput()

    controls = text_input.controls(['placeholder', 'disabled'])

    assert isinstance(controls, WidgetBox)
    assert len(controls) == 3
    name, disabled, placeholder = controls

    assert isinstance(name, StaticText)
    assert isinstance(disabled, Checkbox)
    assert isinstance(placeholder, TextInput)

    text_input.disabled = True
    assert disabled.value

    text_input.placeholder = "Test placeholder..."
    assert placeholder.value == "Test placeholder..."

def test_property_change_does_not_boomerang(document, comm):
    text_input = TextInput(value='A')

    model = text_input.get_root(document, comm)

    assert model.value == 'A'
    model.value = 'B'
    with set_curdoc(document):
        text_input._process_events({'value': 'C'})

    assert model.value == 'B'
    assert text_input.value == 'C'

def test_in_process_change_event_cleaned_up(document, comm):
    checkbox = Checkbox(value=True)

    model = checkbox.get_root(document, comm)
    assert model.ref['id'] in checkbox._models

    with set_curdoc(document):
        checkbox._process_events({'active': True})

    assert document not in checkbox._in_process__events

def test_rapid_toggle_disabled(document, comm):
    button = Button(label="dummy")
    model = button.get_root(document, comm)

    assert model.disabled is False

    # Rapid toggle: True then immediately False
    button.disabled = True
    button.disabled = False

    assert model.disabled is False
    assert button.disabled is False
    assert not button._events.get(document)

def test_rapid_toggle_disabled_repeated(document, comm):
    button = Button(label="dummy")
    model = button.get_root(document, comm)

    for _ in range(5):
        button.disabled = True
        button.disabled = False

    assert model.disabled is False
    assert button.disabled is False
    assert not button._events.get(document)

def test_python_update_clears_stale_events(document, comm):
    text_input = TextInput(value='A')
    model = text_input.get_root(document, comm)

    # Simulate stale frontend event contaminating _events
    text_input._events[document] = {'value': 'stale'}

    # Python sets a new value
    text_input.value = 'C'

    assert model.value == 'C'
    assert text_input.value == 'C'
    assert 'value' not in text_input._events.get(document, {})

def test_boomerang_value_is_skipped(document, comm):
    # When the Python update matches the recorded frontend value
    # it is a boomerang echo and must not be re-pushed to the model.
    text_input = TextInput(value='A')
    model = text_input.get_root(document, comm)

    # Prime _events as if the frontend just pushed 'frontend'
    text_input._events[document] = {'value': 'frontend'}

    # Python sets the same value — treated as a boomerang echo
    text_input.value = 'frontend'

    # Model stays at its original value since the echo is skipped
    assert model.value == 'A'
    assert text_input.value == 'frontend'
    assert 'value' not in text_input._events.get(document, {})

def test_reactive_html_child_config_data_model_name():

    class ChildConfigNaming(ReactiveHTML):

        _icon_html = param.String(default='<img>')

        _child_config = {'_icon_html': 'literal'}

        _template = '<div id="div">${_icon_html}</div>'

    assert ChildConfigNaming._data_model.__name__.startswith('ChildConfigNaming')

def test_reactive_html_basic():

    class Test(ReactiveHTML):

        int = param.Integer(default=3, doc='An integer')

        float = param.Number(default=3.14, doc='A float')

        _template = '<div id="div" width=${int}></div>'

    data_model = Test._data_model
    assert data_model.__name__ == 'Test1'

    properties = data_model.properties()
    assert 'int' in properties
    assert 'float' in properties

    int_prop = data_model.lookup('int')
    assert isinstance(int_prop.property, bp.Int)
    assert int_prop.class_default(data_model) == 3

    float_prop = data_model.lookup('float')
    assert isinstance(float_prop.property, bp.Either)
    assert float_prop.class_default(data_model) == 3.14

    assert Test._node_callbacks == {}

    test = Test()
    root = test.get_root()
    assert test._attrs == {'div': [('width', ['int'], '{int}')]}
    assert root.callbacks == {}
    assert root.events == {}

def test_reactive_html_no_id_param_error():

    with pytest.raises(ValueError) as excinfo:
        class Test(ReactiveHTML):
            width = param.Number(default=200)

            _template = '<div width=${width}></div>'

    assert "Found <div> node with the `width` attribute referencing the `width` parameter." in str(excinfo.value)

def test_reactive_html_no_id_method_error():

    with pytest.raises(ValueError) as excinfo:
        class Test(ReactiveHTML):

            _template = '<div onclick=${_onclick}></div>'

            def _onclick(self):
                pass
    assert "Found <div> node with the `onclick` callback referencing the `_onclick` method." in str(excinfo.value)

def test_reactive_html_dom_events():

    class TestDOMEvents(ReactiveHTML):

        int = param.Integer(default=3, doc='An integer')

        float = param.Number(default=3.14, doc='A float')

        _template = '<div id="div" width=${int}></div>'

        _dom_events = {'div': ['change']}

    data_model = TestDOMEvents._data_model
    assert data_model.__name__ == 'TestDOMEvents1'

    properties = data_model.properties()
    assert 'int' in properties
    assert 'float' in properties

    int_prop = data_model.lookup('int')
    assert isinstance(int_prop.property, bp.Int)
    assert int_prop.class_default(data_model) == 3

    float_prop = data_model.lookup('float')
    assert isinstance(float_prop.property, bp.Either)
    assert float_prop.class_default(data_model) == 3.14

    assert TestDOMEvents._node_callbacks == {}

    test = TestDOMEvents()
    root = test.get_root()
    assert test._attrs == {'div': [('width', ['int'], '{int}')]}
    assert root.callbacks == {}
    assert root.events == {'div': {'change': True}}

def test_reactive_html_inline():
    class TestInline(ReactiveHTML):

        int = param.Integer(default=3, doc='An integer')

        _template = '<div id="div" onchange=${_div_change} width=${int}></div>'

        def _div_change(self, event):
            pass

    data_model = TestInline._data_model
    assert data_model.__name__ == 'TestInline1'

    properties = data_model.properties()
    assert 'int' in properties

    int_prop = data_model.lookup('int')
    assert isinstance(int_prop.property, bp.Int)
    assert int_prop.class_default(data_model) == 3

    assert TestInline._node_callbacks == {'div': [('onchange', '_div_change')]}
    assert TestInline._inline_callbacks == [('div', 'onchange', '_div_change')]

    test = TestInline()
    root = test.get_root()
    assert test._attrs == {
        'div': [
            ('onchange', [], '{_div_change}'),
            ('width', ['int'], '{int}')
        ]
    }
    assert root.callbacks == {'div': [('onchange', '_div_change')]}
    assert root.events == {}

    test.on_event('div', 'click', print)
    assert root.events == {'div': {'click': False}}

def test_reactive_html_children():

    class TestChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = '<div id="div">${children}</div>'

    assert TestChildren._node_callbacks == {}
    assert TestChildren._inline_callbacks == []
    assert TestChildren._parser.children == {'div': 'children'}

    widget = TextInput()
    test = TestChildren(children=[widget])
    root = test.get_root()
    assert test._attrs == {}
    assert root.children == {'div': [widget._models[root.ref['id']][0]]}
    assert len(widget._models) == 1
    assert test._panes == {'children': [widget]}

    widget_new = TextInput()
    test.children = [widget_new]
    assert len(widget._models) == 0
    assert root.children == {'div': [widget_new._models[root.ref['id']][0]]}
    assert test._panes == {'children': [widget_new]}

    test._cleanup(root)
    assert len(test._models) == 0
    assert len(widget_new._models) == 0

def test_reactive_html_child_not_resolved_as_reference(document, comm):

    class TestChild(ReactiveHTML):

        child = param.Parameter()

        _template = '<div id="child">${child}</div>'

    button = Button(label='Click')
    component = TestChild(child=button)

    assert component.child is button
    assert component.param.child.allow_refs is False

    model = component.get_root(document, comm)
    ref = model.ref['id']
    assert model.children == {'child': [button._models[ref][0]]}

    replacement = TextInput(value='Replacement')
    component.child = replacement

    assert component.child is replacement
    assert model.children == {'child': [replacement._models[ref][0]]}
    assert ref not in button._models

@pytest.mark.parametrize('mode', ['model', 'literal', 'template'])
def test_reactive_html_child_resolves_reference(mode):

    class TestChild(ReactiveHTML):

        child = param.Parameter(allow_refs=True) if mode == 'model' else param.Parameter()

        _child_config = {'child': mode}
        _template = '<div id="child">${child}</div>'

    source = TextInput(value='Initial')
    component = TestChild(child=source)

    assert component.child == 'Initial'
    source.value = 'Updated'
    assert component.child == 'Updated'

@pytest.mark.parametrize('default', [0, None])
def test_reactive_html_numeric_literal_child(default, document, comm):

    class CustomGauge(ReactiveHTML):

        value = param.Integer(default=default, bounds=(0, 100), allow_None=default is None)

        _child_config = {'value': 'literal'}
        _template = '<div id="container">${value}</div>'

    gauge = CustomGauge(value=55)
    model = gauge.get_root(document, comm)

    assert model.data.value == '55'
    assert gauge.value == 55

    gauge.value = 0
    assert model.data.value == '0'
    assert gauge.value == 0

    if default is None:
        gauge.value = None
        assert model.data.value is None

def test_reactive_html_templated_children():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {% for option in children %}
        <option id="option-{{ loop.index0 }}">${children[{{ loop.index0 }}]}</option>
        {% endfor %}
        </div>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {'option': 'children'}

    widget = TextInput()
    test = TestTemplatedChildren(children=[widget])
    root = test.get_root()
    assert test._attrs == {}
    assert root.looped == ['option']
    assert root.children == {'option': [widget._models[root.ref['id']][0]]}
    assert test._panes == {'children': [widget]}

    widget_new = TextInput()
    test.children = [widget_new]
    assert len(widget._models) == 0
    assert root.children == {'option': [widget_new._models[root.ref['id']][0]]}
    assert test._panes == {'children': [widget_new]}

def test_reactive_html_templated_dict_children():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.Dict(default={})

        _template = """
        <select id="select">
        {% for key, option in children.items() %}
        <option id="option-{{ loop.index0 }}">${children[{{ key }}]}</option>
        {% endfor %}
        </div>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {'option': 'children'}

    widget = TextInput()
    test = TestTemplatedChildren(children={'test': widget})
    root = test.get_root()
    assert test._attrs == {}
    assert root.looped == ['option']
    assert root.children == {'option': [widget._models[root.ref['id']][0]]}
    assert test._panes == {'children': [widget]}
    widget_model = widget._models[root.ref['id']][0]

    widget_new = TextInput()
    test.children = {'test': widget_new, 'test2': widget}
    assert len(widget._models) == 1
    assert root.children == {
        'option': [
            widget_new._models[root.ref['id']][0],
            widget_model
        ]
    }
    assert test._panes == {'children': [widget_new, widget]}

def test_reactive_html_templated_children_add_loop_id():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {%- for option in children %}
          <option id="option">${children[{{ loop.index0 }}]}</option>
        {%- endfor %}
        </select>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {'option': 'children'}

    test = TestTemplatedChildren(children=['A', 'B', 'C'])

    assert test._get_template()[0] == """
        <select id="select-${id}">
          <option id="option-0-${id}"></option>
          <option id="option-1-${id}"></option>
          <option id="option-2-${id}"></option>
        </select>
        """

    model = test.get_root()
    assert test._attrs == {}
    assert model.looped == ['option']

def test_reactive_html_templated_children_add_loop_id_and_for_loop_var():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {%- for option in children %}
          <option id="option">${option}</option>
        {%- endfor %}
        </select>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {'option': 'children'}

    test = TestTemplatedChildren(children=['A', 'B', 'C'])

    assert test._get_template()[0] == """
        <select id="select-${id}">
          <option id="option-0-${id}"></option>
          <option id="option-1-${id}"></option>
          <option id="option-2-${id}"></option>
        </select>
        """
    model = test.get_root()
    assert test._attrs == {}
    assert model.looped == ['option']

def test_reactive_html_templated_children_add_loop_id_and_for_loop_var_insensitive_to_spaces():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {%- for option in children %}
          <option id="option">${ option   }</option>
        {%- endfor %}
        </select>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {'option': 'children'}

    test = TestTemplatedChildren(children=['A', 'B', 'C'])

    assert test._get_template()[0] == """
        <select id="select-${id}">
          <option id="option-0-${id}"></option>
          <option id="option-1-${id}"></option>
          <option id="option-2-${id}"></option>
        </select>
        """
    model = test.get_root()
    assert test._attrs == {}
    assert model.looped == ['option']

def test_reactive_html_scripts_linked_properties_assignment_operator():

    for operator in ['', '+', '-', '*', '\\', '%', '**', '>>', '<<', '>>>', '&', '^', '&&', '||', '??']:
        for sep in [' ', '']:

            class TestScripts(ReactiveHTML):

                clicks = param.Integer()

                _template = "<div id='test'></div>"

                _scripts = {'render': f'test.onclick = () => {{ data.clicks{sep}{operator}= 1 }}'}

            assert TestScripts()._linked_properties == ('clicks',)

@pytest.mark.parametrize('expr', [
    'data.hb--', 'data.hb++', '--data.hb', '++data.hb', '-- data.hb', 'data.hb --',
    'x = data.hb-- > 0', 'data.c = 0 < --data.hb ? 1 : 2',
])
def test_reactive_html_scripts_linked_properties_increment_decrement(expr):

    class TestScripts(ReactiveHTML):

        hb = param.Integer()

        _template = "<div id='test'></div>"

        _scripts = {'render': f'{expr}'}

    assert 'hb' in TestScripts()._linked_properties

@pytest.mark.parametrize('expr', [
    'data.hb == 1', 'data.hb === 1', 'data.hb != 1', 'data.hb !== 1',
    'data.hb <= 1', 'data.hb >= 1', 'data.hb < 1', 'data.hb > 1', 'data.hb + 1',
])
def test_reactive_html_scripts_linked_properties_ignores_comparison(expr):

    class TestScripts(ReactiveHTML):

        hb = param.Integer()

        _template = "<div id='test'></div>"

        _scripts = {'render': f'if ({expr}) {{ }}'}

    assert TestScripts()._linked_properties == ()

def test_reactive_html_scripts_update_before_init_does_not_change_shared_scripts():

    class TestScripts(ReactiveHTML):

        _template = '<div id="test"></div>'

        _scripts = {'render': 'data.clicks += 1'}

        def __init__(self, **params):
            self._scripts.update({'render': 'data.clicks += 2'})
            super().__init__(**params)

    with pytest.raises(AttributeError):
        TestScripts()

    with pytest.raises(TypeError):
        TestScripts._scripts['render'] = 'data.clicks += 2'

    assert TestScripts._scripts['render'] == 'data.clicks += 1'

def test_reactive_html_templated_literal_add_loop_id_and_for_loop_var():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {%- for option in children %}
          <option id="option">{{ option }}</option>
        {%- endfor %}
        </select>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {}

    test = TestTemplatedChildren(children=['A', 'B', 'C'])

    assert test._get_template()[0] == """
        <select id="select-${id}">
          <option id="option-0-${id}">A</option>
          <option id="option-1-${id}">B</option>
          <option id="option-2-${id}">C</option>
        </select>
        """
    model = test.get_root()
    assert test._attrs == {}
    assert model.looped == ['option']

def test_reactive_html_templated_literal_add_loop_id_and_for_loop_var_insensitive_to_spaces():

    class TestTemplatedChildren(ReactiveHTML):

        children = param.List(default=[])

        _template = """
        <select id="select">
        {%- for option in children %}
          <option id="option">{{option   }}</option>
        {%- endfor %}
        </select>
        """

    assert TestTemplatedChildren._node_callbacks == {}
    assert TestTemplatedChildren._inline_callbacks == []
    assert TestTemplatedChildren._parser.children == {}

    test = TestTemplatedChildren(children=['A', 'B', 'C'])

    assert test._get_template()[0] == """
        <select id="select-${id}">
          <option id="option-0-${id}">A</option>
          <option id="option-1-${id}">B</option>
          <option id="option-2-${id}">C</option>
        </select>
        """
    model = test.get_root()
    assert test._attrs == {}
    assert model.looped == ['option']

def test_reactive_html_templated_variable_not_in_declared_node():
    with pytest.raises(ValueError) as excinfo:
        class TestTemplatedChildren(ReactiveHTML):

            children = param.List(default=[])

            _template = """
            <select>
            {%- for option in children %}
            <option id="option">{{option   }}</option>
            {%- endfor %}
            </select>
            """
    assert 'could not be expanded because the <select> node' in str(excinfo)
    assert '{%- for option in children %}' in str(excinfo)


def test_reactive_value_update_skips_design_lookup(document, comm, monkeypatch):
    slider = IntSlider(start=0, end=10)
    model = slider.get_root(document, comm)
    design = unittest.mock.PropertyMock(return_value=slider._design)
    monkeypatch.setattr(IntSlider, '_design', design)

    slider.value = 1

    assert model.value == 1
    design.assert_not_called()


def test_reactive_design_stylesheets_update(document, comm):
    widget = TextInput(stylesheets=[':host { --design-background-color: red }'])

    model = widget.get_root(document, comm)

    assert len(model.stylesheets) == 5
    assert model.stylesheets[-1] == widget.stylesheets[0]

    widget.stylesheets = [':host { --design-background-color: blue }']

    assert len(model.stylesheets) == 5
    assert model.stylesheets[-1] == widget.stylesheets[0]


def test_reactive_stylesheets_shared_component_across_documents(document, comm):
    """A reused component's stylesheets belong to each notebook output's document."""
    other_doc = Document()
    widget = TextInput(stylesheets=['https://example.com/custom.css'])

    with set_curdoc(document):
        model1 = widget.get_root(document, comm)
        document.add_root(model1)
        model2 = widget.get_root(other_doc, comm)
        other_doc.add_root(model2)

        widget.stylesheets = ['https://example.com/updated.css']

    for model, doc in ((model1, document), (model2, other_doc)):
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        assert any(
            isinstance(sts, ImportedStyleSheet) and sts.url == 'https://example.com/updated.css'
            for sts in model.stylesheets
        )
        doc.to_json()
    assert not {
        id(sts) for sts in model1.stylesheets if isinstance(sts, ImportedStyleSheet)
    } & {
        id(sts) for sts in model2.stylesheets if isinstance(sts, ImportedStyleSheet)
    }


def test_reactive_pane_stylesheets_shared_across_documents(document, comm):
    """Updating a pane reused in notebook outputs keeps stylesheets document-local."""
    other_doc = Document()
    pane = Markdown('first')

    with set_curdoc(document):
        model1 = pane.get_root(document, comm)
        document.add_root(model1)
        model2 = pane.get_root(other_doc, comm)
        other_doc.add_root(model2)
        pane.object = 'second'

    assert model1.text == model2.text
    for model, doc in ((model1, document), (model2, other_doc)):
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        doc.to_json()


def test_reactive_html_stylesheet_updates_across_documents(document, comm):
    """ReactiveHTML updates do not share stylesheet models across outputs."""
    other_doc = Document()
    component = ReactiveHTML(stylesheets=['https://example.com/first.css'])

    with set_curdoc(document):
        model1 = component.get_root(document, comm)
        document.add_root(model1)
        model2 = component.get_root(other_doc, comm)
        other_doc.add_root(model2)
        shared = ImportedStyleSheet(url='https://example.com/shared.css')
        process = component._process_param_change

        def add_shared(params):
            props = process(params)
            if 'stylesheets' in props:
                props['stylesheets'].append(shared)
            return props

        component._process_param_change = add_shared
        component.stylesheets = ['https://example.com/second.css']

    for model, doc in ((model1, document), (model2, other_doc)):
        assert any(
            isinstance(sts, ImportedStyleSheet) and sts.url == 'https://example.com/shared.css'
            for sts in model.stylesheets
        )
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        doc.to_json()


def test_reactive_destroyed_stylesheet_dropped(document, comm):
    # Regression: https://github.com/holoviz/panel/issues/8106
    widget = Markdown('foo')

    # Emulates a Design injecting a stylesheet that was destroyed along
    # with the Document it was originally rendered into. Patched on the
    # instance since subclassing a Pane would register a new pane type.
    process_param_change = widget._process_param_change

    def _process_param_change(params):
        props = process_param_change(params)
        if 'stylesheets' in props:
            props['stylesheets'] = [*props['stylesheets'], ImportedStyleSheet()]
        return props

    widget._process_param_change = _process_param_change

    model = widget.get_root(document, comm)

    assert all(
        stylesheet_url(sts) is not None for sts in model.stylesheets
        if isinstance(sts, ImportedStyleSheet)
    )
    # The Document must remain serializable
    document.to_json()

def test_reactive_stylesheet_resolution_reuses_static_css(document, monkeypatch):
    import panel.reactive as reactive

    from panel.config import config

    process = unittest.mock.Mock(wraps=reactive.process_raw_css)
    monkeypatch.setattr(reactive, 'process_raw_css', process)
    css = ':host { --test-plan: red; }'
    with config.set(raw_css=[css]):
        first = TextInput().get_root(document)
        second = TextInput().get_root(document)
        assert css in first.stylesheets and css in second.stylesheets
        assert process.call_count == 1
        config.raw_css.append(':host { --test-plan: blue; }')
        third = TextInput().get_root(document)
        assert config.raw_css[-1] in third.stylesheets
        assert config.raw_css[-1] not in first.stylesheets


def test_reactive_stylesheets_not_constructed_per_component(document, comm, monkeypatch):
    with set_curdoc(document):
        TextInput(stylesheets=['https://example.com/custom.css']).get_root(document, comm)

        constructed = []
        init = ImportedStyleSheet.__init__

        def spy(self, *args, **kwargs):
            constructed.append(kwargs.get('url'))
            init(self, *args, **kwargs)

        monkeypatch.setattr(ImportedStyleSheet, '__init__', spy)
        widget = TextInput(stylesheets=['https://example.com/custom.css'])
        model = widget.get_root(document, comm)
        widget.stylesheets = ['https://example.com/other.css']

    assert constructed == ['https://example.com/other.css']
    urls = [stylesheet_url(sts) for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet)]
    assert 'https://example.com/other.css' in urls
    assert 'https://example.com/custom.css' not in urls


def test_reactive_stylesheets_shared_within_document_only(document, comm):
    other_doc = Document()
    with set_curdoc(document):
        model1 = TextInput(stylesheets=['https://example.com/custom.css']).get_root(document, comm)
        model2 = TextInput(stylesheets=['https://example.com/custom.css']).get_root(document, comm)
    with set_curdoc(other_doc):
        model3 = TextInput(stylesheets=['https://example.com/custom.css']).get_root(other_doc, comm)

    def imported(model):
        return {
            stylesheet_url(sts): sts for sts in model.stylesheets
            if isinstance(sts, ImportedStyleSheet)
        }

    sts1, sts2, sts3 = imported(model1), imported(model2), imported(model3)
    assert sts1.keys() == sts2.keys() == sts3.keys()
    assert all(sts1[url] is sts2[url] for url in sts1)
    assert not any(sts1[url] is sts3[url] for url in sts1)


def test_reactive_recreates_destroyed_stylesheet(document, comm):
    with set_curdoc(document):
        widget1 = TextInput()
        widget1.get_root(document, comm)

        cache = state._stylesheets[document]
        assert cache
        stale = list(cache.values())

        # Bokeh clears the property values of every model on a Document
        # when the Document is destroyed at the end of a session
        for stylesheet in stale:
            stylesheet.destroy()

        widget2 = TextInput()
        model2 = widget2.get_root(document, comm)

    stale_ids = {id(stylesheet) for stylesheet in stale}
    for stylesheet in model2.stylesheets:
        if isinstance(stylesheet, ImportedStyleSheet):
            assert stylesheet_url(stylesheet) is not None
            assert id(stylesheet) not in stale_ids

def test_reactive_loading_css_shared_per_document(document, comm):
    other_doc = Document()
    widget1, widget2 = TextInput(), TextInput()

    with set_curdoc(document):
        model1 = widget1.get_root(document, comm)
        model2 = widget2.get_root(document, comm)
        model3 = widget1.get_root(other_doc, comm)
        document.add_root(model1)
        document.add_root(model2)
        other_doc.add_root(model3)

    loading1, loading2, loading3 = (m.stylesheets[0] for m in (model1, model2, model3))
    assert isinstance(loading1, InlineStyleSheet)
    assert loading1.css == loading_css()
    assert loading1 is loading2
    assert loading1 is not loading3
    assert loading1.document is document
    assert loading3.document is other_doc

    # A stylesheets update keeps the shared instance
    widget1.stylesheets = ['.custom { color: red; }']
    assert model1.stylesheets[0] is loading1
    assert model3.stylesheets[0] is loading3
    document.to_json()
    other_doc.to_json()

def test_reactive_recreates_destroyed_loading_stylesheet(document, comm):
    with set_curdoc(document):
        widget1 = TextInput()
        model1 = widget1.get_root(document, comm)
        stale = model1.stylesheets[0]
        assert isinstance(stale, InlineStyleSheet)
        stale.destroy()

        widget2 = TextInput()
        model2 = widget2.get_root(document, comm)

    assert model2.stylesheets[0] is not stale
    assert model2.stylesheets[0].css == loading_css()

def test_reactive_attribute_no_name(document, comm):
    # Regression: https://github.com/holoviz/panel/pull/7655
    class CustomComponent2(ReactiveHTML):
        groups = param.ListSelector(default=["A"], objects=["A", "B"])
        _scripts = {"groups": "console.log(data.groups)"}

    component = CustomComponent2()
    component.get_root(document, comm)
    # Should not error out
    component.groups = []


def test_refs_enabled_before_super_in_edit_readonly():
    class Custom(Reactive):
        value = param.String(default='', constant=True)

        def __init__(self, **params):
            with edit_readonly(self):
                super().__init__(**params)

    source = TextInput(value='initial')
    obj = Custom()
    with edit_readonly(obj):
        obj.value = source.param.value
        source.value = 'updated'
        assert obj.value == 'updated'
    assert obj.param.value.constant


def test_refs_enabled_for_parameter_added_after_instantiation():
    class Custom(Reactive):
        value = param.Integer(default=0)

    Custom()
    Custom.param.add_parameter('other', param.String(default=''))
    source = TextInput(value='3')

    obj = Custom(other=source.param.value)
    assert obj.other == '3'

    source.value = '4'
    assert obj.other == '4'


def _scheduling_server_docs(n):
    """
    Documents that look like server sessions and queue their timeout and
    next tick callbacks so a test can run them in order.
    """
    scheduled, docs = [], []
    for _ in range(n):
        doc = Document()
        session_context = unittest.mock.Mock(session=None)
        doc._session_context = lambda session_context=session_context: session_context
        doc.add_timeout_callback = lambda cb, timeout: scheduled.append(cb)
        doc.add_next_tick_callback = scheduled.append
        docs.append(doc)
    return docs, scheduled

async def _run_scheduled(scheduled):
    while scheduled:
        result = scheduled.pop(0)()
        if asyncio.iscoroutine(result):
            await result

async def test_shared_component_changes_processed_per_document():
    widget = TextInput(value='')
    (doc_a, doc_b), scheduled = _scheduling_server_docs(2)
    model_a, model_b = widget.get_root(doc_a), widget.get_root(doc_b)
    seen = []
    widget.param.watch(lambda event: seen.append((state.curdoc, event.new)), 'value')

    # Both sessions send a change within the debounce period
    model_a.value = 'a'
    model_b.value = 'b'
    await _run_scheduled(scheduled)

    assert seen == [(doc_a, 'a'), (doc_b, 'b')]
    assert widget.value == 'b'
    assert model_a.value == 'b'
    assert model_b.value == 'b'
    assert not widget._events

async def test_shared_component_edits_during_render_keep_onload_session(document):
    widget = TextInput()
    (doc_a, doc_b), scheduled = _scheduling_server_docs(2)
    model_a, model_b = widget.get_root(doc_a), widget.get_root(doc_b)
    loaded = []

    def on_edit(event):
        state.onload(lambda: loaded.append((state.curdoc, event.new)))

    widget.param.watch(on_edit, 'value')
    finish = _render_blocked_after_reading_properties(widget, lambda: widget.get_root(document))
    try:
        model_a.value = 'a'
        model_b.value = 'b'
        await _run_scheduled(scheduled)
    finally:
        rendered = finish()

    state._on_load(doc_b)
    state._on_load(doc_a)
    assert loaded == [(doc_b, 'b'), (doc_a, 'a')]
    assert rendered.value == 'b'


async def test_shared_component_keeps_pending_edit_when_moved_between_layouts():
    widget = TextInput(value='old')
    source, target = Column(widget), Column()
    (doc,), scheduled = _scheduling_server_docs(1)
    doc.session_context.server_context = None
    root = Column(source, target).get_root(doc)
    doc.add_root(root)
    seen = []
    widget.param.watch(lambda event: seen.append(event.new), 'value')

    root.children[0].children[0].value = 'typed'
    with set_curdoc(doc):
        source.remove(widget)
        target.append(widget)
    moved = root.children[1].children[0]
    await _run_scheduled(scheduled)

    assert widget.value == 'typed'
    assert moved.value == 'typed'
    assert seen == ['typed']

def test_pending_edits_are_not_pickled():
    widget = TextInput(value='old')
    doc = Document()
    widget._events[doc] = {'value': 'pending'}

    restored = pickle.loads(pickle.dumps(widget))

    assert restored.value == 'old'
    assert not restored._events

def test_shared_component_cleanup_keeps_events_for_another_root():
    widget = TextInput()
    doc = Document()
    first = widget.get_root(doc)
    doc.add_root(first)
    doc.add_root(widget.get_root(doc))
    widget._events[doc] = {'value': 'pending'}

    widget._cleanup(first)

    assert widget._events[doc] == {'value': 'pending'}

def test_shared_component_cleanup_discards_only_closed_session_events():
    widget = TextInput()
    doc_a, doc_b = Document(), Document()
    doc_a.add_root(widget.get_root(doc_a))
    doc_b.add_root(widget.get_root(doc_b))
    widget._events[doc_a] = {'value': 'a'}
    widget._events[doc_b] = {'value': 'b'}

    ref = weakref.ref(doc_a)
    _cleanup_doc(doc_a, destroy=True)
    del doc_a
    gc.collect()

    assert ref() is None
    assert widget._events == {doc_b: {'value': 'b'}}

def test_other_session_update_keeps_in_process_events():
    widget = TextInput(value='')
    (doc,), scheduled = _scheduling_server_docs(1)
    widget.get_root(doc)
    entered, release = threading.Event(), threading.Event()
    in_process = []

    def watcher(event):
        entered.set()
        release.wait(5)
        in_process.append(dict(widget._in_process__events.get(doc, {})))

    widget.param.watch(watcher, 'value')

    def process():
        with set_curdoc(doc):
            widget._process_events({'value': 'b'})

    thread = threading.Thread(target=process)
    thread.start()
    try:
        assert entered.wait(5)
        # Another session updates the shared widget while the frontend
        # change is still being processed
        widget.placeholder = 'other'
    finally:
        release.set()
        thread.join(5)

    assert in_process == [{'value': 'b'}]
    assert not widget._in_process__events

async def test_in_process_events_not_visible_to_tasks_started_while_processing():
    widget = TextInput(value='')
    (doc,), scheduled = _scheduling_server_docs(1)
    widget.get_root(doc)
    tasks = []
    widget.param.watch(lambda event: tasks.append(asyncio.ensure_future(asyncio.sleep(0))), 'value')

    with set_curdoc(doc):
        widget._process_events({'value': 'b'})

    in_process = tasks[0].get_context().run(lambda: widget._in_process__events.get(doc))
    await asyncio.gather(*tasks)
    assert not in_process

def test_server_change_concurrent_with_change_event_is_not_lost():
    widget = TextInput(value='')
    (doc,), scheduled = _scheduling_server_docs(1)
    n = 100000
    barrier = threading.Barrier(2, timeout=5)
    sent = threading.Event()

    def frontend():
        barrier.wait()
        for i in range(n):
            widget._server_change(doc, 'ref', None, 'value', None, str(i))
        sent.set()

    def process():
        barrier.wait()
        while not sent.is_set() or scheduled:
            if scheduled:
                scheduled.pop(0)
                widget._change_event(doc)

    threads = [threading.Thread(target=frontend), threading.Thread(target=process)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
    finally:
        state._change_callbacks.pop(doc, None)

    assert widget.value == str(n-1)
    assert not widget._events


def test_param_change_updates_remaining_documents_after_empty_update():
    class DocumentDependent(TextInput):

        def _update_properties(self, *events, doc):
            if doc is doc_a:
                return {}
            return super()._update_properties(*events, doc=doc)

    doc_a, doc_b = Document(), Document()
    widget = DocumentDependent(value='')
    widget.get_root(doc_a)
    model_b = widget.get_root(doc_b)

    widget.value = 'new'

    assert model_b.value == 'new'


@pytest.mark.parametrize('component', [Tabulator, Perspective])
@pytest.mark.parametrize('operation', ['stream', 'patch'])
@pytest.mark.parametrize('closing', ['removed', 'destroyed'])
def test_data_update_skips_closing_view(component, operation, closing, monkeypatch):
    pd = pytest.importorskip('pandas')
    table = component(pd.DataFrame({'a': [1, 2]}))
    doc = Document()
    first = table.get_root(doc)
    second = table.get_root(Document())
    changes = []
    first.source.on_change('data', lambda attr, old, new: changes.append(new))

    class ClosingViews(dict):
        def __contains__(self, key):
            present = super().__contains__(key)
            if key == first.id:
                self.pop(key, None)
            return present

    if closing == 'removed':
        monkeypatch.setattr(type(state), '_views', ClosingViews(state._views))
    else:
        monkeypatch.delattr(doc, '_roots')

    if operation == 'stream':
        table.stream({'a': [3]})
        assert list(second.source.data['a']) == [1, 2, 3]
    else:
        table.patch({'a': [(0, 3)]})
        assert list(second.source.data['a']) == [3, 2]
    if closing == 'destroyed':
        assert not changes


@pytest.mark.parametrize('component', [Tabulator, Perspective])
@pytest.mark.parametrize('operation', ['stream', 'patch'])
@pytest.mark.parametrize('closing', ['cleanup', 'destroyed', 'replaced'])
async def test_scheduled_data_update_skips_closed_view(component, operation, closing, monkeypatch):
    pd = pytest.importorskip('pandas')
    table = component(pd.DataFrame({'a': [1, 2]}))
    (doc, other), scheduled = _scheduling_server_docs(2)
    doc.session_context.server_context = None
    layout = Column(table)
    root = layout.get_root(doc)
    first, second = root.children[0], table.get_root(other)

    if operation == 'stream':
        table.stream({'a': [3]})
    else:
        table.patch({'a': [(0, 3)]})
    assert len(scheduled) == 2
    if closing == 'destroyed':
        monkeypatch.delattr(doc, '_roots')
    else:
        with set_curdoc(doc):
            layout.clear()
            if closing == 'replaced':
                layout.append(table)
                assert root.children[0] is not first
    changes = []
    first.source.on_change('data', lambda attr, old, new: changes.append(first))
    second.source.on_change('data', lambda attr, old, new: changes.append(second))
    await _run_scheduled(scheduled)

    assert changes == [second]


@pytest.mark.parametrize('component', [Markdown, Bokeh])
async def test_scheduled_pane_update_skips_destroyed_document(component, monkeypatch):
    (doc,), scheduled = _scheduling_server_docs(1)
    pane = component('old' if component is Markdown else Div(text='old'))
    root = Column(pane).get_root(doc)
    model = root.children[0]

    pane.object = 'new' if component is Markdown else Div(text='new')
    assert scheduled
    monkeypatch.delattr(doc, '_roots')
    await _run_scheduled(scheduled)

    assert pane._models[root.id][0] is model
    assert 'old' in model.text


def test_pane_replacement_skips_removed_template_root(document, monkeypatch):
    pane = Bokeh(Div(text='old'))
    template = Template('{{ embed(roots.A) }}')
    template.add_panel('A', pane)
    template._init_doc(document)
    ref = state._fake_roots[-1]
    monkeypatch.setattr(state, '_fake_roots', [ref, 'removed'])
    pane.object = Div(text='new')
    assert pane._models[ref][0] is pane.object


def test_pane_replacement_skips_closing_view(monkeypatch):
    pane = Bokeh(Div(text='old'))
    layout = Column(pane)
    first = layout.get_root(Document())
    second = layout.get_root(Document())
    get_model = pane._get_model

    def close_during_render(*args, **kwargs):
        model = get_model(*args, **kwargs)
        state._views.pop(first.id, None)
        return model

    monkeypatch.setattr(pane, '_get_model', close_during_render)
    pane.object = Div(text='new')
    assert first.id not in pane._models
    assert second.children[0].text == 'new'


def test_child_replacement_skips_preprocessing_destroyed_view(monkeypatch):
    layout = Column('old')
    doc = Document()
    first = layout.get_root(doc)
    second = layout.get_root(Document())
    processed = []
    layout._hooks.append(lambda view, root: processed.append(root))
    first.on_change('children', lambda attr, old, new: monkeypatch.delattr(doc, '_roots'))

    layout[0] = Markdown('new')

    assert processed == [second]


def test_update_skips_view_destroyed_after_lookup(document, monkeypatch):
    widget = TextInput(value='')
    model = widget.get_root(document)

    class DestroyedOnLookup(dict):
        def get(self, key, default=None):
            return self.pop(key, default)

        def __contains__(self, key):
            return self.get(key) is not None

    views = DestroyedOnLookup({model.id: state._views[model.id]})
    monkeypatch.setattr(type(state), '_views', views)
    widget.value = 'new'

    assert not views
    assert model.value == ''


def test_reactive_html_classes_defined_concurrently_get_unique_model_names():
    n_threads, n_classes = 8, 10
    barrier = threading.Barrier(n_threads, timeout=5)
    names = []

    def define():
        barrier.wait()
        for _ in range(n_classes):
            # An app script defining a component, run by several sessions
            cls = type('Concurrent', (ReactiveHTML,), {'_template': '<div></div>'})
            names.append(cls._data_model.__name__)

    threads = [threading.Thread(target=define) for _ in range(n_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(names) == n_threads * n_classes
    assert len(set(names)) == len(names)


def _render_blocked_after_reading_properties(obj, render):
    """
    Runs render on a thread and returns once obj has read its
    properties, together with a function finishing the render.
    """
    entered, release = threading.Event(), threading.Event()
    get_properties = obj._get_properties

    def blocking_get_properties(doc):
        properties = get_properties(doc)
        if not entered.is_set():
            entered.set()
            release.wait(5)
        return properties

    obj._get_properties = blocking_get_properties
    result = []
    thread = threading.Thread(target=lambda: result.append(render()))
    thread.start()
    assert entered.wait(5)

    def finish():
        release.set()
        thread.join(5)
        del obj._get_properties
        return result[0]

    return finish


def test_render_concurrent_with_param_change_is_not_stale(document, comm):
    widget = TextInput(value='a')
    finish = _render_blocked_after_reading_properties(
        widget, lambda: widget.get_root(document, comm)
    )
    try:
        widget.value = 'b'
    finally:
        model = finish()

    assert model.value == 'b'


def test_render_concurrent_with_objects_change_is_not_stale(document, comm):
    col = Column('a')
    finish = _render_blocked_after_reading_properties(
        col, lambda: col.get_root(document, comm)
    )
    try:
        col.append('b')
    finally:
        model = finish()

    assert len(model.children) == 2
    assert model.children[1].text == '&lt;p&gt;b&lt;/p&gt;\n'


def test_render_releases_child_removed_before_registration(document, comm):
    child = TextInput()
    col = Column(child)
    finish = _render_blocked_after_reading_properties(
        col, lambda: col.get_root(document, comm)
    )
    try:
        col.clear()
    finally:
        model = finish()

    assert not model.children
    assert model.ref['id'] not in child._models


def test_render_concurrent_with_pane_object_change_is_not_stale(document, comm):
    md = Markdown('a')
    finish = _render_blocked_after_reading_properties(
        md, lambda: md.get_root(document, comm)
    )
    try:
        md.object = 'b'
    finally:
        model = finish()

    assert model.text == '&lt;p&gt;b&lt;/p&gt;\n'


def test_render_into_live_root_concurrent_with_param_change_is_not_stale(document, comm):
    col = Column()
    model = col.get_root(document, comm)
    widget = TextInput(value='a')
    finish = _render_blocked_after_reading_properties(widget, lambda: col.append(widget))
    try:
        widget.value = 'b'
    finally:
        finish()

    assert model.children[0].value == 'b'


def test_reactive_html_linkable_params_excludes_only_exact_loading():

    class TestLinkable(ReactiveHTML):

        a = param.Integer(default=1)
        load = param.String(default='')
        children = param.List(default=[])

        _template = '<div id="div">${children}</div>'

    obj = TestLinkable()
    linkable = obj._linkable_params
    assert 'a' in linkable
    assert 'load' in linkable
    assert 'children' not in linkable
    assert 'loading' not in linkable


def test_reactive_html_clear_list_of_dicts(document, comm):
    from panel.template.editable import TemplateEditor

    editor = TemplateEditor(layout=[{'id': 'x', 'width': 100, 'height': 100, 'visible': True}])
    model = editor.get_root(document, comm)
    assert model.data.layout == [{'id': 'x', 'width': 100, 'height': 100, 'visible': True}]

    editor.layout = []
    assert model.data.layout == []


def test_reactive_html_update_parameterized_from_none_and_replace_child(document, comm):
    from panel.pane import Markdown
    from panel.theme.fast import FastStyle, FastWrapper

    first = Markdown('first')
    second = Markdown('second')
    wrapper = FastWrapper(object=first)
    model = wrapper.get_root(document, comm)
    ref = model.ref['id']
    assert model.data.style is None
    assert model.children == {'fast-wrapper': [first._models[ref][0]]}

    style = FastStyle(accent_base_color='#123456')
    wrapper.style = style
    assert model.data.style is not None
    assert model.data.style.accent_base_color == '#123456'
    style.accent_base_color = '#654321'
    assert model.data.style.accent_base_color == '#654321'

    wrapper.object = second
    assert model.children == {'fast-wrapper': [second._models[ref][0]]}
    assert ref not in first._models


def test_reactive_html_replace_list_of_dicts_with_parameterized(document, comm):

    class Item(param.Parameterized):
        label = param.String(default='a')

    class MixedList(ReactiveHTML):
        items = param.List(default=[])
        _template = '<div id="div"></div>'

    comp = MixedList(items=[{'id': 'x'}])
    model = comp.get_root(document, comm)
    assert model.data.items == [{'id': 'x'}]

    item = Item(label='b')
    comp.items = [item]
    assert len(model.data.items) == 1
    assert model.data.items[0].label == 'b'

    comp.items = []
    assert model.data.items == []


def _slider_model(model):
    return model.children[1]


@pytest.mark.parametrize('cls,kwargs,prop,initial,target', [
    pytest.param(IntSlider, {'format': '0.00'}, 'format', '0.00', None, id='IntSlider.format'),
    pytest.param(FloatSlider, {'format': '0.00'}, 'format', '0.00', None, id='FloatSlider.format'),
    pytest.param(RangeSlider, {'format': '0.00'}, 'format', '0.00', None, id='RangeSlider.format'),
    pytest.param(IntRangeSlider, {'format': '0.00'}, 'format', '0.00', None, id='IntRangeSlider.format'),
    pytest.param(DateSlider, {'format': '%Y'}, 'format', '%Y', None, id='DateSlider.format'),
    pytest.param(DatetimeSlider, {'format': '%Y'}, 'format', '%Y', None, id='DatetimeSlider.format'),
    pytest.param(DateRangeSlider, {'format': '%Y'}, 'format', '%Y', None, id='DateRangeSlider.format'),
    pytest.param(DatetimeRangeSlider, {'format': '%Y'}, 'format', '%Y', None, id='DatetimeRangeSlider.format'),
    pytest.param(EditableIntSlider, {'format': '0.00'}, 'format', '0.00', _slider_model, id='EditableIntSlider.format'),
    pytest.param(EditableFloatSlider, {'format': '0.00'}, 'format', '0.00', _slider_model, id='EditableFloatSlider.format'),
    pytest.param(FileInput, {'accept': '.csv'}, 'accept', '.csv', None, id='FileInput.accept'),
    pytest.param(AutocompleteInput, {'options': ['a', 'b'], 'value': 'a'}, 'value', 'a', None, id='AutocompleteInput.value'),
    pytest.param(AutocompleteInput, {'options': ['a', 'b'], 'value_input': 'a'}, 'value_input', 'a', None, id='AutocompleteInput.value_input'),
    pytest.param(FileDownload, {'filename': 'a.txt'}, 'filename', 'a.txt', None, id='FileDownload.filename'),
    pytest.param(ButtonIcon, {'icon': 'star', 'size': '2em'}, 'size', '2em', None, id='ButtonIcon.size'),
    pytest.param(ToggleIcon, {'icon': 'star', 'size': '2em'}, 'size', '2em', None, id='ToggleIcon.size'),
    pytest.param(SpeechToText, {'lang': 'en-US'}, 'lang', 'en-US', None, id='SpeechToText.lang'),
    pytest.param(Plotly, {'config': {'displayModeBar': False}}, 'config', {'displayModeBar': False}, None, id='Plotly.config'),
])
def test_reset_non_nullable_model_property_to_none_restores_default(cls, kwargs, prop, initial, target, document, comm):
    obj = cls(**kwargs)
    model = obj.get_root(document, comm)
    bk_model = target(model) if target is not None else model
    assert getattr(bk_model, prop) == initial

    setattr(obj, prop, None)
    assert getattr(bk_model, prop) == bk_model.lookup(prop).instance_default(bk_model)

    fresh = cls(**kwargs)
    setattr(fresh, prop, None)
    fresh_root = fresh.get_root(document, comm)
    fresh_model = target(fresh_root) if target is not None else fresh_root
    assert getattr(obj, prop) == getattr(fresh, prop)
    assert getattr(bk_model, prop) == getattr(fresh_model, prop)


def test_reset_non_nullable_model_property_to_none_follows_theme_updates(document, comm):
    from bokeh.themes import Theme

    from panel.widgets import IntSlider

    formatted = IntSlider(format='0.00')
    unformatted = IntSlider()
    formatted_model = formatted.get_root(document, comm)
    unformatted_model = unformatted.get_root(document, comm)
    document.add_root(formatted_model)
    document.add_root(unformatted_model)

    document.theme = Theme(json={'attrs': {'Slider': {'format': '0.0000'}}})
    assert formatted_model.format == '0.00'
    assert unformatted_model.format == '0.0000'

    formatted.format = None
    assert formatted_model.format == '0.0000'
    assert 'format' not in formatted_model._property_values

    document.theme = Theme(json={'attrs': {'Slider': {'format': '0.000000'}}})
    assert unformatted_model.format == '0.000000'
    assert formatted_model.format == '0.000000'


def test_reset_nullable_model_property_to_none_preserves_none(document, comm):
    from panel.widgets import IntSlider

    slider = IntSlider(width=120)
    model = slider.get_root(document, comm)
    assert model.width == 120

    slider.width = None
    assert model.width is None


def test_reset_none_preserves_bokeh_accepts_conversion(document, comm):
    from bokeh.core.properties import Null, String
    from bokeh.models import TextInput as BkTextInput

    from panel.widgets.base import Widget

    class CustomBkTextInput(BkTextInput):
        mode = String(default='auto').accepts(Null, lambda _: 'off')

    class CustomWidget(Widget):
        mode = param.String(default=None)
        _widget_type = CustomBkTextInput

    widget = CustomWidget(mode='on')
    model = widget.get_root(document, comm)
    assert model.mode == 'on'

    widget.mode = None
    assert model.mode == 'off'
