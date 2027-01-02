from __future__ import annotations

import copy
import datetime as dt
import inspect
import sys
import typing as t
import uuid
import weakref

from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from functools import partial
from types import FunctionType, MethodType

import numpy as np
import param

from bokeh.core.property.vectorization import Field, Value
from bokeh.core.serialization import Serializer
from bokeh.model import Model
from bokeh.models import ColumnDataSource, ImportedStyleSheet
from bokeh.models.widgets.tables import (
    AvgAggregator, CellEditor, CellFormatter, CheckboxEditor, DataCube,
    DataTable, DateEditor, DateFormatter, GroupingInfo, IntEditor,
    MaxAggregator, MinAggregator, NumberEditor, NumberFormatter, RowAggregator,
    StringEditor, StringFormatter, SumAggregator, TableColumn,
)
from bokeh.util.serialization import convert_datetime_array
from packaging.version import Version
from param.parameterized import (
    Parameters, _instantiate_param_obj, resolve_ref, transform_reference,
)
from pyviz_comms import JupyterComm

from ..io.model import JSCode
from ..io.resources import CDN_DIST, CSS_URLS
from ..io.state import state
from ..reactive import Reactive, ReactiveData
from ..util import (
    clone_model, datetime_as_utctimestamp, full_groupby, isdatetime, lazy_load,
    styler_update, updating,
)
from ..util.dataframe import (
    ROW_INDEX, add_row_index, all_of, coerce_frame, column_names,
    column_to_numpy, concat_rows, drop_row_index, dtype_kind, evaluate_mask,
    filter_expr, frame_from_columns, has_index, header_filter_exprs,
    indexed_column_data, is_date, is_indexless, is_missing, is_scalar_filter,
    numeric_header_filter, patch_rows, row_dict, row_position_array,
    row_positions, set_values, sort_frame, take_rows, to_column_data,
    to_narwhals,
)
from ..util.parameters import get_method_owner, watch_ref_weakly, watch_weakly
from ..util.warnings import deprecated, warn
from .base import Widget
from .button import Button
from .input import TextInput

if t.TYPE_CHECKING:
    import pandas as pd

    from bokeh.document import Document
    from bokeh.models.sources import DataDict
    from pyviz_comms import Comm

    from ..models.tabulator import (
        CellClickEvent, SelectionEvent, TableEditEvent, TabulatorColumn,
    )
    from ..reactive import TDataColumn

    class FilterSpec(t.TypedDict, total=False):
        headerFilter: str | bool
        headerFilterParams: dict[str, t.Any]
        headerFilterFunc: str
        headerFilterFuncParams: dict[str, t.Any]
        headerFilterPlaceholder: str

class ColumnSpec(t.TypedDict, total=False):
    editable: bool | JSCode
    editor: str | CellEditor | JSCode
    editorParams: dict[str, t.Any]
    field: str
    frozen: bool
    headerHozAlign: t.Literal["center", "left", "right"]
    headerSort: bool
    headerTooltip: str
    hozAlign: t.Literal["center", "left", "right"]
    formatter: str | CellFormatter | JSCode
    formatterParams: dict[str, t.Any]
    sorter: str
    title: str
    titleFormatter: str | CellFormatter | JSCode
    titleFormatterParams: dict[str, t.Any]
    width: str | int

class GroupSpec(t.TypedDict):
    columns: Sequence[ColumnSpec]
    title: str


_RESOLVE_REF_HAS_FLAT = 'flat' in inspect.signature(resolve_ref).parameters
_SETUP_REFS_HAS_WATCHERS = 'watchers' in inspect.signature(Parameters._setup_refs).parameters


def _convert_datetime_array_ignore_list(v):
    if isinstance(v, np.ndarray):
        return convert_datetime_array(v)
    return v

def _edit_index(idx):
    # Pandas can return distinct, unequal NaNs for the same row.
    if isinstance(idx, tuple):
        return tuple(_edit_index(part) for part in idx)
    if isinstance(idx, (float, np.floating)) and np.isnan(idx):
        return np.nan
    return idx

def _values_equal(a, b) -> bool:
    # A cleared cell may come back as NaN, None, NaT or pd.NA depending on
    # the dtype, and none of these compare equal to each other.
    a_missing, b_missing = is_missing(a), is_missing(b)
    if a_missing or b_missing:
        return a_missing and b_missing
    try:
        return bool(a == b)
    except (TypeError, ValueError):
        # Array-like cells compare elementwise.
        return False

def _get_value_from_keys(d:dict, key1, key2, default=None):
    if key1 in d:
        return d[key1]
    if key2 in d:
        msg = f"The {key1} format should be preferred over the {key2}."
        warn(msg, DeprecationWarning)
        return d[key2]
    return default

def _cell_model_spec(model: CellEditor | CellFormatter | None) -> dict[str, t.Any] | Model | None:
    """
    Converts a builtin Bokeh CellEditor or CellFormatter into a plain
    spec so it can be rendered without loading the bokeh-tables bundle.
    Subclasses defined in custom extensions are passed through as is.
    """
    if model is None or type(model).__module__ != CellEditor.__module__:
        return model
    spec: dict[str, t.Any] = {'type': type(model).__name__}
    for name, value in model.properties_with_values(include_defaults=True).items():
        if name in Model.properties():
            continue
        if isinstance(value, Value):
            value = {'value': value.value}
        elif isinstance(value, Field):
            field_spec: dict[str, t.Any] = {'field': value.field}
            if isinstance(value.transform, Model):
                field_spec['transform'] = value.transform
            value = field_spec
        spec[name] = value
    return spec


@contextmanager
def _stringdtype_error(df: pd.DataFrame, column: str, array):
    import pandas as pd
    try:
        yield
    except TypeError:
        if isinstance(df.dtypes[column], pd.StringDtype) and not all(isinstance(v, str) for v in array):
            raise TypeError(
                f"Column {column!r} has 'pd.StringDtype' which cannot store non-string "
                f"values. Convert the column to object dtype using "
                f"`df[{column!r}] = df[{column!r}].astype(object)`."
            ) from None
        raise


@contextmanager
def _silence_chained_assignment():
    import pandas as pd

    # pandas 3 always uses Copy-on-Write, so the option is a no-op there and deprecated in 3.1.
    if Version(pd.__version__).major >= 3:
        yield
        return
    with pd.option_context('mode.chained_assignment', None):
        yield


def _datetime_filter_value(value: t.Any, tz: dt.tzinfo | str | None) -> t.Any:
    if isinstance(value, tuple):
        return tuple(_datetime_filter_value(v, tz) for v in value)
    if isinstance(value, (list, set)):
        return [_datetime_filter_value(v, tz) for v in value]
    if not isinstance(value, dt.date) or isinstance(value, dt.datetime):
        return value
    import pandas as pd
    timestamp = pd.Timestamp(value)
    if tz is None:
        return timestamp
    # Use the first instant of the day even when DST skips or repeats midnight.
    return timestamp.tz_localize(tz, ambiguous=True, nonexistent='shift_forward')


def _rebind_filter_dep(val: t.Any, memo: dict[int, t.Any]) -> t.Any:
    if isinstance(val, param.Parameter):
        if isinstance(val.owner, type) and val.name in val.owner.param:
            return val.owner.param[val.name]
        if val.owner is not None:
            return copy.deepcopy(val, memo)
        return val
    if callable(val) and hasattr(val, '__bound_function__') and hasattr(val, '_dinfo'):
        return _rebind_bound_filter(val, memo)
    if isinstance(val, MethodType) and (
        id(val.__self__) in memo or isinstance(val.__self__, param.Parameterized)
    ):
        return copy.deepcopy(val, memo)
    return memo.get(id(val), val)


def _rebind_bound_filter(func: Callable, memo: dict[int, t.Any]) -> Callable:
    # Param 2.5 wraps sync/coroutine bound functions with @depends/@wraps, so
    # combine_arguments lives on the unwrapped function while metadata stays on func.
    inner = inspect.unwrap(func)
    closure = (
        dict(zip(inner.__code__.co_freevars, (cell.cell_contents for cell in inner.__closure__)))
        if getattr(inner, '__closure__', None) else {}
    )
    combine = closure.get('combine_arguments')
    if combine is None or not combine.__closure__:
        return func
    combine_closure = dict(
        zip(combine.__code__.co_freevars, (cell.cell_contents for cell in combine.__closure__))
    )
    orig_args = combine_closure.get('args', ())
    orig_kwargs = combine_closure.get('kwargs', {})
    orig_fn = func.__bound_function__

    new_fn = _rebind_filter_dep(orig_fn, memo)
    new_args = tuple(_rebind_filter_dep(arg, memo) for arg in orig_args)
    new_kwargs = {k: _rebind_filter_dep(v, memo) for k, v in orig_kwargs.items()}

    if (
        new_fn is orig_fn
        and all(a is b for a, b in zip(new_args, orig_args))
        and all(new_kwargs[k] is orig_kwargs[k] for k in orig_kwargs)
    ):
        return func

    bind_kwargs: dict[str, t.Any] = {
        'watch': func._dinfo.get('watch', False),
    }
    if 'process_failures' in closure:
        bind_kwargs['process_failures'] = closure['process_failures']
    rebound = param.bind(new_fn, *new_args, **bind_kwargs, **new_kwargs)
    rebound._copied_from = getattr(func, '_copied_from', None) or weakref.ref(func)
    return rebound


class _WeakFilterCallback:

    __slots__ = ('_method_ref', '_watchers')

    def __init__(self, method: Callable | None = None):
        self._watchers: list[param.parameterized.Watcher] = []
        self._method_ref: weakref.WeakMethod | None = None
        if method is not None:
            self._bind(method)

    def _bind(self, method: Callable) -> None:
        watchers = self._watchers

        def remove(_):
            for watcher in watchers:
                watcher.remove()
            watchers.clear()

        self._method_ref = weakref.WeakMethod(method, remove)

    def __call__(self, *events):
        if self._method_ref is not None and (callback := self._method_ref()) is not None:
            return callback(*events)

    def __deepcopy__(self, memo):
        # Detached until the copied table binds it to its own callback.
        copied = _WeakFilterCallback()
        memo[id(self)] = copied
        return copied


class _WeakTableRefs(Parameters):
    # Keep Param's own _sync_refs method so it coalesces updates to one table.
    @property
    def self(self):
        return self._obj_ref()

    @self.setter
    def self(self, table):
        watchers = self._subscriptions = []

        def remove(_):
            for _, watcher in watchers:
                watcher.remove()
            watchers.clear()

        self._obj_ref = weakref.ref(table, remove)

    def __deepcopy__(self, memo):
        copied = _WeakTableRefs(self.cls, copy.deepcopy(self.self, memo))
        memo[id(self)] = copied
        return copied


class _CopyParameters(Parameters):
    def _setup_refs(self, refs, watchers=None):
        # Param 2.5 rebuilds every subscription when any one reference changes.
        relay = _WeakTableRefs(self.cls, self.self)
        if watchers is None:
            relay._setup_refs(refs)
            watchers = self.self._param__private.ref_watchers
        else:
            relay._setup_refs(refs, watchers)
        relay._subscriptions.extend(watchers)


class BaseTable(ReactiveData, Widget):

    aggregators = param.Dict(default={}, nested_refs=True, doc="""
        A dictionary mapping from index name to an aggregator to
        be used for hierarchical multi-indexes (valid aggregators
        include 'min', 'max', 'mean' and 'sum'). If separate
        aggregators for different columns are required the dictionary
        may be nested as `{index_name: {column_name: aggregator}}`. Group
        rows of index levels without an aggregator are left blank.""")

    editables = param.Dict(default={}, nested_refs=True, doc="""
        Allows to edit table's contents for a particular column.""")

    editors = param.Dict(default={}, nested_refs=True, doc="""
        Bokeh CellEditor to use for a particular column
        (overrides the default chosen based on the type).""")

    formatters = param.Dict(default={}, nested_refs=True, doc="""
        Bokeh CellFormatter to use for a particular column
        (overrides the default chosen based on the type).""")

    hierarchical = param.Boolean(default=False, constant=True, doc="""
        Whether to generate a hierarchical index.""")

    row_height = param.Integer(default=40, doc="""
        The height of each table row.""")

    selection = param.List(default=[], item_type=int, doc="""
        The currently selected rows of the table.""")

    show_index = param.Boolean(default=True, doc="""
        Whether to show the index column.""")

    sorters: list[dict[str, t.Any]] = param.List(default=[], item_type=dict, doc="""
        A list of sorters to apply during pagination.""")  # type: ignore[assignment, ty:invalid-assignment]

    text_align = param.ClassSelector(default={}, nested_refs=True, class_=(dict, str), doc="""
        A mapping from column name to alignment or a fixed column
        alignment, which should be one of 'left', 'center', 'right'.""")

    titles = param.Dict(default={}, nested_refs=True, doc="""
        A mapping from column name to a title to override the name with.""")

    widths = param.ClassSelector(default={}, nested_refs=True, class_=(dict, int), doc="""
        A mapping from column name to column width or a fixed column
        width.""")

    value = param.DataFrameLike(default=None)

    _data_params: t.ClassVar[list[str]] = ['value']

    _manual_params: t.ClassVar[list[str]] = [
        'formatters', 'editables', 'editors', 'widths', 'titles', 'value', 'show_index'
    ]

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'hierarchical': None, 'label': None, 'selection': None
    }

    __abstract = True

    def __init__(self, value=None, **params):
        self._renamed_cols = {}
        self._tuple_fields = {}
        self._filters = []
        self._filter_watchers = {}
        self._edited_indexes = []
        super().__init__(value=value, **params)
        field_params = [p for p in ('value', 'sorters', 'filters', 'header_filters') if p in self.param]
        self._internal_callbacks.extend([
            self.param.watch(self._setup_on_change, ['editors', 'formatters']),
            self.param._watch(self._update_fields, field_params, onlychanged=False, precedence=-2),
            self.param._watch(self._reset_selection, ['value'], precedence=-1)
        ])
        self.param.trigger('editors')
        self.param.trigger('formatters')

    def _copy_param_private(self, priv, target):
        copied = type(priv)(
            values=priv.values.copy(), refs=priv.refs.copy(),
            explicit_no_refs=priv.explicit_no_refs,
            watchers={name: attrs.copy() for name, attrs in priv.watchers.items()},
            dynamic_watchers={k: list(v) for k, v in priv.dynamic_watchers.items()},
        )
        for k, p in priv.params.items():
            inst_p = _instantiate_param_obj(p, target)
            cb = getattr(inst_p, 'callable', None)
            if cb is not None and get_method_owner(cb) is self:
                inst_p.callable = getattr(target, cb.__name__)
            copied.params[k] = inst_p
        return copied

    def _rewatch_refs(self) -> None:
        if hasattr(self, '_refs'):
            if hasattr(param.parameterized, 'watch_ref'):
                watch_ref_weakly(self._refs, self._sync_refs)
            else:
                for _, group in full_groupby(resolve_ref(self._refs), lambda p: id(p.owner)):
                    watch_weakly(group[0].owner, self._sync_refs, [p.name for p in group])

        private = self._param__private
        if not private.refs:
            return
        self.param = _CopyParameters(type(self), self)
        kwargs = {'flat': False} if _RESOLVE_REF_HAS_FLAT else {}
        deps = {
            name: resolve_ref(ref, self.param[name].nested_refs, **kwargs)
            for name, ref in private.refs.items()
        }
        self.param._setup_refs(deps, private.ref_watchers if _SETUP_REFS_HAS_WATCHERS else None)

    def __copy__(self):
        cls = type(self)
        copied = cls.__new__(cls)
        state = self.__getstate__()
        state['_filters'] = list(self._filters)
        state['_filter_watchers'] = {}
        state['_data'] = self._data.copy()
        state['_renamed_cols'] = self._renamed_cols.copy()
        state['_tuple_fields'] = self._tuple_fields.copy()
        state['_edited_indexes'] = list(self._edited_indexes)
        for attr in (
            '_models', '_documents', '_comms', '_kernels', '_model_parents',
            '_changing', '_pending_objects', '_python_changed', '_sync_versions',
        ):
            if attr in state:
                state[attr] = {}
        if '_events' in state:
            state['_events'] = type(state['_events'])()
        if '_internal_callbacks' in state:
            state['_internal_callbacks'] = []
        state['_param__private'] = self._copy_param_private(state['_param__private'], copied)
        copied.__setstate__(state)
        copied._rewatch_refs()
        deps = copied._filter_deps(copied._filters)
        copied._watch_filter_deps(deps)
        return copied

    def __deepcopy__(self, memo):
        cls = type(self)
        copied = cls.__new__(cls)
        memo[id(self)] = copied

        state = self.__getstate__()
        state.pop('_filter_watchers')
        state = copy.deepcopy(state, memo)
        state['_filter_watchers'] = {}
        copied.__setstate__(state)

        rebound_filters = []
        for col, copied_filt in copied._filters:
            if (
                isinstance(copied_filt, param.Parameter)
                and isinstance(copied_filt.owner, type)
                and copied_filt.name in copied_filt.owner.param
            ):
                copied_filt = copied_filt.owner.param[copied_filt.name]
            elif (
                callable(copied_filt)
                and hasattr(copied_filt, '__bound_function__')
                and hasattr(copied_filt, '_dinfo')
            ):
                copied_filt = _rebind_bound_filter(copied_filt, memo)
            rebound_filters.append((col, copied_filt))

        copied._filters = rebound_filters
        deps = copied._filter_deps(rebound_filters)
        for (owner_id, name), watcher in self._filter_watchers.items():
            owner = memo.get(owner_id)
            key = (id(owner), name)
            if owner is None or owner is watcher.inst or key not in deps:
                continue
            # The copied owner may still be restoring its own watchers.
            callback = copy.deepcopy(watcher.fn, memo)
            copied_watcher = watcher._replace(inst=owner, fn=callback)
            callback._watchers.append(copied_watcher)
            callback._bind(copied._update_cds)
            copied._filter_watchers[key] = copied_watcher
        copied._watch_filter_deps(deps)
        for names, watcher in copied._param__private.ref_watchers:
            relay = get_method_owner(watcher.fn)
            if isinstance(relay, _WeakTableRefs):
                relay._subscriptions.append((names, watcher))
        return copied

    def _update_fields(self, *events):
        supplied = {e.name for e in events}
        if 'value' not in supplied:
            return
        previous = self._renamed_cols
        had_tuples = bool(self._tuple_fields)
        self._compute_renamed_cols()
        if (had_tuples or self._tuple_fields) and previous != self._renamed_cols:
            self._remap_fields(previous, supplied)

    @updating
    def _remap_fields(self, previous, supplied):
        # A collision can give the same field name to a different column.
        fields = {col: field for field, col in self._renamed_cols.items()}
        changes = {f: fields.get(c) for f, c in previous.items() if fields.get(c) != f}
        updates: dict[str, t.Any] = {}
        for name in ('sorters', 'filters'):
            rules = getattr(self, name, [])
            if name in supplied or not any(r['field'] in changes for r in rules):
                continue
            updates[name] = [
                dict(rule, field=field) for rule in rules
                if (field := changes.get(rule['field'], rule['field'])) is not None
            ]
        # Tabulator reapplies initial filters on rebuild, even after a field was renamed.
        for name in ('initialFilter', 'initialHeaderFilter'):
            config = getattr(self, '_configuration', {})
            rules = config.get(name)
            if not isinstance(rules, list):
                continue
            remapped = []
            for rule in rules:
                if not isinstance(rule, dict) or rule.get('field') not in changes:
                    remapped.append(rule)
                elif (field := changes[rule['field']]) is not None:
                    remapped.append(dict(rule, field=field))
            self._configuration = {**config, name: remapped}
        headers = getattr(self, 'header_filters', None)
        if isinstance(headers, dict) and 'header_filters' not in supplied and headers.keys() & changes.keys():
            updates['header_filters'] = {
                field: spec for key, spec in headers.items()
                if (field := changes.get(key, key)) is not None
            }
        if updates:
            self.param.update(**updates)

    @param.depends('show_index', watch=True, on_init=True)
    def _compute_renamed_cols(self):
        self._tuple_fields.clear()
        if self.value is None:
            self._renamed_cols = {}
            return
        fields = self._get_fields()
        reserved = {'_index', *map(str, self._get_index_names())}
        self._renamed_cols = {str(col): col for col in fields if not isinstance(col, tuple)}
        for col in fields:
            if not isinstance(col, tuple):
                continue
            name = '_'.join(map(str, col))
            if self.value.columns.nlevels == 1:
                while name in self._renamed_cols or name in reserved:
                    name += '_'
            self._tuple_fields[col] = name
            self._renamed_cols[name] = col

    def _field_name(self, col):
        if not isinstance(col, tuple):
            return str(col)
        if col in self._tuple_fields:
            return self._tuple_fields[col]
        return '_'.join(map(str, col))

    def _reset_selection(self, event):
        if 'selectable' in self.param and not self.selectable:
            return
        if event.type == 'triggered' and self._updating:
            return
        if self._indexes_changed(event.old, event.new):
            if not (has_index(event.old) and has_index(event.new)):
                nrows = 0 if event.new is None else len(event.new)
                self.selection = [sel for sel in self.selection if sel < nrows]
                return
            selection = []
            for sel in self.selection:
                idx = event.old.index[sel]
                try:
                    new = event.new.index.get_loc(idx)
                    selection.append(new)
                except KeyError:
                    pass
            self.selection = selection

    def _indexes_changed(self, old, new):
        """
        Comparator that checks whether DataFrame indexes have changed.

        If indexes and length are unchanged we assume we do not
        have to reset various settings including expanded rows,
        scroll position, pagination etc.
        """
        if type(old) is not type(new) or isinstance(new, dict) or len(old) != len(new):
            return True
        elif is_indexless(new):
            # Rows without an index are identified by their position
            return False
        return (old.index != new.index).any()

    @property
    def _length(self):
        return len(self._processed)

    def _validate(self, *events: param.parameterized.Event):
        if self.value is None:
            return
        elif is_indexless(self.value):
            cols = column_names(self.value)
            if ROW_INDEX in cols:
                raise ValueError(f'Cannot display a DataFrame with a {ROW_INDEX!r} column.')
            return
        cols = self.value.columns
        if len(cols) != len(cols.drop_duplicates()):
            raise ValueError('Cannot display a pandas.DataFrame with '
                             'duplicate column names.')

    def _get_fields(self) -> list[str]:
        indexes = self.indexes
        col_names = [] if self.value is None else column_names(self.value)
        if not self.hierarchical or len(indexes) == 1:
            col_names = indexes + col_names
        else:
            col_names = indexes[-1:] + col_names
        return col_names

    def _get_columns(self) -> list[TableColumn]:
        if self.value is None:
            return []

        indexes = self.indexes
        fields = self._get_fields()
        df = self.value.reset_index() if len(indexes) > 1 else self.value
        return self._get_column_definitions(fields, df)

    @property
    def _mixed_index(self) -> bool:
        # All levels share the last index column in a hierarchical table.
        if not self.hierarchical or len(self.indexes) < 2:
            return False
        levels = self.value.index.levels
        return len({(level.dtype.kind, isdatetime(level.values)) for level in levels}) > 1

    def _get_column_definitions(self, col_names: list[str], df: pd.DataFrame) -> list[TableColumn]:
        indexes = self.indexes
        columns = []
        mixed_index = self._mixed_index
        for col in col_names:
            kind, is_datetime, date_only = self._column_kind(df, col)
            if mixed_index and col in indexes:
                kind, is_datetime, date_only = 'O', False, False
            col_kwargs: dict[str, t.Any] = {}
            editor: CellEditor
            formatter: CellFormatter | None = self.formatters.get(col)
            if kind == 'i':
                editor = IntEditor()
            elif kind == 'b':
                editor = CheckboxEditor()
            elif kind == 'f':
                editor = NumberEditor()
            elif is_datetime:
                editor = DateEditor()
            else:
                editor = StringEditor()

            if col in self.editors and not isinstance(self.editors[col], (dict, str, JSCode)):
                editor = self.editors[col]
                if isinstance(editor, CellEditor):
                    editor = clone_model(editor)

            if col in indexes or editor is None:
                editor = CellEditor() # type: ignore[abstract]

            if formatter is None or isinstance(formatter, (dict, str, JSCode)):
                if kind == 'i':
                    formatter = NumberFormatter(text_align='right')
                elif kind == 'b':
                    formatter = StringFormatter(text_align='center')
                elif kind == 'f':
                    formatter = NumberFormatter(format='0,0.0[00000]', text_align='right')
                elif is_datetime:
                    if date_only:
                        date_format = '%Y-%m-%d'
                    else:
                        date_format = '%Y-%m-%d %H:%M:%S'
                    formatter = DateFormatter(format=date_format, text_align='right')
                else:
                    formatter = StringFormatter(null_format='')

                default_text_align = True
            else:
                if isinstance(formatter, CellFormatter):
                    formatter = clone_model(formatter)
                if formatter and hasattr(formatter, 'text_align'):
                    default_text_align = type(formatter).text_align.class_default(formatter) == formatter.text_align
                else:
                    default_text_align = True

            if not formatter or not hasattr(formatter, 'text_align'):
                pass
            elif isinstance(self.text_align, str):
                formatter.text_align = self.text_align
                if not default_text_align:
                    msg = f"The 'text_align' in Tabulator.formatters[{col!r}] is overridden by Tabulator.text_align"
                    warn(msg, RuntimeWarning)
            elif col in self.text_align:
                formatter.text_align = self.text_align[col]
                if not default_text_align:
                    msg = f"The 'text_align' in Tabulator.formatters[{col!r}] is overridden by Tabulator.text_align[{col!r}]"
                    warn(msg, RuntimeWarning)
            elif col in self.indexes:
                formatter.text_align = 'left'

            if isinstance(self.widths, int):
                col_kwargs['width'] = self.widths
            elif str(col) in self.widths and isinstance(self.widths.get(str(col)), int):
                col_kwargs['width'] = self.widths.get(str(col))
            else:
                col_kwargs['width'] = 0

            col_name = self._field_name(col)
            title = self.titles.get(col, col_name)
            if col in indexes and len(indexes) > 1 and self.hierarchical:
                title = 'Index: {}'.format(' | '.join(indexes))
            elif col in self.indexes and col.startswith('level_'):
                title = ''

            if formatter:
                col_kwargs["formatter"] = formatter

            column = TableColumn(field=col_name, title=title,
                                 editor=editor, **col_kwargs)
            columns.append(column)
        return columns

    def _column_kind(self, df: t.Any, col: t.Any) -> tuple[str, bool, bool]:
        """
        Returns the dtype kind of a column and whether it holds
        datetimes and if so whether they are plain dates.
        """
        if is_indexless(df):
            dtype = to_narwhals(df).schema[col]
            kind = dtype_kind(dtype)
            return kind, kind == 'M', is_date(dtype)

        import pandas as pd
        if col in df.columns:
            data: pd.Series | pd.Index = df[col]
        elif len(self.indexes) == 1:
            data = df.index
        elif df.index.nlevels == 1:
            # Look in the column with the tuple format
            index_col = tuple([col[: -(df.columns.nlevels - 1)]] + [""] * (df.columns.nlevels - 1))
            data = df[index_col]
        else:
            data = df.index.get_level_values(self.indexes.index(col))

        if isinstance(data, pd.DataFrame):
            raise ValueError("DataFrame contains duplicate column names.")

        kind = data.dtype.kind
        is_datetime = isdatetime(data) or kind == 'M'
        tz_aware = isinstance(data.dtype, pd.DatetimeTZDtype)
        date_only = is_datetime and bool(len(data)) and not tz_aware and isinstance(data.values[0], dt.date)
        return kind, is_datetime, date_only

    def _setup_on_change(self, *events: param.parameterized.Event):
        for event in events:
            self._process_on_change(event)

    def _process_on_change(self, event: param.parameterized.Event):
        old, new = event.old, event.new
        for model in (old if isinstance(old, dict) else {}).values():
            if not isinstance(model, (CellEditor, CellFormatter)):
                continue
            change_fn = self._editor_change if isinstance(model, CellEditor) else self._formatter_change
            for prop in (model.properties() - Model.properties()):
                try:
                    model.remove_on_change(prop, change_fn)
                except ValueError:
                    pass
        for model in (new if isinstance(new, dict) else {}).values():
            if not isinstance(model, (CellEditor, CellFormatter)):
                continue
            change_fn = self._editor_change if isinstance(model, CellEditor) else self._formatter_change
            for prop in (model.properties() - Model.properties()):
                model.on_change(prop, change_fn)

    def _editor_change(self, attr: str, new: t.Any, old: t.Any):
        self.param.trigger('editors')

    def _formatter_change(self, attr: str, new: t.Any, old: t.Any):
        self.param.trigger('formatters')

    def _processed_index(self, row: int):
        """
        Maps a row position in the processed data to its index label,
        or for DataFrames without an index to the position of the row
        in the value, falling back to the position itself if it is out
        of bounds.
        """
        processed = self._processed
        if processed is None or isinstance(processed, list) or not (0 <= row < len(processed)):
            return row
        elif is_indexless(processed):
            return int(to_narwhals(processed)[ROW_INDEX].item(row))
        return processed.index[row]

    @updating
    def _refresh_data(self):
        self._processed, data = self._get_data()
        self._data = {k: _convert_datetime_array_ignore_list(v) for k, v in data.items()}

    @updating
    def _update_cds(self, *events: param.parameterized.Event):
        self._refresh_data()
        named_events = {e.name: e for e in events}
        msg = {'data': self._data}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update(named_events, msg, m.source, ref)

    def _process_param_change(self, params):
        if 'disabled' in params:
            params['editable'] = not params.pop('disabled') and len(self.indexes) <= 1
        params = super()._process_param_change(params)
        return params

    def _get_properties(self, doc: Document | None = None) -> dict[str, t.Any]:
        properties = super()._get_properties(doc)
        properties['columns'] = self._get_columns()
        properties['source']  = cds = ColumnDataSource(data=self._data)
        cds.selected.indices = self.selection
        return properties

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        properties = self._get_properties(doc)
        model = t.cast("Model", self._widget_type(**properties))  # type: ignore[misc]
        root = root or model
        self._link_props(model.source, ['data'], doc, root, comm)
        self._link_props(model.source.selected, ['indices'], doc, root, comm)
        self._models[root.ref['id']] = (model, parent)
        return model

    def _update_columns(self, event: param.parameterized.Event, model: Model):
        fields = [self._field_name(col) for col in self._get_fields()]
        if (event.name == 'value' and event.old is not None and event.old is not param.Undefined and
            event.new is not None and
            [c.field for c in model.columns] == fields and
            column_names(event.old) == column_names(event.new)):
            return
        model.columns = self._get_columns()

    def _manual_update(
        self, events: tuple[param.parameterized.Event, ...], model: Model, doc: Document,
        root: Model, parent: Model | None, comm: Comm | None
    ) -> None:
        for event in events:
            if event.type == 'triggered' and self._updating:
                continue
            elif event.name in ('value', 'show_index'):
                self._update_columns(event, model)
                if isinstance(model, DataCube):
                    model.groupings = self._get_groupings()
            elif hasattr(self, '_update_' + event.name):
                getattr(self, '_update_' + event.name)(model)
            else:
                self._update_columns(event, model)

    def _sort_df(self, df: pd.DataFrame) -> pd.DataFrame:
        if not self.sorters:
            return df
        if is_indexless(df):
            fields = [self._renamed_cols.get(s['field'], s['field']) for s in self.sorters]
            ascending = [s['dir'] == 'asc' for s in self.sorters]
            return sort_frame(df, fields, ascending)
        import pandas as pd

        def tabulator_sorter(col):
            # Tabulator JS defines its own sorting algorithm:
            # - strings's case isn't taken into account
            if col.dtype.kind not in 'SUO':
                return col
            # Check before fillna, which makes e.g. dates look like mixed text
            if not hasattr(col, 'str'):
                return col
            try:
                return col.fillna("").str.lower()
            except Exception:
                return col

        indexes = self.indexes
        keys, ascending = {}, []
        for i, sorter in enumerate(self.sorters):
            field = self._renamed_cols.get(sorter['field'], sorter['field'])
            if field in df.columns:
                col = df[field]
            elif field in indexes:
                col = df.index.get_level_values(indexes.index(field))
            elif field in df.index.names:
                col = df.index.get_level_values(field)
            else:
                raise KeyError(field)
            key = tabulator_sorter(col)
            # Other pandas-like frames, e.g. cuDF, are sorted on the host
            keys[str(i)] = key.array if isinstance(key, (pd.Series, pd.Index)) else key.to_numpy()
            ascending.append(sorter['dir'] == 'asc')

        # Sorting only the sort keys avoids copying the full frame; the
        # stable mergesort keeps ties in their original order, matching
        # Tabulator's own numeric _index tie-breaker.
        order = pd.DataFrame(keys).sort_values(
            list(keys), ascending=ascending, kind='mergesort'
        ).index.to_numpy()
        return df.iloc[order]

    def _filter_dataframe(
        self,
        df: pd.DataFrame,
        header_filters: bool = True,
        internal_filters: bool = True
    ) -> pd.DataFrame:
        """
        Filter the DataFrame.

        Parameters
        ----------
        df : DataFrame
           The DataFrame to filter

        Returns
        -------
        DataFrame
            The filtered DataFrame
        """
        if is_indexless(df):
            return self._filter_indexless(df, header_filters, internal_filters)
        filters = []
        for col_name, filt in (self._filters if internal_filters else []):
            if col_name is not None and col_name not in df.columns and col_name not in df.index.names:
                continue
            if isinstance(filt, (FunctionType, MethodType, partial)):
                res = filt(df)
                if type(res) is type(df): #function returned filtered dataframe
                    df = res
                else: #assume boolean mask
                    filters.append(res)
                continue
            if isinstance(filt, param.Parameter):
                if filt.name is None:
                    continue
                val = getattr(filt.owner, filt.name)
            else:
                val = filt
            if col_name in df.columns:
                column = df[col_name]
            else:
                column = df.index.get_level_values(col_name).to_series(index=df.index)
            if column.dtype.kind == 'M':
                val = _datetime_filter_value(val, getattr(column.dtype, 'tz', None))
            if val is None:
                continue
            elif is_scalar_filter(val):
                mask = column == val
            elif isinstance(val, (list, set)):
                if not val:
                    continue
                mask = column.isin(val)
            elif isinstance(val, tuple):
                start, end = val
                if start is None and end is None:
                    continue
                elif start is None:
                    mask = column<=end
                elif end is None:
                    mask = column>=start
                else:
                    mask = (column>=start) & (column<=end)
            else:
                raise ValueError(f"'{col_name} filter value not "
                                 "understood. Must be either a scalar, "
                                 "tuple or list.")
            filters.append(mask)

        if header_filters:
            filters.extend(self._get_header_filters(df))

        if filters:
            mask = filters[0].copy()
            for f in filters[1:]:
                mask &= f
            if self._edited_indexes:
                edited_mask = (df.index.isin(self._edited_indexes))
                mask = mask | edited_mask
            df = df[mask]
        return df

    def _filter_indexless(
        self, df: t.Any, header_filters: bool = True, internal_filters: bool = True
    ) -> t.Any:
        """
        Filters a DataFrame without an index, e.g. a Polars DataFrame,
        which must contain the ROW_INDEX column so that the filtered
        rows can be mapped onto the rows of the original value. All
        filters are combined into a single Narwhals expression.
        """
        import narwhals.stable.v2 as nw

        exprs = []
        for col_name, filt in (self._filters if internal_filters else []):
            frame = to_narwhals(df)
            if col_name is not None and col_name not in frame.columns:
                continue
            if isinstance(filt, (FunctionType, MethodType, partial)):
                res = filt(df)
                if type(res) is type(df):
                    if ROW_INDEX not in column_names(res):
                        raise ValueError(
                            f'Filter function {filt!r} must return a mask or '
                            f'a filtered DataFrame retaining the {ROW_INDEX!r} '
                            'column, which identifies the filtered rows.'
                        )
                    df = res
                else:
                    # Masks are aligned to the current frame, so express
                    # them via the row positions they retain
                    positions = np.asarray(row_positions(df))[np.asarray(res, dtype=bool)]
                    exprs.append(nw.col(ROW_INDEX).is_in(positions.tolist()))
                continue
            if isinstance(filt, param.Parameter):
                if filt.name is None:
                    continue
                val = getattr(filt.owner, filt.name)
            else:
                val = filt
            dtype = frame[col_name].dtype if col_name is not None else None
            if isinstance(dtype, nw.Datetime):
                val = _datetime_filter_value(val, dtype.time_zone)
            if (expr := filter_expr(col_name, val)) is not None:
                exprs.append(expr)

        if header_filters:
            exprs.extend(self._header_filter_exprs(df))

        if not exprs:
            return df
        predicate = all_of(exprs)
        if self._edited_indexes:
            predicate = predicate | nw.col(ROW_INDEX).is_in(self._edited_indexes)
        return to_narwhals(df).filter(predicate).to_native()

    def _header_filter_exprs(self, df: t.Any) -> list[t.Any]:
        return header_filter_exprs(
            df, getattr(self, 'filters', []), getattr(self, 'header_filters', {}) or {}
        )

    def _get_header_filters(
        self, df: pd.DataFrame, columns: Sequence[str] | None = None
    ) -> list[pd.Series | np.ndarray]:
        filters = []
        header_filters = getattr(self, 'header_filters', None)
        filt_def = header_filters if isinstance(header_filters, dict) else {}
        for filt in getattr(self, 'filters', []):
            col_name = filt['field']
            if columns is not None and col_name not in columns:
                continue
            op = filt['type']
            val = filt['value']
            orig_col = self._renamed_cols.get(col_name, col_name)
            if orig_col in df.columns:
                col = df[orig_col]
            elif col_name in df.columns:
                col = df[col_name]
            elif col_name in self.indexes:
                if len(self.indexes) == 1:
                    col = df.index
                else:
                    col = df.index.get_level_values(self.indexes.index(col_name))
            else:
                continue

            # Sometimes Tabulator will provide a zero/single element list
            if isinstance(val, list):
                if len(val) == 1:
                    val = val[0]
                elif not val:
                    continue

            # Text filters read the displayed characters. A datetime or number
            # column has no ``.str`` accessor, so ``like`` on a date header
            # filter raised AttributeError (#4543). Compare those columns as
            # text and leave equality and range filters on the original dtype.
            if op == 'regex':
                raise ValueError("Regex filtering not supported.")
            if op in {'like', 'starts', 'ends', 'keywords'}:
                if col.dtype.kind not in 'SUO':
                    col = col.astype('string')
                if not isinstance(val, str):
                    val = str(val)
            elif col.dtype.kind in 'iufb':
                op, val = numeric_header_filter(col.dtype.kind, op, val)
            elif col.dtype.kind != 'O':
                val = col.dtype.type(val)
            if op == '=':
                filters.append(col == val)
            elif op == '!=':
                filters.append(col != val)
            elif op == '<':
                filters.append(col < val)
            elif op == '>':
                filters.append(col > val)
            elif op == '>=':
                filters.append(col >= val)
            elif op == '<=':
                filters.append(col <= val)
            elif op == 'in':
                if not isinstance(val, (list, np.ndarray)): val = [val]
                filters.append(col.isin(val))
            elif op == 'like':
                filters.append(col.str.contains(val, case=False, regex=False))
            elif op == 'starts':
                filters.append(col.str.lower().str.startswith(val.lower()))
            elif op == 'ends':
                filters.append(col.str.lower().str.endswith(val.lower()))
            elif op == 'keywords':
                col_def = filt_def.get(col_name, filt_def.get(orig_col))
                if not isinstance(col_def, dict):
                    col_def = {}
                match_all = col_def.get('matchAll', False)
                sep = col_def.get('separator', ' ')
                matches = val.split(sep)
                if match_all:
                    for match in matches:
                        filters.append(col.str.contains(match, case=False, regex=False))
                else:
                    filt = col.str.contains(matches[0], case=False, regex=False)
                    for match in matches[1:]:
                        filt |= col.str.contains(match, case=False, regex=False)
                    filters.append(filt)
            else:
                raise ValueError(f"Filter type {op!r} not recognized.")
        return filters

    @staticmethod
    def _filter_deps(filters: list[tuple[str | None, t.Any]]) -> dict[tuple[int, str | None], param.Parameter]:
        deps = {}
        for _, filt in filters:
            if isinstance(filt, param.Parameter):
                deps[id(filt.owner), filt.name] = filt
            elif isinstance(filt, (FunctionType, MethodType, partial)) and hasattr(filt, '_dinfo'):
                for dep in filt._dinfo['kw'].values():
                    deps[id(dep.owner), dep.name] = dep
        return deps

    def _watch_filter_deps(self, deps: dict[tuple[int, str | None], param.Parameter]) -> None:
        for key, dep in deps.items():
            if key in self._filter_watchers:
                continue
            callback = _WeakFilterCallback(self._update_cds)
            watcher = dep.owner.param.watch(callback, dep.name)
            callback._watchers.append(watcher)
            self._filter_watchers[key] = watcher

    def add_filter(self, filter: t.Any, column: str | None = None):
        """
        Adds a filter to the table which can be a static value or
        dynamic parameter based object which will automatically
        update the table when changed.

        When a static value, widget or parameter is supplied the
        filtering will follow a few well defined behaviors:

          * scalar: Filters by checking for equality
          * tuple: Filters by an inclusive range.
          * list: A list will be interpreted as a set of discrete
                  scalars and the filter will check if the values
                  in the column match any of the items in the list.

        On datetime columns, a date means the start of that day in the
        column's time zone. A range ending on a date includes the start
        of that day but excludes later times that day. Datetimes are
        compared as supplied, so use timezone-aware datetimes for
        timezone-aware columns.

        Parameters
        ----------
        filter: Widget, param.Parameter or FunctionType
            The value by which to filter the DataFrame along the
            declared column, or a function accepting the DataFrame to
            be filtered and returning a filtered copy of the DataFrame.
            For DataFrames without an index, e.g. Polars, the function
            receives an additional `__panel_row_index__` column, which
            a filtered copy must keep. Such functions may also return a
            boolean mask.
        column: str or None
            Column to which the filter will be applied, if the filter
            is a constant value, widget or parameter.

        Raises
        ------
        ValueError: If the filter type is not supported or no column
                    was declared.
        """
        if not (
            isinstance(filter, (tuple, list, set, FunctionType, MethodType, partial))
            or is_scalar_filter(filter)
        ):
            filter = transform_reference(filter)
            if not isinstance(filter, param.Parameter):
                raise ValueError(f'{type(self).__name__} filter must be '
                                 'a constant value, parameter, widget '
                                 'or function.')
            elif column is None:
                raise ValueError('When filtering with a parameter or '
                                 'widget, a column to filter on must be '
                                 'declared.')
        entry = (column, filter)
        self._watch_filter_deps(self._filter_deps([entry]))
        self._filters.append(entry)
        self._update_cds()

    @staticmethod
    def _matches_filter(filt: t.Any, target: t.Any) -> bool:
        if filt is target:
            return True
        orig_ref = getattr(filt, '_copied_from', None)
        return orig_ref is not None and orig_ref() is target

    def remove_filter(self, filter):
        """
        Removes a filter which was previously added.
        """
        if not (
            isinstance(filter, (tuple, list, set, FunctionType, MethodType, partial))
            or is_scalar_filter(filter)
        ):
            filter = transform_reference(filter)
        self._filters = [
            (column, filt) for column, filt in self._filters
            if not self._matches_filter(filt, filter)
        ]
        deps = self._filter_deps(self._filters)
        for key in self._filter_watchers.keys() - deps.keys():
            watcher = self._filter_watchers.pop(key)
            watcher.remove()
            watcher.fn._watchers.clear()
        self._update_cds()

    def _process_column(self, values: TDataColumn, col: str, df: pd.DataFrame | None = None):
        if not isinstance(values, (list, np.ndarray)):
            return [str(v) for v in values]
        if isinstance(values, np.ndarray):
            if not values.flags.writeable:
                values = values.copy()
            if values.dtype.kind == "b":
                # Workaround for https://github.com/bokeh/bokeh/issues/12776
                return values.tolist()
            if df is not None and has_index(df) and col in df.columns:
                import pandas as pd
                if isinstance(df[col].dtype, pd.StringDtype):
                    values[df[col].isna()] = None
                elif values.dtype.kind in 'iu' and isinstance(df[col].dtype, pd.api.extensions.ExtensionDtype):
                    # Nullable integers must be representable as NaN on the
                    # frontend so that cells can be cleared even if no NA is present
                    values = values.astype('float64')
        return values

    def _get_data(self) -> tuple[pd.DataFrame, DataDict]:
        return self._process_df_and_convert_to_cds(self.value)

    def _process_df_and_convert_to_cds(self, df: pd.DataFrame) -> tuple[pd.DataFrame, DataDict]:
        # By default we potentially have two distinct views of the data
        # locally we hold the fully filtered data, i.e. with header filters
        # applied but since header filters are applied on the frontend
        # we send the unfiltered data

        if df is None:
            return [], {}
        elif is_indexless(df):
            df = self._filter_dataframe(add_row_index(df), header_filters=False)
            columns = to_column_data(df)
            return df, {str(k): self._process_column(v, k, df) for k, v in columns.items()}

        import pandas as pd

        # Ensure NaT serialization is enabled
        try:
            Serializer.register(type(pd.NaT), lambda _, __: None)  # type: ignore
        except AssertionError:
            pass

        df = self._filter_dataframe(df, header_filters=False)
        if df is None:
            return [], {}
        indexes: list[t.Any]
        if isinstance(self.value.index, pd.MultiIndex):
            indexes = [
                f'level_{i}' if n is None else n
                for i, n in enumerate(df.index.names)
            ]
        else:
            default_index = ('level_0' if 'index' in df.columns else 'index')
            indexes = [df.index.name or default_index]
        if df.columns.nlevels > 1 and len(indexes) > 1:
            indexes = [i + "_" * (df.columns.nlevels - 1) for i in indexes]
        data = indexed_column_data(df.reset_index() if len(indexes) > 1 else df)
        if not self.show_index and len(indexes) > 1:
            data = {k: v for k, v in data.items() if k not in indexes}
        return df, {self._field_name(k): self._process_column(v, k, df) for k, v in data.items()}

    def _update_column(self, column: str, array: TDataColumn):
        if is_indexless(self.value):
            positions = row_position_array(self._processed)
            if len(positions) == len(array):
                self._update_indexless(column, positions, array)
            return

        self.value[column] = array
        if self._processed is not None and self.value is not self._processed:
            with _silence_chained_assignment():
                self._processed[column] = array

    def _update_indexless(self, column: str, positions: np.ndarray, array: TDataColumn):
        """
        Replaces the values of a column at the supplied row positions
        in a DataFrame without an index. Since such frames may be
        immutable a new value is created, without triggering events.
        """
        with param.discard_events(self):
            self.value = set_values(self.value, column, positions, array)
        if self._processed is not None and len(self._processed):
            processed = row_position_array(self._processed)
            lookup = np.full(len(self.value), -1, dtype=np.int64)
            lookup[processed] = np.arange(len(processed))
            rows = lookup[positions]
            found = rows >= 0
            self._processed = set_values(self._processed, column, rows[found], np.asarray(array)[found])

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    @property
    def indexes(self):
        return self._get_index_names() if self.show_index else []

    def _get_index_names(self):
        if self.value is None or not has_index(self.value):
            return []
        import pandas as pd
        if isinstance(self.value.index, pd.MultiIndex):
            indexes = [
                f'level_{i}' if n is None else n
                for i, n in enumerate(self.value.index.names)
            ]
            if self.value.columns.nlevels > 1:
                indexes = [i + "_" * (self.value.columns.nlevels - 1) for i in indexes]
            return indexes
        default_index = ('level_0' if 'index' in self.value.columns else 'index')
        return [self.value.index.name or default_index]

    def stream(self, stream_value, rollover=None, reset_index=True):
        """
        Streams (appends) the `stream_value` provided to the existing
        value in an efficient manner.

        Parameters
        ----------
        stream_value: (pd.DataFrame | pd.Series | Dict)
          The new value(s) to append to the existing value.
        rollover: int
           A maximum column size, above which data from the start of
           the column begins to be discarded. If None, then columns
           will continue to grow unbounded.
        reset_index: (bool, default=True)
          If True and the stream_value is a DataFrame,
          then its index is reset. Helps to keep the
          index unique and named `index`. Has no effect
          if the existing index is non-numeric (e.g. datetimes),
          in which case the index of the stream_value (or the
          name of a streamed Series) is preserved.

        Raises
        ------
        ValueError: Raised if the stream_value is not a supported type.

        Examples
        --------

        Stream a Series to a DataFrame
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> stream_value = pd.Series({"x": 4, "y": "d"})
        >>> tabulator.stream(stream_value)
        >>> tabulator.value.to_dict("list")
        {'x': [1, 2, 4], 'y': ['a', 'b', 'd']}

        Stream a Dataframe to a Dataframe
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> stream_value = pd.DataFrame({"x": [3, 4], "y": ["c", "d"]})
        >>> tabulator.stream(stream_value)
        >>> tabulator.value.to_dict("list")
        {'x': [1, 2, 3, 4], 'y': ['a', 'b', 'c', 'd']}

        Stream a Dictionary row to a DataFrame
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> stream_value = {"x": 4, "y": "d"}
        >>> tabulator.stream(stream_value)
        >>> tabulator.value.to_dict("list")
        {'x': [1, 2, 4], 'y': ['a', 'b', 'd']}

        Stream a Dictionary of Columns to a Dataframe
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> stream_value = {"x": [3, 4], "y": ["c", "d"]}
        >>> tabulator.stream(stream_value)
        >>> tabulator.value.to_dict("list")
        {'x': [1, 2, 3, 4], 'y': ['a', 'b', 'c', 'd']}
        """
        if is_indexless(self.value):
            self._stream_indexless(stream_value, rollover)
            return

        import pandas as pd

        index_max = self.value.index.max()
        numeric_index = isinstance(index_max, (int, float, np.number))
        if numeric_index and np.isfinite(index_max):
            value_index_start = index_max + 1
        else:
            value_index_start = 1

        if isinstance(stream_value, pd.DataFrame):
            # Integer labels cannot be generated for a non-numeric index
            # (e.g. datetimes) without corrupting it, so the incoming
            # index is kept instead.
            if reset_index and numeric_index:
                stream_value = stream_value.reset_index(drop=True)
                stream_value.index += value_index_start
            if self.value.empty:
                combined = pd.DataFrame(
                    stream_value, columns=self.value.columns
                ).astype(self.value.dtypes)
            else:
                combined = pd.concat([self.value, stream_value])
            if rollover is not None:
                combined = combined.iloc[-rollover:]
            with param.discard_events(self):
                self.value = combined
            try:
                self._updating = True
                self.param.trigger('value')
            finally:
                self._updating = False
            self._stream_frame(stream_value, rollover)
        elif isinstance(stream_value, pd.Series):
            if numeric_index:
                label = value_index_start
            elif stream_value.name is None:
                raise ValueError(
                    "Cannot stream an unnamed Series to a table with a "
                    "non-numeric index. Stream a Series whose name is the "
                    "index label, or a DataFrame with the desired index, "
                    "instead."
                )
            elif stream_value.name in self.value.index:
                # .loc would silently overwrite the existing row
                # instead of appending one.
                raise ValueError(
                    f"Cannot stream a Series named {stream_value.name!r}, "
                    "a row with that index label already exists."
                )
            else:
                label = stream_value.name
            self.value.loc[label] = stream_value
            if rollover is not None and len(self.value) > rollover:
                with param.discard_events(self):
                    self.value = self.value.iloc[-rollover:]
            self._stream_frame(self.value.iloc[-1:], rollover)
        elif isinstance(stream_value, dict):
            if stream_value and not numeric_index:
                raise ValueError(
                    "Cannot stream a dict to a table with a non-numeric "
                    "index since it carries no index labels. Stream a "
                    "DataFrame with the desired index, or a Series whose "
                    "name is the index label, instead."
                )
            elif stream_value:
                try:
                    stream_value = pd.DataFrame(stream_value)
                except ValueError:
                    stream_value = pd.Series(stream_value)
                # self.stream would reset subclass options such as Tabulator's follow.
                BaseTable.stream(self, stream_value, rollover)
        else:
            raise ValueError("The stream value provided is not a DataFrame, Series or Dict!")

    def _stream_frame(self, frame, rollover):
        _, stream_data = self._process_df_and_convert_to_cds(frame)
        try:
            self._updating = True
            self._stream(stream_data, rollover)
        finally:
            self._updating = False

    def _stream_indexless(self, stream_value, rollover=None):
        if isinstance(stream_value, dict) and not stream_value:
            return
        stream_value = coerce_frame(stream_value, self.value)
        combined = concat_rows(self.value, stream_value, rollover)
        with param.discard_events(self):
            self.value = combined
        try:
            self._updating = True
            self.param.trigger('value')
        finally:
            self._updating = False
        start = len(combined) - len(stream_value)
        if start < 0:
            stream_value = take_rows(stream_value, slice(-start, None))
            start = 0
        stream_df = self._filter_dataframe(
            add_row_index(stream_value, offset=start), header_filters=False
        )
        stream_data = {
            k: _convert_datetime_array_ignore_list(self._process_column(v, k, stream_df))
            for k, v in to_column_data(stream_df).items()
        }
        try:
            self._updating = True
            self._stream(stream_data, rollover)
        finally:
            self._updating = False

    def patch(self, patch_value, as_index=True):
        """
        Efficiently patches (updates) the existing value with the `patch_value`.

        Parameters
        ----------
        patch_value: pd.DataFrame | pd.Series | Dict
          The value(s) to patch the existing value with.
        as_index: boolean, optional
          Whether to treat the patch index as DataFrame indexes (True)
          or as simple integer index. Default is True.

        Raises
        ------
        ValueError: Raised if the patch_value is not a supported type.

        Examples
        --------

        Patch a DataFrame with a Dictionary row.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> patch_value = {"x": [(0, 3)]}
        >>> tabulator.patch(patch_value)
        >>> tabulator.value.to_dict("list")
        {'x': [3, 2], 'y': ['a', 'b']}

        Patch a Dataframe with a Dictionary of Columns.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> patch_value = {"x": [(slice(0, 2), (3,4))], "y": [(1,'d')]}
        >>> tabulator.patch(patch_value)
        >>> tabulator.value.to_dict("list")
        {'x': [3, 4], 'y': ['a', 'd']}

        Patch a DataFrame with a Series. Please note the index is used in the update.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> patch_value = pd.Series({"index": 1, "x": 4, "y": "d"})
        >>> tabulator.patch(patch_value)
        >>> tabulator.value.to_dict("list")
        {'x': [1, 4], 'y': ['a', 'd']}

        Patch a Dataframe with a Dataframe. Please note the index is used in the update.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> tabulator = Tabulator(value=value)
        >>> patch_value = pd.DataFrame({"x": [3, 4], "y": ["c", "d"]})
        >>> tabulator.patch(patch_value)
        >>> tabulator.value.to_dict("list")
        {'x': [3, 4], 'y': ['c', 'd']}
        """
        if self.value is None:
            raise ValueError(f"Cannot patch empty {type(self).__name__}.")
        elif is_indexless(self.value):
            self._patch_indexless(patch_value)
            return

        import pandas as pd
        if not isinstance(self.value, pd.DataFrame):
            raise ValueError(
                f"Patching an object of type {type(self.value).__name__} "
                "is not supported. Please provide a DataFrame."
            )

        if isinstance(patch_value, pd.DataFrame):
            patch_value_dict = {
                column: list(patch_value[column].items()) for column in patch_value.columns
            }
            self.patch(patch_value_dict, as_index=as_index)
        elif isinstance(patch_value, pd.Series):
            if "index" in patch_value:  # Series orient is row
                patch_value_dict = {
                    k: [(patch_value["index"], v)] for k, v in patch_value.items()
                }
                patch_value_dict.pop("index")
            else:  # Series orient is column
                patch_value_dict = {patch_value.name: list(patch_value.items())}
            self.patch(patch_value_dict, as_index=as_index)
        elif isinstance(patch_value, dict):
            columns = list(self.value.columns)
            patches = {}
            for k, v in patch_value.items():
                values = []
                if not isinstance(v, Sequence):
                    raise ValueError(
                        f'The patches for column {k!r} must be wrapped in an'
                        'object of type sequence (list, tuple, etc.), not of '
                        f'type {type(v).__name__!r}.'
                    )
                for sv in v:
                    if not isinstance(sv, Sequence):
                        raise ValueError(
                            f'The individual patches for column {k!r} must be '
                            'wrapped in an object of type sequence, not of type '
                            f'{type(v).__name__!r}.'
                        )
                    if not len(sv) == 2:
                        raise ValueError(
                            f'The individual patches for column {k!r} must be '
                            'wrapped in an object of type sequence with 2 items '
                            f', not {len(sv)}.'
                        )
                    patch_ind, value = sv
                    data_ind = patch_ind
                    if isinstance(patch_ind, slice):
                        data_ind = range(patch_ind.start, patch_ind.stop, patch_ind.step or 1)
                    if as_index:
                        if not isinstance(data_ind, range):
                            patch_ind = self.value.index.get_loc(patch_ind)
                            if not isinstance(patch_ind, int):
                                raise ValueError(
                                    'Patching a table with duplicate index values is not supported. '
                                    f'Found this duplicate index: {data_ind!r}'
                                )
                        self.value.loc[data_ind, k] = value
                    else:
                        self.value.iloc[data_ind, columns.index(k)] = value
                    if isinstance(value, np.datetime64):
                        value = pd.Timestamp(value)
                    if value is pd.NaT:
                        value = np.nan
                    elif isinstance(value, dt.datetime):
                        if value.tzinfo is not None:
                            value = value.astimezone(dt.timezone.utc)
                        value = datetime_as_utctimestamp(value)
                    elif isinstance(value, dt.date):
                        value = datetime_as_utctimestamp(dt.datetime.combine(value, dt.time()))
                    values.append((patch_ind, value))
                patches[k] = values
            self._patch(patches)
        else:
            raise ValueError(
                f"Patching with a patch_value of type {type(patch_value).__name__} "
                "is not supported. Please provide a DataFrame, Series or Dict."
            )

    def _patch_indexless(self, patch_value):
        """
        Patches a DataFrame without an index, where patches are
        addressed by row position.
        """
        if not isinstance(patch_value, dict):
            raise ValueError(
                f"Patching a {type(self.value).__name__} with a patch_value of "
                f"type {type(patch_value).__name__} is not supported. Please "
                "provide a dictionary of patches addressed by row position."
            )
        value = self.value
        nrows = len(value)
        patches = {}
        for k, v in patch_value.items():
            if not isinstance(v, Sequence) or not all(isinstance(sv, Sequence) and len(sv) == 2 for sv in v):
                raise ValueError(
                    f'The patches for column {k!r} must be a sequence of '
                    '(index, value) pairs.'
                )
            values = []
            for patch_ind, patch in v:
                rows, new = patch_rows(patch_ind, patch, nrows)
                value = set_values(value, k, rows, new)
                if not isinstance(patch_ind, slice):
                    patch_ind = rows[0]
                if isinstance(patch, np.datetime64):
                    patch = patch.astype('datetime64[us]').item()
                if isinstance(patch, dt.datetime):
                    patch = datetime_as_utctimestamp(patch)
                values.append((patch_ind, patch))
            patches[k] = values
        with param.discard_events(self):
            self.value = value
        self._processed, _ = self._get_data()
        self._patch(patches)

    @property
    def current_view(self):
        """
        Returns the current view of the table after filtering and
        sorting are applied.
        """
        if self.value is None:
            return
        df = self._processed
        if is_indexless(df):
            return drop_row_index(self._sort_df(df))
        return self._sort_df(df)

    @property
    def selected_dataframe(self):
        """
        Returns a DataFrame of the currently selected rows.
        """
        if self.value is None:
            return
        elif not self.selection:
            if is_indexless(self.value):
                return take_rows(self.value, slice(0, 0))
            return self.current_view.iloc[:0]
        elif is_indexless(self.value):
            df = take_rows(add_row_index(self.value), self.selection)
            return drop_row_index(self._filter_dataframe(df))
        df = self.value.iloc[self.selection]
        return self._filter_dataframe(df)


class DataFrame(BaseTable):
    """
    The `DataFrame` widget allows displaying and editing a pandas DataFrame.

    Note that editing is not possible for multi-indexed DataFrames, in which
    case you will need to reduce the DataFrame to a single index.

    .. deprecated:: 1.10.0
        Use `Tabulator` instead. The `DataFrame` widget will be removed in
        version 2.0.

    Reference: https://panel.holoviz.org/reference/widgets/DataFrame.html

    :Example:

    >>> DataFrame(df, label='DataFrame')
    """

    auto_edit = param.Boolean(default=False, doc="""
        Whether clicking on a table cell automatically starts edit mode.""")

    autosize_mode: t.Literal[
        "none", "fit_columns", "fit_viewport", "force_fit"
    ] = param.Selector(default='force_fit', objects=[
        "none", "fit_columns", "fit_viewport", "force_fit"], doc="""

        Determines the column autosizing mode, as one of the following options:

        ``"fit_columns"``
          Compute column widths based on cell contents while ensuring the
          table fits into the available viewport. This results in no
          horizontal scrollbar showing up, but data can get unreadable
          if there is not enough space available.

        ``"fit_viewport"``
          Adjust the viewport size after computing column widths based
          on cell contents.

        ``"force_fit"``
          Fit columns into available space dividing the table width across
          the columns equally (equivalent to `fit_columns=True`).
          This results in no horizontal scrollbar showing up, but data
          can get unreadable if there is not enough space available.

        ``"none"``
          Do not automatically compute column widths.""")  # type: ignore[assignment, ty:invalid-assignment]

    fit_columns = param.Boolean(default=None, doc="""
        Whether columns should expand to the available width. This
        results in no horizontal scrollbar showing up, but data can
        get unreadable if there is no enough space available.""")

    frozen_columns = param.Integer(default=None, doc="""
        Integer indicating the number of columns to freeze. If set, the
        first N columns will be frozen, which prevents them from
        scrolling out of frame.""")

    frozen_rows = param.Integer(default=None, doc="""
       Integer indicating the number of rows to freeze. If set, the
       first N rows will be frozen, which prevents them from scrolling
       out of frame; if set to a negative value the last N rows will be
       frozen.""")

    reorderable = param.Boolean(default=True, doc="""
        Allows the reordering of a table's columns. To reorder a
        column, click and drag a table's header to the desired
        location in the table.  The columns on either side will remain
        in their previous order.""")

    sortable = param.Boolean(default=True, doc="""
        Allows to sort table's contents. By default natural order is
        preserved.  To sort a column, click on its header. Clicking
        one more time changes sort direction. Use Ctrl + click to
        return to natural order. Use Shift + click to sort multiple
        columns simultaneously.""")

    _manual_params: t.ClassVar[list[str]] = BaseTable._manual_params + ['aggregators']

    _aggregators = {
        'sum': SumAggregator, 'max': MaxAggregator,
        'min': MinAggregator, 'mean': AvgAggregator
    }

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {'hierarchical': None}

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'selection': None, 'sorters': None, 'text_align': None
    }

    def __init__(self, value=None, **params):
        deprecated('2.0', 'DataFrame', 'Tabulator')
        super().__init__(value=value, **params)

    @property
    def _widget_type(self) -> type[Model] | None:  # type: ignore[override]
        return DataCube if self.hierarchical else DataTable

    def _get_columns(self):
        if self.value is None:
            return []

        indexes = self.indexes
        col_names = column_names(self.value)
        if not self.hierarchical or len(indexes) == 1:
            col_names = indexes + col_names
        else:
            col_names = indexes[-1:] + col_names
        df = self.value.reset_index() if len(indexes) > 1 else self.value
        return self._get_column_definitions(col_names, df)

    def _get_groupings(self):
        if self.value is None:
            return []

        groups = []
        for group, agg_group in zip(self.indexes[:-1], self.indexes[1:]):
            if str(group) != group:
                self._renamed_cols[str(group)] = group
            aggs = self._get_aggregators(agg_group)
            groups.append(GroupingInfo(getter=str(group), aggregators=aggs))
        return groups

    def _get_aggregators(self, group):
        if has_index(self.value):
            numeric_cols = list(self.value.select_dtypes(include='number').columns)
        else:
            numeric_cols = [
                col for col, dtype in to_narwhals(self.value).schema.items()
                if dtype.is_numeric()
            ]
        aggs = self.aggregators.get(group, [])
        if not isinstance(aggs, list):
            aggs = [aggs]
        expanded_aggs = []
        for col_aggs in aggs:
            if not isinstance(col_aggs, dict):
                col_aggs = {col: col_aggs for col in numeric_cols}
            for col, agg in col_aggs.items():
                if isinstance(agg, str):
                    agg = self._aggregators.get(agg)
                if issubclass(agg, RowAggregator):
                    expanded_aggs.append(agg(field_=self._field_name(col)))
        return expanded_aggs

    def _get_properties(self, doc: Document | None = None) -> dict[str, t.Any]:
        properties = super()._get_properties(doc)
        if self.hierarchical:
            properties['target'] = ColumnDataSource(data=dict(row_indices=[], labels=[]))
            properties['grouping'] = self._get_groupings()
        return properties

    def _update_aggregators(self, model):
        for g in model.grouping:
            group = self._renamed_cols.get(g.getter, g.getter)
            index = self.indexes[self.indexes.index(group)+1]
            g.aggregators = self._get_aggregators(index)


class _ListValidateWithCallable(param.List):

    __slots__ = ['callable']

    def __init__(self, **params):
        self.callable = params.pop("callable", None)
        super().__init__(**params)

    def _validate(self, val):
        super()._validate(val)
        self._validate_callable(val)

    def _validate_callable(self, val):
        if self.callable is not None:
            selectable = self.callable()
            if selectable and val:
                if set(val) - set(selectable):
                    raise ValueError(
                        "Values in 'selection' must not have values "
                        "which are not available with 'selectable_rows'."
                  )


class _PageSizeList(param.List):

    def _validate(self, val):
        super()._validate(val)
        if val and any(size < 1 for size in val):
            raise ValueError(
                f"{self.name!r} page sizes must be at least 1, got {val!r}."
            )


class Tabulator(BaseTable):
    """
    The `Tabulator` widget wraps the [Tabulator js](http://tabulator.info/)
    table to provide a full-featured, very powerful interactive table.

    Reference: https://panel.holoviz.org/reference/widgets/Tabulator.html

    :Example:

    >>> Tabulator(df, theme='site', pagination='remote', page_size=25)
    """

    buttons = param.Dict(default={}, nested_refs=True, doc="""
        Dictionary mapping from column name to a HTML element
        to use as the button icon.""")

    container_popup = param.Boolean(default=True, doc="""
        If True, popups will appear within the table container, otherwise
        popups will be appended to the body element of the DOM.""")

    expanded = param.List(default=[], item_type=int, nested_refs=True, doc="""
        List of expanded rows, only applicable if a row_content function
        has been defined.""")

    embed_content = param.Boolean(default=False, doc="""
        Whether to embed the row_content or render it dynamically
        when a row is expanded.""")

    filters = param.List(default=[], item_type=dict, doc="""
        List of client-side filters declared as dictionaries containing
        'field', 'type' and 'value' keys.""")

    frozen_columns = param.ClassSelector(class_=(list, dict), default=[], nested_refs=True, doc="""
        One of:
        - List indicating the columns to freeze. The column(s) may be
        selected by name or index.
        - Dict indicating columns to freeze as keys and their freeze location
        as values, freeze location is either 'right' or 'left'.""")

    frozen_rows = param.List(default=[], item_type=int, nested_refs=True, doc="""
        List indicating the rows to freeze. If set, the
        first N rows will be frozen, which prevents them from scrolling
        out of frame; if set to a negative value the last N rows will be
        frozen.""")

    groups = param.Dict(default={}, nested_refs=True, doc="""
        Dictionary mapping defining the groups.""")

    groupby = param.List(default=[], item_type=str, nested_refs=True, doc="""
        Groups rows in the table by one or more columns.""")

    header_align = param.ClassSelector(default={}, nested_refs=True, class_=(dict, str), doc="""
        A mapping from column name to alignment or a fixed column
        alignment, which should be one of 'left', 'center', 'right'.
        A header without an alignment follows the alignment of its
        column, e.g. numbers are right aligned.""")

    header_filters = param.ClassSelector(class_=(bool, dict), nested_refs=True, doc="""
        Whether to enable filters in the header or dictionary
        configuring filters for each column.""")

    header_tooltips = param.Dict(default={}, doc="""
        Dictionary mapping from column name to a tooltip to show when
        hovering over the column header.""")

    hidden_columns = param.List(default=[], item_type=str, nested_refs=True, doc="""
        List of columns to hide.""")  # type: ignore[assignment, ty:invalid-assignment]

    movable_columns = param.Boolean(default=False, doc="""
        Whether columns can be reordered by dragging their headers.""")

    layout: t.Literal[
        'fit_data', 'fit_data_fill', 'fit_data_stretch', 'fit_data_table',
        'fit_columns',
    ] = param.Selector(default='fit_data_table', objects=[
        'fit_data', 'fit_data_fill', 'fit_data_stretch', 'fit_data_table',
        'fit_columns'], doc="""
        Describes the column layout mode with one of the following options
        'fit_columns', 'fit_data', 'fit_data_stretch', 'fit_data_fill',
        'fit_data_table'.""")  # type: ignore[assignment, ty:invalid-assignment]

    initial_page_size = param.Integer(default=20, bounds=(1, None), doc="""
        Initial page size if page_size is None and therefore automatically set.""")

    pagination: t.Literal['local', 'remote'] | None = param.Selector(
        default=None, allow_None=True,
        objects=['local', 'remote'], doc="""
        Defines the pagination mode of the Tabulator.

          - None
              No pagination is applied, all rows are rendered.
          - 'local' (client-side)
              Pagination is applied locally, i.e. the entire DataFrame
              is loaded and then paginated.
          - 'remote' (server-side)
              Pagination is applied remotely, i.e. only the current page
              is loaded from the server.

        With pagination the footer shows which rows of how many are on
        the page.""")  # type: ignore[assignment, ty:invalid-assignment]

    page = param.Integer(default=1, doc="""
        Currently selected page (indexed starting at 1), if pagination is enabled.""")

    page_size = param.Integer(default=None, bounds=(1, None), doc="""
        Number of rows to render per page, if pagination is enabled.""")

    page_size_options = _PageSizeList(default=[], item_type=int, doc="""
        Page sizes to offer in a selector in the footer, if pagination
        is enabled. The selected size is synced with page_size.""")

    placeholder = param.String(default=None, allow_None=True, doc="""
        Text to show in place of the rows when the table is empty.""")

    row_content = param.Callable(allow_refs=False, doc="""
        A function which is given the DataFrame row and should return
        a Panel object to render as additional detail below the row.
        The function may also be asynchronous.""")

    row_height = param.Integer(default=30, doc="""
        The height of each table row.""")

    selection: list[int] = _ListValidateWithCallable(default=[], doc="""
        The currently selected rows of the table. It validates
        its values against 'selectable_rows' if used.""")  # type: ignore[assignment, ty:invalid-assignment]

    selectable = param.ClassSelector(
        default=True, class_=(bool, str, int), doc="""
        Defines the selection mode of the Tabulator.

          - True
              Selects rows on click. To select multiple use Ctrl-select,
              to select a range use Shift-select
          - False
              Disables selection
          - 'checkbox'
              Adds a column of checkboxes to toggle selections
          - 'checkbox-single'
              Same as 'checkbox' but header does not allow select/deselect all
          - 'toggle'
              Selection toggles when clicked
          - int
              The maximum number of selectable rows.
        """)

    selectable_rows = param.Callable(default=None, doc="""
        A function which given a DataFrame should return a list of
        rows by integer index, which are selectable.""")

    sortable = param.ClassSelector(default=True, class_=(bool, dict), doc="""
        Whether the columns in the table should be sortable.
        Can either be specified as a simple boolean toggling the behavior
        on and off or as a dictionary specifying the option per column.""")

    theme: t.Literal[
        'default', 'site', 'simple', 'midnight', 'modern', 'bootstrap',
        'bootstrap4', 'materialize', 'bulma', 'semantic-ui', 'fast',
        'bootstrap5',
    ] = param.Selector(
        default="simple", objects=[
            'default', 'site', 'simple', 'midnight', 'modern', 'bootstrap',
            'bootstrap4', 'materialize', 'bulma', 'semantic-ui', 'fast',
            'bootstrap5'
        ], doc="""
        Tabulator CSS theme to apply to table.""")  # type: ignore[assignment, ty:invalid-assignment]

    theme_classes = param.List(default=[], nested_refs=True, item_type=str, doc="""
       List of extra CSS classes to apply to the Tabulator element
       to customize the theme.""")

    title_formatters = param.Dict(default={}, nested_refs=True, doc="""
       Tabulator formatter specification to use for a particular column
       header title.""")

    _data_params: t.ClassVar[list[str]] = [
        'value', 'page', 'page_size', 'pagination', 'sorters', 'filters'
    ]

    _config_params: t.ClassVar[list[str]] = [
        'frozen_columns', 'groups', 'selectable', 'hierarchical', 'sortable'
    ]

    _manual_params: t.ClassVar[list[str]] = BaseTable._manual_params + _config_params

    _priority_changes: t.ClassVar[list[str]] = ['data', 'filters']
    _stylesheet_params: t.ClassVar[tuple[str, ...]] = ('stylesheets', 'theme')

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'selection': None, 'row_content': None, 'row_height': None,
        'text_align': None, 'header_align': None, 'header_filters': None,
        'header_tooltips': None, 'styles': 'cell_styles',
        'title_formatters': None, 'sortable': None
    }

    _js_events: t.ClassVar[Mapping[str, str]] = {'selection': 'selection-change'}

    # Determines the maximum size limits beyond which (local, remote)
    # pagination is enabled
    _MAX_ROW_LIMITS: t.ClassVar[tuple[int, int]] = (200, 10000)

    _stylesheets = [CSS_URLS['font-awesome']]

    def __init__(self, value=None, **params):
        click_handler = params.pop('on_click', None)
        edit_handler = params.pop('on_edit', None)
        if 'pandas' in sys.modules:
            from pandas.io.formats.style import Styler
        else:
            Styler = None
        if Styler is not None and isinstance(value, Styler):
            style = value
            value = value.data
        else:
            style = None
        configuration = params.pop('configuration', {})
        self.style = None
        self._computed_styler = None
        self._child_panels = {}
        self._indexed_children = {}
        self._data_page: int | None = None
        self._explicit_pagination = 'pagination' in params
        self._on_edit_callbacks = []
        self._on_click_callbacks = {}
        self._pending_edits = {}
        self._cleared_cells: dict[tuple[t.Any, t.Any], t.Any] = {}
        super().__init__(value=value, **params)
        self._configuration = configuration
        self.param.watch(self._update_children, ['expanded', 'row_content', 'embed_content'])
        self.param.watch(self._clear_selection_remote_pagination, 'value')
        self.param.watch(self._update_hidden_columns, 'show_index')
        if click_handler:
            self.on_click(click_handler)
        if edit_handler:
            self.on_edit(edit_handler)
        if style is not None:
            self.style._todo = style._todo
        self.param.selection.callable = self._get_selectable

    def __copy__(self):
        copied = super().__copy__()
        copied._pending_edits = {}
        copied._cleared_cells = {}
        copied._on_edit_callbacks = self._on_edit_callbacks.copy()
        copied._on_click_callbacks = {
            column: callbacks.copy() for column, callbacks in self._on_click_callbacks.items()
        }
        return copied

    def _update_hidden_columns(self, event):
        self.param.trigger('hidden_columns')

    @param.depends('value', watch=True, on_init=True)
    def _apply_max_size(self):
        """
        Ensure large tables automatically enable remote pagination.
        """
        if self.value is None or self._explicit_pagination:
            return
        with param.parameterized.discard_events(self):
            if self.hierarchical:
                pass
            elif self._MAX_ROW_LIMITS[0] < len(self.value) <= self._MAX_ROW_LIMITS[1]:
                self.pagination = 'local'
            elif len(self.value) > self._MAX_ROW_LIMITS[1]:
                self.pagination = 'remote'
        self._explicit_pagination = False

    @param.depends('pagination', watch=True)
    def _set_explicict_pagination(self):
        self._explicit_pagination = True

    @staticmethod
    def _validate_iloc(idx, iloc):
        # Validate that the index returned by Pandas get_loc is a single int,
        # as get_loc can return a slice or a mask array when it finds more
        # than one locations.
        if not isinstance(iloc, int):
            raise ValueError(
                'The Tabulator widget expects the provided `value` Pandas DataFrame '
                'to have unique indexes, in particular when it has to deal with '
                f'click or edit events. Found this duplicate index: {idx!r}'
            )

    def _validate(self, *events):
        super()._validate(*events)
        if has_index(self.value):
            todo = []
            if self.style is not None:
                todo = self.style._todo
            try:
                self.style = self.value.style
                self.style._todo = todo
            except Exception:
                pass

    def _cleanup(self, root: Model | None = None) -> None:
        for p in self._child_panels.values():
            p._cleanup(root)
        super()._cleanup(root)

    @staticmethod
    def _max_page(length: int, page_size: int) -> int:
        return max(1, (length + page_size - 1) // page_size)

    def _process_events(self, events: dict[str, t.Any]) -> None:
        if 'expanded' in events:
            self._update_expanded(events.pop('expanded'))
        if events.get('page_size') == 0:  # page_size can't be 0
            events.pop('page_size')
        size = events.get('page_size')
        if (self.pagination == 'remote' and 'page' in events and size is not None
                and 0 < size < (self.page_size or self.initial_page_size)):
            # Param validates both values before the page_size watcher runs.
            bounds = self.param.page.bounds
            self.param.page.bounds = (1, self._max_page(self._length, size))
            try:
                return super()._process_events(events)
            finally:
                if self.page_size != size:
                    self.param.page.bounds = bounds
        return super()._process_events(events)

    def _process_event(self, event) -> None:
        if event.event_name == 'selection-change':
            if self.pagination == 'remote':
                self._update_selection(event)
            return

        event_col = self._renamed_cols.get(event.column, event.column)
        if self.pagination == 'remote':
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
            event.row += start

        idx = self._processed_index(event.row)
        indexed = has_index(self.value)
        if indexed:
            iloc = self.value.index.get_loc(idx)
            self._validate_iloc(idx, iloc)
            event.row = iloc
        else:
            event.row = idx
        columns = column_names(self.value)

        if event.event_name == 'table-edit':
            if event_col not in columns or event.value is None:
                return
            # The data patch and the edit event can arrive in either order.
            if indexed:
                column = self.value[event_col]
                if column.dtype.kind == 'O' and has_index(self._processed):
                    visible = self._processed[event_col]
                    if self.pagination == 'remote':
                        visible = visible.iloc[start:start+nrows]
                    column = self._object_edit_context(visible, column)
                old_col_values = column.values
            else:
                old_col_values = column_to_numpy(self.value, event_col)
            event.value = self._convert_column(np.asarray([event.value]), old_col_values)[0]
            if indexed and column.dtype == object and is_missing(event.value) and not is_missing(event.old):
                event.old = self._cleared_cell_old(event, event_col, idx)
            elif event.old is not None:
                event.old = self._convert_column(np.asarray([event.old]), old_col_values)[0]

            if indexed:
                import pandas as pd
                filters = self._get_header_filters(
                    pd.DataFrame({event.column: [event.value]}), columns=(event.column,)
                )
            else:
                filter_df = frame_from_columns({event.column: [event.value]}, self.value)
                exprs = self._header_filter_exprs(filter_df)
                filters = [evaluate_mask(filter_df, all_of(exprs))] if exprs else []
            # If the new value no longer passes the column's header filter,
            # the row would otherwise be dropped from the masked data
            # _process_data hands to _update_column, desyncing it from the
            # row range _update_column assumes it is writing (the full
            # column, or - for remote pagination - the full current page).
            # Track it so the mask keeps it included.
            if filters and any(not f.any() for f in filters):
                if idx not in self._edited_indexes:
                    self._edited_indexes.append(idx)

            # Firing on_edit is deferred to _update_column, which is where
            # this same edit's value actually lands in self.value once the
            # corresponding ColumnDataSource patch is processed - guaranteeing
            # on_edit only fires once self.value/current_view reflect it,
            # without depending on the relative order these two independently
            # dispatched messages (this event and that patch) are handled in.
            # An event deferred while the document is busy is only processed
            # after the pending changes, so the patch may have landed already.
            # While an earlier edit to the cell is queued, the current value
            # may match only because that patch has not landed yet (A -> B -> A).
            key = (event_col, _edit_index(idx))
            if key not in self._pending_edits and self._edit_applied(event, event_col, indexed):
                self._fire_edits([event])
            else:
                self._pending_edits.setdefault(key, []).append(event)
            return

        if event_col not in self.buttons:
            if not indexed:
                if event_col in columns:
                    event.value = to_narwhals(self.value).item(event.row, event_col)
            elif event_col in columns:
                event.value = self.value[event_col].iloc[event.row]
            else:
                event.value = self.value.index[event.row]
        for cb in self._on_click_callbacks.get(None, []):
            state.execute(partial(cb, event), schedule=False)
        for cb in self._on_click_callbacks.get(event_col, []):
            state.execute(partial(cb, event), schedule=False)

    def _cleared_cell_old(self, event, column, idx):
        # A different patch may have arrived since this cell was cleared.
        old = self._cleared_cells.pop((column, _edit_index(idx)), None)
        if old is None:
            old = self.value[column].iloc[event.row]
        if is_missing(old):
            return event.old
        wire = convert_datetime_array(np.asarray([old], dtype=object))[0]
        return old if _values_equal(wire, event.old) else event.old

    def _edit_applied(self, event: TableEditEvent, column: str, indexed: bool) -> bool:
        if _values_equal(event.old, event.value) or not (0 <= event.row < len(self.value)):
            return False
        if indexed:
            current = self.value[column].iloc[event.row]
        else:
            current = to_narwhals(self.value).item(event.row, column)
        return _values_equal(current, event.value)

    def _fire_pending_edits(self, column: str, index) -> None:
        if not self._pending_edits:
            return
        for ind in index:
            events = self._pending_edits.pop((column, _edit_index(ind)), None)
            if events:
                self._fire_edits(events)

    def _fire_edits(self, events: list[TableEditEvent]) -> None:
        for event in events:
            for cb in self._on_edit_callbacks:
                state.execute(partial(cb, event), schedule=False)
        self._update_style()

    def _get_theme(self, theme, resources=None):
        from ..models.tabulator import _TABULATOR_THEMES_MAPPING, THEME_PATH
        theme_ = _TABULATOR_THEMES_MAPPING.get(theme, theme)
        fname = 'tabulator' if theme_ == 'default' else f'tabulator_{theme_}'
        theme_url = f'{CDN_DIST}bundled/datatabulator/{THEME_PATH}{fname}.min.css'
        if self._widget_type is not None:
            self._widget_type.__css_raw__ = [theme_url]
        return theme_url

    def _update_columns(self, event, model):
        if event.name not in self._config_params:
            super()._update_columns(event, model)
            if (event.name in ('editors', 'formatters', 'sortable') and
                not any(isinstance(v, (str, dict)) for v in event.new.values())):
                # If no tabulator editor/formatter was changed we can skip
                # update to config
                return
        model.configuration = self._get_configuration(model.columns)
        if event.name == 'value':
            model.editable = not self.disabled and not (
                self.hierarchical and has_index(self.value) and self.value.index.nlevels > 1
            )

    def _get_edit_data(self):
        # An edit can change the sort order before the client requests a new page.
        if self.pagination == 'remote' and self._processed is not None:
            return self._get_page_data(self._processed)
        return super()._get_edit_data()

    def _process_data(self, data):
        # Extending _process_data to cover the case when header filters are
        # active and a cell is edited. In that case the data received from the
        # front-end is the full table, not just the filtered one. However the
        # _processed data is already filtered, this made the comparison between
        # the new data and old data wrong. This extension replicates the
        # front-end filtering - if need be - to be able to correctly make the
        # comparison and update the data held by the backend.

        if is_indexless(self.value):
            return super()._process_data(self._filter_indexless_data(data))

        import pandas as pd
        df = pd.DataFrame(data)
        if self.pagination == 'remote' and has_index(self._processed):
            nrows = self.page_size or self.initial_page_size
            start = (self.page - 1) * nrows
            if len(df) == len(self._processed.iloc[start:start+nrows]):
                return super()._process_data(data)
        filters = self._get_header_filters(df) if self.pagination == 'remote' else []
        if filters:
            mask = filters[0]
            for f in filters:
                mask &= f
            if self._edited_indexes:
                edited_mask = df[self.value.index.name or 'index'].isin(self._edited_indexes)
                mask = mask | edited_mask
            df = df[mask]
        data = {
            col: df[col].values for col in df.columns
        }
        return super()._process_data(data)

    def _filter_indexless_data(self, data):
        """
        Equivalent of the header filtering in _process_data for
        DataFrames without an index.
        """
        if self.pagination != 'remote' or not any(f['field'] in data for f in self.filters):
            return data
        data = {
            col: [v for _, v in sorted(values.items(), key=lambda it: int(it[0]))]
            if isinstance(values, dict) else values
            for col, values in data.items()
        }
        frame = frame_from_columns(data, self.value)
        exprs = self._header_filter_exprs(frame)
        if not exprs:
            return data
        mask = evaluate_mask(frame, all_of(exprs))
        if self._edited_indexes:
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
            page_positions = row_positions(self._processed)[start:start+nrows]
            mask |= np.isin(page_positions, self._edited_indexes)
        return {col: np.asarray(values)[mask] for col, values in data.items()}

    def _get_data(self):
        if self.pagination != 'remote' or self.value is None:
            return super()._get_data()

        # If data is paginated the current view on the frontend
        # and locally are identical and both paginated
        indexless = is_indexless(self.value)
        value = add_row_index(self.value) if indexless else self.value
        df = self._sort_df(self._filter_dataframe(value))
        _, data = self._get_page_data(df)
        return df, data

    def _get_page_data(self, df):
        nrows = self.page_size or self.initial_page_size
        page = max(1, min(self.page, self._max_page(len(df), nrows)))
        start = (page-1)*nrows
        if is_indexless(df):
            page_df = take_rows(df, slice(start, start+nrows))
            return page_df, {
                k: self._process_column(v, k, page_df)
                for k, v in to_column_data(page_df).items()
            }

        import pandas as pd
        rows = page_df = df.iloc[start: start+nrows]
        if isinstance(self.value.index, pd.MultiIndex):
            indexes = [
                f'level_{i}' if n is None else n
                for i, n in enumerate(df.index.names)
            ]
        else:
            default_index = ('level_0' if 'index' in df.columns else 'index')
            indexes = [df.index.name or default_index]
        if len(indexes) > 1:
            page_df = page_df.reset_index()
        data = indexed_column_data(page_df).items()
        return rows, {self._field_name(k): self._process_column(v, k, page_df) for k, v in data}

    def _get_style_data(self, recompute=True):
        if not has_index(self.value) or self.style is None or self.value.empty:
            return {}
        df = self._processed
        if len(self.indexes) > 1:
            df = df.reset_index()
        if recompute:
            try:
                self._computed_styler = styler = df.style
            except Exception:
                self._computed_styler = None
                return {}
            if styler is None:
                return {}
            styler._todo = styler_update(self.style, df)
            try:
                styler._compute()
            except Exception:
                styler._todo = []
        else:
            styler = self._computed_styler
        if styler is None:
            return {}

        if self.pagination == 'remote':
            page_size = self.page_size or self.initial_page_size
            start = (self.page - 1) * page_size
            end = start + page_size

        styles = {}
        for (r, c), s in styler.ctx.items():
            if self.pagination == 'remote':
                if (r < start or r >= end):
                    continue
                else:
                    r -= start
            if r not in styles:
                styles[int(r)] = {}
            # Cell widths come from the column; Styler.bar emits width: 10em
            styles[int(r)][self._field_name(df.columns[int(c)])] = [
                p for p in s if p[0] != 'width'
            ]
        return {'id': uuid.uuid4().hex, 'data': styles}

    def _get_selectable(self):
        if self.value is None or self.selectable_rows is None:
            return None
        df = self._processed
        if is_indexless(df):
            if self.pagination == 'remote':
                nrows = self.page_size or self.initial_page_size
                start = (self.page-1)*nrows
                df = take_rows(df, slice(start, start+nrows))
            return self.selectable_rows(drop_row_index(df))
        if self.pagination == 'remote':
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
            df = df.iloc[start:(start+nrows)]
        return self.selectable_rows(df)

    def _update_style(self, recompute=True):
        styles = self._get_style_data(recompute)
        msg = {'cell_styles': styles}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update([], msg, m, ref)

    def _get_row_content_panel(self, row):
        from ..layout import Spacer
        from ..pane import panel

        content = self.row_content(row)
        if inspect.isawaitable(content):
            async def _await_content():
                spacer = Spacer(height=30, loading=True, sizing_mode="stretch_width")
                yield spacer
                try:
                    result = await content
                except Exception:
                    spacer.loading = False
                    raise
                yield result

            return panel(_await_content)

        return panel(content)

    def _get_children(self):
        if self.row_content is None or self.value is None:
            return {}, []
        df = self._processed
        if is_indexless(df):
            return self._get_indexless_children(df)
        if self.pagination == 'remote':
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
            df = df.iloc[start:(start+nrows)]
        indexed_children, children = {}, {}
        if self.embed_content:
            indexes = list(range(len(df)))
            mapped = self._map_indexes(indexes)
            expanded = [
                i for i, m in zip(indexes, mapped)
                if m in self.expanded
            ]
            for i in indexes:
                idx = df.index[i]
                if idx in self._indexed_children:
                    child = self._indexed_children[idx]
                else:
                    child = self._get_row_content_panel(df.iloc[i])
                indexed_children[idx] = children[i] = child
        else:
            expanded = []
            for i in self.expanded:
                if i >= len(self.value):
                    continue
                idx = self.value.index[i]
                try:
                    loc = df.index.get_loc(idx)
                except KeyError:
                    continue
                if idx in self._indexed_children:
                    child = self._indexed_children[idx]
                else:
                    child = self._get_row_content_panel(self.value.iloc[i])
                expanded.append(loc)
                indexed_children[idx] = children[loc] = child
        self._indexed_children = indexed_children
        return children, expanded

    def _get_indexless_children(self, df):
        """
        Equivalent of _get_children for DataFrames without an index,
        where rows are identified by their position in the value and
        the row_content function is passed a dictionary of the row.
        """
        if self.pagination == 'remote':
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
            df = take_rows(df, slice(start, start+nrows))
        positions = row_positions(df)
        indexed_children, children = {}, {}
        if self.embed_content:
            indexes = list(range(len(df)))
            mapped = self._map_indexes(indexes)
            expanded = [i for i, m in zip(indexes, mapped) if m in self.expanded]
            for i, idx in enumerate(positions):
                if idx in self._indexed_children:
                    child = self._indexed_children[idx]
                else:
                    child = self._get_row_content_panel(row_dict(df, i))
                indexed_children[idx] = children[i] = child
        else:
            expanded = []
            locs = {idx: i for i, idx in enumerate(positions)}
            for idx in self.expanded:
                if idx not in locs:
                    continue
                elif idx in self._indexed_children:
                    child = self._indexed_children[idx]
                else:
                    child = self._get_row_content_panel(row_dict(self.value, idx))
                loc = locs[idx]
                expanded.append(loc)
                indexed_children[idx] = children[loc] = child
        self._indexed_children = indexed_children
        return children, expanded

    def _get_model_children(self, doc, root, parent, comm=None):
        ref = root.ref['id']
        models = {}
        for i, p in self._child_panels.items():
            if ref in p._models:
                model = p._models[ref][0]
            else:
                model = p._get_model(doc, root, parent, comm)
            model.margin = (0, 0, 0, 0)
            models[i] = model
        return models

    def _update_children(self, *events, data=None):
        for event in events:
            if event.obj is not self:
                continue
            if event.name == 'value' and self._indexes_changed(event.old, event.new):
                self._indexed_children.clear()
                self.expanded = []
            elif event.name == 'row_content':
                self._indexed_children.clear()
        if not self._models:
            return
        old = self._child_panels
        self._child_panels, expanded = self._get_children()
        changed = self._child_panels != old
        removed = set(old.values()) - set(self._child_panels.values())
        named_events = {e.name: e for e in events}
        for ref, (m, _) in self._models.copy().items():
            msg = {'expanded': expanded}
            if data is not None:
                msg['source.data'] = data
            if changed and (view := self._get_live_view(ref)):
                _, root, doc, comm = view
                for child_panel in removed:
                    child_panel._cleanup(root)
                msg['children'] = self._get_model_children(doc, root, m, comm)
            self._apply_update(named_events, msg, m, ref)

    def _update_model(self, events, msg, root, model, doc, comm):
        # Schedule one update per view so new rows never expose the old controls.
        if 'source.data' in msg:
            data = msg.pop('source.data')
            super()._update_model(events, {'data': data}, root, model.source, doc, comm)
        super()._update_model(events, msg, root, model, doc, comm)

    def _apply_stream(self, ref, model, stream, rollover, data):
        if self._filters and rollover is not None:
            # Rollover applies to the unfiltered frame, not the displayed rows.
            self._changing[ref] = ['data']
            try:
                model.source.data = data
            finally:
                del self._changing[ref]
        else:
            super()._apply_stream(ref, model, stream, rollover, data)

    def _retain_edits(self, nrows: int) -> None:
        # A label can disappear, move or become ambiguous after an in-place change.
        index, columns = self.value.index, self.value.columns
        for key in self._pending_edits.keys() | self._cleared_cells.keys():
            column, label = key
            row = index.get_loc(label) if label in index else None
            col = columns.get_loc(column) if column in columns else None
            if not isinstance(row, int) or row >= nrows or not isinstance(col, int):
                self._pending_edits.pop(key, None)
                self._cleared_cells.pop(key, None)
                continue
            if key in self._cleared_cells and not is_missing(self.value.iat[row, col]):
                del self._cleared_cells[key]
            for event in self._pending_edits.get(key, ()):
                event.row = row

    def _stream_frame(self, frame, rollover):
        if rollover is not None and (self._cleared_cells or self._pending_edits):
            # Even filtered-out rows can evict an old row and reuse its label.
            self._retain_edits(max(0, len(self.value) - len(frame)))
        super()._stream_frame(frame, rollover)

    @updating
    def _stream(self, stream, rollover=None):
        if self.pagination == 'remote':
            # The frontend only holds the current page, which stream() refreshes if needed.
            self._processed, _ = self._get_data()
            return
        super()._stream(stream, rollover)
        self._update_style()
        self._update_selectable()
        self._update_children()

    def stream(self, stream_value, rollover=None, reset_index=True, follow=True):
        for ref, (model, _) in self._models.copy().items():
            self._apply_update([], {'follow': follow}, model, ref)
        nrows = self.page_size or self.initial_page_size
        # Streamed rows only land on the current page if it is not full,
        # while a rollover shifts the rows of every page.
        refresh_page = rollover is not None or (
            self._processed is None or self._length < self.page * nrows
        )
        super().stream(stream_value, rollover, reset_index)
        if not self.pagination:
            return
        self._update_max_page()
        if follow:
            length = self._length
            last_page = self._max_page(length, nrows)
            if self.page != last_page:
                self.page = last_page
                return
        if self.pagination == 'remote' and refresh_page:
            self._update_cds()

    def _map_patch_to_page(self, patch):
        """
        Maps patch positions in the value to positions on the current
        page of the processed data, dropping patches off the page.
        """
        nrows = self.page_size or self.initial_page_size
        start = (self.page - 1) * nrows
        end = start + nrows
        if is_indexless(self._processed):
            # Rows are identified by their position in the value
            lookup = np.full(len(self.value), -1, dtype=np.int64)
            processed = row_position_array(self._processed)
            lookup[processed] = np.arange(len(processed))
            def to_positions(inds):
                return lookup[inds]
        else:
            labels = self.value.index
            processed_index = self._processed.index
            def to_positions(inds):
                return processed_index.get_indexer(labels[inds])
        mapped = {}
        for c, values in patch.items():
            expanded = []
            for ind, val in values:
                if isinstance(ind, slice):
                    expanded.extend(zip(range(ind.start or 0, ind.stop, ind.step or 1), val))
                else:
                    expanded.append((ind, val))
            if not expanded:
                continue
            positions = to_positions([ind for ind, _ in expanded])
            values = [
                (int(pos - start), val) for pos, (_, val) in zip(positions, expanded)
                if start <= pos < end
            ]
            if values:
                mapped[c] = values
        return mapped

    @updating
    def _patch(self, patch):
        for key in list(self._cleared_cells):
            column, idx = key
            if column in patch and not is_missing(self.value.at[idx, column]):
                del self._cleared_cells[key]
        remote = self.pagination == 'remote'
        # Locally the ColumnDataSource holds the unsorted, header-unfiltered
        # data so only Python-side filters change the row positions.
        if self._filters or (remote and (self.filters or self.sorters)):
            self._updating = False
            self._update_cds()
            return
        if remote:
            if has_index(self._processed) and not self._processed.index.is_unique:
                self._updating = False
                self._update_cds()
                return
            patch = self._map_patch_to_page(patch)
        if not patch:
            return
        super()._patch(patch)
        self._update_style()
        self._update_selectable()

    def _update_cds(self, *events):
        if any(e.obj is self and e.name == 'filters' for e in events):
            self._edited_indexes = []
        page_only = events and all(e.obj is self and e.name in ('page', 'page_size', 'sorters') for e in events)
        for event in events:
            if event.obj is not self or event.name != 'value':
                continue
            # The pre-edit snapshot used during sync belongs to the same table.
            if self._updating and event.old is self._old_value:
                continue
            if event.old is not event.new:
                self._cleared_cells.clear()
                self._pending_edits.clear()
            elif not self._updating and (self._pending_edits or self._cleared_cells) and has_index(self.value):
                self._retain_edits(len(self.value))
        if self._updating:
            return
        if page_only and self.pagination == 'local':
            return
        elif page_only and not self.pagination:
            self._processed, _ = self._get_data()
            return
        elif self.pagination == 'remote':
            # The clamped page is already in the source when its watchers run.
            if (len(events) == 1 and events[0].obj is self and events[0].name == 'page' and
                    events[0].type == 'changed' and self.page == self._data_page):
                return
            self._processed = None
        recompute = not all(
            e.obj is self and e.name in ('page', 'page_size', 'pagination') for e in events
        )
        self._refresh_data()
        # Page watchers must see the clamped page's data and controls.
        with param.parameterized.batch_call_watchers(self):
            if self.pagination:
                self._update_max_page()
            if self.pagination == 'remote':
                self._data_page = self.param.page.crop_to_bounds(self.page)
                if self.page != self._data_page:
                    self.page = self._data_page
            self._update_children(*events, data=self._data)
        self._update_selected()
        self._update_style(recompute)
        self._update_selectable()

    def _update_selectable(self):
        selectable = self._get_selectable()
        for ref, (model, _) in self._models.copy().items():
            self._apply_update([], {'selectable_rows': selectable}, model, ref)

    @param.depends('page_size', watch=True)
    def _update_max_page(self):
        length = self._length
        nrows = self.page_size or self.initial_page_size
        max_page = self._max_page(length, nrows)
        self.param.page.bounds = (1, max_page)
        for ref, (model, _) in self._models.copy().items():
            self._apply_update([], {'max_page': max_page, 'row_count': length}, model, ref)

    def _clear_selection_remote_pagination(self, event):
        if not self._updating and self.selection and event.new is not event.old and self.pagination == 'remote':
            self.selection = []

    def _update_selected(self, *events: param.parameterized.Event, indices=None):
        kwargs = {}
        if self.value is not None:
            # Compute integer indexes of the selected rows
            # on the displayed page
            indexed = has_index(self.value)
            indices = []
            if indexed:
                index = self.value.iloc[self.selection].index
                for ind in index:
                    try:
                        iloc = self._processed.index.get_loc(ind)
                        self._validate_iloc(ind, iloc)
                        indices.append((ind, iloc))
                    except KeyError:
                        continue
                processed_index = self._processed.index
            else:
                processed_index = row_positions(self._processed)
                locs = {pos: i for i, pos in enumerate(processed_index)}
                indices = [(ind, locs[ind]) for ind in self.selection if ind in locs]
            if self.pagination == 'remote':
                nrows = self.page_size or self.initial_page_size
                start = (self.page - 1) * nrows
                end = start+nrows
                p_range = processed_index[start:end]
                indices = [iloc - start for ind, iloc in indices
                           if ind in p_range]
            else:
                indices = [iloc for _, iloc in indices]
            kwargs['indices'] = indices
        super()._update_selected(*events, **kwargs)

    def _update_column(self, column: str, array: TDataColumn) -> None:
        remote = self.pagination == 'remote'
        if is_indexless(self.value):
            positions = row_position_array(self._processed)
            if remote:
                nrows = self.page_size or self.initial_page_size
                start = (self.page - 1) * nrows
                positions = positions[start:start+nrows]
            if len(positions) != len(array):
                return
            self._update_indexless(column, positions, array)
            self._fire_pending_edits(column, positions)
            return

        if remote:
            nrows = self.page_size or self.initial_page_size
            start = (self.page - 1) * nrows
            row_index = self._processed.iloc[start:start+nrows].index
        else:
            row_index = self._processed.index
        if len(row_index) != len(array):
            # Data sent for the table before its value was replaced cannot
            # be mapped onto the current rows.
            return

        if self.value[column].dtype == object:
            import pandas as pd
            before = self._processed[column]
            if remote:
                before = before.iloc[start:start+nrows]
            missing = np.asarray(pd.isna(array))
            # Only retain cleared cells whose edit event hasn't arrived yet.
            for pos in np.flatnonzero(before.isna().to_numpy() != missing):
                key = (column, _edit_index(row_index[pos]))
                if missing[pos] and key not in self._pending_edits:
                    self._cleared_cells[key] = before.iloc[pos]
                else:
                    self._cleared_cells.pop(key, None)

        flat_tuple = isinstance(column, tuple) and self.value.columns.nlevels == 1
        with _stringdtype_error(self.value, column, array):
            if flat_tuple:
                # .loc interprets a flat tuple as multiple column labels.
                rows = self.value.index.get_indexer_for(row_index)
                if (rows < 0).any():
                    raise KeyError(row_index[rows < 0])
                self.value.iloc[rows, self.value.columns.get_loc(column)] = array
            else:
                self.value.loc[row_index, column] = array
        with _silence_chained_assignment():
            if remote and flat_tuple:
                self._processed.iloc[start:start+nrows, self._processed.columns.get_loc(column)] = array
            elif remote:
                self._processed.loc[row_index, column] = array
            elif self._processed is not self.value:
                # Replacing the column would let pandas infer a new dtype before the edit event.
                self._processed.iloc[:, self._processed.columns.get_loc(column)] = array
        if remote and self.filters:
            import pandas as pd
            field = self._field_name(column)
            col_filters = self._get_header_filters(
                pd.DataFrame({field: array}), columns=(field,)
            )
            if col_filters:
                mask = np.ones(len(array), dtype=bool)
                for f in col_filters:
                    if hasattr(f, 'fillna'):
                        f = f.fillna(False)
                    mask &= np.asarray(f, dtype=bool)
                for idx in row_index[~mask]:
                    if idx not in self._edited_indexes:
                        self._edited_indexes.append(idx)
        self._fire_pending_edits(column, row_index)

    def _map_indexes(self, indexes: list[int], existing: list[int] = [], add: bool = True) -> list[int]:
        if self.pagination == 'remote':
            nrows = self.page_size or self.initial_page_size
            start = (self.page-1)*nrows
        else:
            start = 0
        ilocs = list(existing)
        if is_indexless(self._processed):
            positions = row_positions(self._processed)
            for ind in indexes:
                if not (0 <= start+ind < len(positions)):
                    continue
                pos = positions[start+ind]
                if add:
                    ilocs.append(pos)
                elif pos in ilocs:
                    ilocs.remove(pos)
            return list(dict.fromkeys(ilocs))
        try:
            index = self._processed.iloc[[start+ind for ind in indexes]].index
        except IndexError:
            index = self._processed.iloc[[]].index
        for v in index:
            try:
                iloc = self.value.index.get_loc(v)
                self._validate_iloc(v, iloc)
            except KeyError:
                continue
            if add:
                ilocs.append(iloc)
            elif iloc in ilocs:
                ilocs.remove(iloc)
        return list(dict.fromkeys(ilocs))

    def _update_expanded(self, expanded):
        self.expanded = self._map_indexes(expanded)

    def _update_selection(self, indices: list[int] | SelectionEvent):
        if isinstance(indices, list):
            selected = True
            ilocs: list[int] = []
            inds = indices
        else:
            selected = indices.selected
            ilocs = [] if indices.flush else self.selection.copy()
            inds = indices.indices
        ilocs = self._map_indexes(inds, ilocs, add=selected)
        if (isinstance(self.selectable, int) and not isinstance(self.selectable, bool)
                and len(ilocs) > self.selectable):
            ilocs = ilocs[len(ilocs) - self.selectable:]
        self.selection = ilocs  # type: ignore

    def _get_columns(self) -> list[TabulatorColumn]:  # type: ignore[override]
        from ..models.tabulator import TabulatorColumn
        return [
            TabulatorColumn(
                field=column.field, title=column.title, width=column.width,
                formatter=_cell_model_spec(column.formatter),
                editor=_cell_model_spec(column.editor),
            ) for column in super()._get_columns()
        ]

    def _get_properties(self, doc: Document | None = None) -> dict[str, t.Any]:
        properties = super()._get_properties(doc)
        properties['configuration'] = self._get_configuration(properties['columns'])
        properties['cell_styles'] = self._get_style_data()
        properties['indexes'] = self.indexes
        if self.pagination:
            length = self._length
            page_size = self.page_size or self.initial_page_size
            properties['max_page'] = self._max_page(length, page_size)
            properties['row_count'] = length
        if isinstance(self.selectable, str) and self.selectable.startswith('checkbox'):
            properties['select_mode'] = 'checkbox'
        else:
            properties['select_mode'] = self.selectable
        return properties

    def _process_param_change(self, params):
        if 'theme' in params or 'stylesheets' in params:
            theme_url = self._get_theme(params.pop('theme', self.theme))
            if theme_url:
                params['stylesheets'] = params.get('stylesheets', self.stylesheets) + [
                    ImportedStyleSheet(url=theme_url)
                ]
        params = Reactive._process_param_change(self, params)
        if 'disabled' in params:
            params['editable'] = not params.pop('disabled') and not (
                self.hierarchical and has_index(self.value) and self.value.index.nlevels > 1
            )
        if 'frozen_rows' in params:
            length = self._length
            params['frozen_rows'] = [
                length+r if r < 0 else r for r in params['frozen_rows']
            ]
        if 'hidden_columns' in params:
            if not self.show_index and has_index(self.value) and self.value.index.nlevels == 1:
                params['hidden_columns'] = params['hidden_columns'] + [self.value.index.name or 'index']
        if 'selectable_rows' in params:
            params['selectable_rows'] = self._get_selectable()
        return params

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        Tabulator._widget_type = lazy_load(
            'panel.models.tabulator', 'DataTabulator', isinstance(comm, JupyterComm), root
        )
        model = super()._get_model(doc, root, parent, comm)
        root = root or model
        self._child_panels, expanded = self._get_children()
        model.expanded = expanded
        model.children = self._get_model_children(doc, root, parent, comm)
        self._link_props(model, ['page', 'sorters', 'expanded', 'filters', 'page_size'], doc, root, comm)
        self._register_events('cell-click', 'table-edit', 'selection-change', model=model, doc=doc, comm=comm)
        return model

    def _get_filter_spec(self, column: TabulatorColumn) -> FilterSpec:
        fspec: FilterSpec = {}
        if not self.header_filters or (isinstance(self.header_filters, dict) and
                                       column.field not in self.header_filters):
            return fspec
        elif self.header_filters == True:
            if column.field in self.indexes:
                if len(self.indexes) == 1:
                    col = self.value.index
                else:
                    col = self.value.index.get_level_values(self.indexes.index(column.field))
                if col.dtype.kind in 'uif':
                    fspec['headerFilter'] = 'number'
                elif col.dtype.kind == 'b':
                    fspec['headerFilter'] = 'tickCross'
                    fspec['headerFilterParams'] = {'tristate': True, 'indeterminateValue': None}
                elif isdatetime(col) or col.dtype.kind == 'M':
                    fspec['headerFilter'] = False
                else:
                    fspec['headerFilter'] = True
            elif isinstance(column.editor, DateEditor) or (
                isinstance(column.editor, dict) and column.editor['type'] == 'DateEditor'
            ):
                # Datetime filtering currently broken with Tabulator 5.4.3
                # Initial (empty) value of filter is passed to luxon.js
                # and causes error
                fspec['headerFilter'] = False
            else:
                fspec['headerFilter'] = True
            if fspec.get('headerFilter') not in (False, 'tickCross'):
                fspec['headerFilterPlaceholder'] = f'Filter by {column.title or column.field}...'
            return fspec
        filter_type = self.header_filters[column.field]
        if isinstance(filter_type, dict):
            filter_params = dict(filter_type)
            filter_type = filter_params.pop('type', True)
            filter_func = filter_params.pop('func', None)
            filter_placeholder = filter_params.pop('placeholder', None)
        else:
            filter_params = {}
            filter_func = None
            filter_placeholder = None
        # Tabulator JS renamed select and autocomplete to list, and relies on
        # valuesLookup set to True to autopopulate the filter, instead of
        # values. This ensure backwards compatibility.
        if filter_type in ['select', 'autocomplete']:
            self.param.warning(
                f'The {filter_type!r} filter has been deprecated, use '
                f'instead the "list" filter type to configure column {column.field!r}'
            )
            filter_type = 'list'
            if filter_params.get('values', False) is True:
                self.param.warning(
                    'Setting "values" to True has been deprecated, instead '
                    f'set "valuesLookup" to True to configure column {column.field!r}'
                )
                del filter_params['values']
                filter_params['valuesLookup'] = True
        if filter_type == 'list':
            if not filter_params:
                filter_params = {'valuesLookup': True}
            if filter_func is None:
                filter_func = 'in' if filter_params.get('multiselect') else 'like'
        # Tabulator's keywords filter reads matchAll and separator from
        # headerFilterFuncParams. headerFilterParams only configures the
        # header input, so leaving them there makes a local table match any
        # keyword. Remote pagination still filters in Python.
        func_params: dict[str, t.Any] = {}
        if filter_func == 'keywords':
            for key in ('matchAll', 'separator'):
                if key in filter_params:
                    func_params[key] = filter_params.pop(key)
        fspec['headerFilter'] = filter_type
        if filter_params:
            fspec['headerFilterParams'] = filter_params
        if filter_func:
            fspec['headerFilterFunc'] = filter_func
        if func_params:
            fspec['headerFilterFuncParams'] = func_params
        if filter_placeholder:
            fspec['headerFilterPlaceholder'] = filter_placeholder
        return fspec

    def _config_columns(self, column_objs: list[TabulatorColumn]) -> Sequence[ColumnSpec | GroupSpec]:
        column_objs = list(column_objs)
        groups: dict[str, GroupSpec] = {}
        columns: Sequence[ColumnSpec | GroupSpec] = []
        selectable = self.selectable
        if self.row_content is not None:
            columns.append({
                "formatter": "expand"
            })
        if isinstance(selectable, str) and selectable.startswith('checkbox'):
            title = "" if selectable.endswith('-single') else "rowSelection"
            columns.append({
                "formatter": "rowSelection",
                "titleFormatter": title,
                "hozAlign": "center",
                "headerSort": False,
                "frozen": True,
                "width": 40,
            })
        if isinstance(self.frozen_columns, dict):
            left_frozen_columns = [col for col in column_objs if
                                   self.frozen_columns.get(col.field, self.frozen_columns.get(column_objs.index(col))) == "left"]
            right_frozen_columns = [col for col in column_objs if
                                    self.frozen_columns.get(col.field, self.frozen_columns.get(column_objs.index(col))) == "right"]
            non_frozen_columns = [col for col in column_objs if
                                  col.field not in self.frozen_columns and column_objs.index(col) not in self.frozen_columns]
            ordered_columns = left_frozen_columns + non_frozen_columns + right_frozen_columns
        else:
            ordered_columns = []
            for col in self.frozen_columns:
                if isinstance(col, int):
                    ordered_columns.append(column_objs.pop(col))
                else:
                    cols = [c for c in column_objs if c.field == col]
                    if cols:
                        ordered_columns.append(cols[0])
                        column_objs.remove(cols[0])
            ordered_columns += column_objs

        grouping = {
            group: [str(gc) for gc in group_cols]
            for group, group_cols in self.groups.items()
        }
        for i, column in enumerate(ordered_columns):
            field = str(column.field)
            index = self._renamed_cols[field]
            matching_groups = [
                group for group, group_cols in grouping.items()
                if field in group_cols
            ]
            col_dict: ColumnSpec = dict(field=field)
            if isinstance(self.sortable, dict):
                col_dict['headerSort'] = _get_value_from_keys(self.sortable, index, field, True)
            elif not self.sortable:
                col_dict['headerSort'] = self.sortable
            if isinstance(self.text_align, str):
                col_dict['hozAlign'] = self.text_align  # type: ignore
            elif index in self.text_align or field in self.text_align:
                col_dict['hozAlign'] = _get_value_from_keys(self.text_align, index, field)
            if isinstance(self.header_align, str):
                col_dict['headerHozAlign'] = self.header_align  # type: ignore
            elif index in self.header_align or field in self.header_align:
                col_dict['headerHozAlign'] = _get_value_from_keys(self.header_align, index, field)  # type: ignore
            formatter = _get_value_from_keys(self.formatters, index, field)
            if 'headerHozAlign' not in col_dict:
                if 'hozAlign' in col_dict:
                    col_dict['headerHozAlign'] = col_dict['hozAlign']
                elif not isinstance(formatter, (str, dict, JSCode)):
                    # A Tabulator formatter given by name renders the cell itself,
                    # so the default Bokeh formatter's alignment does not apply.
                    spec = column.formatter
                    align = spec.get('text_align') if isinstance(spec, dict) else getattr(spec, 'text_align', None)
                    if isinstance(align, dict):
                        align = align.get('value')
                    if align in ('center', 'right'):
                        col_dict['headerHozAlign'] = align
            if isinstance(formatter, (str, JSCode)):
                col_dict['formatter'] = formatter
            elif isinstance(formatter, dict):
                formatter = dict(formatter)
                col_dict['formatter'] = formatter.pop('type')
                col_dict['formatterParams'] = formatter
            title_formatter = _get_value_from_keys(self.title_formatters, index, field)
            if isinstance(title_formatter, (str, JSCode)):
                col_dict['titleFormatter'] = title_formatter
            elif isinstance(title_formatter, dict):
                title_formatter = dict(title_formatter)
                col_dict['titleFormatter'] = title_formatter.pop('type')
                col_dict['titleFormatterParams'] = title_formatter
            if field in self.indexes:
                if self._mixed_index:
                    kind = 'O'
                elif len(self.indexes) == 1:
                    kind = self.value.index.dtype.kind
                else:
                    kind = self.value.index.get_level_values(self.indexes.index(field)).dtype.kind
            elif has_index(self.value):
                kind = self.value.dtypes[index].kind
            else:
                kind = dtype_kind(to_narwhals(self.value).schema[index])
            if kind == 'M':
                col_dict['sorter'] = 'timestamp'
            elif kind in 'iuf':
                col_dict['sorter'] = 'number'
            elif kind == 'b':
                col_dict['sorter'] = 'boolean'
                if not (index in self.formatters or field in self.formatters):
                    col_dict['formatter'] = 'tickCross'
                    col_dict['formatterParams'] = {'crossElement': False}
                    col_dict.setdefault('hozAlign', 'center')
            if index in self.editables or field in self.editables:
                col_dict['editable'] = _get_value_from_keys(self.editables, index, field)
            editor = _get_value_from_keys(self.editors, index, field)
            if (index in self.editors or field in self.editors) and editor is None:
                col_dict['editable'] = False
            if isinstance(editor, (str, JSCode)):
                col_dict['editor'] = editor
            elif isinstance(editor, dict):
                editor = dict(editor)
                col_dict['editor'] = editor.pop('type')
                col_dict['editorParams'] = editor
            if col_dict.get('editor') in ['select', 'autocomplete']:
                self.param.warning(
                    f'The {col_dict["editor"]!r} editor has been deprecated, use '
                    f'instead the "list" editor type to configure column {index!r}'
                )
                col_dict['editor'] = 'list'
                if col_dict.get('editorParams', {}).get('values', False) is True:
                    del col_dict['editorParams']['values']
                    col_dict['editorParams']['valuesLookup'] = True
            if index in self.frozen_columns or field in self.frozen_columns or i in self.frozen_columns:
                if index != field and field in self.frozen_columns:
                    msg = f"The {index} format should be preferred over the {field}."
                    warn(msg, DeprecationWarning)
                col_dict['frozen'] = True
            if isinstance(self.widths, dict) and (col_width := _get_value_from_keys(self.widths, index, field)) and isinstance(col_width, str):
                col_dict['width'] = col_width
            col_dict.update(self._get_filter_spec(column))

            if index in self.header_tooltips or field in self.header_tooltips:
                col_dict["headerTooltip"] = _get_value_from_keys(self.header_tooltips, index, field)

            if isinstance(index, tuple):
                children = columns
                last = t.cast("GroupSpec", children[-1] if len(children) > 0 else {})
                for j, group in enumerate(index[:-1]):
                    group_title = self.titles.get(index[: j + 1], str(group))
                    if 'title' in last and last['title'] == group_title:
                        new = False
                        children = last['columns']
                    else:
                        new = True
                        children.append({
                            'columns': [],
                            'title': group_title,
                        })
                    last = t.cast("GroupSpec", children[-1])
                    if new:
                        children = last['columns']
                children.append(col_dict)
                column.update(title=self.titles.get(index, str(index[-1])))
            elif matching_groups:
                group = matching_groups[0]
                if group in groups:
                    groups[group]['columns'].append(col_dict)
                    continue
                group_dict: GroupSpec = {
                    'title': group,
                    'columns': [col_dict]
                }
                groups[group] = group_dict
                columns.append(group_dict)
            else:
                columns.append(col_dict)
        return columns

    def _get_configuration(self, columns: list[TabulatorColumn]) -> dict[str, t.Any]:
        """
        Returns the Tabulator configuration.
        """
        configuration = dict(self._configuration)
        if 'selectable' not in configuration:
            configuration['selectable'] = self.selectable
        if self.groups and 'columns' in configuration:
            raise ValueError("Groups must be defined either explicitly "
                             "or via the configuration, not both.")
        user_columns = {v["field"]: v for v in configuration.get('columns', {})}
        configuration["columns"] = self._config_columns(columns)
        for idx, col in enumerate(columns):
            if (name := col.field) in user_columns:
                configuration["columns"][idx] |= user_columns[name]
        configuration['dataTree'] = self.hierarchical
        if self.sizing_mode in ('stretch_height', 'stretch_both'):
            configuration['maxHeight'] = '100%'
        elif self.height:
            configuration['height'] = self.height
        return configuration

    def download(self, filename: str = 'table.csv'):
        """
        Triggers downloading of the table as a CSV or JSON.

        Parameters
        ----------
        filename: str
            The filename to save the table as.
        """
        for ref, (model, _) in self._models.copy().items():
            self._apply_update({}, {'filename': filename}, model, ref)
            self._apply_update({}, {'download': not model.download}, model, ref)

    def download_menu(self, text_kwargs={}, button_kwargs={}):
        """
        Returns a menu containing a TextInput and Button widget to set
        the filename and trigger a client-side download of the data.

        Parameters
        ----------
        text_kwargs: dict
            Keyword arguments passed to the TextInput constructor
        button_kwargs: dict
            Keyword arguments passed to the Button constructor

        Returns
        -------
        filename: TextInput
            The TextInput widget setting a filename.
        button: Button
            The Button that triggers a download.
        """
        text_kwargs = dict(text_kwargs)
        if 'label' not in text_kwargs:
            text_kwargs['label'] = 'Filename'
        if 'value' not in text_kwargs:
            text_kwargs['value'] = 'table.csv'
        filename = TextInput(**text_kwargs)

        button_kwargs = dict(button_kwargs)
        if 'label' not in button_kwargs:
            button_kwargs['label'] = 'Download'
        button = Button(**button_kwargs)
        button.js_on_click({'table': self, 'filename': filename}, code="""
        table.filename = filename.value
        table.download = !table.download
        """)
        return filename, button

    def on_edit(self, callback: Callable[[TableEditEvent], None]):
        """
        Register a callback to be executed when a cell is edited.
        Whenever a cell is edited on_edit callbacks are called with
        a TableEditEvent as the first argument containing the column,
        row and value of the edited cell.

        Parameters
        ----------
        callback: (callable)
            The callback to run on edit events.
        """
        self._on_edit_callbacks.append(callback)

    def on_click(self, callback: Callable[[CellClickEvent], None], column: str | None = None):
        """
        Register a callback to be executed when any cell is clicked.
        The callback is given a CellClickEvent declaring the column
        and row of the cell that was clicked.

        Parameters
        ----------
        callback: (callable)
            The callback to run on edit events.
        column: (str)
            Optional argument restricting the callback to a specific
            column.
        """
        if column not in self._on_click_callbacks:
            self._on_click_callbacks[column] = []
        self._on_click_callbacks[column].append(callback)

    @property
    def current_view(self) -> pd.DataFrame:
        """
        Returns the current view of the table after filtering and
        sorting are applied.
        """
        df = self._processed
        if self.pagination != 'remote':
            df = self._filter_dataframe(df, header_filters=True, internal_filters=False)
            df = self._sort_df(df)
        if is_indexless(df):
            return drop_row_index(df)
        return df
