import asyncio
import errno
import importlib
import os
import pathlib
import sys
import tempfile
import time

import pytest

from panel.io import reload
from panel.io.location import Location
from panel.io.logging import panel_logger
from panel.io.reload import (
    _check_file, _modules, _reload, _watched_files, in_denylist,
    record_modules, watch,
)
from panel.io.state import state
from panel.tests.util import async_wait_until


def test_record_modules_not_stdlib():
    old_modules = _modules.copy()
    with record_modules():
        import dis  # noqa
    assert _modules == old_modules
    _modules.clear()

def test_reload_same_size_edit_within_one_second(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(tmp_path)
    source = tmp_path / 'reload_same_size.py'
    source.write_text('value = 1')
    os.utime(source, (10000, 10000))
    try:
        with record_modules():
            assert importlib.import_module(source.stem).value == 1
        source.write_text('value = 2')
        os.utime(source, (10000.25, 10000.25))
        _reload({str(source): source.stem}, {(2, str(source))})
        assert importlib.import_module(source.stem).value == 2
    finally:
        sys.modules.pop(source.stem, None)
        _modules.discard(source.stem)


def test_check_file():
    modify_times = {}
    _check_file(__file__, modify_times)
    assert modify_times[__file__] == os.stat(__file__).st_mtime

def test_file_in_denylist():
    filepath = '/home/panel/lib/python/site-packages/panel/__init__.py'
    assert in_denylist(filepath)
    filepath = '/home/panel/.config/panel.py'
    assert in_denylist(filepath)
    filepath = '/home/panel/development/panel/__init__.py'
    assert not in_denylist(filepath)

def test_watch():
    filepath = os.path.abspath(__file__)
    watch(filepath)
    assert _watched_files == {filepath}
    # Cleanup
    _watched_files.clear()

async def test_reload_on_update(server_document, watch_files):
    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True
    with tempfile.NamedTemporaryFile() as temp:
        # Write to file and wait for filesystem to perform write
        temp.write(b'Foo')
        temp.flush()
        await asyncio.sleep(0.1)

        watch_files(temp.name)
        await asyncio.sleep(0.1)

        temp.write(b'Bar')
        temp.flush()
        pathlib.Path(temp.name).touch()

        await async_wait_until(lambda: location.reload)


# On macOS the watcher can report changes for the whole directory, which may hide it.
@pytest.mark.xfail(
    reason="The autoreload watcher only watches the files known when it started",
    strict=sys.platform != "darwin",
)
async def test_reload_on_update_of_module_recorded_after_watching(server_document, watch_files, tmp_path):
    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True
    app = tmp_path / 'app.py'
    app.write_text('')
    module = tmp_path / 'reload_recorded_module.py'
    module.write_text('value = 1')

    watch_files(str(app))
    await asyncio.sleep(0.1)

    sys.path.insert(0, str(tmp_path))
    try:
        with record_modules():
            importlib.import_module('reload_recorded_module')
    finally:
        sys.path.remove(str(tmp_path))
    await asyncio.sleep(0.1)

    try:
        module.write_text('value = 2')
        await async_wait_until(lambda: location.reload, timeout=3000)
    finally:
        sys.modules.pop('reload_recorded_module', None)
        _modules.discard('reload_recorded_module')


@pytest.mark.parametrize('error', [
    RuntimeError('Error creating recommended watcher: Too many open files (os error 24)'),
    RuntimeError('Error creating recommended watcher: unsupported platform'),
    RuntimeError('Error creating poll watcher: unsupported platform'),
    RuntimeError('Error creating fallback poll watcher: unsupported platform'),
    OSError('OS file watch limit reached. (Error { kind: MaxFilesWatch })'),
    OSError(errno.ENFILE, 'File table overflow'),
    OSError(errno.ENOSPC, 'No space left on device'),
])
async def test_reload_retries_same_paths_with_polling(monkeypatch, caplog, error):
    stop = asyncio.Event()
    calls = []

    def awatch(*paths, stop_event, force_polling=None):
        calls.append((paths, stop_event, force_polling))
        if force_polling:
            raise OSError(errno.EMFILE, 'Cannot poll either')
        raise error

    monkeypatch.setattr(panel_logger, 'propagate', True)
    monkeypatch.setattr(reload, 'watched_modules', lambda: ({}, ['app.py', 'static']))
    monkeypatch.setattr(reload, 'awatch', awatch)
    await reload.async_file_watcher(stop)

    assert calls == [(('app.py', 'static'), stop, None), (('app.py', 'static'), stop, True)]
    warnings = [r.message for r in caplog.records if r.name == 'panel.io.reload']
    assert len(warnings) == 1
    assert str(error) in warnings[0]
    assert 'polling' in warnings[0]
    assert 'ulimit -n' in warnings[0]
    assert 'fs.inotify.max_user_watches' in warnings[0]


@pytest.mark.parametrize('grouped_native', [False, True])
async def test_reload_handles_grouped_watcher_limits(monkeypatch, caplog, grouped_native):
    """AnyIO wraps failures from watcher.watch in a task group."""
    rust = pytest.importorskip('watchfiles._rust_notify')
    modes = []

    async def awatch(*paths, stop_event, force_polling=None):
        modes.append(force_polling)
        if not force_polling and not grouped_native:
            raise OSError(errno.EMFILE, 'Too many open files')
        error = rust.WatchfilesRustInternalError(
            'error in underlying watcher: Too many open files (os error 24)'
        )
        raise ExceptionGroup('task group', [ExceptionGroup('watch', [error])])
        yield

    monkeypatch.setattr(panel_logger, 'propagate', True)
    monkeypatch.setattr(reload, 'awatch', awatch)
    await reload.async_file_watcher()

    assert modes == [None, True]
    warnings = [r.message for r in caplog.records if r.name == 'panel.io.reload']
    assert len(warnings) == 1
    assert 'Too many open files' in warnings[0]


async def test_reload_polling_ignores_unchanged_future_asset(tmp_path, monkeypatch):
    watchfiles = pytest.importorskip('watchfiles')
    asset = tmp_path / 'example.json'
    asset.write_text('{}')
    future = time.time() + 120
    os.utime(asset, (future, future))
    edit = tmp_path / 'new.py'
    events = []
    modes = []

    async def awatch(*paths, stop_event, force_polling=None):
        modes.append(force_polling)
        if not force_polling:
            raise OSError(errno.EMFILE, 'Too many open files')
        async for changes in watchfiles.awatch(
            *paths, stop_event=stop_event, force_polling=force_polling,
            yield_on_timeout=True, rust_timeout=500,
        ):
            if changes:
                yield changes
            elif events:
                stop_event.set()
                return
            elif not edit.exists():
                edit.touch()

    def record(module_paths, changes):
        assert all(path != str(asset) for _, path in changes)
        assert (watchfiles.Change.added, str(edit)) in changes
        events.append(changes)

    monkeypatch.setattr(reload, 'watched_modules', lambda: ({}, [str(tmp_path)]))
    monkeypatch.setattr(reload, 'awatch', awatch)
    monkeypatch.setattr(reload, '_reload', record)
    await reload.async_file_watcher(asyncio.Event())
    assert modes == [None, True, True]
    assert len(events) == 1


async def test_reload_without_force_polling_support(monkeypatch):
    def awatch(*paths, stop_event):
        raise OSError(errno.EMFILE, 'Too many open files')

    monkeypatch.setattr(reload, 'awatch', awatch)
    await reload.async_file_watcher()


@pytest.mark.parametrize('polling', [False, True])
@pytest.mark.parametrize('error', [
    RuntimeError('error in underlying watcher: permission denied'),
    OSError('error watching path: permission denied'),
    PermissionError(errno.EACCES, 'Permission denied'),
    FileNotFoundError(errno.ENOENT, 'Watched file deleted'),
    TypeError('invalid watcher argument'),
    ExceptionGroup('watch failed', [OSError(errno.EMFILE, 'Too many open files'), PermissionError()]),
])
async def test_reload_propagates_unrelated_watcher_error(monkeypatch, error, polling):
    async def awatch(*paths, stop_event, force_polling=None):
        if polling and not force_polling:
            raise OSError(errno.EMFILE, 'Too many open files')
        raise error
        yield

    monkeypatch.setattr(reload, 'awatch', awatch)
    with pytest.raises(type(error)) as exc:
        await reload.async_file_watcher()
    assert exc.value is error


@pytest.mark.parametrize('polling', [False, True])
async def test_reload_propagates_callback_oserror(monkeypatch, server_document, polling):
    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    def fail(event):
        raise OSError(errno.ENOSPC, 'disk full')

    async def awatch(*paths, stop_event, force_polling=None):
        if polling and not force_polling:
            raise OSError(errno.EMFILE, 'Too many open files')
        yield {(2, 'app.py')}

    location.param.watch(fail, 'reload')
    monkeypatch.setattr(reload, 'awatch', awatch)
    with pytest.raises(OSError, match='disk full'):
        await reload.async_file_watcher()
