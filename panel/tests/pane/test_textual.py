import asyncio
import os
import subprocess
import sys

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bokeh.document import Document

from panel.pane import Textual, panel
from panel.tests.util import async_wait_until
from panel.util import edit_readonly


def test_terminal_import_without_textual_or_pty():
    subprocess.run([sys.executable, '-c', """
import sys
sys.modules.update(pty=None, termios=None)
from panel.pane import Textual
from panel.widgets import Debugger, Terminal
assert not Textual.applies('hello')
Terminal('message')
Debugger()
assert 'textual' not in sys.modules
"""], check=True, timeout=30, env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)))


def test_textual_app_and_layout():
    app = pytest.importorskip('textual.app').App()
    assert isinstance(panel(app), Textual)
    assert Textual.applies(app)
    assert not Textual.applies(None)
    pane = Textual(app, height=250)
    assert pane._terminal.height == 250
    pane.height = 300
    assert pane._terminal.height == 300


def _mount(pane, doc):
    root = pane.get_root(doc)
    with edit_readonly(pane._terminal):
        pane._terminal.param.update(ncols=80, nrows=24)
    return root


async def test_hidden_app_waits_even_with_previous_dimensions(document):
    pane = Textual(visible=False)
    root = _mount(pane, document)
    try:
        pane.object = pytest.importorskip('textual.app').App()
        assert pane._running_app is None
        pane.visible = True
        await async_wait_until(lambda: pane.object.is_running)
    finally:
        pane._cleanup(root)
        await async_wait_until(lambda: pane._running_app is None)


async def test_concurrent_apps_restore_task_factory():
    App = pytest.importorskip('textual.app').App
    loop = asyncio.get_running_loop()
    factory = loop.get_task_factory()
    panes = [Textual(App()), Textual(App())]
    roots = [_mount(pane, Document()) for pane in panes]
    try:
        await async_wait_until(lambda: all(pane.object.is_running for pane in panes))
        assert loop.get_task_factory() is factory
    finally:
        loop.set_task_factory(factory)
        for pane, root in zip(panes, roots):
            pane.object.exit()
            pane._cleanup(root)
        await async_wait_until(lambda: all(pane._running_app is None for pane in panes))


@pytest.mark.parametrize('served', [False, True])
async def test_textual_cleanup(document, served):
    app = pytest.importorskip('textual.app').App()
    pane = Textual(app)
    if served:
        document._session_context = Mock(return_value=SimpleNamespace(document=document, server_context=None))
    root = _mount(pane, document)
    try:
        await async_wait_until(lambda: app.is_running)
        pane._cleanup(root)
        if served:
            assert app.is_running
            for callback in document.session_destroyed_callbacks.copy():
                callback(document.session_context)
        await async_wait_until(lambda: pane._running_app is None, timeout=3000)
        assert not app.is_running
        assert app._driver._input_watcher is app._driver._size_watcher is None
    finally:
        if app.is_running:
            app.exit()
            await async_wait_until(lambda: pane._running_app is None)


async def test_exited_app_stays_stopped_on_resize_and_remount(document):
    App = pytest.importorskip('textual.app').App
    app = App()
    pane = Textual(app)
    root = _mount(pane, document)
    await async_wait_until(lambda: app.is_running)
    app.exit()
    await async_wait_until(lambda: pane._running_app is None)
    with edit_readonly(pane._terminal):
        pane._terminal.ncols += 1
    assert pane._running_app is None
    pane._cleanup(root)
    root = pane.get_root(document)
    assert pane._running_app is None
    pane.object = App()
    await async_wait_until(lambda: pane.object.is_running)
    pane._cleanup(root)
    await async_wait_until(lambda: pane._running_app is None)


async def test_driver_input_from_worker_thread():
    app = pytest.importorskip('textual.app').App()
    from panel.pane._textual import PanelDriver

    app.__panel__ = pane = Textual(app)
    driver = PanelDriver(app)
    driver.send_message = Mock()
    keys = []
    driver.process_message = lambda message: keys.append(message.key)
    loop = asyncio.get_running_loop()
    debug = loop.get_debug()
    driver.start_application_mode()
    try:
        loop.set_debug(True)
        for key in ('x', '\x1b'):
            await asyncio.to_thread(pane._terminal._handle_msg, {'key': key})
        await async_wait_until(lambda: keys == ['x', 'escape'])
        await asyncio.to_thread(driver.disable_input)
        await async_wait_until(lambda: driver._tick is None)
    finally:
        loop.set_debug(debug)
        driver.stop_application_mode()


async def test_driver_escape_with_early_timer(monkeypatch):
    app = pytest.importorskip('textual.app').App()
    from panel.pane._textual import PanelDriver

    app.__panel__ = pane = Textual(app)
    driver = PanelDriver(app)
    driver.send_message = Mock()
    keys = []
    driver.process_message = lambda message: keys.append(message.key)
    loop = asyncio.get_running_loop()
    call_later = loop.call_later
    driver.start_application_mode()
    try:
        with monkeypatch.context() as m:
            m.setattr(loop, 'call_later', lambda delay, *args, **kwargs: call_later(delay - 0.016, *args, **kwargs))
            pane._terminal._handle_msg({'key': '\x1b'})
        await async_wait_until(lambda: keys == ['escape'])
    finally:
        driver.stop_application_mode()


async def test_driver_escape_and_disable_during_keypress():
    app = pytest.importorskip('textual.app').App()
    from panel.pane._textual import PanelDriver

    app.__panel__ = pane = Textual(app)
    driver = PanelDriver(app)
    driver.send_message = Mock()
    driver.start_application_mode()
    keys = []

    def on_key(message):
        keys.append(message.key)
        if message.key == 'q':
            driver.disable_input()

    driver.process_message = on_key
    try:
        pane._terminal._handle_msg({'key': '\x1b'})
        await async_wait_until(lambda: keys == ['escape'])
        pane._terminal._handle_msg({'key': 'q'})
        pane._terminal._handle_msg({'key': 'a'})
        assert keys == ['escape', 'q']
        assert driver._tick is None
    finally:
        driver.stop_application_mode()
