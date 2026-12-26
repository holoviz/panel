import numpy as np
import pytest

pytest.importorskip("playwright")

from bokeh.plotting import figure
from param.parameterized import discard_events
from playwright.sync_api import expect

from panel import (
    Card, Column, Spacer, Tabs, config,
)
from panel.custom import JSComponent
from panel.layout.gridstack import GridStack
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, TextInput

pytestmark = pytest.mark.ui

# (x, y, width, height, background) of each child; None skips the check
LAYOUT = [
    (0, None, 200, 600, 'rgb(255, 0, 0)'),
    (200, 0, 400, 200, 'rgb(0, 128, 0)'),
    (400, 200, 400, 200, 'rgb(255, 165, 0)'),
    (200, 400, 600, 200, 'rgb(0, 0, 255)'),
    (600, 0, 200, 200, 'rgb(128, 0, 128)'),
]

ADDED = (200, 200, 200, 200, 'rgb(0, 0, 0)')


def _populate(gspec):
    gspec[:,   0  ] = Spacer(styles=dict(background='red'))
    gspec[0,   1:3] = Spacer(styles=dict(background='green'))
    gspec[1,   2:4] = Spacer(styles=dict(background='orange'))
    gspec[2,   1:4] = Spacer(styles=dict(background='blue'))
    gspec[0:1, 3:4] = Spacer(styles=dict(background='purple'))


def _assert_layout(page, layout):
    # GridStack positions its items after they render, so a single read
    # can catch them before they reach their cells.
    grid = page.locator(".grid-stack").bounding_box()
    assert grid is not None
    assert np.isclose(grid['width'], 800, atol=0.3)
    assert np.isclose(grid['height'], 600, atol=0.3)
    # Keyed by color since GridStack may reorder its items in the DOM
    boxes = dict(page.locator(".grid-stack > div > div > div").evaluate_all("""(els) => els.map((el) => {
        const r = el.getBoundingClientRect()
        return [getComputedStyle(el).backgroundColor, [r.x, r.y, r.width, r.height]]
    })"""))
    assert len(boxes) == len(layout)
    for x, y, width, height, background in layout:
        bx, by, bwidth, bheight = boxes[background]
        assert np.isclose(bx, x, atol=0.3)
        if y is not None:
            assert np.isclose(by, y, atol=0.3)
        assert np.isclose(bwidth, width, atol=0.3)
        assert np.isclose(bheight, height, atol=0.3)


def _check_gridstack(page, gspec):
    add = Button(label='Add')

    def add_cell(event):
        gspec[1, 1] = Spacer(styles=dict(background='black'))

    add.on_click(add_cell)
    serve_component(page, Column(Column(gspec, max_width=800, max_height=600), add))
    children = page.locator(".grid-stack > div > div > div")
    expect(children).to_have_count(5)
    wait_until(lambda: _assert_layout(page, LAYOUT), page)

    page.get_by_role('button', name='Add').click()

    expect(children).to_have_count(6)
    wait_until(lambda: _assert_layout(page, [*LAYOUT, ADDED]), page)


def test_gridstack(page):
    gspec = GridStack(width=800, height=600, margin=0)
    _populate(gspec)

    _check_gridstack(page, gspec)


def test_gridstack_stretch(page):
    gspec = GridStack(sizing_mode='stretch_both')
    _populate(gspec)

    _check_gridstack(page, gspec)


def _drag(page, locator, dx, dy):
    locator.hover()
    box = locator.bounding_box()
    x, y = box['x'] + box['width']/2, box['y'] + box['height']/2
    page.mouse.down()
    page.mouse.move(x+dx, y+dy, steps=12)
    page.mouse.up()


def test_gridstack_drag_resize(page):
    grid = GridStack(width=600, height=400, ncols=3, nrows=2)
    child = Spacer(styles={'background': 'orange'})
    grid[0, 0] = child
    changes = []
    grid.param.watch(lambda e: changes.append(e.new), 'state')
    serve_component(page, grid)
    cell = page.locator('.grid-stack-item-content > div')
    original = cell.element_handle()
    _drag(page, cell, 200, 0)
    wait_until(lambda: grid.objects == {(0, 1, 1, 2): child}, page)
    first = dict(id=str(id(child)), x0=1, y0=0, x1=2, y1=1)
    assert grid.state == [first]

    cell.hover()
    _drag(page, page.locator('.ui-resizable-se'), 180, 180)
    wait_until(lambda: grid.objects == {(0, 1, 2, 3): child}, page)
    expect(cell).to_have_css('width', '400px')
    expect(cell).to_have_css('height', '400px')
    assert cell.evaluate('(el, original) => el === original', original)
    assert changes == [[first], [dict(first, x1=3, y1=2)]]


def test_gridstack_subclass(page):
    class CustomGridStack(GridStack):
        allow_drag = False

    grid = CustomGridStack(width=300, height=200)
    grid[0, 0] = 'Custom cell'
    serve_component(page, grid)
    expect(page.locator('.ui-draggable-disabled').get_by_text('Custom cell')).to_be_visible()


@pytest.mark.parametrize('load_during_drag', [True, False])
def test_gridstack_drag_while_adding_child(page, load_during_drag):
    class SlowChild(JSComponent):
        _esm = """
        await new Promise(resolve => { window.finishLoading = resolve })
        export function render({el}) { el.textContent = "Loaded" }
        """

    grid = GridStack(width=600, height=200, ncols=3, nrows=1)
    grid[0, 0] = first = Spacer()
    add = Button(label='Add')

    def add_cell(event):
        grid[0, 2] = SlowChild()

    add.on_click(add_cell)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    serve_component(page, Column(grid, add))
    page.locator('.grid-stack-item-content').hover()
    page.mouse.down()
    page.mouse.move(300, 100, steps=12)
    expect(page.locator('.ui-draggable-dragging')).to_be_visible()
    page.get_by_role('button', name='Add').evaluate('button => button.click()')
    page.wait_for_function("typeof window.finishLoading === 'function'")
    if load_during_drag:
        page.evaluate("""async () => {
            window.finishLoading()
            await Object.values(Bokeh.index)[0].child_views[0]._update_children_chain
        }""")
    page.mouse.up()
    if not load_during_drag:
        page.evaluate('window.finishLoading()')
    expect(page.get_by_text('Loaded')).to_be_visible()
    assert not errors
    cell = page.locator(f'[gs-id="{id(first)}"]')
    expect(cell).to_have_css('left', '0px')
    _drag(page, cell, 200, 0)
    wait_until(lambda: grid.objects.get((0, 1, 1, 2)) is first, page)


def test_gridstack_state_after_children(page):
    grid = GridStack(width=300, height=200)
    grid[0, 0] = 'Deferred cell'
    positions = grid.state
    with discard_events(grid):
        grid.state = []
    serve_component(page, grid)
    page.locator('.grid-stack').wait_for(state='attached')
    page.evaluate("""positions => {
        const {data} = Object.values(Bokeh.index)[0].model
        data.setv({state: positions}, {silent: true})
        const {Signal} = Bokeh.require('core/signaling')
        Signal.prototype.emit.call(data.properties.state.change, false)
    }""", positions)
    expect(page.get_by_text('Deferred cell')).to_be_visible()


def test_gridstack_reorder_state(page):
    grid = GridStack(width=600, height=200, ncols=3, nrows=1)
    grid[0, 0] = first = Spacer(css_classes=['first'])
    grid[0, 1] = second = Spacer(css_classes=['second'])
    swap = Button(label='Swap')

    def swap_cells(event):
        a, b = grid.state
        grid.state = [dict(a, id=b['id']), dict(b, id=a['id'])]

    swap.on_click(swap_cells)
    serve_component(page, Column(grid, swap))
    first_cell = page.locator('.first')
    second_cell = page.locator('.second')
    page.get_by_role('button', name='Swap').click()
    wait_until(lambda: first_cell.bounding_box()['x'] == 200 and second_cell.bounding_box()['x'] == 0, page)
    _drag(page, first_cell, 200, 0)
    wait_until(lambda: grid.objects.get((0, 2, 1, 3)) is first, page)
    assert grid[0, 0] is second


def test_gridstack_drag_slider(page, panel_ui):
    grid = panel_ui.GridStack(width=600, height=300, ncols=2, nrows=2)
    grid[0, 0] = slider = panel_ui.FloatSlider(start=0, end=1, value=0.25)
    serve_component(page, grid)
    _drag(page, page.locator('.MuiSlider-thumb'), 120, 150)
    wait_until(lambda: slider.value > 0.5, page)
    expect(page.locator('.grid-stack-item')).to_have_attribute('gs-y', '0')
    assert grid[0, 0] is slider


def test_gridstack_select_text(page):
    grid = GridStack(width=600, height=200, ncols=2, nrows=1)
    grid[0, 0] = field = TextInput(value='Select this text')
    serve_component(page, grid)
    textbox = page.get_by_role('textbox')
    box = textbox.bounding_box()
    y = box['y'] + box['height']/2
    page.mouse.move(box['x'] + 6, y)
    page.mouse.down()
    page.mouse.move(box['x'] + 230, y, steps=12)
    page.mouse.up()
    expect(textbox).to_be_focused()
    assert textbox.evaluate('el => el.selectionEnd > el.selectionStart')
    assert page.locator('.grid-stack-item').bounding_box()['x'] == 0
    assert grid[0, 0] is field


def test_gridstack_replace_remove_preserves_input(page):
    grid = GridStack(width=600, height=300, ncols=2, mode='override')
    grid[0, 0] = child = TextInput()
    grid[0, 1] = 'Before'
    remove = Button(label='Remove')

    def replace_cell(event):
        grid[0, 1] = 'After'

    def remove_cell(event):
        del grid[0, 1]

    child.param.watch(replace_cell, 'value_input')
    remove.on_click(remove_cell)
    serve_component(page, Column(grid, remove))
    field = page.get_by_role('textbox')
    original = field.element_handle()
    field.fill('unfinished')
    expect(page.get_by_text('After', exact=True)).to_be_visible()
    expect(field).to_be_focused()
    expect(page.get_by_text('Before', exact=True)).to_have_count(0)
    page.get_by_role('button', name='Remove').click()
    expect(page.locator('.grid-stack-item')).to_have_count(1)
    expect(field).to_have_value('unfinished')
    assert field.evaluate('(el, original) => el === original', original)


def test_gridstack_options(page):
    grid = GridStack(width=600, height=400, ncols=2, nrows=2)
    grid[0, 0] = first = Spacer()
    grid[1:, :] = span = Spacer()
    change = Button(label='Change')
    change.on_click(lambda e: grid.param.update(ncols=3, nrows=4, allow_drag=False, allow_resize=False))
    serve_component(page, Column(grid, change))
    cell = page.locator(f'[gs-id="{id(first)}"]')
    spanning = page.locator(f'[gs-id="{id(span)}"]')
    expect(cell).to_have_css('width', '300px')
    expect(cell).to_have_css('height', '200px')
    page.get_by_role('button', name='Change').click()
    expect(cell).to_have_css('width', '200px')
    expect(cell).to_have_css('height', '100px')
    expect(spanning).to_have_css('width', '600px')
    expect(spanning).to_have_css('height', '300px')
    expect(page.locator('.grid-stack-item.ui-draggable-disabled.ui-resizable-disabled')).to_have_count(2)
    expect(cell.locator('.grid-stack-item-content > div')).to_have_css('width', '200px')


def test_gridstack_shrink_min_height(page):
    grid = GridStack(sizing_mode='stretch_width', min_height=400, ncols=2, nrows=2)
    grid[0, 0] = Spacer()
    shrink = Button(label='Shrink')
    shrink.on_click(lambda e: grid.param.update(min_height=200))
    serve_component(page, Column(grid, shrink))
    cell = page.locator('.grid-stack-item')
    expect(cell).to_have_css('height', '200px')
    page.get_by_role('button', name='Shrink').click()
    expect(cell).to_have_css('height', '100px')
    expect(page.locator('.grid-stack')).to_have_css('height', '200px')


def test_gridstack_stretch_width_cards(page):
    """Cards fill the grid both on first render and after a window resize (#3824)."""
    with config.set(sizing_mode='stretch_width'):
        grid = GridStack(ncols=1)
        grid[0:2, :] = Card('Text', title='Card 1')
        grid[2:4, :] = Card('Text', title='Card 2')
        app = Column(grid)
    serve_component(page, app)
    cards = page.locator('.grid-stack-item-content > div')
    expect(cards).to_have_count(2)
    for width in [page.viewport_size['width'], 900, 1100]:
        page.set_viewport_size({'width': width, 'height': 720})
        for card in cards.all():
            expect(card).to_have_css('width', f'{width}px')
        assert cards.last.bounding_box()['y'] >= cards.first.bounding_box()['height']


def test_gridstack_hidden_tab(page):
    grid = GridStack(ncols=2, nrows=2, sizing_mode='stretch_both')
    plot = figure(sizing_mode='stretch_both')
    plot.scatter([1, 2], [2, 3])
    grid[0, 0] = plot
    serve_component(page, Tabs(('First', 'First'), ('Grid', grid), sizing_mode='stretch_both'))
    page.locator('.bk-tab').last.click()
    canvas = page.locator('.bk-Canvas')
    expect(canvas).to_be_visible()
    original = canvas.element_handle()
    page.set_viewport_size({'width': 800, 'height': 600})
    wait_until(lambda: canvas.bounding_box()['width'] == 400, page)
    wait_until(lambda: 260 < canvas.bounding_box()['height'] < 300, page)
    canvas.hover()
    _drag(page, page.locator('.ui-resizable-se'), 375, 250)
    wait_until(lambda: canvas.bounding_box()['width'] == 800, page)
    page.set_viewport_size({'width': 1000, 'height': 800})
    wait_until(lambda: canvas.bounding_box()['width'] == 1000, page)
    wait_until(lambda: 720 < canvas.bounding_box()['height'] < 800, page)
    assert canvas.evaluate('(el, original) => el === original', original)


def test_gridstack_two_views(page):
    grid = GridStack(width=400, height=200, ncols=2, nrows=1)
    grid[0, 0] = Spacer()
    remove = Button(label='Remove')
    first = Column(grid)
    remove.on_click(lambda e: first.clear())
    serve_component(page, Column(first, grid, remove))
    cells = page.locator('.grid-stack-item-content')
    expect(cells).to_have_count(2)
    old = page.locator('.grid-stack').first.element_handle()
    _drag(page, cells.first, 200, 0)
    wait_until(lambda: cells.last.bounding_box()['x'] == 200, page)
    page.get_by_role('button', name='Remove').click()
    expect(cells).to_have_count(1)
    wait_until(lambda: old.evaluate('el => !el.gridstack'), page)
    _drag(page, cells, -200, 0)
    wait_until(lambda: grid.state[0]['x0'] == 0, page)
