import asyncio
import threading
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel import Column, Row, bind
from panel.pane import panel
from panel.param import ParamFunction
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button
from panel.widgets.indicators import Progress

pytestmark = pytest.mark.ui


@pytest.mark.parametrize('generator_type', ['sync', 'async'])
def test_param_generator_progress_is_not_loading(page, panel_ui, generator_type):
    first, finish = threading.Event(), threading.Event()
    show_progress = Button(label='Show progress')
    complete = Button(label='Finish')
    show_progress.on_click(lambda event: first.set())
    complete.on_click(lambda event: finish.set())

    def sync_function():
        first.wait()
        yield panel_ui.Column('Processing: 50%', Progress(value=50))
        finish.wait()
        yield 'Done'

    async def async_function():
        await asyncio.to_thread(first.wait)
        yield panel_ui.Column('Processing: 50%', Progress(value=50))
        await asyncio.to_thread(finish.wait)
        yield 'Done'

    function = sync_function if generator_type == 'sync' else async_function
    pane = ParamFunction(function, loading_indicator=True)

    try:
        serve_component(page, Column(Row(show_progress, complete), pane))
        expect(page.locator('.pn-loading')).to_have_count(1)
        show_progress_button = page.get_by_role('button', name='Show progress', exact=True)
        show_progress_button.click()
        expect(page.get_by_text('Processing: 50%', exact=True)).to_be_visible()
        expect(page.locator('.pn-loading')).to_have_count(0)
        assert pane._async_task is not None

        page.get_by_role('button', name='Finish', exact=True).click()
        expect(page.get_by_text('Done', exact=True)).to_be_visible()
        expect(page.locator('.pn-loading')).to_have_count(0)
    finally:
        first.set()
        finish.set()


def test_param_function_displays_svg_after_text(page):
    button = Button(label='Next')
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><circle cx="10" cy="10" r="8"/></svg>'
    values = ['Ready', svg, 42]
    pane = ParamFunction(bind(values.__getitem__, button.param.clicks))
    serve_component(page, Column(button, pane))

    expect(page.get_by_text('Ready', exact=True)).to_be_visible()
    next_button = page.get_by_role('button', name='Next', exact=True)
    next_button.click()
    expect(page.locator('img[src^="data:image/svg+xml"]')).to_be_visible()
    next_button.click()
    expect(page.locator('pre')).to_have_text('42')


def test_param_defer_load(page):
    def defer_load():
        time.sleep(0.5)
        return 'I render after load!'

    component = panel(defer_load, defer_load=True)

    serve_component(page, component)

    assert page.locator(".pn-loading")

    expect(page.locator(".markdown").locator("div")).to_have_text('I render after load!\n')


def test_param_throttled_slider_repeated_exclusive_boundary(page):
    import param

    from panel import Param
    from panel.tests.util import wait_until

    class Test(param.Parameterized):
        value = param.Number(default=1, bounds=(0, 2), inclusive_bounds=(False, True))

    obj = Test()
    controls = Param(obj, widgets={'value': {'throttled': True}})
    serve_component(page, controls)
    handle = page.locator('.noUi-handle')
    expect(handle).to_be_visible()
    for _ in range(2):
        handle.hover()
        page.mouse.down()
        track = page.locator('.noUi-base').bounding_box()
        page.mouse.move(track['x'], track['y'] + track['height'] / 2, steps=5)
        page.mouse.up()
        wait_until(lambda: controls._widgets['value'].value == 1, page)
        assert obj.value == 1
        wait_until(lambda: float(handle.get_attribute('aria-valuenow')) == 1, page)


@pytest.mark.parametrize('parameter_type', ['DateRange', 'CalendarDateRange'])
def test_param_date_range_without_default(page, parameter_type):
    from datetime import date, datetime

    import param

    from panel import Param
    from panel.tests.util import wait_until

    class Test(param.Parameterized):
        value = getattr(param, parameter_type)(bounds=(date(2020, 1, 1), date(2020, 1, 5)))

    obj = Test()
    controls = Param(obj)
    serve_component(page, controls)
    handles = page.locator('.noUi-handle')
    expect(handles).to_have_count(2)
    expect(handles.first).to_be_visible()
    expect(handles.last).to_be_visible()
    assert obj.value is None
    expect(page.locator('.noUi-connect')).to_be_visible()
    handles.first.focus()
    page.keyboard.press('ArrowRight')
    selected = ((datetime(2020, 1, 1, 0, 1), datetime(2020, 1, 5))
                if parameter_type == 'DateRange' else (date(2020, 1, 2), date(2020, 1, 5)))
    wait_until(lambda: obj.value == selected, page)


def test_param_sort_dynamic_preserves_input(page):
    import param

    from panel import Param

    class Form(param.Parameterized):
        z_text = param.String(default="")
        a_count = param.Integer(default=1)

    form = Form()
    controls = Param(form, show_name=False)
    serve_component(page, controls)

    labels = page.locator("label")
    expect(labels).to_have_text(["Z text", "A count"])

    text_input = page.get_by_role("textbox", name="Z text")
    text_input.click()
    text_input.press_sequentially("draft")
    expect(text_input).to_have_value("draft")
    assert form.z_text == ""

    controls.sort = True
    expect(labels).to_have_text(["A count", "Z text"])
    expect(text_input).to_have_value("draft")


def test_reactive_expr_show_widgets_dynamic(page):
    from panel.param import ReactiveExpr
    from panel.widgets import IntSlider

    slider = IntSlider(label="Factor", value=2, start=0, end=10)
    expr = ReactiveExpr(slider.rx() + 1)
    serve_component(page, expr)

    expect(page.locator(".noUi-handle")).to_have_count(1)
    expect(page.locator("pre")).to_have_text("3")

    slider.value = 5
    expect(page.locator("pre")).to_have_text("6")

    expr.show_widgets = False
    expect(page.locator(".noUi-handle")).to_have_count(0)
    expect(page.locator("pre")).to_have_text("6")

    expr.show_widgets = True
    expect(page.locator(".noUi-handle")).to_have_count(1)
    expect(page.locator(".bk-slider-title")).to_contain_text("5")


def test_reactive_expr_show_widgets_preserves_uncommitted_input(page):
    from panel.param import ReactiveExpr
    from panel.widgets import TextInput

    text = TextInput(label="Msg", value="")
    expr = ReactiveExpr(text.rx() + "!")
    serve_component(page, expr)

    textbox = page.get_by_role("textbox", name="Msg")
    expect(textbox).to_have_value("")
    textbox.fill("draft")
    wait_until(lambda: text.value_input == "draft", page)
    assert text.value == ""

    expr.show_widgets = False
    expect(textbox).to_have_count(0)
    expect(page.locator("p")).to_have_text("!")

    expr.show_widgets = True
    expect(textbox).to_have_count(1)
    expect(textbox).to_have_value("draft")
    assert text.value == ""
    assert text.value_input == "draft"

    textbox.fill("draft2")
    textbox.blur()
    wait_until(lambda: text.value == "draft2", page)
    expect(page.locator("p")).to_have_text("draft2!")
