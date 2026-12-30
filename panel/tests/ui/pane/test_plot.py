import pytest

pytest.importorskip("playwright")

from bokeh.models import Div
from playwright.sync_api import expect

from panel.layout import Row
from panel.pane import Bokeh
from panel.tests.util import serve_component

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
