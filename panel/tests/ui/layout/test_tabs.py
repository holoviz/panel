import pytest

pytest.importorskip("playwright")

from bokeh.events import RangesUpdate
from bokeh.models import CustomJS, DataRange1d
from bokeh.plotting import figure
from playwright.sync_api import expect

from panel.layout import Column, Tabs
from panel.pane import HoloViews, Markdown
from panel.pane.image import PNG
from panel.tests.util import hv_available, serve_component, wait_until
from panel.widgets import Button

pytestmark = pytest.mark.ui


def test_tabs_toggle_visible(page):
    tabs = Tabs(("Foo", "Foo"), ("Bar", "Bar"))

    serve_component(page, tabs)

    tabs_root = page.locator('.bk-panel-models-tabs-Tabs')
    expect(tabs_root).to_have_count(1)

    tab_panels = tabs_root.locator(".bk-panel-models-markup-HTML")
    expect(tab_panels).to_have_count(1)

    expect(tab_panels.first).to_have_text("Foo")

    # Not forced: the click must wait until the header receives pointer
    # events, else it can land on content still overlapping it.
    tabs_root.locator('.bk-tab').last.click()

    expect(tab_panels.last).to_have_text("Bar")


@pytest.mark.internet
def test_tabs_toggle_clickable(page):
    url = "https://assets.holoviz.org/panel/samples/png_sample.png"
    png_pane = PNG(url, link_url=url, target="_self")

    tabs = Tabs(("Foo", png_pane), ("Bar", "Bar"), active=1)

    serve_component(page, tabs)

    tabs_root = page.locator('.bk-panel-models-tabs-Tabs')
    expect(tabs_root).to_have_count(1)

    tab_panels = tabs_root.locator(".bk-panel-models-markup-HTML")
    expect(tab_panels).to_have_count(1)
    expect(tab_panels.last).to_be_visible()

    page.mouse.click(200, 200)

    assert page.url.startswith('http://127.0.0.1')

    tabs_root.locator('.bk-tab').first.click(force=True)

    expect(tab_panels.first).to_be_visible()

    page.locator(f'a[href="{url}"]').click()

    wait_until(lambda: page.url == url, page)


def test_tabs_rename_updates_header(page):
    tabs = Tabs(("a", Markdown("x")), ("b", Markdown("y")))

    serve_component(page, tabs)

    headers = page.locator('.bk-tab')
    expect(headers).to_have_text(["a", "b"])

    tabs[0] = ("c", tabs[0])

    expect(headers).to_have_text(["c", "b"])
    content = page.locator('.bk-panel-models-markup-HTML').first
    expect(content).to_have_text("x")
    expect(content).to_be_visible()


def test_tabs_untouched_plot_does_not_send_range_on_activation(page):
    plot = figure(width=200, height=100)
    plot.line([1, 2], [3, 4])
    events = []
    plot.on_event(RangesUpdate, events.append)
    check = Button(label='Check')
    check.on_click(lambda event: setattr(check, 'label', 'Done'))
    serve_component(page, Tabs(('A', 'Text'), ('B', Column(plot, check))))

    page.locator('.bk-tab').last.click()
    page.get_by_role('button', name='Check').click()
    expect(page.get_by_role('button', name='Done')).to_be_visible()
    assert not events


def test_tabs_linked_plot_waits_for_auto_range_on_activation(page):
    visible = figure(width=200, height=100, x_range=(0, 3))
    visible.line([0, 1], [0, 1])
    hidden = figure(width=200, height=100, x_range=visible.x_range, y_range=DataRange1d(range_padding=0))
    hidden.line([1, 2], [3, 4])
    events = []
    hidden.on_event(RangesUpdate, events.append)
    change = Button(label='Change')

    def change_range(event):
        visible.x_range.end = 9
        change.label = 'Done'

    change.on_click(change_range)
    serve_component(page, Tabs(('A', Column(change, visible)), ('B', hidden)))

    page.get_by_role('button', name='Change').click()
    expect(page.get_by_role('button', name='Done')).to_be_visible()
    page.locator('.bk-tab').last.click()
    wait_until(lambda: bool(events), page)
    event, = events
    assert (event.x0, event.x1) == (0, 9)
    assert (event.y0, event.y1) == (3, 4)


def test_tabs_removed_root_stops_tracking_ranges(page):
    visible = figure(width=200, height=100, x_range=(0, 3))
    visible.line([0, 1], [0, 1])
    hidden = figure(width=200, height=100, x_range=visible.x_range, y_range=(0, 5))
    hidden.line([1, 2], [3, 4])
    hidden.js_on_event(RangesUpdate, CustomJS(code='window.lastRange = cb_obj.x1'))
    serve_component(page, Tabs(('A', visible), ('B', hidden)))
    expect(page.locator('.bk-Canvas')).to_be_visible()

    result = page.evaluate('''async () => {
        const view = Bokeh.index.query_one(v => v.model.type.endsWith('Tabs'))
        const tabs = view.model
        const doc = tabs.document
        const range = tabs.tabs[0].child.x_range
        doc.add_root(range, {sync: false})
        let updates = 0
        const update = view._update_hidden_ranges.bind(view)
        view._update_hidden_ranges = () => { updates++; update() }
        range.tags = ['pending']
        doc.remove_root(tabs, {sync: false})
        await Promise.resolve()
        range.tags = ['detached']
        await Promise.resolve()
        doc.add_root(tabs, {sync: false})
        return {updates, subscribed: doc._callbacks.has(view._on_document_change)}
    }''')
    assert result == {'updates': 0, 'subscribed': False}
    expect(page.locator('.bk-Canvas')).to_be_visible()
    assert page.evaluate('window.lastRange') is None
    page.evaluate("Bokeh.index.query_one(v => v.model.type.endsWith('Tabs')).model.tabs[0].child.x_range.end = 9")
    page.locator('.bk-tab').last.click()
    page.wait_for_function('window.lastRange === 9')


def test_tabs_removed_plot_does_not_receive_range_on_activation(page):
    visible = figure(width=200, height=100, x_range=(0, 3))
    visible.line([0, 1], [0, 1])
    hidden = figure(width=200, height=100, x_range=visible.x_range, y_range=(0, 5))
    hidden.line([1, 2], [3, 4])
    hidden.js_on_event(RangesUpdate, CustomJS(code='window.oldRanges = cb_obj.x1'))
    content = Column(hidden)
    clear = Button(label='Clear')

    def remove_plot(event):
        content.clear()
        visible.x_range.end = 9
        clear.label = 'Done'

    clear.on_click(remove_plot)
    serve_component(page, Tabs(('A', Column(clear, visible)), ('B', content)))

    page.get_by_role('button', name='Clear').click()
    expect(page.get_by_role('button', name='Done')).to_be_visible()
    page.locator('.bk-tab').last.click()
    expect(page.get_by_role('button', name='Done')).to_have_count(0)
    assert page.evaluate('window.oldRanges') is None


@hv_available
def test_tabs_hidden_linked_plot_receives_range_on_activation(page):
    import holoviews as hv

    hv.extension('bokeh')

    curve1 = hv.Curve([1, 2, 3]).opts(width=300, height=300, active_tools=['wheel_zoom'])
    curve2 = hv.Curve([1, 2, 3]).opts(width=300, height=300)
    ranges1, ranges2 = [], []
    hv.streams.RangeXY(source=curve1).add_subscriber(lambda **kw: ranges1.append(kw['x_range']))
    hv.streams.RangeXY(source=curve2).add_subscriber(lambda **kw: ranges2.append(kw['x_range']))
    tabs = Tabs(('A', HoloViews(curve1)), ('B', HoloViews(curve2)))

    serve_component(page, tabs)

    canvas = page.locator('.bk-Canvas').first
    expect(canvas).to_be_visible()
    box = canvas.bounding_box()
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.wheel(0, -500)

    # Switch only after the zoom has reached the first plot's stream,
    # so the second plot is still hidden when the zoom ends
    wait_until(lambda: len(ranges1) > 1, page)
    zoomed = ranges1[-1]
    assert ranges2[-1] != pytest.approx(zoomed)

    page.locator('.bk-tab').last.click()

    wait_until(lambda: ranges2[-1] == pytest.approx(zoomed), page)


@hv_available
def test_tabs_plot_added_to_hidden_tab_receives_range_on_activation(page):
    import holoviews as hv

    hv.extension('bokeh')

    curve1 = hv.Curve([1, 2, 3]).opts(width=300, height=300, active_tools=['wheel_zoom'])
    curve2 = hv.Curve([1, 2, 3]).opts(width=300, height=300)
    ranges1, ranges2 = [], []
    hv.streams.RangeXY(source=curve1).add_subscriber(lambda **kw: ranges1.append(kw['x_range']))
    hv.streams.RangeXY(source=curve2).add_subscriber(lambda **kw: ranges2.append(kw['x_range']))
    column = Column(Markdown('B'))
    tabs = Tabs(('A', HoloViews(curve1)), ('B', column))

    serve_component(page, tabs)

    canvas = page.locator('.bk-Canvas').first
    expect(canvas).to_be_visible()

    column.append(HoloViews(curve2))
    wait_until(lambda: page.evaluate(
        "[...Bokeh.documents[0].all_models].filter((m) => m.type == 'Figure').length"
    ) == 2, page)

    box = canvas.bounding_box()
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.wheel(0, -500)

    wait_until(lambda: len(ranges1) > 1, page)
    zoomed = ranges1[-1]
    assert not ranges2 or ranges2[-1] != pytest.approx(zoomed)

    page.locator('.bk-tab').last.click()

    wait_until(lambda: bool(ranges2) and ranges2[-1] == pytest.approx(zoomed), page)
