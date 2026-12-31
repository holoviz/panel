import asyncio
import errno
import fnmatch
import importlib.util
import logging
import os
import pathlib
import re
import sys
import threading
import time
import types
import warnings

from contextlib import aclosing, contextmanager, suppress

from bokeh.application.handlers import CodeHandler

try:
    from watchfiles import Change as _WatchfilesChange, awatch
except Exception:
    _WatchfilesChange = None  # type: ignore
    awatch = None  # type: ignore

try:
    from watchfiles._rust_notify import (
        WatchfilesRustInternalError as _WatchfilesError,
    )
except Exception:
    _WatchfilesError = None  # type: ignore

_WATCHER_LIMIT_ERRNOS = frozenset((errno.EMFILE, errno.ENFILE, errno.ENOSPC))
_OS_ERROR_RE = re.compile(r'\(os error (\d+)\)')
_WATCHER_LIMIT_MESSAGES = (
    'os file watch limit reached',
    'maxfileswatch',
    'too many open files',
    'no space left on device',
    'file table overflow',
    'inotify watch limit',
    'max_user_watches',
    'max_user_instances',
)
_OS_ERROR_WATCH_LIMIT_MESSAGES = (
    'os file watch limit reached',
    'maxfileswatch',
    'inotify watch limit',
    'max_user_watches',
    'max_user_instances',
)


def _matches_watcher_limit_message(msg: str, phrases: tuple[str, ...]) -> bool:
    match = _OS_ERROR_RE.search(msg)
    if match and int(match.group(1)) in _WATCHER_LIMIT_ERRNOS:
        return True
    lower = msg.lower()
    return any(phrase in lower for phrase in phrases)


def _is_watcher_limit_error(exc: BaseException) -> bool:
    if isinstance(exc, OSError):
        if exc.errno is not None:
            return exc.errno in _WATCHER_LIMIT_ERRNOS
        return _matches_watcher_limit_message(str(exc), _OS_ERROR_WATCH_LIMIT_MESSAGES)
    if _WatchfilesError is not None and isinstance(exc, _WatchfilesError):
        return _matches_watcher_limit_message(str(exc), _WATCHER_LIMIT_MESSAGES)
    return False


async def _awatch_with_fallback(
    watcher,
    paths,
    stop_event: asyncio.Event,
    on_fallback=None,
):
    watch_started = time.time()
    if watcher is _poll_awatch:
        async for changes in _poll_awatch(
            *paths, stop_event=stop_event, watch_started=watch_started
        ):
            yield changes
        return

    ait = None
    fallback = False
    try:
        try:
            ait = watcher(*paths, stop_event=stop_event).__aiter__()
        except Exception as exc:
            if not _is_watcher_limit_error(exc):
                raise
            if on_fallback is not None:
                on_fallback(exc)
            fallback = True
        while not fallback:
            try:
                changes = await ait.__anext__()
            except StopAsyncIteration:
                break
            except Exception as exc:
                if not _is_watcher_limit_error(exc):
                    raise
                if on_fallback is not None:
                    on_fallback(exc)
                fallback = True
                break
            yield changes
            watch_started = time.time()
    finally:
        if ait is not None and hasattr(ait, 'aclose'):
            await ait.aclose()

    if fallback:
        async for changes in _poll_awatch(
            *paths, stop_event=stop_event, watch_started=watch_started
        ):
            yield changes


_POLL_IGNORED_DIRS = frozenset((
    '__pycache__',
    'anaconda',
    'anaconda2',
    'anaconda3',
    'dist-packages',
    'miniconda',
    'miniconda2',
    'miniconda3',
    'node_modules',
    'pyenv',
    'site-packages',
    'venv',
    'virtualenv',
))


def _collect_watch_files(
    paths: tuple[pathlib.Path | str, ...],
    cancel_event: threading.Event | None = None,
) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()
    for raw_path in paths:
        if cancel_event is not None and cancel_event.is_set():
            return files
        path = os.fspath(raw_path)
        if os.path.isdir(path):
            for root, dirnames, filenames in os.walk(path):
                if cancel_event is not None and cancel_event.is_set():
                    return files
                dirnames[:] = [
                    d for d in dirnames
                    if not d.startswith('.') and d not in _POLL_IGNORED_DIRS
                ]
                for filename in filenames:
                    if cancel_event is not None and cancel_event.is_set():
                        return files
                    if filename.startswith('.') or filename.endswith(('.pyc', '.pyo')):
                        continue
                    filepath = os.path.abspath(os.path.realpath(os.path.join(root, filename)))
                    if filepath not in seen:
                        seen.add(filepath)
                        files.append(filepath)
        else:
            key = os.path.abspath(os.path.realpath(path))
            if key not in seen:
                seen.add(key)
                files.append(path)
    return files


def _scan_watch_paths(
    paths: tuple[pathlib.Path | str, ...],
    modify_times: dict[str | os.PathLike, int | float],
    initialized: bool,
    watch_started: float | None = None,
    cancel_event: threading.Event | None = None,
) -> set[tuple[object, str]]:
    changes: set[tuple[object, str]] = set()
    current_files = _collect_watch_files(paths, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        return changes
    current_set = set(current_files)
    for path in current_files:
        if cancel_event is not None and cancel_event.is_set():
            return changes
        was_tracked = path in modify_times
        change = _check_file(path, modify_times)
        if change == 3:
            modify_times.pop(path, None)
        elif not change and not was_tracked and path in modify_times:
            if initialized:
                change = 1
            elif watch_started is not None and modify_times[path] > watch_started:
                change = 2
        if change:
            code = _WatchfilesChange(change) if _WatchfilesChange is not None else change
            changes.add((code, str(path)))
    for tracked in list(modify_times):
        if cancel_event is not None and cancel_event.is_set():
            return changes
        if tracked not in current_set:
            modify_times.pop(tracked, None)
            code = _WatchfilesChange(3) if _WatchfilesChange is not None else 3
            changes.add((code, str(tracked)))
    return changes


async def _poll_awatch(
    *paths: pathlib.Path | str,
    stop_event: asyncio.Event | None = None,
    poll_interval: float = 0.2,
    watch_started: float | None = None,
):
    stop_event = stop_event or asyncio.Event()
    if watch_started is None:
        watch_started = time.time()
    cancel_event = threading.Event()
    modify_times: dict[str | os.PathLike, int | float] = {}
    initialized = False

    async def _forward_stop():
        await stop_event.wait()
        cancel_event.set()

    stop_forwarder = asyncio.create_task(_forward_stop())
    try:
        while not stop_event.is_set():
            # Run directory walking and stat calls off the event loop so large
            # watched trees do not stall active server sessions.
            changes = await asyncio.to_thread(
                _scan_watch_paths,
                paths,
                modify_times,
                initialized,
                watch_started,
                cancel_event,
            )
            initialized = True
            if stop_event.is_set():
                break
            if changes:
                yield changes
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
            except TimeoutError:
                pass
    finally:
        cancel_event.set()
        stop_forwarder.cancel()
        with suppress(asyncio.CancelledError):
            await stop_forwarder


if awatch is None:
    awatch = _poll_awatch  # type: ignore

from ..util import fullpath
from .state import state

_reload_logger = logging.getLogger('panel.io.reload')

_watched_files: set[str] = set()
_modules: set[str] = set()
_local_modules: set[str] = set()

# List of paths to ignore
DEFAULT_FOLDER_DENYLIST = [
    "**/.*",
    "**/anaconda",
    "**/anaconda2",
    "**/anaconda3",
    "**/dist-packages",
    "**/miniconda",
    "**/miniconda2",
    "**/miniconda3",
    "**/node_modules",
    "**/pyenv",
    "**/site-packages",
    "**/venv",
    "**/virtualenv",
]

IGNORED_MODULES = [
    'bokeh_app',
    'geoviews.models.',
    'panel.',
    'torch.',
    'defusedxml'
]

def in_denylist(filepath):
    return any(
        file_is_in_folder_glob(filepath, denylisted_folder)
        for denylisted_folder in DEFAULT_FOLDER_DENYLIST
    )

def file_is_in_folder_glob(filepath, folderpath_glob):
    """
    Test whether a file is in some folder with globbing support.

    Parameters
    ----------
    filepath : str
        A file path.
    folderpath_glob: str
        A path to a folder that may include globbing.
    """
    # Make the glob always end with "/*" so we match files inside subfolders of
    # folderpath_glob.
    if not folderpath_glob.endswith("*"):
        if folderpath_glob.endswith("/"):
            folderpath_glob += "*"
        else:
            folderpath_glob += "/*"

    file_dir = os.path.dirname(filepath) + "/"
    return fnmatch.fnmatch(file_dir, folderpath_glob)

def watched_modules():
    files = list(_watched_files)
    module_paths = {}
    for module_name in (_modules | _local_modules):
        # Some modules play games with sys.modules (e.g. email/__init__.py
        # in the standard library), and occasionally this can cause strange
        # failures in getattr.  Just ignore anything that's not an ordinary
        # module.
        if module_name not in sys.modules:
            continue
        module = sys.modules[module_name]
        if not isinstance(module, types.ModuleType):
            continue
        path = getattr(module, "__file__", None)
        if not path:
            continue
        if path.endswith((".pyc", ".pyo")):
            path = path[:-1]
        path = os.path.abspath(os.path.realpath(path))
        module_paths[path] = module_name
        files.append(path)
    return module_paths, files

async def async_file_watcher(stop_event=None):
    stop_event = stop_event or asyncio.Event()
    watcher = awatch

    def _on_fallback(exc):
        nonlocal watcher
        # Linux inotify instance/watch limits raise WatchfilesRustInternalError
        # or an errno-less OSError (EMFILE/ENOSPC); fall back to polling instead of dying.
        _reload_logger.warning(
            'Native file watcher failed (%s); falling back to polling.', exc
        )
        watcher = _poll_awatch

    while True:
        module_paths, files = watched_modules()
        try:
            async with aclosing(
                _awatch_with_fallback(watcher, files, stop_event, _on_fallback)
            ) as stream:
                async for changes in stream:
                    _reload(module_paths, changes)
                    await asyncio.sleep(1)
                    break
        except asyncio.CancelledError:
            break
        if stop_event.is_set():
            break

async def setup_autoreload_watcher(stop_event=None):
    """
    Installs a periodic callback which checks for changes in watched
    files and sys.modules.
    """
    try:
        import watchfiles  # noqa
    except Exception:
        warnings.warn(
            '--dev and --autoreload functionality now depends on the watchfiles '
            'library. In future versions autoreload will not work without '
            'watchfiles being installed. Since it provides a much better '
            'user experience consider installing it today.', FutureWarning,
            stacklevel=0
        )
    _reload_logger.debug('Setting up global autoreload watcher.')
    await async_file_watcher(stop_event=stop_event)

def watch(filename):
    """
    Add a file to the watch list.
    """
    _watched_files.add(filename)

def is_subpath(subpath, path):
    try:
        return os.path.commonpath([path, subpath]) == path
    except Exception:
        return False

@contextmanager
def record_modules(applications=None, handler=None):
    """
    Records modules which are currently imported.
    """
    app_paths = set()
    if hasattr(handler, '_runner'):
        app_paths.add(os.path.dirname(handler._runner.path))
    for app in (applications or ()):
        if not app._handlers:
            continue
        for handler in app._handlers:
            if isinstance(handler, CodeHandler):
                break
        else:
            continue
        if hasattr(handler, '_runner'):
            app_paths.add(os.path.dirname(handler._runner.path))
    modules = set(sys.modules)
    yield
    for module_name in set(sys.modules).difference(modules):
        if any(module_name.startswith(imodule) for imodule in IGNORED_MODULES):
            continue
        module = sys.modules[module_name]
        try:
            spec = getattr(module, "__spec__", None)
            if spec is None:
                filepath = getattr(module, "__file__", None)
                if filepath is None: # no user
                    continue
            else:
                filepath = spec.origin

            filepath = fullpath(filepath)

            if filepath is None or in_denylist(filepath):
                continue

            if not os.path.isfile(filepath): # e.g. built-in
               continue

            parent_path = os.path.dirname(filepath)
            if any(parent_path == app_path or is_subpath(app_path, parent_path) for app_path in app_paths):
                _local_modules.add(module_name)
            else:
                _modules.add(module_name)
        except Exception:
            continue

def _reload(module_paths, changes):
    """
    Reloads modules depending on the module files that were changed.
    Specifically we make a distinction between local modules relative
    to the current application paths and global modules. This allows
    us to reload the application itself, any local modules imported
    by the application or all global modules independently.
    """
    _reload_logger.debug('Changes detected by autoreload watcher, unloading modules and reloading sessions.')

    local_, global_ = False, False
    for _, path in changes:
        if path not in module_paths:
            continue
        module = module_paths[path]
        if path.endswith('.py'):
            # Timestamp-based bytecode misses same-size edits within one second.
            try:
                os.remove(importlib.util.cache_from_source(path))
            except OSError:
                pass
        if module in _local_modules and not any(m_.startswith(f'{module}.') for m_ in _modules):
            local_ = True
        else:
            global_ = True

    modules_to_delete = set()
    if global_:
        modules_to_delete |= _modules
    if global_ or local_:
        modules_to_delete |= _local_modules

    for module in modules_to_delete:
        if module in sys.modules:
            del sys.modules[module]

    for doc, loc in state._locations.items():
        if not doc.session_context:
            continue
        elif state._loaded.get(doc):
            loc.reload = True
        else:
            def reload_session(event, loc=loc):
                loc.reload = True
            doc.on_event('document_ready', reload_session)

def _check_file(path: str | os.PathLike, modify_times: dict[str | os.PathLike, int | float]):
    """
    Checks if a file was modified or deleted and then returns a code,
    modeled after watchfiles, indicating the type of change:

    - 0: No change
    - 2: File modified
    - 3: File deleted

    Parameters
    ----------
    path: str | os.PathLike
      Path of the file to check for modification
    modify_times: dict[str, int]
      Dictionary of modification times for different paths.

    Returns
    -------
    Status code indicating type of change.
    """
    last_modified = modify_times.get(path)
    try:
        modified = os.stat(path).st_mtime
    except FileNotFoundError:
        if last_modified:
            return 3
        return 0
    except Exception:
        return 0
    if last_modified is None:
        modify_times[path] = modified
        return 0
    elif last_modified != modified:
        modify_times[path] = modified
        return 2
