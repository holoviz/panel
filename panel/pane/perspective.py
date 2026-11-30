from __future__ import annotations

import datetime as dt
import sys
import typing as t
import weakref

from enum import Enum
from functools import partial

import numpy as np
import param

from bokeh.document.events import ColumnsStreamedEvent
from bokeh.models import ColumnDataSource
from packaging.version import Version
from pyviz_comms import JupyterComm

from ..io.resources import imported_stylesheet
from ..io.state import state
from ..reactive import ReactiveData
from ..util import datetime_types, lazy_load, updating
from ..util.dataframe import (
    column_names, is_dataframe, is_indexless, to_column_data, to_narwhals,
)
from ..viewable import Viewable
from .base import ModelPane

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    import pandas as pd

    from bokeh.document import Document
    from bokeh.model import Model
    from bokeh.models.sources import DataDict, Patches
    from pyviz_comms import Comm

    from ..models.perspective import PerspectiveClickEvent

    SortLiteral = t.Literal["asc", "desc"]

DEFAULT_THEME = "pro"

THEMES = [
    'material', 'material-dark', 'monokai', 'solarized', 'solarized-dark',
    'vaporwave', 'pro', 'pro-dark'
]

class Plugin(Enum):
    """The plugins (grids/charts) available in Perspective.  Pass these into
    the `plugin` arg in `PerspectiveWidget` or `PerspectiveViewer`.
    """

    HYPERGRID = "hypergrid"  # hypergrid
    GRID = "datagrid"  # hypergrid
    YBAR_D3 = "d3_y_bar"  # d3fc
    XBAR_D3 = "d3_x_bar"  # d3fc
    XYLINE_D3 = "d3_xy_line"  # d3fc
    YLINE_D3 = "d3_y_line"  # d3fc
    YAREA_D3 = "d3_y_area"  # d3fc
    YSCATTER_D3 = "d3_y_scatter"  # d3fc
    XYSCATTER_D3 = "d3_xy_scatter"  # d3fc
    TREEMAP_D3 = "d3_treemap"  # d3fc
    SUNBURST_D3 = "d3_sunburst"  # d3fc
    HEATMAP_D3 = "d3_heatmap"  # d3fc
    CANDLESTICK = "d3_candlestick"  # d3fc
    CANDLESTICK_D3 = "d3_candlestick"  # noqa: PIE796, d3fc
    OHLC = "d3_ohlc"  # d3fc
    OHLC_D3 = "d3_ohlc"  # noqa: PIE796, d3fc

    @staticmethod
    def options():
        """
        Returns the list of options of the PerspectiveViewer, like Hypergrid, Grid etc.

        Returns
        -------
        options: list
          A list of available options
        """
        return list(c.value for c in Plugin)


def deconstruct_pandas(data, kwargs=None):
    """
    Given a dataframe, flatten it by resetting the index and memoizing
    the pivots that were applied.

    This code was copied from the Perspective repository and is
    reproduced under Apache 2.0 license. See the original at:

    https://github.com/finos/perspective/blob/master/python/perspective/perspective/core/data/pd.py

    Parameters
    ----------
    data: (pandas.dataframe)
      A Pandas DataFrame to parse

    Returns
    -------
    data: pandas.DataFrame
      A flattened version of the DataFrame
    kwargs: dict
      A dictionary containing optional members `columns`,
      `group_by`, and `split_by`.
    """
    import pandas as pd
    kwargs = kwargs or {}
    kwargs = {"columns": [], "group_by": [], "split_by": []}

    if isinstance(data.index, pd.PeriodIndex):
        data.index = data.index.to_timestamp()

    if isinstance(data, pd.DataFrame):
        if hasattr(pd, "CategoricalDtype"):
            for k, v in data.dtypes.items():
                if isinstance(v, pd.CategoricalDtype):
                    data[k] = data[k].astype(str)

    if (
        isinstance(data, pd.DataFrame)
        and isinstance(data.columns, pd.MultiIndex)
        and isinstance(data.index, pd.MultiIndex)
    ):
        # Row and col pivots
        kwargs["group_by"].extend([str(c) for c in data.index.names])

        # Two strategies
        if None in data.columns.names:
            # In this case, we need to extract the column names from the row
            # e.g. pt = pd.pivot_table(df, values = ['Discount','Sales'], index=['Country','Region'], columns=["State","Quantity"])
            # Table will be
            #                       Discount             Sales
            #         State       Alabama Alaska ...      Alabama Alaska ...
            #         Quantity    150 350 ...             300 500
            # Country Region
            #  US     Region 0    ...
            #  US     Region 1
            #
            # We need to transform this to:
            # group_by = ['Country', 'Region']
            # split_by = ['State', 'Quantity']
            # columns = ['Discount', 'Sales']
            existent = kwargs["group_by"] + data.columns.names
            for c in data.columns.names:
                if c is not None:
                    kwargs["split_by"].append(c)
                    data = data.stack()
            data = pd.DataFrame(data).reset_index()

            for new_column in data.columns:
                if new_column not in existent:
                    kwargs["columns"].append(new_column)
        else:
            # In this case, we have no need as the values is just a single entry
            # e.g. pt = pd.pivot_table(df, values = 'Discount', index=['Country','Region'], columns = ['Category', 'Segment'])
            for _ in kwargs["group_by"]:
                # unstack row pivots
                data = data.unstack()
            data = pd.DataFrame(data)

        # this rather weird loop is to map existing None columns into
        # levels, e.g. in the `else` block above, to reconstruct
        # the "Discount" name. IDK if this is stored or if the name is
        # lots, so we'll just call it 'index', 'index-1', ...
        i = 0
        new_names = list(data.index.names)
        for j, val in enumerate(data.index.names):
            if val is None:
                new_names[j] = "index" if i == 0 else f"index-{i}"
                i += 1
                # kwargs['group_by'].append(str(new_names[j]))
            else:
                if str(val) not in kwargs["group_by"]:
                    kwargs["split_by"].append(str(val))

        # Finally, remap any values columns to have column name 'value'
        data.index.names = new_names
        data = data.reset_index()  # copy
        data.columns = [
            str(c)
            if c
            in ["index"]
            + kwargs["group_by"]
            + kwargs["split_by"]
            + kwargs["columns"]
            else "value"
            for c in data.columns
        ]
        kwargs["columns"].extend(
            [
                "value"
                for c in data.columns
                if c
                not in ["index"]
                + kwargs["group_by"]
                + kwargs["split_by"]
                + kwargs["columns"]
            ]
        )
    elif isinstance(data, pd.DataFrame) and isinstance(data.columns, pd.MultiIndex):
        # Col pivots
        if data.index.name:
            kwargs["group_by"].append(str(data.index.name))
            push_row_pivot = False
        else:
            push_row_pivot = True

        data = pd.DataFrame(data.unstack())

        i = 0
        new_names = list(data.index.names)
        for j, val in enumerate(data.index.names):
            if val is None:
                new_names[j] = "index" if i == 0 else f"index-{i}"
                i += 1
                if push_row_pivot:
                    kwargs["group_by"].append(str(new_names[j]))
            else:
                if str(val) not in kwargs["group_by"]:
                    kwargs["split_by"].append(str(val))

        data.index.names = new_names
        data.columns = [
            str(c)
            if c in ["index"] + kwargs["group_by"] + kwargs["split_by"]
            else "value"
            for c in data.columns
        ]
        kwargs["columns"].extend(
            [
                "value"
                for c in data.columns
                if c not in ["index"] + kwargs["group_by"] + kwargs["split_by"]
            ]
        )

    elif isinstance(data, pd.DataFrame) and isinstance(data.index, pd.MultiIndex):
        # Row pivots
        kwargs["group_by"].extend(list(data.index.names))
        data = data.reset_index()  # copy

    if isinstance(data, pd.DataFrame):
        # flat df
        if "index" not in [str(c).lower() for c in data.columns]:
            data = data.reset_index(col_fill="index")

        if not kwargs["columns"]:
            # might already be set in row+col pivot df
            kwargs["columns"].extend([str(c) for c in data.columns])
            data.columns = kwargs["columns"]

    if isinstance(data, pd.Series):
        # Series
        flattened = data.reset_index()  # copy

        if isinstance(data, pd.Series):
            # preserve name from series
            flattened.name = data.name

            # make sure all columns are strings
            flattened.columns = [str(c) for c in flattened.columns]

        data = flattened

    return data, kwargs


class Perspective(ModelPane, ReactiveData):
    """
    The `Perspective` pane provides an interactive visualization component for
    large, real-time datasets built on the Perspective project.

    Reference: https://panel.holoviz.org/reference/panes/Perspective.html

    :Example:

    >>> Perspective(df, plugin='hypergrid', theme='pro-dark')
    """

    aggregates = param.Dict(default=None, nested_refs=True, doc="""
      How to aggregate. For example {"x": "distinct count"}""")

    columns: list[str | int] = param.List(default=None, item_type=(str, int), nested_refs=True, doc="""
      A list of source columns to show as columns. For example ["x", "y"]""")  # type: ignore[assignment, ty:invalid-assignment]

    columns_config = param.Dict(default=None, nested_refs=True, doc="""
      Column configuration allowing specification of formatters, coloring
      and a variety of other attributes for each column.""")

    editable = param.Boolean(default=True, allow_None=True, doc="""
      Whether items are editable.""")

    expressions = param.ClassSelector(class_=(dict, list), default=None, nested_refs=True, doc="""
      A list of expressions computing new columns from existing columns.
      For example [""x"+"index""]""")

    split_by: list[str | int] = param.List(default=None, item_type=(str, int), nested_refs=True, doc="""
      A list of source columns to pivot by. For example ["x", "y"]""")  # type: ignore[assignment, ty:invalid-assignment]

    filters: list[tuple[str | int, str, t.Any] | list[t.Any]] | None = param.List(
        default=None, item_type=(tuple, list), nested_refs=True, doc="""
      How to filter. For example [["x", "<", 3],["y", "contains", "abc"]]""")  # type: ignore[assignment, ty:invalid-assignment]

    min_width = param.Integer(default=420, bounds=(0, None), allow_None=True, doc="""
        Minimal width of the component (in pixels) if width is adjustable.""")

    object = param.Parameter(doc="""
      The plot data declared as a dictionary of arrays or a DataFrame.""")

    group_by: list[str | int] = param.List(default=None, item_type=(str, int), doc="""
      A list of source columns to group by. For example ["x", "y"]""")  # type: ignore[assignment, ty:invalid-assignment]

    selectable = param.Boolean(default=True, allow_None=True, doc="""
      Whether items are selectable.""")

    sort: list[str | int | tuple[str, SortLiteral] | list[str]] | None = param.List(
        default=None, item_type=(str, int, tuple, list), doc="""
      How to sort. For example[["x","desc"]]""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin: t.Literal[
        'hypergrid', 'datagrid', 'd3_y_bar', 'd3_x_bar', 'd3_xy_line', 'd3_y_line',
        'd3_y_area', 'd3_y_scatter', 'd3_xy_scatter', 'd3_treemap', 'd3_sunburst',
        'd3_heatmap', 'd3_candlestick', 'd3_ohlc',
    ] = param.Selector(default=Plugin.GRID.value, objects=Plugin.options(), doc="""
      The name of a plugin to display the data. For example hypergrid or d3_xy_scatter.""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin_config = param.Dict(default={}, nested_refs=True, doc="""
      Configuration for the PerspectiveViewerPlugin.""")

    settings = param.Boolean(default=True, doc="""
      Whether to show the settings menu.""")

    theme: t.Literal[
        'material', 'material-dark', 'monokai', 'solarized', 'solarized-dark',
        'vaporwave', 'pro', 'pro-dark',
    ] = param.Selector(default='pro', objects=THEMES, doc="""
      The style of the PerspectiveViewer. For example pro-dark""")  # type: ignore[assignment, ty:invalid-assignment]

    title = param.String(default=None, doc="""
      Title for the Perspective viewer.""")

    priority: t.ClassVar[float | bool | None] = None

    _bokeh_model: t.ClassVar[type[Model] | None] = None

    _data_params: t.ClassVar[list[str]] = ['object']

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'selection': None
    }

    _updates: t.ClassVar[bool] = True

    @classmethod
    def applies(cls, object):
        if isinstance(object, dict) and all(isinstance(v, (list, np.ndarray)) for v in object.values()):
            return 0 if object else None
        elif 'pandas' in sys.modules:
            import pandas as pd
            if isinstance(object, pd.DataFrame):
                return 0
        if is_dataframe(object):
            return 0
        return False

    def __init__(self, object=None, **params):
        click_handler = params.pop('on_click', None)
        self._on_click_callbacks = []
        super().__init__(object, **params)
        if click_handler:
            self.on_click(click_handler)

    def _get_data(self):
        if self.object is None:
            return {}, {}
        # ReactiveData builds the data during super().__init__, before PaneBase
        # gets to validate the object, so the type check has to happen here to
        # cover both construction and later assignment to .object.
        if self.applies(self.object) is False:
            self._type_error(self.object)
        if isinstance(self.object, dict):
            ncols = len(self.object)
            df = data = self.object
        elif is_indexless(self.object):
            df = self.object
            data = self._indexless_data(df)
            ncols = len(data)
        elif self._can_share_data(self.object):
            # A pandas snapshot keeps queued updates isolated under copy-on-write.
            df = self.object.copy(deep=False)
            columns = self._pandas_columns(df)
            defaults = {'columns': list(columns), 'group_by': [], 'split_by': []}
            self.param.update(**{k: v for k, v in defaults.items() if getattr(self, k) is None})
            return df, columns
        else:
            df, kwargs = deconstruct_pandas(self.object)
            ncols = len(df.columns)
            data = {col: df[col].values for col in df.columns}
            if kwargs:
                self.param.update(**{
                    k: v for k, v in kwargs.items()
                    if getattr(self, k) is None
                })
        cols = {self._as_digit(c) for c in column_names(df)}
        if len(cols) != ncols:
            raise ValueError("Integer columns must be unique when "
                             "converted to strings.")
        return df, {str(k): self._cow(v) for k, v in data.items()}

    @staticmethod
    def _can_share_data(frame: t.Any) -> bool:
        pd = sys.modules.get('pandas')
        return (
            pd is not None and isinstance(frame, pd.DataFrame) and Version(pd.__version__).major >= 3 and
            isinstance(frame.index, pd.RangeIndex) and frame.index.name is None and frame.index.step == 1 and
            frame.columns.is_unique and all(isinstance(c, str) and c.lower() != 'index' for c in frame.columns) and
            all(isinstance(d, np.dtype) and d.kind in 'biuf' for d in frame.dtypes)
        )

    @staticmethod
    def _pandas_columns(frame: pd.DataFrame) -> dict[str, np.ndarray]:
        columns = {'index': frame.index.to_numpy()}
        columns.update({c: frame[c].to_numpy() for c in frame.columns})
        for name, values in columns.items():
            if values.flags.writeable:
                view = values.view()
                view.flags.writeable = False
                columns[name] = view
        return columns

    def stream(
        self, stream_value: pd.DataFrame | pd.Series | DataDict,
        rollover: int | None = None, reset_index: bool = True,
    ) -> None:
        pd = sys.modules.get('pandas')
        if (
            pd is not None and isinstance(stream_value, pd.Series) and self._can_share_data(self._processed) and
            stream_value.index.is_unique and set(stream_value.index) == set(self._processed.columns)
        ):
            batch = pd.DataFrame({col: [value] for col, value in stream_value.items()})
            if self._can_share_data(batch):
                stream_value, reset_index = batch, True
        super().stream(stream_value, rollover, reset_index)

    @updating
    def _stream_dataframe_update(
        self, stream: pd.DataFrame, rollover: int | None, previous: DataDict
    ) -> None:
        if (
            not self._can_share_data(stream) or not self._can_share_data(self._processed) or
            (rollover is not None and rollover <= 0)
        ):
            super()._stream_dataframe_update(stream, rollover, previous)
            return
        # Queued updates must not retain a full table for each batch.
        before = {k: weakref.ref(v) for k, v in previous.items() if isinstance(v, np.ndarray)}
        self._dispatch_data_update(partial(
            self._apply_shared_stream, added=self._pandas_columns(stream), rollover=rollover,
            previous=before, snapshot=weakref.ref(self._processed),
        ))

    def _apply_shared_stream(
        self, ref: str, model: Model, *, added: dict[str, np.ndarray], rollover: int | None,
        previous: dict[str, weakref.ReferenceType[np.ndarray]], snapshot: weakref.ReferenceType[pd.DataFrame],
    ) -> None:
        source = model.source
        data = source.data
        updated = self._data
        if (
            snapshot() is not self._processed or not (added.keys() == data.keys() == updated.keys()) or
            not self._matches_stream(data, updated, added, rollover, previous)
        ):
            self._apply_stream(ref, model, dict(added), rollover)
            return
        old_data = dict(data)
        self._changing[ref] = ['data']
        try:
            # Bypass the full-data notification; the browser only needs the batch.
            dict.update(data, updated)
            hint = ColumnsStreamedEvent(source.document, source, 'data', dict(added), rollover)
            source.trigger('data', old_data, data, hint=hint)
        finally:
            del self._changing[ref]

    @staticmethod
    def _matches_stream(
        data: DataDict, updated: DataDict, added: dict[str, np.ndarray], rollover: int | None,
        previous: dict[str, weakref.ReferenceType[np.ndarray]],
    ) -> bool:
        for col, batch in added.items():
            old, new = data[col], updated[col]
            if (
                not isinstance(old, np.ndarray) or not isinstance(new, np.ndarray) or
                old.dtype != batch.dtype or new.dtype != batch.dtype
            ):
                return False
            size = len(old) + len(batch)
            if len(new) != (size if rollover is None else min(size, rollover)):
                return False
            size = min(len(batch), len(new))
            kept = len(new) - size
            if size and not np.array_equal(new[kept:], batch[-size:], equal_nan=True):
                return False
            prior = previous.get(col)
            if kept and (prior is None or prior() is not old):
                if not np.array_equal(old[-kept:], new[:kept], equal_nan=True):
                    return False
        return True

    def _apply_patch(self, ref: str, model: Model, patch: Patches) -> None:
        data = model.source.data
        detached = {
            col: array.copy() for col in patch
            if isinstance(array := data.get(col), np.ndarray) and not array.flags.writeable
        }
        # Let Bokeh validate and apply the patch without writing into pandas' buffers.
        dict.update(data, detached)
        super()._apply_patch(ref, model, patch)
        for col in patch:
            if (
                isinstance(array := data.get(col), np.ndarray) and
                isinstance(values := self._data.get(col), np.ndarray) and
                not values.flags.writeable and array.dtype == values.dtype and
                np.array_equal(array, values, equal_nan=True)
            ):
                dict.__setitem__(data, col, values)

    @staticmethod
    def _indexless_data(df) -> dict[str, np.ndarray]:
        import narwhals.stable.v2 as nw
        nw_df = to_narwhals(df)
        # Perspective does not support categoricals, cast them to strings
        nw_df = nw_df.with_columns([
            nw.col(col).cast(nw.String) for col, dtype in nw_df.schema.items()
            if dtype in (nw.Categorical, nw.Enum)
        ])
        return to_column_data(nw_df.to_native())

    @staticmethod
    def _cow(v):
        # Makes a copy if an numpy array is set to not writeable
        # this is done by Pandas 3.0 Copy-On-Write
        if isinstance(v, np.ndarray) and not v.flags.writeable:
            return v.copy()
        return v

    def _filter_properties(self, properties):
        ignored = list(Viewable.param)
        return [p for p in properties if p not in ignored]

    def _get_properties(self, doc, source=None):
        props = super()._get_properties(doc)
        if 'theme' in props and 'material' in props['theme']:
            props['theme'] = props['theme'].replace('material', 'pro')
        del props['object']
        if source is None:
            source = ColumnDataSource(data=self._data)
        else:
            source.data = self._data
        props['source'] = source
        props['schema'] = schema = {}
        for col, array in source.data.items():
            if not isinstance(array, np.ndarray):
                array = np.asarray(array)
            kind = array.dtype.kind
            if kind == 'M':
                schema[col] = 'datetime'
            elif kind in 'ui':
                schema[col] = 'integer'
            elif kind == 'b':
                schema[col] = 'boolean'
            elif kind == 'f':
                schema[col] = 'float'
            elif kind in 'sU':
                schema[col] = 'string'
            else:
                if len(array):
                    value = array[0]
                    if isinstance(value, datetime_types) and type(value) is not dt.date:
                        schema[col] = 'datetime'
                    elif isinstance(value, dt.date):
                        schema[col] = 'date'
                    elif isinstance(value, str):
                        schema[col] = 'string'
                    elif isinstance(value, (float, np.floating)):
                        schema[col] = 'float'
                    elif isinstance(value, (int, np.integer)):
                        schema[col] = 'integer'
                    else:
                        schema[col] = 'string'
                else:
                    schema[col] = 'string'
        return props

    def _get_theme(self, theme, resources=None):
        from ..models.perspective import THEME_URL
        theme = theme.replace('material', 'pro')
        theme_url = f'{THEME_URL}{theme}.css'
        if self._bokeh_model is not None:
            self._bokeh_model.__css_raw__ = self._bokeh_model.__css_raw__[:5] + [theme_url]
        return theme_url

    def _process_param_change(self, params):
        if 'stylesheets' in params or 'theme' in params:
            self._get_theme(params.get('theme', self.theme))
            css = getattr(self._bokeh_model, '__css__', [])
            params['stylesheets'] = [
                imported_stylesheet(ss) for ss in css
            ] + params.get('stylesheets', self.stylesheets)
        if 'theme' in params and 'material' in params['theme']:
            params['theme'] = params['theme'].replace('material', 'pro')
        props = super()._process_param_change(params)
        for p in ('columns', 'group_by', 'split_by'):
            if props.get(p):
                props[p] = [None if col is None else str(col) for col in props[p]]
        if props.get('settings'):
            props['height'] = self.height or 300
        else:
            props['height'] = self.height or 150
        if props.get('sort'):
            props['sort'] = [[str(col), *args] for col, *args in props['sort']]
        if props.get('filters'):
            props['filters'] = [[str(col), *args] for col, *args in props['filters']]
        if props.get('aggregates'):
            props['aggregates'] = {str(col): agg for col, agg in props['aggregates'].items()}
        if isinstance(props.get('expressions'), list):
            props['expressions'] = {f'expression_{i}': exp for i, exp in enumerate(props['expressions'])}
        return props

    def _as_digit(self, col):
        if self._processed is None or col is None:
            return col
        columns = column_names(self._processed)
        if col in columns:
            return col
        elif col.isdigit() and int(col) in columns:
            return int(col)
        return col

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        params = super()._process_property_change(props)
        for prop in ('columns', 'group_by', 'split_by'):
            if prop not in params:
                continue
            params[prop] = [self._as_digit(col) for col in params[prop]]
        if params.get('sort'):
            params['sort'] = [[self._as_digit(col), *args] for col, *args in params['sort']]
        if params.get('filters'):
            params['filters'] = [[self._as_digit(col), *args] for col, *args in params['filters']]
        if params.get('aggregates'):
            params['aggregates'] = {self._as_digit(col): agg for col, agg in params['aggregates'].items()}
        return params

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        Perspective._bokeh_model = lazy_load(
            'panel.models.perspective', 'Perspective', isinstance(comm, JupyterComm), root
        )
        model = super()._get_model(doc, root, parent, comm)
        self._register_events('perspective-click', model=model, doc=doc, comm=comm)
        return model

    def _update_pane(self, *events) -> None:
        if not self._sent_by_stream(events):
            super()._update_pane(*events)

    def _update(self, ref: str, model: Model) -> None:
        model.update(**self._get_properties(model.document, source=model.source))

    def _process_event(self, event):
        if event.event_name == 'perspective-click':
            for cb in self._on_click_callbacks:
                state.execute(partial(cb, event), schedule=False)

    def on_click(self, callback: Callable[[PerspectiveClickEvent], None]):
        """
        Register a callback to be executed when any row is clicked.
        The callback is given a PerspectiveClickEvent declaring the
        config, column names, and row values of the row that was
        clicked.

        Parameters
        ----------
        callback: (callable)
            The callback to run on edit events.
        """
        self._on_click_callbacks.append(callback)
