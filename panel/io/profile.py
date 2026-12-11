from __future__ import annotations

import copy
import io
import os
import re
import sys
import tempfile
import threading
import typing as t
import uuid

from contextlib import contextmanager
from cProfile import Profile
from functools import wraps
from html import escape

from ..config import config
from .state import state

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import FrameType

    from pyinstrument.session import Session

    _P = t.ParamSpec("_P")
    _R = t.TypeVar("_R")

ProfilingEngine = t.Literal["pyinstrument", "snakeviz", "memray", "tachyon"]

TACHYON_INTERVAL_USEC = 1000


class TachyonSession:
    """
    Samples the stack of the thread that started it using the
    statistical sampling profiler added in Python 3.15.
    """

    def __init__(self, interval_usec: int = TACHYON_INTERVAL_USEC, root: FrameType | None = None):
        if sys.version_info < (3, 15):
            raise RuntimeError("The tachyon profiler requires Python 3.15 or later.")
        from profiling.sampling.sample import (  # type: ignore[import-not-found]
            SampleProfiler,
        )

        self.interval_usec = interval_usec
        self.samples: list[tuple[t.Any, list[int]]] = []
        self.duration = 0.0
        self._target = threading.get_native_id()
        # Frames below root, outermost first, are trimmed from every sample so the
        # flamegraph starts where profiling was requested, like pyinstrument does.
        self._base: list[tuple[str, str]] = []
        frame = root.f_back if root else None
        while frame:
            self._base.append((frame.f_code.co_filename, frame.f_code.co_qualname))
            frame = frame.f_back
        self._base.reverse()
        self._profiler = SampleProfiler(os.getpid(), interval_usec, all_threads=True)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name='panel-tachyon')

    def _run(self):
        import time
        interval = self.interval_usec / 1_000_000
        start = time.perf_counter()
        prev, timestamps = None, []
        while not self._stop.wait(interval):
            try:
                stack = self._profiler.dump_stack()
            except (RuntimeError, UnicodeDecodeError, MemoryError, OSError):
                continue
            # A sample taken after stop() was called only shows the target waiting on join().
            if self._stop.is_set():
                break
            stack = [
                type(interp)((interp.interpreter_id, threads)) for interp in stack
                if (threads := [
                    self._trim(th) for th in interp.threads if th.thread_id == self._target
                ])
            ]
            # Consecutive identical stacks are stored once with a weight, like the CLI sampler does.
            if stack != prev and timestamps:
                self.samples.append((prev, timestamps))
                timestamps = []
            prev = stack
            timestamps.append(int(time.perf_counter() * 1_000_000))
        if timestamps:
            self.samples.append((prev, timestamps))
        self.duration = time.perf_counter() - start

    def _trim(self, thread):
        n = len(self._base)
        frames = thread.frame_info
        if not n or len(frames) <= n:
            return thread
        outer = frames[:-n - 1:-1]
        if any((f.filename, f.funcname) != base for f, base in zip(outer, self._base, strict=True)):
            return thread
        return copy.replace(thread, frame_info=frames[:-n])

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join()
        self._profiler = None


def render_pyinstrument(sessions, timeline=False, show_all=False):
    from pyinstrument.renderers import HTMLRenderer
    from pyinstrument.session import Session
    r = HTMLRenderer(timeline=timeline, show_all=show_all)
    if timeline:
        session = sessions[-1]
    else:
        session = sessions[0]
        for s in sessions[1:]:
            session = Session.combine(session, s)
    try:
        rendered = r.render(session)
    except Exception:
        rendered = "<h2><b>Rendering pyinstrument session failed</b></h2>"
    return escape(rendered), ""

def render_snakeviz(name, sessions):
    from pstats import Stats

    import snakeviz

    from snakeviz.stats import json_stats, table_rows
    from tornado.template import Template

    SNAKEVIZ_PATH = os.path.join(os.path.dirname(snakeviz.__file__), 'templates', 'viz.html')
    with open(SNAKEVIZ_PATH) as f:
        SNAKEVIZ_TEMPLATE = Template(f.read())
    pstats = Stats(sessions[0])
    for session in sessions[1:]:
        pstats.add(session)
    rendered = SNAKEVIZ_TEMPLATE.generate(
        profile_name=name, table_rows=table_rows(pstats), callees=json_stats(pstats)
    ).decode('utf-8').replace('/static/', '/snakeviz/static/')
    return escape(rendered), "background-color: white;"

def render_memray(name, sessions, show_memory_leaks=True, merge_threads=True, reporter='tree'):
    from memray import FileReader
    from memray.reporters.flamegraph import FlameGraphReporter
    from memray.reporters.stats import StatsReporter
    from memray.reporters.table import TableReporter
    from memray.reporters.tree import TreeReporter

    reporter_cls = {
        'flamegraph': FlameGraphReporter,
        'stats': StatsReporter,
        'table': TableReporter,
        'tree': TreeReporter
    }.get(reporter)

    session = sessions[-1]
    with tempfile.NamedTemporaryFile() as nf:
        nf.write(session)
        nf.flush()
        reader = FileReader(nf.name)
        if show_memory_leaks:
            snapshot = reader.get_leaked_allocation_records(
                merge_threads=merge_threads if merge_threads is not None else True
            )
        else:
            snapshot = reader.get_high_watermark_allocation_records(
                merge_threads=merge_threads if merge_threads is not None else True
            )

        kwargs = {'native_traces': reader.metadata.has_native_traces}
        if reporter in ('flamegraph', 'table'):
            kwargs['memory_records'] = tuple(reader.get_memory_snapshots())
        reporter_inst = reporter_cls.from_snapshot(
            snapshot,
            **kwargs
        )

    out = io.StringIO()
    if reporter == 'flamegraph':
        reporter_inst.render(out, reader.metadata, show_memory_leaks, merge_threads)
    elif reporter == 'table':
        reporter_inst.render(out, reader.metadata, show_memory_leaks)
    else:
        reporter_inst.render(file=out)
    out.seek(0)
    return out.read(), ""

def render_tachyon(sessions, dark_theme=None):
    from profiling.sampling.stack_collector import (  # type: ignore[import-not-found]
        FlamegraphCollector,
    )

    interval = sessions[0].interval_usec
    collector = FlamegraphCollector(interval)
    n_samples = duration = 0
    for session in sessions:
        for stack, timestamps in session.samples:
            collector.collect(stack, timestamps_us=timestamps)
            n_samples += len(timestamps)
        duration += session.duration
    collector.set_stats(interval, duration, n_samples / duration if duration else 0, 0, 0)
    # These collector methods are private to the stdlib and may change between releases.
    try:
        data = collector._convert_to_flamegraph_format()
        if not data.get('children'):
            return escape("<h2><b>No samples were captured</b></h2>"), ""
        html = collector._create_flamegraph_html(data)
    except Exception:
        return escape("<h2><b>Rendering tachyon session failed</b></h2>"), ""
    if dark_theme is not None:
        # The report picks its theme on DOMContentLoaded, after the body scripts have run.
        theme = 'dark' if dark_theme else 'light'
        head, body, tail = html.rpartition('</body>')
        html = f'{head}<script>getPreferredTheme = () => "{theme}";</script>{body}{tail}'
    return escape(html), ""

def get_profiles(profilers, dark_theme=None, **kwargs):
    from .admin import _ui
    ui = _ui()
    profiles = []
    for (path, engine), sessions in profilers.items():
        if not sessions:
            continue
        if engine == 'memray':
            src, style = render_memray(path, sessions, **kwargs)
            if kwargs.get('reporter', 'tree') not in ('flamegraph', 'table'):
                term = ui.Terminal(sizing_mode='stretch_both', margin=0, min_height=600)
                term.write(src)
                profiles.append((path, term))
                continue
            else:
                src = escape(src)
        if engine == 'pyinstrument':
            src, style = render_pyinstrument(sessions, **kwargs)
        elif engine == 'snakeviz':
            src, style = render_snakeviz(path, sessions)
        elif engine == 'tachyon':
            src, style = render_tachyon(sessions, dark_theme=dark_theme)
        html = ui.HTML(
            f'<iframe srcdoc="{src}" width="100%" height="100%" frameBorder="0" style="display: block; {style}"></iframe>',
            sizing_mode='stretch_both',
            margin=0,
            min_height=800
        )
        profiles.append((path, html))
    return profiles


def get_sessions(allow=None, deny=None):
    return {(name, e): ps for (name, e), ps in state._profiles.items()
            if (not allow or re.match(allow, name)) and (not deny or not re.match(deny, name))}


def profiling_tabs(state, allow=None, deny=[]):
    from .admin import _ui
    ui = _ui()
    tabs = ui.Tabs(margin=0, sizing_mode='stretch_width')
    empty = ui.Alert(
        'No profiling output available.', severity='info', margin=(0, 0, 15, 0),
        sizing_mode='stretch_width'
    )
    body = ui.Column(margin=0, sizing_mode='stretch_width')

    if config.profiler == 'pyinstrument':
        options = {
            'timeline': ui.Switch(label='Timeline'),
            'show_all': ui.Switch(label='Show all'),
        }
    elif config.profiler == 'memray':
        options = {
            'reporter': ui.Select(
                label='Reporter', options=['flamegraph', 'table', 'tree'], value='tree'
            )
        }
    else:
        options = {}

    def update_profiles(*args):
        kwargs = {name: widget.value for name, widget in options.items()}
        tabs[:] = profiles = get_profiles(
            get_sessions(allow, deny), dark_theme=tabs.dark_theme, **kwargs
        )
        body[:] = [tabs if profiles else empty]

    def update_theme(*args):
        if any(engine == 'tachyon' for _, engine in get_sessions(allow, deny)):
            update_profiles()

    for widget in options.values():
        widget.param.watch(update_profiles, 'value')
    tabs.param.watch(update_theme, 'dark_theme')
    watcher = state.param.watch(update_profiles, '_profiles')
    if state.curdoc:
        state.curdoc.on_session_destroyed(lambda session_context: state.param.unwatch(watcher))
    update_profiles()
    if options:
        return ui.Column(ui.Row(*options.values(), margin=0), body, margin=0, sizing_mode='stretch_width')
    return body


@contextmanager
def profile_ctx(engine: ProfilingEngine | None = 'pyinstrument') -> Iterator[list[Profile | bytes | Session | TachyonSession]]:
    """
    A context manager which profiles the body of the with statement
    with the supplied profiling engine and returns the profiling object
    in a list.

    Parameters
    ----------
    engine: str
      The profiling engine, e.g. 'pyinstrument', 'snakeviz', 'memray' or 'tachyon'

    Returns
    -------
    sessions: list
      A list containing the profiling session.
    """
    if engine == 'pyinstrument':
        from pyinstrument import Profiler
        try:
            prof = Profiler()
            prof.start()
        except RuntimeError:
            prof = Profiler(async_mode='disabled')
            prof.start()
    elif engine == 'snakeviz':
        profile = Profile()
        profile.enable()
    elif engine == 'memray':
        import memray
        tmp_file = f'{tempfile.gettempdir()}/tmp{uuid.uuid4().hex}'
        tracker = memray.Tracker(tmp_file)
        tracker.__enter__()
    elif engine == 'tachyon':
        # 0 is this generator, 1 is __enter__ and 2 the frame that entered the with block.
        tachyon = TachyonSession(root=sys._getframe(2))
        tachyon.start()
    elif engine is None:
        pass
    sessions: list[Profile | bytes | Session | TachyonSession] = []
    try:
        yield sessions
    finally:
        if engine == 'pyinstrument':
            sessions.append(prof.stop())
        elif engine == 'snakeviz':
            profile.disable()
            sessions.append(profile)
        elif engine == 'memray':
            tracker.__exit__(None, None, None)
            sessions.append(open(tmp_file, 'rb').read())
            os.remove(tmp_file)
        elif engine == 'tachyon':
            tachyon.stop()
            sessions.append(tachyon)


def profile(name: str, engine: ProfilingEngine = 'pyinstrument') -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """
    A decorator which may be added to any function to record profiling
    output.

    Parameters
    ----------
    name: str
      A unique name for the profiling session.
    engine: str
      The profiling engine, e.g. 'pyinstrument', 'snakeviz', 'memray' or 'tachyon'
    """
    if not isinstance(name, str):
        raise ValueError("Profiler must be given a name.")
    def wrapper(func: Callable[_P, _R]) -> Callable[_P, _R]:
        @wraps(func)
        def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            if state.curdoc and state.curdoc in state._launching:
                return func(*args, **kwargs)
            with profile_ctx(engine) as sessions:
                ret = func(*args, **kwargs)
            state._profiles[(name, engine)] += list(sessions)
            state.param.trigger('_profiles')
            return ret
        return wrapped
    return wrapper
