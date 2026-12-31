import asyncio
import gc
import pathlib

import pytest

from panel.io.state import state
from panel.io.watcher import (
    PathWatcher, current_path_watchers, get_path_watcher,
)
from panel.util.checks import import_available


class Subscriber:

    def __init__(self):
        self.calls = 0
        self.notified = asyncio.Event()

    def _update(self):
        self.calls += 1
        self.notified.set()


class FailingSubscriber(Subscriber):

    def _update(self):
        super()._update()
        raise ValueError('nope')


@pytest.fixture(autouse=True)
def clean_watchers(monkeypatch):
    from panel.io import watcher

    # Native filesystem events are not always delivered in CI containers
    # or sandboxes, so poll instead of relying on the platform backend.
    monkeypatch.setenv('WATCHFILES_FORCE_POLLING', '1')
    watcher._watchers.clear()
    yield
    for path_watcher in watcher._watchers.values():
        if path_watcher._stop_event is not None:
            path_watcher._stop_event.set()
    watcher._watchers.clear()
    state._watch_events.clear()


def test_get_path_watcher_is_shared_per_path(tmp_path):
    path = tmp_path / 'bundle.js'
    watcher = get_path_watcher(path)
    assert get_path_watcher(path) is watcher
    assert get_path_watcher(str(path)) is watcher
    assert get_path_watcher(tmp_path / 'other.js') is not watcher
    assert set(current_path_watchers()) == {path, tmp_path / 'other.js'}


def test_subscribe_and_unsubscribe(tmp_path):
    path = tmp_path / 'bundle.js'
    watcher = get_path_watcher(path)
    sub = Subscriber()

    watcher.subscribe(sub, '_update')
    watcher.subscribe(sub, '_update')
    assert list(watcher._subscribers) == [sub]
    assert watcher._subscribers[sub] == {'_update'}

    watcher.unsubscribe(sub, '_update')
    assert list(watcher._subscribers) == []
    assert path not in current_path_watchers()


def test_subscribers_are_held_weakly(tmp_path):
    watcher = get_path_watcher(tmp_path / 'bundle.js')
    sub = Subscriber()
    watcher.subscribe(sub, '_update')

    del sub
    gc.collect()

    assert list(watcher._subscribers) == []


def test_notify_calls_all_subscribers(tmp_path):
    watcher = get_path_watcher(tmp_path / 'bundle.js')
    subs = [Subscriber() for _ in range(3)]
    for sub in subs:
        watcher.subscribe(sub, '_update')

    watcher._notify()

    assert all(sub.calls == 1 for sub in subs)


def test_notify_isolates_failing_subscriber(tmp_path):
    watcher = get_path_watcher(tmp_path / 'bundle.js')
    failing, working = FailingSubscriber(), Subscriber()
    watcher.subscribe(failing, '_update')
    watcher.subscribe(working, '_update')

    watcher._notify()

    assert failing.calls == 1
    assert working.calls == 1


def test_notify_routes_error_to_exception_handler(tmp_path):
    from panel.config import config

    watcher = get_path_watcher(tmp_path / 'bundle.js')
    failing = FailingSubscriber()
    watcher.subscribe(failing, '_update')
    errors = []

    with config.set(exception_handler=errors.append):
        watcher._notify()

    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)


def test_ensure_running_without_loop_is_noop(tmp_path):
    watcher = get_path_watcher(tmp_path / 'bundle.js')
    watcher.subscribe(Subscriber(), '_update')

    assert not watcher.running


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_notifies_on_file_change(tmp_path):
    path = tmp_path / 'bundle.js'
    path.write_text('export default {}')

    watcher = get_path_watcher(path)
    sub = Subscriber()
    watcher.subscribe(sub, '_update')

    assert watcher.running
    assert watcher._stop_event in state._watch_events

    # watchfiles snapshots the path asynchronously, so a change made before
    # it is watching goes unnoticed; keep writing until it is picked up.
    for version in range(20):
        path.write_text(f'export default {{version: {version}}}')
        try:
            await asyncio.wait_for(sub.notified.wait(), timeout=0.5)
            break
        except TimeoutError:
            continue

    assert sub.calls >= 1


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_task_is_shared(tmp_path):
    path = tmp_path / 'bundle.js'
    path.write_text('export default {}')

    watcher = get_path_watcher(path)
    first, second = Subscriber(), Subscriber()
    watcher.subscribe(first, '_update')
    task = watcher._task

    watcher.subscribe(second, '_update')

    assert watcher._task is task
    assert len([e for e in state._watch_events if e is watcher._stop_event]) == 1


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_unsubscribe_stops_idle_watcher(tmp_path):
    path = tmp_path / 'bundle.js'
    path.write_text('export default {}')
    watcher = get_path_watcher(path)
    first, second = Subscriber(), Subscriber()
    watcher.subscribe(first, '_update')
    watcher.subscribe(second, '_update')
    task = watcher._task
    stop_event = watcher._stop_event

    watcher.unsubscribe(first)
    assert watcher.running
    assert get_path_watcher(path) is watcher

    watcher.unsubscribe(second, '_update')
    assert path not in current_path_watchers()
    assert stop_event.is_set()
    await task
    assert stop_event not in state._watch_events
    assert not watcher.running
    assert get_path_watcher(path) is not watcher


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_stopping_watcher_deregisters_event(tmp_path):
    path = tmp_path / 'bundle.js'
    path.write_text('export default {}')

    watcher = get_path_watcher(path)
    sub = Subscriber()
    watcher.subscribe(sub, '_update')
    stop_event = watcher._stop_event

    stop_event.set()
    await watcher._task

    assert stop_event not in state._watch_events
    assert not watcher.running
    assert watcher._stop_event is None


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
def test_esm_components_share_a_watcher(document, comm, tmp_path):
    from panel.config import config
    from panel.custom import JSComponent

    esm = tmp_path / 'CustomShared.js'
    esm.write_text('export function render() {}')

    class CustomShared(JSComponent):
        _esm = pathlib.Path(esm)

    with config.set(autoreload=True):
        first, second = CustomShared(), CustomShared()
        root = first.get_root(document, comm)
        second.get_root(document, comm)

    watcher = get_path_watcher(esm)
    assert isinstance(watcher, PathWatcher)
    assert current_path_watchers() == {esm: watcher}
    assert set(watcher._subscribers) == {first, second}
    assert first._watching_esm is watcher

    first._cleanup(root)

    assert set(watcher._subscribers) == {second}
    assert first._watching_esm is None


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_falls_back_to_polling_on_watcher_limit(tmp_path, monkeypatch):
    import watchfiles

    from watchfiles._rust_notify import WatchfilesRustInternalError

    async def failing_awatch(*paths, stop_event=None):
        raise WatchfilesRustInternalError(
            'Error creating recommended watcher: Too many open files (os error 24)'
        )
        yield  # pragma: no cover

    from panel.io import reload as reload_mod

    loop = asyncio.get_running_loop()
    polled = asyncio.Event()
    orig_check = reload_mod._check_file

    def tracking_check(p, modify_times):
        res = orig_check(p, modify_times)
        loop.call_soon_threadsafe(polled.set)
        return res

    monkeypatch.setattr(watchfiles, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_check_file', tracking_check)

    path = tmp_path / 'bundle.js'
    path.write_text('export default {version: 0}')

    watcher = get_path_watcher(path)
    sub = Subscriber()
    watcher.subscribe(sub, '_update')

    import os

    await asyncio.wait_for(polled.wait(), timeout=3.0)
    st = path.stat()
    path.write_text('export default {version: 1}')
    os.utime(path, (st.st_atime, st.st_mtime + 0.25))
    await asyncio.wait_for(sub.notified.wait(), timeout=3.0)

    assert sub.calls >= 1


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_propagates_unrelated_watchfiles_error(tmp_path, monkeypatch):
    import watchfiles

    from watchfiles._rust_notify import WatchfilesRustInternalError

    from panel.io import reload as reload_mod

    async def failing_awatch(*paths, stop_event=None):
        raise WatchfilesRustInternalError('error in underlying watcher: permission denied')
        yield  # pragma: no cover

    polled = False

    async def unexpected_poll(*paths, stop_event=None, poll_interval=0.2):
        nonlocal polled
        polled = True
        yield set()

    monkeypatch.setattr(watchfiles, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_poll_awatch', unexpected_poll)

    path = tmp_path / 'bundle.js'
    path.write_text('export default {version: 0}')

    watcher = get_path_watcher(path)
    sub = Subscriber()
    watcher.subscribe(sub, '_update')

    with pytest.raises(WatchfilesRustInternalError, match='permission denied'):
        await asyncio.wait_for(watcher._task, timeout=3.0)
    assert not polled


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_propagates_handler_oserror_without_fallback(tmp_path, monkeypatch):
    import errno

    import watchfiles

    from panel.config import config
    from panel.io import reload as reload_mod

    path = tmp_path / 'bundle.js'
    path.write_text('export default {version: 0}')

    async def yielding_awatch(*paths, stop_event=None):
        yield {(watchfiles.Change.modified, str(path))}

    polled = False

    async def unexpected_poll(*paths, stop_event=None, poll_interval=0.2):
        nonlocal polled
        polled = True
        yield set()

    def failing_handler(exc):
        raise OSError(errno.ENOSPC, 'disk full')

    monkeypatch.setattr(watchfiles, 'awatch', yielding_awatch)
    monkeypatch.setattr(reload_mod, '_poll_awatch', unexpected_poll)

    watcher = get_path_watcher(path)
    sub = FailingSubscriber()
    with config.set(exception_handler=failing_handler):
        watcher.subscribe(sub, '_update')
        with pytest.raises(OSError) as excinfo:
            await asyncio.wait_for(watcher._task, timeout=3.0)

    assert excinfo.value.errno == errno.ENOSPC
    assert not polled


@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
async def test_watcher_falls_back_to_polling_on_max_files_watch_oserror(tmp_path, monkeypatch):
    import os

    import watchfiles

    from panel.io import reload as reload_mod

    path = tmp_path / 'bundle.js'
    path.write_text('export default {version: 0}')

    exc = OSError(
        f'OS file watch limit reached. about ["{path}"] '
        f'(Error {{ kind: MaxFilesWatch, paths: ["{path}"] }})'
    )
    assert exc.errno is None

    async def failing_awatch(*paths, stop_event=None):
        raise exc
        yield  # pragma: no cover

    loop = asyncio.get_running_loop()
    polled = asyncio.Event()
    orig_check = reload_mod._check_file

    def tracking_check(p, modify_times):
        res = orig_check(p, modify_times)
        loop.call_soon_threadsafe(polled.set)
        return res

    monkeypatch.setattr(watchfiles, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_check_file', tracking_check)

    watcher = get_path_watcher(path)
    sub = Subscriber()
    watcher.subscribe(sub, '_update')

    await asyncio.wait_for(polled.wait(), timeout=3.0)
    st = path.stat()
    path.write_text('export default {version: 1}')
    os.utime(path, (st.st_atime, st.st_mtime + 0.25))
    await asyncio.wait_for(sub.notified.wait(), timeout=3.0)

    assert sub.calls >= 1
