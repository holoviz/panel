import errno
import socket

from urllib.parse import quote

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect
from tornado.ioloop import IOLoop

from panel import config, state
from panel.layout import Column
from panel.pane import Markdown
from panel.template import BootstrapTemplate
from panel.tests.conftest import PROACTOR_SHUTDOWN_BUG
from panel.tests.util import serve_and_wait, serve_component, wait_until
from panel.widgets import Button, IntSlider

pytestmark = pytest.mark.ui


@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_redirect(page, prefix):
    serve_component(page, '### App', prefix=prefix, suffix=prefix)

    expect(page.locator("h3")).to_have_text('App')

@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_redirect_via_proxy(page, prefix, reverse_proxy):
    port, proxy = reverse_proxy
    serve_component(page, '### App', prefix=prefix, suffix=f"/proxy{prefix or '/'}", port=port, proxy=proxy)

    expect(page.locator("h3")).to_have_text('App')

@pytest.mark.internet
@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_page_links(page, prefix):
    serve_component(page, {'app1': '### App1', 'app2': '### App2'}, prefix=prefix, suffix=prefix, wait=False)

    card = page.locator('.pn-card-link').nth(0)
    expect(card).to_be_attached()
    card.click()

    expect(page.locator("h3")).to_have_text('App1')

@pytest.mark.internet
@pytest.mark.parametrize('prefix', ['', '/prefix/'])
def test_server_index_page_links_via_proxy(page, prefix, reverse_proxy):
    port, proxy = reverse_proxy
    serve_component(page, {'app1': '### App1', 'app2': '### App2'}, prefix=prefix, suffix=f"/proxy{prefix or '/'}", port=port, proxy=proxy, wait=False)

    card = page.locator('.pn-card-link').nth(0)
    expect(card).to_be_attached()
    card.click()

    expect(page.locator("h3")).to_have_text('App1')


@pytest.mark.internet
def test_server_reuse_sessions(page, reuse_sessions):
    def app(counts=[0]):
        content = f'### Count {counts[0]}'
        counts[0] += 1
        return content

    _, port = serve_component(page, app)

    expect(page.locator(".markdown h3")).to_have_text('Count 0')

    page.goto(f"http://localhost:{port}")

    expect(page.locator(".markdown h3")).to_have_text('Count 1')


def test_server_reuse_sessions_with_session_key_func(page, reuse_sessions):
    config.session_key_func = lambda r: (r.path, r.arguments.get('arg', [''])[0])
    def app(counts=[0]):
        title = state.session_args.get('arg', [b''])[0].decode('utf-8')
        content = f"### Count {counts[0]}"
        tmpl = BootstrapTemplate(title=title)
        tmpl.main.append(content)
        counts[0] += 1
        return tmpl

    _, port = serve_component(page, app, suffix='/?arg=foo')

    expect(page).to_have_title('foo')
    expect(page.locator(".markdown h3")).to_have_text('Count 0')

    page.goto(f"http://localhost:{port}/?arg=bar")

    expect(page).to_have_title('bar')
    expect(page.locator(".markdown h3")).to_have_text('Count 1')


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_fastapi_server(page, server_implementation):
    slider = IntSlider(label="Slider", start=0, end=10, value=3)
    serve_component(page, slider)
    expect(page.locator(".noUi-target")).to_be_visible()


@pytest.mark.skipif(not PROACTOR_SHUTDOWN_BUG, reason='Only affected Windows Proactor loops')
@pytest.mark.parametrize('server_implementation', ['fastapi'], indirect=True)
@pytest.mark.parametrize('error', [errno.ECONNRESET, errno.ENOTCONN])
def test_proactor_server_shutdown_closes_disconnected_socket(server_implementation, monkeypatch, error):
    """A failed shutdown must not leave the socket attached to the server (CPython #163645)."""
    port = serve_and_wait(Markdown('# Title'), server_id='proactor')
    server = state._servers['proactor'][0]
    connections = server.server_state.connections
    wait_until(lambda: not connections)
    with socket.create_connection(('127.0.0.1', port)):
        wait_until(lambda: len(connections) == 1)
        transport = next(iter(connections)).transport
        sock = transport._sock
        shutdown = socket.socket.shutdown
        attempts = []

        def disconnect(self, how):
            if self is sock:
                attempts.append(how)
                raise OSError(error, 'peer disconnected')
            return shutdown(self, how)

        monkeypatch.setattr(socket.socket, 'shutdown', disconnect)
        state._threads['proactor'].stop()
        assert attempts == [socket.SHUT_RDWR]
        assert sock.fileno() == -1
        assert transport._server is None


def test_server_dynamic_layout_with_bokeh_model_mutation(page):
    """
    Regression test for models being referenced before they are defined.

    Bokeh dispatches the events it collects at the end of a locked
    callback, so appending a new component to a layout and then mutating
    one of its Bokeh models in the same callback must not reorder the
    two patches, otherwise the client is asked to apply a change to a
    model it has never been sent.
    """
    from bokeh.models import ColumnDataSource
    from bokeh.plotting import figure

    def app():
        col = Column()
        button = Button(label='Add')

        def add(event, counter=[0]):
            counter[0] += 1
            source = ColumnDataSource(data={'x': [0, 1], 'y': [0, 1]})
            fig = figure(width=200, height=200, title=f'fig {counter[0]}')
            fig.line('x', 'y', source=source)
            col.append(Column(f'### Item {counter[0]}', fig))
            fig.title.text = f'fig {counter[0]} updated'
            source.data = {'x': [0, 1, 2], 'y': [2, 1, 0]}

        button.on_click(add)
        return Column(button, col)

    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))

    serve_component(page, app)

    for i in range(1, 6):
        page.click('button:has-text("Add")')
        expect(page.locator('.markdown h3')).to_have_count(i)
        expect(page.locator('.bk-Canvas')).to_have_count(i)

    assert not errors


@pytest.mark.parametrize('threaded', [False, True])
def test_server_session_owned_loops(context, threaded, request):
    builds = {}

    def app():
        doc = state.curdoc
        session = doc.session_context
        owner = session.server_context.application_context.io_loop
        builds[session.id] = owner
        button = Button(label='Click')

        async def clicked(event):
            if state.curdoc is doc and IOLoop.current() is owner:
                button.label = 'Same loop'

        button.on_click(clicked)
        return button

    if threaded:
        request.getfixturevalue('threads')
    assert (state._thread_pool is not None) is threaded
    port = serve_and_wait(app, num_loops=4)
    pages = [context.new_page() for _ in range(16)]
    for page in pages:
        # Start every navigation before waiting for any page to render.
        page.evaluate('url => location.assign(url)', f'http://localhost:{port}/')
    for page in pages:
        page.get_by_role('button', name='Click').click()
    for page in pages:
        expect(page.get_by_role('button', name='Same loop')).to_be_visible(timeout=15000)
    assert len(builds) == 16
    assert len(set(builds.values())) == 4


def test_server_function_app_error_renders_as_text(page):
    payload = '<img src=x onerror="document.title=\'XSS\'">'

    def app():
        key = state.session_args.get('item', [b''])[0].decode()
        return Markdown({}[key])

    serve_component(page, app, suffix=f'/?item={quote(payload)}')

    alert = page.locator('.alert-danger pre')
    expect(alert).to_contain_text(f'KeyError: {payload!r}')
    expect(page.locator('.alert-danger img')).to_have_count(0)
    assert page.title() != 'XSS'


@pytest.mark.parametrize('path', ['/asset/abc/', '/components', '/components/'])
def test_server_subpath_app_renders_and_connects(page, path):
    clicks = []

    def app():
        button = Button(label='Click')
        button.on_click(lambda e: clicks.append(e))
        return Column(Markdown(f'Page {state.route_params.get("subpath")}'), button)

    error_responses = []
    page.on('response', lambda r: error_responses.append(r.url) if r.status >= 400 else None)
    serve_component(page, {'/': app}, suffix=path, subpaths=True)

    expect(page.locator('.markdown')).to_have_text(f'Page {path.lstrip("/")}')
    page.locator('.bk-btn').click()
    wait_until(lambda: len(clicks) == 1, page)
    assert error_responses == []
