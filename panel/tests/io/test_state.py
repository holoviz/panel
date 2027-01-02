import asyncio
import datetime as dt
import gc
import os
import sys
import threading
import time
import typing as t
import uuid
import weakref

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from unittest.mock import Mock

import param
import pytest

from bokeh.document import Document
from bokeh.events import DocumentReady

from panel.config import config
from panel.io.application import build_applications
from panel.io.callbacks import PeriodicCallback
from panel.io.document import MockSessionContext
from panel.io.notifications import NotificationAreaBase
from panel.io.state import (
    _SharedThreadPoolExecutor, _state, set_curdoc, state,
)
from panel.io.threads import StoppableThread
from panel.pane import Markdown
from panel.tests.util import async_wait_until, serve_and_request, wait_until
from panel.widgets import BooleanStatus, TextInput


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


@pytest.mark.parametrize('ttl', [1, 0, None])
def test_as_cached_ttl_starts_after_computation(monkeypatch, ttl):
    clock = Mock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr(sys.modules['panel.io.state'], 'time', clock)
    calls = []

    def compute():
        calls.append(1)
        if len(calls) == 1:
            wait_until(lambda: state._cache_lock_users[('slow', (), ())] == 2)
        clock.monotonic.return_value += 2
        return len(calls)

    with ThreadPoolExecutor(2) as pool:
        readers = [pool.submit(state.as_cached, 'slow', compute, ttl=ttl) for _ in range(2)]
        assert [reader.result(timeout=5) for reader in readers] == [1, 1]
    clock.monotonic.return_value += 0.5
    assert state.as_cached('slow', compute, ttl=ttl) == 1
    clock.monotonic.return_value += 1
    assert state.as_cached('slow', compute, ttl=ttl) == (2 if ttl else 1)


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


def test_busy_watchers_do_not_block_other_threads_busy_events():
    """
    A watcher on state.busy must not run under a process-wide lock, or a
    thread it waits on deadlocks as soon as it reports a busy event itself.
    """
    joined = []

    def other_session():
        state._add_busy_event('other')
        state._remove_busy_event('other')

    def watcher(event):
        if event.new:
            thread = threading.Thread(target=other_session)
            thread.start()
            thread.join(1)
            joined.append(not thread.is_alive())

    watcher_ref = state.param.watch(watcher, 'busy')
    try:
        state._add_busy_event('this')
        state._remove_busy_event('this')
    finally:
        state.param.unwatch(watcher_ref)

    assert joined == [True]
    assert state._busy_counter == {}
    assert state.busy is False


def test_busy_indicator_updated_in_its_own_document():
    """A busy event from another thread updates each indicator as the session it is rendered in."""
    indicator = BooleanStatus()
    doc = Document()
    doc.add_root(indicator.get_root(doc))
    seen = []
    indicator.param.watch(lambda event: seen.append((event.new, state.curdoc)), 'value')
    state.sync_busy(indicator)

    def other_thread():
        state._add_busy_event('busy')
        state._remove_busy_event('busy')

    try:
        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join(5)
    finally:
        state._indicators.remove(indicator)

    assert seen == [(True, doc), (False, doc)]


def test_busy_cleanup_not_scheduled_without_running_loop():
    state._add_busy_event('no-loop')
    state._remove_busy_event('no-loop')

    assert _state._busy_cleanup_scheduled is None


@pytest.mark.timeout(10, method='thread')
@pytest.mark.parametrize('task_factory', [None, asyncio.eager_task_factory])
async def test_busy_cleanup_scheduled_with_running_loop(task_factory):
    """Textual starts tasks eagerly, so cleanup can run before the first busy event returns."""
    loop = asyncio.get_running_loop()
    previous = loop.get_task_factory()
    loop.set_task_factory(task_factory)
    try:
        state._add_busy_event('loop')
        assert state.busy
        state._remove_busy_event('loop')
        assert not state.busy
    finally:
        loop.set_task_factory(previous)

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


def test_thread_pool_workers_do_not_inherit_spawning_curdoc():
    # Workers are spawned by these submissions while a session is current
    pool = _SharedThreadPoolExecutor(max_workers=2)
    barrier = threading.Barrier(3)
    try:
        with set_curdoc(Document()):
            spawned = [pool.submit(barrier.wait, 5) for _ in range(2)]
            barrier.wait(5)
        for future in spawned:
            future.result()

        done_callback, called = [], threading.Event()

        def on_done(future):
            done_callback.append(state.curdoc)
            called.set()

        futures = [pool.submit(lambda: state.curdoc) for _ in range(4)]
        futures[-1].add_done_callback(on_done)
        assert [f.result() for f in futures] == [None] * 4
        # Done callbacks run on the worker after result() waiters are woken
        assert called.wait(5)
        assert done_callback == [None]
    finally:
        pool.shutdown(_shared=False)


def test_thread_pool_tasks_do_not_share_context():
    var = ContextVar('var', default=None)
    pool = _SharedThreadPoolExecutor(max_workers=1)
    try:
        pool.submit(var.set, 'leaked').result()
        assert pool.submit(var.get).result() is None
    finally:
        pool.shutdown(_shared=False)


async def test_thread_pool_to_thread_keeps_callers_context(threads):
    state._install_thread_pool()
    doc = Document()
    with set_curdoc(doc):
        result = await asyncio.to_thread(lambda: state.curdoc)
    assert result is doc


def test_stoppable_thread_does_not_inherit_curdoc():
    seen = []
    thread = StoppableThread(io_loop=None, target=lambda: seen.append(state.curdoc))
    with set_curdoc(Document()):
        thread.start()
    thread.join(5)
    assert seen == [None]


@pytest.mark.parametrize('threaded', [False, True])
async def test_schedule_task_does_not_run_in_scheduling_session(threaded, threads):
    seen = []

    def task():
        seen.append(state.curdoc)

    with set_curdoc(Document()):
        state.schedule_task('scheduled_from_session', task, period='1s', threaded=threaded)
    try:
        await async_wait_until(lambda: len(seen) > 0)
    finally:
        state.cancel_task('scheduled_from_session')
    assert seen[0] is None


async def test_global_periodic_callback_does_not_run_in_starting_session():
    seen = []
    cb = PeriodicCallback(
        callback=lambda: seen.append(state.curdoc), period=10, session_scoped=False
    )
    with set_curdoc(Document()):
        cb.start()
    try:
        await async_wait_until(lambda: len(seen) > 0)
    finally:
        cb.stop()
    assert seen[0] is None


def test_schedule_task_from_concurrent_threads_schedules_once(monkeypatch):
    started = threading.Event()
    resume = threading.Event()
    scheduled = []
    monkeypatch.setattr(state, '_call_later', lambda *args, **kwargs: scheduled.append(args))

    def task():
        pass

    def at(now):
        started.set()
        assert resume.wait(5)
        return now

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(state.schedule_task, 'concurrent', task, at=at)
        try:
            assert started.wait(5)
            state.schedule_task('concurrent', task, period='1s')
            assert not scheduled
        finally:
            resume.set()
        first.result()

    assert len(scheduled) == 1


@pytest.mark.parametrize('worker', [False, True])
@pytest.mark.parametrize('tornado', [False, True])
async def test_cancelled_timer_releases_scheduling_session(monkeypatch, worker, tornado):
    from tornado.ioloop import IOLoop

    loop = IOLoop.current() if tornado else asyncio.get_running_loop()
    monkeypatch.setattr(state, '_document_loop', lambda doc: loop)

    def schedule():
        doc = Document()
        with set_curdoc(doc):
            state.schedule_task('tomorrow', lambda: None, at=dt.datetime.now() + dt.timedelta(days=1))
            state.cancel_task('tomorrow')
        return weakref.ref(doc)

    if worker:
        with ThreadPoolExecutor(1) as pool:
            ref = pool.submit(schedule).result(timeout=5)
    else:
        ref = schedule()
    gc.collect()
    assert ref() is None


def test_call_later_hands_off_to_loop_without_asyncio_loop(monkeypatch):
    loop = Mock(asyncio_loop=None)
    loop.time.return_value = 10
    monkeypatch.setattr(state, '_document_loop', lambda doc: loop)
    state._call_later(1, Mock())
    loop.add_callback.assert_called_once()
    loop.call_at.assert_not_called()


async def test_call_later_inherits_context_by_default():
    seen = asyncio.get_running_loop().create_future()
    doc = Document()

    async def callback():
        seen.set_result(state.curdoc)

    with set_curdoc(doc):
        state._call_later(0, callback)
    assert await asyncio.wait_for(seen, 5) is doc


@pytest.mark.parametrize('at', [iter(()), lambda now: None])
async def test_empty_schedule_releases_name(at):
    callback = Mock()
    state.schedule_task('empty', callback, at=at)
    state.schedule_task('empty', callback, at=dt.datetime.now())
    await async_wait_until(lambda: callback.called)
    callback.assert_called_once_with()
    assert f'{os.getpid()}_empty' not in state._scheduled


async def test_finite_schedule_stops_after_last_time():
    callback = Mock()
    state.schedule_task('finite', callback, at=iter([dt.datetime.now()] * 2))
    await async_wait_until(lambda: callback.call_count == 2)
    assert f'{os.getpid()}_finite' not in state._scheduled


def test_schedule_propagates_time_error():
    def fail(now):
        raise ValueError('invalid time')

    with pytest.raises(ValueError, match='invalid time'):
        state.schedule_task('failed', lambda: None, at=fail)
    assert f'{os.getpid()}_failed' not in state._scheduled


async def test_cancelled_timer_does_not_run_replacement(monkeypatch):
    """A queued timer belongs to the original task even if its name is reused."""
    timers = []
    monkeypatch.setattr(state, '_call_later', lambda delay, cb, **kwargs: timers.append(cb))
    callback = Mock()
    state.schedule_task('reused', callback, period='1h')
    state.cancel_task('reused')
    state.schedule_task('reused', callback, period='1h')

    await timers[0]()
    callback.assert_not_called()
    await timers[1]()
    callback.assert_called_once_with()


async def test_schedule_at_can_wait_for_worker_cancelling_another_task():
    """Computing the next execution time must not block other threads scheduling tasks."""
    called = asyncio.Event()
    joined = []

    def times():
        yield dt.datetime.now()
        thread = threading.Thread(target=state.cancel_task, args=('other',))
        thread.start()
        thread.join(1)
        joined.append(not thread.is_alive())

    state.schedule_task('other', lambda: None, period='1h')
    state.schedule_task('waiting', called.set, at=times())
    await asyncio.wait_for(called.wait(), timeout=5)
    assert joined == [True]


async def test_cancel_task_wait_during_setup_releases_name():
    key = f'{os.getpid()}_cancel_during_setup'
    called = asyncio.Event()

    def at(now):
        state.cancel_task('cancel_during_setup', wait=True)
        return now

    task = called.set
    state.schedule_task('cancel_during_setup', task, at=at)
    assert key not in state._scheduled

    state.schedule_task('cancel_during_setup', task, period='1s')
    state.cancel_task('cancel_during_setup', wait=True)
    await asyncio.wait_for(called.wait(), timeout=5)
    assert key not in state._scheduled


def test_schedule_task_from_thread_without_loop_or_server_releases_name():
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(state.schedule_task, 'no_loop', lambda: None, period='1s')
        with pytest.raises(RuntimeError, match='no Panel server is running'):
            future.result()
    assert f'{os.getpid()}_no_loop' not in state._scheduled


@pytest.mark.xdist_group(name="server")
def test_schedule_task_from_thread_without_loop_runs_on_server():
    serve_and_request(Markdown('a'))
    calls = []

    def task():
        calls.append(1)

    thread = threading.Thread(
        target=state.schedule_task, args=('from_thread', task), kwargs={'period': '1s'}
    )
    thread.start()
    thread.join(5)
    try:
        wait_until(lambda: len(calls) > 0)
    finally:
        state.cancel_task('from_thread')


def test_periodic_callback_count_from_overlapping_threaded_runs():
    calls = []
    cb = PeriodicCallback(callback=lambda: calls.append(1), period=10, count=200)
    with param.discard_events(cb):
        cb.running = True
    n_threads = 8
    barrier = threading.Barrier(n_threads)

    def run():
        barrier.wait(5)
        for _ in range(100):
            cb._exec_callback()

    threads = [threading.Thread(target=run) for _ in range(n_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(calls) == 200


def test_add_periodic_callback_from_concurrent_threads(monkeypatch):
    doc = Document()
    barrier = threading.Barrier(2)

    class Periodic(weakref.WeakKeyDictionary):
        def __contains__(self, key):
            contains = super().__contains__(key)
            barrier.wait(5)
            return contains

        def setdefault(self, key, default):
            callbacks = super().setdefault(key, default)
            barrier.wait(5)
            return callbacks

    monkeypatch.setattr(_state, '_periodic', Periodic())

    def add():
        with set_curdoc(doc):
            return state.add_periodic_callback(lambda: None, start=False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(add) for _ in range(2)]
        added = [future.result() for future in futures]

    assert state._periodic[doc] == added or state._periodic[doc] == added[::-1]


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


@pytest.mark.parametrize(('title', 'expected'), [
    (None, 'App title'), ('Override', 'Override'), ({'/app': 'Custom'}, 'Custom'),
])
def test_function_app_document_title(title, expected):
    def app():
        state.curdoc.title = 'App title'
        return Markdown('a')

    application = build_applications({'/app': app}, title=title)['/app']
    assert application.create_document().title == expected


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


@pytest.mark.parametrize('with_handler', [False, True])
def test_onload_drains_queue_after_error(with_handler):
    doc = _session_doc()
    calls = []
    errors = []

    def fail():
        state.onload(lambda: calls.append('nested'))
        raise ValueError('failed')

    handler = errors.append if with_handler else None
    with set_curdoc(doc), config.set(exception_handler=handler):
        state.onload(fail)
        state.onload(lambda: calls.append('sibling'))
        if with_handler:
            state._on_load(doc)
            assert list(map(str, errors)) == ['failed']
        else:
            with pytest.raises(ValueError, match='failed'):
                state._on_load(doc)
        assert state.loaded
        state.onload(lambda: calls.append('late'))
    assert calls == ['sibling', 'nested', 'late']


def test_onload_reports_multiple_errors_after_loading():
    doc = _session_doc()

    def fail():
        raise ValueError('failed')

    with set_curdoc(doc):
        state.onload(fail)
        state.onload(fail)
        with pytest.raises(ExceptionGroup) as exc:
            state._on_load(doc)
        assert list(map(str, exc.value.exceptions)) == ['failed', 'failed']
        assert state.loaded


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


def test_notifications_type_does_not_require_none_check():
    # https://github.com/holoviz/panel/issues/6824
    hints = t.get_type_hints(
        _state.notifications.fget, localns={'NotificationAreaBase': NotificationAreaBase}
    )
    assert set(t.get_args(hints['return'])) == {NotificationAreaBase, t.Any}
