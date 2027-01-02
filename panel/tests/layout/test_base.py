
import asyncio
import copy
import threading
import typing as t

from contextlib import contextmanager

import param
import pytest

from bokeh.document import Document
from bokeh.models import Column as BkColumn, Div, Row as BkRow

import panel.layout.base as layout_base

from panel.chat import ChatInterface
from panel.config import config
from panel.layout import (
    Accordion, Card, Column, FlexBox, FloatPanel, GridBox, Row, Spacer, Tabs,
    WidgetBox,
)
from panel.layout.base import ListPanel, NamedListPanel
from panel.pane import Bokeh, Markdown
from panel.param import Param
from panel.tests.util import check_layoutable_properties
from panel.util import _descendents
from panel.viewable import Viewable
from panel.widgets import Debugger, MultiSelect

excluded = (NamedListPanel, Debugger, ChatInterface)
all_panels = [w for w in _descendents(ListPanel, concrete=True)
               if not w.__name__.startswith('_') and not issubclass(w, excluded)]

@pytest.mark.parametrize('panel', all_panels)
def test_layout_signature(panel):
    from inspect import signature
    parameters = signature(panel).parameters
    assert len(parameters) == 2, f'Found following parameters {parameters!r} on {panel}'
    assert 'objects' in parameters


@pytest.mark.parametrize('layout', [Column, Row, Tabs, Spacer, Card, Accordion])
def test_layout_properties(layout, document, comm):
    l = layout()
    model = l.get_root(document, comm)
    check_layoutable_properties(l, model)


@pytest.mark.parametrize('layout', [Card, Column, Row, Tabs, Spacer])
def test_layout_model_cache_cleanup(layout, document, comm):
    l = layout()

    model = l.get_root(document, comm)

    assert model.ref['id'] in l._models
    assert l._models[model.ref['id']] == (model, None)

    l._cleanup(model)
    assert l._models == {}


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_constructor(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    assert all(isinstance(p, Bokeh) for p in layout.objects)


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_constructor_with_objects_param(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(objects=[div1, div2])
    assert all(isinstance(p, Bokeh) for p in layout.objects)


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_add(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout1 = panel(div1, div2)
    div3 = Div()
    div4 = Div()
    layout2 = panel(div3, div4)

    combined = layout1 + layout2

    model = combined.get_root(document, comm=comm)

    assert model.children == [div1, div2, div3, div4]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_add_list(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout1 = panel(div1, div2)
    div3 = Div()
    div4 = Div()

    combined = layout1 + [div3, div4]

    model = combined.get_root(document, comm=comm)

    assert model.children == [div1, div2, div3, div4]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_radd_list(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout1 = panel(div1, div2)
    div3 = Div()
    div4 = Div()

    combined = [div3, div4] + layout1

    model = combined.get_root(document, comm=comm)

    assert model.children == [div3, div4, div1, div2]


@pytest.mark.parametrize('panel', [Column, Row, Accordion, Tabs])
def test_layout_add_error(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    with pytest.raises(TypeError):
        layout + 1


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_getitem(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    assert layout[0].object is div1
    assert layout[1].object is div2


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_repr(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    name = panel.__name__
    assert repr(layout) == f'{name}\n    [0] Bokeh(Div)\n    [1] Bokeh(Div)'


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_select_by_type(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    panes = layout.select(Bokeh)
    assert len(panes) == 2
    assert all(isinstance(p, Bokeh) for p in panes)
    assert panes[0].object is div1
    assert panes[1].object is div2


@pytest.mark.parametrize('panel', [Card, Column, Row])
def test_layout_select_by_function(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    panes = layout.select(lambda x: getattr(x, 'object', None) is div2)
    assert len(panes) == 1
    assert panes[0].object is div2


@pytest.mark.parametrize(['panel', 'model_type'], [(Column, BkColumn), (Row, BkRow)])
def test_layout_get_root(panel, model_type, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    assert isinstance(model, model_type)
    assert model.children == [div1, div2]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_reverse(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    layout.reverse()
    assert model.children == [div2, div1]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_append(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    div3 = Div()
    layout.append(div3)
    assert model.children == [div1, div2, div3]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_extend(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    div3 = Div()
    div4 = Div()
    layout.extend([div4, div3])
    assert model.children == [div1, div2, div4, div3]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_iadd(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    div3 = Div()
    div4 = Div()
    layout += [div4, div3]
    assert model.children == [div1, div2, div4, div3]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_insert(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    model = layout.get_root(document, comm=comm)

    div3 = Div()
    layout.insert(1, div3)
    assert model.children == [div1, div3, div2]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    p1, p2 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    div3 = Div()
    layout[0] = div3
    assert model.children == [div3, div2]
    assert p1._models == {}


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem_out_of_bounds(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)

    layout.get_root(document, comm=comm)
    div3 = Div()
    with pytest.raises(IndexError):
        layout[2] = div3


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem_replace_all(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    p1, p2 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    div3 = Div()
    div4 = Div()
    layout[:] = [div3, div4]
    assert model.children == [div3, div4]
    assert p1._models == {}
    assert p2._models == {}

    layout[:] = [div3]
    assert model.children == [div3]


@pytest.mark.parametrize('panel', [Column, Row, Tabs])
def test_layout_setitem_replace_all_error(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    layout.get_root(document, comm=comm)

    div3 = Div()
    with pytest.raises(TypeError):
        layout[:] = div3


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem_replace_slice(panel, document, comm):
    div1 = Div()
    div2 = Div()
    div3 = Div()
    layout = panel(div1, div2, div3)
    p1, p2, p3 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    div3 = Div()
    div4 = Div()
    layout[1:] = [div3, div4]
    assert model.children == [div1, div3, div4]
    assert p2._models == {}
    assert p3._models == {}


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem_replace_slice_resize(panel, document, comm):
    div1 = Div()
    div2 = Div()
    div3 = Div()
    layout = panel(div1, div2, div3)
    model = layout.get_root(document, comm=comm)

    div3 = Div()
    layout[1:] = [div3]
    assert len(layout) == 2
    assert model.children == [div1, div3]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_setitem_replace_slice_out_of_bounds(panel, document, comm):
    div1 = Div()
    div2 = Div()
    div3 = Div()
    layout = panel(div1, div2, div3)
    layout.get_root(document, comm=comm)
    model = layout.get_root(document, comm=comm)

    div4 = Div()
    layout[3:4] = [div4]
    assert len(layout) == 4
    assert model.children == [div1, div2, div3, div4]

@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_pop(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    p1, p2 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    layout.pop(0)
    assert model.children == [div2]
    assert p1._models == {}


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_remove(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    p1, p2 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    layout.remove(p1)
    assert model.children == [div2]
    assert p1._models == {}


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_clear(panel, document, comm):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    p1, p2 = layout.objects

    model = layout.get_root(document, comm=comm)

    assert p1._models[model.ref['id']][0] is model.children[0]
    layout.clear()
    assert model.children == []
    assert p1._models == p2._models == {}


@pytest.mark.parametrize('panel', [Column, Row, Accordion, Tabs])
def test_layout_clone_args(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    clone = layout.clone(div2, div1)

    assert layout.objects[0].object is clone.objects[1].object
    assert layout.objects[1].object is clone.objects[0].object


@pytest.mark.parametrize('panel', [Column, Row, Accordion, Tabs])
def test_layout_clone_kwargs(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    clone = layout.clone(width=400, sizing_mode='stretch_height')

    assert clone.width == 400
    assert clone.sizing_mode == 'stretch_height'


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_clone_no_args_no_kwargs(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2, width=400, sizing_mode='stretch_height')
    clone = layout.clone()

    assert layout.objects[0].object is clone.objects[0].object
    assert layout.objects[1].object is clone.objects[1].object

    assert clone.width == 400
    assert clone.sizing_mode == 'stretch_height'


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_clone_objects_in_kwargs(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    clone = layout.clone(
        objects=(div2, div1),
        width=400, sizing_mode='stretch_height'
    )

    assert layout.objects[0].object is clone.objects[1].object
    assert layout.objects[1].object is clone.objects[0].object

    assert clone.width == 400
    assert clone.sizing_mode == 'stretch_height'


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_children_not_copied(panel):
    layout = panel()

    objects = [Markdown(), Markdown()]
    layout.objects = objects

    assert layout.objects is objects


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_children_not_mutated_inplace(panel):
    layout = panel()

    objects = [Div(), Div()]
    layout.objects = objects

    assert layout.objects is not objects
    assert layout.objects[0].object is objects[0]
    assert layout.objects[1].object is objects[1]

    layout[:] = objects

    assert layout.objects is not objects
    assert layout.objects[0].object is objects[0]
    assert layout.objects[1].object is objects[1]


@pytest.mark.parametrize('panel', [Column, Row])
def test_layout_clone_objects_in_args_and_kwargs(panel):
    div1 = Div()
    div2 = Div()
    layout = panel(div1, div2)
    with pytest.raises(ValueError):
        layout.clone(div1, objects=div1)


def test_widgetbox(document, comm):
    widget_box = WidgetBox("WidgetBox")

    model = widget_box.get_root(document, comm=comm)

    assert isinstance(model, widget_box._bokeh_model)

    # Test the horizontal param.
    assert not widget_box.horizontal
    widget_box.horizontal = True
    assert widget_box.horizontal


def test_widgetbox_direction():
    widget_box = WidgetBox("WidgetBox")

    assert widget_box._direction == 'vertical'

    widget_box.horizontal = True

    assert widget_box._direction == 'horizontal'


def test_layout_with_param_setitem(document, comm):
    class TestClass(param.Parameterized):
        select: t.Literal[0, 1] = param.Selector(default=0, objects=[0, 1])  # type: ignore[assignment, ty:invalid-assignment]

        def __init__(self, **params):
            super().__init__(**params)
            self._layout = Row(Param(self.param, parameters=['select']),
                               self.select)

        @param.depends('select', watch=True)
        def _load(self):
            self._layout[-1] = self.select

    test = TestClass()
    model = test._layout.get_root(document, comm=comm)
    test.select = 1
    assert model.children[1].text == '&lt;pre&gt;1&lt;/pre&gt;'

@pytest.mark.parametrize('panel', [Card, Column, Tabs, Accordion])
@pytest.mark.parametrize('sizing_mode', ['stretch_width', 'stretch_height', 'stretch_both'])
def test_expand_sizing_mode_to_match_child(panel, sizing_mode, document, comm):
    div1 = Div()
    div2 = Div(sizing_mode=sizing_mode)
    layout = panel(div1, div2)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == sizing_mode

def test_expand_row_sizing_mode_stretch_both(document, comm):
    div1 = Div(sizing_mode='stretch_both')
    div2 = Div(sizing_mode='stretch_both')
    layout = Row(div1, div2)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_both'

@pytest.mark.parametrize('panel', [Accordion, Card, Column, Row, Tabs])
def test_expand_both_axes(panel, document, comm):
    div1 = Div(sizing_mode='stretch_width')
    div2 = Div(sizing_mode='stretch_height')
    layout = panel(div1, div2)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_both'

def test_expand_row_both_axes(document, comm):
    div1 = Div(sizing_mode='stretch_both')
    div2 = Div(sizing_mode='stretch_both')
    layout = Row(div1, div2)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_both'

@pytest.mark.parametrize('panel', [Card, Column, Tabs, Accordion])
def test_expand_only_non_fixed_axis_width(panel, document, comm):
    div1 = Div(sizing_mode='stretch_width')
    div2 = Div(sizing_mode='stretch_height')
    layout = panel(div1, div2, width=500)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_height'

def test_not_expand_row_only_non_fixed_axis_width(document, comm):
    div1 = Div(sizing_mode='stretch_width')
    div2 = Div(sizing_mode='stretch_height')
    layout = Row(div1, div2, width=500)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_height'

def test_expand_row_all_only_non_fixed_axis_width(document, comm):
    div1 = Div(sizing_mode='stretch_height')
    div2 = Div(sizing_mode='stretch_height')
    layout = Row(div1, div2, width=500)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_height'

@pytest.mark.parametrize('panel', [Card, Column, Row, Tabs, Accordion])
def test_expand_only_non_fixed_axis_height(panel, document, comm):
    div1 = Div(sizing_mode='stretch_width')
    div2 = Div(sizing_mode='stretch_height')
    layout = panel(div1, div2, height=500)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'stretch_width'

@pytest.mark.parametrize('panel', [Card, Column, Row, Tabs, Accordion])
def test_no_expand_fixed(panel, document, comm):
    div1 = Div(sizing_mode='stretch_width')
    div2 = Div(sizing_mode='stretch_height')
    layout = panel(div1, div2, height=500, width=500)

    model = layout.get_root(document, comm)

    assert model.sizing_mode == 'fixed'

@pytest.mark.parametrize('scroll_param', ["auto_scroll_limit", "scroll", "scroll_button_threshold", "view_latest"])
def test_column_scroll_params_sets_scroll(scroll_param, document, comm):
    if scroll_param not in ["auto_scroll_limit", "scroll_button_threshold"]:
        params = {scroll_param: True}
    else:
        params = {scroll_param: 1}
    col = Column(**params)
    assert getattr(col, scroll_param)
    assert col.scroll

@pytest.mark.parametrize('layout, scroll_class', [
    (Accordion, 'scrollable-vertical'),
    (Card, 'scrollable-vertical'),
    (Column, 'scrollable-vertical'),
    (GridBox, 'scrollable'),
    (Row, 'scrollable-horizontal'),
    (Tabs, 'scrollable'),
])
def test_layout_scroll_and_css_classes_update(layout, scroll_class, document, comm):
    obj = layout('A', 'B', scroll=True, css_classes=['foo'])
    model = obj.get_root(document, comm)
    assert model.css_classes == ['foo', scroll_class]

    obj.css_classes = ['bar']
    assert model.css_classes == ['bar', scroll_class]

    obj.scroll = False
    assert model.css_classes == ['bar']

    obj.css_classes = ['baz']
    assert model.css_classes == ['baz']

    obj.param.update(scroll='x', css_classes=['foo'])
    assert model.css_classes == ['foo', 'scroll-horizontal']
    assert obj.css_classes == ['foo']

@pytest.mark.parametrize('layout', [Row, Column, FlexBox])
def test_pass_objects_ref(document, comm, layout):
    multi_select = MultiSelect(options=['foo', 'bar', 'baz'], value=['bar', 'baz'])
    col = layout(objects=multi_select)
    col.get_root(document, comm=comm)

    assert len(col.objects) == 2
    md1, md2 = col.objects
    assert isinstance(md1, Markdown)
    assert md1.object == 'bar'
    assert isinstance(md2, Markdown)
    assert md2.object == 'baz'

    multi_select.value = ['foo']

    assert len(col.objects) == 1
    md3 = col.objects[0]
    assert isinstance(md3, Markdown)
    assert md3.object == 'foo'

def test_float_panel_title_and_children(document, comm):
    child = Markdown('First')
    title = '<b>Formatted</b><img src=x onerror="alert(1)">'
    panel = FloatPanel(child, name=title, offsetx=-10, offsety=-5)
    model = panel.get_root(document, comm)
    assert panel.name == title
    assert 'objects' not in panel._linkable_params
    assert '<b>Formatted</b>' in model.data._title
    assert 'onerror' not in model.data._title
    with param.edit_constant(panel):
        panel.name = 'Updated'
    assert model.data._title == 'Updated'
    first = model.data.objects[0]
    panel.append('Second')
    assert model.data.objects[0] is first
    assert panel.select(Markdown) == list(panel)
    assert panel.clone().objects == panel.objects
    panel.pop(0)
    assert model.id not in child._models


@pytest.mark.parametrize('layout', [Accordion, FloatPanel, Tabs])
def test_pass_objects_param_ref(layout):
    class Source(param.Parameterized):
        value = param.List(default=[Markdown('A', name='a'), Markdown('B', name='b')])

    source = Source()
    obj = layout(objects=source.param.value)

    assert obj.objects == source.value

    extra = Markdown('C', name='c')
    source.value = source.value + [extra]

    assert len(obj.objects) == 3
    assert obj.objects[-1] is extra
    if layout is not FloatPanel:
        assert obj._names == ['a', 'b', 'c']

@pytest.mark.parametrize('layout', [Accordion, Tabs])
def test_pass_objects_param_ref_named_tuples(layout, document, comm):
    class Source(param.Parameterized):
        value = param.List(default=[('One', Markdown('A')), ('Two', Markdown('B'))])

    source = Source()
    obj = layout(objects=source.param.value)
    obj.get_root(document, comm=comm)

    assert obj._names == ['One', 'Two']
    assert [o.object for o in obj.objects] == ['A', 'B']

    source.value = [('Three', Markdown('C'))] + source.value

    assert obj._names == ['Three', 'One', 'Two']
    assert [o.object for o in obj.objects] == ['C', 'A', 'B']

@pytest.mark.parametrize('layout', [Accordion, Tabs])
def test_named_list_bulk_replacement(layout):
    class CountingList(list):
        searches = 0

        def index(self, *args):
            self.searches += 1
            return super().index(*args)

    children = CountingList(Spacer() for _ in range(100))
    view = layout()
    view.objects = children
    view.labels = [str(i) for i in range(len(children))]

    view.objects = children[:0:-1]

    assert view.labels == tuple(str(i) for i in range(99, 0, -1))
    assert children.searches == 0

@pytest.mark.parametrize('layout', [Accordion, Tabs])
def test_named_list_replacement_uses_first_equal_child(layout):
    class EqualSpacer(Spacer):
        def __eq__(self, other):
            return isinstance(other, Spacer)

    first, second = Spacer(), Spacer()
    others = [Spacer() for _ in range(50)]
    view = layout(('First', first), ('Second', second), *others)
    view.objects = [second, EqualSpacer(), first, *others]
    assert view.labels[:3] == ('Second', 'First', 'First')

    view.labels = ['Second', 'Equal', 'First', *view.labels[3:]]
    view.objects = [first, second, *others]
    assert view.labels[:2] == ('Equal', 'Second')


def test_named_list_with_names_parameter():
    class ParameterizedNames(Tabs):
        _names = param.List(default=[])

    class Source(param.Parameterized):
        value = param.List(default=[('One', Markdown('A'))])

    source = Source()

    assert ParameterizedNames(('One', Markdown('A')))._names == ['One']

    obj = ParameterizedNames(objects=source.param.value)
    assert obj._names == ['One']

    source.value = [('Two', Markdown('B')), ('Three', Markdown('C'))]
    assert obj._names == ['Two', 'Three']

@pytest.mark.parametrize('dim', ["width", "height"])
def test_compute_sizing_mode_stretch_margin_none(dim, document, comm):
    md = Markdown(**{dim: 100})
    col = Column(md, margin=None, sizing_mode=f'stretch_{dim}')

    root = col.get_root(document, comm=comm)

    new_props = col._compute_sizing_mode(root.children, {'margin': None})

    assert new_props == {f'min_{dim}': 100, 'sizing_mode': f'stretch_{dim}'}

@pytest.mark.parametrize('dim', ["width", "height"])
def test_compute_sizing_mode_stretch_margin_int(dim, document, comm):
    margin = 10
    md = Markdown(**{dim: 100})
    col = Column(md, margin=margin, sizing_mode=f'stretch_{dim}')

    root = col.get_root(document, comm=comm)

    new_props = col._compute_sizing_mode(root.children, {'margin': margin})

    assert new_props == {f'min_{dim}': 120, 'sizing_mode': f'stretch_{dim}'}

@pytest.mark.parametrize('dim', ["width", "height"])
def test_compute_sizing_mode_stretch_margin_two_tuple(dim, document, comm):
    margin = (0, 10) if dim == 'width' else (10, 0)
    md = Markdown(**{dim: 100})
    col = Column(md, margin=margin, sizing_mode=f'stretch_{dim}')

    root = col.get_root(document, comm=comm)

    new_props = col._compute_sizing_mode(root.children, {'margin': margin})

    assert new_props == {f'min_{dim}': 120, 'sizing_mode': f'stretch_{dim}'}

@pytest.mark.parametrize('dim', ["width", "height"])
def test_compute_sizing_mode_stretch_margin_four_tuple(dim, document, comm):
    margin = (0, 10, 0, 5) if dim == 'width' else (10, 0, 5, 0)
    md = Markdown(**{dim: 100})
    col = Column(md, margin=margin, sizing_mode=f'stretch_{dim}')

    root = col.get_root(document, comm=comm)

    new_props = col._compute_sizing_mode(root.children, {'margin': margin})

    assert new_props == {f'min_{dim}': 115, 'sizing_mode': f'stretch_{dim}'}

@pytest.mark.parametrize('layout,scroll,min_height', [
    (Column, False, 200),
    (Column, True, 0),
    (Column, 'y', 0),
    (Column, 'y-auto', 0),
    (Column, 'both', 0),
    (Column, 'both-auto', 0),
    (Column, 'x', 200),
    (Column, 'x-auto', 200),
    (Row, True, 100),
    (Row, 'y-auto', 0),
])
def test_compute_sizing_mode_vertical_scroll_no_min_height(layout, scroll, min_height, document, comm):
    panel = layout(
        Markdown(height=100), Markdown(height=100),
        scroll=scroll, sizing_mode='stretch_height'
    )

    root = panel.get_root(document, comm=comm)

    assert root.min_height == min_height

def test_compute_sizing_mode_explicit_sizing_mode_not_inherited(document, comm):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, sizing_mode='fixed')

    with config.set(respect_explicit_sizing=True):
        root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'fixed'

def test_compute_sizing_mode_explicit_width_policy_max_still_inherited(document, comm):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, width_policy='max')

    with config.set(respect_explicit_sizing=True):
        root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'stretch_width'
    assert root.width_policy == 'max'

def test_compute_sizing_mode_explicit_width_policy_not_max_not_inherited(document, comm):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, width_policy='fixed')

    with config.set(respect_explicit_sizing=True):
        root = col.get_root(document, comm=comm)

    assert root.sizing_mode is None
    assert root.width_policy == 'fixed'

def test_compute_sizing_mode_explicit_height_policy_not_max_not_inherited(document, comm):
    md = Markdown('foo', sizing_mode='stretch_height')
    col = Column(md, height_policy='fixed')

    with config.set(respect_explicit_sizing=True):
        root = col.get_root(document, comm=comm)

    assert root.sizing_mode is None
    assert root.height_policy == 'fixed'

def test_compute_sizing_mode_inherited_without_explicit_sizing(document, comm):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md)

    root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'stretch_width'

def test_compute_sizing_mode_dynamic_sizing_mode_not_inherited(document, comm):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md)
    col.sizing_mode = 'fixed'

    root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'fixed'

def test_compute_sizing_mode_explicit_sizing_mode_override_warns(document, comm, caplog):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, sizing_mode='stretch_height')

    root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'stretch_width'
    assert "sizing_mode='stretch_height' on Column is being overridden" in caplog.text

@pytest.mark.parametrize('policy', ['fixed', 'min', 'max'])
def test_compute_sizing_mode_explicit_width_policy_does_not_warn(policy, document, comm, caplog):
    # width_policy takes precedence over sizing_mode so an inferred
    # sizing_mode is not overriding the user's setting.
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, width_policy=policy)

    col.get_root(document, comm=comm)

    assert 'being overridden' not in caplog.text

@pytest.mark.parametrize('policy', ['fixed', 'min', 'max'])
def test_compute_sizing_mode_explicit_height_policy_does_not_warn(policy, document, comm, caplog):
    md = Markdown('foo', sizing_mode='stretch_height')
    col = Column(md, height_policy=policy)

    col.get_root(document, comm=comm)

    assert 'being overridden' not in caplog.text

def test_compute_sizing_mode_explicit_policy_suppresses_sizing_mode_warning(document, comm, caplog):
    # The conflicting axis (width) is governed by the explicit width_policy,
    # so the sizing_mode override is not reported as a conflict.
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, sizing_mode='stretch_height', width_policy='fixed')

    root = col.get_root(document, comm=comm)

    assert root.width_policy == 'fixed'
    assert 'being overridden' not in caplog.text

def test_compute_sizing_mode_explicit_policy_respected_with_strict_config(document, comm, caplog):
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, sizing_mode='stretch_height', width_policy='fixed')

    with config.set(respect_explicit_sizing=True):
        root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'stretch_height'
    assert root.width_policy == 'fixed'
    assert 'being overridden' not in caplog.text

def test_compute_sizing_mode_inference_downgrade_does_not_warn(document, comm, caplog):
    # Children only expand width, which is narrower than the explicit
    # stretch_both, so the explicit setting wins silently.
    md = Markdown('foo', sizing_mode='stretch_width')
    col = Column(md, sizing_mode='stretch_both')

    root = col.get_root(document, comm=comm)

    assert root.sizing_mode == 'stretch_both'
    assert 'being overridden' not in caplog.text


def _representative_children():
    return [
        Markdown('fixed', width=200, height=50),
        Markdown('width only', width=120),
        Markdown('height only', height=80),
        Markdown('unsized'),
        Markdown('min', min_width=90, min_height=40),
        Markdown('stretch width', sizing_mode='stretch_width', min_width=150),
        Markdown('stretch height', sizing_mode='stretch_height', min_height=60),
        Markdown('stretch both', sizing_mode='stretch_both'),
        Markdown('scale width', sizing_mode='scale_width'),
        Markdown('scale height', sizing_mode='scale_height', min_height=30),
        Markdown('scale both', sizing_mode='scale_both', min_width=10, min_height=20),
        Spacer(width=25, height=25),
        Row(Markdown('nested', width=300), Markdown('nested stretch', sizing_mode='stretch_width')),
        Column(Markdown('nested fixed', width=70, height=35), sizing_mode='stretch_both'),
        MultiSelect(options=['a', 'b'], width=130),
    ]

def _reference_sizing_props(child):
    return tuple(
        getattr(child, prop, None)
        for prop in ('sizing_mode', 'width', 'min_width', 'height', 'min_height')
    )

@pytest.mark.parametrize('layout', [Column, Row, WidgetBox, Card])
@pytest.mark.parametrize('sizing_mode', [None, 'stretch_width', 'stretch_both', 'scale_height'])
@pytest.mark.parametrize('margin', [None, 0, 7, (3, 9), (1, 2, 3, 4)])
def test_compute_sizing_mode_matches_bokeh_property_reads(
    layout, sizing_mode, margin, document, comm, monkeypatch
):
    import panel.layout.base as base

    children = _representative_children()
    panel = layout(*children, sizing_mode=sizing_mode, margin=margin)
    root = panel.get_root(document, comm=comm)
    props = {'sizing_mode': sizing_mode, 'margin': margin}

    fast = panel._compute_sizing_mode(root.children, dict(props))
    monkeypatch.setattr(base, '_sizing_props', _reference_sizing_props)
    reference = panel._compute_sizing_mode(root.children, dict(props))

    assert fast == reference

def test_sizing_props_match_property_reads_for_overridden_defaults():
    from panel.layout.base import _SIZING_PROPS, _sizing_props
    from panel.models.ace import AcePlot

    model = AcePlot()

    assert model.width == 300
    assert _sizing_props(model) == tuple(getattr(model, p) for p in _SIZING_PROPS)

    model.width = 50
    model.sizing_mode = 'stretch_height'

    assert _sizing_props(model) == tuple(getattr(model, p) for p in _SIZING_PROPS)

def test_sizing_props_match_property_reads_for_themed_values(document):
    from bokeh.themes import Theme

    from panel.layout.base import _SIZING_PROPS, _sizing_props

    div = Div(text='themed')
    document.theme = Theme(json={'attrs': {'Div': {'width': 123, 'sizing_mode': 'stretch_width'}}})
    document.add_root(div)

    assert div.width == 123
    assert _sizing_props(div) == tuple(getattr(div, p) for p in _SIZING_PROPS)

    div.min_width = 10

    assert _sizing_props(div) == tuple(getattr(div, p) for p in _SIZING_PROPS)


@pytest.mark.parametrize('layout', [Column, Row])
def test_layout_keeps_explicit_min_size_over_inferred_one(document, comm, layout):
    wide = Markdown('wide', min_width=420, min_height=300, sizing_mode='stretch_both')
    container = layout(wide, min_width=0, min_height=0, sizing_mode='stretch_both')

    model = container.get_root(document, comm=comm)

    assert (model.min_width, model.min_height) == (0, 0)

    container.append(Markdown('more', min_width=500, min_height=400, sizing_mode='stretch_both'))

    assert (model.min_width, model.min_height) == (0, 0)


@pytest.mark.parametrize('layout', [Column, Row])
def test_layout_infers_min_size_without_explicit_one(document, comm, layout):
    wide = Markdown('wide', min_width=420, min_height=300, sizing_mode='stretch_both')
    container = layout(wide, sizing_mode='stretch_both')

    model = container.get_root(document, comm=comm)

    assert (model.min_width, model.min_height) == (420, 300)


def test_sizing_props_track_theme_changes(document):
    from bokeh.themes import Theme

    from panel.layout.base import _SIZING_PROPS, _sizing_props

    div = Div(text='themed', height=40)
    document.add_root(div)
    assert _sizing_props(div) == tuple(getattr(div, p) for p in _SIZING_PROPS)

    document.theme = Theme(json={'attrs': {'Div': {'width': 123, 'height': 10}}})
    assert _sizing_props(div) == tuple(getattr(div, p) for p in _SIZING_PROPS)

    document.theme = None
    assert div.width is None
    assert _sizing_props(div) == tuple(getattr(div, p) for p in _SIZING_PROPS)


_LAYOUT_SIZING = ('sizing_mode', 'width', 'height', 'min_width', 'min_height')

def _sizing_children():
    return [
        Markdown('fixed', width=120, height=40),
        Markdown('unsized'),
        Markdown('min', min_width=90, min_height=30),
    ]

def _append(layout, extra):
    layout.append(extra[0])

def _extend(layout, extra):
    layout.extend(extra)

def _insert(layout, extra):
    layout.insert(1, extra[0])

def _pop(layout, extra):
    layout.append(extra[0])
    layout.pop(0)

def _remove(layout, extra):
    layout.extend(extra)
    layout.remove(extra[0])

def _setitem(layout, extra):
    layout[1] = extra[0]

def _clear(layout, extra):
    layout.clear()
    layout.extend(extra)

def _replace_objects(layout, extra):
    layout.objects = extra + list(layout.objects)

def _child_sizing_mode(layout, extra):
    layout[1].sizing_mode = 'stretch_width'
    layout.append(extra[0])

def _child_width(layout, extra):
    layout[0].width = 400
    layout.append(extra[0])

def _child_height(layout, extra):
    layout[0].height = 300
    layout.append(extra[0])

def _child_min_width(layout, extra):
    layout[2].min_width = 500
    layout.append(extra[0])

_MUTATIONS = [
    _append, _extend, _insert, _pop, _remove, _setitem, _clear,
    _replace_objects, _child_sizing_mode, _child_width, _child_height,
    _child_min_width
]

_LAYOUT_PARAMS = [
    {},
    {'sizing_mode': 'stretch_width'},
    {'sizing_mode': 'fixed'},
    {'width': 600},
    {'min_width': 50, 'min_height': 20},
    {'margin': (5, 10)},
]

_EXTRA_SIZING = [
    {'width': 250},
    {'sizing_mode': 'stretch_width', 'min_width': 300},
    {'sizing_mode': 'stretch_both', 'min_height': 150},
]

def _mutated_layout_sizing(layout, params, mutate, extra_sizing):
    from bokeh.document import Document

    mutated = layout(*_sizing_children(), **params)
    model = mutated.get_root(Document())
    mutate(mutated, [Markdown('extra', **extra_sizing), Markdown('more', height=60)])
    return mutated, {p: getattr(model, p) for p in _LAYOUT_SIZING}

@pytest.mark.parametrize('layout', [Column, Row])
@pytest.mark.parametrize('params', _LAYOUT_PARAMS)
@pytest.mark.parametrize('mutate', _MUTATIONS)
@pytest.mark.parametrize('extra_sizing', _EXTRA_SIZING)
def test_layout_sizing_after_mutation_matches_bokeh_property_reads(
    layout, params, mutate, extra_sizing, monkeypatch
):
    import panel.layout.base as base

    _, fast = _mutated_layout_sizing(layout, params, mutate, extra_sizing)
    monkeypatch.setattr(base, '_sizing_props', _reference_sizing_props)
    _, reference = _mutated_layout_sizing(layout, params, mutate, extra_sizing)

    assert fast == reference

@pytest.mark.parametrize('layout', [Column, Row])
@pytest.mark.parametrize('params', _LAYOUT_PARAMS)
@pytest.mark.parametrize('mutate', [m for m in _MUTATIONS if m not in (_remove, _clear)])
@pytest.mark.parametrize('extra_sizing', _EXTRA_SIZING)
def test_layout_sizing_after_mutation_matches_fresh_layout(
    layout, params, mutate, extra_sizing
):
    from bokeh.document import Document

    # Removing a responsive child does not revert a sizing_mode that was
    # inferred from it, so removals are only covered by the test above.
    mutated, sizing = _mutated_layout_sizing(layout, params, mutate, extra_sizing)
    fresh_model = layout(*mutated.objects, **params).get_root(Document())

    assert sizing == {p: getattr(fresh_model, p) for p in _LAYOUT_SIZING}


async def test_layout_update_preprocesses_in_task_started_by_hook():
    first, second = Column(), Column()
    first.get_root(Document())
    second_root = second.get_root(Document())
    preprocessed = []
    tasks = []

    async def update_second():
        second.append('B')

    first._hooks.append(lambda view, root: tasks.append(asyncio.create_task(update_second())))
    second._hooks.append(lambda view, root: preprocessed.append(root))
    first.append('A')
    await asyncio.gather(*tasks)

    assert preprocessed == [second_root]


def test_layout_update_preprocesses_during_concurrent_update(monkeypatch):
    col_a, col_b = Column(), Column()
    doc_a, doc_b = Document(), Document()
    root_a, root_b = col_a.get_root(doc_a), col_b.get_root(doc_b)
    entered, release = threading.Event(), threading.Event()
    preprocessed = []
    freeze_doc = layout_base.freeze_doc

    @contextmanager
    def blocking_freeze_doc(doc, *args, **kwargs):
        with freeze_doc(doc, *args, **kwargs):
            if doc is doc_a:
                entered.set()
                release.wait(5)
            yield

    def hook(viewable, root, changed=None, old_models=None):
        preprocessed.append(root)

    monkeypatch.setattr(layout_base, 'freeze_doc', blocking_freeze_doc)
    monkeypatch.setattr(Viewable, '_preprocessing_hooks', [*Viewable._preprocessing_hooks, hook])
    thread = threading.Thread(target=col_a.append, args=('A',))
    thread.start()
    try:
        # Another session updates its own layout while the update in
        # the first one is in progress
        assert entered.wait(5)
        col_b.append('B')
    finally:
        release.set()
        thread.join(5)

    assert root_b in preprocessed
    assert root_a in preprocessed


def test_mutated_layout_can_be_copied():
    layout = Column()
    layout.append('first')
    copied = copy.deepcopy(layout)
    copied.append('second')
    assert len(layout) == 1
    assert len(copied) == 2


@pytest.mark.parametrize('layout', [Column, Tabs])
def test_layout_watchers_can_append_to_each_other(layout):
    left, right = layout(), layout()
    barrier = threading.Barrier(2, timeout=5)

    def cross_append(event):
        if not event.old:
            barrier.wait()
            other = right if event.obj is left else left
            other.append(Markdown('second', name='second'))

    threads = []
    for obj in (left, right):
        obj.param.watch(cross_append, 'objects')
        first = Markdown('first', name='first')
        threads.append(threading.Thread(target=obj.append, args=(first,), daemon=True))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()

    for obj in (left, right):
        assert [pane.name for pane in obj] == ['first', 'second']
        if layout is Tabs:
            assert obj.labels == ('first', 'second')


@pytest.mark.parametrize('layout', [Column, Tabs])
@pytest.mark.parametrize('mutate', [
    pytest.param(lambda obj, fn: obj.append(fn), id='append'),
    pytest.param(lambda obj, fn: obj.extend([fn]), id='extend'),
    pytest.param(lambda obj, fn: obj.insert(0, fn), id='insert'),
    pytest.param(lambda obj, fn: obj.__setitem__(0, fn), id='replace'),
    pytest.param(lambda obj, fn: obj.__setitem__(slice(1), [fn]), id='slice'),
])
def test_layout_callables_can_append_to_each_other(layout, mutate):
    left, right = layout('first'), layout('first')
    barrier = threading.Barrier(2, timeout=5)

    def update(obj, other):
        def child():
            barrier.wait()
            other.append(Markdown('inner', name='inner'))
            return 'outer'

        mutate(obj, child)

    threads = [
        threading.Thread(target=update, args=pair, daemon=True)
        for pair in ((left, right), (right, left))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()

    for obj in (left, right):
        assert {'inner', 'outer'} <= {pane.object for pane in obj.select(Markdown)}
        if layout is Tabs:
            assert obj[obj.labels.index('inner')].name == 'inner'


def test_tabs_concurrent_append_during_watcher_batch():
    tabs = Tabs()
    sizes = []
    tabs.param.watch(lambda event: sizes.append(len(event.new)), 'objects')

    with param.parameterized.batch_call_watchers(tabs):
        tabs.append(('One', 'a'))
        thread = threading.Thread(target=tabs.append, args=(('Two', 'b'),), daemon=True)
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert sizes == [2]

    assert sorted(sizes) == [1, 2]
    assert tabs.labels == ('One', 'Two')
    assert tabs.param.active.bounds == (-1, 1)


@pytest.mark.parametrize('layout', [Column, Tabs])
def test_layout_concurrent_appends_keep_all_objects(layout):
    n_threads, n_appends = 8, 100
    obj = layout()
    sizes = []
    obj.param.watch(lambda event: sizes.append(len(event.new)), 'objects')
    barrier = threading.Barrier(n_threads, timeout=5)

    def append(i):
        barrier.wait()
        for j in range(n_appends):
            obj.append(Markdown(f'{i}-{j}', name=f'{i}-{j}'))

    threads = [threading.Thread(target=append, args=(i,)) for i in range(n_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(obj) == n_threads * n_appends
    assert not obj.param._BATCH_WATCH
    assert sorted(sizes) == list(range(1, len(obj) + 1))
    if layout is Tabs:
        assert obj._names == [o.name for o in obj]
