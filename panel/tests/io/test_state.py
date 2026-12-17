import sys
import threading
import time
import uuid
import weakref

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import param
import pytest

from bokeh.document import Document
from bokeh.events import DocumentReady

from panel.config import config
from panel.io.application import build_applications
from panel.io.callbacks import PeriodicCallback
from panel.io.document import MockSessionContext
from panel.io.state import _state, set_curdoc, state
from panel.pane import Markdown
from panel.tests.util import serve_and_request, wait_until
from panel.widgets import TextInput


def test_as_cached_keeps_lock_for_concurrent_waiter(monkeypatch):
    """A new caller must share the waiter's lock after the first caller exits."""
    lock = threading.Lock()
    waiting = threading.Event()
    resume = threading.Event()
    computing = threading.Event()
    contended = threading.Event()
    calls = []

    class KeyLock:
        locked = lock.locked

        def __enter__(self):
            if computing.is_set():
                contended.set()
            elif lock.locked():
                waiting.set()
                assert resume.wait(5)
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    monkeypatch.setitem(state._cache_locks, ('key', (), ()), KeyLock())

    def compute():
        calls.append(1)
        if computing.is_set():
            contended.set()
        computing.set()
        assert contended.wait(5)
        return 42

    with ThreadPoolExecutor(max_workers=1) as pool:
        def prime():
            waiter = pool.submit(state.as_cached, 'key', compute)
            assert waiting.wait(5)
            return waiter

        waiter = state.as_cached('key', prime)
        state.cache.clear()
        resume.set()
        assert computing.wait(5)
        assert state.as_cached('key', compute) == waiter.result() == 42

    assert len(calls) == 1
    assert len(state._cache_locks) == 1


def test_as_cached_key_only():
    def test_fn(i=[0]):
        i[0] += 1
        return i[0]

    assert state.as_cached('test', test_fn) == 1
    assert state.as_cached('test', test_fn) == 1

def test_as_cached_key_and_kwarg():
    def test_fn(a, i=[0]):
        i[0] += 1
        return i[0]

    assert state.as_cached('test', test_fn, a=1) == 1
    assert state.as_cached('test', test_fn, a=1) == 1
    assert state.as_cached('test', test_fn, a=2) == 2
    assert state.as_cached('test', test_fn, a=1) == 1
    assert state.as_cached('test', test_fn, a=2) == 2

def test_as_cached_positional_args():
    calls = []

    def load(path):
        calls.append(path)
        return path

    assert state.as_cached('data', load, 'my_file.csv') == 'my_file.csv'
    assert state.as_cached('data', load, 'my_file.csv') == 'my_file.csv'
    assert state.as_cached('data', load, 'other.csv') == 'other.csv'
    assert calls == ['my_file.csv', 'other.csv']

def test_as_cached_positional_args_and_ttl():
    calls = []

    def fn(val):
        calls.append(val)
        return val, len(calls)

    assert state.as_cached('data', fn, 'a', ttl=0.1) == ('a', 1)
    assert state.as_cached('data', fn, 'a', ttl=0.1) == ('a', 1)
    time.sleep(0.11)
    assert state.as_cached('data', fn, 'a', ttl=0.1) == ('a', 2)
    assert calls == ['a', 'a']

def test_as_cached_mixed_positional_and_keyword_args():
    calls = []

    def fn(a, b=0):
        calls.append((a, b))
        return a, b, len(calls)

    assert state.as_cached('data', fn, 'a', b=1) == ('a', 1, 1)
    assert state.as_cached('data', fn, 'a', b=1) == ('a', 1, 1)
    assert state.as_cached('data', fn, 'a', b=2) == ('a', 2, 2)
    assert state.as_cached('data', fn, 'a', b=1) == ('a', 1, 1)
    assert state.as_cached('data', fn, a='a', b=1) == ('a', 1, 3)
    assert state.as_cached('data', fn, ('a', 1)) == (('a', 1), 0, 4)
    assert state.as_cached('data', fn, a=1) == (1, 0, 5)
    assert len(state.cache) == 5

def test_as_cached_positional_args_errors():
    calls = []

    def fn_list(items):
        calls.append(items)
        return items

    with pytest.raises(TypeError):
        state.as_cached('data', fn_list, [1, 2])
    assert calls == []
    assert state.cache == {}

    def fn_no_args():
        calls.append('called')
        return 'ok'

    with pytest.raises(TypeError):
        state.as_cached('data', fn_no_args, 1)
    assert calls == []
    assert state.cache == {}

def test_as_cached_thread_locks():
    def test_fn(i=[0]):
        i[0] += 1
        time.sleep(0.1)
        return i[0]

    results = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        for _ in range(4):
            future = executor.submit(state.as_cached, 'test', test_fn)
            results.append(future)
    assert [r.result() for r in results] == [1, 1, 1, 1]
    assert len(state._cache_locks) == 1

def test_as_cached_ttl():
    def test_fn(i=[0]):
        i[0] += 1
        return i[0]

    assert state.as_cached('test', test_fn, ttl=0.1) == 1
    time.sleep(0.11)
    assert state.as_cached('test', test_fn, ttl=0.1) == 2

def test_busy_events_from_concurrent_threads_are_not_lost():
    """
    Adding and removing busy events is a read-modify-write of the counter,
    so concurrent threads could resurrect a removed event, leaving
    state.busy stuck until the event expires, or race on edit_readonly.
    """
    switch_interval = sys.getswitchinterval()
    # Forces frequent thread switches inside the read-modify-write window
    sys.setswitchinterval(1e-6)

    def toggle(n):
        for _ in range(n):
            event_id = uuid.uuid4().hex
            state._add_busy_event(event_id)
            state._remove_busy_event(event_id)

    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            for future in [executor.submit(toggle, 200) for _ in range(8)]:
                future.result()
    finally:
        sys.setswitchinterval(switch_interval)

    assert state._busy_counter == {}
    assert state.busy is False


def test_busy_cleanup_not_scheduled_without_running_loop():
    state._add_busy_event('no-loop')
    state._remove_busy_event('no-loop')

    assert _state._busy_cleanup_scheduled is None


async def test_busy_cleanup_scheduled_with_running_loop():
    state._add_busy_event('loop')
    state._remove_busy_event('loop')

    cleanup = _state._busy_cleanup_scheduled
    assert cleanup is not None
    assert cleanup._cb is not None


async def test_reset_stops_busy_cleanup_and_allows_rescheduling():
    state._add_busy_event('before-reset')
    cleanup = _state._busy_cleanup_scheduled

    state.reset()

    assert not cleanup.running
    assert cleanup._cb is None
    assert _state._busy_cleanup_scheduled is None

    state._add_busy_event('after-reset')
    state._remove_busy_event('after-reset')

    assert _state._busy_cleanup_scheduled not in (None, cleanup)


def test_reset_clears_session_info():
    state.session_info['total'] = 3
    state.session_info['live'] = 1
    state.session_info['sessions']['abc'] = {}

    state.reset()

    assert state.session_info == {'total': 0, 'live': 0, 'sessions': {}}


def test_session_info_watchers_see_old_and_new(document):
    class SessionContext:
        id = 'abc'
        _document = document

    document._session_context = lambda: SessionContext()
    state.session_info['sessions']['abc'] = {
        'launched': 0.0, 'started': None, 'rendered': None, 'ended': None,
        'user_agent': None,
    }
    events = []
    watcher = state.param.watch(events.append, 'session_info')
    try:
        with set_curdoc(document):
            state._init_session(None)
        state._destroy_session(SessionContext())
    finally:
        state.param.unwatch(watcher)

    rendered, ended = events
    assert rendered.old is not rendered.new
    assert rendered.old['live'] == 0
    assert rendered.new['live'] == 1
    assert rendered.old['sessions']['abc']['rendered'] is None
    assert rendered.new['sessions']['abc']['rendered'] is not None
    assert ended.old['live'] == 1
    assert ended.new['live'] == 0
    assert ended.old['sessions']['abc']['ended'] is None
    assert ended.new['sessions']['abc']['ended'] is not None


async def test_periodic_callback_failed_thread_submit_does_not_leak_busy_event():
    class _ShutdownPool:
        def submit(self, *args, **kwargs):
            raise RuntimeError('cannot schedule new futures after shutdown')

    cb = PeriodicCallback(callback=lambda: None, period=1000)
    thread_pool = state._thread_pool
    state._thread_pool = _ShutdownPool()
    try:
        with pytest.raises(RuntimeError):
            await cb._periodic_callback()
    finally:
        state._thread_pool = thread_pool

    assert state._busy_counter == {}
    assert state.busy is False


def test_destroy_session_cleans_up_stylesheets(document, comm):
    TextInput().get_root(document, comm)

    assert document in state._stylesheets

    session_context = param.Parameterized()
    session_context.id = 'test'
    session_context._document = document
    state._destroy_session(session_context)

    assert document not in state._stylesheets


@pytest.mark.parametrize('period', ['90', '1h30', 'abc', '0s'])
def test_schedule_task_rejects_invalid_period(period):
    with pytest.raises(ValueError):
        state.schedule_task('invalid_period', lambda: None, period=period)
    assert not any(key.endswith('_invalid_period') for key in state._scheduled)


def test_served_in_converted_pyodide_app(document, monkeypatch):
    from panel.io.document import MockSessionContext

    assert not state.served
    monkeypatch.setitem(sys.modules, '_pyodide', object())
    assert not state.served
    document._session_context = lambda: MockSessionContext(document=document)
    with set_curdoc(document):
        assert state.served


class _SlowSession(dict):
    """Widens the window between reading and assigning session_info."""

    def __getitem__(self, key):
        time.sleep(0.05)
        return super().__getitem__(key)


def _run_concurrently(fn, args):
    barrier = threading.Barrier(len(args))

    def run(arg):
        barrier.wait()
        fn(arg)

    with ThreadPoolExecutor(max_workers=len(args)) as executor:
        for future in [executor.submit(run, arg) for arg in args]:
            future.result()


def test_session_info_concurrent_session_creation_is_not_lost():
    from panel.config import config
    from panel.io.server import _initialize_session_info

    class SessionContext:
        def __init__(self, id):
            self.id = id

        @property
        def request(self):
            time.sleep(0.05)

    contexts = [SessionContext(f'session-{i}') for i in range(8)]

    with config.set(session_history=-1):
        _run_concurrently(_initialize_session_info, contexts)

    assert state.session_info['total'] == len(contexts)
    assert set(state.session_info['sessions']) == {ctx.id for ctx in contexts}


def test_session_info_concurrent_session_destruction_is_not_lost():
    class SessionContext:
        _document = None

        def __init__(self, id):
            self.id = id

    contexts = [SessionContext(f'session-{i}') for i in range(8)]
    state.session_info = {
        'total': len(contexts),
        'live': len(contexts),
        'sessions': {
            ctx.id: _SlowSession(
                launched=0.0, started=None, rendered=1.0, ended=None, user_agent=None
            ) for ctx in contexts
        },
    }

    _run_concurrently(state._destroy_session, contexts)

    assert state.session_info['live'] == 0
    assert all(s['ended'] is not None for s in state.session_info['sessions'].values())


@pytest.mark.xdist_group(name="server")
def test_block_expiration_from_thread_blocks_current_session_only():
    docs = []

    def app():
        docs.append(state.curdoc)
        return Markdown('a')

    serve_and_request(app, n=2)
    wait_until(lambda: len(docs) == 2)
    sessions = [doc.session_context.session for doc in docs]

    def in_thread(fn):
        def run():
            with set_curdoc(docs[0]):
                fn()
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(5)

    in_thread(state.block_expiration)
    wait_until(lambda: sessions[0]._expiration_blocked_count == 1)
    assert sessions[1]._expiration_blocked_count == 0

    in_thread(state.unblock_expiration)
    wait_until(lambda: sessions[0]._expiration_blocked_count == 0)


def test_refresh_token_from_user_overrides(monkeypatch):
    monkeypatch.setattr(_state, 'user', property(lambda self: 'alice'))
    monkeypatch.setitem(state._oauth_user_overrides, 'alice', {'refresh_token': 'refresh'})

    assert state.refresh_token == 'refresh'


def test_kill_all_servers_while_server_registers(monkeypatch):
    monkeypatch.setattr(_state, '_servers', {})
    monkeypatch.setattr(_state, '_threads', {})
    late_thread = Mock()

    class Server:
        def stop(self):
            def register():
                state._threads['late'] = late_thread
                state._servers['late'] = (Server(), None, [])

            thread = threading.Thread(target=register)
            thread.start()
            thread.join(5)

    state._servers['first'] = (Server(), None, [])
    state.kill_all_servers()

    assert list(state._servers) == ['late']
    assert list(state._threads) == ['late']
    state.kill_all_servers()
    late_thread.stop.assert_called_once_with()


def _session_doc():
    doc = Document()
    doc._session_context = lambda: MockSessionContext(doc)
    return doc


def test_function_app_schedules_onload_once(monkeypatch):
    scheduled = []

    def schedule(self, doc, event):
        scheduled.append(doc)

    monkeypatch.setattr(_state, '_schedule_on_load', schedule)
    app = build_applications(lambda: Markdown('a'))['/']
    doc = app.create_document()
    doc.callbacks.trigger_event(DocumentReady())

    assert scheduled == [doc]


def test_onload_sees_pending_browser_info():
    doc = _session_doc()
    calls = []
    with set_curdoc(doc), config.set(browser_info=True):
        browser = state.browser_info
        model = browser.get_root(doc)
        doc.add_root(model)
        state.onload(lambda: calls.append((browser.language, browser.webgl)))

        model.update(language='en', webgl=False)
        state._on_load(doc)

    assert calls == [('en', False)]


def test_onload_sees_pending_location_hash():
    doc = _session_doc()
    hashes = []
    with set_curdoc(doc):
        model = state.location.get_root(doc)
        doc.add_root(model)
        state.onload(lambda: hashes.append(state.location.hash))

        model.hash = '#section'
        state._on_load(doc)

    assert hashes == ['#section']


@pytest.mark.parametrize('with_handler', [False, True])
def test_onload_runs_after_startup_watcher_errors(with_handler):
    doc = _session_doc()
    errors = []
    calls = []

    def fail(event):
        raise ValueError(event.name)

    handler = errors.append if with_handler else None
    with set_curdoc(doc), config.set(browser_info=True, exception_handler=handler):
        browser = state.browser_info.get_root(doc)
        location = state.location.get_root(doc)
        doc.add_root(browser)
        doc.add_root(location)
        state.browser_info.param.watch(fail, 'language')
        state.location.param.watch(fail, 'hash')
        state.onload(lambda: calls.append((state.browser_info.language, state.location.hash)))

        browser.language = 'en'
        location.hash = '#section'
        state._on_load(doc)
        assert state.loaded

    assert calls == [('en', '#section')]
    assert sorted(map(str, errors)) == (['hash', 'language'] if with_handler else [])


async def test_onload_waits_for_in_flight_browser_info(threads, monkeypatch):
    """The debounce worker may have popped the changes but not updated Param yet."""
    doc = _session_doc()
    processing = threading.Event()
    resume = threading.Event()
    languages = []
    with set_curdoc(doc), config.set(browser_info=True):
        browser = state.browser_info
        model = browser.get_root(doc)
        doc.add_root(model)
        process = browser._process_events

        def pause(events):
            processing.set()
            assert resume.wait(5)
            process(events)

        monkeypatch.setattr(browser, '_process_events', pause)
        state.onload(lambda: languages.append(browser.language))
        model.language = 'en'
        callback, = state._change_callbacks[doc].values()
        await callback()
        try:
            assert processing.wait(5)
            future = state._thread_pool.submit(state._on_load, doc)
            wait_until(lambda: doc in state._connected)
            assert not languages
        finally:
            resume.set()
        future.result(timeout=5)

    assert languages == ['en']


def test_second_onload_does_not_mark_document_loaded_early():
    doc = _session_doc()
    with set_curdoc(doc), ThreadPoolExecutor(1) as pool:
        def callback():
            pool.submit(state._on_load, doc).result(timeout=5)
            assert not state.loaded

        state.onload(callback)
        state._on_load(doc)
        assert state.loaded


def test_onload_registered_while_finishing_load_runs(monkeypatch):
    doc = _session_doc()
    calls = []

    class Loaded(weakref.WeakKeyDictionary):
        def __setitem__(self, key, value):
            registering = threading.Event()

            def register():
                with set_curdoc(doc):
                    registering.set()
                    state.onload(lambda: calls.append('late'))

            thread = threading.Thread(target=register)
            thread.start()
            assert registering.wait(5)
            thread.join(0.05)
            super().__setitem__(key, value)
            self.thread = thread

    loaded = Loaded()
    monkeypatch.setattr(_state, '_loaded', loaded)
    with set_curdoc(doc):
        state.onload(lambda: calls.append('early'))
    state._on_load(doc)
    loaded.thread.join(5)

    assert calls == ['early', 'late']


def test_notifications_created_once_for_concurrent_first_access(monkeypatch):
    doc = _session_doc()
    barrier = threading.Barrier(2)

    class Notifications:
        def __init__(self, js_events=None):
            try:
                # Both first accesses construct before either stores
                barrier.wait(0.5)
            except threading.BrokenBarrierError:
                pass

    monkeypatch.setattr(_state, '_notification_area_type', lambda self: Notifications)
    monkeypatch.setattr(config, 'notifications', True)
    seen = []

    def access():
        with set_curdoc(doc):
            seen.append(state.notifications)

    threads = [threading.Thread(target=access) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert len(seen) == 2 and seen[0] is seen[1]
    assert state._notifications[doc] is seen[0]
