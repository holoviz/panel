import asyncio
import datetime as dt
import decimal
import enum
import fractions
import functools
import gc
import io
import ipaddress
import math
import pathlib
import sys
import threading
import time
import uuid
import weakref

from collections import Counter, deque, namedtuple
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import pandas as pd
import param
import pytest
import requests

from bokeh.document import Document

try:
    import diskcache
except Exception:
    diskcache = None
diskcache_available = pytest.mark.skipif(diskcache is None, reason="requires diskcache")

from panel.config import config
from panel.io.cache import (
    _HASH_MAP, _generate_hash, _get_fqn, cache, compute_hash, is_equal,
)
from panel.io.document import MockSessionContext
from panel.io.state import set_curdoc, state
from panel.tests.util import serve_and_wait

# panel.io.cache resolves to the cache function, not the module
cache_module = sys.modules[cache.__module__]

################
# Test hashing #
################

def hashes_equal(v1, v2):
    a, b = _generate_hash(v1), _generate_hash(v2)
    return a == b

def test_str_hash():
    assert hashes_equal('foo', 'foo')
    assert not hashes_equal('foo', 'bar')

def test_int_hash():
    assert hashes_equal(12, 12)
    assert not hashes_equal(1, 2)

def test_float_hash():
    assert hashes_equal(3.14, 3.14)
    assert not hashes_equal(1.2, 3.14)


@pytest.mark.parametrize('first, second', [(-1.0, -2.0), (1.0, float(2**61))])
def test_cache_float_hash_collision(first, second):
    assert hash(first) == hash(second)
    assert not hashes_equal(first, second)

    @cache
    def identity(value):
        return value

    assert identity(first) == first
    assert identity(second) == second


def test_cache_float_signed_zero():
    assert not hashes_equal(0.0, -0.0)

    @cache
    def sign(value):
        return math.copysign(1, value[0])

    assert sign((0.0,)) == 1
    assert sign((-0.0,)) == -1


def test_bool_hash():
    assert hashes_equal(True, True)
    assert hashes_equal(False, False)
    assert not hashes_equal(True, False)

def test_none_hash():
    assert hashes_equal(None, None)
    assert not hashes_equal(None, False)

def test_object_hash():
    obj1, obj2 = object(), object()
    assert hashes_equal(obj1, obj1)
    assert not hashes_equal(obj1, obj2)

def test_bytes_hash():
    assert hashes_equal(b'0', b'0')
    assert not hashes_equal(b'0', b'1')

def test_date_hash():
    assert hashes_equal(dt.date(1988, 4, 14), dt.date(1988, 4, 14))
    assert not hashes_equal(dt.date(1988, 4, 14), dt.date(1988, 4, 15))

def test_datetime_hash():
    assert hashes_equal(dt.datetime(1988, 4, 14, 12, 3, 2, 1), dt.datetime(1988, 4, 14, 12, 3, 2, 1))
    assert not hashes_equal(dt.datetime(1988, 4, 14, 12, 3, 2, 1), dt.datetime(1988, 4, 14, 12, 3, 2, 2))

def test_list_hash():
    assert hashes_equal([0], [0])
    assert hashes_equal(['a', ['b']], ['a', ['b']])
    assert not hashes_equal([0], [1])
    assert not hashes_equal(['a', ['b']], ['a', ['c']])

def test_flat_container_hash_distinguishes_types():
    assert not hashes_equal([1], [True])
    assert not hashes_equal([1], [1.0])
    assert not hashes_equal(['1'], [b'1'])
    assert not hashes_equal([0.0], [-0.0])
    assert not hashes_equal([None], [0])
    assert not hashes_equal([1], (1,))
    assert not hashes_equal({'a': 1}, {'a': True})
    assert not hashes_equal({1: 'a'}, {True: 'a'})
    assert not hashes_equal([1, 2], [1, [2]])
    assert hashes_equal({'a': 1, 'b': 2}, {'a': 1, 'b': 2})
    assert not hashes_equal({'a': 1, 'b': 2}, {'b': 2, 'a': 1})

def test_flat_container_hash_subclasses_not_treated_as_natives():
    class Name(str):
        pass

    Point = namedtuple('Point', ['x'])
    assert not hashes_equal(['a'], [Name('a')])
    assert not hashes_equal((1,), Point(1))

def test_custom_scalar_hash_func_applies_inside_containers():
    def f(a):
        return a

    same = {int: lambda obj: b'int'}
    assert compute_hash(f, same, ([1, 2],), {}) == compute_hash(f, same, ([3, 4],), {})
    assert compute_hash(f, same, ({'a': 1},), {}) == compute_hash(f, same, ({'a': 2},), {})
    assert compute_hash(f, {}, ([1, 2],), {}) != compute_hash(f, {}, ([3, 4],), {})

def test_hash_funcs_exact_type_overrides_named_default():
    # The docs recommend hashing frames by a version, which must take
    # precedence over the default registered under the type's name
    df = pd.DataFrame({'a': [1]})
    df.attrs['version'] = 1
    other = pd.DataFrame({'a': [2]})
    other.attrs['version'] = 1
    calls = []

    @cache(hash_funcs={pd.DataFrame: lambda df: str(df.attrs['version']).encode()})
    def process(df):
        calls.append(1)
        return len(df)

    assert process(df) == 1
    assert process(other) == 1
    assert len(calls) == 1

def test_hash_funcs_registered_directly_apply_immediately():
    class Versioned:
        def __init__(self, version):
            self.version = version

    a, b = Versioned(1), Versioned(1)
    assert not hashes_equal(a, b)
    cache_module._hash_funcs[Versioned] = lambda obj: str(obj.version).encode()
    try:
        assert hashes_equal(a, b)
        assert not hashes_equal(a, Versioned(2))
    finally:
        del cache_module._hash_funcs[Versioned]
    assert not hashes_equal(a, b)

class _Blocking:

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def hash(self, obj):
        self.entered.set()
        assert self.release.wait(5)
        return b'blocking'


def _hash_in_thread(blocking, hash_funcs):
    thread = threading.Thread(
        target=compute_hash, args=(function_with_args, {**hash_funcs, _Blocking: blocking.hash}, (blocking,), {})
    )
    thread.start()
    assert blocking.entered.wait(5)
    return thread


def test_hash_funcs_do_not_apply_to_other_threads():
    blocking = _Blocking()
    thread = _hash_in_thread(blocking, {str: lambda obj: b'same'})
    try:
        # Hashed in another thread while the custom hash functions are in use
        assert not hashes_equal('a', 'b')
    finally:
        blocking.release.set()
        thread.join(5)


def test_hash_funcs_of_overlapping_calls_are_not_left_installed():
    registry = dict(cache_module._hash_funcs)
    first, second = _Blocking(), _Blocking()
    try:
        first_thread = _hash_in_thread(first, {str: lambda obj: b'first'})
        second_thread = _hash_in_thread(second, {str: lambda obj: b'second'})
        first.release.set()
        first_thread.join(5)
        second.release.set()
        second_thread.join(5)

        assert cache_module._hash_funcs == registry
        assert not hashes_equal('a', 'b')
    finally:
        first.release.set()
        second.release.set()
        cache_module._hash_funcs.replace(registry)


def test_hash_funcs_of_outer_call_do_not_apply_to_nested_call():
    hash_funcs = {str: lambda obj: b'same'}
    with cache_module._hash_context(hash_funcs):
        assert hashes_equal('a', 'b')
        assert compute_hash(function_with_args, {}, ('a',), {}) != compute_hash(function_with_args, {}, ('b',), {})


def test_nested_cache_hashes_same_container_independently():
    """An outer hasher's argument is not a cycle in a nested cache lookup."""
    _HASH_MAP.clear()

    @cache
    def total(items):
        return sum(items)

    @cache
    def largest(items):
        return max(items)

    def hash_list(items):
        return str(total(items)).encode()

    rules = {list: hash_list, int: lambda n: b'same'}
    first = compute_hash(len, rules, ([1, 2],), {})
    second = compute_hash(len, rules, ([3, 4],), {})
    assert largest([1, 2]) == 2
    assert largest([3, 4]) == 4
    assert first != second


def test_nested_cache_uses_distinct_function_keys():
    class Item:
        pass

    calls = []

    @cache
    def alpha(x):
        calls.append('a')
        return 'a'

    @cache
    def beta(x):
        calls.append('b')
        return 'b'

    results = []

    def hash_item(item):
        results.append((alpha(1), beta(1)))
        return b'item'

    @cache(hash_funcs={str: lambda s: b'same', Item: hash_item})
    def outer(item):
        return item

    outer(Item())
    assert results == [('a', 'b')]
    assert (alpha(1), beta(1)) == ('a', 'b')
    assert calls == ['a', 'b']


def test_hash_func_lookup_not_memoized_for_instance_dependent_matches():
    # Dataclass instances are matched by a predicate, which may depend
    # on the instance rather than its type
    assert hashes_equal(_Point(1), _Point(1))
    assert not hashes_equal(_Point(1), _Point(2))
    assert _Point not in cache_module._DEFAULT_TABLES.func_cache
    _generate_hash([1])
    assert cache_module._DEFAULT_TABLES.func_cache[list] is cache_module._container_hash

def test_list_hash_recursive():
    # Recursion
    l = [0]
    l.append(l)
    assert hashes_equal(list(l), list(l))

def test_tuple_hash():
    assert hashes_equal((0,), (0,))
    assert hashes_equal(('a', ('b',)), ('a', ('b',)))
    assert not hashes_equal((0,), (1,))
    assert not hashes_equal(('a', ('b',)), ('a', ('c',)))

def test_dict_hash():
    assert hashes_equal({'a': 0}, {'a': 0})
    assert hashes_equal({'a': {'b': 0}}, {'a': {'b': 0}})
    assert not hashes_equal({'a': 0}, {'b': 0})
    assert not hashes_equal({'a': 0}, {'a': 1})
    assert not hashes_equal({'a': {'b': 0}}, {'a': {'b': 1}})

def test_dict_hash_recursive():
    d = {'a': {}}
    d['a'] = d
    assert hashes_equal(dict(d), dict(d))


@pytest.mark.parametrize('container_type', [list, dict])
def test_cache_recursive_container(container_type):
    value = container_type()
    if container_type is list:
        value.append(value)
    else:
        value['self'] = value

    calls = []

    @cache
    def size(value):
        calls.append(None)
        return len(value)

    assert size(value) == 1
    assert size(value) == 1
    assert len(calls) == 1

    if container_type is list:
        value.append(0)
    else:
        value['other'] = 0

    assert size(value) == 2
    assert len(calls) == 2


def test_cache_recursive_container_distinct_ancestors():
    to_root = [0, [1]]
    to_root[1].append(to_root)
    to_inner = [0, [1]]
    to_inner[1].append(to_inner[1])

    assert not hashes_equal(to_root, to_inner)

    @cache
    def deref(value):
        return value[1][1][0]

    assert deref(to_root) == 0
    assert deref(to_inner) == 1


def test_stringio_hash():
    sio1, sio2 = io.StringIO(), io.StringIO()
    sio1.write('foo')
    sio2.write('foo')
    sio1.seek(0)
    sio2.seek(0)
    assert hashes_equal(sio1, sio2)
    sio3 = io.StringIO()
    sio3.write('bar')
    sio3.seek(0)
    assert not hashes_equal(sio1, sio3)

def test_bytesio_hash():
    bio1, bio2 = io.BytesIO(), io.BytesIO()
    bio1.write(b'foo')
    bio2.write(b'foo')
    bio1.seek(0)
    bio2.seek(0)
    assert hashes_equal(bio1, bio2)
    bio3 = io.BytesIO()
    bio3.write(b'bar')
    bio3.seek(0)
    assert not hashes_equal(bio1, bio3)

def test_pathlib_hash():
    assert hashes_equal(pathlib.Path('./'), pathlib.Path('./'))
    assert not hashes_equal(pathlib.Path('./'), pathlib.Path('../'))

def test_ndarray_hash():
    assert hashes_equal(np.array([0, 1, 2]), np.array([0, 1, 2]))
    assert not hashes_equal(
        np.array([0, 1, 2], dtype='uint32'),
        np.array([0, 1, 2], dtype='float64')
    )
    assert not hashes_equal(
        np.array([0, 1, 2]),
        np.array([2, 1, 0])
    )

def test_ndarray_hash_dtype():
    # Same bytes, different dtype
    assert not hashes_equal(
        np.array([0, 1, 2], dtype='int64'),
        np.array([0, 1, 2], dtype='uint64')
    )

def test_ndarray_hash_object_dtype():
    def names(*values):
        # Built at runtime, so that equal strings are different objects
        return np.array([''.join(v) for v in values], dtype=object)

    assert hashes_equal(names('ab', 'cd'), names('ab', 'cd'))
    assert not hashes_equal(names('ab', 'cd'), names('ab', 'ce'))
    assert not hashes_equal(np.array([1], dtype=object), np.array(['1'], dtype=object))

def test_numpy_scalar_hash_dtype():
    assert hashes_equal(np.datetime64(1, 'D'), np.datetime64(1, 'D'))
    assert not hashes_equal(np.datetime64(1, 'D'), np.datetime64(1, 's'))
    assert not hashes_equal(np.timedelta64(1, 'D'), np.timedelta64(1, 'h'))
    assert not hashes_equal(np.int32(-1), np.uint32(2**32 - 1))

def test_dataframe_hash():
    data = {
        "A": [0.0, 1.0, 2.0, 3.0, 4.0],
        "B": [0.0, 1.0, 0.0, 1.0, 0.0],
        "C": ["foo1", "foo2", "foo3", "foo4", "foo5"],
        "D": pd.bdate_range("1/1/2009", periods=5),
    }
    df1, df2 = pd.DataFrame(data), pd.DataFrame(data)
    assert hashes_equal(df1, df2)
    df2['A'] = df2['A'].values[::-1]
    assert not hashes_equal(df1, df2)

@pytest.mark.parametrize('rows', [10, 100_001])
def test_dataframe_hash_row_order(rows):
    # Reductions over the per-row hashes must be order sensitive,
    # including above the size at which the frame is sampled
    df = pd.DataFrame({'a': np.arange(rows)})
    assert not hashes_equal(df, df.iloc[::-1])
    assert not hashes_equal(df, df.iloc[::-1].reset_index(drop=True))

def test_dataframe_hash_dtype():
    df1 = pd.DataFrame({'a': np.array([0, 1, 2], dtype='int64')})
    df2 = pd.DataFrame({'a': np.array([0, 1, 2], dtype='float64')})
    assert not hashes_equal(df1, df2)

def test_dataframe_hash_column_order():
    data = {'a': [0, 1], 'b': [2, 3]}
    df = pd.DataFrame(data)
    assert not hashes_equal(df, df[['b', 'a']])

def test_series_hash():
    series1 = pd.Series([0.0, 1.0, 2.0, 3.0, 4.0])
    series2 = series1.copy()
    assert hashes_equal(series1, series2)
    series2.iloc[0] = 3.14
    assert not hashes_equal(series1, series2)

def test_series_hash_row_order():
    series = pd.Series([0.0, 1.0, 2.0, 3.0, 4.0])
    assert not hashes_equal(series, series.iloc[::-1])

def test_series_hash_name():
    series = pd.Series([0.0, 1.0])
    assert not hashes_equal(series, series.rename('a'))

@pytest.mark.parametrize('index', [
    pd.RangeIndex(2, name='b'),
    pd.Index([0.0, 1.0], name='a'),
    pd.MultiIndex.from_tuples([(0, 0), (0, 1)], names=['a', 'b']),
], ids=['name', 'dtype', 'levels'])
def test_pandas_hash_index_labels(index):
    df = pd.DataFrame([[1, 2], [3, 4]], index=pd.RangeIndex(2, name='a'))
    changed = df.set_axis(index)
    renamed = changed.rename_axis([f'{name}2' for name in index.names])
    for other in (changed, renamed):
        assert hashes_equal(other, other.copy())
        assert not hashes_equal(df, other)
        assert not hashes_equal(df[0], other[0])
        assert not hashes_equal(df.T, other.T)
    assert not hashes_equal(changed, renamed)

def test_pandas_hash_category_order():
    first, second = (
        pd.Series(pd.Categorical(['a', 'b'], categories=categories))
        for categories in (['a', 'b'], ['b', 'a'])
    )
    assert hashes_equal(first, first.copy())
    assert not hashes_equal(first, second)
    assert not hashes_equal(first, first.cat.as_ordered())
    assert not hashes_equal(first.to_frame('x'), second.to_frame('x'))

@pytest.mark.parametrize('create', [
    lambda i: pd.RangeIndex(i, i + 2),
    lambda i: pd.date_range('2024-01-01', periods=i + 1),
    lambda i: pd.date_range('2024-01-01', periods=2, tz=['UTC', 'Asia/Tokyo'][i]),
    lambda i: pd.to_timedelta([i, 5], unit='D'),
    lambda i: pd.period_range('2024-01', periods=i + 1, freq='M'),
    lambda i: pd.interval_range(i, i + 2),
    lambda i: pd.CategoricalIndex(['a', 'b'][i:]),
    lambda i: pd.MultiIndex.from_tuples([('a', i), ('b', 1)]),
    lambda i: pd.MultiIndex.from_tuples([('a', 1)], names=['x', f'y{i}']),
    lambda i: pd.Categorical(['a', 'b'][i:]),
    lambda i: pd.array([i, None], dtype='Int64'),
    lambda i: pd.Series([f'a{i}', 'b'], dtype='string').unique(),
    lambda i: pd.Interval(i, 5),
    lambda i: pd.Period('2024-01', freq=['M', 'D'][i]),
], ids=[
    'range', 'datetime', 'timezone', 'timedelta', 'period_index', 'interval_index',
    'categorical_index', 'multi', 'multi_names', 'categorical', 'masked', 'string',
    'interval', 'period',
])
def test_pandas_hash_by_value(create):
    assert hashes_equal(create(0), create(0))
    assert not hashes_equal(create(0), create(1))

def test_pandas_hash_distinguishes_types():
    values = [
        pd.Series(['a']).astype('category'), pd.Categorical(['a']),
        pd.CategoricalIndex(['a']), pd.Series([0, 1]), pd.Index([0, 1]),
        pd.RangeIndex(2), range(2), slice(0, 2, 1),
    ]
    assert len({_generate_hash(value) for value in values}) == len(values)

def test_custom_index_hash_func_applies_to_subclasses():
    calls = []

    @cache(hash_funcs={pd.Index: lambda index: b'index'})
    def length(index):
        calls.append(index)
        return len(index)

    assert length(pd.date_range('2024-01-01', periods=2)) == 2
    assert length(pd.date_range('2024-01-01', periods=3)) == 2
    assert len(calls) == 1

def test_polars_dataframe_hash():
    pl = pytest.importorskip("polars")
    data = {
        "A": [0.0, 1.0, 2.0, 3.0, 4.0],
        "B": [0.0, 1.0, 0.0, 1.0, 0.0],
        "C": ["foo1", "foo2", "foo3", "foo4", "foo5"],
    }
    # DataFrame
    df1, df2 = pl.DataFrame(data), pl.DataFrame(data)
    assert hashes_equal(df1, df2)
    df2 = df2.with_columns(A=pl.col("A").sort(descending=True))
    assert not hashes_equal(df1, df2)

    # Lazy DataFrame
    df1, df2 = pl.LazyFrame(data), pl.LazyFrame(data)
    assert hashes_equal(df1, df2)
    df2 = df2.with_columns(A=pl.col("A").sort(descending=True))
    assert not hashes_equal(df1, df2)

def test_polars_series_hash():
    pl = pytest.importorskip("polars")
    ser1 = pl.Series([0.0, 1.0, 2.0, 3.0, 4.0])
    ser2 = ser1.clone()

    assert hashes_equal(ser1, ser2)
    ser2 = ser2.replace(0.0, 3.14)
    assert not hashes_equal(ser1, ser2)

def test_polars_dataframe_hash_row_order():
    pl = pytest.importorskip("polars")
    data = {"A": [0.0, 1.0, 2.0], "B": ["foo1", "foo2", "foo3"]}
    df = pl.DataFrame(data)
    assert not hashes_equal(df, df.reverse())
    ldf = pl.LazyFrame(data)
    assert not hashes_equal(ldf, ldf.reverse())

def test_polars_dataframe_hash_dtype():
    pl = pytest.importorskip("polars")
    df1 = pl.DataFrame({"A": [0, 1, 2]}, schema={"A": pl.Int64})
    df2 = pl.DataFrame({"A": [0, 1, 2]}, schema={"A": pl.Int32})
    assert not hashes_equal(df1, df2)

def _arrow_objects(pa, values):
    array = pa.array(values)
    return {
        'Table': pa.table({'A': array}),
        'RecordBatch': pa.record_batch({'A': array}),
        'ChunkedArray': pa.chunked_array([array]),
        'Array': array,
        'Scalar': array[0],
    }

@pytest.mark.parametrize('kind', ['Table', 'RecordBatch', 'ChunkedArray', 'Array', 'Scalar'])
def test_arrow_hash(kind):
    pa = pytest.importorskip("pyarrow")
    obj = _arrow_objects(pa, [1, 2, None])[kind]
    assert hashes_equal(obj, _arrow_objects(pa, [1, 2, None])[kind])
    assert not hashes_equal(obj, _arrow_objects(pa, [3, 2, None])[kind])
    assert not hashes_equal(obj, _arrow_objects(pa, [1.0, 2.0, None])[kind])

def test_arrow_table_hash_row_order():
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"A": [0.0, 1.0, 2.0], "B": ["foo1", "foo2", "foo3"]})
    assert not hashes_equal(table, table.take([2, 1, 0]))

def test_arrow_table_hash_column_names():
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"A": [0, 1, 2]})
    assert not hashes_equal(table, table.rename_columns(["B"]))

def test_arrow_dictionary_hash():
    pa = pytest.importorskip("pyarrow")
    # The indices are the same, only the values they refer to differ
    arr1 = pa.array(["a", "b"]).dictionary_encode()
    arr2 = pa.array(["a", "c"]).dictionary_encode()
    assert arr1.indices == arr2.indices
    assert not hashes_equal(arr1, arr2)

@pytest.mark.parametrize('dtype', ['int64', 'string_view'])
def test_arrow_hash_large_table(dtype):
    pa = pytest.importorskip("pyarrow")
    values = pa.array(np.arange(100_000)).cast('string' if dtype == 'string_view' else dtype)
    table = pa.table({"A": pa.array(values.to_pylist(), dtype)})
    same = pa.table({"A": pa.array(values.to_pylist(), dtype)})
    assert hashes_equal(table, same)
    assert not hashes_equal(table, table.slice(1))
    assert not hashes_equal(table, pa.concat_tables([table.slice(50_000), table.slice(0, 50_000)]))

def test_arrow_hash_approximate():
    pa = pytest.importorskip("pyarrow")
    values = np.zeros(1_000_000)
    table = pa.table({"A": values})
    # One row that the sample does not include
    sampled = np.random.RandomState(0).randint(len(values), size=100_000)
    values = values.copy()
    values[np.setdiff1d(np.arange(len(values)), sampled)[0]] = 1
    changed = pa.table({"A": values})
    assert hashes_equal(table, changed)
    assert (
        compute_hash(None, None, (table,), {}, approximate=False) !=
        compute_hash(None, None, (changed,), {}, approximate=False)
    )

def test_arrow_custom_hash_func():
    pa = pytest.importorskip("pyarrow")

    @cache(hash_funcs={pa.Array: lambda arr: b'same'})
    def first(arr):
        return arr[0].as_py()

    assert first(pa.array([1])) == 1
    assert first(pa.array([2])) == 1

def test_cache_arrow_temporary_tables():
    pa = pytest.importorskip("pyarrow")

    @cache
    def to_list(table):
        return table["A"].to_pylist()

    # Each table is freed after the call, so its address may be reused
    assert [to_list(pa.table({"A": [i]})) for i in range(100)] == [[i] for i in range(100)]

def test_ufunc_hash():
    assert hashes_equal(np.absolute, np.absolute)
    assert not hashes_equal(np.sin, np.cos)

def test_builtin_hash():
    assert hashes_equal(max, max)
    assert not hashes_equal(max, min)

def test_module_hash():
    assert hashes_equal(np, np)
    assert not hashes_equal(np, io)

################
# Test caching #
################

OFFSET: dict[tuple, int] = {}

def function_with_args(a, b):
    global OFFSET
    offset = OFFSET.get((a, b), 0)
    result = a + b + offset
    OFFSET[(a, b)] = offset + 1
    return result

async def async_function_with_args(a, b):
    global OFFSET
    offset = OFFSET.get((a, b), 0)
    result = a + b + offset
    OFFSET[(a, b)] = offset + 1
    return result

def test_cache_with_args():
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args)
    assert fn(0, 0) == 0
    assert fn(0, 0) == 0

@pytest.mark.parametrize('module_name', [None, 'unregistered_cache_test', 'builtins'])
def test_cache_function_without_module_file(module_name):
    """Executed docs functions without a module file should cache independently."""
    functions = []
    for result in ('first', 'second'):
        namespace = {'cache': cache, 'result': result, 'calls': []}
        exec('def callback(value):\n    calls.append(value)\n    return result', namespace)
        namespace['callback'].__module__ = module_name
        functions.append((cache(namespace['callback']), namespace['calls']))

    for (fn, calls), expected in zip(functions, ('first', 'second')):
        assert fn(1) == expected
        assert fn(1) == expected
        assert calls == [1]

def test_cache_moduleless_function_identity_reuse(monkeypatch):
    """Moduleless callbacks must not share cached results if function IDs are reused."""
    monkeypatch.setattr(cache_module, 'id', lambda obj: 1 if callable(obj) else id(obj), raising=False)

    namespace = {'result': 'first'}
    exec('def callback(value):\n    return result', namespace)
    first = cache(namespace['callback'])
    assert first(1) == 'first'

    del first
    namespace = {'result': 'second'}
    exec('def callback(value):\n    return result', namespace)
    second = cache(namespace['callback'])
    assert second(1) == 'second'

@pytest.mark.asyncio
async def test_async_cache_with_args():
    global OFFSET
    OFFSET.clear()
    fn = cache(async_function_with_args)
    assert (await fn(0, 0)) == 0
    assert (await fn(0, 0)) == 0

def test_cache_with_kwargs():
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args)
    assert fn(a=0, b=0) == 0
    assert fn(a=0, b=0) == 0

@pytest.mark.parametrize('missing_lock', [False, True])
def test_cache_clear(missing_lock):
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args)
    assert fn(0, 0) == 0
    if missing_lock:
        cache_module._STORE_LOCKS.clear()
    fn.clear()
    assert fn(0, 0) == 1

def test_cache_clear_before_cached():
    # https://github.com/holoviz/panel/issues/5968
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args)
    fn.clear()

def test_per_session_cache(document):
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, per_session=True)
    with set_curdoc(document):
        assert fn(a=0, b=0) == 0
    assert fn(a=0, b=0) == 1
    with set_curdoc(document):
        assert fn(a=0, b=0) == 0
    assert fn(a=0, b=0) == 1

def test_per_session_cache_server(port):
    counts = Counter()

    @cache(per_session=True)
    def get_data():
        counts[state.curdoc] += 1
        return "Some data"

    def app():
        get_data()
        get_data()
        return

    serve_and_wait(app, port=port)

    requests.get(f"http://localhost:{port}/")
    requests.get(f"http://localhost:{port}/")

    assert list(counts.values()) == [1, 1]

@diskcache_available
def test_disk_cache(tmp_path):
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, to_disk=True, cache_path=tmp_path)

    assert fn(0, 0) == 0
    assert tmp_path.exists()
    assert list(tmp_path.glob('*'))
    assert fn(0, 0) == 0
    fn.clear()
    assert fn(0, 0) == 1

@diskcache_available
def test_disk_cache_global_default(tmp_path):
    global OFFSET
    OFFSET.clear()
    with config.set(cache_path=tmp_path):
        fn = cache(function_with_args, to_disk=True)

    assert fn(0, 0) == 0
    assert tmp_path.exists()
    assert list(tmp_path.glob('*'))
    assert fn(0, 0) == 0
    fn.clear()
    assert fn(0, 0) == 1

@pytest.mark.parametrize('to_disk', (True, False))
def test_cache_fifo(to_disk, tmp_path):
    if to_disk and diskcache is None:
        pytest.skip('requires diskcache')
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, max_items=2, policy='fifo', to_disk=to_disk, cache_path=tmp_path)
    assert fn(0, 0) == 0
    assert fn(0, 1) == 1
    assert fn(0, 0) == 0
    assert fn(0, 2) == 2 # (0, 0) should be evicted
    assert fn(0, 0) == 1

@pytest.mark.parametrize('to_disk', (True, False))
def test_cache_lfu(to_disk, tmp_path):
    if to_disk and diskcache is None:
        pytest.skip('requires diskcache')
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, max_items=2, policy='lfu', to_disk=to_disk, cache_path=tmp_path)
    assert fn(0, 0) == 0
    assert fn(0, 0) == 0
    assert fn(0, 1) == 1
    assert fn(0, 2) == 2 # (0, 1) should be evicted
    assert fn(0, 1) == 2

@pytest.mark.parametrize('to_disk', (True, False))
def test_cache_lru(to_disk, tmp_path):
    if to_disk and diskcache is None:
        pytest.skip('requires diskcache')
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, max_items=3, policy='lru', to_disk=to_disk, cache_path=tmp_path)
    assert fn(0, 0) == 0
    assert fn(0, 1) == 1
    assert fn(0, 2) == 2
    assert fn(0, 0) == 0
    assert fn(0, 3) == 3 # (0, 1) should be evicted
    assert fn(0, 0) == 0
    assert fn(0, 1) == 2

@pytest.mark.parametrize('to_disk', (True, False))
def test_cache_ttl(to_disk, tmp_path):
    if to_disk and diskcache is None:
        pytest.skip('requires diskcache')
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, ttl=0.1, to_disk=to_disk, cache_path=tmp_path)
    assert fn(0, 0) == 0
    time.sleep(0.2)
    assert fn(0, 0) == 1

def test_cache_ttl_expired_entries_never_returned(monkeypatch):
    # The sweep that frees expired entries runs once per ttl, an
    # expired entry must still never be returned in between
    clock = [0.0]
    monkeypatch.setattr(cache_module, '_TIME_FN', lambda: clock[0])
    calls = []

    @cache(ttl=10)
    def identity(value):
        calls.append(value)
        return value

    buckets = set(state._memoize_cache)
    identity(0)
    bucket, = (state._memoize_cache[k] for k in set(state._memoize_cache) - buckets)
    for value in range(1, 5):
        clock[0] = value
        identity(value)
    assert len(bucket) == 5

    clock[0] = 10
    assert identity(0) == 0
    assert len(calls) == 5

    clock[0] = 10.5
    assert identity(0) == 0
    assert len(calls) == 6
    # The sweep that ran found nothing else expired
    assert len(bucket) == 5

    clock[0] = 15
    assert identity(1) == 1
    assert len(calls) == 7
    # 2-4 have expired but linger until the next sweep
    assert len(bucket) == 5

    clock[0] = 21
    assert identity(0) == 0
    assert len(calls) == 8
    # Swept, only 0 and 1 remain
    assert len(bucket) == 2

def test_cache_ttl_with_max_items_evicts_expired_first(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cache_module, '_TIME_FN', lambda: clock[0])
    calls = []

    @cache(ttl=10, max_items=3, policy='lru')
    def identity(value):
        calls.append(value)
        return value

    identity(0)
    clock[0] = 5
    identity(1)
    clock[0] = 6
    identity(2)
    clock[0] = 10.5
    # Sweeps 0 and makes 1 the most recently used
    assert identity(1) == 1
    clock[0] = 11
    identity(3)
    clock[0] = 16
    # The cache is full, 1 has expired and 2 is the least recently
    # used: 1 must go rather than 2
    identity(4)
    assert identity(2) == 2
    assert calls == [0, 1, 2, 3, 4]
    assert identity(1) == 1
    assert calls == [0, 1, 2, 3, 4, 1]

def test_cache_lru_tracks_hits():
    global OFFSET
    OFFSET.clear()
    fn = cache(function_with_args, max_items=3, policy='lru')
    assert fn(0, 0) == 0
    assert fn(0, 1) == 1
    assert fn(0, 2) == 2
    assert fn(0, 1) == 1
    assert fn(0, 0) == 0
    assert fn(0, 3) == 3 # (0, 2) should be evicted
    assert fn(0, 0) == 0
    assert fn(0, 1) == 1
    assert fn(0, 2) == 3

def test_cache_decorations_with_different_settings_do_not_share(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cache_module, '_TIME_FN', lambda: clock[0])
    calls = []

    def identity(value):
        calls.append(value)
        return value

    plain = cache(identity)
    expiring = cache(identity, ttl=1)
    assert plain(1) == 1
    clock[0] = 2
    # A separate bucket, so this neither hits the plain entry nor
    # expires it
    assert expiring(1) == 1
    assert plain(1) == 1
    assert len(calls) == 2

@diskcache_available
def test_cache_to_disk_not_shadowed_by_memory_cache(tmp_path):
    def identity(value):
        return value

    in_memory = cache(identity)
    on_disk = cache(identity, to_disk=True, cache_path=tmp_path)
    in_memory(1)
    on_disk(1)
    assert list(tmp_path.glob('*'))

def test_cache_on_undecorated_parameterized_method():
    class Model(param.Parameterized):
        data = param.Parameter(default=1)
        executions = param.Integer(default=0)

        @cache
        def expensive_calculation(self, value):
            self.executions += 1
            return 2*value

    model = Model()
    assert model.expensive_calculation(1) == 2
    assert model.expensive_calculation(1) == 2

    assert model.executions == 1

    assert model.expensive_calculation(2) == 4

    assert model.executions == 2

DF1 = pd.DataFrame({"x": [1]})
DF2 = pd.DataFrame({"y": [1]})

def test_hash_on_simple_dataframes():
    assert _generate_hash(DF1)!=_generate_hash(DF2)

@pytest.mark.parametrize(["value", "other", "expected"], [
    (None, None, True),
    (True, False, False), (False, True, False), (False, False, True), (True, True, True),
    (None, 1, False), (1, None, False), (1, 1, True), (1,2,False),
    (None, "a", False), ("a", None, False), ("a", "a", True), ("a","b",False),
    (1,"1", False),
    (None, DF1, False), (DF1, None, False), (DF1, DF1, True), (DF1, DF1.copy(), True), (DF1,DF2,False),
])
def test_is_equal(value, other, expected):
    assert is_equal(value, other)==expected

def test_cache_clear_two_funcs():
    # see https://github.com/holoviz/panel/issues/6777
    @cache()
    def get_data_1(a=[0]):
        v = a[0]
        a[0] = v+1
        return v

    @cache()
    def get_data_2(b=[0]):
        v = b[0]
        b[0] = v+1
        return v

    assert get_data_1() == 0
    assert get_data_2() == 0

    get_data_1.clear()

    assert get_data_1() == 1
    assert get_data_2() == 0
    assert get_data_1() == 1
    assert get_data_2() == 0

def test_cache_functions_from_same_factory():
    # Two closures generated by one factory share a module, a file and a
    # qualified name, so they must be distinguished by what they close over
    def multiplier(factor):
        @cache
        def multiply(value):
            return value*factor
        return multiply

    times2, times3 = multiplier(2), multiplier(3)

    assert times2(10) == 20
    assert times3(10) == 30
    assert times2(10) == 20

def test_cache_functions_with_same_name():
    def make_first():
        @cache
        def compute():
            return 'first'
        return compute

    def make_second():
        @cache
        def compute():
            return 'second'
        return compute

    assert make_first()() == 'first'
    assert make_second()() == 'second'

def test_cache_closure_mutation_does_not_switch_cache():
    # The closure key is computed once, when the function is decorated,
    # so mutating captured state must not move the function to a new cache
    calls = []

    @cache
    def get_data():
        calls.append(1)
        return len(calls)

    assert get_data() == 1
    assert get_data() == 1
    assert len(calls) == 1

####################
# Test approximate #
####################

def _outside_frame_sample(n):
    frame = pd.DataFrame({'a': np.zeros(n, dtype='int64')})
    sampled = set(frame.sample(n=100_000, random_state=0).index)
    return frame, next(i for i in frame.index if i not in sampled)

def test_approximate_frame_hash_ignores_unsampled_rows():
    frame, outside = _outside_frame_sample(200_000)
    before = _generate_hash(frame)
    frame.loc[outside, 'a'] = 1
    assert _generate_hash(frame) == before

def test_exact_frame_hash_sees_unsampled_rows():
    frame, outside = _outside_frame_sample(200_000)
    calls = []

    @cache(approximate=False)
    def total(frame):
        calls.append(1)
        return int(frame['a'].sum())

    assert total(frame) == 0
    frame = frame.copy()
    frame.loc[outside, 'a'] = 1
    assert total(frame) == 1
    assert len(calls) == 2

def test_approximate_frame_hash_misses_unsampled_rows():
    frame, outside = _outside_frame_sample(200_000)
    calls = []

    @cache
    def total(frame):
        calls.append(1)
        return int(frame['a'].sum())

    assert total(frame) == 0
    frame = frame.copy()
    frame.loc[outside, 'a'] = 1
    assert total(frame) == 0
    assert len(calls) == 1

def test_exact_array_hash_sees_unsampled_elements():
    arr = np.zeros(200_000, dtype='int64')
    sampled = set(np.random.RandomState(0).choice(np.arange(arr.size), size=100_000))
    outside = next(i for i in range(arr.size) if i not in sampled)

    with cache_module._hash_context({}, approximate=False):
        before = _generate_hash(arr)
        arr[outside] = 1
        assert _generate_hash(arr) != before

def test_approximate_hashes_are_memoized_separately():
    _HASH_MAP.clear()

    def f(a):
        return a

    approx = compute_hash(f, {}, (1,), {}, True)
    exact = compute_hash(f, {}, (1,), {}, False)
    assert len(_HASH_MAP) == 2
    assert compute_hash(f, {}, (1,), {}, True) == approx
    assert compute_hash(f, {}, (1,), {}, False) == exact

def test_approximate_is_reset_after_hashing():
    @cache(approximate=False)
    def total(frame):
        return int(frame['a'].sum())

    total(pd.DataFrame({'a': [0]}))
    assert cache_module._APPROXIMATE.get()

##################
# Test hash memo #
##################

def test_hash_memo_populates_and_is_bounded(monkeypatch):
    monkeypatch.setattr(cache_module, '_HASH_MAP_MAX_ITEMS', 4)
    _HASH_MAP.clear()

    def f(a, b=None):
        return a

    compute_hash(f, {}, (1,), {})
    compute_hash(f, {}, (1,), {'b': 'a'})
    assert len(_HASH_MAP) == 2

    # Hits do not add entries
    assert compute_hash(f, {}, (1,), {}) == compute_hash(f, {}, (1,), {})
    assert len(_HASH_MAP) == 2

    for i in range(10):
        compute_hash(f, {}, (i,), {'b': [i, {'c': (i, 'd')}]})
    assert len(_HASH_MAP) <= 4

def test_hash_memo_distinguishes_equal_values_of_different_types():
    _HASH_MAP.clear()

    def f(a):
        return a

    Point = namedtuple('Point', ['x'])

    assert compute_hash(f, {}, (0,), {}) != compute_hash(f, {}, (False,), {})
    assert compute_hash(f, {}, (1,), {}) != compute_hash(f, {}, (1.0,), {})
    assert compute_hash(f, {}, ('1',), {}) != compute_hash(f, {}, (b'1',), {})
    assert compute_hash(f, {}, ((1,),), {}) != compute_hash(f, {}, ([1],), {})
    assert compute_hash(f, {}, ((1,),), {}) != compute_hash(f, {}, (Point(1),), {})

def test_hash_memo_skips_native_subclasses():
    class Name(str):
        pass

    _HASH_MAP.clear()
    name = Name('x')
    ref = weakref.ref(name)
    compute_hash(len, {}, (name,), {})
    del name
    gc.collect()
    assert ref() is None


def test_hash_memo_releases_session_function():
    def run():
        doc = Document()
        doc._session_context = lambda: MockSessionContext(doc)

        @cache(per_session=True)
        def count(n):
            return n + len(doc.roots)

        with set_curdoc(doc):
            assert count(1) == 1
        for callback in doc.session_destroyed_callbacks:
            callback(MockSessionContext(doc))
        return weakref.ref(doc), weakref.ref(count.__wrapped__)

    refs = run()
    state.clear_caches()
    gc.collect()
    assert all(ref() is None for ref in refs)


@pytest.mark.parametrize('finish_first', [False, True])
def test_hash_memo_registry_snapshot(monkeypatch, finish_first):
    """An in-flight hash must use a single registry and cannot refill its replacement."""
    _HASH_MAP.clear()
    blocking = _Blocking()
    args = (1, [2])
    old = compute_hash(len, {int: lambda obj: b'blocking'}, args, {})
    new = compute_hash(len, {int: lambda obj: b'new'}, args, {})
    assert old != new
    monkeypatch.setitem(cache_module._hash_funcs, int, blocking.hash)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(compute_hash, len, {}, args, {})
        try:
            assert blocking.entered.wait(5)
            if finish_first:
                blocking.release.set()
                assert future.result() == old
            monkeypatch.setitem(cache_module._hash_funcs, int, lambda obj: b'new')
        finally:
            blocking.release.set()
        assert future.result() == old
    assert not _HASH_MAP
    assert compute_hash(len, {}, args, {}) == new


def test_hash_memo_shared_across_functions():
    _HASH_MAP.clear()

    def f(a):
        return a

    def g(a):
        return a

    assert compute_hash(f, {}, (1,), {}) == compute_hash(g, {}, (1,), {})
    assert len(_HASH_MAP) == 1
    assert compute_hash(f, {}, (1,), {}) != compute_hash(g, {}, (True,), {})

def test_hash_memo_skipped_for_custom_hash_funcs():
    _HASH_MAP.clear()

    def f(a):
        return a

    hash1 = compute_hash(f, {int: lambda obj: b'1'}, (1,), {})
    hash2 = compute_hash(f, {int: lambda obj: b'2'}, (1,), {})
    assert hash1 != hash2
    assert not _HASH_MAP

def test_hash_memo_not_keyed_on_indeterminate_values():
    _HASH_MAP.clear()

    def f(a):
        return a

    compute_hash(f, {}, (DF1,), {})
    compute_hash(f, {}, (object(),), {})
    assert not _HASH_MAP


def test_hash_memo_shared_container():
    _HASH_MAP.clear()
    shared = [1, 2]
    value = [shared, shared]

    assert compute_hash(len, {}, (value,), {}) == compute_hash(len, {}, ([[1, 2], [1, 2]],), {})
    assert len(_HASH_MAP) == 1

@dataclass
class _Point:
    x: int

class _Color(enum.Enum):
    RED = 1
    BLUE = 2

def test_hash_value_types_by_value():
    assert hashes_equal(uuid.UUID(int=1), uuid.UUID(int=1))
    assert not hashes_equal(uuid.UUID(int=1), uuid.UUID(int=2))
    assert not hashes_equal(decimal.Decimal('1.5'), decimal.Decimal('7'))
    assert not hashes_equal(fractions.Fraction(1, 2), fractions.Fraction(1, 3))
    assert not hashes_equal(ipaddress.ip_address('10.0.0.1'), ipaddress.ip_address('10.0.0.2'))
    assert not hashes_equal(_Color.RED, _Color.BLUE)
    assert hashes_equal(_Point(1), _Point(1))
    assert not hashes_equal(_Point(1), _Point(2))

class _Number(enum.IntEnum):
    ONE = 1

class _Name(enum.StrEnum):
    A = 'a'

class _Perm(enum.IntFlag):
    R = 4

@pytest.mark.parametrize('member', [_Color.RED, _Number.ONE, _Name.A, _Perm.R])
def test_hash_enum_members_as_enum(member):
    assert _generate_hash(member) == f'enum:{_get_fqn(member)}.{member.name}'.encode()
    assert not hashes_equal(member, member.value)

def test_hash_time_and_timedelta_by_value():
    assert hashes_equal(dt.time(12, 30), dt.time(12, 30))
    assert not hashes_equal(dt.time(12, 30), dt.time(12, 31))
    assert not hashes_equal(dt.time(12), dt.time(12, tzinfo=dt.timezone.utc))
    assert hashes_equal(dt.timedelta(days=1), dt.timedelta(hours=24))
    assert not hashes_equal(dt.timedelta(days=1), dt.timedelta(days=2))
    assert not hashes_equal(pd.Timedelta(1, 'ns'), pd.Timedelta(2, 'ns'))
    assert not hashes_equal(dt.time(1), dt.timedelta(hours=1))

@pytest.mark.parametrize('create', [
    lambda i: {i, 'a', None},
    lambda i: frozenset({i, 'a'}),
    lambda i: frozenset({frozenset({i})}),
    lambda i: range(i, 5),
    lambda i: complex(1, i),
    lambda i: deque([i, 1]),
    lambda i: deque([1], maxlen=i + 1),
    lambda i: {i: 1}.keys(),
    lambda i: {1: i}.values(),
    lambda i: [{i}],
    lambda i: {'a': {i}},
], ids=[
    'set', 'frozenset', 'nested_frozenset', 'range', 'complex', 'deque', 'maxlen',
    'keys', 'values', 'set_in_list', 'set_in_dict',
])
def test_hash_builtin_types_by_value(create):
    assert hashes_equal(create(0), create(0))
    assert not hashes_equal(create(0), create(1))

def test_set_hash():
    # Same items, inserted and iterated in a different order
    assert list({0, 8}) != list({8, 0})
    assert hashes_equal({0, 8}, {8, 0})
    assert not hashes_equal({1}, {True})
    assert not hashes_equal({1}, frozenset({1}))
    assert not hashes_equal(set(), frozenset())
    assert not hashes_equal({'ab', 'c'}, {'a', 'bc'})

@pytest.mark.parametrize('container', [
    list, tuple, set, frozenset, deque, lambda items: np.array(items, dtype=object)
], ids=['list', 'tuple', 'set', 'frozenset', 'deque', 'array'])
def test_hash_containers_of_classes_and_modules(container):
    assert hashes_equal(container([int, math]), container([int, math]))
    assert not hashes_equal(container([int, math]), container([str, math]))
    assert not hashes_equal(container([int, math]), container([int, io]))

def test_cache_recreated_classes():
    # As in an app script, which defines its classes anew for each session
    @cache
    def describe(model):
        return model.number

    for i in range(20):
        model = type('Model', (), {'number': i})
        assert describe(model) == describe(model) == i
        del model
        gc.collect()

def test_deque_hash_recursive():
    first, second = deque([1]), deque([2])
    first.append(first)
    second.append(second)
    assert hashes_equal(first, first)
    assert not hashes_equal(first, second)

def test_hash_identity_types_by_identity():
    a, b = object(), object()
    assert not hashes_equal(a, b)

def test_cache_temporary_value_arguments():
    @cache
    def double(value):
        return value * 2

    @cache
    def as_str(value):
        return str(value)

    # The arguments are freed after each call, so their addresses can be
    # reused by the next one
    assert double(decimal.Decimal('1.5')) == decimal.Decimal('3.0')
    assert double(decimal.Decimal('7')) == decimal.Decimal('14')
    assert [as_str(uuid.UUID(int=i))[-1] for i in range(1, 6)] == ['1', '2', '3', '4', '5']
    assert [as_str(dt.timedelta(days=i)) for i in range(1, 4)] == ['1 day, 0:00:00', '2 days, 0:00:00', '3 days, 0:00:00']
    assert [as_str(dt.time(i)) for i in range(1, 4)] == ['01:00:00', '02:00:00', '03:00:00']
    assert [as_str({i}) for i in range(1, 6)] == ['{1}', '{2}', '{3}', '{4}', '{5}']
    assert [as_str(range(i)) for i in range(1, 4)] == ['range(0, 1)', 'range(0, 2)', 'range(0, 3)']
    for i in range(1, 6):
        assert as_str(pd.period_range('2024', periods=i)) == str(pd.period_range('2024', periods=i))


def _run_concurrently(fn, n_threads=8, iterations=1000):
    barrier = threading.Barrier(n_threads)
    errors = []

    def work(i):
        barrier.wait(5)
        for j in range(iterations):
            try:
                fn(i * iterations + j)
            except Exception as e:
                errors.append(e)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return errors


@pytest.mark.parametrize('settings', [
    {'max_items': 4, 'policy': 'FIFO'},
    {'max_items': 4, 'policy': 'LRU'},
    {'max_items': 4, 'policy': 'LFU'},
    {'ttl': 0.0001},
], ids=['fifo', 'lru', 'lfu', 'ttl'])
def test_cache_eviction_from_concurrent_threads(settings):
    """Exercise overlapping eviction and TTL sweeps on free-threaded builds."""
    @cache(**settings)
    def identity(value):
        return value

    # Hits on a few keys interleaved with misses that evict
    errors = _run_concurrently(lambda i: identity(i % 6 if i % 2 else i))

    assert errors == []


def test_clear_caches_during_concurrent_calls():
    """Clearing a busy store must not clear its replacement or drop its lock."""
    clearing = threading.Event()
    resume = threading.Event()

    class Store(dict):
        def clear(self):
            clearing.set()
            assert resume.wait(5)
            super().clear()

    @cache(max_items=2, policy='LFU')
    def identity(value):
        return value

    identity(0)
    key, = state._memoize_cache
    store = state._memoize_cache[key] = Store(state._memoize_cache[key])
    lock = cache_module._STORE_LOCKS[key]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(state.clear_caches)
        try:
            assert clearing.wait(5)
            assert not lock.acquire(blocking=False)
            for i in range(4):
                assert identity(i) == i
            replacement = cache_module._STORE_LOCKS[key]
            assert replacement is not lock
        finally:
            resume.set()
        future.result()

    assert not store
    assert len(state._memoize_cache[key]) == 2
    assert cache_module._STORE_LOCKS[key] is replacement


@diskcache_available
def test_clear_disk_cache_during_concurrent_call(tmp_path, monkeypatch):
    """Clearing a disk store must not delete its replacement's database."""
    clearing = threading.Event()
    resume = threading.Event()
    lock = cache_module._STORES_LOCK

    class StoresLock:
        def __enter__(self):
            if not lock.acquire(blocking=False):
                resume.set()
                lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    @cache(to_disk=True, cache_path=tmp_path)
    def caller(key):
        return threading.get_ident()

    def lookup(key):
        result = caller(key)
        store, = state._memoize_cache.values()
        store.cache.close()
        return result

    lookup(0)
    store, = state._memoize_cache.values()
    clear = store.clear

    def blocked_clear():
        clearing.set()
        assert resume.wait(5)
        clear()

    monkeypatch.setattr(store, 'clear', blocked_clear)
    monkeypatch.setattr(cache_module, '_STORES_LOCK', StoresLock())
    with ThreadPoolExecutor(max_workers=2) as pool:
        teardown = pool.submit(state.clear_caches)
        assert clearing.wait(5)
        call = pool.submit(lookup, 1)
        # Resume once the caller either blocks on the lock or finishes.
        call.add_done_callback(lambda _: resume.set())
        teardown.result()
        replacement = call.result()

    assert lookup(1) == replacement


@diskcache_available
@pytest.mark.parametrize('operation', ['lookup', 'clear'])
def test_disk_cache_clear_before_lock(tmp_path, monkeypatch, operation):
    """A caller can lose its disk store between selection and locking."""
    calls = 0

    @cache(to_disk=True, cache_path=tmp_path)
    def count():
        nonlocal calls
        calls += 1
        return calls

    assert count() == 1
    store, = state._memoize_cache.values()
    store.cache.close()
    memo_store = cache_module._memo_store

    def select_then_clear(*args, **kwargs):
        pair = memo_store(*args, **kwargs)
        monkeypatch.setattr(cache_module, '_memo_store', memo_store)
        state.clear_caches()
        return pair

    monkeypatch.setattr(cache_module, '_memo_store', select_then_clear)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if operation == 'lookup':
            assert pool.submit(count).result() == 2
            replacement, = state._memoize_cache.values()
            pool.submit(replacement.cache.close).result()
        else:
            pool.submit(count.clear).result()
            assert not state._memoize_cache
    assert count() == 2
    state.clear_caches()


@diskcache_available
def test_disk_cache_clear_during_miss(tmp_path):
    """A result computed across a clear must not repopulate the disk cache."""
    @cache(to_disk=True, cache_path=tmp_path)
    def compute():
        state.clear_caches()
        return 42

    assert compute() == 42
    assert not state._memoize_cache


def test_cache_clear_during_hit():
    """A hit before clear must not affect which replacement entry LFU evicts."""
    calls = []

    @cache(max_items=2, policy='LFU')
    def value(x):
        calls.append(x)
        return x

    class Store(dict):
        def get(self, key):
            entry = super().get(key)
            self.get = super().get
            value.clear()
            value(1)
            value(2)
            return entry

    value(1)
    key, = state._memoize_cache
    state._memoize_cache[key] = Store(state._memoize_cache[key])
    value(1)
    value(3)
    value(2)
    assert calls == [1, 1, 2, 3]


@pytest.mark.parametrize('to_disk', [False, pytest.param(True, marks=diskcache_available)])
def test_cache_clear_during_sync_miss(tmp_path, to_disk):
    calls = 0

    @cache(to_disk=to_disk, cache_path=tmp_path)
    def value():
        nonlocal calls
        calls += 1
        if calls == 1:
            value.clear()
        return calls

    assert value() == 1
    assert value() == value() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('to_disk', [False, pytest.param(True, marks=diskcache_available)])
@pytest.mark.parametrize('refill_first', [False, True])
async def test_per_session_clear_during_shared_miss(tmp_path, to_disk, refill_first):
    """Clearing either wrapper invalidates older writes only in that session."""
    started = asyncio.Event()
    resume = asyncio.Event()
    version = 1

    async def read(key):
        result = version
        if key == 'pending' and result == 1:
            started.set()
            await resume.wait()
        return result

    decorate = cache(per_session=True, to_disk=to_disk, cache_path=tmp_path)
    first, second = decorate(read), decorate(read)
    other = Document()
    with set_curdoc(other):
        assert await first('ready') == 1
    with set_curdoc(Document()):
        assert await second('ready') == 1
        pending = asyncio.create_task(first('pending'))
        try:
            await asyncio.wait_for(started.wait(), 5)
            version = 2
            second.clear()
            if refill_first:
                assert await second('pending') == 2
        finally:
            resume.set()
        assert await pending == 1
        assert await first('pending') == 2
        assert await second('ready') == 2
    with set_curdoc(other):
        assert await second('ready') == 1


def test_cache_concurrent_misses_respect_max_items(monkeypatch):
    monkeypatch.setattr(state, '_memoize_cache', {})
    barrier = threading.Barrier(2)

    @cache(max_items=1)
    def identity(value):
        barrier.wait(timeout=5)
        return value

    assert not _run_concurrently(identity, n_threads=2, iterations=1)
    store, = state._memoize_cache.values()
    assert len(store) == 1


def test_cache_store_created_once_for_concurrent_first_calls(monkeypatch):
    barrier = threading.Barrier(2)

    class Stores(dict):
        def get(self, key, default=None):
            store = super().get(key, default)
            if store is None and barrier.n_waiting < 2 and not barrier.broken:
                # Both first calls look the store up before either creates it
                try:
                    barrier.wait(1)
                except threading.BrokenBarrierError:
                    pass
            return store

    monkeypatch.setattr(state, '_memoize_cache', Stores())

    @cache
    def identity(value):
        return value

    threads = [threading.Thread(target=identity, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    store, = state._memoize_cache.values()
    assert len(store) == 2


@pytest.mark.parametrize('scope', ['session', 'document', 'no_document'])
def test_per_session_cache_clear_only_current_scope(monkeypatch, scope):
    monkeypatch.setattr(cache_module, '_MAX_BUCKETS', 1)
    first = Document() if scope != 'no_document' else None
    if scope == 'session':
        first._session_context = lambda: MockSessionContext(first)
    second = Document()
    second._session_context = lambda: MockSessionContext(second)

    @cache(per_session=True)
    def value():
        return object()

    with set_curdoc(first):
        a = value()
    with set_curdoc(second):
        b = value()
    with set_curdoc(first):
        value.clear()
        assert value() is not a
    with set_curdoc(second):
        assert value() is b


def test_clear_caches_during_document_collection(monkeypatch):
    """Collecting a document must not mutate the registry during a global clear."""
    doc = Document()
    doc._session_context = lambda doc=doc: MockSessionContext(doc)
    ref = weakref.ref(doc)

    class Stores(dict):
        def items(self):
            nonlocal doc
            for item in super().items():
                yield item
                doc = None
                gc.collect()

    monkeypatch.setattr(state, '_memoize_cache', Stores())

    @cache(per_session=True)
    def value():
        return object()

    with set_curdoc(doc):
        value()
    state.clear_caches()
    assert ref() is None
    assert not state._memoize_cache
    assert not cache_module._STORE_LOCKS


@pytest.mark.parametrize('clear_first', [False, True])
@pytest.mark.parametrize('to_disk', [False, pytest.param(True, marks=diskcache_available)])
def test_per_session_cache_reused_document_id(monkeypatch, tmp_path, clear_first, to_disk):
    monkeypatch.setattr(cache_module, 'id', lambda obj: 42 if isinstance(obj, Document) else id(obj), raising=False)

    calls = 0

    @cache(per_session=True, to_disk=to_disk, cache_path=tmp_path)
    def value():
        nonlocal calls
        calls += 1
        return calls

    first = Document()
    ref = weakref.ref(first)
    with set_curdoc(first):
        a = value()
    del first
    gc.collect()
    assert ref() is None
    if clear_first:
        value.clear()
        assert not state._memoize_cache
        assert not cache_module._STORE_LOCKS

    with set_curdoc(Document()):
        b = value()
        assert b != a
        value.clear()
        assert value() != b


@pytest.mark.parametrize('when', ['registered', 'before_store', 'after_store'])
@pytest.mark.parametrize(('to_disk', 'ttl'), [
    (False, None), (False, 60), pytest.param(True, 60, marks=diskcache_available),
])
def test_per_session_cache_destroyed_during_lookup(monkeypatch, tmp_path, to_disk, ttl, when):
    """A lookup crossing teardown must not recreate a retired session's store."""
    monkeypatch.setattr(cache_module, 'id', lambda obj: 42 if isinstance(obj, Document) else id(obj), raising=False)
    first = Document()
    first._session_context = lambda: MockSessionContext(first)
    calls = 0

    @cache(per_session=True, to_disk=to_disk, cache_path=tmp_path, ttl=ttl)
    def value():
        nonlocal calls
        calls += 1
        return calls

    lock = cache_module._STORES_LOCK
    memo_store = cache_module._memo_store

    def destroy():
        monkeypatch.setattr(cache_module, '_STORES_LOCK', lock)
        monkeypatch.setattr(cache_module, '_memo_store', memo_store)
        callback, = first.session_destroyed_callbacks
        callback(MockSessionContext(first))

    class StoresLock:
        def __enter__(self):
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()
            if first.session_destroyed_callbacks:
                destroy()

    def select(*args, **kwargs):
        if when == 'before_store':
            destroy()
        pair = memo_store(*args, **kwargs)
        if when == 'after_store':
            destroy()
        return pair

    if when == 'registered':
        monkeypatch.setattr(cache_module, '_STORES_LOCK', StoresLock())
    else:
        monkeypatch.setattr(cache_module, '_memo_store', select)
    with set_curdoc(first):
        assert value() == 1
    ref = weakref.ref(first)
    first = None
    gc.collect()
    assert ref() is None
    assert not state._memoize_cache
    assert not cache_module._STORE_LOCKS

    second = Document()
    second._session_context = lambda: MockSessionContext(second)
    with set_curdoc(second):
        assert value() == value() == 2
        value.clear()
        assert value() == 3
    callback, = second.session_destroyed_callbacks
    callback(MockSessionContext(second))
    assert not state._memoize_cache
    assert not cache_module._STORE_LOCKS


def test_per_session_cache_cleared_for_destroyed_session_only(monkeypatch):
    """Session cleanup must survive eviction from the decorator's bucket memo."""
    monkeypatch.setattr(cache_module, '_MAX_BUCKETS', 1)
    docs = [Document(), Document()]
    for doc in docs:
        doc._session_context = lambda doc=doc: MockSessionContext(doc)
    calls = []

    with set_curdoc(docs[0]):
        @cache(per_session=True)
        def identity(value):
            calls.append(value)
            return value

        identity(0)
    with set_curdoc(docs[1]):
        identity(0)
    assert len(calls) == 2

    for callback in docs[0].session_destroyed_callbacks:
        callback(MockSessionContext(docs[0]))

    with set_curdoc(docs[1]):
        identity(0)
    assert len(calls) == 2
    with set_curdoc(docs[0]):
        identity(0)
    assert len(calls) == 3

    for callback in docs[1].session_destroyed_callbacks:
        callback(MockSessionContext(docs[1]))
    assert len(state._memoize_cache) == len(cache_module._STORE_LOCKS) == 1


@pytest.mark.parametrize('clear_caches', [False, True], ids=['no_clear', 'clear_caches'])
@pytest.mark.parametrize('with_session', [False, True], ids=['plain_doc', 'session_doc'])
def test_custom_hash_funcs_released_with_discarded_document(clear_caches, with_session):
    """Discarded per-session decorators with custom hashers must not pin documents."""
    def run():
        doc = Document()
        if with_session:
            doc._session_context = lambda doc=doc: MockSessionContext(doc)
        hasher = lambda i: str(i + len(doc.roots)).encode()
        with set_curdoc(doc):
            @cache(per_session=True, hash_funcs={int: hasher})
            def identity(i):
                return i

            assert identity(1) == 1
        if with_session:
            for callback in list(doc.session_destroyed_callbacks):
                callback(MockSessionContext(doc))
        return weakref.ref(doc), weakref.ref(identity), weakref.ref(hasher)

    refs = [run() for _ in range(10)]
    if clear_caches:
        state.clear_caches()
    gc.collect()
    assert sum(doc_ref() is not None for doc_ref, _, _ in refs) == 0
    assert sum(fn_ref() is not None for _, fn_ref, _ in refs) == 0
    assert sum(h_ref() is not None for _, _, h_ref in refs) == 0


def test_compute_hash_custom_hasher_not_retained():
    """Direct compute_hash calls with custom hashers must not retain closures."""
    def run():
        doc = Document()
        hasher = lambda i: str(i + len(doc.roots)).encode()
        assert compute_hash(function_with_args, {int: hasher}, (1,), {})
        return weakref.ref(doc), weakref.ref(hasher)

    doc_ref, hasher_ref = run()
    gc.collect()
    assert doc_ref() is None
    assert hasher_ref() is None


@pytest.mark.parametrize('form', ['decorator', 'direct'])
def test_custom_hash_funcs_reuse_and_invalidation(monkeypatch, form):
    """Per-wrapper custom tables must reuse on repeated hits and invalidate on registry or mapping changes."""
    class Tagged:
        def __init__(self, tag):
            self.tag = tag

    builds = 0
    orig_init = cache_module._HashTables.__init__

    def count_init(self, *args, **kwargs):
        nonlocal builds
        builds += 1
        return orig_init(self, *args, **kwargs)

    monkeypatch.setattr(cache_module._HashTables, '__init__', count_init)

    first_hasher = lambda i: b'same'
    first_ref = weakref.ref(first_hasher)
    custom = {int: first_hasher}
    calls = []

    def raw_combine(i, tagged):
        calls.append((i, tagged.tag))
        return (i, tagged.tag)

    if form == 'decorator':
        combine = cache(hash_funcs=custom)(raw_combine)
    else:
        combine = cache(raw_combine, hash_funcs=custom)

    # Decoration builds the custom table once and repeated calls reuse it.
    assert builds == 1
    t1 = Tagged('a')
    assert combine(1, t1) == (1, 'a')
    assert combine(2, t1) == (1, 'a')
    assert combine(3, t1) == (1, 'a')
    assert calls == [(1, 'a')]
    assert builds == 1

    # Registry mutation invalidates the wrapper's cached custom table.
    cache_module._hash_funcs[Tagged] = lambda obj: obj.tag.encode()
    try:
        builds_after_registry = builds
        assert combine(4, Tagged('a')) == (4, 'a')
        assert combine(5, Tagged('a')) == (4, 'a')
        assert calls == [(1, 'a'), (4, 'a')]
        assert builds == builds_after_registry + 1
    finally:
        del cache_module._hash_funcs[Tagged]

    builds_after_delete = builds
    t3 = Tagged('a')
    assert combine(6, t3) == (6, 'a')
    assert combine(7, t3) == (6, 'a')
    assert builds == builds_after_delete + 1

    # Replacing a custom entry releases the old hasher before any further call.
    second_hasher = lambda i: str(i).encode()
    second_ref = weakref.ref(second_hasher)
    custom[int] = second_hasher
    del first_hasher
    gc.collect()
    assert first_ref() is None
    builds_before_swap = builds
    assert combine(8, t3) == (8, 'a')
    assert combine(9, t3) == (9, 'a')
    assert builds == builds_before_swap + 1

    # Clearing the mapping releases the hasher before any further call and reverts to defaults.
    custom.clear()
    del second_hasher
    gc.collect()
    assert second_ref() is None
    assert combine(10, t3) == (10, 'a')


@pytest.mark.parametrize(
    'kind',
    ['unhashable_dataclass', 'closure', 'bound_method', 'partial', 'slotted_dataclass'],
)
def test_live_wrapper_releases_removed_session_hasher_before_next_call(kind):
    """A live wrapper must release a removed session hasher and its Document before any further call."""
    @dataclass
    class ByDoc:
        doc: Document

        def __call__(self, value):
            return f'{value}:{len(self.doc.roots)}'.encode()

        def hash_value(self, value):
            return f'{value}:{len(self.doc.roots)}'.encode()

    @dataclass(slots=True)
    class SlottedByDoc:
        doc: Document

        def __call__(self, value):
            return f'{value}:{len(self.doc.roots)}'.encode()

    def hash_with_doc(doc, value):
        return f'{value}:{len(doc.roots)}'.encode()

    rules: dict = {str: str.encode}

    @cache(per_session=True, hash_funcs=rules)
    def identity(value):
        return value

    def run_session():
        doc = Document()
        if kind == 'unhashable_dataclass':
            hasher = ByDoc(doc)
        elif kind == 'closure':
            hasher = lambda value: f'{value}:{len(doc.roots)}'.encode()
        elif kind == 'bound_method':
            hasher = ByDoc(doc).hash_value
        elif kind == 'partial':
            hasher = functools.partial(hash_with_doc, doc)
        else:
            hasher = SlottedByDoc(doc)
        hasher_ref = weakref.ref(hasher) if kind != 'slotted_dataclass' else None
        with set_curdoc(doc):
            rules[int] = hasher
            assert identity(1) == 1
            del rules[int]
            identity.clear()
        return weakref.ref(doc), hasher_ref

    doc_ref, hasher_ref = run_session()
    state.clear_caches()
    gc.collect()
    assert doc_ref() is None
    if hasher_ref is not None:
        assert hasher_ref() is None
    # Wrapper remains live and functional on subsequent calls.
    assert identity(2) == 2
    assert identity('a') == 'a'


@pytest.mark.parametrize('key_kind', ['type', 'type_tuple', 'predicate'])
def test_live_wrapper_releases_removed_custom_key_and_reuses_table(monkeypatch, key_kind):
    """Custom type, tuple, and predicate keys must reuse cached tables and collect before the next call."""
    builds = 0
    orig_init = cache_module._HashTables.__init__

    def count_init(self, *args, **kwargs):
        nonlocal builds
        builds += 1
        return orig_init(self, *args, **kwargs)

    monkeypatch.setattr(cache_module._HashTables, '__init__', count_init)

    rules: dict = {str: str.encode}

    @cache(per_session=True, hash_funcs=rules)
    def identity(value):
        return value

    def run_session():
        doc = Document()

        class Local:
            owner = doc

            def __init__(self, tag):
                self.tag = tag

        class SubLocal(Local):
            pass

        hasher = lambda obj: b'same'
        if key_kind == 'type':
            key = Local
        elif key_kind == 'type_tuple':
            key = (Local,)
        else:
            key = lambda obj: isinstance(obj, Local) and len(doc.roots) >= 0

        with set_curdoc(doc):
            rules[key] = hasher
            builds_before = builds
            first = SubLocal('a')
            second = SubLocal('b')
            assert identity(first) is first
            assert identity(second) is first
            assert builds == builds_before + 1
            del rules[key]
            identity.clear()
        return weakref.ref(doc), weakref.ref(Local), weakref.ref(SubLocal), weakref.ref(hasher)

    doc_ref, local_ref, sublocal_ref, hasher_ref = run_session()
    state.clear_caches()
    gc.collect()
    assert doc_ref() is None
    assert local_ref() is None
    assert sublocal_ref() is None
    assert hasher_ref() is None
    assert identity('ok') == 'ok'


def test_live_wrapper_custom_hash_funcs_edge_cases():
    """Custom tables must handle default-type overrides, mid-hash mutation, and None replacement."""
    # Overriding a non-builtin default type applies to subclasses and releases before next call.
    rules: dict = {str: str.encode}

    @cache(hash_funcs=rules)
    def echo(value):
        return value

    def run_path_override():
        doc = Document()
        path_hasher = lambda p: f'path:{len(doc.roots)}'.encode()
        rules[pathlib.Path] = path_hasher
        p1 = pathlib.Path('alpha')
        p2 = pathlib.Path('beta')
        assert echo(p1) == p1
        assert echo(p2) == p1
        del rules[pathlib.Path]
        echo.clear()
        return weakref.ref(doc), weakref.ref(path_hasher)

    doc_ref, hasher_ref = run_path_override()
    gc.collect()
    assert doc_ref() is None
    assert hasher_ref() is None

    # Replacing a collected weak hasher with None must not match the dead weakref.
    def add_and_drop_int_hasher():
        doc = Document()
        int_hasher = lambda i: f'int:{len(doc.roots)}'.encode()
        rules[int] = int_hasher
        assert echo(1) == 1
        assert echo(2) == 1
        del rules[int]
        echo.clear()
        return weakref.ref(doc), weakref.ref(int_hasher)

    doc_ref, hasher_ref = add_and_drop_int_hasher()
    gc.collect()
    assert doc_ref() is None
    assert hasher_ref() is None

    rules[int] = None
    assert echo(10) == 10
    assert echo(20) == 20
    del rules[int]
    echo.clear()

    # Mutating rules and collecting mid-hash must keep the active snapshot alive until hashing completes.
    mutating_rules: dict = {str: str.encode}

    @cache(hash_funcs=mutating_rules)
    def keep_list(items):
        return items

    seen = []

    def install_mid_hash_deleter():
        doc = Document()

        def self_deleting_hasher(value):
            seen.append(value)
            mutating_rules.pop(int, None)
            gc.collect()
            return f'{value}:{len(doc.roots)}'.encode()

        mutating_rules[int] = self_deleting_hasher
        return weakref.ref(doc), weakref.ref(self_deleting_hasher)

    doc_ref, hasher_ref = install_mid_hash_deleter()
    assert keep_list([1, 2, 3]) == [1, 2, 3]
    assert seen == [1, 2, 3]
    gc.collect()
    assert doc_ref() is None
    assert hasher_ref() is None


@pytest.mark.parametrize('form', ['decorator', 'deferred_decorator', 'direct'])
def test_empty_hash_funcs_detached_from_later_mutation(form):
    """Empty hash_funcs mappings must be detached at decoration time without pinning later values."""
    class UnhashableDocHasher:
        __hash__ = None  # type: ignore[assignment]

        def __init__(self, doc):
            self.doc = doc

        def __call__(self, value):
            return f'{value // 10}:{len(self.doc.roots)}'.encode()

    def setup():
        rules = {}
        if form == 'decorator':
            @cache(hash_funcs=rules)
            def identity(i):
                return i
        elif form == 'deferred_decorator':
            decorator = cache(hash_funcs=rules)
        else:
            identity = cache(lambda i: i, hash_funcs=rules)

        doc = Document()
        rules[int] = UnhashableDocHasher(doc)
        if form == 'deferred_decorator':
            identity = decorator(lambda i: i)
        with set_curdoc(doc):
            if form == 'direct':
                session_fn = cache(lambda i: i, per_session=True, hash_funcs=rules)
            else:
                @cache(per_session=True, hash_funcs=rules)
                def session_fn(i):
                    return i

            assert session_fn(1) == 1
            assert session_fn(2) == 1
        return identity, weakref.ref(doc)

    identity, doc_ref = setup()
    state.clear_caches()
    gc.collect()
    assert doc_ref() is None
    assert (identity(1), identity(2)) == (1, 2)


def test_custom_hash_funcs_unhashable_callable(monkeypatch):
    """Unhashable custom hashers must work, reuse cached tables, and collect with the wrapper."""
    class UnhashableHasher:
        __hash__ = None  # type: ignore[assignment]

        def __init__(self, doc):
            self.doc = doc

        def __call__(self, value):
            return f'custom:{len(self.doc.roots)}'.encode()

    builds = 0
    orig_init = cache_module._HashTables.__init__

    def count_init(self, *args, **kwargs):
        nonlocal builds
        builds += 1
        return orig_init(self, *args, **kwargs)

    monkeypatch.setattr(cache_module._HashTables, '__init__', count_init)

    def make_and_run():
        doc = Document()
        hasher = UnhashableHasher(doc)
        partial_hasher = functools.partial(lambda prefix, s: prefix[0] + s.encode(), [b'p:'])
        calls = []

        @cache(hash_funcs={int: hasher, str: partial_hasher})
        def f(i, s):
            calls.append((i, s))
            return (i, s)

        assert f(1, 'a') == (1, 'a')
        assert f(2, 'a') == (1, 'a')
        assert f(3, 'b') == (3, 'b')
        assert calls == [(1, 'a'), (3, 'b')]
        assert builds == 1
        return weakref.ref(doc), weakref.ref(f), weakref.ref(hasher)

    doc_ref, fn_ref, hasher_ref = make_and_run()
    gc.collect()
    assert doc_ref() is None
    assert fn_ref() is None
    assert hasher_ref() is None


def test_custom_hash_funcs_nested_and_concurrent_isolation():
    """Nested and concurrent custom-hasher calls must stay isolated across wrappers and registry updates."""
    class Inner:
        pass

    class Transient:
        pass

    @cache(hash_funcs={str: lambda s: b'inner'})
    def inner_cached(s):
        return s

    @cache
    def default_cached(s):
        return s

    seen = []

    def outer_inner_hasher(obj):
        # Inner calls must not inherit outer's int/str hashers.
        seen.append((inner_cached('x'), inner_cached('y'), default_cached('x'), default_cached('y')))
        # After inner calls return, outer's custom hashers remain active.
        assert hashes_equal('a', 'b')
        return b'obj'

    @cache(hash_funcs={str: lambda s: b'outer', Inner: outer_inner_hasher})
    def outer_cached(obj, s):
        return s

    assert outer_cached(Inner(), 'first') == 'first'
    assert outer_cached(Inner(), 'second') == 'first'
    assert seen == [('x', 'x', 'x', 'y'), ('x', 'x', 'x', 'y')]

    @cache(hash_funcs={int: lambda i: b'collapsed'})
    def collapsed(i):
        return i

    @cache(hash_funcs={int: lambda i: str(i).encode()})
    def distinct(i):
        return i

    @cache
    def plain(i):
        return i

    # Prime the collapsed cache before concurrent threads contend on it.
    assert collapsed(0) == 0

    barrier = threading.Barrier(5)
    errors = []

    def run_collapsed():
        try:
            barrier.wait(5)
            for i in range(1, 200):
                assert collapsed(i) == 0
        except Exception as e:
            errors.append(e)

    def run_distinct():
        try:
            barrier.wait(5)
            for i in range(200):
                assert distinct(i) == i
        except Exception as e:
            errors.append(e)

    def run_plain():
        try:
            barrier.wait(5)
            for i in range(200):
                assert plain(i) == i
        except Exception as e:
            errors.append(e)

    def mutate_registry():
        try:
            barrier.wait(5)
            for i in range(50):
                cache_module._hash_funcs[Transient] = lambda obj, n=i: str(n).encode()
                cache_module._hash_funcs.pop(Transient, None)
        except Exception as e:
            errors.append(e)

    threads = [
        threading.Thread(target=run_collapsed),
        threading.Thread(target=run_distinct),
        threading.Thread(target=run_plain),
        threading.Thread(target=run_distinct),
        threading.Thread(target=mutate_registry),
    ]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            thread.join(10)
    finally:
        cache_module._hash_funcs.pop(Transient, None)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []


@pytest.mark.parametrize('hasher_kind', ['unhashable_dataclass', 'closure'])
def test_live_wrapper_releases_removed_registry_entry_before_next_call(hasher_kind):
    """Deleting a registry entry must release it from live wrappers' derived tables before another call."""
    @dataclass
    class IntHasher:
        tag: str

        def __call__(self, value):
            return f'{self.tag}:{value}'.encode()

    int_hasher = IntHasher('custom') if hasher_kind == 'unhashable_dataclass' else (lambda value: f'c:{value}'.encode())

    @cache(hash_funcs={int: int_hasher})
    def identity(value):
        return value

    def register_call_and_delete(fn):
        doc = Document()

        class Local:
            owner = doc

        reg_hasher = lambda obj: b'x'
        cache_module._hash_funcs[Local] = reg_hasher
        try:
            assert fn(1) == 1
        finally:
            del cache_module._hash_funcs[Local]
        return weakref.ref(doc), weakref.ref(Local), weakref.ref(reg_hasher)

    doc_ref, local_ref, reg_hasher_ref = register_call_and_delete(identity)
    state.clear_caches()
    gc.collect()
    assert doc_ref() is None
    assert local_ref() is None
    assert reg_hasher_ref() is None
    assert identity(2) == 2

    # Discarding the wrapper evicts its derived table from _DEFAULT_TABLES._derived.
    derived_before = len(cache_module._DEFAULT_TABLES._derived)
    fn_ref = weakref.ref(identity)
    del identity
    gc.collect()
    assert fn_ref() is None
    assert len(cache_module._DEFAULT_TABLES._derived) == derived_before - 1


def test_inherited_asyncio_task_falls_back_to_default_hashers_after_exit():
    """Tasks inheriting contextvars during hashing must not keep or use exited custom hash tables."""
    from panel.widgets import IntInput

    async def run():
        async def check_after_gc():
            return (
                is_equal(1, 2),
                is_equal(1, 1),
                is_equal(object(), object()),
                compute_hash(lambda x: x, None, (object(),), {}),
                cache_module._current_approximate(),
            )

        def schedule_and_discard():
            doc = Document()

            class Local:
                owner = doc

            tasks = []

            def int_hasher(value):
                tasks.append(asyncio.create_task(check_after_gc()))
                return f'same:{len(doc.roots)}'.encode()

            predicate = lambda obj: isinstance(obj, Local) and len(doc.roots) >= 0
            local_hasher = lambda obj: b'local'

            @cache(
                approximate=False,
                hash_funcs={
                    int: int_hasher,
                    Local: local_hasher,
                    (Local,): local_hasher,
                    predicate: local_hasher,
                },
            )
            def f(value):
                return value

            assert f(1) == 1
            return (
                tasks[0],
                weakref.ref(doc),
                weakref.ref(f),
                weakref.ref(Local),
                weakref.ref(predicate),
                weakref.ref(int_hasher),
            )

        task, doc_ref, fn_ref, local_ref, pred_ref, hasher_ref = schedule_and_discard()
        state.clear_caches()
        gc.collect()
        assert doc_ref() is None
        assert fn_ref() is None
        assert local_ref() is None
        assert pred_ref() is None
        assert hasher_ref() is None

        eq_diff, eq_same, eq_objs, obj_hash, approx = await task
        assert eq_diff is False
        assert eq_same is True
        assert eq_objs is False
        assert isinstance(obj_hash, str)
        assert approx is True

        # Even while the wrapper stays alive, a scheduled task must not inherit its custom int hasher
        # and suppress linked widget updates when a watcher clamps a parameter value.
        class Clamped(param.Parameterized):
            value = param.Integer(default=5)

            @param.depends('value', watch=True)
            def _clamp(self):
                if self.value > 10:
                    self.value = 10

        model = Clamped()
        widget = IntInput.from_param(model.param.value)
        widget_tasks = []

        async def set_over_limit():
            widget.value = 12
            return model.value, widget.value

        @cache(hash_funcs={int: lambda value: (widget_tasks.append(asyncio.create_task(set_over_limit())), b'same')[1]})
        def trigger(value):
            return value

        assert trigger(1) == 1
        model_val, widget_val = await widget_tasks[0]
        assert model_val == 10
        assert widget_val == 10

    asyncio.run(run())
