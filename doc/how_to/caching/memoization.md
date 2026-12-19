# Automatically Cache

This guide addresses how to use the `panel.cache` decorator to memoize (i.e., cache the output of) functions automatically.

---

The `pn.cache` decorator provides an easy way to cache the outputs of a function depending on its inputs and/ or Parameter dependencies (i.e., `memoization`).

If you've ever used the Python `@lru_cache` decorator, you will be familiar with this concept. However, the `pn.cache` functions support additional cache `policy`s apart from LRU (least-recently used), including `LFU` (least-frequently-used) and 'FIFO' (first-in-first-out). This means that if the specified number of `max_items` is reached, Panel will automatically evict items from the cache based on this `policy`. Additionally, items can be deleted from the cache based on a `ttl` (time-to-live) value given in seconds.

## Caching Functions

The `pn.cache` decorator can easily be combined with the different Panel APIs, including `pn.bind` and `pn.depends`, providing a powerful way to speed up your applications.

```python
@pn.cache(max_items=10, policy='LRU')
def load_data(path):
    return ... # Load some data
```

Once you have decorated your function with `pn.cache`, any call to `load_data` will be cached in memory until the `max_items` value is reached (i.e., you have loaded 10 different `path` values). At that point, the `policy` will determine which item is evicted.

The `pn.cache` decorator can easily be combined with `pn.bind` to speed up the rendering of your reactive components:

```{pyodide}
import pandas as pd
import panel as pn

pn.extension('tabulator')

DATASETS = {
    'Penguins': 'https://raw.githubusercontent.com/mwaskom/seaborn-data/master/penguins.csv',
    'Diamonds': 'https://raw.githubusercontent.com/mwaskom/seaborn-data/master/diamonds.csv',
    'Titanic': 'https://raw.githubusercontent.com/mwaskom/seaborn-data/master/titanic.csv',
    'MPG': 'https://raw.githubusercontent.com/mwaskom/seaborn-data/master/mpg.csv'
}

select = pn.ui.Select(options=DATASETS)

@pn.cache
def fetch_data(url):
    return pd.read_csv(url)

pn.ui.Column(select, pn.bind(pn.ui.Tabulator, pn.bind(fetch_data, select), page_size=10))
```

## Disabling Caching

Set `max_items=0` to call the function on every invocation without caching its
result. This lets an application use a cache size from configuration, including
zero, without replacing its decorators:

```python
@pn.cache(max_items=0)
def load_data(path):
    return pd.read_csv(path)
```

Disabled calls skip argument hashing and do not create memory cache entries or
disk cache directories. Async functions remain awaitable and `.clear()` remains
available. The size must be a non-negative integer, or `None` for an unlimited
cache. The setting is chosen when the function is decorated.

## Caching Functions with Dependencies

The `pn.cache` decorator can easily be combined with `pn.depends` to speed up the rendering of your reactive components:

```{pyodide}
select = pn.ui.Select(options=DATASETS)

@pn.cache
@pn.depends(select)
def fetch_data(url):
    return pd.read_csv(url)

pn.ui.Column(select, pn.ui.Tabulator(fetch_data, page_size=10))
```

## Caching Methods with Dependencies

```{pyodide}
import param

class DataExplorer(pn.viewable.Viewer):
    dataset = param.Selector(objects=DATASETS)

    @pn.cache
    @param.depends("dataset")
    def fetch_data(self):
        return pd.read_csv(self.dataset)

    def __panel__(self):
        return pn.ui.Column(self.param.dataset, pn.ui.Tabulator(self.fetch_data, page_size=10))

DataExplorer().servable()
```

## Disk Caching

Disk backed caching persists cached results across server restarts, making it ideal for expensive operations like data loading or model inference.

### Prerequisites

First, install the [`diskcache`](https://grantjenks.com/docs/diskcache/) library:

```bash
pip install diskcache
```

### Basic Disk Caching

To enable disk caching, set `to_disk=True` when decorating your function:

```{pyodide}
import panel as pn
import time
from datetime import datetime

@pn.cache(to_disk=True)
def expensive_computation(n):
    # Simulate expensive operation
    time.sleep(2)
    return datetime.now()

# First call takes 2 seconds
result1 = expensive_computation(5)

# Subsequent calls are instant, even after server restart
result2 = expensive_computation(5)

pn.ui.Column(result1, result2).servable()
```

By default, cached values are stored in a `./cache` directory relative to your application.

### Configuring the Cache Path

You can customize where cached values are stored in three ways:

**1. Inline configuration:**

```python
@pn.cache(to_disk=True, cache_path='./cache1')
def expensive_computation(n):
    ...
```

**2. Global configuration with `pn.extension`:**

```python
pn.extension(cache_path='./cache2')
```

**3. Direct configuration:**

```python
pn.config.cache_path = './cache3'
```

## Clearing the Cache

Call `load_data.clear()` to clear the results cached by `load_data`. By default, all sessions share those results.

With `per_session=True`, `load_data.clear()` clears only the current document's results. If you call it without a current document, for example from a background thread, it clears only results cached without a document.

To clear the results of **all** functions decorated with `pn.cache` across all sessions in the current process, call `pn.state.clear_caches()`.

## Per-session Caching

By default, any functions decorated or wrapped with `pn.cache` will use a global cache that will be reused across multiple sessions, i.e., multiple users visiting your app will all share the same cache. If instead, you want a session-local cache that only reuses cached outputs for the duration of each visit to your application, you can set `pn.cache(..., per_session=True)`.

## How Arguments Are Hashed

`pn.cache` looks up a result by hashing the arguments of the call, so the cost of a cache hit scales with the size of the arguments: hashing a million row DataFrame takes tens of milliseconds on every call, whether it hits or misses. Three consequences are worth knowing about.

**Large inputs are hashed approximately.** DataFrames and Series with 100,000 or more rows, and arrays with 100,000 or more elements, are hashed from a fixed pseudo-random sample of 100,000 rows rather than from all of the data. A difference confined to the rows that were not sampled is therefore invisible, and the call returns the result cached for the earlier input. Set `approximate=False` to hash all of the data instead, at the cost of a full pass over it on every call:

```python
@pn.cache(approximate=False)
def process(df):
    ...
```

If even that is too expensive, hash the input by something cheap that you control:

```python
@pn.cache(hash_funcs={pd.DataFrame: lambda df: str(df.attrs['version']).encode()})
def process(df):
    ...
```

**Arguments must not be mutated in place.** Once a result has been cached, mutating an argument and calling again may hash the same and return the earlier result. Pass a new object instead of modifying one that has already been used for a cached call.

**Results are shared, not copied.** Every hit hands out the very same object, so mutating a returned value changes what later calls see:

```python
@pn.cache
def load_data(path):
    return pd.read_csv(path)

df = load_data('data.csv')
df['new'] = 1        # this column is now in the cached result
```

Treat cached results as read-only, and copy them if you need to modify them, e.g. `load_data('data.csv').copy()`.

## Related Resources

- [Manually Cache](./manual.md)
