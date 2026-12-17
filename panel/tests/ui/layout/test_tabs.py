import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.layout import Column, Tabs
from panel.pane import HoloViews, Markdown
from panel.pane.image import PNG
from panel.tests.util import hv_available, serve_component, wait_until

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
