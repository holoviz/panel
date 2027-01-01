import tracemalloc

import pytest

from panel.io.cache import _cleanup_cache


@pytest.mark.parametrize('access_times, victim', [([3, 1, 2], 1), ([1, 1, 1], 2)])
def test_disk_lru_eviction_order(tmp_path, access_times, victim):
    diskcache = pytest.importorskip('diskcache')
    store = diskcache.Index(str(tmp_path))
    try:
        for key, accessed in enumerate(access_times):
            store[key] = (f'value-{key}', 0, 0, accessed)
        _cleanup_cache(store, 'lru', len(store), 4)
        assert set(store) == set(range(3)) - {victim}
    finally:
        store.cache.close()


def test_lru_eviction_does_not_retain_all_payloads():
    class LazyStore:
        def __init__(self):
            self.keys = list(range(12))

        def __len__(self):
            return len(self.keys)

        def __delitem__(self, key):
            self.keys.remove(key)

        def items(self):
            for key in self.keys:
                yield key, (bytearray(1024 * 1024), 0, 0, key)

    if tracemalloc.is_tracing():
        pytest.skip('tracemalloc is already tracing, measuring peak memory would interfere with it')
    store = LazyStore()
    tracemalloc.start()
    try:
        _cleanup_cache(store, 'lru', len(store), 20)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert store.keys == list(range(1, 12))
    assert peak < 4 * 1024 * 1024
