import os
import time

from threading import Event
from unittest.mock import patch

import param
import pytest

try:
    from playwright.sync_api import expect

    pytestmark = pytest.mark.ui
except ImportError:
    pytestmark = pytest.mark.skip("playwright not available")

import panel as pn

from panel.tests.util import (
    _STYLESHEETS_SETTLED, linux_only, proxied_oauth_provider, run_panel_serve,
    serve_component, wait_for_port, wait_until, write_file,
)
from panel.util import parse_query
from panel.widgets import FloatSlider, RangeSlider, TextInput


def verify_document_location(expected_location, page):
    for key in expected_location:
        wait_until(lambda: key in page.evaluate('() => document.location'), page)  # noqa: B023
        wait_until(lambda: page.evaluate('() => document.location')[key] == expected_location[key], page)  # noqa: B023


def test_set_url_params_update_document(page):
    def app():
        """Simple app to set url by widgets' values"""
        w1 = FloatSlider(label='Slider', start=0, end=10)
        w2 = TextInput(label='Text')
        w3 = RangeSlider(label='RangeSlider', start=0, end=10)
        widgets = pn.Row(w1, w2, w3)

        pn.state.location.sync(w1, {'value': 'slider_value'})
        pn.state.location.sync(w2, {'value': 'text_value'})
        pn.state.location.sync(w3, {'value': 'range_value'})

        def cb():
            w1.value = 2
            w2.value = 'Simple Text'
            w3.value = (1, 2)

        pn.state.onload(cb)
        return widgets

    _, port = serve_component(page, app)

    expected_location = {
        'protocol': 'http:',
        'hostname': '127.0.0.1',
        'port': f'{port}',
        'pathname': '/',
        'hash': '',
        'reload': None
    }
    verify_document_location(expected_location, page)
    wait_until(lambda: parse_query(page.evaluate('() => document.location')['search']) == {
        'range_value': [1, 2],
        'slider_value': 2,
        'text_value': 'Simple Text'
    }, page)


def test_set_hash_update_document(page):
    def app():
        """simple app to set hash at onload"""
        widget = TextInput(label='Text')

        def cb():
            pn.state.location.hash = '#123'

        pn.state.onload(cb)
        return widget

    _, port = serve_component(page, app)

    expected_location = {
        'href': f'http://127.0.0.1:{port}/#123',
        'protocol': 'http:',
        'hostname': '127.0.0.1',
        'port': f'{port}',
        'pathname': '/',
        'search': '',
        'hash': '#123',
        'reload': None
    }
    verify_document_location(expected_location, page)


def test_set_document_location_update_state(page):
    widget = TextInput(label='Text')

    def app():
        if pn.state.location:
            pn.state.location.sync(widget, {'value': 'text_value'})

        def cb():
            """Do nothing callback"""
            # validate value of search in pn.state.location
            assert pn.state.location.search == '?text_value=Text+Value'

        pn.state.onload(cb)
        return widget

    serve_component(page, app, suffix="/?text_value=Text+Value")

    # confirm value of the text input widget
    wait_until(lambda: widget.value == 'Text Value', page)


def test_set_nested_pathname_then_load_markdown_no_console_errors(page):
    markdown_text = "Dynamically loaded markdown"

    def app():
        layout = pn.Column(pn.pane.Markdown("Initial markdown"))

        def cb():
            pn.state.location.pathname = "/foo/bar"
            layout.append(pn.pane.Markdown(markdown_text))

        pn.state.onload(cb)
        return layout

    msgs, _ = serve_component(page, app)

    expect(page.locator(".markdown")).to_have_count(2)

    assert [
        msg for msg in msgs
        if msg.type == 'error' and 'favicon' not in msg.location['url']
    ] == []


_NAVIGATING_APP = """
import panel as pn

button = pn.widgets.Button(name="Navigate")
at = pn.widgets.StaticText(value=pn.bind(lambda p: f"At {{p}}", pn.state.location.param.pathname))
layout = pn.Column(button, at, pn.pane.Markdown("Initial markdown"))

def navigate(*_):
    pn.state.location.pathname = {pathname!r}
    layout.append(pn.pane.Markdown("Dynamically loaded markdown"))

if {on_click!r}:
    button.on_click(navigate)
else:
    pn.state.onload(navigate)
layout.servable()
"""


@linux_only
@pytest.mark.parametrize('pathname,proxy_mode,on_click', [
    ('/foo/bar', None, False),
    ('/foo/bar/', None, False),
    ('/foo/', None, False),
    ('/foo/bar', None, True),
    # Once the browser reported the url it loaded the proxy prefix is known
    ('/foo/bar/', 'stripped', True),
    # Before that only a configured root path declares it
    ('/foo/bar/', 'root_path', False),
], ids=['onload', 'trailing_slash', 'shallow', 'click', 'proxy', 'proxy_root_path'])
def test_set_nested_pathname_with_panel_serve_resolves_resources_from_root(
    py_file, port, page, pathname, proxy_mode, on_click
):
    app_name = os.path.basename(py_file.name)[:-3]
    requests = []
    page.on('response', lambda r: requests.append((r.status, r.url)))
    page.on('requestfailed', lambda r: requests.append(('failed', r.url)))

    with proxied_oauth_provider() as proxy:
        # The proxy strips its prefix, so the server only sees it if it is
        # configured as the root path.
        prefix = '/proxy' if proxy_mode else ''
        write_file(_NAVIGATING_APP.format(pathname=f'{prefix}{pathname}', on_click=on_click), py_file.file)
        args = ["--port", str(port), py_file.name]
        if proxy_mode:
            args += ["--allow-websocket-origin", f"localhost:{proxy['port']}"]
        if proxy_mode == 'root_path':
            args += ["--root-path", "/proxy/"]
        with run_panel_serve(args) as p:
            port = wait_for_port(p.stdout)
            if proxy_mode:
                proxy['upstream'] = port
                url = f"http://localhost:{proxy['port']}/proxy/{app_name}"
            else:
                url = f"http://localhost:{port}/{app_name}"
            msgs = []
            page.on("console", lambda msg: msgs.append(msg.text))
            page.goto(url)
            if on_click:
                wait_until(lambda: any("Websocket connection 0 is now open" in msg for msg in msgs), page)
                page.wait_for_function(_STYLESHEETS_SETTLED, timeout=15000)
                # The server has to know the url the browser loaded
                expect(page.get_by_text(f"At {prefix}/{app_name}")).to_be_visible()
                page.locator(".bk-btn").click()

            expect(page.locator(".markdown")).to_have_count(2)
            wait_until(lambda: page.url.endswith(f'{prefix}{pathname}'), page)
            page.wait_for_function(_STYLESHEETS_SETTLED, timeout=15000)

    assert [(status, url) for status, url in requests if status == 'failed' or status >= 400] == []
    assert [url for _, url in requests if '/foo/' in url] == []
    if proxy_mode:
        assert [url for _, url in requests if url.startswith('http') and '/proxy/' not in url] == []


def test_reload_set_at_build_time_navigates_on_pathname_change(page):
    def app():
        pn.state.location.reload = True
        button = pn.widgets.Button(label='Navigate')
        button.on_click(lambda e: setattr(pn.state.location, 'pathname', '/other'))
        return button

    serve_component(page, app)

    page.evaluate("() => { window.__marker = true }")
    page.locator('.bk-btn').click()

    # Evaluating while the page navigates raises, so wait for the load to finish
    page.wait_for_url('**/other')
    assert page.evaluate("() => window.__marker === undefined")


@pytest.mark.parametrize('replace', [False, True])
@pytest.mark.parametrize(('reload', 'start', 'target', 'end'), [
    (False, '/', {'query': {'p': 1}}, '/?p=1'),
    (True, '/', {'query': {'p': 1}}, '/?p=1'),
    (True, '/', {'hash': 'frag'}, '/#frag'),
    (True, '/#frag', {'hash': ''}, '/#'),
    (True, '/', {'query': {'p': 1}, 'hash': 'frag'}, '/?p=1#frag'),
])
def test_navigate_history(page, replace, reload, start, target, end):
    def app():
        location = pn.state.location
        location.reload = reload
        button = pn.widgets.Button(label='Navigate')
        button.on_click(lambda e: location.navigate(**target, replace=replace))
        return button

    serve_component(page, app, suffix=start)
    button = page.get_by_role('button', name='Navigate')
    before = page.evaluate('history.length')
    page.evaluate('window.__marker = true')
    button.click()
    page.wait_for_url(f'**{end}')
    expect(button).to_be_visible()
    assert page.evaluate('history.length') == before + (0 if replace else 1)
    assert page.evaluate('window.__marker === undefined') == (reload and 'query' in target)


@pytest.mark.parametrize(('search', 'replace', 'added'), [('', False, 0), ('?q=1', True, 0), ('?q=1', False, 1)])
def test_runtime_reload_history(page, search, replace, added):
    serve_component(page, pn.pane.Markdown('Reload'))
    before = page.evaluate('history.length')
    with page.expect_event('load'):
        page.evaluate("""([search, replace]) => {
            const model = Bokeh.documents[0].get_model_by_name('location')
            model.setv({search, replace, reload: true})
        }""", [search, replace])
    expect(page.locator('.markdown')).to_have_text('Reload')
    assert page.evaluate('location.search') == search
    assert page.evaluate('history.length') == before + added
    if added:
        page.go_back()
        assert page.evaluate('location.search') == ''


@pytest.mark.parametrize('idle', [False, True])
def test_removed_location_cancels_pending_write(page, idle):
    serve_component(page, pn.pane.Markdown('Location'))
    page.evaluate("""idle => {
        const live = Bokeh.documents[0]
        const model = live.get_model_by_name('location').clone()
        const doc = new live.constructor()
        Object.defineProperty(doc, 'is_idle', {value: idle})
        model.attach_document(doc)
        const view = new model.default_view({model, parent: null})
        view.initialize()
        view.connect_signals()
        model.search = '?removed=1'
        view.remove()
        doc.idle.emit()
    }""", idle)
    assert page.evaluate('location.search') == ''
    page.evaluate("Bokeh.documents[0].get_model_by_name('location').search = '?live=1'")
    verify_document_location({'search': '?live=1'}, page)


def test_default_location_pathname_change_does_not_reload(page):
    def app():
        button = pn.widgets.Button(label='Navigate')
        button.on_click(lambda e: setattr(pn.state.location, 'pathname', '/other'))
        return button

    serve_component(page, app)

    page.evaluate("() => { window.__marker = true }")
    page.locator('.bk-btn').click()

    wait_until(lambda: page.evaluate("() => document.location.pathname") == '/other', page)
    assert page.evaluate("() => window.__marker") is True


def test_disabling_reload_does_not_reload_page(page):
    def app():
        pn.state.location.reload = True
        button = pn.widgets.Button(label='Disable')
        button.on_click(lambda e: setattr(pn.state.location, 'reload', False))
        return button

    serve_component(page, app)

    page.evaluate("() => { window.__marker = true }")
    page.locator('.bk-btn').click()

    time.sleep(1)
    assert page.evaluate("() => window.__marker") is True


def test_back_and_forward_update_synced_widget(page):
    widget = TextInput(label='Text')

    def app():
        pn.state.location.sync(widget, {'value': 'text_value'})
        return widget

    serve_component(page, app)
    page.evaluate("() => { window.__marker = true }")
    widget.value = 'first'
    wait_until(lambda: parse_query(page.evaluate('() => location.search')) == {'text_value': 'first'}, page)
    widget.value = 'second'
    wait_until(lambda: parse_query(page.evaluate('() => location.search')) == {'text_value': 'second'}, page)
    history_length = page.evaluate('() => history.length')

    page.go_back()
    wait_until(lambda: widget.value == 'first', page)
    expect(page.locator('input')).to_have_value('first')

    page.go_forward()
    wait_until(lambda: widget.value == 'second', page)
    expect(page.locator('input')).to_have_value('second')
    assert page.evaluate('() => history.length') == history_length
    assert page.evaluate('() => window.__marker') is True


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_sync_blank_query_back_forward_and_reload(page, server_implementation):
    def app():
        widget = TextInput(value='default')
        pn.state.location.sync(widget, {'value': 'term'})
        return widget

    serve_component(page, app)
    field = page.get_by_role('textbox')
    expect(field).to_have_value('default')
    field.fill('')
    field.press('Enter')
    verify_document_location({'search': '?term='}, page)
    field.fill('panel')
    field.press('Enter')
    verify_document_location({'search': '?term=panel'}, page)

    page.go_back()
    expect(field).to_have_value('')
    page.go_forward()
    expect(field).to_have_value('panel')
    page.go_back()
    expect(field).to_have_value('')
    page.reload()
    expect(field).to_have_value('')
    assert page.url.endswith('?term=')


def test_sync_replace_keeps_history_length(page):
    widget = TextInput(label='Text')

    def app():
        pn.state.location.sync(widget, {'value': 'theme'}, replace=True)
        return widget

    serve_component(page, app)
    history_length = page.evaluate('() => history.length')
    for value in ('dark', 'light'):
        widget.value = value
        wait_until(lambda: parse_query(page.evaluate('() => location.search')) == {'theme': value}, page)  # noqa: B023
    assert page.evaluate('() => history.length') == history_length


class _Route(param.Parameterized):

    project = param.String(default='alpha')

    view: param.Selector[str] = param.Selector(default='overview', objects=['overview', 'tasks', 'board'])

    item = param.Integer(default=None, allow_None=True)


@pytest.mark.parametrize(('query', 'project'), [
    ('?item=&view=&project=beta', 'beta'),
    ('?project=beta&view=missing', 'alpha'),
])
def test_sync_query_on_load(page, query, project):
    def app():
        state = _Route()
        pn.state.location.sync(state, ['project', 'view', 'item'])
        return TextInput.from_param(state.param.project)

    serve_component(page, app, suffix=f'/{query}')
    expect(page.get_by_role('textbox')).to_have_value(project)


def test_sync_query_does_not_reload_for_defaults(page):
    loads = []

    def app():
        location = pn.state.location
        loads.append(location)
        location.reload = True
        location.sync(_Route(item=1), ['item'])
        button = pn.widgets.Button(label='Check')
        button.on_click(lambda event: setattr(button, 'label', 'Done'))
        return button

    serve_component(page, app)
    page.get_by_role('button', name='Check').click()
    expect(page.get_by_role('button', name='Done')).to_be_visible()
    assert len(loads) == 1
    assert page.evaluate('location.search') == loads[0].search == ''


def test_sync_query_keeps_construction_changes(page):
    def app():
        state = _Route()
        pn.state.location.sync(state, ['project'])
        state.project = 'beta'
        return TextInput.from_param(state.param.project)

    serve_component(page, app, suffix='/?project=alpha&other=03')
    verify_document_location({'search': '?project=beta&other=03'}, page)
    expect(page.get_by_role('textbox')).to_have_value('beta')


@pytest.mark.parametrize('replace', [False, True])
def test_sync_mixed_path_query_batch_pushes_once(page, replace):
    def app():
        state = _Route(item=1)
        pn.state.location.sync_path(state, '/{project}')
        pn.state.location.sync(state, ['item'], replace=replace)
        button = pn.widgets.Button(label='Next')
        button.on_click(lambda event: state.param.update(project='beta', item=3))
        return pn.Column(button, TextInput.from_param(state.param.project))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app?item=1')
    loaded = page.evaluate('history.length')
    page.get_by_role('button', name='Next').click()
    verify_document_location({'pathname': '/app/beta', 'search': '?item=3'}, page)
    assert page.evaluate('history.length') == loaded + 1
    page.go_back()
    expect(page.get_by_role('textbox')).to_have_value('alpha')
    verify_document_location({'pathname': '/app', 'search': '?item=1'}, page)


def test_sync_replace_only_for_registered_parameters(page):
    def app():
        state = _Route()
        pn.state.location.sync(state, ['view'], replace=True)
        pn.state.location.sync(state, ['project'])
        return pn.Column(pn.widgets.Select.from_param(state.param.view), TextInput.from_param(state.param.project))

    serve_component(page, app, suffix='/?view=overview&project=alpha')
    expect(page.locator('select')).to_have_value('overview')
    loaded = page.evaluate('history.length')
    page.locator('select').select_option(label='tasks')
    verify_document_location({'search': '?view=tasks&project=alpha'}, page)
    assert page.evaluate('history.length') == loaded
    field = page.get_by_role('textbox')
    field.fill('beta')
    field.press('Enter')
    verify_document_location({'search': '?view=tasks&project=beta'}, page)
    assert page.evaluate('history.length') == loaded + 1
    page.go_back()
    expect(field).to_have_value('alpha')
    expect(page.locator('select')).to_have_value('tasks')


def _route_app(states):
    def app():
        state = _Route()
        states.append(state)
        pn.state.location.sync_path(state, '/{project}/{view}/{item}')
        return pn.pane.Markdown(pn.bind(lambda p, v, i: f'{p} {v} {i}', state.param.project, state.param.view, state.param.item))
    return app


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
@pytest.mark.parametrize('route', ['/app/{subpath:path}', '/{subpath:path}'])
def test_sync_path_navigates_with_back_and_forward(page, route, server_implementation):
    states = []
    root = route.split('{')[0].rstrip('/')
    serve_component(page, {route: _route_app(states)}, suffix=root or '/')
    state = states[0]
    expect(page.locator('.markdown')).to_have_text('alpha overview None')
    loaded = page.evaluate('() => history.length')

    state.view = 'tasks'
    wait_until(lambda: page.evaluate('() => location.pathname') == f'{root}/alpha/tasks', page)
    state.param.update(project='beta', item=3)
    wait_until(lambda: page.evaluate('() => location.pathname') == f'{root}/beta/tasks/3', page)
    expect(page.locator('.markdown')).to_have_text('beta tasks 3')
    assert page.evaluate('() => history.length') == loaded + 2

    page.go_back()
    expect(page.locator('.markdown')).to_have_text('alpha tasks None')
    page.go_back()
    expect(page.locator('.markdown')).to_have_text('alpha overview None')
    page.go_forward()
    page.go_forward()
    expect(page.locator('.markdown')).to_have_text('beta tasks 3')
    assert page.evaluate('() => history.length') == loaded + 2
    assert (state.project, state.view, state.item) == ('beta', 'tasks', 3)


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
@pytest.mark.parametrize('route', ['/app/{subpath:path}', '/{subpath:path}'])
def test_sync_path_restores_nested_path_on_load(page, route, server_implementation):
    states = []
    root = route.split('{')[0].rstrip('/')
    failed = []
    page.on('response', lambda r: failed.append(r.url) if r.status >= 400 else None)
    serve_component(page, {route: _route_app(states)}, suffix=f'{root}/beta/board/7')
    expect(page.locator('.markdown')).to_have_text('beta board 7')
    state = states[0]
    assert (state.project, state.view, state.item) == ('beta', 'board', 7)
    assert page.url.endswith(f'{root}/beta/board/7')

    state.view = 'tasks'
    wait_until(lambda: page.evaluate('() => location.pathname') == f'{root}/beta/tasks/7', page)
    page.reload()
    expect(page.locator('.markdown')).to_have_text('beta tasks 7')
    assert len(states) == 2 and states[1].view == 'tasks'
    assert failed == []


def test_sync_path_follows_values_the_app_changes_while_loading(page):
    states = []

    def app():
        state = _Route()
        states.append(state)
        pn.state.location.sync_path(state, '/{project}/{view}')
        if state.project == 'unknown':
            state.project = 'alpha'
        return pn.pane.Markdown(pn.bind(lambda p, v: f'{p} {v}', state.param.project, state.param.view))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/unknown/tasks')
    expect(page.locator('.markdown')).to_have_text('alpha tasks')
    wait_until(lambda: page.evaluate('() => location.pathname') == '/app/alpha/tasks', page)
    assert (states[0].project, states[0].view) == ('alpha', 'tasks')


@pytest.mark.parametrize(('search', 'item'), [('', 1), ('?item=3', 3)])
def test_sync_query_before_path_on_load(page, search, item):
    def app():
        state = _Route(item=5)
        location = pn.state.location
        state.param.watch(lambda event: setattr(state, 'item', 1), 'project')
        location.sync(state, ['item'])
        location.sync_path(state, '/{project}')
        return pn.pane.Markdown(pn.bind(lambda p, i: f'{p} {i}', state.param.project, state.param.item))

    serve_component(page, {'/app/{subpath:path}': app}, suffix=f'/app/beta{search}')
    expect(page.locator('.markdown')).to_have_text(f'beta {item}')
    verify_document_location({'pathname': '/app/beta', 'search': f'?item={item}'}, page)


def test_startup_redirect_keeps_unsynced_query(page):
    def app():
        state = _Route()
        location = pn.state.location

        def guard(event):
            if event.new == 'admin':
                location.navigate('/login', query='reason=auth', replace=True)

        state.param.watch(guard, 'project')
        location.sync_path(state, '/{project}')
        return TextInput.from_param(state.param.project)

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/admin')
    expect(page.get_by_role('textbox')).to_have_value('login')
    verify_document_location({'pathname': '/app/login', 'search': '?reason=auth'}, page)


def test_back_and_forward_restore_unchanged_query_after_path_reset(page):
    def app():
        state = _Route()
        location = pn.state.location
        state.param.watch(lambda event: setattr(state, 'item', 1), 'project')
        location.sync_path(state, '/{project}')
        location.sync(state, ['item'])
        button = pn.widgets.Button(label='Next')
        button.on_click(lambda event: location.navigate('/beta', query='item=3'))
        status = pn.bind(lambda p, i: f'{p} {i}', state.param.project, state.param.item)
        return pn.Column(button, pn.pane.Markdown(status))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/alpha?item=3')
    page.get_by_role('button', name='Next').click()
    expect(page.locator('.markdown')).to_have_text('beta 3')
    verify_document_location({'pathname': '/app/beta', 'search': '?item=3'}, page)
    page.go_back()
    expect(page.locator('.markdown')).to_have_text('alpha 3')
    verify_document_location({'pathname': '/app/alpha', 'search': '?item=3'}, page)
    page.go_forward()
    expect(page.locator('.markdown')).to_have_text('beta 3')
    verify_document_location({'pathname': '/app/beta', 'search': '?item=3'}, page)


@pytest.mark.parametrize('trigger', ['navigate', 'update_query', 'back'])
def test_location_shows_progress_during_synced_watcher(page, trigger):
    resume = Event()
    target = 'alpha' if trigger == 'back' else 'beta'

    def app():
        state = _Route()
        location = pn.state.location
        status = pn.pane.Markdown('Ready')
        button = pn.widgets.Button(label='Next')
        if trigger == 'navigate':
            location.sync_path(state, '/{project}')
            button.on_click(lambda event: location.navigate('/beta'))
        else:
            location.sync(state, ['project'])
            button.on_click(lambda event: location.update_query(project='beta'))

        def load(event):
            if event.new == target:
                status.object = f'Loading {target}'
                resume.wait(timeout=15)
            status.object = f'Loaded {event.new}'

        state.param.watch(load, 'project')
        return pn.Column(button, status)

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app?project=alpha')
    try:
        page.get_by_role('button', name='Next').click()
        if trigger == 'back':
            verify_document_location({'search': '?project=beta'}, page)
            page.go_back()
        expect(page.get_by_text(f'Loading {target}', exact=True)).to_be_visible()
    finally:
        resume.set()
    expect(page.locator('.markdown')).to_have_text(f'Loaded {target}')


def test_back_query_redirect_is_app_navigation(page):
    seen = []

    def app():
        state = _Route()
        location = pn.state.location
        location.sync_path(state, '/{project}')
        location.sync(state, ['item'])

        def guard(event):
            if event.new == 'admin' and location.navigating:
                location.navigate(query='item=9', replace=True)

        state.param.watch(guard, 'project')
        state.param.watch(lambda e: seen.append((e.new, location.navigating)), 'item')
        button = pn.widgets.Button(label='Next')
        button.on_click(lambda event: location.navigate('/public'))
        return button

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/admin?item=3')
    page.get_by_role('button', name='Next').click()
    verify_document_location({'pathname': '/app/public'}, page)
    page.go_back()
    verify_document_location({'pathname': '/app/admin', 'search': '?item=9'}, page)
    assert seen == [(9, False)]


def test_back_redirect_preserves_forward_entry(page):
    def app():
        state = _Route()
        location = pn.state.location

        def guard(event):
            if event.new == 'admin' and location.navigating:
                location.navigate('/login', replace=True)

        state.param.watch(guard, 'project')
        location.sync_path(state, '/{project}')
        button = pn.widgets.Button(label='Next')
        button.on_click(lambda event: location.navigate('/public'))
        return pn.Column(button, TextInput.from_param(state.param.project))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/admin')
    page.get_by_role('button', name='Next').click()
    verify_document_location({'pathname': '/app/public'}, page)
    page.go_back()
    expect(page.get_by_role('textbox')).to_have_value('login')
    verify_document_location({'pathname': '/app/login'}, page)
    page.go_forward()
    expect(page.get_by_role('textbox')).to_have_value('public')


@pytest.mark.parametrize('trigger', ['click', 'held', 'onload', 'queued', 'assignment'])
@pytest.mark.parametrize(('redirect', 'project', 'item'), [(False, 'admin', 1), (True, 'login', 3)])
def test_navigate_corrections_push_once(page, redirect, project, item, trigger):
    def app():
        state = _Route()
        location = pn.state.location

        def guard(event):
            if event.new == 'admin':
                state.item = 1
                if redirect:
                    location.navigate('/login', query='item=3', replace=True)

        async def queued(event):
            with patch('panel.io.document._is_write_locked', return_value=True):
                location.navigate('/admin')

        def navigate(event=None):
            if trigger == 'assignment':
                with pn.io.hold():
                    location.pathname = '/app/admin'
            elif trigger == 'held':
                with pn.io.hold():
                    location.navigate('/admin')
            else:
                location.navigate('/admin')

        state.param.watch(guard, 'project')
        location.sync_path(state, '/{project}')
        location.sync(state, ['item'])
        button = pn.widgets.Button(label='Admin')
        button.on_click(queued if trigger == 'queued' else navigate)
        if trigger == 'onload':
            pn.state.onload(navigate)
        return pn.Column(button, TextInput.from_param(state.param.project))

    page.add_init_script('window.initialHistoryLength = history.length')
    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app?item=5')
    loaded = page.evaluate('window.initialHistoryLength')
    if trigger != 'onload':
        page.get_by_role('button', name='Admin').click()
    verify_document_location({'pathname': f'/app/{project}', 'search': f'?item={item}'}, page)
    expect(page.get_by_role('textbox')).to_have_value(project)
    assert page.evaluate('history.length') == loaded + 1
    page.go_back()
    expect(page.get_by_role('textbox')).to_have_value('alpha')
    verify_document_location({'pathname': '/app', 'search': '?item=5'}, page)


def test_navigating_tells_back_from_app_changes_and_can_undo_it(page):
    states, seen = [], []

    def app():
        state = _Route()
        states.append(state)
        location = pn.state.location

        def guard(event):
            seen.append((event.new, location.navigating))
            if location.navigating and event.new == 'overview':
                # Keep the user on the page, e.g. after asking to discard changes
                location.navigate(f'/{state.project}/{event.old}')

        state.param.watch(guard, 'view')
        location.sync_path(state, '/{project}/{view}')
        return pn.pane.Markdown(pn.bind(lambda p, v: f'{p} {v}', state.param.project, state.param.view))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app')
    state = states[0]
    expect(page.locator('.markdown')).to_have_text('alpha overview')
    state.view = 'tasks'
    wait_until(lambda: page.evaluate('() => location.pathname') == '/app/alpha/tasks', page)
    page.go_back()
    wait_until(lambda: page.evaluate('() => location.pathname') == '/app/alpha/tasks', page)
    expect(page.locator('.markdown')).to_have_text('alpha tasks')
    assert seen[0] == ('tasks', False)
    assert seen[1] == ('overview', True)
    assert seen[-1] == ('tasks', False)


class _MissingRoute(_Route):

    missing = param.String(default=None)


def test_sync_path_on_error_shows_a_fallback_while_on_the_path(page):
    sessions = []

    def app():
        state = _MissingRoute()
        location = pn.state.location
        sessions.append((state, location))

        def not_found(values):
            state.missing = location.path

        location.sync_path(state, '/{project}/{view}', on_error=not_found)
        return pn.pane.Markdown(pn.bind(
            lambda p, v, m, pathname: f'missing {m}' if m == location.path else f'{p} {v}',
            state.param.project, state.param.view, state.param.missing, location.param.pathname
        ))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/beta/nope')
    expect(page.locator('.markdown')).to_have_text('missing /beta/nope')
    state, location = sessions[-1]
    assert (state.project, state.view) == ('alpha', 'overview')
    location.navigate('/beta/board')
    expect(page.locator('.markdown')).to_have_text('beta board')
    wait_until(lambda: page.evaluate('() => location.pathname') == '/app/beta/board', page)
    page.go_back()
    expect(page.locator('.markdown')).to_have_text('missing /beta/nope')
    page.go_forward()
    expect(page.locator('.markdown')).to_have_text('beta board')
    assert (state.project, state.view) == ('beta', 'board')


def test_location_restores_subpath_when_session_expires_before_connect(page):
    expired = Event()
    urls = []

    def app():
        pn.state.on_session_destroyed(lambda session_context: expired.set())
        location = pn.state.location
        urls.append((location.root, location.path, location.search))
        return pn.pane.Markdown(location.path)

    def delay_script(route):
        expired.wait(timeout=5)
        route.continue_()

    page.route('**/static/js/bokeh.min.js*', delay_script)
    serve_component(
        page, {'/app/{subpath:path}': app}, prefix='/prefix', suffix='/prefix/app/beta/board?item=3',
        check_unused_sessions_milliseconds=100, unused_session_lifetime_milliseconds=100,
    )
    assert urls == [('/prefix/app', '/beta/board', '?item=3')] * 2
    expect(page.locator('.markdown')).to_have_text('/beta/board')


def test_sync_path_under_a_server_prefix(page):
    states, locations = [], []

    def app():
        locations.append(pn.state.location)
        return _route_app(states)()

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/pfx/app/beta/board/7', prefix='/pfx')
    expect(page.locator('.markdown')).to_have_text('beta board 7')
    location = locations[0]
    assert (location.root, location.path) == ('/pfx/app', '/beta/board/7')
    assert location.url('/x', absolute=True).endswith('/pfx/app/x')
    location.navigate('/gamma/tasks')
    wait_until(lambda: page.evaluate('() => location.pathname') == '/pfx/app/gamma/tasks', page)
    expect(page.locator('.markdown')).to_have_text('gamma tasks None')
    page.reload()
    expect(page.locator('.markdown')).to_have_text('gamma tasks None')


@pytest.mark.parametrize('pathname', ['/nested/page', '/a/b/c/'])
def test_components_added_after_a_pathname_change_load_their_resources(page, pathname):
    import pandas as pd

    from panel.widgets import Tabulator

    def app():
        button = pn.widgets.Button(label='Navigate')
        col = pn.Column(pn.pane.Markdown('Loaded'), button)

        def navigate(event):
            pn.state.location.pathname = pathname
            # Component types the page has not loaded the scripts and
            # stylesheets of yet
            col.append(pn.Card(Tabulator(pd.DataFrame({'a': [1, 2]})), title='New'))

        button.on_click(navigate)
        return col

    failed = []
    page.on('response', lambda r: failed.append(r.url) if r.status >= 400 else None)
    serve_component(page, app)
    page.locator('.bk-btn').click()
    page.wait_for_url(f'**{pathname}')
    expect(page.locator('.tabulator-row')).to_have_count(2)
    page.wait_for_function(_STYLESHEETS_SETTLED, timeout=15000)
    assert failed == []


class RelativeImportMap(pn.custom.JSComponent):

    _esm = """
    import {value} from "relative-module"

    export function render({el}) {
      el.innerHTML = `<span class="relative-module">${value}</span>`
    }
    """

    @classmethod
    def _process_importmap(cls):
        rel_path = pn.state.rel_path or '.'
        return {'imports': {'relative-module': f'{rel_path}/assets/module.js'}}


class ScopedImportMap(RelativeImportMap):

    @classmethod
    def _process_importmap(cls):
        rel_path = pn.state.rel_path or '.'
        return {
            'imports': {'relative-module': f'{rel_path}/assets/scoped.js'},
            'scopes': {cls._scope(rel_path): {'inner-module': f'{rel_path}/assets/module.js'}}
        }

    @classmethod
    def _scope(cls, rel_path):
        return f'{rel_path}/assets/'


class BareScopeImportMap(ScopedImportMap):

    @classmethod
    def _scope(cls, rel_path):
        return 'assets/'


# A relative scope like 'assets/' resolves against the loaded page, so it
# only matches the modules under /assets/ when the page loaded at the top.
@pytest.mark.parametrize('loaded, target, component', [
    ('/admin/users', '/', RelativeImportMap),
    ('/admin/users', '/', ScopedImportMap),
    ('/', '/a/b/c', RelativeImportMap),
    ('/', '/a/b/c', ScopedImportMap),
    ('/', '/a/b/c', BareScopeImportMap),
], ids=[
    'deep-to-shallow-imports', 'deep-to-shallow-scopes', 'shallow-to-deep-imports',
    'shallow-to-deep-scopes', 'shallow-to-deep-bare-scope',
])
@pytest.mark.parametrize('prefix', ['', '/prefix'], ids=['root', 'prefix'])
def test_import_map_resolves_against_the_loaded_page_after_in_page_navigation(page, tmp_path, prefix, loaded, target, component):
    (tmp_path / 'module.js').write_text('export const value = "loaded"', encoding='utf-8')
    (tmp_path / 'scoped.js').write_text('export {value} from "inner-module"', encoding='utf-8')

    def app():
        layout = pn.Column()

        def navigate():
            pn.state.location.navigate(target)
            layout.append(component())

        pn.state.onload(navigate)
        return layout

    failed = []
    page.on('response', lambda r: r.status >= 400 and failed.append(r.url))

    serve_component(
        page, {'/app/{subpath:path}': app}, suffix=f'{prefix}/app{loaded.rstrip("/")}',
        prefix=prefix, static_dirs={'assets': str(tmp_path)}
    )

    expect(page.locator('.relative-module')).to_have_text('loaded')
    expected = f'{prefix}/app{target.rstrip("/")}'
    wait_until(lambda: page.evaluate('window.location.pathname').rstrip('/') == expected, page)
    assert [url for url in failed if 'favicon' not in url] == []


class _Resets(param.Parameterized):

    project = param.String(default='alpha')

    view: param.Selector[str] = param.Selector(default='overview', objects=['overview', 'settings'])

    page = param.Integer(default=1)

    @param.depends('project', watch=True)
    def _reset(self):
        self.view = 'overview'
        self.page = 1


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_sync_path_writes_back_values_a_watcher_corrects(page, server_implementation):
    states, locations = [], []

    def app():
        state = _Resets()
        states.append(state)
        locations.append(pn.state.location)
        pn.state.location.sync_path(state, '/{project}/{view}')
        pn.state.location.sync(state, ['page'])
        return pn.pane.Markdown(pn.bind(
            lambda p, v, n: f'{p} {v} {n}', state.param.project, state.param.view, state.param.page
        ))

    serve_component(page, {'/app/{subpath:path}': app}, suffix='/app/alpha/settings?page=5')
    expect(page.locator('.markdown')).to_have_text('alpha settings 5')
    state, location = states[0], locations[0]

    loaded = page.evaluate('() => history.length')
    location.navigate('/beta/settings')
    expect(page.locator('.markdown')).to_have_text('beta overview 1')
    wait_until(lambda: page.evaluate('() => location.pathname + location.search') == '/app/beta/overview?page=1', page)
    assert page.evaluate('() => history.length') == loaded + 1

    # The watcher resets the view of the page Back returns to, which
    # replaces its history entry
    page.go_back()
    expect(page.locator('.markdown')).to_have_text('alpha overview 5')
    wait_until(lambda: page.evaluate('() => location.pathname + location.search') == '/app/alpha/overview?page=5', page)
    assert (state.project, state.view, state.page) == ('alpha', 'overview', 5)
    assert page.evaluate('() => history.length') == loaded + 1


def test_sync_path_does_not_write_dot_segments(page):
    states = []
    serve_component(page, {'/app/{subpath:path}': _route_app(states)}, suffix='/app/beta/board')
    expect(page.locator('.markdown')).to_have_text('beta board None')
    state = states[0]
    state.project = '..'
    expect(page.locator('.markdown')).to_have_text('.. board None')
    state.view = 'tasks'
    expect(page.locator('.markdown')).to_have_text('.. tasks None')
    time.sleep(0.5)
    assert page.evaluate('() => location.pathname') == '/app/beta/board'
    state.project = 'gamma'
    wait_until(lambda: page.evaluate('() => location.pathname') == '/app/gamma/tasks', page)


class _FileRoute(param.Parameterized):

    path = param.String(default='')


@pytest.mark.filterwarnings("ignore:remove second argument of ws_handler:DeprecationWarning")
def test_sync_path_round_trips_leading_slash_on_root(page, server_implementation):
    states = []

    def app():
        state = _FileRoute()
        states.append(state)
        pn.state.location.sync_path(state, '/{path:path}')
        return pn.pane.Markdown(pn.bind(lambda p: f'path={p}', state.param.path))

    serve_component(page, {'/{subpath:path}': app}, suffix='/')
    origin = page.evaluate('() => location.origin')
    expect(page.locator('.markdown')).to_have_text('path=')

    states[0].path = '/home/user'
    wait_until(lambda: page.evaluate('() => location.pathname') == '/%2Fhome/user', page)
    assert page.evaluate('() => location.origin') == origin

    page.reload()
    expect(page.locator('.markdown')).to_have_text('path=/home/user')
    assert states[-1].path == '/home/user'

    states[-1].path = '/srv/data'
    wait_until(lambda: page.evaluate('() => location.pathname') == '/%2Fsrv/data', page)


@pytest.mark.parametrize(('value', 'encoded'), [('docs//', 'docs%2F%2F'), ('//', '%2F%2F')])
def test_sync_path_reload_preserves_boundary_slashes(page, value, encoded):
    def app():
        state = _FileRoute()
        location = pn.state.location
        location.sync_path(state, '/{path:path}')
        button = pn.widgets.Button(label='Open')
        button.on_click(lambda event: setattr(state, 'path', value))
        return pn.Column(button, TextInput.from_param(state.param.path), pn.pane.Markdown(location.root))

    serve_component(page, {'/app': app}, suffix='/app', subpaths=True)
    page.get_by_role('button', name='Open').click()
    verify_document_location({'pathname': f'/app/{encoded}'}, page)
    page.reload()
    expect(page.get_by_role('textbox')).to_have_value(value)
    expect(page.locator('.markdown')).to_have_text('/app')


@pytest.mark.parametrize('reload', [False, True])
def test_location_does_not_leave_the_origin(page, reload):
    page.route('http://evil.example/**', lambda route: route.fulfill(body='phished'))

    def app():
        pn.state.location.reload = reload
        cross = pn.widgets.Button(label='Cross')
        cross.on_click(lambda e: setattr(pn.state.location, 'pathname', '//evil.example/phish'))
        local = pn.widgets.Button(label='Local')
        local.on_click(lambda e: setattr(pn.state.location, 'pathname', '/other'))
        return pn.Row(cross, local)

    serve_component(page, app)
    origin = page.evaluate('() => location.origin')
    page.evaluate("() => { window.__marker = true }")

    page.locator('.bk-btn').first.click()
    time.sleep(1)
    assert page.evaluate('() => location.origin') == origin
    assert page.evaluate("() => window.__marker") is True

    if not reload:
        # A refused URL does not stop later changes from being written
        page.locator('.bk-btn').nth(1).click()
        wait_until(lambda: page.evaluate('() => location.pathname') == '/other', page)
        assert page.evaluate('() => location.origin') == origin
