from __future__ import annotations

import logging

import pytest

from bokeh.resources import INLINE

import panel as pn

from panel.tests.util import serve_component, wait_until
from panel.widgets import Debugger

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui


def test_debugger_no_console_error(page):
    widget = Debugger()

    msgs, _ = serve_component(page, widget)

    expect(page.locator('.debugger-card')).to_be_visible()

    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []


@pytest.mark.parametrize('material', [False, True])
def test_debugger_clear_and_download(page, material, request, panel_ui):
    logger = logging.getLogger('test.download')
    widget = Debugger(name='Session', logger_names=[logger.name], formatter_args={'fmt': '%(message)s'}, width=580, height=320)
    request.addfinalizer(widget._detach_handler)
    frames = []
    page.on('websocket', lambda ws: ws.on('framesent', lambda frame: frames.append(frame)))
    button = pn.widgets.Button(label='Log', on_click=lambda _: logger.error('An error'))
    if material:
        with pn.config.set(theme='dark', design=panel_ui.MaterialUIDesign):
            serve_component(page, panel_ui.Column(button, widget))
    else:
        serve_component(page, pn.Column(button, widget))
    page.get_by_role('button', name='Log').click()
    wait_until(lambda: widget._number_of_errors == 1, page)
    expect(page.locator('.debugger-card-title h3')).to_have_css('color', 'rgb(255, 255, 255)')
    page.locator('.debugger-card-header').click()
    expect(page.locator('.xterm-rows')).to_contain_text('An error')
    with page.expect_download(timeout=5000) as pending:
        page.get_by_role('button', name='Save logs').click()
    assert pending.value.suggested_filename == 'Session.txt'
    assert pending.value.path().read_text() == 'An error  \n'
    page.get_by_role('button', name='Acknowledge logs and clear').click()
    wait_until(lambda: not widget.terminal.output and not widget.title, page)
    expect(page.locator('.xterm-rows')).not_to_contain_text('An error')
    assert not any('terminal_output' in frame for frame in frames if isinstance(frame, str))


def test_download_after_servable_before_browser_connects(page, request):
    logger = logging.getLogger('test.startup')
    widget = Debugger(logger_names=[logger.name], formatter_args={'fmt': '%(message)s'})
    request.addfinalizer(widget._detach_handler)

    def app():
        widget.servable()
        logger.error('during startup')

    serve_component(page, app)
    page.locator('.debugger-card-header').click()
    expect(page.locator('.xterm-rows')).to_contain_text('during startup')
    with page.expect_download(timeout=5000) as pending:
        page.get_by_role('button', name='Save logs').click()
    assert pending.value.path().read_text() == 'during startup  \n'


def test_download_before_first_render(page, tmp_path):
    logger = logging.getLogger('test.offline')
    widget = Debugger(name='Offline', logger_names=[logger.name], formatter_args={'fmt': '%(message)s'})
    filename = tmp_path / 'debugger.html'
    try:
        logger.error('before render')
        widget.save(str(filename), resources=INLINE)
    finally:
        widget._detach_handler()
    page.goto(filename.as_uri())
    page.locator('.debugger-card-header').click()
    with page.expect_download(timeout=5000) as pending:
        page.get_by_role('button', name='Save logs').click()
    assert pending.value.path().read_text() == 'before render  \n'
    expect(page.locator('.xterm-rows')).to_contain_text('before render')
    page.get_by_role('button', name='Acknowledge logs and clear').click()
    expect(page.locator('.xterm-rows')).not_to_contain_text('before render')
    with page.expect_download(timeout=5000) as pending:
        page.get_by_role('button', name='Save logs').click()
    assert pending.value.path().read_text() == ''
