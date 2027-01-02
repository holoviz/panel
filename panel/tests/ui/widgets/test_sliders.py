import pytest

pytestmark = pytest.mark.ui

from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    DiscreteSlider, EditableFloatSlider, EditableIntSlider,
    EditableRangeSlider, FloatSlider, IntRangeSlider, IntSlider,
)


class _editable_text_input:
    """
    This function is added for convenience, as it is pretty
    cumbersome to find and update the value of Editable text input.
    """

    def __init__(self, page, nth=0):
        self.page = page
        self.text_input = page.locator("input.bk-input").nth(nth)

    @property
    def value(self):
        return self.text_input.input_value()

    @value.setter
    def value(self, value):
        self.text_input.fill(str(value))
        self.text_input.press("Enter")


@pytest.mark.parametrize(
    "widget,val1,val2,val3,func",
    [
       (EditableIntSlider, 25, 24, 20, int),
       (EditableFloatSlider, 25.5, 24.5, 19.5, float),
    ],
    ids=["EditableIntSlider", "EditableFloatSlider"]
)
def test_editableslider_textinput_end(page, widget, val1, val2, val3, func):
    widget = widget()

    serve_component(page, widget)

    text_input = _editable_text_input(page)

    text_input.value = val1
    wait_until(lambda: widget.value == val1, page)
    wait_until(lambda: widget._slider.end == val1, page)
    wait_until(lambda: func(text_input.value) == val1, page)

    text_input.value = val2
    wait_until(lambda: widget.value == val2, page)
    wait_until(lambda: widget._slider.end == val1, page)
    wait_until(lambda: func(text_input.value) == val2, page)

    # Setting fixed end
    widget.fixed_end = val3
    wait_until(lambda: widget.value == val3, page)
    wait_until(lambda: widget._slider.end == val3, page)
    wait_until(lambda: func(text_input.value) == val3, page)

@pytest.mark.parametrize(
    "widget,val1,val2,val3,func",
    [
       (EditableIntSlider, -25, -24, -20, int),
       (EditableFloatSlider, -25.5, -24.5, -19.5, float),
    ],
    ids=["EditableIntSlider", "EditableFloatSlider"]
)
def test_editableslider_textinput_start(page, widget, val1, val2, val3, func):
    widget = widget()

    serve_component(page, widget)

    text_input = _editable_text_input(page)

    text_input.value = val1
    wait_until(lambda: widget.value == val1, page)
    wait_until(lambda: widget._slider.start == val1, page)
    wait_until(lambda: func(text_input.value) == val1, page)

    text_input.value = val2
    wait_until(lambda: widget.value == val2, page)
    wait_until(lambda: widget._slider.start == val1, page)
    wait_until(lambda: func(text_input.value) == val2, page)

    # Setting fixed start
    widget.fixed_start = val3
    wait_until(lambda: widget.value == val3, page)
    wait_until(lambda: widget._slider.start == val3, page)
    wait_until(lambda: func(text_input.value) == val3, page)

@pytest.mark.parametrize(
    "widget",
    [
       EditableIntSlider,
       EditableFloatSlider,
    ],
    ids=["EditableIntSlider", "EditableFloatSlider"]
)
def test_editableslider_button_end(page, widget):
    widget = widget(step=1)
    default_value = widget.value
    step = widget.step
    end = widget.end

    serve_component(page, widget)

    up = page.locator("button").nth(0)
    down = page.locator("button").nth(1)

    up.click()
    wait_until(lambda: widget.value == default_value + step, page)
    wait_until(lambda: widget.value == default_value + step, page)
    wait_until(lambda: widget._slider.end == end, page)

    up.click()
    wait_until(lambda: widget.value == default_value + 2 * step, page)
    wait_until(lambda: widget._slider.end == end + step, page)

    down.click()
    wait_until(lambda: widget.value == default_value + step, page)
    wait_until(lambda: widget._slider.end == end + step, page)


@pytest.mark.parametrize(
    "widget",
    [
       EditableIntSlider,
       EditableFloatSlider
    ],
    ids=["EditableIntSlider", "EditableFloatSlider"]
)
def test_editableslider_button_start(page, widget):
    widget = widget(step=1)
    default_value = widget.value
    step = widget.step
    start = widget.start

    serve_component(page, widget)

    up = page.locator("button").nth(0)
    down = page.locator("button").nth(1)

    down.click()
    wait_until(lambda: widget.value == default_value - step, page)
    wait_until(lambda: widget._slider.start == start - step, page)

    down.click()
    wait_until(lambda: widget.value == default_value - 2 * step, page)
    wait_until(lambda: widget._slider.start == start - 2 * step, page)

    up.click()
    wait_until(lambda: widget.value == default_value - step, page)
    wait_until(lambda: widget._slider.start == start - 2 * step, page)


@pytest.mark.parametrize(
    "widget,val1,val2,val3,func",
    [
       (EditableRangeSlider, 25.5, 24.5, 19.5, float),
    ],
    ids=["EditableRangeSlider"]
)
def test_editablerangeslider_textinput_end(page, widget, val1, val2, val3, func):
    widget = widget()

    serve_component(page, widget)

    text_input = _editable_text_input(page, nth=1)

    text_input.value = val1
    wait_until(lambda: widget.value == (0, val1), page)
    wait_until(lambda: widget._slider.end == val1, page)
    wait_until(lambda: func(text_input.value) == val1, page)

    text_input.value = val2
    wait_until(lambda: widget.value == (0, val2), page)
    wait_until(lambda: widget._slider.end == val1, page)
    wait_until(lambda: func(text_input.value) == val2, page)

    # Setting fixed end
    widget.fixed_end = val3
    wait_until(lambda: widget.value == (0, val3), page)
    wait_until(lambda: widget._slider.end == val3, page)
    wait_until(lambda: func(text_input.value) == val3, page)


@pytest.mark.parametrize(
    "widget,val1,val2,val3,func",
    [
       (EditableRangeSlider, -25.5, -24.5, -19.5, float),
    ],
    ids=["EditableRangeSlider"]
)
def test_editablerangeslider_textinput_start(page, widget, val1, val2, val3, func):
    widget = widget()

    serve_component(page, widget)

    text_input = _editable_text_input(page, nth=0)

    text_input.value = val1
    wait_until(lambda: widget.value == (val1, 1), page)
    wait_until(lambda: widget._slider.start == val1, page)
    wait_until(lambda: func(text_input.value) == val1, page)

    text_input.value = val2
    wait_until(lambda: widget.value == (val2, 1), page)
    wait_until(lambda: widget._slider.start == val1, page)
    wait_until(lambda: func(text_input.value) == val2, page)

    # Setting fixed start
    widget.fixed_start = val3
    wait_until(lambda: widget.value == (val3, 1), page)
    wait_until(lambda: widget._slider.start == val3, page)
    wait_until(lambda: func(text_input.value) == val3, page)


@pytest.mark.parametrize(
    "widget",
    [
       EditableRangeSlider,
    ],
    ids=["EditableRangeSlider"]
)
def test_editablerangeslider_button_end(page, widget):
    widget = widget(step=1)
    default_value = widget.value
    step = widget.step
    end = widget.end

    serve_component(page, widget)

    up = page.locator("button").nth(2)
    down = page.locator("button").nth(3)

    up.click()
    wait_until(lambda: widget.value == (0, default_value[1] + step), page)
    wait_until(lambda: widget._slider.end == end + step, page)

    up.click()
    wait_until(lambda: widget.value == (0, default_value[1] + 2 * step), page)
    wait_until(lambda: widget._slider.end == end + 2 * step, page)

    down.click()
    wait_until(lambda: widget.value == (0, default_value[1] + step), page)
    wait_until(lambda: widget._slider.end == end + 2 * step, page)



@pytest.mark.parametrize(
    "widget",
    [
       EditableRangeSlider,
    ],
    ids=["EditableRangeSlider"]
)
def test_editablerangeslider_button_start(page, widget):
    widget = widget(step=1)
    default_value = widget.value
    step = widget.step
    start = widget.start

    serve_component(page, widget)

    up = page.locator("button").nth(0)
    down = page.locator("button").nth(1)

    down.click()
    wait_until(lambda: widget.value == (default_value[0] - step, 1), page)
    wait_until(lambda: widget._slider.start == start - step, page)

    down.click()
    wait_until(lambda: widget.value == (default_value[0] - 2 * step, 1), page)
    wait_until(lambda: widget._slider.start == start - 2 * step, page)

    up.click()
    wait_until(lambda: widget.value == (default_value[0] - step, 1), page)
    wait_until(lambda: widget._slider.start == start - 2 * step, page)


def test_editablerangeslider_no_overlap(page):
    widget = EditableRangeSlider(value=(0, 2), step=1)

    serve_component(page, widget)

    up_start = page.locator("button").nth(0)
    down_start = page.locator("button").nth(1)
    down_end = page.locator("button").nth(3)

    up_start.click(click_count=3)
    wait_until(lambda: widget.value == (2, 2), page)

    down_start.click()
    wait_until(lambda: widget.value == (1, 2), page)

    down_end.click(click_count=3)
    wait_until(lambda: widget.value == (1, 1), page)


def test_intrangeslider(page):
    # Test for https://github.com/holoviz/panel/issues/6483
    # Which has floating point error, e.g., 4 will return
    # 3.9999999999999996, so we can't use int() in our code
    # but needs to use round() instead.
    widget = IntRangeSlider(start=1, end=10, step=1)
    serve_component(page, widget)

    page.locator(".noUi-touch-area").nth(0).click()
    for _ in range(3):
        page.keyboard.press("ArrowRight")

    wait_until(lambda: widget.value == (4, 10), page)


@pytest.mark.parametrize(
    "widget_cls",
    [FloatSlider, IntSlider, EditableFloatSlider, EditableIntSlider],
    ids=["FloatSlider", "IntSlider", "EditableFloatSlider", "EditableIntSlider"]
)
def test_slider_color_preserved_in_accordion(page, widget_cls):
    """
    Test that slider bar color is preserved when accordion is collapsed
    and expanded. Regression test for:
    https://github.com/holoviz/panel/issues/7565
    """
    import panel as pn

    slider = widget_cls(disabled=False)
    accordion = pn.Accordion(("Slider", slider))
    accordion.active = [0]

    serve_component(page, accordion)

    page.locator(".noUi-target").first.wait_for(state="visible")

    initial_color = page.locator(".noUi-connect").first.evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )

    accordion_element = page.locator(".accordion").first
    accordion_element.wait_for()
    accordion_element.click()
    page.wait_for_timeout(300)

    accordion_element.click()
    page.locator(".noUi-target").first.wait_for(state="visible", timeout=10000)

    restored_color = page.locator(".noUi-connect").first.evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )

    assert initial_color == restored_color, (
        f"Slider color changed after accordion collapse/expand: "
        f"before={initial_color!r}, after={restored_color!r}"
    )


def test_editable_float_slider_default_format_hides_float_noise(page):
    slider = EditableFloatSlider(start=0, end=1, value=0.10000000001)

    serve_component(page, slider)

    text_input = _editable_text_input(page)
    wait_until(lambda: text_input.value == '0.1', page)
    assert slider.value == 0.10000000001


def test_editable_float_slider_default_format_keeps_small_step(page):
    slider = EditableFloatSlider(start=0, end=1, value=0.000123, step=0.000001)

    serve_component(page, slider)

    text_input = _editable_text_input(page)
    wait_until(lambda: text_input.value == '0.000123', page)


@pytest.mark.parametrize('design', ['native', 'fast', 'bootstrap'])
def test_sliders_aligned_with_inputs(page, design):
    import panel as pn

    prev_design = pn.config.design
    try:
        def app():
            pn.config.design = design
            return pn.Row(
                pn.widgets.Select(label='Select', options=['Biology', 'Chemistry'], width=180),
                pn.widgets.FloatInput(label='Input', width=180),
                FloatSlider(label='Float', start=0, end=3.141, step=0.01, value=1.57, width=180),
                IntSlider(label='Int', start=0, end=10, value=5, width=180),
                EditableFloatSlider(label='EFloat', start=0, end=3.141, step=0.01, value=1.57, width=180),
                EditableIntSlider(label='EInt', start=0, end=10, value=5, width=180),
                EditableRangeSlider(label='ERange', start=0, end=3.141, step=0.01, value=(0.5, 2.0), width=180),
                DiscreteSlider(label='Discrete', options=['a', 'b', 'c'], value='b', width=180),
            )

        serve_component(page, app)

        tracks = page.locator('.noUi-target')
        wait_until(lambda: tracks.count() == 6, page)
        select_box = page.locator('select.bk-input').bounding_box()
        input_box = page.locator('.bk-Spinner:not(.slider-edit) input.bk-input').bounding_box()
        select_mid = select_box['y'] + select_box['height'] / 2
        input_mid = input_box['y'] + input_box['height'] / 2
        assert abs(select_mid - input_mid) <= 1.0

        for i in range(6):
            box = tracks.nth(i).bounding_box()
            track_mid = box['y'] + box['height'] / 2
            assert abs(track_mid - select_mid) <= 1.0
    finally:
        pn.config.design = prev_design


@pytest.mark.parametrize('design', ['native', 'fast', 'bootstrap'])
def test_unlabeled_sliders_aligned_with_inputs(page, design):
    import panel as pn

    prev_design = pn.config.design
    try:
        def app():
            pn.config.design = design
            return pn.Row(
                pn.widgets.Select(options=['Biology', 'Chemistry'], width=180),
                pn.widgets.FloatInput(width=180),
                FloatSlider(start=0, end=10, value=5, show_value=False, width=180),
                IntSlider(start=0, end=10, value=5, show_value=False, width=180),
                DiscreteSlider(options=['a', 'b', 'c'], value='b', show_value=False, width=180),
            )

        serve_component(page, app)

        tracks = page.locator('.noUi-target')
        wait_until(lambda: tracks.count() == 3, page)
        select_box = page.locator('select.bk-input').bounding_box()
        input_box = page.locator('.bk-Spinner:not(.slider-edit) input.bk-input').bounding_box()
        select_mid = select_box['y'] + select_box['height'] / 2
        input_mid = input_box['y'] + input_box['height'] / 2
        assert abs(select_mid - input_mid) <= 1.0

        for i in range(3):
            box = tracks.nth(i).bounding_box()
            track_mid = box['y'] + box['height'] / 2
            assert abs(track_mid - select_mid) <= 1.0
    finally:
        pn.config.design = prev_design
