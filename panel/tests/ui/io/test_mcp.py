import json
import pathlib

from urllib.parse import quote

import pytest

try:
    from playwright.sync_api import expect

    pytestmark = pytest.mark.ui
except ImportError:
    pytestmark = pytest.mark.skip("playwright not available")

from bokeh.application.handlers import FunctionHandler
from bokeh.models import Div

import panel as pn

from panel.io.application import Application
from panel.io.session import generate_session
from panel.io.state import state
from panel.tests.util import serve_and_wait, wait_until

HERE = pathlib.Path(__file__).parent

TOOL_INPUT = {'year': 2024}

TOOL_RESULT = {
    'content': [{'type': 'text', 'text': 'Loaded 2024'}],
    'structuredContent': {'rows': 3},
}


def serve_in_host(page, app, host_context=None, tool_input=TOOL_INPUT, tool_result=TOOL_RESULT, *, same_origin=False):
    sessions = []

    def view():
        if not same_origin:
            pn.config.mcp_allowed_origins = [f'http://localhost:{port}']
        sessions.append(state.mcp)
        return app()

    # Serving the host from localhost and the View from 127.0.0.1 makes them
    # cross-origin, as in a real host, while satisfying Chromium's local
    # network access checks.
    port = serve_and_wait(view, static_dirs={'mcp-host': str(HERE)})
    config = {
        'app': f'http://127.0.0.1:{port}/?mcp=1',
        'hostContext': host_context or {},
        'toolInput': tool_input,
        'toolResult': tool_result,
    }
    host = '127.0.0.1' if same_origin else 'localhost'
    page.goto(f'http://{host}:{port}/mcp-host/mcp_host.html#{quote(json.dumps(config))}')
    wait_until(lambda: len(sessions) == 1, page)
    mcp = sessions[0]
    assert mcp is not None
    wait_until(lambda: mcp.connected, page)
    return mcp, page.frame_locator('#view')


def host_messages(page, direction='in'):
    return [
        entry['message'] for entry in page.evaluate('() => window.host.messages')
        if entry['direction'] == direction
    ]


@pytest.mark.parametrize('origins', [[], ['https://one.example.org', 'https://two.example.org']])
def test_mcp_rejects_unlisted_parent(page, origins):
    sessions = []

    def app():
        pn.config.mcp_allowed_origins = origins
        sessions.append(state.mcp)
        return pn.pane.Markdown('Local only')

    port = serve_and_wait(app, static_dirs={'mcp-host': str(HERE)})
    config = {'app': f'http://127.0.0.1:{port}/?mcp=1'}
    page.goto(f'http://localhost:{port}/mcp-host/mcp_host.html#{quote(json.dumps(config))}')
    frame = page.frame_locator('#view')
    expect(frame.locator('.markdown')).to_have_text('Local only')
    expect(frame.locator('#pn-mcp-overlay')).to_be_hidden()
    assert [msg.get('method') for msg in host_messages(page)] == (['ui/initialize'] if origins else [])
    assert not page.evaluate('() => window.host.isInitialized')
    assert not sessions[0].connected


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_mcp_handshake(page, server_implementation):
    mcp, frame = serve_in_host(page, lambda: pn.pane.Markdown('# Hello MCP'))

    expect(frame.locator('h1')).to_contain_text('Hello MCP')
    expect(frame.locator('#loader')).to_have_count(0)
    expect(frame.locator('#pn-mcp-overlay')).to_be_hidden()

    wait_until(lambda: mcp.tool_input == TOOL_INPUT, page)
    wait_until(lambda: mcp.tool_result == TOOL_RESULT, page)
    assert mcp.host_info == {'name': 'panel-test-host', 'version': '1.0.0'}
    assert 'serverTools' in mcp.host_capabilities

    methods = [msg.get('method') for msg in host_messages(page)]
    assert methods[:2] == ['ui/initialize', 'ui/notifications/initialized']
    initialize = host_messages(page)[0]
    assert initialize['params']['protocolVersion'] == '2026-01-26'
    assert initialize['params']['appInfo']['name'] == 'panel'
    assert initialize['params']['appCapabilities']['tools'] == {'listChanged': True}


def test_mcp_bundled_components(page, panel_ui):
    def app():
        grid = pn.GridStack(width=480, height=150)
        grid[0, 0] = panel_ui.Button(label='Grid button')
        floating = pn.layout.FloatPanel('Floating content', width=250, height=120, contained=True)
        chart = pn.pane.Vizzu(
            {'Year': ['2024', '2025'], 'Count': [2, 4]},
            config={'x': 'Year', 'y': 'Count', 'title': 'Annual count'}, width=400, height=240
        )
        return pn.Column(grid, floating, chart)

    _, frame = serve_in_host(page, app, same_origin=True)
    expect(frame.get_by_role('button', name='Grid button')).to_be_visible()
    expect(frame.get_by_text('Floating content')).to_be_visible()
    expect(frame.get_by_role('img', name='Annual count').locator('canvas')).to_be_visible()


def test_mcp_page_keeps_host_viewport(page, panel_ui):
    _, frame = serve_in_host(page, lambda: panel_ui.Page(main=[panel_ui.Button(label='Click me')]))
    expect(frame.get_by_role('button', name='Click me')).to_be_in_viewport()
    assert page.locator('#view').bounding_box()['height'] > 0


def test_mcp_host_context_theme(page):
    mcp, frame = serve_in_host(
        page, lambda: pn.pane.Markdown('Themed'),
        host_context={
            'theme': 'dark', 'locale': 'de-DE', 'displayMode': 'inline',
            'styles': {'variables': {'--color-background-primary': 'rgb(1, 2, 3)'}}
        }
    )

    assert mcp.theme == 'dark'
    assert mcp.locale == 'de-DE'
    assert mcp.display_mode == 'inline'
    expect(frame.locator('html')).to_have_attribute('data-mcp-theme', 'dark')
    expect(frame.locator('body')).to_have_css('background-color', 'rgb(1, 2, 3)')


def test_mcp_host_style_patch(page):
    initial = {'--color-background-primary': 'rgb(1, 2, 3)'}
    mcp, frame = serve_in_host(page, lambda: pn.pane.Markdown('Theme'), {'styles': {'variables': initial}})
    patch = {'--color-text-primary': 'rgb(4, 5, 6)', 'display': 'none'}
    page.evaluate('variables => window.host.setHostContext({styles: {variables}})', patch)
    body = frame.locator('body')
    expect(body).to_have_css('color', 'rgb(4, 5, 6)')
    expect(body).to_have_css('background-color', 'rgb(1, 2, 3)')
    expect(body).to_be_visible()
    wait_until(lambda: mcp.host_context['styles']['variables'] == {**initial, **patch}, page)


def test_mcp_host_context_changed(page):
    mcp, _ = serve_in_host(page, lambda: pn.pane.Markdown('Theme'), host_context={'theme': 'light'})

    assert mcp.theme == 'light'
    page.evaluate("() => window.host.setHostContext({theme: 'dark', displayMode: 'fullscreen'})")
    wait_until(lambda: mcp.theme == 'dark', page)
    assert mcp.display_mode == 'fullscreen'
    assert mcp.host_context['theme'] == 'dark'
    expect(page.frame_locator('#view').locator('html')).to_have_attribute('data-mcp-theme', 'dark')


def test_mcp_update_model_context_from_callback(page):
    def app():
        async def update(event):
            await state.mcp.update_model_context(
                content=[{'type': 'text', 'text': 'Viewing 2024'}],
                structured_content={'year': 2024}
            )
            button.label = 'Updated'
        button = pn.widgets.Button(label='Update')
        button.on_click(update)
        return button

    _, frame = serve_in_host(page, app)

    frame.locator('button').click()
    wait_until(lambda: page.evaluate('() => window.modelContext') == {
        'content': [{'type': 'text', 'text': 'Viewing 2024'}],
        'structuredContent': {'year': 2024}
    }, page)
    expect(frame.locator('button')).to_have_text('Updated')


def test_mcp_send_message_from_callback(page):
    def app():
        async def send(event):
            await state.mcp.send_message('Why are these different?')
            button.label = 'Sent'
        button = pn.widgets.Button(label='Send')
        button.on_click(send)
        return button

    _, frame = serve_in_host(page, app)

    frame.locator('button').click()
    expect(frame.locator('button')).to_have_text('Sent')
    request = next(
        msg for msg in host_messages(page) if msg.get('method') == 'ui/message'
    )
    assert request['params'] == {
        'role': 'user', 'content': [{'type': 'text', 'text': 'Why are these different?'}]
    }


def test_mcp_call_server_tool(page):
    results = []

    def app():
        async def call(event):
            results.append(await state.mcp.call_tool('fetch', {'id': 1}))
        button = pn.widgets.Button(label='Fetch')
        button.on_click(call)
        return button

    _, frame = serve_in_host(page, app)

    frame.locator('button').click()
    wait_until(lambda: results == [{'content': [{'type': 'text', 'text': 'server ran fetch'}]}], page)
    assert page.evaluate('() => window.serverToolCalls') == [{'name': 'fetch', 'arguments': {'id': 1}}]


@pytest.mark.parametrize('bokeh', [False, True])
def test_mcp_host_calls_view_tool(page, bokeh):
    def app():
        text = Div(text='Waiting for a message') if bokeh else pn.pane.Str('Waiting for a message')

        @state.mcp.tool
        def set_text(message: str) -> str:
            """Replace the text in the View."""
            if bokeh:
                text.text = message
            else:
                text.object = message
            return 'Updated'

        return text

    _, frame = serve_in_host(page, app)

    tools = page.evaluate('() => window.host.listTools()')
    assert tools == {'tools': [{
        'name': 'set_text',
        'description': 'Replace the text in the View.',
        'inputSchema': {
            'type': 'object', 'properties': {'message': {'type': 'string'}}, 'required': ['message']
        }
    }]}

    invalid = page.evaluate("() => window.host.callTool('set_text', {message: 1})")
    assert invalid['isError']
    expect(frame.get_by_text('Waiting for a message')).to_be_visible()
    result = page.evaluate("() => window.host.callTool('set_text', {message: 'Hello'})")
    assert result == {'content': [{'type': 'text', 'text': 'Updated'}]}
    expect(frame.get_by_text('Hello')).to_be_visible()


def test_mcp_async_tool_can_await_host(page):
    def app():
        @state.mcp.tool
        async def save():
            await state.mcp.update_model_context(content=[{'type': 'text', 'text': 'Saved'}], timeout=3)
            return 'Done'

        return pn.pane.Markdown('Save')

    serve_in_host(page, app)
    result = page.evaluate("() => window.host.callTool('save', {})")
    assert result == {'content': [{'type': 'text', 'text': 'Done'}]}
    assert page.evaluate('() => window.modelContext.content[0].text') == 'Saved'


def test_mcp_host_calls_failing_view_tool(page):
    def app():
        @state.mcp.tool
        def fail():
            raise ValueError('Nope')
        return pn.pane.Markdown('Failing')

    serve_in_host(page, app)

    result = page.evaluate("() => window.host.callTool('fail', {})")
    assert result == {'content': [{'type': 'text', 'text': 'ValueError: Nope'}], 'isError': True}


def test_mcp_teardown(page):
    reasons = []

    def app():
        async def flush(reason):
            await state.mcp.update_model_context(content=[{'type': 'text', 'text': reason}], timeout=3)
            reasons.append(reason)

        state.mcp.on_teardown(flush)
        return pn.pane.Markdown('Teardown')

    serve_in_host(page, app)

    assert page.evaluate("() => window.host.teardown('closed')") == {}
    assert reasons == ['closed']


def test_mcp_remove_before_handshake(page):
    page.add_init_script("""
      window.addEventListener('pn-mcp-rendered', () => {
        const bridge = window.__panelMCP__
        bridge.ready = new Promise(resolve => window.finishHandshake = resolve)
      })
    """)
    port = serve_and_wait(lambda: pn.pane.Markdown('Waiting'), static_dirs={'mcp-host': str(HERE)})
    config = {'app': '/?mcp=1'}
    page.goto(f'http://127.0.0.1:{port}/mcp-host/mcp_host.html#{quote(json.dumps(config))}')
    frame = page.frame_locator('#view')
    expect(frame.locator('#pn-mcp-overlay')).to_be_hidden()
    page.evaluate('() => window.host.initialized')
    assert frame.locator('body').evaluate("""async () => {
      const view = Bokeh.index.roots.find(v => v.model.name === 'mcp')
      view.remove()
      window.finishHandshake()
      await window.__panelMCP__.ready
      return view.model.connected
    }""") is False


def test_mcp_remove_rejects_pending_request(page):
    _, frame = serve_in_host(page, lambda: pn.pane.Markdown('Connected'))
    frame.locator('body').evaluate("""() => {
      const view = Bokeh.index.roots.find(v => v.model.name === 'mcp')
      view.model.trigger_event = () => view.remove()
    }""")
    error = page.evaluate("""() => {
      window.host.requestTimeout = 3000
      return window.host.listTools().catch(error => error.message)
    }""")
    assert error == 'Panel View was removed'


def test_mcp_size_changed(page):
    def app():
        toggle = pn.widgets.Toggle(label='More rows')
        rows = pn.Column(*(pn.pane.Markdown(f'Row {i}') for i in range(10)))
        extra = pn.Column(*(pn.pane.Markdown(f'Extra {i}') for i in range(10)), visible=toggle.param.value)
        return pn.Column(toggle, rows, extra)

    _, frame = serve_in_host(page, app)

    def height():
        sizes = [msg['params'] for msg in host_messages(page) if msg.get('method') == 'ui/notifications/size-changed']
        return sizes[-1]['height'] if sizes else 0

    wait_until(lambda: height() > 200, page)
    initial = height()
    frame.get_by_text('More rows').click()
    wait_until(lambda: height() > initial + 200, page)
    frame.get_by_text('More rows').click()
    wait_until(lambda: height() == initial, page)
    expect(page.locator('#view')).to_have_css('height', f'{initial}px')


def test_mcp_container_dimensions_follow_display_mode(page):
    _, frame = serve_in_host(page, lambda: pn.pane.Markdown('Resizable'))

    def root_style():
        return frame.locator('html').evaluate("el => [el.style.height, el.style.maxHeight]")

    page.evaluate(
        "() => window.host.setHostContext({displayMode: 'fullscreen', "
        "containerDimensions: {width: 1200, height: 800}})"
    )
    wait_until(lambda: root_style() == ['100vh', ''], page)

    page.evaluate(
        "() => window.host.setHostContext({displayMode: 'inline', "
        "containerDimensions: {width: 736, maxHeight: 5000}})"
    )
    wait_until(lambda: root_style() == ['', '5000px'], page)


@pytest.mark.parametrize('warm', [False, True])
def test_mcp_fallback_uses_current_url(page, reuse_sessions, warm):
    with pn.config.set(mcp=True):
        if warm:
            app = Application(FunctionHandler(lambda doc: doc.add_root(Div(text='Hello'))))
            state._sessions['/', 'default', True] = generate_session(app)
        port = serve_and_wait(lambda: pn.pane.Markdown('Hello'), static_dirs={'mcp-host': str(HERE)})
        url = f'http://127.0.0.1:{port}/'
        if not warm:
            assert page.request.get(url + '?year=2023').ok
        session = state._sessions['/', 'default', True]
        current = url + '?year=2024&mcp=1'
        response = page.request.get(current)
        assert state._sessions['/', 'default', True] is session
        assert 'year=2023' not in response.text()
        policy = "connect-src 'none'; sandbox allow-scripts allow-same-origin"
        headers = {**response.headers, 'content-security-policy': policy}
        page.route(current, lambda route: route.fulfill(response=response, headers=headers))
        host = url + 'mcp-host/mcp_host.html#' + quote(json.dumps({'app': current}))
        page.goto(host)
        page.evaluate('() => window.host.initialized')
        link = page.frame_locator('#view').get_by_role('link', name='Open in browser')
        expect(link).to_be_visible()
        assert page.locator('#view').bounding_box()['height'] > 0
        expect(link).to_be_in_viewport()
        fallback = url + '?year=2024&mcp=0'
        expect(link).to_have_attribute('href', fallback)
        page.evaluate("() => window.host.onRequest('ui/open-link', params => { window.opened = params.url; return {} })")
        link.click()
        wait_until(lambda: page.evaluate('() => window.opened') == fallback, page)


def test_mcp_view_opened_top_level(page):
    sessions = []

    def app():
        sessions.append(state.mcp)
        return pn.pane.Markdown('# Standalone')

    port = serve_and_wait(app)
    page.goto(f'http://127.0.0.1:{port}/?mcp=1')

    expect(page.locator('h1')).to_contain_text('Standalone')
    expect(page.locator('#pn-mcp-overlay')).to_be_hidden()
    assert page.evaluate('() => window.__panelMCP__') is None
    assert len(sessions) == 1
    assert sessions[0] is not None
    assert not sessions[0].connected
