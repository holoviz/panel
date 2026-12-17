import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect
from tornado.web import RequestHandler

from panel.config import config
from panel.io.state import state
from panel.layout import Column
from panel.pane import Markdown
from panel.template import BootstrapTemplate
from panel.tests.util import serve_component
from panel.widgets import Button

pytestmark = pytest.mark.ui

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

@pytest.mark.parametrize('reconnect', [False, True])
def test_download_link_disconnect(page, reconnect):
    """A same-tab attachment must not suppress connection handling (#9339)."""
    class Download(RequestHandler):
        def get(self):
            # Firefox closes the socket on navigation. Reproduce that close in Chromium too.
            for connection in doc.session_context.session._subscribed_connections:
                connection._socket.close(code=1001)
            self.set_header('Content-Disposition', 'attachment; filename=report.txt')
            self.write('Report')

    doc = None

    def app():
        nonlocal doc
        doc = state.curdoc
        config.reconnect = reconnect
        config.disconnect_notification = 'Disconnected!'
        button = Button(label='Ping')
        button.on_click(lambda event: button.param.update(label='Pong'))
        return Column(Markdown('[Download](/report)'), button)

    serve_component(page, app, extra_patterns=[('/report', Download)])

    with page.expect_download() as download:
        page.get_by_role('link', name='Download').click()
    assert download.value.failure() is None

    if not reconnect:
        expect(page.locator('.notyf__message')).to_have_text('Disconnected!')
        return

    expect(page.locator('.notyf__reconnect .notyf__message')).to_be_visible()
    page.get_by_role('button', name='Ping').click()
    expect(page.get_by_role('button', name='Pong')).to_be_visible()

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
