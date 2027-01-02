import gc
import subprocess
import sys
import threading
import weakref

import param
import pytest

if not hasattr(getattr(param, 'Model', None), 'from_traitlets'):
    pytest.skip('requires param.Model.from_traitlets', allow_module_level=True)
anywidget = pytest.importorskip('anywidget')
traitlets = pytest.importorskip('traitlets')
ipywidgets = pytest.importorskip('ipywidgets')

from bokeh.document import Document

import panel as pn

from panel.models.comm_manager import CommManager
from panel.models.esm import DataEvent
from panel.pane import AnyWidget, IPyWidget

ESM = "export default { render() {} }"


class Counter(anywidget.AnyWidget):

    _esm = ESM
    _css = ".counter { color: red; }"

    value = traitlets.Int(0, max=10).tag(sync=True)


class Clashes(anywidget.AnyWidget):

    _esm = ESM

    name = traitlets.Unicode('a name').tag(sync=True)
    tags = traitlets.List(['a']).tag(sync=True)
    width = traitlets.Int(3).tag(sync=True)
    height = traitlets.Unicode('tall').tag(sync=True)
    styles = traitlets.Dict({'a': 1}).tag(sync=True)
    visible = traitlets.Int(7).tag(sync=True)
    disabled = traitlets.Unicode('no').tag(sync=True)
    param = traitlets.Int(1).tag(sync=True)
    _private = traitlets.Int(2).tag(sync=True)
    unsynced = traitlets.Int(5)


def to_json(value, widget):
    return {'data': memoryview(value), 'parts': [memoryview(value[:1])]}


def from_json(value, widget):
    return value['data'].tobytes()


class Binary(anywidget.AnyWidget):

    _esm = ESM

    plain = traitlets.Bytes(b'\x00\xff').tag(sync=True)
    nested = traitlets.Dict().tag(sync=True)
    custom = traitlets.Bytes(b'xyz').tag(sync=True, to_json=to_json, from_json=from_json)


class Messages(anywidget.AnyWidget):

    _esm = ESM

    @anywidget.experimental.command
    def double(self, msg, buffers):
        return msg * 2, [bytes(b) * 2 for b in buffers]


class Parent(anywidget.AnyWidget):

    _esm = ESM

    child = traitlets.Any(None, allow_none=True).tag(sync=True, **ipywidgets.widget_serialization)


def get_model(pane, document, comm):
    return pane.get_root(document, comm).children[0]


def traits(model):
    return dict(model.traits)


def save(model, save=1, **values):
    return DataEvent(model, {'state': values, 'save': save})


def edit(pane, **values):
    "Handles traits saved together as if they came from the browser."
    model = next(iter(pane._component._models.values()))[0]
    pane._component._process_event(save(model, **values))


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(
        'panel.custom.AnyWidgetComponent._send_event',
        lambda self, event, **kwargs: events.append((self, kwargs['data']['content'], kwargs['buffers']))
    )
    return events


@pytest.fixture
def states(monkeypatch):
    events = []
    monkeypatch.setattr(
        'panel.custom.AnyWidgetComponent._send_event',
        lambda self, event, model=None, **kwargs: events.append(kwargs['data']['state'])
    )
    return events


def test_panel_still_picks_ipywidget():
    assert isinstance(pn.panel(Counter()), IPyWidget)


@pytest.mark.parametrize('obj', [1, 'text', ipywidgets.IntSlider()])
def test_rejects_other_objects(obj):
    with pytest.raises(ValueError, match='does not support objects of type'):
        AnyWidget(obj)


def test_widget_is_not_resolved_as_reference_to_its_value():
    widget = Counter(value=3)
    assert AnyWidget(widget).object is widget


def test_component_is_linked_before_and_after_render(document, comm):
    widget = Counter()
    pane = AnyWidget(widget)
    component = pane.component
    values = []
    component.param.watch(lambda e: values.append(e.new), 'value')
    rx = component.param.value.rx() + 1
    bound = pn.bind(lambda v: v * 10, component.param.value)

    assert isinstance(component, param.Model)
    assert component.param.value.bounds == (None, 10)
    widget.value = 1
    model = get_model(pane, document, comm)
    assert traits(model) == {'value': 1}
    component.value = 2
    assert widget.value == 2
    assert traits(model) == {'value': 2}
    edit(pane, value=3)
    assert widget.value == 3
    assert values == [1, 2, 3]
    assert rx.rx.value == 4
    assert bound() == 30
    assert pane.component is component


def test_layout_stays_on_the_pane(document, comm):
    widget = Clashes()
    pane = AnyWidget(widget, width=300, sizing_mode='stretch_height', css_classes=['a'])
    model = get_model(pane, document, comm)

    assert (model.width, model.sizing_mode, model.css_classes) == (300, 'stretch_height', ['a'])
    pane.param.update(width=200, visible=False, styles={'color': 'red'})
    assert (model.width, model.visible, model.styles) == (200, False, {'color': 'red'})
    assert (widget.width, widget.visible, widget.styles) == (3, 7, {'a': 1})

    widget.width = 4
    pane.component.visible = 8
    assert (pane.width, pane.visible) == (200, False)
    assert (model.width, model.visible) == (200, False)
    assert (traits(model)['width'], traits(model)['visible']) == (4, 8)


def test_loading_applies_to_model(document, comm):
    pane = AnyWidget(Counter())
    model = get_model(pane, document, comm)
    pane.loading = True
    assert 'pn-loading' in model.css_classes
    pane.loading = False
    assert 'pn-loading' not in model.css_classes


def test_traits_keep_their_names(document, comm):
    widget = Clashes()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)

    assert traits(model) == {
        'name': 'a name', 'tags': ['a'], 'width': 3, 'height': 'tall', 'styles': {'a': 1},
        'visible': 7, 'disabled': 'no', 'param': 1, '_private': 2
    }
    assert pane.component.name_ == 'a name'
    edit(pane, name='b', param=2, _private=3)
    assert (widget.name, widget.param, widget._private) == ('b', 2, 3)
    assert (pane.component.name_, pane.component.param_) == ('b', 2)


def test_binary_and_custom_serializers(document, comm):
    widget = Binary(nested={'a': [b'1', bytearray(b'2')], 3: (memoryview(b'4'),)})
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)

    assert traits(model) == {
        'plain': b'\x00\xff',
        'nested': {'a': [b'1', b'2'], '3': [b'4']},
        'custom': {'data': b'xyz', 'parts': [b'x']}
    }
    edit(pane, plain=b'new', nested={'b': [b'5']}, custom={'data': b'abc', 'parts': []})
    assert (widget.plain, widget.nested, widget.custom) == (b'new', {'b': [b'5']}, b'abc')
    assert traits(model)['custom'] == {'data': b'abc', 'parts': [b'a']}


def test_rejected_edit_is_reverted(document, comm):
    widget = Counter(value=4)
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    with pytest.raises(traitlets.TraitError):
        edit(pane, value=11)
    assert widget.value == pane.component.value == 4
    assert traits(model) == {'value': 4}


def test_coerced_edit_is_sent_back(document, comm):
    class Clamped(anywidget.AnyWidget):
        _esm = ESM
        value = traitlets.Int(5).tag(sync=True)

        @traitlets.validate('value')
        def _clamp(self, proposal):
            return min(proposal.value, 5)

    widget = Clamped()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    # Already at the limit, so the widget doesn't notify.
    edit(pane, value=8)
    assert widget.value == 5
    assert traits(model) == {'value': 5}


def test_edits_reach_the_widget_together(document, comm, states):
    class Pair(anywidget.AnyWidget):
        _esm = ESM
        a = traitlets.Int(0).tag(sync=True)
        b = traitlets.Int(0).tag(sync=True)

    widget, seen = Pair(), []
    pane, other = AnyWidget(widget), AnyWidget(widget)
    get_model(pane, document, comm)
    document.add_root(other.get_root(document, comm))
    widget.observe(lambda _: seen.append((widget.a, widget.b)), ['a', 'b'])
    edit(pane, a=1, b=2)
    assert seen == [(1, 2), (1, 2)]
    assert states == [{'a': 1, 'b': 2}]


class Bounds(anywidget.AnyWidget):

    _esm = ESM

    low = traitlets.Int(0).tag(sync=True)
    high = traitlets.Int(1).tag(sync=True)

    @traitlets.validate('low')
    def _clamp(self, proposal):
        return min(proposal.value, self.high)


def test_notebook_edit_reaches_the_widget_together(document, comm):
    widget = Bounds()
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    document.add_root(root)
    model = root.children[0]
    manager = CommManager(comm_id=comm.id, plot_id=root.ref['id'])
    pane._on_msg(root.ref['id'], manager, {
        'header': {'msgid': '1', 'msgtype': 'PATCH-DOC'}, 'metadata': {}, '_buffers': {},
        'content': {'events': [{
            'kind': 'MessageSent', 'msg_type': 'bokeh_event', 'msg_data': {
                'type': 'event', 'name': 'data_event', 'values': {'type': 'map', 'entries': [
                    ['model', model.ref],
                    ['data', {'type': 'map', 'entries': [
                        ['save', 1],
                        ['state', {'type': 'map', 'entries': [['low', 2], ['high', 3]]}],
                    ]}],
                ]}
            }
        }]}
    })
    assert (widget.low, widget.high) == (2, 3)
    assert traits(model) == {'low': 2, 'high': 3}


def test_hold_sync_sends_traits_together(document, comm, states):
    widget = Bounds()
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    document.add_root(root)
    with widget.hold_sync():
        widget.high = 11
        widget.low = 10
        widget._esm = 'export default {}'
        assert states == []
        assert traits(root.children[0]) == {'low': 0, 'high': 1}
    assert states == [{'low': 10, 'high': 11}]
    assert root.children[0].esm == 'export default {}'
    pane.component.param.update(high=21, low=20)
    assert states[1:] == [{'low': 20, 'high': 21}]


def test_new_root_does_not_publish_held_traits(document, comm, states):
    widget = Bounds()
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    document.add_root(root)
    with widget.hold_sync():
        widget.high = 11
        pane.get_root(document, comm)
        assert states == []
        assert traits(root.children[0]) == {'low': 0, 'high': 1}
        widget.low = 10
    assert states[0] == {'low': 10, 'high': 11}


def test_message_from_a_validator_does_not_publish_the_proposal(document, comm, monkeypatch):
    class Clamped(Counter):
        @traitlets.validate('value')
        def _clamp(self, proposal):
            self.send('validating')
            return min(proposal.value, 5)

    pane, other = (AnyWidget(widget) for widget in [Clamped()] * 2)
    get_model(pane, document, comm)
    model = get_model(other, document, comm)
    document.add_root(model)
    seen = []
    monkeypatch.setattr(
        'panel.custom.AnyWidgetComponent._send_event',
        lambda self, event, **kwargs: seen.append(model.traits['value'])
    )
    edit(pane, value=8)
    assert 8 not in seen
    assert model.traits['value'] == 5


def test_saved_traits_are_not_sent_back(document, comm, states):
    widget = Bounds()
    pane = AnyWidget(widget)
    document.add_root(pane.get_root(document, comm))
    edit(pane, high=5, low=3)
    assert states == []
    edit(pane, low=7)
    assert states == [{'low': 5}]


def test_state_names_the_last_save_it_accounts_for(document, comm, monkeypatch):
    widget = Bounds()
    panes = [AnyWidget(widget), AnyWidget(widget)]
    models = [get_model(pane, document, comm) for pane in panes]
    for model in models:
        document.add_root(model)
    events = []
    monkeypatch.setattr(
        'panel.custom.AnyWidgetComponent._send_event',
        lambda self, event, model, data: events.append((models.index(model), data['state'], data['save']))
    )
    panes[0]._component._process_event(save(models[0], 3, low=4))
    assert sorted(events) == [(0, {'low': 1}, 3), (1, {'low': 1}, 0)]


@pytest.mark.parametrize('values', [{'scale': 3, 'data': 4}, {'data': 4, 'scale': 3}])
def test_saved_traits_are_set_in_the_order_they_arrive(document, comm, values):
    class Scaled(anywidget.AnyWidget):
        _esm = ESM
        scale = traitlets.Int(1).tag(sync=True)
        data = traitlets.Int(0).tag(
            sync=True, from_json=lambda v, w: v * w.scale, to_json=lambda v, w: v // w.scale
        )

    widget, expected, seen = Scaled(), Scaled(), []
    pane = AnyWidget(widget)
    get_model(pane, document, comm)
    widget.observe(lambda e: seen.append(e.name), ['scale', 'data'])
    expected.set_state(values)
    edit(pane, **values)
    assert widget.data == pane.component.data == expected.data
    assert seen == list(values)


@pytest.mark.parametrize('hold', [False, True])
def test_observer_can_correct_a_trait_changed_together(document, comm, hold):
    class Bars(anywidget.AnyWidget):
        _esm = ''
        labels = traitlets.List().tag(sync=True)
        bins = traitlets.Int(0).tag(sync=True)

        @traitlets.observe('labels')
        def _count(self, event):
            self.bins = len(event.new)

    widget = Bars()
    pane = AnyWidget(widget)
    model = pane.get_root(document, comm).children[0]
    if hold:
        with widget.hold_trait_notifications():
            widget.labels = ['a', 'b', 'c']
            widget.bins = 4
    else:
        widget.set_state({'labels': ['a', 'b', 'c'], 'bins': 4})
    assert widget.bins == pane.component.bins == model.traits['bins'] == 3


def test_unhandled_events_do_not_keep_the_session(monkeypatch):
    monkeypatch.setattr('panel.reactive.Syncable._server_event', lambda *args: None)
    doc, widget = Document(), Counter()
    pane = AnyWidget(widget)
    pane._component._server_event(doc, save(None))
    refs = [weakref.ref(doc), weakref.ref(pane._component)]
    del doc, pane
    gc.collect()
    assert [ref() for ref in refs] == [None, None]


def test_traits_of_every_anywidget_are_left_out(document, comm):
    pane = AnyWidget(Counter(tooltip='hint'))
    assert traits(get_model(pane, document, comm)) == {'value': 0}
    assert 'tooltip' not in pane.component.param


def test_saves_cannot_set_other_traits(document, comm):
    widget = Counter()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    edit(pane, _esm='bad', unknown=1, value=2)
    assert (widget._esm, traits(model)) == (ESM, {'value': 2})


@pytest.mark.parametrize('nested', [False, True])
def test_change_while_rendering_is_sent(document, comm, nested):
    widget = Counter()
    pane = AnyWidget(widget)

    class Sibling(pn.Spacer):
        def _get_model(self, *args, **kwargs):
            def change():
                widget.value = 8
                widget._esm = 'export default {}'
            thread = threading.Thread(target=change)
            thread.start()
            thread.join()
            return super()._get_model(*args, **kwargs)

    layout = pn.Row(pn.Column(pane) if nested else pane, Sibling())
    model = layout.get_root(document, comm).children[0]
    model = model.children[0] if nested else model
    assert traits(model) == {'value': 8}
    assert model.esm == 'export default {}'


def test_values_equal_only_in_python_are_sent(document, comm):
    class Flags(anywidget.AnyWidget):
        _esm = ESM
        flags = traitlets.Dict({'v': [1]}).tag(sync=True)

    widget = Flags()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    other = get_model(AnyWidget(widget), document, comm)
    widget.flags['v'][0] = True
    widget.send_state('flags')
    assert traits(model)['flags']['v'][0] is True
    for value in (False, 0, 0.0):
        edit(pane, flags={'v': [value]})
        for v in (widget.flags, traits(model)['flags'], traits(other)['flags']):
            assert (v['v'][0], type(v['v'][0])) == (value, type(value))


def test_array_dtype_and_changes_in_place_are_sent(document, comm):
    np = pytest.importorskip('numpy')

    class Array(anywidget.AnyWidget):
        _esm = ESM
        data = traitlets.Any().tag(sync=True)

    widget = Array(data=np.arange(3, dtype='int32'))
    model = get_model(AnyWidget(widget), document, comm)
    widget.data = np.arange(3, dtype='float32')
    assert traits(model)['data'].dtype == 'float32'
    widget.data[0] = 5
    widget.send_state('data')
    assert traits(model)['data'][0] == 5


def test_numpy_trait_without_serializer(document, comm):
    np = pytest.importorskip('numpy')

    class Array(anywidget.AnyWidget):
        _esm = ESM
        data = traitlets.Any().tag(sync=True)

    widget = Array(data=np.arange(3))
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    widget.data = np.arange(4)
    assert len(traits(model)['data']) == 4


def test_send_state_publishes_changes_made_in_place(document, comm):
    class Items(anywidget.AnyWidget):
        _esm = ESM
        items = traitlets.List([1]).tag(sync=True)
        nested = traitlets.Dict({'a': [1]}).tag(sync=True)

    widget = Items()
    models = [get_model(AnyWidget(widget), document, comm) for _ in range(2)]
    widget.items.append(2)
    widget.nested['a'].append(2)
    widget.send_state('items')
    assert [traits(model) for model in models] == [{'items': [1, 2], 'nested': {'a': [1]}}] * 2
    widget.send_state()
    assert [traits(model)['nested'] for model in models] == [{'a': [1, 2]}] * 2


@pytest.mark.parametrize('key', ['data', None])
def test_send_state_publishes_binary_changes_made_in_place(document, comm, key):
    class Array(anywidget.AnyWidget):
        _esm = ESM
        data = traitlets.Any().tag(sync=True, to_json=lambda value, _: memoryview(bytes(value)))

    widget = Array(data=bytearray(b'ab'))
    model = get_model(AnyWidget(widget), document, comm)
    widget.data[0] = ord('x')
    assert traits(model) == {'data': b'ab'}
    widget.send_state(key)
    assert traits(model) == {'data': b'xb'}


def test_edited_value_can_be_changed_in_place(document, comm):
    class Items(anywidget.AnyWidget):
        _esm = ESM
        items = traitlets.List([1]).tag(sync=True)

    widget = Items()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    edit(pane, items=[2])
    widget.items.append(3)
    widget.send_state('items')
    assert traits(model) == {'items': [2, 3]}


def test_message_from_browser_reaches_widget():
    widget, msgs = Messages(), []
    pane = AnyWidget(widget)
    widget.on_msg(lambda *args: msgs.append(args))
    pane._component._process_event(DataEvent(None, data={'content': {'a': 1}}, buffers=[b'12']))
    assert msgs == [(widget, {'a': 1}, [b'12'])]
    assert isinstance(msgs[0][2][0], memoryview)


def test_widget_send_reaches_every_pane(sent):
    widget = Messages()
    panes = [AnyWidget(widget), AnyWidget(widget)]
    widget.send({'a': (b'1',)}, buffers=[memoryview(b'2')])
    assert {component for component, _, _ in sent} == {pane._component for pane in panes}
    assert [msg for _, *msg in sent] == [[{'a': [b'1']}, [b'2']]] * 2


def test_command(sent):
    pane = AnyWidget(Messages())
    pane._component._process_event(DataEvent(
        None, data={'content': {'kind': 'anywidget-command', 'id': 'x', 'name': 'double', 'msg': 4}}, buffers=[b'a']
    ))
    assert [msg for _, *msg in sent] == [[
        {'id': 'x', 'kind': 'anywidget-command-response', 'response': 8}, [b'aa']
    ]]


def test_two_panes_stay_in_sync(document, comm):
    widget = Counter()
    pane1, pane2 = AnyWidget(widget), AnyWidget(widget)
    model1 = get_model(pane1, document, comm)
    model2 = get_model(pane2, document, comm)
    edit(pane1, value=6)
    assert traits(model1) == traits(model2) == {'value': 6}
    assert pane1.component is pane2.component


def test_same_pane_in_two_roots(document, comm):
    pane = AnyWidget(Counter())
    models = [get_model(pane, document, comm) for _ in range(2)]
    pane.object.value = 2
    assert [traits(model) for model in models] == [{'value': 2}] * 2


def test_same_pane_twice_in_a_root_is_replaced(document, comm):
    pane = AnyWidget(Counter())
    root = pn.Column(pn.Row(pane), pn.Row(pane)).get_root(document, comm)
    pane.object = Clashes()
    models = [row.children[0] for row in root.children]
    assert [traits(model)['width'] for model in models] == [3, 3]


def test_replace_object(document, comm, sent):
    old, new = Counter(value=1), Clashes()
    pane = AnyWidget(old, width=200)
    root = pane.get_root(document, comm)
    pane.object = new
    model = root.children[0]
    assert traits(model)['name'] == 'a name'
    assert model.width == 200
    assert pane.component.width == 3

    old.value = 5
    old.send('unseen')
    assert not sent
    new.width = 9
    assert traits(model)['width'] == 9

    pane.object = None
    assert pane.component is None
    assert root.children[0].width == 200
    pane.width = 150
    assert root.children[0].width == 150
    pane.object = old
    assert traits(root.children[0]) == {'value': 5}
    assert root.children[0].width == 150


def test_hot_reload(document, comm):
    widget = Counter()
    pane = AnyWidget(widget, stylesheets=['.mine {}'])
    model = get_model(pane, document, comm)
    bundle = model.bundle

    def css():
        return [s for s in model.stylesheets if isinstance(s, str)]

    assert model.esm == ESM
    assert css()[-2:] == [Counter._css, '.mine {}']
    widget._esm = 'export default { render() { return } }'
    widget._css = '.new {}'
    assert model.esm == widget._esm
    assert model.bundle != bundle
    assert css()[-2:] == ['.new {}', '.mine {}']


def test_esm_from_file(document, comm, tmp_path):
    (tmp_path / 'index.js').write_text(ESM)
    (tmp_path / 'index.css').write_text('.file {}')

    class FromFile(anywidget.AnyWidget):
        _esm = tmp_path / 'index.js'
        _css = tmp_path / 'index.css'

    model = get_model(AnyWidget(FromFile()), document, comm)
    assert model.esm == ESM
    assert '.file {}' in model.stylesheets


@pytest.mark.parametrize('nest', [
    lambda child: child, lambda child: [child], lambda child: {'a': (child,)}
], ids=['child', 'list', 'dict'])
def test_child_widgets_raise(nest):
    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        AnyWidget(Parent(child=nest(Counter())))


def test_child_widgets_in_list_trait_raise():
    class Layers(anywidget.AnyWidget):
        _esm = ESM
        layers = traitlets.List(traitlets.Instance(Counter)).tag(sync=True, **ipywidgets.widget_serialization)

    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        AnyWidget(Layers(layers=[Counter()]))


@pytest.mark.skipif(not hasattr(anywidget, 'WidgetTrait'), reason='requires anywidget 0.11')
def test_widget_trait_raises(document, comm):
    class Composed(anywidget.AnyWidget):
        _esm = ESM
        child = anywidget.WidgetTrait().tag(sync=True)
        value = traitlets.Int(0).tag(sync=True)

    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        AnyWidget(Composed(child=Counter()))

    widget = Composed()
    model = get_model(AnyWidget(widget), document, comm)
    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        widget.child = Counter()
    widget.child = None
    widget.value = 2
    assert traits(model) == {'child': None, 'value': 2}


@pytest.mark.skipif(not hasattr(anywidget, 'WidgetTrait'), reason='requires anywidget 0.11')
def test_child_that_is_not_an_ipywidget_raises():
    class Plain:
        _repr_mimebundle_ = anywidget.experimental.MimeBundleDescriptor(_esm=ESM, autodetect_observer=False)

        def _get_anywidget_state(self, include):
            return {}

    class Composed(anywidget.AnyWidget):
        _esm = ESM
        child = anywidget.WidgetTrait().tag(sync=True)

    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        AnyWidget(Composed(child=Plain()))


def test_reference_to_a_widget_in_a_list_raises():
    child = Counter()

    class Refs(anywidget.AnyWidget):
        _esm = ESM
        refs = traitlets.List([f'anywidget:{child.model_id}']).tag(sync=True)

    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        AnyWidget(Refs())


def test_text_that_looks_like_a_child_widget(document, comm, sent):
    class Text(anywidget.AnyWidget):
        _esm = ESM
        text = traitlets.Unicode('IPY_MODEL_a').tag(sync=True)
        items = traitlets.List(['IPY_MODEL_b', 'anywidget:b']).tag(sync=True)

    widget = Text()
    model = get_model(AnyWidget(widget), document, comm)
    assert traits(model) == {'text': 'IPY_MODEL_a', 'items': ['IPY_MODEL_b', 'anywidget:b']}
    widget.text = 'IPY_MODEL_c'
    assert traits(model)['text'] == 'IPY_MODEL_c'
    widget.send('IPY_MODEL_d')
    assert [msg for _, msg, _ in sent] == ['IPY_MODEL_d']


def test_child_widgets_raise_on_replace(document, comm):
    widget = Counter()
    pane = AnyWidget(widget)
    model = get_model(pane, document, comm)
    with pytest.raises(ValueError, match='pn.pane.IPyWidget'):
        pane.object = Parent(child=Counter())
    assert pane.object is widget
    widget.value = 3
    assert traits(model) == {'value': 3}


def test_failed_serializer_raises_on_replace(document, comm):
    class Samples(Counter):
        samples = traitlets.List([65]).tag(sync=True, to_json=lambda v, _: bytes(v))

    widget, other = Counter(), Samples()
    other.samples[0] = 'B'
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    with pytest.raises(TypeError):
        pane.object = other
    assert pane.object is widget
    pane.component.value = 3
    assert traits(root.children[0]) == {'value': 3}
    other.samples[0] = 66
    pane.object = other
    assert traits(root.children[0]) == {'samples': b'B', 'value': other.value}


def define_widget():
    class Temporary(anywidget.AnyWidget):
        _esm = ESM
        value = traitlets.Int(0).tag(sync=True)

    return Temporary


def test_no_classes_are_kept_per_widget_class(document, comm):
    refs = []
    for _ in range(3):
        cls = define_widget()
        widget = cls()
        pane = AnyWidget(widget)
        root = pane.get_root(document, comm)
        widget.value = 1
        edit(pane, value=2)
        refs += [weakref.ref(cls), weakref.ref(widget), weakref.ref(pane._component)]
        component_class = type(pane._component)
        pane._cleanup(root)
        pn.state._views.pop(root.ref['id'], None)
        widget.close()
        del cls, widget, pane, root
    gc.collect()
    gc.collect()
    assert [ref() for ref in refs] == [None] * 9
    # Panel never releases these.
    assert component_class.__subclasses__() == []


def test_added_traits_are_synced(document, comm):
    widget = Counter()
    widget.add_traits(extra=traitlets.Int(1).tag(sync=True))
    model = get_model(AnyWidget(widget), document, comm)
    widget.extra = 2
    assert traits(model) == {'value': 0, 'extra': 2}


def test_removed_pane_is_collected(document, comm):
    widget = Counter()
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    refs = [weakref.ref(pane), weakref.ref(pane._component)]
    pane._cleanup(root)
    assert not pane._component._models
    pn.state._views.pop(root.ref['id'], None)
    del pane, root
    gc.collect()
    assert [ref() for ref in refs] == [None, None]
    widget.value = 2


def test_replaced_widget_is_collected(document, comm):
    widget = Counter()
    pane = AnyWidget(widget)
    root = pane.get_root(document, comm)
    refs = [weakref.ref(widget), weakref.ref(pane._component), weakref.ref(pane.component)]
    pane.object = None
    # ipywidgets keeps every widget until it is closed.
    widget.close()
    del widget
    gc.collect()
    assert [ref() for ref in refs] == [None, None, None]
    assert root.children


def test_unsupported_param_raises(monkeypatch):
    monkeypatch.delattr(param.Model, 'from_traitlets')
    with pytest.raises(ImportError, match='requires param 2.7'):
        AnyWidget(Counter())


def test_import_is_lazy():
    code = (
        "import sys, panel; panel.panel('text'); "
        "assert not {'anywidget', 'ipywidgets', 'traitlets'} & set(sys.modules)"
    )
    subprocess.run([sys.executable, '-c', code], check=True)
