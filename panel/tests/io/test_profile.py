import threading

from concurrent.futures import ThreadPoolExecutor, wait
from cProfile import Profile

from panel.io.profile import profile_ctx


def test_profile_ctx_snakeviz_concurrent_threads_take_turns():
    """cProfile allows one active profiler per process, so a second thread waits instead of raising."""
    started = threading.Event()

    def profile_worker():
        started.set()
        with profile_ctx('snakeviz') as sessions:
            pass
        return sessions

    with ThreadPoolExecutor(max_workers=1) as pool:
        with profile_ctx('snakeviz') as first:
            second = pool.submit(profile_worker)
            assert started.wait(5)
            finished_early, _ = wait([second], timeout=0.3)
        sessions = second.result(timeout=5)

    assert not finished_early
    assert [type(s) for s in first] == [Profile]
    assert [type(s) for s in sessions] == [Profile]
