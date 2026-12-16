import threading

from cProfile import Profile

from panel.io.profile import profile_ctx


def test_profile_ctx_snakeviz_concurrent_threads_take_turns():
    """cProfile allows one active profiler per process, so a second thread waits instead of raising."""
    entered, release = threading.Event(), threading.Event()
    results = {}

    def first():
        with profile_ctx('snakeviz') as sessions:
            entered.set()
            release.wait(5)
        results['first'] = sessions

    def second():
        try:
            with profile_ctx('snakeviz') as sessions:
                pass
        except Exception as e:
            results['second'] = e
        else:
            results['second'] = sessions

    t1 = threading.Thread(target=first)
    t1.start()
    assert entered.wait(5)
    t2 = threading.Thread(target=second)
    t2.start()
    t2.join(0.3)
    finished_early = not t2.is_alive()
    release.set()
    t1.join(5)
    t2.join(5)

    assert not finished_early
    assert isinstance(results['second'], list), results['second']
    assert [type(s) for s in results['first']] == [Profile]
    assert [type(s) for s in results['second']] == [Profile]
