import asyncio
import threading

import pytest

pytest.importorskip("playwright")

from contextlib import contextmanager

from bokeh.document import Document
from bokeh.models import Div
from playwright.sync_api import expect

from panel.io import document as pdoc
from panel.io.document import (
    _WRITE_BLOCK, _WRITE_EVENTS, hold, immediate_dispatch, unlocked,
)
from panel.io.state import state
from panel.layout import Column
from panel.models.comm_manager import CommManager
from panel.pane import Markdown
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

pytestmark = pytest.mark.ui


@contextmanager
def record_dispatch():
    """
    Records whether events were written straight to the sockets or
    queued to be written on a later iteration of the event loop.
    """
    calls: dict[str, list] = {'write': [], 'schedule': []}
    write, schedule = pdoc.write_events, pdoc.schedule_write_events

    def _write(doc, connections, events, run=True):
        calls['write'].append(list(events))
        return write(doc, connections, events, run=run)

    def _schedule(doc, connections, events):
        calls['schedule'].append(list(events))
        return schedule(doc, connections, events)

    pdoc.write_events, pdoc.schedule_write_events = _write, _schedule
    try:
        yield calls
    finally:
        pdoc.write_events, pdoc.schedule_write_events = write, schedule


def run_on_loop(callback):
    """
    Schedules a coroutine to be run once on the server event loop thread
    after the application has loaded.
    """
    def schedule():
        state.add_periodic_callback(callback, period=50, count=1)
    state.onload(schedule)


def test_notebook_patch_before_root_view_mounts(page):
    serve_component(page, Markdown('Ready'))
    doc = Document()
    root = Div(text='Initial')
    doc.add_root(root)
    doc.add_root(CommManager(plot_id=root.id, comm_id=None, client_comm_id=None))
    text = page.evaluate("""json => {
      const {Document} = Bokeh.require('document')
      const doc = Document.from_json(json)
      const [root, manager] = doc.roots()
      manager.ns = {plot_index: {}}
      const change = {kind: 'ModelChanged', model: root.ref(), attr: 'text', new: 'Updated'}
      for (const data of [{msgid: '1', msgtype: 'PATCH-DOC'}, {}, {events: [change]}]) {
        manager.msg_handler({metadata: {}, content: {data: JSON.stringify(data)}})
      }
      return root.text
    }""", doc.to_json(deferred=False))
    assert text == 'Updated'


def test_unlocked_writes_events_immediately_on_loop_thread(page):
    """
    On the event loop thread with an idle socket the events must be
    written directly rather than queued for a later write.
    """
    md = Markdown('0')
    info = {}

    def app():
        doc = state.curdoc

        async def update():
            with record_dispatch() as calls:
                with unlocked():
                    md.object = '1'
            info['write'] = len(calls['write'])
            info['schedule'] = len(calls['schedule'])
            info['queued'] = doc in _WRITE_EVENTS or doc in _WRITE_BLOCK
            info['held'] = list(doc.callbacks._held_events)

        run_on_loop(update)
        return Column(md)

    serve_component(page, app)

    expect(page.locator('.markdown')).to_have_text('1')

    wait_until(lambda: 'write' in info, page)
    assert info['write'] == 1
    assert info['schedule'] == 0
    # Nothing was left queued behind a write block
    assert not info['queued']
    # All the events were dispatched, none handed back to Bokeh
    assert info['held'] == []


def test_immediate_dispatch_reaches_client_while_document_held(page):
    """
    ``immediate_dispatch`` must push its events to the client straight
    away even though the enclosing hold has not been released yet, and
    must leave the events that hold collected queued.
    """
    proceed = threading.Event()
    first, second = Markdown('A0'), Markdown('B0')
    info = {}

    def app():
        doc = state.curdoc

        async def update():
            with hold(doc):
                first.object = 'A1'
                info['held_before'] = len(doc.callbacks._held_events)
                with record_dispatch() as calls:
                    with immediate_dispatch(doc):
                        second.object = 'B1'
                info['write'] = len(calls['write'])
                info['schedule'] = len(calls['schedule'])
                info['queued'] = doc in _WRITE_EVENTS or doc in _WRITE_BLOCK
                info['held_after'] = len(doc.callbacks._held_events)
                # Hold the document open so the test can observe that the
                # immediately dispatched event arrived on its own.
                for _ in range(200):
                    if proceed.is_set():
                        break
                    await asyncio.sleep(0.05)

        run_on_loop(update)
        return Column(first, second)

    serve_component(page, app)

    try:
        # Dispatched immediately, i.e. before the hold was released
        expect(page.locator('.markdown').nth(1)).to_have_text('B1')
        # Collected by the hold, so not on the client yet
        expect(page.locator('.markdown').nth(0)).to_have_text('A0')
    finally:
        proceed.set()

    # Releasing the hold dispatches the events it collected
    expect(page.locator('.markdown').nth(0)).to_have_text('A1')

    assert info['held_before'] >= 1
    assert info['write'] == 1
    assert info['schedule'] == 0
    assert not info['queued']
    # The events the hold collected were restored, not dispatched
    assert info['held_after'] == info['held_before']


def test_sync_callback_updates_are_sent_before_it_returns(page):
    """
    Bokeh runs a synchronous event callback on a worker thread and only
    writes its own pending patches once it returns, so updates made
    while it is still running must be written by Panel directly.
    """
    button = Button(label='Click')
    md = Markdown('Idle')
    release = threading.Event()

    def cb(event):
        md.object = 'Running'
        # Outlasts the expectation below, so 'Running' can only be seen
        # if it was sent while the callback is still running.
        release.wait(timeout=30)
        md.object = 'Done'

    button.on_click(cb)

    serve_component(page, Column(button, md))

    page.locator('.bk-btn').click()

    try:
        expect(page.locator('.markdown')).to_have_text('Running', timeout=10000)
    finally:
        release.set()
    expect(page.locator('.markdown')).to_have_text('Done')


def test_threaded_periodic_updates_reach_client_without_loss(page, threads):
    """
    A periodic callback running on the thread pool updates a different
    widget on every tick. The updates are applied by locked callbacks
    the pool thread does not own, which must neither drop nor merge
    them, so every widget ends up showing its own value.
    """
    n = 20
    panes = [Markdown('pending', css_classes=[f'target-{i}']) for i in range(n)]
    ticks = {'i': 0}

    def cb():
        i = ticks['i']
        ticks['i'] += 1
        panes[i].object = f'value {i}'

    def app():
        state.onload(lambda: state.add_periodic_callback(cb, period=1, count=n))
        return Column(*panes)

    serve_component(page, app)

    for i in range(n):
        expect(page.locator(f'.target-{i}')).to_have_text(f'value {i}')
    wait_until(lambda: ticks['i'] == n, page)
