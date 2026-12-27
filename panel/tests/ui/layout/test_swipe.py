import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.layout import Column, Spacer, Swipe
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, TextInput

pytestmark = pytest.mark.ui


def test_swipe_keyboard_bounds_and_children(page):
    swipe = Swipe(TextInput(), 'After', width=400, start=20, end=80)
    update = Button(label='Update')

    def change(event):
        swipe.after = 'Replaced'
        swipe.param.update(start=10, end=90, value=35, slider_color='red', slider_width=8)

    update.on_click(change)
    serve_component(page, Column(swipe, update))
    field = page.get_by_role('textbox')
    field.fill('draft')
    element = field.element_handle()
    slider = page.get_by_role('slider', name='Swipe')
    expect(slider).to_have_attribute('aria-valuemin', '20')
    expect(slider).to_have_attribute('aria-valuemax', '80')
    for key, value in [('ArrowRight', 51), ('PageDown', 41), ('End', 80), ('ArrowUp', 80), ('Home', 20)]:
        slider.press(key)
        expect(slider).to_have_attribute('aria-valuenow', str(value))
    wait_until(lambda: swipe.value == 20, page)

    page.get_by_text('Update').click()
    expect(page.get_by_text('Replaced')).to_be_visible()
    expect(slider).to_have_attribute('aria-valuemin', '10')
    expect(slider).to_have_attribute('aria-valuemax', '90')
    expect(slider).to_have_attribute('aria-valuenow', '35')
    expect(slider).to_have_css('background-color', 'rgb(255, 0, 0)')
    expect(slider).to_have_css('width', '8px')
    expect(field).to_have_value('draft')
    assert element.evaluate('el => el.isConnected')


@pytest.mark.only_browser('chromium')
def test_swipe_touch(page):
    swipe = Swipe(Spacer(width=400, height=200), Spacer(width=400, height=200), end=70)
    serve_component(page, swipe)
    slider = page.locator('.swipe-container .slider')
    box = slider.bounding_box()
    cdp = page.context.new_cdp_session(page)
    cdp.send('Emulation.setTouchEmulationEnabled', {'enabled': True})
    start = {'x': box['x'] + 2, 'y': box['y'] + 50}
    end = {'x': start['x'] + 150, 'y': start['y']}
    for event, points in [('touchStart', [start]), ('touchMove', [end]), ('touchEnd', [])]:
        cdp.send('Input.dispatchTouchEvent', {'type': event, 'touchPoints': points})
    wait_until(lambda: swipe.value == 70, page)
    expect(slider).to_have_attribute('aria-valuenow', '70')


def test_swipe_resize_and_endpoints(page):
    swipe = Swipe(
        Spacer(sizing_mode='stretch_both', css_classes=['first']),
        Spacer(sizing_mode='stretch_both', css_classes=['second']),
        sizing_mode='stretch_both',
    )
    serve_component(page, swipe)
    slider = page.get_by_role('slider')
    slider.press('End')
    page.set_viewport_size({'width': 640, 'height': 480})
    for child in ('.first', '.second'):
        expect(page.locator(child)).to_have_css('width', '640px')
        expect(page.locator(child)).to_have_css('height', '480px')
    expect(slider).to_be_in_viewport(ratio=1)
    slider.press('Home')
    expect(slider).to_have_attribute('aria-valuenow', '0')
    expect(slider).to_be_in_viewport(ratio=1)
    wait_until(lambda: swipe.value == 0, page)


def test_swipe_zero_width_keyboard_focus(page):
    swipe = Swipe(Spacer(width=400, height=200), Spacer(width=400, height=200), slider_width=0)
    serve_component(page, swipe)
    slider = page.get_by_role('slider')
    for key in ('Home', 'End'):
        slider.press(key)
        expect(slider).to_be_focused()
        assert slider.evaluate('''el => {
            const ring = getComputedStyle(el, '::after')
            return ring.outlineStyle !== 'none' && parseFloat(ring.outlineOffset) < 0 &&
                parseFloat(ring.left) < 0 && parseFloat(ring.right) < 0
        }''')


def test_swipe_fixed_width(page):
    before = Spacer(styles={'background': "red"}, height=400, width=800)
    after = Spacer(styles={'background': "green"}, height=400, width=800)
    swipe = Swipe(
        before,
        after,
    )

    reset = Button(label='Reset', on_click=lambda _: swipe.param.update(value=25))
    serve_component(page, Column(swipe, reset))

    bbox = page.locator(".swipe-container").bounding_box()

    assert bbox['width'] == 800
    assert bbox['height'] == 400

    before_el = page.locator('.swipe-container .outer').first.locator('.inner div')
    assert before_el.evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('background-color')""") == 'rgb(255, 0, 0)'
    bbox_before = before_el.bounding_box()
    assert bbox_before['width'] == 800
    assert bbox_before['height'] == 400

    after_el = page.locator('.swipe-container .outer').nth(1).locator('.inner div')
    assert after_el.evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('background-color')""") == 'rgb(0, 128, 0)'
    bbox_after = after_el.bounding_box()
    assert bbox_after['width'] == 800
    assert bbox_after['height'] == 400

    slider = page.locator('.swipe-container .slider')
    slider_bbox = slider.bounding_box()
    assert slider_bbox['x'] == (bbox['width']/2. + 3)
    slider.drag_to(slider, target_position={'x': (bbox['width']/4.), 'y': 0}, force=True)

    assert page.locator('.swipe-container .outer').nth(0).evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('clip-path')""") == 'polygon(0% 0%, calc(75% + 5px) 0%, calc(75% + 5px) 100%, 0% 100%)'
    assert page.locator('.swipe-container .outer').nth(1).evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('clip-path')""") == 'polygon(calc(75% + 5px) 0%, 100% 0%, 100% 100%, calc(75% + 5px) 100%)'

    wait_until(lambda: swipe.value == 75, page)

    page.get_by_text('Reset').click()

    expect(page.locator('.swipe-container .outer').nth(0)).to_have_css(
        'clip-path', 'polygon(0% 0%, calc(25% + 5px) 0%, calc(25% + 5px) 100%, 0% 100%)'
    )
    expect(page.locator('.swipe-container .outer').nth(1)).to_have_css(
        'clip-path', 'polygon(calc(25% + 5px) 0%, 100% 0%, 100% 100%, calc(25% + 5px) 100%)'
    )


def test_swipe_stretch_width(page):
    before = Spacer(styles={'background': "red"}, height=400, sizing_mode='stretch_width')
    after = Spacer(styles={'background': "green"}, height=400, sizing_mode='stretch_width')
    swipe = Swipe(
        before,
        after,
        sizing_mode='stretch_width'
    )

    reset = Button(label='Reset', on_click=lambda _: swipe.param.update(value=25))
    serve_component(page, Column(swipe, reset))

    bbox = page.locator(".swipe-container").bounding_box()
    assert bbox['height'] == 400

    before_el = page.locator('.swipe-container .outer').first.locator('.inner div')
    assert before_el.evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('background-color')""") == 'rgb(255, 0, 0)'
    bbox_before = before_el.bounding_box()
    assert bbox_before['width'] == bbox['width']
    assert bbox_before['height'] == 400

    after_el = page.locator('.swipe-container .outer').nth(1).locator('.inner div')
    assert after_el.evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('background-color')""") == 'rgb(0, 128, 0)'
    bbox_after = after_el.bounding_box()
    assert bbox_after['width'] == bbox['width']
    assert bbox_after['height'] == 400

    slider = page.locator('.swipe-container .slider')
    slider_bbox = slider.bounding_box()
    assert slider_bbox['x'] == (bbox['width']/2. + 3)
    slider.drag_to(slider, target_position={'x': (bbox['width']/4.), 'y': 0}, force=True)

    assert page.locator('.swipe-container .outer').nth(0).evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('clip-path')""") == 'polygon(0% 0%, calc(75% + 5px) 0%, calc(75% + 5px) 100%, 0% 100%)'
    assert page.locator('.swipe-container .outer').nth(1).evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('clip-path')""") == 'polygon(calc(75% + 5px) 0%, 100% 0%, 100% 100%, calc(75% + 5px) 100%)'

    wait_until(lambda: swipe.value == 75, page)

    page.get_by_text('Reset').click()

    expect(page.locator('.swipe-container .outer').nth(0)).to_have_css(
        'clip-path', 'polygon(0% 0%, calc(25% + 5px) 0%, calc(25% + 5px) 100%, 0% 100%)'
    )
    expect(page.locator('.swipe-container .outer').nth(1)).to_have_css(
        'clip-path', 'polygon(calc(25% + 5px) 0%, 100% 0%, 100% 100%, calc(25% + 5px) 100%)'
    )
