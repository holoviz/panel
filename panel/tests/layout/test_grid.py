import pytest

from bokeh.models import Div

from panel.depends import depends
from panel.layout import (
    GridBox, GridSpec, GridStack, Spacer,
)
from panel.widgets import IntSlider


def test_gridstack_indexing():
    grid = GridStack(ncols=3, mode='error')
    grid[0:2, :] = child = Spacer()
    grid[2, 0] = 'Text'
    assert isinstance(grid, GridSpec)
    assert grid[1, 2] is child
    assert grid.select(Spacer) == [child]
    assert list(grid[:2, :]) == [child]
    with pytest.raises(IndexError, match='overlaps'):
        grid[1, 0] = Spacer()
    del grid[2, 0]
    assert grid.nrows == 2
    assert grid.state == [dict(id=str(id(child)), x0=0, y0=0, x1=3, y1=2)]


def test_gridstack_rejects_duplicate_ids(document, comm):
    grid = GridStack(ncols=2, nrows=1)
    grid[0, 0] = child = Spacer()
    root = grid.get_root(document, comm)
    original = grid.state
    grid.state = [*original, dict(original[0], x0=1, x1=2)]
    assert grid.objects == {(0, 0, 1, 1): child}
    assert grid.state == root.data.state == original


def test_gridstack_rejects_duplicate_positions(document, comm):
    grid = GridStack(ncols=2, nrows=1)
    grid[0, 0] = first = Spacer()
    grid[0, 1] = second = Spacer()
    root = grid.get_root(document, comm)
    original = grid.state
    grid.state = [original[0], dict(original[0], id=str(id(second)))]
    assert grid.objects == {(0, 0, 1, 1): first, (0, 1, 1, 2): second}
    assert grid.state == root.data.state == original


def test_gridstack_state_and_children(document, comm):
    grid = GridStack(width=600, height=400, ncols=3, nrows=2)
    grid[0, 0] = child = Spacer()
    first = grid.get_root(document, comm)
    second = grid.get_root()
    views = [child._models[root.id][0] for root in (first, second)]
    grid.state = [dict(id=str(id(child)), x0=1, y0=0, x1=3, y1=1)]
    assert grid.objects == {(0, 1, 1, 3): child}
    assert (child.width, child.height) == (400, 200)
    grid[1, 0] = 'Next'
    for root, view in zip((first, second), views):
        assert root.data._items[0] is view
        assert root.data.state == grid.state
    grid._cleanup(first)
    assert first.id not in child._models
    assert second.id in child._models
    del grid[0, 1]
    assert second.id not in child._models
    assert len(second.data._items) == 1


def test_gridspec_cleanup(document, comm):
    spacer = Spacer()
    gspec = GridSpec()
    gspec[0, 0] = spacer

    model = gspec.get_root(document, comm)

    ref = model.ref['id']
    assert ref in gspec._models
    assert ref in spacer._models

    gspec._cleanup(model)
    assert ref not in gspec._models
    assert ref not in spacer._models


def test_gridspec_delete_cleans_up_removed_pane(document, comm):
    spacer = Spacer()
    gspec = GridSpec()
    gspec[0, 0] = spacer

    model = gspec.get_root(document, comm)
    ref = model.ref['id']

    del gspec[0, 0]

    assert ref not in spacer._models
    assert model.children == []


def test_gridspec_integer_setitem():
    div = Div()
    gspec = GridSpec()
    gspec[0, 0] = div

    assert list(gspec.objects) == [(0, 0, 1, 1)]


def test_gridspec_clone():
    div = Div()
    gspec = GridSpec()
    gspec[0, 0] = div
    clone = gspec.clone()

    assert gspec.objects == clone.objects
    assert gspec.param.values() == clone.param.values()


@pytest.mark.parametrize('layout', [GridSpec, GridStack])
def test_gridspec_clone_override_nrows_ncols(layout):
    grid = layout()
    grid[0, 0] = 'A'
    grid[1, 1:3] = 'B'
    assert (grid.nrows, grid.ncols) == (2, 3)

    clone = grid.clone(nrows=4, ncols=6)

    assert (clone.nrows, clone.ncols) == (4, 6)
    clone = grid.clone(ncols=6)
    assert (clone.nrows, clone.ncols) == (2, 6)


def test_gridspec_slice_setitem():
    div = Div()
    gspec = GridSpec()
    gspec[0, :] = div

    assert list(gspec.objects) == [(0, None, 1, None)]


@pytest.mark.parametrize('index', [(-1, 0), (0, -1), (-1, -1), (slice(-2, 1), 0)])
def test_gridspec_negative_index_setitem(index):
    gspec = GridSpec(ncols=2, nrows=2)
    with pytest.raises(IndexError, match='negative'):
        gspec[index] = Div()
    assert gspec.objects == {}


@pytest.mark.parametrize('index', [
    (slice(2, 0), 0), (slice(1, 1), 0), (0, slice(1, 1)),
    (slice(None, 0), 0), (0, slice(None, -1)),
])
def test_gridspec_empty_or_reversed_slice_setitem(index):
    gspec = GridSpec(ncols=3, nrows=3)
    with pytest.raises(IndexError, match='empty or reversed'):
        gspec[index] = Div()
    assert gspec.objects == {}


@pytest.mark.parametrize('index', [(slice(None, None, 2), 0), (0, slice(0, 3, 2))])
def test_gridspec_step_slice_setitem(index):
    gspec = GridSpec(ncols=3, nrows=3)
    with pytest.raises(IndexError, match='step'):
        gspec[index] = Div()
    assert gspec.objects == {}


@pytest.mark.parametrize('index, key, grown', [
    ((slice(1, None), 0), (1, 0, None, 1), (1, 0, 3, 1)),
    ((0, slice(1, None)), (0, 1, 1, None), (0, 1, 1, 3)),
])
def test_gridspec_open_span_grows(document, index, key, grown):
    grid = GridSpec(mode='error')
    grid[index] = Spacer()
    assert list(grid.objects) == [key]
    assert grid.grid.sum() == 1
    model = grid.get_root(document)
    assert model.children[0][1:] == (*key[:2], 1, 1)
    with pytest.raises(IndexError, match='overlaps'):
        grid[key[:2]] = Spacer()
    grid[3, 3] = Spacer()
    assert grid.grid.sum() == 4
    assert model.children[0][1:] == grown


@pytest.mark.parametrize('index', [(slice(2, None), 0), (0, slice(2, None))])
def test_gridspec_open_span_out_of_bounds(index):
    grid = GridSpec(ncols=2, nrows=2)
    grid[0, :] = Spacer()
    objects = grid.objects.copy()
    with pytest.raises(IndexError, match='out-of-bounds'):
        grid[index] = Spacer()
    assert grid.objects == objects


def test_gridspec_setitem_int_overlap():
    div = Div()
    gspec = GridSpec(mode='error')
    gspec[0, 0] = div
    with pytest.raises(IndexError):
        gspec[0, 0] = 'String'


def test_gridspec_setitem_slice_overlap():
    div = Div()
    gspec = GridSpec(mode='error')
    gspec[0, :] = div
    with pytest.raises(IndexError):
        gspec[0, 1] = div


def test_gridspec_setitem_cell_override():
    div = Div()
    div2 = Div()
    gspec = GridSpec()
    gspec[0, 0] = div
    gspec[0, 0] = div2
    assert (0, 0, 1, 1) in gspec.objects
    assert gspec.objects[(0, 0, 1, 1)].object is div2


def test_gridspec_setitem_span_override():
    div = Div()
    div2 = Div()
    gspec = GridSpec()
    gspec[0, :] = div
    gspec[0, 0] = div2
    assert (0, 0, 1, 1) in gspec.objects
    assert gspec.objects[(0, 0, 1, 1)].object is div2


def test_gridspec_setitem_override_spanning_empty_cell():
    div = Div()
    div2 = Div()
    gspec = GridSpec(ncols=3, nrows=2, mode='override')
    gspec[0, 0] = div
    gspec[0, 0:2] = div2
    assert list(gspec.objects) == [(0, 0, 1, 2)]
    assert gspec.objects[(0, 0, 1, 2)].object is div2


def test_gridspec_getitem_and_delitem_skip_empty_cells():
    div = Div()
    div2 = Div()
    gspec = GridSpec(ncols=3, nrows=2)
    gspec[0, 0] = div
    gspec[1, 2] = div2
    assert list(gspec[0, :].objects) == [(0, 0, 1, 1)]
    assert gspec[0, 1] is None
    del gspec[0, 1]
    assert list(gspec.objects) == [(0, 0, 1, 1), (1, 2, 2, 3)]
    del gspec[0, :]
    assert list(gspec.objects) == [(1, 2, 2, 3)]


def test_gridspec_fixed_with_int_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(width=800, height=500)

    gspec[0, 0] = div1
    gspec[1, 1] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 1), (div2, 1, 1, 1, 1)]
    assert div1.width == 400
    assert div1.height == 250
    assert div2.width == 400
    assert div2.height == 250


def test_gridspec_fixed_with_slice_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(width=900, height=500)

    gspec[0, 0:2] = div1
    gspec[1, 2] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 2), (div2, 1, 2, 1, 1)]
    assert div1.width == 600
    assert div1.height == 250
    assert div2.width == 300
    assert div2.height == 250


def test_gridspec_fixed_with_upper_partial_slice_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(width=900, height=500)

    gspec[0, :2] = div1
    gspec[1, 2] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 2), (div2, 1, 2, 1, 1)]
    assert div1.width == 600
    assert div1.height == 250
    assert div2.width == 300
    assert div2.height == 250


def test_gridspec_fixed_with_lower_partial_slice_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(width=900, height=500)

    gspec[0, 1:] = div1
    gspec[1, 2] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 1, 1, 2), (div2, 1, 2, 1, 1)]
    assert div1.width == 600
    assert div1.height == 250
    assert div2.width == 300
    assert div2.height == 250


def test_gridspec_fixed_with_empty_slice_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(width=900, height=500)

    gspec[0, :] = div1
    gspec[1, 2] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 3), (div2, 1, 2, 1, 1)]
    assert div1.width == 900
    assert div1.height == 250
    assert div2.width == 300
    assert div2.height == 250


def test_gridspec_stretch_with_int_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(sizing_mode='stretch_both')

    gspec[0, 0] = div1
    gspec[1, 1] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 1), (div2, 1, 1, 1, 1)]
    assert div1.sizing_mode == 'stretch_both'
    assert div2.sizing_mode == 'stretch_both'


def test_gridspec_stretch_with_slice_setitem(document, comm):
    div1 = Div()
    div2 = Div()
    gspec = GridSpec(sizing_mode='stretch_both')

    gspec[0, 0:2] = div1
    gspec[1, 2] = div2

    model = gspec.get_root(document, comm=comm)
    assert model.children == [(div1, 0, 0, 1, 2), (div2, 1, 2, 1, 1)]
    assert div1.sizing_mode == 'stretch_both'
    assert div2.sizing_mode == 'stretch_both'


def test_gridspec_fixed_with_replacement_pane(document, comm):
    slider = IntSlider(start=0, end=2)

    @depends(slider)
    def div(value):
        return Div(text=str(value))

    gspec = GridSpec(width=600, height=600)

    gspec[0, 0:2] = Div()
    gspec[1, 2] = div

    model = gspec.get_root(document, comm=comm)
    ((div1, _, _, _, _), (row, _, _, _, _)) = model.children
    div2 = row.children[0]
    assert div1.width == 400
    assert div1.height == 300
    assert div2.width == 200
    assert div2.height == 300

    slider.value = 1
    assert row.children[0] is not div2
    assert row.children[0].width == 200
    assert row.children[0].height == 300


def test_gridspec_stretch_with_replacement_pane(document, comm):
    slider = IntSlider(start=0, end=2)

    @depends(slider)
    def div(value):
        return Div(text=str(value))

    gspec = GridSpec(sizing_mode='stretch_width', height=600)

    gspec[0, 0:2] = Div()
    gspec[1, 2] = div

    model = gspec.get_root(document, comm=comm)
    ((div1, _, _, _, _), (row, _, _, _, _)) = model.children
    div2 = row.children[0]
    assert div1.sizing_mode == 'stretch_width'
    assert div1.height == 300
    assert div2.sizing_mode == 'stretch_width'
    assert div2.height == 300

    slider.value = 1
    assert row.children[0] is not div2
    assert row.children[0].sizing_mode == 'stretch_width'
    assert row.children[0].height == 300



def test_gridbox_ncols(document, comm):
    grid_box = GridBox(Div(), Div(), Div(), Div(), Div(), Div(), Div(), Div(), ncols=3)

    model = grid_box.get_root(document, comm=comm)

    assert len(model.children) == 8
    coords = [
        (0, 0, 1, 1), (0, 1, 1, 1), (0, 2, 1, 1),
        (1, 0, 1, 1), (1, 1, 1, 1), (1, 2, 1, 1),
        (2, 0, 1, 1), (2, 1, 1, 1)
    ]
    for child, coord in zip(model.children, coords):
        assert child[1:] == coord


def test_gridbox_nrows(document, comm):
    grid_box = GridBox(Div(), Div(), Div(), Div(), Div(), Div(), Div(), Div(), nrows=2)

    model = grid_box.get_root(document, comm=comm)

    assert len(model.children) == 8

    coords = [
        (0, 0, 1, 1), (0, 1, 1, 1), (0, 2, 1, 1), (0, 3, 1, 1),
        (1, 0, 1, 1), (1, 1, 1, 1), (1, 2, 1, 1), (1, 3, 1, 1)
    ]
    for child, coord in zip(model.children, coords):
        assert child[1:] == coord


def test_gridbox_empty_with_nrows_and_clear(document, comm):
    grid_box = GridBox(nrows=2)

    model = grid_box.get_root(document, comm=comm)
    assert model.children == []

    div1, div2 = Div(), Div()
    grid_box.extend([div1, div2])
    assert model.children == [(div1, 0, 0, 1, 1), (div2, 1, 0, 1, 1)]

    grid_box.clear()
    assert model.children == []


@pytest.mark.parametrize('kwargs, expected', [
    ({'nrows': 0}, [(0, 0, 1, 1), (1, 0, 1, 1), (2, 0, 1, 1)]),
    ({'ncols': 0}, [(0, 0, 1, 1), (1, 0, 1, 1), (2, 0, 1, 1)]),
    ({'nrows': 0, 'ncols': 0}, [(0, 0, 1, 1), (1, 0, 1, 1), (2, 0, 1, 1)]),
    ({'nrows': 2, 'ncols': 0}, [(0, 0, 1, 1), (0, 1, 1, 1), (1, 0, 1, 1)]),
    ({'nrows': 0, 'ncols': 2}, [(0, 0, 1, 1), (0, 1, 1, 1), (1, 0, 1, 1)]),
])
def test_gridbox_zero_nrows_or_ncols(document, comm, kwargs, expected):
    grid_box = GridBox(Div(), Div(), Div(), **kwargs)

    model = grid_box.get_root(document, comm=comm)
    assert [child[1:] for child in model.children] == expected


def test_gridbox_keeps_equal_classes_on_scroll_and_css_classes_update(document, comm):
    children = [Div(sizing_mode='stretch_both') for _ in range(4)]
    grid_box = GridBox(*children, ncols=2, scroll=True)
    model = grid_box.get_root(document, comm=comm)
    assert model.css_classes == ['equal-width', 'equal-height', 'scrollable']

    grid_box.css_classes = ['foo']
    assert model.css_classes == ['equal-width', 'equal-height', 'foo', 'scrollable']

    grid_box.scroll = False
    assert model.css_classes == ['equal-width', 'equal-height', 'foo']


def test_gridspec_fixed_ncols():
    grid = GridSpec(ncols=3)
    for index in range(5):
        grid[index, :] = "Hello World"


def test_gridspec_fixed_nrows():
    grid = GridSpec(nrows=3)
    for index in range(5):
        grid[:, index] = "Hello World"
