import inspect

import pytest

from panel.io.cache import cache
from panel.io.state import state


@pytest.mark.parametrize('size', [-1, -10, 1.5, '2'])
def test_cache_rejects_invalid_size(size):
    with pytest.raises(ValueError, match='max_items'):
        cache(max_items=size)


@pytest.mark.parametrize('to_disk', [False, True])
def test_cache_disabled(to_disk, tmp_path):
    calls = []
    directory = tmp_path / 'cache'
    before = dict(state._memoize_cache)

    def reject_hash(value):
        raise AssertionError('Disabled calls must not hash their arguments')

    @cache(max_items=0, to_disk=to_disk, cache_path=directory, hash_funcs={int: reject_hash})
    def compute(value):
        calls.append(value)
        return len(calls)

    assert compute(1) == 1
    assert compute(1) == 2
    compute.clear()
    assert compute(1) == 3
    assert state._memoize_cache == before
    assert not directory.exists()


async def test_async_cache_disabled():
    calls = []

    @cache(max_items=0)
    async def compute(value):
        calls.append(value)
        return len(calls)

    assert inspect.iscoroutinefunction(compute)
    assert await compute(1) == 1
    assert await compute(1) == 2
    compute.clear()
    assert await compute(1) == 3


def test_cache_disabled_preserves_exception():
    @cache(max_items=0)
    def fail():
        raise LookupError('original error')

    with pytest.raises(LookupError, match='original error'):
        fail()
