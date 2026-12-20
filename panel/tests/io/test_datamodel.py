import gc
import threading
import weakref

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import param
import pytest

from bokeh.models import Div

from panel.io.datamodel import create_linked_datamodel
from panel.io.document import (
    MockSessionContext, _destroy_document, hold, immediate_dispatch,
)
from panel.io.model import monkeypatch_events
from panel.io.state import set_curdoc, state


class Linked(param.Parameterized):

    array = param.Array()

    value = param.Integer()

    values = param.Dict()


@pytest.mark.parametrize('queued', [False, True])
@pytest.mark.parametrize('policy', [None, 'collect', 'combine'])
def test_linked_datamodel_does_not_replay_python_changes(document, monkeypatch, queued, policy):
    owner = Linked()
    root = Div()
    if queued:
        document._session_context = lambda: MockSessionContext(document)
        monkeypatch.setitem(state._views, root.id, (None, root, document, None))
    model = create_linked_datamodel(owner, root)
    document.add_root(model)
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)

    if policy:
        document.hold(policy)
    owner.value = 1
    owner.param.trigger('value')
    owner.value = 2
    if queued:
        callback, = document.session_callbacks
        callback.callback()
    if policy:
        document.unhold()

    assert values == [1, 1, 2]
    assert model.value == owner.value == 2
    model.value = 1
    assert values == [1, 1, 2, 1]
    assert owner.value == 1
    assert not document.session_callbacks


def test_linked_datamodel_hold_starts_during_batch(document):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    changes = []
    owner.param.watch(lambda e: changes.append(e.new), 'values', onlychanged=False)

    def hold_and_edit(attr, old, new):
        if new == 1:
            document.hold('collect')
            model.value = 3

    model.on_change('value', hold_and_edit)
    owner.param.update(value=1, values={'a': 2})
    assert owner.value == 1
    document.unhold()

    assert owner.value == model.value == 3
    assert changes == [{'a': 2}]


def test_linked_datamodel_hold_starts_during_setattr(document, monkeypatch):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)
    trigger = type(model).trigger

    def hold_before_notification(self, *args, **kwargs):
        document.hold('collect')
        trigger(self, *args, **kwargs)

    monkeypatch.setattr(type(model), 'trigger', hold_before_notification)
    owner.value = 1
    document.unhold()

    assert values == [1]


def test_linked_datamodel_held_batch_validation_error(document):
    owner = Linked()
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)
    model = create_linked_datamodel(owner)
    document.add_root(model)

    document.hold('collect')
    with pytest.raises(ValueError, match='failed to validate'):
        owner.param.update(value=1, values={1: 'invalid key'})
    document.unhold()

    assert owner.value == model.value == 1
    assert values == [1]


@pytest.mark.parametrize(('policy', 'setter', 'value'), [
    ('combine', 'session', 2),
    ('collect', None, 2),
    ('collect', None, 1),
])
def test_linked_datamodel_python_write_supersedes_held_edit(document, policy, setter, value):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    changes, values = [], []
    model.on_change('value', lambda attr, old, new: changes.append(new))
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)

    document.hold(policy)
    model.set_from_json('value', 1, setter=setter)
    owner.value = value
    document.unhold()

    assert owner.value == model.value == value
    assert values == [value]
    assert changes == ([1] if value == 1 else [1, 2])


@pytest.mark.parametrize('held', [False, True])
def test_linked_datamodel_immediate_write_supersedes_suspended_edit(document, held):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    document._session_context = lambda: MockSessionContext(document)
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)

    document.hold('collect')
    model.value = 1
    with set_curdoc(document), immediate_dispatch(document):
        assert not document.callbacks.hold_value
        if held:
            document.hold('collect')
        owner.value = 2
        if held:
            document.unhold()
    document.unhold()

    assert owner.value == model.value == 2
    assert values == [2]


def test_linked_datamodel_worker_writes_during_immediate_dispatch(document, monkeypatch):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    document._session_context = lambda: MockSessionContext(document)
    loop_thread = threading.get_ident()
    monkeypatch.setattr(type(state), '_on_loop_thread', property(lambda self: threading.get_ident() == loop_thread))
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'value', onlychanged=False)
    barrier = threading.Barrier(2, timeout=5)

    def worker():
        with hold(document, 'collect'):
            barrier.wait()
            barrier.wait()
            owner.value = 1
            owner.value = 2

    document.hold('collect')
    with set_curdoc(document), ThreadPoolExecutor(1) as pool:
        future = pool.submit(worker)
        barrier.wait()
        with immediate_dispatch(document):
            barrier.wait()
            future.result(timeout=5)
    document.unhold()

    assert values == [1, 2]
    assert owner.value == model.value == 2


def test_linked_datamodel_ignores_destroyed_view(document, monkeypatch):
    owner = Linked()
    root = Div()
    model = create_linked_datamodel(owner, root)
    document.add_root(model)
    pushes = []
    monkeypatch.setitem(state._views, root.id, (None, root, document, object()))
    monkeypatch.setattr('panel.io.datamodel.push', lambda doc, comm: pushes.append(doc))

    _destroy_document(document, None)
    owner.value = 1

    assert not pushes
    assert model.value == 0


def test_linked_datamodel_ignores_updates_during_document_destroy(document):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)

    # Bokeh deletes the roots before detaching the models.
    del document._roots
    owner.value = 1

    assert model.value == 0


def test_linked_datamodel_does_not_retain_root_or_model():
    owner = Linked()
    standalone = create_linked_datamodel(owner)
    root = Div()
    linked = create_linked_datamodel(owner, root)
    root_ref, model_ref = weakref.ref(root), weakref.ref(linked)
    del root
    gc.collect()
    assert root_ref() is None
    owner.value = 1
    assert linked.value == standalone.value == 1

    del linked
    gc.collect()
    assert model_ref() is None
    assert len(owner.param.watchers['value']['value']) == 1
    standalone.value = 2
    assert owner.value == 2


@pytest.mark.parametrize('array', [
    np.array([1, 2]), np.array([np.nan]), np.array(['a', None], dtype=object),
])
def test_linked_datamodel_python_write_supersedes_patched_array(document, array):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    values = []
    owner.param.watch(lambda e: values.append(e.new), 'array', onlychanged=False)

    document.hold('collect')
    model.array = array
    monkeypatch_events(document.callbacks._held_events)
    monkeypatch_events(document.callbacks._held_events)
    owner.array = np.array([3, 4])
    document.unhold()

    np.testing.assert_array_equal(owner.array, [3, 4])
    np.testing.assert_array_equal(model.array, [3, 4])
    assert len(values) == 1


def test_linked_datamodel_held_array_edit(document):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)
    arrays = []
    owner.param.watch(lambda e: arrays.append(e.new.tolist()), 'array', onlychanged=False)

    document.hold('collect')
    owner.array = np.array([1, 2])
    owner.array = np.array([3, 4])
    model.array = np.array([1, 2])
    document.unhold()

    assert arrays == [[1, 2], [3, 4], [1, 2]]
    np.testing.assert_array_equal(owner.array, [1, 2])


@pytest.mark.parametrize('held', [False, True])
def test_linked_datamodel_nested_python_write(document, held):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)

    def edit(attr, old, new):
        if new == 1:
            owner.value = 2

    model.on_change('value', edit)
    model._callbacks['value'].reverse()
    if held:
        document.hold()
    owner.value = 1
    if held:
        document.unhold()

    assert owner.value == model.value == 2


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('edit_first', [False, True])
def test_linked_datamodel_nested_edit_during_delivery(document, held, edit_first):
    owner = Linked()
    model = create_linked_datamodel(owner)
    document.add_root(model)

    def edit(attr, old, new):
        if new == 1:
            model.value = 2

    def validate(event):
        if event.new == 2:
            model.value = 3

    model.on_change('value', edit)
    if edit_first:
        model._callbacks['value'].reverse()
    owner.param.watch(validate, 'value')
    if held:
        document.hold()
    owner.value = 1
    if held:
        document.unhold()

    assert model.value == owner.value == 3
