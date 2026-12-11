"""Tests for PeriodicCallback's loop-driven path.

`_async_repeat` is the branch `start()` takes when there is a running event loop but
no bokeh session: Pyodide and WASM, notebooks, and scripts. Session-scoped callbacks
go to `doc.add_periodic_callback` instead and are covered in `panel/tests/test_server.py`.
"""

import asyncio
import logging
import time

from concurrent.futures import ThreadPoolExecutor

import pytest

from bokeh.document import Document

from panel.io.callbacks import PeriodicCallback, _periodic_logger
from panel.io.state import state


class _Stop(Exception):
    """Raised by a test callback to end the otherwise infinite `_async_repeat` loop."""


async def _drive(period, frames, body):
    """Run `_async_repeat` for `frames` iterations of `body`, counting loop turns.

    Returns (number of callback invocations, number of times a competing task ran).
    A competing task can only advance when `_async_repeat` suspends, so the second
    number is how many times the loop handed control back to the scheduler.
    """
    turns = 0

    async def competing():
        nonlocal turns
        while True:
            turns += 1
            await asyncio.sleep(0)

    calls = 0

    async def callback():
        nonlocal calls
        calls += 1
        body()
        if calls >= frames:
            raise _Stop

    competitor = asyncio.create_task(competing())
    await asyncio.sleep(0)

    cb = PeriodicCallback(callback=callback, period=period)
    try:
        with pytest.raises(_Stop):
            await cb._async_repeat(callback)
    finally:
        competitor.cancel()
    return calls, turns


async def test_overrunning_callback_still_yields_to_the_loop():
    frames = 5
    # 5 ms of work against a 1 ms period, so every frame overruns and the remaining
    # sleep budget is negative.
    calls, turns = await _drive(period=1, frames=frames, body=lambda: time.sleep(0.005))

    assert calls == frames
    assert turns >= frames


async def _run_until_stopped(cb, limit=400):
    for _ in range(limit):
        if not cb.running:
            return
        await asyncio.sleep(0.01)


async def test_period_change_keeps_the_count_budget():
    calls = 0

    def body():
        nonlocal calls
        calls += 1

    cb = PeriodicCallback(callback=body, period=20, count=6)
    cb.start()
    try:
        while calls < 3:
            await asyncio.sleep(0.005)
        cb.period = 21
        await _run_until_stopped(cb)
    finally:
        cb.stop()

    assert calls == 6


async def test_period_change_keeps_the_timeout_deadline():
    cb = PeriodicCallback(callback=lambda: None, period=10, timeout=500)
    start = time.monotonic()
    cb.start()
    try:
        await asyncio.sleep(0.3)
        cb.period = 11
        await _run_until_stopped(cb)
        elapsed = time.monotonic() - start
    finally:
        cb.stop()

    # The deadline is 500 ms from start(); restarting it at the period change
    # would push the last run out past 800 ms.
    assert elapsed < 0.7


async def test_callback_inside_its_period_still_waits():
    start = time.monotonic()
    calls, _ = await _drive(period=50, frames=2, body=lambda: None)
    elapsed = time.monotonic() - start

    assert calls == 2
    assert elapsed >= 0.03


async def test_periodic_callback_logs_matching_start_and_end_counters():
    records = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Capture()
    _periodic_logger.addHandler(handler)
    try:
        doc = Document()

        def tick():
            pass

        cb = PeriodicCallback(callback=tick, period=100)
        cb._doc = doc
        cb.running = True
        await cb._periodic_callback()
        await cb._periodic_callback()

        def self_stopping():
            cb_stop.stop()

        cb_stop = PeriodicCallback(callback=self_stopping, period=100)
        cb_stop._doc = doc
        cb_stop.running = True
        await cb_stop._periodic_callback()
    finally:
        _periodic_logger.removeHandler(handler)

    sid = id(doc)
    assert records == [
        f"Session {sid} executing periodic callback 'tick' (1)",
        f"Session {sid} finished executing periodic callback 'tick' (1)",
        f"Session {sid} executing periodic callback 'tick' (2)",
        f"Session {sid} finished executing periodic callback 'tick' (2)",
        f"Session {sid} executing periodic callback 'self_stopping' (1)",
        f"Session {sid} finished executing periodic callback 'self_stopping' (1)",
    ]


async def test_periodic_callback_threadpool_logs_matching_counters():
    records = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Capture()
    _periodic_logger.addHandler(handler)
    prev_pool = state._thread_pool
    pool = ThreadPoolExecutor(max_workers=1)
    state._thread_pool = pool
    try:
        doc = Document()

        def work():
            pass

        cb = PeriodicCallback(callback=work, period=100)
        cb._doc = doc
        cb.running = True
        await cb._periodic_callback()
        pool.shutdown(wait=True)
    finally:
        state._thread_pool = prev_pool
        _periodic_logger.removeHandler(handler)

    sid = id(doc)
    assert records == [
        f"Session {sid} executing periodic callback 'work' (1)",
        f"Session {sid} finished executing periodic callback 'work' (1)",
    ]
