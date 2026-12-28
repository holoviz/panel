import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytest.importorskip('textual')
from textual.app import App
from textual.widgets import Button, Label

import panel as pn

from panel.pane import Textual
from panel.tests.util import serve_component, wait_until

pytestmark = pytest.mark.ui


def test_textual_app(page):
    clicks = []
    panes = []

    def app():
        # Has to be run on the thread
        class ButtonApp(App):

            def compose(self):
                yield Button("Default")

            def on_button_pressed(self, event: Button.Pressed) -> None:
                clicks.append(event)

        app = ButtonApp()
        textual = Textual(app)
        panes.append(textual)
        return textual

    serve_component(page, app)

    expect(page.locator(".xterm-screen")).to_have_count(1)
    expect(page.locator('.xterm-rows')).to_contain_text('Default')
    assert panes[0]._terminal.ncols == 80
    assert page.locator('.xterm-screen').bounding_box()['width'] > 400

    wait_until(lambda: bool(page.mouse.click(50, 50) or clicks), page)


def test_textual_visibility(page):
    panes = []

    class LabelApp(App):
        def compose(self):
            yield Label('Started')

    def app():
        pane = Textual(LabelApp(), visible=False)
        panes.append(pane)
        toggle = pn.widgets.Button(label='Toggle', on_click=lambda _: setattr(pane, 'visible', not pane.visible))
        return pn.Column(toggle, pane)

    serve_component(page, app)
    screen = page.locator('.xterm-screen')
    expect(screen).to_be_attached()
    expect(screen).to_be_hidden()
    assert not panes[0].object.is_running
    button = page.get_by_role('button', name='Toggle')
    button.click()
    expect(page.locator('.xterm-rows')).to_contain_text('Started')
    button.click()
    expect(screen).to_be_hidden()
    button.click()
    expect(screen).to_be_visible()
    expect(page.locator('.xterm-rows')).to_contain_text('Started')


def test_textual_in_dynamic_tabs(page):
    mounted = []

    class CounterApp(App):
        clicks = 0

        def compose(self):
            button = Button('Count: 0')
            # Textual ignores clicks during the press animation.
            button.active_effect_duration = 0
            yield button

        def on_mount(self):
            mounted.append(self)

        def on_button_pressed(self, event):
            self.clicks += 1
            event.button.label = f'Count: {self.clicks}'

    def app():
        return pn.Tabs(('Other', 'Other pane'), ('Counter', Textual(CounterApp())), dynamic=True)

    serve_component(page, app, check_unused_sessions_milliseconds=100, unused_session_lifetime_milliseconds=100)
    # Leave an unmounted app, as when a session expires before its WebSocket connects.
    page.reload()
    screen = page.locator('.xterm-rows')
    for i in range(2):
        page.locator('.bk-tab').nth(1).click()
        expect(screen).to_contain_text(f'Count: {i}')
        page.locator('.xterm-screen').click(position={'x': 50, 'y': 25})
        expect(screen).to_contain_text(f'Count: {i + 1}')
        page.locator('.bk-tab').nth(0).click()
        expect(screen).to_have_count(0)
    counter, = mounted
    assert counter.is_running
    driver = counter._driver
    page.goto('about:blank')

    def check_cleanup():
        assert not counter.is_running
        assert driver._input_watcher is None
        assert driver._size_watcher is None

    wait_until(check_cleanup, page)


def test_textual_replacement_and_removal(page):
    apps = []

    class LabelApp(App):
        def compose(self):
            yield Label(self.title)

    def app():
        first = LabelApp()
        first.title = 'First app'
        second = LabelApp()
        second.title = 'Second app'
        apps.extend([first, second])
        pane = Textual(first, width=500, height=250)
        replace = pn.widgets.Button(label='Replace')
        toggle = pn.widgets.Button(label='Toggle')
        stop = pn.widgets.Button(label='Stop')
        column = pn.Column(replace, toggle, stop, pane)
        replace.on_click(lambda _: setattr(pane, 'object', second))
        toggle.on_click(lambda _: column.pop(-1) if pane in column else column.append(pane))
        stop.on_click(lambda _: setattr(pane, 'object', None))
        return column

    serve_component(page, app)
    screen = page.locator('.xterm-rows')
    expect(screen).to_contain_text('First app')
    page.get_by_role('button', name='Replace').click()
    expect(screen).to_contain_text('Second app')
    assert not apps[0].is_running
    toggle = page.get_by_role('button', name='Toggle')
    toggle.click()
    expect(screen).to_have_count(0)
    toggle.click()
    expect(screen).to_contain_text('Second app')
    assert apps[1].is_running
    toggle.click()
    expect(screen).to_have_count(0)
    page.get_by_role('button', name='Stop').click()
    wait_until(lambda: not apps[1].is_running, page)
    assert apps[1]._driver._input_watcher is None
    assert apps[1]._driver._size_watcher is None
