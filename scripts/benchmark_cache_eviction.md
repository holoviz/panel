# Disk LRU eviction benchmark

Run from a development checkout with Panel and its existing optional `diskcache`
dependency installed:

```bash
python scripts/benchmark_cache_eviction.py --entries 16 64 --payload-kib 256 --repeats 5 --output eviction.json
```

The benchmark populates a real `diskcache.Index` before measuring the removal of
one entry. The reference materializes the complete item list, as upstream main
`2f6ef2517` did. The current path calls Panel's `_cleanup_cache` directly. Both
paths must remove the same least recently used entry. Setup and serialization
are outside the measured interval; disk reads, deserialization and deletion are
inside it. Tracemalloc is enabled for both paths. Results depend on disk caches,
the machine, and payload sizes; they are not CI timing thresholds.

On Windows 11 / Python 3.13.1 / diskcache 5.6.4, three repetitions with 64 entries
of 256 KiB each measured 16,822,091 peak traced bytes for the reference and
558,445 bytes for the streaming implementation. Median elapsed times were
1.483 s and 1.410 s respectively. This demonstrates lower temporary allocation
during eviction, rather than a guaranteed application speedup. In-memory dict
LRU keeps its existing constant-time eviction path.

The regression tests cover victim selection, tied access times, and peak payload
retention without depending on a wall-clock performance threshold:

```bash
python -m pytest panel/tests/io/test_cache.py panel/tests/io/test_cache_eviction.py
```
