import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.tests.util import serve_component, wait_until
from panel.widgets import DiscretePlayer, Player

pytestmark = pytest.mark.ui


def test_player_faster_click_shows_ms(page):
    player = Player()
    serve_component(page, player)

    faster_element = page.locator(".faster")
    faster_element.click()

    wait_until(lambda: player.interval == 350)
    assert faster_element.inner_text() == "2.9\nfps"

    wait_until(lambda: faster_element.inner_text() == "")


def test_player_slower_click_shows_ms(page):
    player = Player()
    serve_component(page, player)

    slower_element = page.locator(".slower")
    slower_element.click()

    wait_until(lambda: player.interval == 714)
    assert slower_element.inner_text() == "1.4\nfps"

    wait_until(lambda: slower_element.inner_text() == "")


def test_init(page):
    player = Player()
    serve_component(page, player)

    assert not page.is_visible('pn-player-value')
    assert page.query_selector('.pn-player-value') is None


def test_show_value(page):
    player = Player(show_value=True)
    serve_component(page, player)

    wait_until(lambda: page.query_selector('.pn-player-value') is not None)
    assert page.query_selector('.pn-player-value') is not None


def test_player_updates_bounds_and_value(page):
    player = Player(value=2, show_value=True)
    serve_component(page, player)
    slider = page.get_by_role('slider')
    expect(slider).to_have_value('2')

    player.param.update(start=1, end=20)
    expect(slider).to_have_attribute('min', '1')
    expect(slider).to_have_attribute('max', '20')

    player.value = 15
    expect(slider).to_have_value('15')
    expect(page.locator('.pn-player-value')).to_have_text('15')


def test_discrete_player_updates_frame_label(page):
    player = DiscretePlayer(options={'One': 1, 'Two': 2})
    serve_component(page, player)
    label = page.locator('.pn-player-value')
    expect(label).to_have_text('One')

    player.value = 2
    expect(label).to_have_text('Two')
    player.options = {'A': 1, 'B': 2}
    expect(label).to_have_text('B')


def test_label(page):
    player = Player(label='test')
    serve_component(page, player)

    expect(page.locator('label')).to_have_count(3)
    assert page.query_selector('.pn-player-value') is None

    label = page.locator('.pn-player-title:has-text("test")')
    expect(label).to_have_count(1)


def test_value_align(page):
    player = Player(label='test', value_align='end')
    serve_component(page, player)

    label = page.locator('.pn-player-title:has-text("test")')
    expect(label).to_have_css("text-align", "right")


def test_label_and_show_value(page):
    player = Player(label='test', show_value=True)
    serve_component(page, player)

    expect(page.locator('label')).to_have_count(3)
    assert page.query_selector('.pn-player-value') is not None

    label = page.locator('.pn-player-title:has-text("test")')
    expect(label).to_have_count(1)

def test_player_visible_buttons(page):
    player = Player(visible_buttons=["play", "pause"])
    serve_component(page, player)

    expect(page.locator(".play")).to_be_visible()
    assert page.is_visible(".pause")
    assert not page.is_visible(".reverse")
    assert not page.is_visible(".first")
    assert not page.is_visible(".previous")
    assert not page.is_visible(".next")
    assert not page.is_visible(".last")
    assert not page.is_visible(".slower")
    assert not page.is_visible(".faster")

    player.visible_buttons = ["first"]
    expect(page.locator(".first")).to_be_visible()
    assert not page.is_visible(".play")
    assert not page.is_visible(".pause")


def test_player_visible_loop_options(page):
    player = Player(visible_loop_options=["loop", "once"])
    serve_component(page, player)

    expect(page.locator(".loop")).to_be_visible()
    expect(page.locator(".once")).to_be_visible()
    expect(page.locator(".reflect")).to_be_hidden()

    player.visible_loop_options = ["reflect"]
    expect(page.locator(".reflect")).to_be_visible()
    expect(page.locator(".reflect")).to_be_checked()
    expect(page.locator(".loop")).to_be_hidden()
    expect(page.locator(".once")).to_be_hidden()


def test_discrete_player_reorder_options(page):
    player = DiscretePlayer(options=['Jan', 'Feb', 'Mar'], value='Feb')
    serve_component(page, player)

    slider = page.locator('input[type="range"]')
    expect(slider).to_have_value('1')

    player.options = ['Dec', 'Mar', 'Jan', 'Feb']
    expect(slider).to_have_value('3')


def test_player_scale_buttons(page):
    player = Player(scale_buttons=2)
    serve_component(page, player)

    expect(page.locator(".play")).to_have_attribute(
        "style",
        "text-align: center; flex-grow: 2; margin: 2px; transform: scale(2); max-width: 50px; border-style: outset;",
    )
