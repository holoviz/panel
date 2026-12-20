import gc
import weakref

import numpy as np
import param
import pytest

from bokeh.models import Div

from panel.io.datamodel import create_linked_datamodel
from panel.io.document import MockSessionContext
from panel.io.state import state


class Linked(param.Parameterized):

    array = param.Array()

    value = param.Integer()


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


def test_linked_datamodel_nested_edit_during_delivery(document):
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
    owner.param.watch(validate, 'value')
    document.hold()
    owner.value = 1
    document.unhold()

    assert model.value == owner.value == 3
