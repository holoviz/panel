import param
import pytest

from bokeh.document import Document

from panel.links import Link
from panel.param import (
    _LOCAL_REFS, _RX_REDEFINE, ParamRef, ReactiveExpr,
)
from panel.widgets import IntSlider, TextInput

pytestmark = pytest.mark.skipif(
    not (_LOCAL_REFS and _RX_REDEFINE),
    reason='param does not support local rx dependencies'
)


def _watched(pane):
    return [
        (w.inst, w.parameter_names) for w in pane._internal_callbacks
        if w.inst is not pane
    ]


def _links_to(widget, target):
    return [
        link for link in Link.registry.get(widget, [])
        if link.target is target
    ]


def test_param_ref_rx_watches_only_change_trigger():
    slider = IntSlider(value=1)
    expr = slider.rx() + 1
    pane = ParamRef(expr)

    trigger, = param.parameterized.resolve_ref(expr, local=True)
    assert _watched(pane) == [(trigger.owner, (trigger.name,))]
    assert all(inst is not slider for inst, _ in _watched(pane))

    slider.value = 5
    assert pane._pane.object == 6


def test_param_ref_rx_loading_indicator_links_widgets():
    slider = IntSlider(value=1)
    expr = slider.rx() + 1
    pane = ParamRef(expr, loading_indicator=True)

    links = _links_to(slider, pane._inner_layout)
    assert len(links) == 1
    assert links[0].properties == {'value': 'loading'}


def test_param_ref_rx_redefine_relinks():
    slider = IntSlider(value=1)
    expr = slider.rx() + 1
    pane = ParamRef(expr, loading_indicator=True)
    old_link, = _links_to(slider, pane._inner_layout)

    expr._notify_structure_change()

    new_link, = _links_to(slider, pane._inner_layout)
    assert new_link is not old_link
    assert len(_watched(pane)) == 1
    trigger, = param.parameterized.resolve_ref(expr, local=True)
    pane_watchers = [
        w for w in trigger.owner.param.watchers.get(trigger.name, {}).get('value', [])
        if w.fn == pane._replace_pane
    ]
    assert len(pane_watchers) == 1

    slider.value = 3
    assert pane._pane.object == 4


def test_param_ref_rx_cleanup_unregisters():
    expr = IntSlider(value=1).rx() + 1
    pane = ParamRef(expr)
    assert expr._redefine_handles

    doc = Document()
    model = pane.get_root(doc)
    pane._cleanup(model)

    assert pane._redefine_handle is None
    assert not expr._redefine_handles


def test_reactive_expr_redefine_rebuilds_widgets():
    slider = IntSlider(value=1)
    expr = slider.rx() + 1
    pane = ReactiveExpr(expr)
    old_layout = pane.layout[0]

    expr._notify_structure_change()

    assert pane.layout[0] is not old_layout
    widget_box = pane.layout[0][0]
    assert list(widget_box) == [slider]


def test_reactive_expr_redefine_picks_up_new_widgets():
    slider = IntSlider(value=1)
    text = TextInput(value='a')
    expr = slider.rx() + 1
    pane = ReactiveExpr(expr)
    assert list(pane.layout[0][0]) == [slider]

    # Simulate a redefinition that introduces a new widget upstream
    expr._operation = dict(expr._operation, args=(text.param.value,))
    expr._notify_structure_change()

    assert text in list(pane.layout[0][0])


def test_reactive_expr_cleanup_unregisters():
    expr = IntSlider(value=1).rx() + 1
    pane = ReactiveExpr(expr)
    assert expr._redefine_handles

    doc = Document()
    model = pane.get_root(doc)
    pane._cleanup(model)

    assert pane._redefine_handle is None
    assert not expr._redefine_handles
