import pytest

pytest.importorskip("playwright")

from bokeh.models import Tooltip
from playwright.sync_api import Expect, expect

from panel.depends import bind
from panel.layout import Column
from panel.template import MaterialTemplate
from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    Button, CheckButtonGroup, MenuButton, RadioButtonGroup, TextAreaInput,
    TooltipIcon,
)

pytestmark = pytest.mark.ui


def test_button_click(page):
    button = Button(label='Click')

    events = []
    def cb(event):
        events.append(event)
    button.on_click(cb)

    serve_component(page, button)

    page.click('.bk-btn')

    wait_until(lambda: len(events) == 1, page)


@pytest.mark.parametrize('material_template', [False, True])
def test_menu_button_repeated_selection(page, material_template):
    menu_button = MenuButton(label='Menu', items=[('Option A', 'a')])
    selections = []
    bind(selections.append, menu_button.param.clicked, watch=True)
    app = MaterialTemplate(main=[menu_button]) if material_template else menu_button

    serve_component(page, app)

    for count in (1, 2):
        page.get_by_role('button', name='Menu', exact=True).click()
        page.get_by_text('Option A', exact=True).click()
        wait_until(lambda count=count: len(selections) == count, page)

    assert selections == ['a', 'a']


@pytest.mark.parametrize(
    "description_fn",
    [
        lambda: "Test",
        lambda: Tooltip(content="Test", position="right"),
        lambda: TooltipIcon(value="Test"),
    ],
    ids=["str", "Tooltip", "TooltipIcon"],
)
@pytest.mark.parametrize(
    "button_fn,button_locator",
    [
        (lambda **kw: Button(**kw), ".bk-btn"),
        (lambda **kw: CheckButtonGroup(options=["A", "B"], **kw), ".bk-btn-group"),
        (lambda **kw: RadioButtonGroup(options=["A", "B"], **kw), ".bk-btn-group"),
    ],
    ids=["Button", "CheckButtonGroup", "RadioButtonGroup"],
)
def test_button_tooltip(page, button_fn, button_locator, description_fn):
    # description_fn must build a fresh Tooltip/TooltipIcon per test - a bokeh
    # Model shared across documents gets its property values wiped when the
    # first document's session is destroyed (Model.destroy() clears
    # _property_values), silently breaking every other user of that instance.
    pn_button = button_fn(label="test", description=description_fn(), description_delay=0)

    serve_component(page, pn_button)

    button = page.locator(button_locator)
    expect(button).to_have_count(1)
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)

    # Hovering over the button should show the tooltip
    page.hover(button_locator)
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(1)
    expect(tooltip).to_have_text("Test")

    # Removing hover should hide the tooltip
    page.hover("body")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)


@pytest.mark.parametrize(
    ("box", "side", "repeats", "position"),
    [
        ((20, 50, 100, 40), "right", 1, None),
        ((370, 50, 100, 40), "left", 1, None),
        ((25, 50, 450, 40), "below", 1, None),
        ((25, 252, 450, 40), "above", 1, None),
        ((25, 50, 450, 40), "below", 4, None),
        ((5, 5, 490, 290), "overlap", 60, None),
        ((20, 50, 100, 40), "below", 1, "bottom"),
    ],
    ids=["preferred", "flip-left", "below", "above", "wrap", "overlap", "explicit"],
)
def test_button_tooltip_stays_in_viewport(page, box, side, repeats, position):
    page.set_viewport_size({"width": 500, "height": 300})
    left, top, width, height = box
    text = " ".join(["Target pressure unit for the conversion."] * repeats)
    button = Button(
        label="Help", width=width, height=height, margin=0,
        styles={"position": "fixed", "left": f"{left}px", "top": f"{top}px"},
        description=Tooltip(content=text, position=position) if position else text,
        description_delay=0,
    )
    serve_component(page, button)

    trigger = page.get_by_role("button", name="Help")
    trigger.hover()
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_text(text)
    bounds = tooltip.evaluate("el => el.getRootNode().host.getBoundingClientRect().toJSON()")
    target = trigger.evaluate("el => el.getRootNode().host.getBoundingClientRect().toJSON()")
    assert 0 <= bounds["left"] < bounds["right"] <= 500
    assert 0 <= bounds["top"] < bounds["bottom"] <= 300
    if side == "right":
        assert bounds["left"] >= target["right"]
    elif side == "left":
        assert bounds["right"] <= target["left"]
    elif side == "below":
        assert bounds["top"] >= target["bottom"]
    elif side == "above":
        assert bounds["bottom"] <= target["top"]
    else:
        assert bounds["left"] < target["right"] and bounds["right"] > target["left"]
        assert bounds["top"] < target["bottom"] and bounds["bottom"] > target["top"]


@pytest.mark.parametrize(
    "button_fn,button_locator",
    [
        (lambda **kw: Button(**kw), ".bk-btn"),
        (lambda **kw: CheckButtonGroup(options=["A", "B"], **kw), ".bk-btn-group"),
        (lambda **kw: RadioButtonGroup(options=["A", "B"], **kw), ".bk-btn-group"),
    ],
    ids=["Button", "CheckButtonGroup", "RadioButtonGroup"],
)
def test_button_tooltip_with_delay(page, button_fn, button_locator):
    pn_button = button_fn(label="test", description="Test", description_delay=300)

    exp = Expect()
    exp.set_options(timeout=200)

    serve_component(page, pn_button)

    button = page.locator(button_locator)
    expect(button).to_have_count(1)
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)

    # Hovering over the button should not show the tooltip
    page.hover(button_locator)
    tooltip = page.locator(".bk-tooltip-content")
    exp(tooltip).to_have_count(0)

    # After 100 ms the tooltip should be visible
    wait_until(lambda: exp(tooltip).to_have_count(1), page)

    # Removing hover should hide the tooltip
    page.hover("body")
    tooltip = page.locator(".bk-tooltip-content")
    wait_until(lambda: exp(tooltip).to_have_count(0), page)

    # Hovering over the button for a short time should not show the tooltip
    page.hover(button_locator)
    page.wait_for_timeout(50)
    page.hover("body")
    page.wait_for_timeout(300)
    exp(tooltip).to_have_count(0)


def test_widget_disabled_toggle(page):
    dummy_button = Button(label="dummy", color='primary')
    dummy_text = TextAreaInput()
    toggle_button = Button(label="toggle")

    def toggle(_):
        dummy_button.disabled = True
        dummy_text.disabled = True
        dummy_button.disabled = False
        dummy_text.disabled = False

    toggle_button.on_click(toggle)

    serve_component(page, Column(dummy_button, dummy_text, toggle_button))

    toggle_btn = page.locator('button', has_text='toggle')
    expect(toggle_btn).to_have_count(1)

    dummy_btn = page.locator('button', has_text='dummy')
    textarea = page.locator('textarea')

    # Click toggle and verify widgets are not stuck disabled
    toggle_btn.click()
    page.wait_for_timeout(500)

    expect(dummy_btn).to_be_enabled()
    expect(textarea).to_be_enabled()

    # Click toggle again to verify repeated toggling works
    toggle_btn.click()
    page.wait_for_timeout(500)

    expect(dummy_btn).to_be_enabled()
    expect(textarea).to_be_enabled()
