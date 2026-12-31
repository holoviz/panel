import asyncio
import importlib
import os
import pathlib
import sys
import tempfile

import pytest

from panel.io.location import Location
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


@pytest.mark.parametrize('error_kind', ['emfile', 'max_files_watch'])
async def test_reload_falls_back_to_polling_on_watcher_limit(
    server_document, tmp_path, monkeypatch, error_kind
):
    import errno

    from panel.io import reload as reload_mod

    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    app = tmp_path / 'app.py'
    app.write_text('value = 1')

    if error_kind == 'emfile':
        err_cls = reload_mod._WatchfilesError
        exc = (
            err_cls('Error creating recommended watcher: Too many open files (os error 24)')
            if err_cls is not None
            else OSError(errno.EMFILE, 'Too many open files')
        )
    else:
        # watchfiles raises an errno-less OSError when inotify_add_watch hits ENOSPC.
        exc = OSError(
            f'OS file watch limit reached. about ["{app}"] '
            f'(Error {{ kind: MaxFilesWatch, paths: ["{app}"] }})'
        )
        assert exc.errno is None

    async def failing_awatch(*paths, stop_event=None):
        raise exc
        yield  # pragma: no cover

    loop = asyncio.get_running_loop()
    polled = asyncio.Event()
    orig_check = reload_mod._check_file

    def tracking_check(path, modify_times):
        res = orig_check(path, modify_times)
        loop.call_soon_threadsafe(polled.set)
        return res

    monkeypatch.setattr(reload_mod, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_check_file', tracking_check)

    stop_event = asyncio.Event()
    watch(str(app))
    task = asyncio.create_task(reload_mod.async_file_watcher(stop_event=stop_event))
    try:
        await asyncio.wait_for(polled.wait(), timeout=3.0)
        st = app.stat()
        app.write_text('value = 2')
        os.utime(app, (st.st_atime, st.st_mtime + 0.25))
        await async_wait_until(lambda: location.reload, timeout=3000)
    finally:
        stop_event.set()
        await task
        _watched_files.discard(str(app))


async def test_reload_propagates_callback_oserror_without_fallback(server_document, tmp_path, monkeypatch):
    import errno

    from panel.io import reload as reload_mod

    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    def failing_callback(event):
        raise OSError(errno.ENOSPC, 'disk full')

    location.param.watch(failing_callback, 'reload')

    app = tmp_path / 'app.py'
    app.write_text('value = 1')

    async def yielding_awatch(*paths, stop_event=None):
        yield {(2, str(app))}

    polled = False

    async def unexpected_poll(*paths, stop_event=None, poll_interval=0.2):
        nonlocal polled
        polled = True
        yield set()

    monkeypatch.setattr(reload_mod, 'awatch', yielding_awatch)
    monkeypatch.setattr(reload_mod, '_poll_awatch', unexpected_poll)

    stop_event = asyncio.Event()
    watch(str(app))
    try:
        with pytest.raises(OSError) as excinfo:
            await reload_mod.async_file_watcher(stop_event=stop_event)
        assert excinfo.value.errno == errno.ENOSPC
        assert not polled
    finally:
        stop_event.set()
        _watched_files.discard(str(app))


@pytest.mark.parametrize('error_kind', ['watchfiles_error', 'errno_less_oserror'])
async def test_reload_propagates_unrelated_watcher_error(
    server_document, tmp_path, monkeypatch, error_kind
):
    import errno

    from panel.io import reload as reload_mod

    app = tmp_path / 'app.py'
    app.write_text('value = 1')

    if error_kind == 'watchfiles_error':
        err_cls = reload_mod._WatchfilesError
        exc = (
            err_cls('error in underlying watcher: permission denied')
            if err_cls is not None
            else OSError(errno.EACCES, 'Permission denied')
        )
    else:
        exc = OSError('error watching path: permission denied')
        assert exc.errno is None

    async def failing_awatch(*paths, stop_event=None):
        raise exc
        yield  # pragma: no cover

    polled = False

    async def unexpected_poll(*paths, stop_event=None, poll_interval=0.2, **kwargs):
        nonlocal polled
        polled = True
        yield set()

    monkeypatch.setattr(reload_mod, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_poll_awatch', unexpected_poll)

    stop_event = asyncio.Event()
    watch(str(app))
    try:
        with pytest.raises(type(exc)):
            await reload_mod.async_file_watcher(stop_event=stop_event)
        assert not polled
    finally:
        stop_event.set()
        _watched_files.discard(str(app))


async def test_reload_directory_falls_back_to_polling_on_watcher_limit(server_document, tmp_path, monkeypatch):
    import errno

    from panel.io import reload as reload_mod

    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    app_dir = tmp_path / 'example'
    app_dir.mkdir()
    main_py = app_dir / 'main.py'
    main_py.write_text('value = 1')

    err_cls = reload_mod._WatchfilesError
    exc = (
        err_cls('Error creating recommended watcher: Too many open files (os error 24)')
        if err_cls is not None
        else OSError(errno.EMFILE, 'Too many open files')
    )

    async def failing_awatch(*paths, stop_event=None):
        raise exc
        yield  # pragma: no cover

    loop = asyncio.get_running_loop()
    polled = asyncio.Event()
    orig_check = reload_mod._check_file

    def tracking_check(path, modify_times):
        res = orig_check(path, modify_times)
        if os.path.samefile(path, main_py):
            loop.call_soon_threadsafe(polled.set)
        return res

    monkeypatch.setattr(reload_mod, 'awatch', failing_awatch)
    monkeypatch.setattr(reload_mod, '_check_file', tracking_check)

    stop_event = asyncio.Event()
    watch(str(app_dir))
    task = asyncio.create_task(reload_mod.async_file_watcher(stop_event=stop_event))
    try:
        await asyncio.wait_for(polled.wait(), timeout=3.0)
        dir_mtime = app_dir.stat().st_mtime
        st = main_py.stat()
        with open(main_py, 'w', encoding='utf-8') as f:
            f.write('value = 2')
        os.utime(main_py, (st.st_atime, st.st_mtime + 0.25))
        assert app_dir.stat().st_mtime == dir_mtime
        await async_wait_until(lambda: location.reload, timeout=3000)
    finally:
        stop_event.set()
        await task
        _watched_files.discard(str(app_dir))


def test_scan_watch_paths_tracks_add_modify_delete_recreate(tmp_path):
    from panel.io import reload as reload_mod

    def _code(value):
        return reload_mod._WatchfilesChange(value) if reload_mod._WatchfilesChange is not None else value

    app_dir = tmp_path / 'app'
    app_dir.mkdir()
    main_py = app_dir / 'main.py'
    main_py.write_text('value = 1')
    extra_py = app_dir / 'extra.py'
    extra_real = os.path.abspath(os.path.realpath(extra_py))

    modify_times = {}
    assert reload_mod._scan_watch_paths((str(app_dir),), modify_times, initialized=False) == set()

    extra_py.write_text('x = 1')
    assert reload_mod._scan_watch_paths((str(app_dir),), modify_times, initialized=True) == {
        (_code(1), extra_real)
    }

    st = extra_py.stat()
    extra_py.write_text('x = 2')
    os.utime(extra_py, (st.st_atime, st.st_mtime + 0.25))
    assert reload_mod._scan_watch_paths((str(app_dir),), modify_times, initialized=True) == {
        (_code(2), extra_real)
    }

    extra_py.unlink()
    assert reload_mod._scan_watch_paths((str(app_dir),), modify_times, initialized=True) == {
        (_code(3), extra_real)
    }
    assert extra_real not in modify_times

    extra_py.write_text('x = 3')
    assert reload_mod._scan_watch_paths((str(app_dir),), modify_times, initialized=True) == {
        (_code(1), extra_real)
    }

    # Direct file path delete/recreate (change == 3 from _check_file).
    standalone = tmp_path / 'single.py'
    standalone.write_text('y = 1')
    file_times = {}
    assert reload_mod._scan_watch_paths((str(standalone),), file_times, initialized=False) == set()
    standalone.unlink()
    assert reload_mod._scan_watch_paths((str(standalone),), file_times, initialized=True) == {
        (_code(3), str(standalone))
    }
    assert str(standalone) not in file_times
    standalone.write_text('y = 2')
    assert reload_mod._scan_watch_paths((str(standalone),), file_times, initialized=True) == {
        (_code(1), str(standalone))
    }


async def test_poll_awatch_does_not_block_event_loop(server_document, tmp_path, monkeypatch):
    import threading

    from panel.io import reload as reload_mod

    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    reload_threads: list[int] = []
    location.param.watch(lambda event: reload_threads.append(threading.get_ident()), 'reload')

    app_dir = tmp_path / 'app'
    app_dir.mkdir()
    main_py = app_dir / 'main.py'
    main_py.write_text('value = 1')

    scan_started = threading.Event()
    release_scan = threading.Event()
    first_scan_done = asyncio.Event()
    scan_threads: list[int] = []
    orig_scan = reload_mod._scan_watch_paths

    def held_scan(*args, **kwargs):
        scan_threads.append(threading.get_ident())
        if not scan_started.is_set():
            scan_started.set()
            assert release_scan.wait(timeout=5.0)
        res = orig_scan(*args, **kwargs)
        loop.call_soon_threadsafe(first_scan_done.set)
        return res

    monkeypatch.setattr(reload_mod, 'awatch', reload_mod._poll_awatch)
    monkeypatch.setattr(reload_mod, '_scan_watch_paths', held_scan)

    stop_event = asyncio.Event()
    watch(str(app_dir))
    task = asyncio.create_task(reload_mod.async_file_watcher(stop_event=stop_event))
    try:
        await async_wait_until(scan_started.is_set, timeout=3000)

        other_ran = False

        async def other_coro():
            nonlocal other_ran
            await asyncio.sleep(0)
            other_ran = True

        await asyncio.wait_for(other_coro(), timeout=1.0)
        assert other_ran
        assert scan_threads[0] != loop_thread
        assert not first_scan_done.is_set()

        release_scan.set()
        await asyncio.wait_for(first_scan_done.wait(), timeout=3.0)

        st = main_py.stat()
        main_py.write_text('value = 2')
        os.utime(main_py, (st.st_atime, st.st_mtime + 0.25))
        await async_wait_until(lambda: location.reload, timeout=3000)
        assert reload_threads == [loop_thread]
    finally:
        release_scan.set()
        stop_event.set()
        await task
        _watched_files.discard(str(app_dir))


async def test_poll_awatch_detects_edit_during_initial_scan(server_document, tmp_path, monkeypatch):
    import threading
    import time

    from panel.io import reload as reload_mod

    location = Location()
    state._locations[server_document] = location
    state._loaded[server_document] = True

    app_dir = tmp_path / 'app'
    app_dir.mkdir()
    main_py = app_dir / 'main.py'
    main_py.write_text('value = 1')

    scan_started = threading.Event()
    release_scan = threading.Event()
    orig_scan = reload_mod._scan_watch_paths

    def held_scan(*args, **kwargs):
        if not scan_started.is_set():
            scan_started.set()
            assert release_scan.wait(timeout=5.0)
        return orig_scan(*args, **kwargs)

    monkeypatch.setattr(reload_mod, 'awatch', reload_mod._poll_awatch)
    monkeypatch.setattr(reload_mod, '_scan_watch_paths', held_scan)

    stop_event = asyncio.Event()
    watch(str(app_dir))
    task = asyncio.create_task(reload_mod.async_file_watcher(stop_event=stop_event))
    try:
        await async_wait_until(scan_started.is_set, timeout=3000)

        # Edit main.py before releasing the initial scan; no second edit is made.
        st = main_py.stat()
        main_py.write_text('value = 2')
        os.utime(main_py, (st.st_atime, max(st.st_mtime, time.time()) + 0.25))

        release_scan.set()
        await async_wait_until(lambda: location.reload, timeout=3000)
    finally:
        release_scan.set()
        stop_event.set()
        await task
        _watched_files.discard(str(app_dir))


async def test_poll_awatch_cancels_in_flight_scan_on_stop(tmp_path, monkeypatch):
    import threading

    from panel.io import reload as reload_mod

    app_dir = tmp_path / 'app'
    app_dir.mkdir()
    for i in range(50):
        (app_dir / f'mod_{i:02d}.py').write_text(f'value = {i}')

    first_checked = threading.Event()
    release_check = threading.Event()
    checked = 0
    orig_check = reload_mod._check_file

    def pausing_check(path, modify_times):
        nonlocal checked
        checked += 1
        if checked == 1:
            first_checked.set()
            assert release_check.wait(timeout=5.0)
        return orig_check(path, modify_times)

    monkeypatch.setattr(reload_mod, '_check_file', pausing_check)

    stop_event = asyncio.Event()

    async def consume():
        async for _ in reload_mod._poll_awatch(str(app_dir), stop_event=stop_event):
            pass

    task = asyncio.create_task(consume())
    try:
        await async_wait_until(first_checked.is_set, timeout=3000)
        stop_event.set()
        # Allow the event loop to forward stop_event before releasing the first stat.
        await asyncio.sleep(0)
        release_check.set()
        await asyncio.wait_for(task, timeout=3.0)
        assert checked == 1
    finally:
        release_check.set()
        stop_event.set()
        if not task.done():
            await task
