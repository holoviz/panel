import threading

import pytest

pytest.importorskip("playwright")

from bokeh.models import Div
from bokeh.plotting import figure
from playwright.sync_api import expect

import panel as pn

from panel.layout import Column, Row
from panel.pane import Bokeh
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

pytestmark = pytest.mark.ui


def test_bokeh_pane_live_stylesheets_outside_callback(page):
    div = Div(text='Review Text')
    pane = Bokeh(div)
    serve_component(page, Row(pane))

    text = page.locator('.bk-clearfix', has_text='Review Text')
    expect(text).to_be_visible()
    initial_color = text.evaluate("el => getComputedStyle(el).color")

    pane.stylesheets = [':host { color: rgb(255, 0, 0) !important; }']
    expect(text).to_have_css('color', 'rgb(255, 0, 0)')

    pane.stylesheets = [':host { color: rgb(0, 0, 255) !important; }']
    expect(text).to_have_css('color', 'rgb(0, 0, 255)')

    pane.visible = False
    expect(text).to_be_hidden()
    pane.visible = True
    expect(text).to_be_visible()
    expect(text).to_have_css('color', 'rgb(0, 0, 255)')

    pane.stylesheets = []
    expect(text).to_have_css('color', initial_color)


def test_bound_function_bokeh_figure_and_hidden_div(page):
    slider = pn.widgets.IntSlider(start=1, end=3, value=1)

    def make_figure(v):
        fig = figure(width=400, height=300)
        fig.line([0, 1], [0, v])
        return fig

    def make_hidden_div(v):
        return Div(text=f'hidden-{v}', visible=False)

    app = Column(
        slider,
        pn.panel(pn.bind(make_figure, slider)),
        pn.panel(pn.bind(make_hidden_div, slider)),
    )
    serve_component(page, app)

    canvas = page.locator('canvas').first
    expect(canvas).to_be_visible()
    wait_until(
        lambda: (box := canvas.bounding_box()) is not None
        and abs(box['width'] - 400) <= 20
        and abs(box['height'] - 300) <= 20,
        page,
    )
    expect(page.locator('.bk-clearfix', has_text='hidden-1')).to_be_hidden()

    slider.value = 2
    wait_until(lambda: page.locator('.bk-clearfix', has_text='hidden-2').count() == 1, page)
    expect(page.locator('.bk-clearfix', has_text='hidden-2')).to_be_hidden()
    wait_until(
        lambda: (box := canvas.bounding_box()) is not None
        and abs(box['width'] - 400) <= 20
        and abs(box['height'] - 300) <= 20,
        page,
    )


def test_bokeh_pane_queued_reset_before_visibility_change(page):
    div = Div(text='Queued Reset')
    pane = Bokeh(div)
    entered = threading.Event()
    release = threading.Event()
    hold_btn = Button(label='Hold')

    def hold_loop(_):
        entered.set()
        release.wait(5)

    hold_btn.on_click(hold_loop)
    serve_component(page, Column(hold_btn, Row(pane)))

    text = page.locator('.bk-clearfix', has_text='Queued Reset')
    expect(text).to_be_visible()
    initial_color = text.evaluate("el => getComputedStyle(el).color")

    pane.stylesheets = [':host { color: rgb(255, 0, 0) !important; }']
    expect(text).to_have_css('color', 'rgb(255, 0, 0)')

    page.get_by_role('button', name='Hold').click()
    assert entered.wait(5)
    try:
        pane.stylesheets = []
        pane.visible = False
    finally:
        release.set()

    expect(text).to_be_hidden()
    pane.visible = True
    expect(text).to_be_visible()
    expect(text).to_have_css('color', initial_color)
    assert pane.stylesheets == []

    entered.clear()
    release.clear()
    pane.width = 220
    wait_until(lambda: div.width == 220, page)

    page.get_by_role('button', name='Hold').click()
    assert entered.wait(5)
    try:
        pane.width = None
        pane.visible = False
    finally:
        release.set()

    expect(text).to_be_hidden()
    wait_until(lambda: div.width is None and div.min_width is None, page)
    assert pane.width is None
    assert pane.min_width is None


def test_holoviews_hidden_plot_and_responsive_opts(page):
    hv = pytest.importorskip("holoviews")
    hv.extension("bokeh")

    def hide_hook(plot, element):
        plot.state.visible = False
        plot.state.css_classes = ['hv-hidden-hook']

    hidden = hv.Curve([1, 2, 3]).opts(hooks=[hide_hook])
    responsive = hv.Curve([1, 2, 3]).opts(
        responsive=True, aspect=2, min_width=140, margin=22
    )
    hidden_pane = pn.pane.HoloViews(hidden, backend='bokeh')
    responsive_pane = pn.pane.HoloViews(responsive, backend='bokeh')

    serve_component(page, Column(hidden_pane, responsive_pane, width=400))

    hidden_el = page.locator('.hv-hidden-hook')
    wait_until(lambda: hidden_el.count() == 1, page)
    expect(hidden_el).to_be_hidden()

    visible_canvas = page.locator('canvas:visible').first
    expect(visible_canvas).to_be_visible()
    wait_until(
        lambda: (box := visible_canvas.bounding_box()) is not None
        and box['width'] >= 140
        and abs(box['width'] / box['height'] - 2) < 0.3,
        page,
    )
    model = next(iter(responsive_pane._models.values()))[0]
    assert model.aspect_ratio == 2
    assert model.min_width == 140
    assert model.margin == 22


@pytest.mark.parametrize('object_first', [True, False])
def test_bokeh_pane_batch_replace_and_hide_persists_after_reinsert(page, object_first):
    pane = Bokeh(Div(text='one'))
    row = Row(pane)
    serve_component(page, row)

    expect(page.locator('.bk-clearfix', has_text='one')).to_be_visible()

    div2 = Div(text='two', width=400)
    updates = (
        {'object': div2, 'visible': False, 'width': 200}
        if object_first else
        {'visible': False, 'width': 200, 'object': div2}
    )
    pane.param.update(**updates)

    two = page.locator('.bk-clearfix', has_text='two')
    wait_until(lambda: two.count() == 1, page)
    expect(two).to_be_hidden()
    assert pane.visible is False
    assert div2.visible is False
    assert pane.width == 200
    assert div2.width == 200

    row.clear()
    wait_until(lambda: page.locator('.bk-clearfix', has_text='two').count() == 0, page)
    row.append(pane)
    wait_until(lambda: two.count() == 1, page)
    expect(two).to_be_hidden()
    assert pane.visible is False
    assert div2.visible is False
    assert pane.width == 200
    assert div2.width == 200


def test_bokeh_pane_detached_stylesheet_and_width_reset(page):
    div = Div(text='Detached Reset')
    pane = Bokeh(div)
    row = Row(pane)
    serve_component(page, row)

    text = page.locator('.bk-clearfix', has_text='Detached Reset')
    expect(text).to_be_visible()
    initial_color = text.evaluate("el => getComputedStyle(el).color")

    pane.param.update(
        stylesheets=[':host { color: rgb(255, 0, 0) !important; }'],
        width=200,
    )
    expect(text).to_have_css('color', 'rgb(255, 0, 0)')
    wait_until(lambda: div.width == 200 and div.min_width == 200, page)

    row.clear()
    wait_until(lambda: page.locator('.bk-clearfix', has_text='Detached Reset').count() == 0, page)

    pane.stylesheets = []
    pane.width = None

    row.append(pane)
    expect(text).to_be_visible()
    expect(text).to_have_css('color', initial_color)
    wait_until(lambda: div.width is None and div.min_width is None, page)
