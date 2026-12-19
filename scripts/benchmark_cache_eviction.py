"""Compare disk LRU eviction memory with a materialized reference scan."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
import tracemalloc

from pathlib import Path

import diskcache

import panel

from panel.io.cache import _cleanup_cache


def materialized_lru(store):
    key = min(reversed(list(store.items())), key=lambda item: item[1][3])[0]
    del store[key]


def streaming_lru(store):
    _cleanup_cache(store, 'lru', len(store), 0)


def measure(store, evict, entries, payload_bytes, repeats):
    samples, peaks = [], []
    payload = b'x' * payload_bytes
    for _ in range(repeats):
        store.clear()
        for key in range(entries):
            store[key] = (payload, 0, 0, key)
        tracemalloc.start()
        try:
            start = time.perf_counter()
            evict(store)
            samples.append(time.perf_counter() - start)
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        assert len(store) == entries - 1 and 0 not in store
    return {'median_seconds': statistics.median(samples), 'peak_bytes': max(peaks)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--entries', type=int, nargs='+', default=[16, 64])
    parser.add_argument('--payload-kib', type=int, default=256)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if min(*args.entries, args.payload_kib, args.repeats) < 1:
        parser.error('sizes and repeats must be positive')
    results = []
    with tempfile.TemporaryDirectory() as directory:
        store = diskcache.Index(directory)
        try:
            for entries in args.entries:
                results.append({
                    'entries': entries,
                    'payload_bytes': args.payload_kib * 1024,
                    'reference': measure(store, materialized_lru, entries, args.payload_kib * 1024, args.repeats),
                    'current': measure(store, streaming_lru, entries, args.payload_kib * 1024, args.repeats),
                })
        finally:
            store.cache.close()
    report = {
        'python': platform.python_version(), 'platform': platform.platform(),
        'panel': panel.__version__, 'repeats': args.repeats,
        'note': 'Local disk measurements with tracemalloc enabled; not a CI timing threshold.',
        'results': results,
    }
    output = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(output + '\n', encoding='utf-8')
    print(output)  # noqa: T201


if __name__ == '__main__':
    main()
