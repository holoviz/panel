"""
Implements memoization for functions with arbitrary arguments
"""
from __future__ import annotations

import builtins
import contextvars
import dataclasses
import datetime as dt
import decimal
import enum
import fractions
import functools
import hashlib
import inspect
import io
import ipaddress
import os
import pathlib
import pickle
import struct
import sys
import threading
import time
import types
import typing as t
import unittest.mock
import uuid
import weakref

from collections import deque
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from weakref import finalize

import param

from param.parameterized import iscoroutinefunction

from ..config import config
from .state import state

#---------------------------------------------------------------------
# Private API
#---------------------------------------------------------------------

if t.TYPE_CHECKING:
    from collections.abc import Awaitable, Hashable
    _P = t.ParamSpec("_P")
    _R = t.TypeVar("_R")
    _CallableT = t.TypeVar("_CallableT", bound=Callable)

    class _CachedFunc(t.Protocol[_CallableT]):
        def clear(self, func_hashes: list[str | None]=[None]) -> None:
            pass

        __call__: _CallableT

_CYCLE_PLACEHOLDER = b"panel-93KZ39Q-floatingdangeroushomechose-CYCLE"

_FFI_TYPE_NAMES = ("_cffi_backend.FFI", "builtins.CompiledFFI",)

_HASH_MAP: dict[Hashable, str] = {}

# Bounds the memo of computed hashes, which would otherwise grow with
# every distinct combination of arguments seen in the process.
_HASH_MAP_MAX_ITEMS = 4096

# Replacing the registry can run finalizers that call cached functions.
_HASH_MAP_LOCK = threading.RLock()

_INDETERMINATE = type('INDETERMINATE', (object,), {})()

_NATIVE_TYPES = (
    bytes, str, float, int, bool, bytearray, type(None)
)

_NATIVE_TYPE_SET = frozenset(_NATIVE_TYPES)

# Native types whose equal values are interchangeable as memo keys,
# which excludes float since 0.0 == -0.0 while they hash differently
_KEY_TYPES = frozenset({int, str, bool, bytes, type(None)})

# The scalar hash functions of the built-in registry
_DEFAULT_SCALAR_HASHERS: dict[type, Callable[[t.Any], bytes]] = {}

_HASH_FUNC_CACHE_MAX_ITEMS = 1024

# Bounds the number of cache buckets a decorated function remembers,
# which grows with the sessions seen when caching per session
_MAX_BUCKETS = 256

_STORES_LOCK = threading.Lock()

# GC can run under any store lock, even during registry iteration.
_PENDING_SESSION_CLEARS: deque[_SessionCache] = deque()
_SESSION_CACHES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

# The lock guarding each memoization store, by bucket hash. A store is
# shared by every decoration of a function, e.g. one per session when
# it is defined in the app, so their own locks cannot guard it.
_STORE_LOCKS: dict[str, _StoreLock] = {}

# A random token for each class that was hashed
_CLASS_TOKENS: weakref.WeakKeyDictionary[type, bytes] = weakref.WeakKeyDictionary()

_ARRAY_SIZE_LARGE = 100_000

_ARRAY_SAMPLE_SIZE = 100_000

_DATAFRAME_ROWS_LARGE = 100_000

_DATAFRAME_SAMPLE_SIZE = 100_000

# Whether frames and arrays above the sizes above are hashed from a
# sample of their contents, set by the approximate argument of cache.
_APPROXIMATE = contextvars.ContextVar('panel_approximate_hash', default=True)

class _HashTablesScope:
    """
    Scopes custom _HashTables and approximate hashing to an active
    _hash_context block so copied contexts fall back to defaults on exit.
    """

    __slots__ = ('tables', 'approximate', 'active')

    def __init__(self, tables: _HashTables | None, approximate: bool) -> None:
        self.tables = tables
        self.approximate = approximate
        self.active = True

# The tables of the custom hash functions in effect, None for the
# registry, so that the hash_funcs of a cached function only apply
# to its own calls rather than to every thread hashing meanwhile.
_HASH_TABLES: contextvars.ContextVar[_HashTablesScope | None] = contextvars.ContextVar(
    'panel_hash_tables', default=None
)

def _current_hash_tables() -> _HashTables:
    scope = _HASH_TABLES.get()
    if scope is not None:
        tables = scope.tables
        if tables is not None:
            return tables
    return _DEFAULT_TABLES

def _current_approximate() -> bool:
    scope = _HASH_TABLES.get()
    if scope is not None:
        return scope.approximate if scope.active else True
    return _APPROXIMATE.get()

if sys.platform == 'win32':
    _TIME_FN = time.perf_counter
else:
    _TIME_FN = time.monotonic

class _Stack:

    def __init__(self):
        self._stack = {}

    def push(self, val):
        self._stack[id(val)] = (len(self._stack), val)

    def distance(self, val):
        return len(self._stack) - self._stack[id(val)][0]

    def pop(self):
        self._stack.popitem()

    def __contains__(self, val):
        return id(val) in self._stack

def _get_fqn(obj):
    """Get module.type_name for a given type."""
    the_type = type(obj)
    module = the_type.__module__
    name = the_type.__qualname__
    return f"{module}.{name}"

def _int_to_bytes(i: int) -> bytes:
    num_bytes = (i.bit_length() + 8) // 8
    return i.to_bytes(num_bytes, "little", signed=True)

def _float_to_bytes(f: float) -> bytes:
    # Hashes the bits, since hash() collides (e.g. -1.0 and -2.0) and
    # 0.0 == -0.0 even though functions can tell them apart.
    return struct.pack('!d', f)

def _container_hash(obj: t.Any) -> bytes:
    obj_type = type(obj)
    tables = _current_hash_tables()
    if tables.repr_fast_path:
        if obj_type is dict:
            flat = (
                _NATIVE_TYPE_SET.issuperset(map(type, obj)) and
                _NATIVE_TYPE_SET.issuperset(map(type, obj.values()))
            )
        else:
            flat = (
                (obj_type is list or obj_type is tuple) and
                _NATIVE_TYPE_SET.issuperset(map(type, obj))
            )
        if flat:
            # The repr of a flat container of natives is an unambiguous
            # literal, so it can be hashed without visiting each item
            return hashlib.md5(b'repr:' + repr(obj).encode()).digest()
    h = hashlib.md5()
    h.update(_generate_hash(f'__{obj_type.__name__}'))
    hash_stack = state._current_stack
    scalar_hashers = tables.scalar_hashers
    for item in (obj.items() if isinstance(obj, dict) else obj):
        hash_func = scalar_hashers.get(type(item))
        if hash_func is not None:
            h.update(_call_hash_func(hash_func, item))
        else:
            h.update(_generate_hash_tracked(item, hash_stack))
    return h.digest()

def _slice_hash(x: slice) -> bytes:
    return _container_hash([x.start, x.step, x.stop])

def _range_hash(obj: t.Any) -> bytes:
    values = [obj.start, obj.stop, obj.step, getattr(obj, 'name', None)]
    return f'{type(obj).__name__}:'.encode() + _container_hash(values)

def _set_hash(obj: t.Any) -> bytes:
    # Sorted, since equal sets may iterate in a different order
    items = sorted(_generate_hash(item) for item in obj)
    return hashlib.md5(f'{type(obj).__name__}:{items}'.encode()).digest()

def _dataclass_hash(obj: t.Any) -> bytes:
    h = hashlib.new("md5")
    h.update(_get_fqn(obj).encode())
    for field in dataclasses.fields(obj):
        h.update(_generate_hash(field.name))
        h.update(_generate_hash(getattr(obj, field.name)))
    return h.digest()

def _partial_hash(obj: t.Any) -> bytes:
    h = hashlib.new("md5")
    h.update(_generate_hash(obj.args))
    h.update(_generate_hash(obj.func))
    h.update(_generate_hash(obj.keywords))
    return h.digest()

def _is_pandas_array(obj: t.Any) -> bool:
    """Whether the object is any kind of pandas Index or extension array."""
    if 'pandas' not in sys.modules:
        return False
    import pandas as pd
    return isinstance(obj, (pd.Index, pd.api.extensions.ExtensionArray))

def _pandas_dtype_hash(dtype: t.Any) -> bytes:
    categories = getattr(dtype, 'categories', None)
    if categories is None:
        return str(dtype).encode()
    # The categories and their order are not part of the dtype's name
    return f'category:{dtype.ordered}:'.encode() + _generate_hash(categories)

def _pandas_labels_hash(index: t.Any) -> bytes:
    # The per-row hashes of pandas ignore the names and dtypes of an Index
    levels = getattr(index, 'levels', [index])
    return _container_hash([
        *index.names, *(_pandas_dtype_hash(level.dtype) for level in levels)
    ])

def _pandas_hash(obj: t.Any) -> bytes:
    import pandas as pd

    h = hashlib.new("md5")
    h.update(type(obj).__name__.encode())
    if isinstance(obj, pd.MultiIndex):
        h.update(_pandas_labels_hash(obj))
        obj = obj.to_frame(index=False, name=list(range(obj.nlevels)))
    elif not isinstance(obj, (pd.Series, pd.DataFrame)):
        obj = pd.Series(obj)

    if _current_approximate() and len(obj) >= _DATAFRAME_ROWS_LARGE:
        # NOTE: Sampling makes the hash approximate, i.e. a difference
        # confined to the rows that were not sampled is not visible.
        # Sampling is positional and seeded so it is stable for a given
        # length and does not itself reorder the rows being compared.
        obj = obj.sample(n=_DATAFRAME_SAMPLE_SIZE, random_state=0)
    try:
        # The reduction over the per-row hashes must be order sensitive,
        # summing them would make any permutation of the rows hash alike.
        h.update(pd.util.hash_pandas_object(obj).to_numpy().tobytes())
        h.update(_pandas_labels_hash(obj.index))
        if isinstance(obj, pd.DataFrame):
            h.update(pd.util.hash_pandas_object(obj.columns).to_numpy().tobytes())
            h.update(_pandas_labels_hash(obj.columns))
            for column, dtype in obj.dtypes.items():
                h.update(f'{column}:'.encode() + _pandas_dtype_hash(dtype))
        else:
            h.update(f'{obj.name}:'.encode() + _pandas_dtype_hash(obj.dtype))
    except TypeError:
        # Use pickle if pandas cannot hash the object for example if
        # it contains unhashable objects.
        return b"%s" % pickle.dumps(obj, pickle.HIGHEST_PROTOCOL)
    return h.digest()

def _interval_hash(obj: t.Any) -> bytes:
    return b'interval:' + _container_hash([obj.left, obj.right, obj.closed])

def _period_hash(obj: t.Any) -> bytes:
    return f'period:{obj.freqstr}:{obj.ordinal}'.encode()

def _is_arrow(obj: t.Any) -> bool:
    """Whether the object is a PyArrow table, batch, array or scalar."""
    if 'pyarrow' not in sys.modules:
        return False
    import pyarrow as pa
    return isinstance(obj, (pa.Table, pa.RecordBatch, pa.ChunkedArray, pa.Array, pa.Scalar))

class _HashWriter(io.RawIOBase):
    """Hashes what is written to it, so that it need not be held in memory."""

    def __init__(self, hasher):
        self._hasher = hasher

    def writable(self):
        return True

    def write(self, data):
        self._hasher.update(data)
        return len(data)

def _arrow_hash(obj: t.Any) -> bytes:
    import pyarrow as pa

    h = hashlib.new("md5")
    h.update(type(obj).__name__.encode())
    if isinstance(obj, pa.Scalar):
        obj = pa.repeat(obj, 1)
    if isinstance(obj, pa.RecordBatch):
        obj = pa.Table.from_batches([obj])
    elif not isinstance(obj, pa.Table):
        obj = pa.table({'': obj})

    h.update(_int_to_bytes(obj.num_rows))
    rows = None
    if _current_approximate() and obj.num_rows >= _DATAFRAME_ROWS_LARGE:
        # NOTE: Sampling makes the hash approximate, see _pandas_hash
        import numpy as np
        rows = np.random.RandomState(0).randint(obj.num_rows, size=_DATAFRAME_SAMPLE_SIZE)
        rows.sort()
    offset = 0
    with pa.ipc.new_stream(_HashWriter(h), obj.schema) as writer:
        # Sampled per batch, since Table.take copies all the chunks into one
        for batch in obj.to_batches():
            end = offset + batch.num_rows
            if rows is not None:
                start, stop = np.searchsorted(rows, [offset, end])
                try:
                    batch = batch.take(pa.array(rows[start:stop] - offset))
                except pa.ArrowNotImplementedError:
                    # Not all types support take, e.g. string_view, so
                    # such a batch is hashed in full
                    pass
            writer.write_batch(batch)
            offset = end
    return h.digest()

def _polars_combine_hash_expr(columns):
    """
    Inspired by pd.core.util.hashing.combine_hash_arrays,
    rewritten to a Polars expression.
    """
    import polars as pl

    mult = pl.lit(1000003, dtype=pl.UInt64)
    initial_value = pl.lit(0x345678, dtype=pl.UInt64)
    increment = pl.lit(82520, dtype=pl.UInt64)
    final_addition = pl.lit(97531, dtype=pl.UInt64)

    out = initial_value
    num_items = len(columns)
    for i, col_name in enumerate(columns):
        col = pl.col(col_name).hash(seed=0)
        inverse_i = pl.lit(num_items - i, dtype=pl.UInt64)
        out = (out ^ col) * mult
        mult = mult + (increment + inverse_i + inverse_i)

    return out + final_addition

def _polars_hash(obj):
    import polars as pl

    hash_type = type(obj).__name__.encode()

    if isinstance(obj, pl.Series):
        obj = obj.to_frame()

    schema = obj.collect_schema()
    columns = schema.names()
    hash_columns = _container_hash([
        f'{name}:{dtype}' for name, dtype in zip(columns, schema.dtypes())
    ])

    # LazyFrame does not support len and sample
    # NOTE: Sampling makes the hash approximate, see _pandas_hash
    if _current_approximate():
        if hash_type != b"LazyFrame" and len(obj) >= _DATAFRAME_ROWS_LARGE:
            obj = obj.sample(n=_DATAFRAME_SAMPLE_SIZE, seed=0)
        elif hash_type == b"LazyFrame":
            count = obj.select(pl.col(columns[0]).count()).collect().item()
            if count >= _DATAFRAME_ROWS_LARGE:
                obj = obj.select(pl.all().sample(n=_DATAFRAME_SAMPLE_SIZE, seed=0))

    hash_expr = _polars_combine_hash_expr(columns)
    # The reduction over the per-row hashes must be order sensitive,
    # summing them would make any permutation of the rows hash alike.
    hash_frame = obj.select(hash_expr.alias('__panel_row_hash'))
    if hash_type == b"LazyFrame":
        hash_frame = hash_frame.collect()
    hash_data = hash_frame.to_series().to_numpy().tobytes()

    return hash_type + hash_data + hash_columns

def _numpy_hash(obj):
    h = hashlib.new("md5")
    h.update(_generate_hash(obj.shape))
    h.update(str(obj.dtype).encode())
    if _current_approximate() and obj.size >= _ARRAY_SIZE_LARGE:
        # NOTE: Sampling makes the hash approximate, i.e. a difference
        # confined to the elements that were not sampled is not visible.
        import numpy as np
        state = np.random.RandomState(0)
        obj = state.choice(obj.flat, size=_ARRAY_SAMPLE_SIZE)
    if obj.dtype.hasobject:
        # The buffer only holds the addresses of the items
        h.update(_container_hash(obj.ravel().tolist()))
    else:
        h.update(obj.tobytes())
    return h.digest()

def _numpy_scalar_hash(obj):
    # The bytes alone do not distinguish e.g. a day from a second
    return f'{getattr(obj, "dtype", "")}:'.encode() + obj.tobytes()

def _io_hash(obj):
    h = hashlib.new("md5")
    h.update(_generate_hash(obj.tell()))
    h.update(_generate_hash(obj.getvalue()))
    return h.digest()

_HashFuncKey: t.TypeAlias = str | type[t.Any] | tuple[type, ...] | Callable[[t.Any], bool]
_HashFuncValue: t.TypeAlias = bytes | Callable[[t.Any], bytes]

class _HashFuncs(dict[_HashFuncKey, _HashFuncValue]):
    """
    The registry of hash functions, which rebuilds the lookup tables
    derived from it whenever it is modified, since downstream libraries
    register their own hash functions by mutating it directly.
    """

    def __init__(self, mapping: dict[_HashFuncKey, _HashFuncValue]) -> None:
        super().__init__(mapping)
        self._lock = threading.RLock()

    def __setitem__(self, key, value):
        with self._lock:
            super().__setitem__(key, value)
            _rebuild_hash_tables()

    def __delitem__(self, key):
        with self._lock:
            super().__delitem__(key)
            _rebuild_hash_tables()

    # The same [misc] error is ignored on dict.__ior__ in typeshed, since an
    # in-place update cannot widen the key and value types the way | can.
    def __ior__(self, other):  # type: ignore[misc]
        with self._lock:
            super().update(other)
            _rebuild_hash_tables()
        return self

    def update(self, *args, **kwargs):
        with self._lock:
            super().update(*args, **kwargs)
            _rebuild_hash_tables()

    def clear(self):
        with self._lock:
            super().clear()
            _rebuild_hash_tables()

    def pop(self, *args):
        with self._lock:
            value = super().pop(*args)
            _rebuild_hash_tables()
        return value

    def popitem(self):
        with self._lock:
            item = super().popitem()
            _rebuild_hash_tables()
        return item

    def setdefault(self, key, default=None):
        with self._lock:
            value = super().setdefault(key, default)
            _rebuild_hash_tables()
        return value

    def replace(self, mapping):
        with self._lock:
            super().clear()
            super().update(mapping)
            _rebuild_hash_tables()

_hash_funcs: _HashFuncs = _HashFuncs({
    # Types
    # NOTE: Enum comes first so that IntEnum and StrEnum members are not
    # matched by plain int or str.
    enum.Enum    : lambda obj: f'enum:{_get_fqn(obj)}.{obj.name}'.encode(),
    # NOTE: The scalar hashes are prefixed with their type since the
    # values themselves do not distinguish them, e.g. 0, 0.0, False and
    # b'\x00' would otherwise all hash alike and share a cached result.
    int          : lambda obj: b'int:' + _int_to_bytes(obj),
    str          : lambda obj: b'str:' + obj.encode(),
    float        : lambda obj: b'float:' + _float_to_bytes(obj),
    bool         : lambda obj: b'bool:1' if obj is True else b'bool:0',
    type(None)   : lambda obj: b'none',
    slice: _slice_hash,
    (bytes, bytearray) : lambda obj: b'bytes:' + bytes(obj),
    (list, tuple, dict): _container_hash,
    pathlib.Path       : lambda obj: str(obj).encode(),
    functools.partial  : _partial_hash,
    unittest.mock.Mock : lambda obj: _int_to_bytes(id(obj)),
    (io.StringIO, io.BytesIO): _io_hash,
    dt.date      : lambda obj: f'{type(obj).__name__}{obj}'.encode(),
    (dt.time, dt.timedelta): lambda obj: f'{type(obj).__name__}{obj}'.encode(),
    # Value types that would otherwise fall through to id(), which a
    # temporary argument hands on to the next call once it is freed
    uuid.UUID          : lambda obj: b'uuid:' + obj.bytes,
    decimal.Decimal    : lambda obj: b'decimal:' + str(obj).encode(),
    fractions.Fraction : lambda obj: f'fraction:{obj.numerator}/{obj.denominator}'.encode(),
    (ipaddress.IPv4Address, ipaddress.IPv6Address): lambda obj: b'ip:' + obj.packed,
    # Fully qualified type strings
    'builtins.set'               : _set_hash,
    'builtins.frozenset'         : _set_hash,
    'builtins.range'             : _range_hash,
    'builtins.complex'           : lambda obj: b'complex:' + struct.pack('!dd', obj.real, obj.imag),
    'builtins.dict_keys'         : _container_hash,
    'builtins.dict_values'       : _container_hash,
    'collections.deque'          : lambda obj: b'deque:' + _container_hash([obj.maxlen, *obj]),
    'numpy.ndarray'              : _numpy_hash,
    # Pandas >=3 imports
    'pandas.DataFrame'           : _pandas_hash,
    'pandas.Series'              : _pandas_hash,
    'pandas.Index'               : _pandas_hash,
    'pandas.RangeIndex'          : _range_hash,
    'pandas.Interval'            : _interval_hash,
    'pandas.Period'              : _period_hash,
    # Pandas <3 imports
    'pandas.core.series.Series'  : _pandas_hash,
    'pandas.core.frame.DataFrame': _pandas_hash,
    'pandas.core.indexes.base.Index': _pandas_hash,
    'pandas.core.indexes.numeric.Int64Index': _pandas_hash,
    'pandas.core.indexes.range.RangeIndex': _range_hash,
    'pandas._libs.interval.Interval': _interval_hash,
    'pandas._libs.tslibs.period.Period': _period_hash,
    'builtins.mappingproxy'      : lambda obj: _container_hash(dict(obj)),
    'builtins.dict_items'        : lambda obj: _container_hash(dict(obj)),
    'builtins.getset_descriptor' : lambda obj: obj.__qualname__.encode(),
    "numpy.ufunc"                : lambda obj: obj.__name__.encode(),
    "polars.series.series.Series": _polars_hash,
    "polars.dataframe.frame.DataFrame": _polars_hash,
    "polars.lazyframe.frame.LazyFrame": _polars_hash,
    # Functions
    inspect.isbuiltin          : lambda obj: obj.__name__.encode(),
    inspect.ismodule           : lambda obj: obj.__name__.encode(),
    lambda x: dataclasses.is_dataclass(x) and not isinstance(x, type): _dataclass_hash,
    lambda x: hasattr(x, "tobytes") and x.shape == (): _numpy_scalar_hash,  # Single numpy dtype like: np.int32
    **{name: b'0' for name in _FFI_TYPE_NAMES},
})

_BUILTIN_TYPES = frozenset(
    v for v in vars(builtins).values() if isinstance(v, type)
)

_SAFE_DESCRIPTOR_TYPES = (
    types.MethodDescriptorType,
    types.WrapperDescriptorType,
    types.ClassMethodDescriptorType,
)

class _WeakRef:
    """Marks a weak reference held inside a cached custom _HashTables."""

    __slots__ = ('ref',)

    def __init__(self, ref: weakref.ref[t.Any]) -> None:
        self.ref = ref

class _WeakTypeTuple:
    """Stores a tuple of types using weak references for non-builtin types."""

    __slots__ = ('items',)

    def __init__(self, items: tuple[t.Any, ...]) -> None:
        self.items = items

def _resolve_type_tuple(item: t.Any) -> t.Any:
    if isinstance(item, _WeakTypeTuple):
        resolved = []
        for el in item.items:
            target = _resolve_type_tuple(el)
            if target is not None and target != ():
                resolved.append(target)
        return tuple(resolved)
    if isinstance(item, _WeakRef):
        return item.ref()
    return item

def _is_immortal_custom_obj(obj: t.Any) -> bool:
    if obj is None:
        return True
    obj_type = type(obj)
    if obj_type is str or obj_type is bytes:
        return True
    if isinstance(obj, type):
        try:
            return obj in _BUILTIN_TYPES
        except TypeError:
            return False
    if obj_type in _SAFE_DESCRIPTOR_TYPES:
        objclass = getattr(obj, '__objclass__', None)
        return isinstance(objclass, type) and objclass in _BUILTIN_TYPES
    return False

def _wrap_value(value: t.Any) -> tuple[bool, t.Any]:
    if _is_immortal_custom_obj(value):
        return True, value
    try:
        return True, _WeakRef(weakref.ref(value))
    except TypeError:
        return False, None

def _wrap_key(key: t.Any) -> tuple[bool, t.Any]:
    key_type = type(key)
    if key_type is str:
        return True, key
    if isinstance(key, str):
        return False, None
    if isinstance(key, type):
        try:
            if key in _BUILTIN_TYPES:
                return True, key
        except TypeError:
            return False, None
        try:
            ref = weakref.ref(key)
            hash(ref)
            return True, _WeakRef(ref)
        except TypeError:
            return False, None
    if key_type is tuple:
        wrapped_items = []
        has_weak = False
        for item in key:
            if not (isinstance(item, type) or type(item) is tuple):
                return False, None
            ok, wrapped = _wrap_key(item)
            if not ok:
                return False, None
            if isinstance(wrapped, (_WeakRef, _WeakTypeTuple)):
                has_weak = True
            wrapped_items.append(wrapped)
        if not has_weak:
            return True, key
        return True, _WeakTypeTuple(tuple(wrapped_items))
    if isinstance(key, tuple):
        return False, None
    if _is_immortal_custom_obj(key):
        return True, key
    try:
        return True, _WeakRef(weakref.ref(key))
    except TypeError:
        return False, None

def _wrap_custom_items(
    items: tuple[tuple[t.Any, t.Any], ...],
) -> tuple[tuple[t.Any, t.Any], ...] | None:
    stored = []
    for key, val in items:
        ok_k, wrapped_k = _wrap_key(key)
        if not ok_k:
            return None
        ok_v, wrapped_v = _wrap_value(val)
        if not ok_v:
            return None
        stored.append((wrapped_k, wrapped_v))
    return tuple(stored)

def _match_stored(actual: t.Any, stored: t.Any) -> bool:
    if isinstance(stored, _WeakRef):
        target = stored.ref()
        return target is not None and target is actual
    if isinstance(stored, _WeakTypeTuple):
        if type(actual) is not tuple or len(actual) != len(stored.items):
            return False
        return all(_match_stored(a, s) for a, s in zip(actual, stored.items))
    return actual is stored

def _lookup_hash_func(obj, tables):
    """
    Resolves the hash function registered for an object, and whether
    the match depends on its type alone, so that it may be memoized
    per type.
    """
    obj_type = type(obj)
    if tables.weak_type_funcs:
        try:
            hash_func = tables.weak_type_funcs.get(weakref.ref(obj_type))
        except TypeError:
            hash_func = None
        if hash_func is not None:
            return hash_func, True
    hash_funcs = tables.funcs
    # Exact type matches come first so that a subclass does not pick up
    # the hash function of its base, e.g. bool being hashed as an int,
    # and so that a custom hash function for a type the defaults
    # register by name, e.g. pandas.DataFrame, takes precedence
    hash_func = hash_funcs.get(obj_type)
    if hash_func is not None:
        return hash_func, True
    hash_func = hash_funcs.get(_get_fqn(obj))
    if hash_func is not None:
        return hash_func, True
    by_type = not isinstance(obj, type)
    for is_predicate, otype, hash_func in tables.scan_entries:
        if is_predicate:
            # Predicates may depend on the instance, not just its type
            by_type = False
            if isinstance(otype, _WeakRef):
                otype = otype.ref()
                if otype is None:
                    continue
            if otype(obj):
                return hash_func, False
        else:
            if isinstance(otype, _WeakRef):
                otype = otype.ref()
                if otype is None:
                    continue
            elif isinstance(otype, _WeakTypeTuple):
                otype = _resolve_type_tuple(otype)
                if not otype:
                    continue
            if isinstance(obj, otype):
                return hash_func, by_type
    return None, by_type

def _find_hash_func(obj, tables):
    obj_type = type(obj)
    func_cache = tables.func_cache
    cache_key = weakref.ref(obj_type) if tables.weak_keys else obj_type
    try:
        return func_cache[cache_key]
    except KeyError:
        pass
    hash_func, by_type = _lookup_hash_func(obj, tables)
    if by_type:
        if len(func_cache) >= _HASH_FUNC_CACHE_MAX_ITEMS:
            func_cache.clear()
        func_cache[cache_key] = hash_func
    return hash_func

_NATIVE_SAMPLES = (b'', '', 0.0, 0, False, bytearray(), None)

class _HashTables:
    """
    The lookup tables derived from one set of hash functions. They are
    replaced rather than updated when the hash functions change, so a
    hash computed concurrently always sees one consistent set.
    """

    __slots__ = (
        '__weakref__', '_derived', '_derived_evict', 'func_cache', 'funcs',
        'repr_fast_path', 'scalar_hashers', 'scan_entries',
        'weak_keys', 'weak_type_funcs',
    )

    def __init__(
        self,
        funcs: dict[t.Any, t.Any],
        *,
        weak_type_funcs: dict[weakref.ref[type], t.Any] | None = None,
        scan_entries: list[tuple[bool, t.Any, t.Any]] | None = None,
        weak_keys: bool = False,
        track_derived: bool = False,
    ):
        self.funcs = funcs
        self.weak_keys = weak_keys
        self.weak_type_funcs = weak_type_funcs
        self._derived: dict[
            weakref.ref[_CustomTables],
            tuple[tuple[tuple[t.Any, t.Any], ...], _HashTables],
        ] | None
        self._derived_evict: Callable[[weakref.ref[_CustomTables]], None] | None
        if track_derived:
            self._derived = {}
            self_ref = weakref.ref(self)

            def _evict(ref: weakref.ref[_CustomTables], _self_ref=self_ref) -> None:
                tables = _self_ref()
                if tables is not None and tables._derived is not None:
                    tables._derived.pop(ref, None)

            self._derived_evict = _evict
        else:
            self._derived = None
            self._derived_evict = None
        # Memo of _find_hash_func results for types whose lookup does
        # not depend on the instance
        self.func_cache: dict[t.Any, t.Any] = {}
        # The entries not keyed by name, in order, each marked as a
        # predicate or a type to match with isinstance
        if scan_entries is not None:
            self.scan_entries = scan_entries
        else:
            self.scan_entries = [
                (not isinstance(key, (type, tuple)), key, hash_func)
                for key, hash_func in funcs.items() if not isinstance(key, str)
            ]
        # Hash functions for the native scalar types, so that a scalar
        # is hashed with one dict lookup
        self.scalar_hashers: dict[type, t.Any] = {}
        for sample in _NATIVE_SAMPLES:
            hash_func, _ = _lookup_hash_func(sample, self)
            if hash_func is not None:
                self.scalar_hashers[type(sample)] = hash_func
        # Whether flat containers of native scalars may be hashed from
        # their repr in one go, which is only sound while every native
        # type is hashed by its default hash function
        self.repr_fast_path = all(
            self.scalar_hashers.get(native) is hash_func
            for native, hash_func in _DEFAULT_SCALAR_HASHERS.items()
        )

_DEFAULT_TABLES: _HashTables

def _rebuild_hash_tables():
    global _DEFAULT_TABLES
    tables = _HashTables(dict(_hash_funcs), track_derived=True)
    with _HASH_MAP_LOCK:
        _HASH_MAP.clear()
        _DEFAULT_TABLES = tables

def _custom_tables(hash_funcs) -> _HashTables:
    return _HashTables({**_DEFAULT_TABLES.funcs, **hash_funcs})

def _build_weak_custom_tables(
    default_tables: _HashTables,
    items: tuple[tuple[t.Any, t.Any], ...],
    stored_items: tuple[tuple[t.Any, t.Any], ...],
) -> _HashTables:
    custom_by_key: dict[t.Any, tuple[t.Any, t.Any]] = {}
    for (key, _), stored in zip(items, stored_items):
        custom_by_key[key] = stored

    funcs: dict[t.Any, t.Any] = {}
    weak_type_funcs: dict[weakref.ref[type], t.Any] = {}
    scan_entries: list[tuple[bool, t.Any, t.Any]] = []

    def emit(raw_key: t.Any, stored_key: t.Any, stored_val: t.Any) -> None:
        if isinstance(raw_key, str):
            funcs[stored_key] = stored_val
        elif isinstance(raw_key, type):
            if isinstance(stored_key, _WeakRef):
                weak_type_funcs[stored_key.ref] = stored_val
            else:
                funcs[stored_key] = stored_val
            scan_entries.append((False, stored_key, stored_val))
        elif isinstance(raw_key, tuple):
            scan_entries.append((False, stored_key, stored_val))
        else:
            scan_entries.append((True, stored_key, stored_val))

    for key, default_val in default_tables.funcs.items():
        if key in custom_by_key:
            stored_key, stored_val = custom_by_key[key]
            emit(key, stored_key, stored_val)
        else:
            emit(key, key, default_val)
    for key, (stored_key, stored_val) in custom_by_key.items():
        if key not in default_tables.funcs:
            emit(key, stored_key, stored_val)

    return _HashTables(
        funcs,
        weak_type_funcs=weak_type_funcs or None,
        scan_entries=scan_entries,
        weak_keys=True,
    )

class _CustomTables:
    """
    Memoizes custom _HashTables per wrapper on the active _DEFAULT_TABLES
    using weak references for both the wrapper and removable custom keys
    or callables, so removed registry entries and custom entries collect
    before the next call and tables are freed with the wrapper.
    """

    __slots__ = ('__weakref__', '_lookup_ref')

    def __init__(self) -> None:
        self._lookup_ref: weakref.ref[_CustomTables] = weakref.ref(self)

    def get(self, hash_funcs) -> tuple[_HashTables | None, tuple[tuple[t.Any, t.Any], ...] | None]:
        default_tables = _DEFAULT_TABLES
        derived = default_tables._derived
        if not hash_funcs:
            if derived is not None:
                derived.pop(self._lookup_ref, None)
            return None, None
        items = tuple(hash_funcs.items())
        if not items:
            if derived is not None:
                derived.pop(self._lookup_ref, None)
            return None, None
        cached = derived.get(self._lookup_ref) if derived is not None else None
        if cached is not None:
            cached_items, cached_tables = cached
            if len(items) == len(cached_items):
                for (k1, v1), (k2, v2) in zip(items, cached_items):
                    if not (_match_stored(k1, k2) and _match_stored(v1, v2)):
                        break
                else:
                    return cached_tables, items
        stored_items = _wrap_custom_items(items)
        if stored_items is None:
            if derived is not None:
                derived.pop(self._lookup_ref, None)
            return _HashTables({**default_tables.funcs, **dict(items)}), items
        tables = _build_weak_custom_tables(default_tables, items, stored_items)
        if derived is not None:
            derived[weakref.ref(self, default_tables._derived_evict)] = (stored_items, tables)
        return tables, items

_rebuild_hash_tables()

_DEFAULT_SCALAR_HASHERS.update(_DEFAULT_TABLES.scalar_hashers)

def _call_hash_func(hash_func, obj):
    if isinstance(hash_func, _WeakRef):
        hash_func = hash_func.ref()
    try:
        return hash_func(obj)
    except BaseException as e:
        raise ValueError(
            f'User hash function {hash_func!r} failed for input '
            f'{obj!r} with following error: {type(e).__name__}("{e}").'
        ) from e

def _class_hash(cls: type) -> bytes:
    """
    Hashes a class by a token that is never reused, unlike its id() or
    its name, since apps and notebooks recreate their classes.
    """
    try:
        if cls in _BUILTIN_TYPES:
            return b'class:' + cls.__qualname__.encode()
        return b'class:' + _CLASS_TOKENS.setdefault(cls, uuid.uuid4().bytes)
    except TypeError:
        # The metaclass makes the class unhashable
        raise ValueError(f'Could not hash object of type {type(cls).__name__}') from None

def _generate_hash_inner(obj):
    hash_func = _find_hash_func(obj, _current_hash_tables())
    if hash_func is not None:
        return _call_hash_func(hash_func, obj)
    if hasattr(obj, '__reduce__') and inspect.isclass(obj):
        h = hashlib.md5()
        try:
            reduce_data = obj.__reduce__()
        except BaseException:
            return _class_hash(obj)
        for item in reduce_data:
            h.update(_generate_hash(item))
        return h.digest()
    if _is_pandas_array(obj):
        # Not in the registry, so that a custom hash function for pd.Index
        # still applies to its subclasses
        return _pandas_hash(obj)
    if _is_arrow(obj):
        # Not in the registry, so that a custom hash function for a base
        # class such as pa.Array still applies to its subclasses
        return _arrow_hash(obj)
    return _int_to_bytes(id(obj))

def _generate_hash_tracked(obj, hash_stack):
    # Break recursive cycles.
    if obj in hash_stack:
        # Encodes which ancestor is referenced, otherwise distinct cyclic
        # structures, e.g. a reference to the root vs. to a nested
        # container, would hash alike.
        return _CYCLE_PLACEHOLDER + _int_to_bytes(hash_stack.distance(obj))
    hash_stack.push(obj)
    try:
        return _generate_hash_inner(obj)
    finally:
        hash_stack.pop()

def _generate_hash(obj):
    # Scalars cannot take part in a cycle, so they skip the cycle stack
    hash_func = _current_hash_tables().scalar_hashers.get(type(obj))
    if hash_func is not None:
        return _call_hash_func(hash_func, obj)
    return _generate_hash_tracked(obj, state._current_stack)

def _key(obj, _seen=None):
    """
    Returns a hashable key uniquely describing an object, or
    _INDETERMINATE if no such key can cheaply be derived.

    The key is used to memoize computed hashes in _HASH_MAP, so it may
    only be derived from values that are cheap to key, immutable and
    compare (and hash) unambiguously. In particular it must include the
    type, since 0, 0.0 and False are equal and hash alike, and it must
    not be derived from the identity of a mutable object, since the
    address may be recycled and the contents may change in place.
    """
    obj_type = type(obj)
    if obj_type in _KEY_TYPES:
        return (obj_type.__name__, obj)
    elif obj_type is tuple or obj_type is list:
        if _KEY_TYPES.issuperset(map(type, obj)):
            # Equal natives of one type are interchangeable, so the types
            # and the values need not be paired up
            return (f'__{obj_type.__name__}', tuple(map(type, obj)), tuple(obj))
    elif obj_type is dict:
        if (_KEY_TYPES.issuperset(map(type, obj)) and
            _KEY_TYPES.issuperset(map(type, obj.values()))):
            return (
                '__dict', tuple(map(type, obj)), tuple(obj),
                tuple(map(type, obj.values())), tuple(obj.values())
            )
    if obj_type is bytearray:
        return ('bytearray', bytes(obj))
    elif obj_type is float:
        return ('float', _float_to_bytes(obj))
    elif obj_type in (list, tuple, dict):
        if _seen is None:
            _seen = set()
        if id(obj) in _seen:
            return _INDETERMINATE
        _seen.add(id(obj))
        try:
            if isinstance(obj, dict):
                items = []
                for k, v in obj.items():
                    kkey, vkey = _key(k, _seen), _key(v, _seen)
                    if kkey is _INDETERMINATE or vkey is _INDETERMINATE:
                        return _INDETERMINATE
                    items.append((kkey, vkey))
                keys = tuple(items)
            else:
                keys = tuple(_key(item, _seen) for item in obj)
            if any(key is _INDETERMINATE for key in keys):
                return _INDETERMINATE
            return (f'__{type(obj).__name__}', keys)
        finally:
            _seen.remove(id(obj))
    return _INDETERMINATE

def _memoize_hash(tables, key, hash_value):
    """
    Stores a computed hash in the bounded _HASH_MAP.
    """
    with _HASH_MAP_LOCK:
        if tables is not _DEFAULT_TABLES or key in _HASH_MAP:
            return
        while len(_HASH_MAP) >= _HASH_MAP_MAX_ITEMS:
            # dicts preserve insertion order, so this evicts FIFO
            del _HASH_MAP[next(iter(_HASH_MAP))]
        _HASH_MAP[key] = hash_value

def _closure_key(func):
    """
    Returns a hash of the values a function closes over at the time it
    is decorated.

    Functions are bucketed by the file and name they were defined with,
    so that a function recreated for each session shares a cache. Two
    functions generated by the same factory share both, therefore the
    values they close over have to be part of the key, otherwise e.g.
    times2 and times3 returned by a multiplier factory would collide.

    This is computed once, when the function is decorated, so that
    rebinding or mutating the captured values later does not move the
    function to a different cache.
    """
    cells = getattr(func, '__closure__', None) or ()
    if not cells:
        return b''
    h = hashlib.new("md5")
    for cell in cells:
        try:
            contents = cell.cell_contents
        except ValueError:
            # The cell is empty, e.g. a function referring to itself
            h.update(b'__empty_cell')
            continue
        try:
            h.update(_generate_hash(contents))
        except ValueError:
            h.update(_int_to_bytes(id(contents)))
    return h.digest()

def _cleanup_cache(cache, policy, max_items, time):
    """
    Deletes items from the cache according to the (lowercase) policy
    until there is room for one more.
    """
    while len(cache) >= max_items:
        if policy == 'fifo' or (policy == 'lru' and type(cache) is dict):
            # Hits move the entry of a dict to its end, so the first key
            # is the oldest and the least recently used one
            key = next(iter(cache))
        elif policy == 'lru':
            oldest = float('inf')
            for candidate, entry in cache.items():
                # Keep the existing last-entry-wins behavior for tied timestamps.
                if entry[3] <= oldest:
                    key, oldest = candidate, entry[3]
        else:
            key = min(cache.items(), key=lambda o: o[1][2])[0]
        del cache[key]

class _StoreLock:
    __slots__ = ('_lock', 'generation')

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.generation = 0

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> bool:
        return self._lock.__enter__()

    def __exit__(self, *exc) -> None:
        self._lock.__exit__(*exc)

    def is_current(self, func_hash: str, generation: int) -> bool:
        return _STORE_LOCKS.get(func_hash) is self and self.generation == generation


class _SessionCache:
    def __init__(self):
        self.token = uuid.uuid4().hex
        self.active = True
        self.hashes: dict[object, set[str]] = {}

    def clear(self, session_context):
        _PENDING_SESSION_CLEARS.append(self)
        _drain_session_clears()


def _session_cache(doc):
    session = _SESSION_CACHES.get(doc)
    if session is not None and session.active:
        return session
    with _STORES_LOCK:
        session = _SESSION_CACHES.get(doc)
        if session is None or not session.active:
            session = _SessionCache()
            if doc.session_context:
                doc.on_session_destroyed(session.clear)
            finalize(doc, _PENDING_SESSION_CLEARS.append, session)
            _SESSION_CACHES[doc] = session
        return session


def _drain_session_clears():
    if not _PENDING_SESSION_CLEARS:
        return
    memory_stores = []
    with _STORES_LOCK:
        while _PENDING_SESSION_CLEARS:
            session = _PENDING_SESSION_CLEARS.popleft()
            session.active = False
            keys = set().union(*session.hashes.values())
            session.hashes.clear()
            for key in keys:
                store = state._memoize_cache.pop(key, None)
                lock = _STORE_LOCKS.pop(key, None)
                if store is None:
                    continue
                if hasattr(store, 'directory'):
                    with lock or nullcontext():
                        store.clear()
                        store.cache.close()
                else:
                    memory_stores.append((store, lock))
    for store, lock in memory_stores:
        with lock or nullcontext():
            store.clear()

def _memo_store(func_hash, to_disk, cache_path, *, create=True, session=None):
    """
    Returns the memoization store for a bucket and the lock guarding
    it, creating them once.
    """
    store_lock = _STORE_LOCKS.get(func_hash)
    store = state._memoize_cache.get(func_hash)
    # A concurrent clear can replace both between the two lookups.
    if store is not None and store_lock is not None and _STORE_LOCKS.get(func_hash) is store_lock:
        if session is not None and not session.active:
            return None, None
        return store, store_lock
    with _STORES_LOCK:
        if session is not None and not session.active:
            return None, None
        store = state._memoize_cache.get(func_hash)
        if store is None:
            if not create:
                return None, None
            if to_disk:
                from diskcache import Index
                store = Index(os.path.join(cache_path, func_hash))
            else:
                store = {}
            state._memoize_cache[func_hash] = store
        store_lock = _STORE_LOCKS.get(func_hash)
        if store_lock is None:
            store_lock = _STORE_LOCKS[func_hash] = _StoreLock()
    return store, store_lock

def _cleanup_ttl(cache, ttl, time):
    """
    Deletes items in the cache if their TTL (time-to-live) has expired.
    """
    expired = [key for key, (_, ts, _, _) in cache.items() if (time-ts) > ttl]
    for key in expired:
        cache.pop(key, None)

@contextmanager
def _hash_context(hash_funcs, approximate=True, _keepalive=None):
    token = _APPROXIMATE.set(approximate)
    if isinstance(hash_funcs, _HashTables):
        tables = hash_funcs
    elif hash_funcs:
        tables = _custom_tables(hash_funcs)
    else:
        tables = None
    scope = _HashTablesScope(tables, approximate)
    tables_token = _HASH_TABLES.set(scope)
    # A nested cache call can hash an ancestor without forming a cycle.
    stack = state._current_stack
    outer = stack._stack
    if outer:
        stack._stack = {}
    try:
        yield
    finally:
        if outer:
            stack._stack = outer
        scope.tables = None
        scope.active = False
        _HASH_TABLES.reset(tables_token)
        _APPROXIMATE.reset(token)

def _hash_arguments(args, kwargs):
    hasher = hashlib.md5()
    if args:
        hasher.update(_generate_hash(args))
    if kwargs:
        hasher.update(_generate_hash(kwargs))
    return hasher.hexdigest()

def _compute_hash(hash_funcs, args, kwargs, approximate=True, tables=None, keepalive=None):
    if hash_funcs or tables is not None:
        with _hash_context(tables if tables is not None else hash_funcs, approximate, keepalive):
            return _hash_arguments(args, kwargs)

    # Pin one registry for the whole traversal, but don't retain removed rules in the memo.
    tables = _DEFAULT_TABLES
    key = _INDETERMINATE
    args_key = _key(args)
    if args_key is not _INDETERMINATE:
        kwargs_key = _key(kwargs)
        if kwargs_key is not _INDETERMINATE:
            key = (weakref.ref(tables), args_key, kwargs_key, approximate)
            hash_value = _HASH_MAP.get(key)
            if hash_value is not None:
                return hash_value
    with _hash_context(tables, approximate):
        hash_value = _hash_arguments(args, kwargs)
    if key is not _INDETERMINATE:
        _memoize_hash(tables, key, hash_value)
    return hash_value

#---------------------------------------------------------------------
# Public API
#---------------------------------------------------------------------

def compute_hash(func, hash_funcs, args, kwargs, approximate=True):
    """
    Computes a hash given a function and its arguments.

    Parameters
    ----------
    func: callable
        The function to cache.
    hash_funcs: dict
        A dictionary of custom hash functions indexed by type
    args: tuple
        Arguments to hash
    kwargs: dict
        Keyword arguments to hash
    approximate: bool
        Whether DataFrames, Series and arrays above 100k rows (or
        elements) may be hashed from a sample of their contents.
    """
    return _compute_hash(hash_funcs, args, kwargs, approximate)

@t.overload
def cache(
    func: t.Literal[None] = ...,
    hash_funcs: dict[type[t.Any], Callable[[t.Any], bytes]] | None = ...,
    max_items: int | None = ...,
    policy: t.Literal['FIFO', 'LRU', 'LFU'] = ...,
    ttl: float | None = ...,
    to_disk: bool = ...,
    cache_path: str | os.PathLike | None = ...,
    per_session: bool = ...,
    approximate: bool = ...,
) -> Callable[[Callable[_P, _R]], _CachedFunc[Callable[_P, _R]]]:
    ...

@t.overload
def cache(
    func: Callable[_P, _R],
    hash_funcs: dict[type[t.Any], Callable[[t.Any], bytes]] | None = ...,
    max_items: int | None = ...,
    policy: t.Literal['FIFO', 'LRU', 'LFU'] = ...,
    ttl: float | None = ...,
    to_disk: bool = ...,
    cache_path: str | os.PathLike | None = ...,
    per_session: bool = ...,
    approximate: bool = ...,
) -> _CachedFunc[Callable[_P, _R]]:
    ...

def cache(
    func: Callable[_P, _R] | None = None,
    hash_funcs: dict[type[t.Any], Callable[[t.Any], bytes]] | None = None,
    max_items: int | None = None,
    policy: t.Literal['FIFO', 'LRU', 'LFU'] = 'LRU',
    ttl: float | None = None,
    to_disk: bool = False,
    cache_path: str | os.PathLike | None = None,
    per_session: bool = False,
    approximate: bool = True,
) -> _CachedFunc[Callable[_P, _R]] | Callable[[Callable[_P, _R]], _CachedFunc[Callable[_P, _R]]]:
    """
    Memoizes functions for a user session. Can be used as function annotation or just directly.

    For global caching across user sessions use `pn.state.as_cached`.

    Cached results are stored and handed out as they are, i.e. every hit
    returns the very same object. Mutating a returned value therefore
    changes what later hits see, so treat results as read-only or copy
    them before modifying.

    Arguments are hashed by their contents on every call, so a cache hit
    on a large DataFrame or array still costs a pass over the data. By
    default inputs above 100k rows (or elements) are hashed from a fixed
    pseudo-random sample of 100k rows, which makes the hash approximate:
    a difference confined to the rows that were not sampled is invisible
    and returns the previously cached result. Set ``approximate=False``
    to hash all the data, or pass a ``hash_funcs`` entry for the type to
    hash such inputs some other way, e.g. by a version or timestamp you
    maintain yourself.

    Arguments that are mutated in place between calls are also invisible
    once the result has been cached, since the mutated object may hash
    the same as the object that was cached.

    Parameters
    ----------
    func: callable
        The function to cache.
    hash_funcs: dict or None
        A dictionary mapping from a type to a function which returns
        a hash for an object of that type. If provided this will
        override the default hashing function provided by Panel.
    max_items: int or None
        The maximum items to keep in the cache. Default is None, which does
        not limit number of items stored in the cache.
    policy: str
        A caching policy when max_items is set, must be one of:
          - FIFO: First in - First out
          - LRU: Least recently used
          - LFU: Least frequently used
    ttl: float or None
        The number of seconds to keep an item in the cache, or None if
        the cache should not expire. The default is None.
    to_disk: bool
        Whether to cache to disk using diskcache.
    cache_path: str
        Directory to cache to on disk (if not provided default will be
        inherited from config.cache_path).
    per_session: bool
        Whether to cache data only for the current session. In this case
        ``.clear()`` only clears the current document's cache. Without a
        document it only clears results cached without a document. Use
        ``pn.state.clear_caches()`` to clear all cached functions across
        all sessions in the current process.
    approximate: bool
        Whether DataFrames, Series and arrays above 100k rows (or
        elements) may be hashed from a sample of their contents, which
        is cheaper but can return the result cached for a different
        input. Set to False to hash all the data.
    """
    if policy.lower() not in ('fifo', 'lru', 'lfu'):
        raise ValueError(
            f"Cache policy must be one of 'FIFO', 'LRU' or 'LFU', not {policy}."
        )
    policy = policy.lower()  # type: ignore[assignment]

    if cache_path is None:
        cache_path = config.cache_path

    hash_funcs = hash_funcs or None
    if func is None:
        def decorator(func: Callable[_P, _R]) -> _CachedFunc[Callable[_P, _R]]:
            return cache(
                func=func,
                hash_funcs=hash_funcs,
                max_items=max_items,
                policy=policy,
                ttl=ttl,
                to_disk=to_disk,
                cache_path=cache_path,
                per_session=per_session,
                approximate=approximate,
            )
        return decorator
    custom_tables = _CustomTables() if hash_funcs is not None else None
    func_hashes = [None] # noqa

    # Computed once so that mutating or rebinding a captured value does
    # not move the function to a different cache.
    tables, keepalive = custom_tables.get(hash_funcs) if custom_tables is not None else (None, None)
    with _hash_context(tables, approximate, keepalive):
        closure_key = _closure_key(func)
    del tables, keepalive

    # If the function is defined inside a bokeh/panel application it is
    # recreated for each session, therefore we cache by file, class and
    # qualified function name. Since that is shared by all functions a
    # factory generates we also key on the values the function closes
    # over, and on the settings so that two decorations of one function
    # with e.g. a different ttl or to_disk do not share a cache.
    func_name = func.__name__
    qualname = getattr(func, '__qualname__', func_name)
    module = sys.modules.get(func.__module__)
    fname = '__main__' if func.__module__ == '__main__' else getattr(module, '__file__', None)
    if fname is None:
        fname = uuid.uuid4().hex
    settings = (
        max_items, policy, ttl, to_disk, str(cache_path) if to_disk else None,
        per_session, approximate
    )
    # The usage counts and access times only serve eviction
    track_usage = max_items is not None
    lru_dict = track_usage and policy == 'lru' and not to_disk
    # The bucket and the time of its last ttl sweep per method owner and
    # session, since the bucket hash is otherwise fixed for the function
    buckets: dict[tuple, tuple[str, list[float]]] = {}
    # The session must remember evicted buckets without retaining the wrapper.
    wrapper_key = object()

    def lookup(args, kwargs):
        _drain_session_clears()
        doc = state.curdoc if per_session else None
        session = _session_cache(doc) if doc is not None else None
        # Handle param.depends method by adding parameters to arguments
        is_method = args and getattr(type(args[0]), func_name, None) is wrapped_func
        hash_args, hash_kwargs = args, kwargs
        if is_method and isinstance(args[0], param.Parameterized):
            dinfo = getattr(wrapped_func, '_dinfo', {})
            hash_args = tuple(getattr(args[0], d) for d in dinfo.get('dependencies', ())) + args[1:]
            hash_kwargs = dict(dinfo.get('kw', {}), **kwargs)
        tables, keepalive = custom_tables.get(hash_funcs) if custom_tables is not None else (None, None)
        hash_value = _compute_hash(hash_funcs, hash_args, hash_kwargs, approximate, tables, keepalive)

        time = _TIME_FN()

        scope = (
            type(args[0]).__name__ if is_method else None,
            session.token if session is not None else None,
        )
        bucket = buckets.get(scope)
        if bucket is None:
            if len(buckets) >= _MAX_BUCKETS:
                buckets.clear()
            if is_method:
                func_hash = (fname, scope[0], qualname)
            else:
                func_hash = (fname, qualname)
            func_hash += (closure_key, settings)
            if per_session and session is None:
                func_hash += (id(None),)
            with _hash_context(None):
                digest = hashlib.sha256(_generate_hash(func_hash))
            if session is not None:
                digest.update(session.token.encode())
            func_hash = digest.hexdigest()
            with _STORES_LOCK if session is not None else nullcontext():
                if session is not None:
                    if not session.active:
                        return None
                    session.hashes.setdefault(wrapper_key, set()).add(func_hash)
                buckets[scope] = bucket = (func_hash, [time])
        func_hash, sweep = bucket

        if doc is None:
            func_hashes[0] = func_hash
        while True:
            func_cache, store_lock = _memo_store(func_hash, to_disk, cache_path, session=session)
            if func_cache is None:
                return None
            if ttl is None and not to_disk:
                generation = store_lock.generation
                entry = func_cache.get(hash_value)
                break

            with store_lock:
                # A clear may have removed the disk directory while we waited.
                if _STORE_LOCKS.get(func_hash) is not store_lock:
                    continue
                generation = store_lock.generation
                entry = func_cache.get(hash_value)
                if ttl is not None:
                    if entry is not None and (time - entry[1]) > ttl:
                        func_cache.pop(hash_value, None)
                        entry = None
                    if (time - sweep[0]) > ttl:
                        # An expired hit is dropped above, so the sweep that
                        # frees the other expired entries only has to run
                        # once per ttl rather than on every call
                        sweep[0] = time
                        _cleanup_ttl(func_cache, ttl, time)
                break

        return func_hash, func_cache, store_lock, hash_value, time, generation, entry

    def record_miss(func_hash, func_cache, store_lock, hash_value, time, generation, ret):
        with store_lock:
            if not store_lock.is_current(func_hash, generation):
                return
            if track_usage and len(func_cache) >= max_items and hash_value not in func_cache:
                if ttl is not None:
                    # Expired entries should not cost live ones their slot
                    _cleanup_ttl(func_cache, ttl, time)
                _cleanup_cache(func_cache, policy, max_items, time)
            func_cache[hash_value] = (ret, time, 0, time)

    def record_hit(func_hash, func_cache, store_lock, hash_value, time, generation):
        with store_lock:
            if not store_lock.is_current(func_hash, generation):
                return
            entry = func_cache.get(hash_value)
            if entry is None:
                return
            ret, ts, count, _ = entry
            if lru_dict:
                func_cache.pop(hash_value, None)
            func_cache[hash_value] = (ret, ts, count+1, time)

    if iscoroutinefunction(func):
        @functools.wraps(func)
        async def wrapped_func(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            result = lookup(args, kwargs)
            if result is None:
                return await t.cast("Awaitable[t.Any]", func(*args, **kwargs))
            func_hash, func_cache, store_lock, hash_value, time, generation, entry = result
            if entry is not None:
                if track_usage:
                    record_hit(func_hash, func_cache, store_lock, hash_value, time, generation)
                return entry[0]
            ret = await t.cast("Awaitable[t.Any]", func(*args, **kwargs))
            record_miss(func_hash, func_cache, store_lock, hash_value, time, generation, ret)
            return ret
    else:
        @functools.wraps(func)
        def wrapped_func(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            result = lookup(args, kwargs)
            if result is None:
                return func(*args, **kwargs)
            func_hash, func_cache, store_lock, hash_value, time, generation, entry = result
            if entry is not None:
                if track_usage:
                    record_hit(func_hash, func_cache, store_lock, hash_value, time, generation)
                return entry[0]
            ret = func(*args, **kwargs)
            record_miss(func_hash, func_cache, store_lock, hash_value, time, generation, ret)
            return ret

    def clear(func_hashes=func_hashes):
        _drain_session_clears()
        if per_session and (doc := state.curdoc) is not None:
            with _STORES_LOCK:
                session = _SESSION_CACHES.get(doc)
                if session is None:
                    return
                func_hashes = tuple(session.hashes.get(wrapper_key, ()))
        for func_hash in func_hashes:
            if func_hash is None:
                continue
            store, lock = _memo_store(func_hash, to_disk, cache_path, create=False)
            if store is not None:
                with lock:
                    if _STORE_LOCKS.get(func_hash) is lock:
                        lock.generation += 1
                        store.clear()

    wrapped_func.clear = clear  # type: ignore[attr-defined]

    try:
        wrapped_func.__dict__.update(func.__dict__)
    except AttributeError:
        pass

    return wrapped_func  # type: ignore

def is_equal(value, other)->bool:
    """Returns True if value and other are equal

    Supports complex values like DataFrames
    """
    return value is other or _generate_hash(value)==_generate_hash(other)
