import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.config import config
from panel.io.state import state
from panel.layout import Column
from panel.pane import Markdown
from panel.template import BootstrapTemplate
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

pytestmark = pytest.mark.ui

def test_dismiss_notification_after_design_change(page, panel_ui):
    def app():
        config.notifications = True
        handle = state.notifications.info('Working', duration=0)
        config.design = panel_ui.MaterialUIDesign
        return Button(label='Dismiss', on_click=lambda event: handle.destroy())

    serve_component(page, app)
    toast = page.get_by_text('Working', exact=True)
    expect(toast).to_be_visible()
    page.get_by_role('button', name='Dismiss').click()
    expect(toast).not_to_be_visible()


def test_notifications_no_template(page):
    def callback(event):
        state.notifications.error('MyError')

    def app():
        config.notifications = True
        button = Button(label='Display error')
        button.on_click(callback)
        return button

    serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator('.notyf__message')).to_have_text('MyError')

def test_notifications_multiple(page):
    def callback(event):
        state.notifications.error('MyError')
        state.notifications.error('MyError2')

    def app():
        config.notifications = True
        button = Button(label='Display error')
        button.on_click(callback)
        return button

    serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator('.notyf__message')).to_have_count(2)
    expect(page.locator('.notyf__message').nth(0)).to_have_text('MyError')
    expect(page.locator('.notyf__message').nth(1)).to_have_text('MyError2')

def test_notifications_with_template(page):
    def callback(event):
        state.notifications.error('MyError')

    with config.set(notifications=True):
        button = Button(label='Display error')
        button.on_click(callback)
        tmpl = BootstrapTemplate()
        tmpl.main.append(button)

    serve_component(page, tmpl)

    page.click('.bk-btn')

    expect(page.locator('.notyf__message')).to_have_text('MyError')

def test_ready_notification(page):
    def app():
        config.ready_notification = 'Ready!'
        return Markdown('Ready app')

    serve_component(page, app)

    expect(page.locator('.notyf__message')).to_have_text('Ready!')

def test_disconnect_notification(page):
    def app():
        config.disconnect_notification = 'Disconnected!'
        button = Button(label='Stop server')
        button.js_on_click(code="""
        Bokeh.documents[0].event_manager.send_event({'event_name': 'connection_lost', 'publish': false})
        """)
        return button

    serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator('.notyf__message')).to_have_text('Disconnected!')

def test_reconnect_notification(page):
    doc = None

    def app():
        nonlocal doc
        doc = state.curdoc
        config.reconnect = True
        config.disconnect_notification = 'Disconnected!'
        col = Column()
        button = Button(label='Stop server', on_click=lambda _: col.append('Foo'))
        col.append(button)
        return col

    serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator(".markdown").locator("div")).to_have_text('Foo\n')

    session = doc.session_context.server_context.sessions[0]

    # Close WebSocket on the server loop, Tornado streams are not thread safe
    ws_connection = list(session._subscribed_connections)[0]._socket.ws_connection
    ws_connection.stream.io_loop.add_callback(ws_connection.close)

    # Ensure reconnect notifications are shown
    expect(page.locator('.notyf__message').nth(0)).to_have_text('Disconnected! Reconnecting now.')
    expect(page.locator('.notyf__message', has_text='Connection with server was re-established.')).to_have_count(1)

    # Ensure that session state persists
    expect(page.locator(".markdown").locator("div")).to_have_text('Foo\n')

def test_onload_notification(page):
    def onload_callback():
        state.notifications.warning("Warning", duration=0)
        state.notifications.info("Info", duration=0)

    def app():
        config.notifications = True
        state.onload(onload_callback)
        return Markdown("# Hello world")

    serve_component(page, app)

    expect(page.locator('.notyf__message')).to_have_count(2)
    expect(page.locator('.notyf__message').nth(0)).to_have_text("Warning")
    expect(page.locator('.notyf__message').nth(1)).to_have_text("Info")


def test_notifications_overlapping_independent_expiry(page):
    notifications = None

    def callback(event):
        state.notifications.info('Short', duration=1500)
        state.notifications.error('Persistent', duration=0)

    def app():
        nonlocal notifications
        config.notifications = True
        notifications = state.notifications
        button = Button(label='Notify')
        button.on_click(callback)
        return button

    serve_component(page, app)

    page.click('.bk-btn')

    expect(page.locator('.notyf__message')).to_have_text(['Short', 'Persistent'])

    # After the short notification expires, the persistent one must remain
    # visible and the expired one must be removed from Python state.
    expect(page.locator('.notyf__message')).to_have_text(['Persistent'])
    assert page.evaluate('() => typeof window.notification') == 'undefined'
    wait_until(lambda: [n.message for n in notifications.notifications] == ['Persistent'], page)


def test_notifications_dismiss_earlier_keeps_newer(page):
    notifications = None
    messages = ['First', 'Second']

    def callback(event):
        state.notifications.info(messages.pop(0), duration=0)

    def app():
        nonlocal notifications
        config.notifications = True
        notifications = state.notifications
        button = Button(label='Notify')
        button.on_click(callback)
        return button

    serve_component(page, app)

    page.click('.bk-btn')
    expect(page.locator('.notyf__message')).to_have_text(['First'])

    page.click('.bk-btn')
    expect(page.locator('.notyf__message')).to_have_text(['First', 'Second'])
    page.locator('.notyf__dismiss-btn').first.click()

    expect(page.locator('.notyf__message')).to_have_text(['Second'])
    wait_until(lambda: [n.message for n in notifications.notifications] == ['Second'], page)


def test_notifications_cleared_stays_cleared_on_position_change(page):
    handles = []

    def app():
        config.notifications = True
        area = state.notifications
        send = Button(label='Send', on_click=lambda _: handles.append(area.info('Cleared', duration=1500)))
        clear = Button(label='Clear', on_click=lambda _: area.clear())
        move = Button(label='Move', on_click=lambda _: area.param.update(position='top-left'))
        return Column(send, clear, move)

    serve_component(page, app)

    page.get_by_role('button', name='Send').click()
    expect(page.locator('.notyf__message')).to_have_text(['Cleared'])
    page.get_by_role('button', name='Clear').click()
    expect(page.locator('.notyf__message')).to_have_count(0)
    wait_until(lambda: handles[0]._destroyed, page)

    # Changing the position creates a new toaster and renders again
    page.get_by_role('button', name='Move').click()
    expect(page.locator('.notyf')).to_have_count(2)
    expect(page.locator('.notyf__message')).to_have_count(0)
