import json

import pytest

pytestmark = pytest.mark.ui

from panel.config import config
from panel.io.state import state
from panel.pane import Markdown
from panel.tests.util import serve_component, wait_until


@pytest.mark.parametrize('threaded', [False, True])
def test_browser_sync(page, threaded, request):
    if threaded:
        request.getfixturevalue('threads')
    patches = []
    updates = []
    loaded = {}

    def record_patch(frame):
        if not isinstance(frame, str):
            return
        try:
            message = json.loads(frame)
        except json.JSONDecodeError:
            return
        if isinstance(message, dict) and 'events' in message:
            patches.append({e['model']['id'] for e in message['events'] if e['kind'] == 'ModelChanged'})

    page.on('websocket', lambda ws: ws.on('framesent', record_patch))

    def app():
        with config.set(browser_info=True):
            browser = state.browser_info
            browser.param.watch_values(lambda **values: updates.append(values), list(browser.param))
            state.onload(lambda: loaded.update(browser.param.values(), hash=state.location.hash))
            Markdown('# Test').servable()

    serve_component(page, app, suffix='/#section')
    wait_until(lambda: bool(loaded and updates), page)

    for name in ('browser_info', 'location'):
        model_id = page.evaluate('name => Bokeh.documents[0].get_model_by_name(name).id', name)
        assert sum(model_id in patch for patch in patches) == 1, name

    assert loaded['hash'] == '#section'
    assert len(updates) == 1
    info = updates[0]
    assert {name: loaded[name] for name in info} == info
    assert isinstance(info['webgl'], bool)

    assert info['dark_mode'] == page.evaluate("() => window.matchMedia('(prefers-color-scheme: dark)').matches")
    assert info['device_pixel_ratio'] == page.evaluate('() => window.devicePixelRatio')
    assert info['language'] == page.evaluate('() => navigator.language')
    assert info['webdriver'] == page.evaluate('() => navigator.webdriver')
    assert info['timezone'] == page.evaluate('() => Intl.DateTimeFormat().resolvedOptions().timeZone')
    assert info['timezone_offset'] == page.evaluate('() => new Date().getTimezoneOffset()')

    page.emulate_media(color_scheme='light' if info['dark_mode'] else 'dark')
    wait_until(lambda: len(updates) == 2, page)
    assert updates[1] == {'dark_mode': not info['dark_mode']}
