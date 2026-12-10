import sys
import threading
import time

import pytest

from panel.config import config
from panel.io.profile import (
    TachyonSession, get_profiles, profile, profile_ctx, profiling_tabs,
    render_tachyon,
)
from panel.io.state import state

pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 15), reason="profiling.sampling requires Python 3.15"
)


def _busy(duration=0.1):
    end = time.perf_counter() + duration
    while time.perf_counter() < end:
        sum(i * i for i in range(1000))


def _funcnames(session):
    return {
        frame.funcname
        for stack, _ in session.samples
        for interp in stack
        for thread in interp.threads
        for frame in thread.frame_info
    }


def _thread_ids(session):
    return {
        thread.thread_id
        for stack, _ in session.samples
        for interp in stack
        for thread in interp.threads
    }


@pytest.fixture
def tachyon_profiles():
    yield
    state._profiles.pop(("tachyon-test", "tachyon"), None)


def test_profile_ctx_tachyon_samples_calling_thread():
    with profile_ctx("tachyon") as sessions:
        _busy()

    assert len(sessions) == 1
    session = sessions[0]
    assert isinstance(session, TachyonSession)
    assert session.duration > 0
    assert sum(len(ts) for _, ts in session.samples) > 0
    assert "_busy" in _funcnames(session)
    assert _thread_ids(session) == {threading.get_native_id()}


def test_profile_ctx_tachyon_ignores_other_threads():
    def other():
        _busy(0.3)

    thread = threading.Thread(target=other)
    thread.start()
    with profile_ctx("tachyon") as sessions:
        time.sleep(0.1)
    thread.join()

    assert "other" not in _funcnames(sessions[0])


def test_profile_ctx_tachyon_omits_stop_join():
    with profile_ctx("tachyon") as sessions:
        _busy()

    assert "TachyonSession.stop" not in _funcnames(sessions[0])


def test_render_tachyon_combines_sessions():
    sessions = []
    for _ in range(2):
        with profile_ctx("tachyon") as s:
            _busy()
        sessions += s

    src, style = render_tachyon(sessions)

    assert "Tachyon Profiler" in src
    assert "_busy" in src
    assert style == ""
    assert "getPreferredTheme = ()" not in src


def test_render_tachyon_no_samples():
    session = TachyonSession(interval_usec=10_000_000)
    session.start()
    session.stop()

    src, style = render_tachyon([session])

    assert "No samples were captured" in src
    assert style == ""


def test_profile_decorator_tachyon(tachyon_profiles):
    @profile("tachyon-test", engine="tachyon")
    def func():
        _busy()
        return 1

    assert func() == 1
    sessions = state._profiles[("tachyon-test", "tachyon")]
    assert len(sessions) == 1
    assert isinstance(sessions[0], TachyonSession)


def test_config_profiler_tachyon():
    with config.set(profiler="tachyon"):
        assert config.profiler == "tachyon"


@pytest.mark.parametrize("dark_theme", [True, False])
def test_render_tachyon_theme(dark_theme):
    with profile_ctx("tachyon") as sessions:
        _busy()

    src, _ = render_tachyon(sessions, dark_theme=dark_theme)

    theme = "dark" if dark_theme else "light"
    assert f"getPreferredTheme = () =&gt; &quot;{theme}&quot;;" in src


@pytest.mark.usefixtures("panel_ui")
def test_profiling_tabs_follow_dark_theme(tachyon_profiles):
    @profile("tachyon-test", engine="tachyon")
    def func():
        _busy()

    func()
    view = profiling_tabs(state, "^tachyon-test$")
    tabs = view[0]
    tabs.dark_theme = False
    assert "&quot;light&quot;" in tabs[0].object

    tabs.dark_theme = True
    assert "&quot;dark&quot;" in tabs[0].object


def test_profile_ctx_tachyon_trims_frames_below_caller():
    def caller():
        with profile_ctx("tachyon") as sessions:
            _busy()
        return sessions[0]

    session = caller()

    roots = {
        thread.frame_info[-1].funcname
        for stack, _ in session.samples
        for interp in stack
        for thread in interp.threads
    }
    assert roots == {caller.__qualname__}


def _tachyon_threads():
    return [t for t in threading.enumerate() if t.name == "panel-tachyon"]


def test_profile_ctx_tachyon_stops_on_exception():
    with pytest.raises(ValueError):
        with profile_ctx("tachyon"):
            raise ValueError

    assert _tachyon_threads() == []


def test_profile_decorator_tachyon_stops_on_exception(tachyon_profiles):
    @profile("tachyon-test", engine="tachyon")
    def func():
        raise ValueError

    with pytest.raises(ValueError):
        func()

    assert _tachyon_threads() == []


@pytest.mark.usefixtures("panel_ui")
def test_get_profiles_iframe_is_block(tachyon_profiles):
    # An inline iframe leaves a line-box gap below it that overflows the tab panel.
    with profile_ctx("tachyon") as sessions:
        _busy()

    [(name, html)] = get_profiles({("tachyon-test", "tachyon"): sessions})

    assert name == "tachyon-test"
    assert 'style="display: block;' in html.object
