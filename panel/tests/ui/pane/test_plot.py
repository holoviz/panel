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
