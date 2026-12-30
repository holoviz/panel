import asyncio
import threading
import time

from datetime import datetime

import param
import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel import Column, Row, bind
from panel.chat import ChatAreaInput
from panel.pane import panel
from panel.param import ParamFunction
from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    AutocompleteInput, Button, LiteralInput, PasswordInput, TextAreaInput,
    TextInput,
)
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


@pytest.mark.parametrize("widget_cls, kwargs, initial_display, draft_text, expected_committed", [
    pytest.param(TextInput, {"label": "Msg", "value": "old"}, "old", "draft", "draft", id="TextInput"),
    pytest.param(TextAreaInput, {"label": "Msg", "value": "old"}, "old", "draft", "draft", id="TextAreaInput"),
    pytest.param(ChatAreaInput, {"label": "Msg", "value": "old"}, "old", "draft", None, id="ChatAreaInput"),
    pytest.param(PasswordInput, {"label": "Msg", "value": "old"}, "old", "draft", "draft", id="PasswordInput"),
    pytest.param(
        AutocompleteInput, {"label": "Msg", "restrict": False, "value": "old"},
        "old", "draft", "draft", id="AutocompleteInput",
    ),
    pytest.param(
        AutocompleteInput, {"label": "Msg", "options": ["old", "draft"], "restrict": True, "value": "old"},
        "old", "dra", "draft", id="AutocompleteInput-completion-restrict",
    ),
    pytest.param(
        AutocompleteInput, {"label": "Msg", "options": ["old", "draft"], "restrict": False, "value": "old"},
        "old", "dra", "draft", id="AutocompleteInput-completion-unrestricted",
    ),
    pytest.param(LiteralInput, {"label": "Msg", "value": "old"}, "'old'", "'draft'", "draft", id="LiteralInput"),
])
def test_reactive_expr_show_widgets_preserves_uncommitted_input(
    page, widget_cls, kwargs, initial_display, draft_text, expected_committed
):
    from panel.param import ReactiveExpr

    widget = widget_cls(**kwargs)
    expr = ReactiveExpr(widget.rx() + "!")
    serve_component(page, expr)

    control = page.get_by_label("Msg")
    expect(control).to_have_value(initial_display)
    control.fill(draft_text)
    wait_until(lambda: next(iter(widget._models.values()))[0].value_input == draft_text, page)
    assert widget.value == "old"

    expr.show_widgets = False
    expect(control).to_have_count(0)
    expect(page.locator("p")).to_have_text("old!")

    expr.show_widgets = True
    expect(control).to_have_count(1)
    expect(control).to_have_value(draft_text)
    assert widget.value == "old"

    control.focus()
    control.blur()
    if expected_committed is not None:
        wait_until(lambda: widget.value == expected_committed, page)
        expect(page.locator("p")).to_have_text(f"{expected_committed}!")
        if widget_cls is AutocompleteInput:
            expect(control).to_have_value(expected_committed)
    else:
        expect(control).to_have_value(draft_text)
        expect(page.locator("p")).to_have_text("old!")
        assert widget.value == "old"
        assert next(iter(widget._models.values()))[0].value == "old"


def test_text_inputs_initial_render_and_empty_draft_remount(page):
    import param

    from panel import Column, Param
    from panel.param import ReactiveExpr
    from panel.widgets import (
        DatetimeInput, DatetimeRangeInput, TextAreaInput, TextInput,
    )

    dt = datetime(2025, 1, 2, 3, 4, 5)
    dt_end = datetime(2025, 1, 3, 4, 5, 6)

    class DateForm(param.Parameterized):
        when = param.Date(default=dt)

    class DefaultTextInput(TextInput):
        value = param.String(default="starting")

    class DefaultTextAreaInput(TextAreaInput):
        value = param.String(default="starting")

    standalone_dt = DatetimeInput(label="Standalone DT", value=dt)
    param_dt = Param(DateForm(), show_name=False)
    range_dt = DatetimeRangeInput(label="Range DT", value=(dt, dt_end), css_classes=["range-dt"])
    cloned_text = TextInput(label="Cloned Text", value="old").clone(value="new")
    cloned_area = TextAreaInput(label="Cloned Area", value="old").clone(value="new")
    default_text = DefaultTextInput(label="Default Text")
    default_area = DefaultTextAreaInput(label="Default Area")

    dt_expr_widget = DatetimeInput(label="Draft DT", value=dt)
    dt_expr = ReactiveExpr(dt_expr_widget.rx().strftime("%Y-%m-%d"))

    layout = Column(
        standalone_dt,
        param_dt,
        range_dt,
        cloned_text,
        cloned_area,
        default_text,
        default_area,
        dt_expr,
    )
    serve_component(page, layout)

    expect(page.get_by_label("Standalone DT")).to_have_value("2025-01-02 03:04:05")
    expect(page.get_by_label("When")).to_have_value("2025-01-02 03:04:05")
    expect(page.locator(".range-dt input").nth(0)).to_have_value("2025-01-02 03:04:05")
    expect(page.locator(".range-dt input").nth(1)).to_have_value("2025-01-03 04:05:06")
    expect(page.get_by_label("Cloned Text")).to_have_value("new")
    expect(page.get_by_label("Cloned Area")).to_have_value("new")
    expect(page.get_by_label("Default Text")).to_have_value("starting")
    expect(page.get_by_label("Default Area")).to_have_value("starting")

    draft_dt = page.get_by_label("Draft DT")
    expect(draft_dt).to_have_value("2025-01-02 03:04:05")
    draft_dt.fill("")
    wait_until(lambda: next(iter(dt_expr_widget._models.values()))[0].value_input == "", page)
    assert dt_expr_widget.value == dt

    dt_expr.show_widgets = False
    expect(draft_dt).to_have_count(0)

    dt_expr.show_widgets = True
    expect(draft_dt).to_have_count(1)
    expect(draft_dt).to_have_value("")
    assert dt_expr_widget.value == dt


@pytest.mark.parametrize("factory, initial_display, edit_value, expected_value", [
    pytest.param(
        lambda: AutocompleteInput(label="Field", value="old", restrict=False),
        "old", "", "old", id="AutocompleteInput-clear",
    ),
    pytest.param(
        lambda: type("DefaultTextInput", (TextInput,), {"value": param.String(default="starting")})(label="Field"),
        "starting", "", "starting", id="TextInput-subclass-clear",
    ),
    pytest.param(
        lambda: TextInput(label="Field", value="old").clone(value="new"),
        "new", "old", "new", id="TextInput-clone-previous",
    ),
])
def test_reactive_expr_preserves_edit_matching_stale_value_input(
    page, factory, initial_display, edit_value, expected_value
):
    from panel import Column
    from panel.param import ReactiveExpr
    from panel.widgets import Button

    widget = factory()
    expr = ReactiveExpr(widget.rx() + "!")
    sync = Button(label="Sync")
    serve_component(page, Column(expr, sync))

    control = page.get_by_label("Field")
    expect(control).to_have_value(initial_display)

    control.fill(edit_value)
    # Click without moving focus so the edit stays uncommitted while confirming
    # the preceding input message has reached Python.
    page.get_by_role("button", name="Sync").evaluate("el => el.click()")
    wait_until(lambda: sync.clicks == 1, page)
    assert widget.value == expected_value

    expr.show_widgets = False
    expect(control).to_have_count(0)

    expr.show_widgets = True
    expect(control).to_have_count(1)
    expect(control).to_have_value(edit_value)
    assert widget.value == expected_value


@pytest.mark.parametrize("widget_cls", [
    pytest.param(TextInput, id="TextInput"),
    pytest.param(PasswordInput, id="PasswordInput"),
    pytest.param(ChatAreaInput, id="ChatAreaInput"),
])
def test_detached_value_input_clear_not_restored_on_remount(page, widget_cls):
    from panel import Column

    widget = widget_cls(label="Field")
    col = Column(widget)
    serve_component(page, col)

    control = page.get_by_label("Field")
    expect(control).to_have_value("")
    control.fill("draft")
    wait_until(lambda: widget.value_input == "draft", page)

    col.clear()
    expect(control).to_have_count(0)

    widget.value_input = ""
    col.append(widget)
    expect(control).to_have_count(1)
    expect(control).to_have_value("")
    assert widget.value_input == ""


@pytest.mark.parametrize("widget_cls", [
    pytest.param(TextInput, id="TextInput"),
    pytest.param(PasswordInput, id="PasswordInput"),
    pytest.param(TextAreaInput, id="TextAreaInput"),
])
def test_mounted_value_input_replacement_cancels_restored_blur_commit(page, widget_cls):
    from panel import Column
    from panel.widgets import Button

    widget = widget_cls(label="Field", value="old")
    sync = Button(label="Sync")
    col = Column(widget)
    serve_component(page, Column(col, sync))

    control = page.get_by_label("Field")
    expect(control).to_have_value("old")
    control.fill("draft")
    wait_until(lambda: widget.value_input == "draft", page)
    assert widget.value == "old"

    col.clear()
    expect(control).to_have_count(0)
    col.append(widget)
    expect(control).to_have_count(1)
    expect(control).to_have_value("draft")

    widget.value_input = "author"
    expect(control).to_have_value("author")

    control.focus()
    control.blur()
    page.get_by_role("button", name="Sync").click()
    wait_until(lambda: sync.clicks == 1, page)
    expect(control).to_have_value("author")
    assert widget.value == "old"

    control.fill("edited")
    control.blur()
    wait_until(lambda: widget.value == "edited", page)
    expect(control).to_have_value("edited")
