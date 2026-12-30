from __future__ import annotations

import datetime as dt
import sys
import typing as t

from contextlib import nullcontext
from enum import Enum
from functools import partial
from pathlib import Path

import numpy as np
import param

from bokeh.document.events import ColumnDataChangedEvent
from bokeh.events import Event, ModelEvent
from bokeh.models import ColumnDataSource

from panel.config import config
from panel.custom import _BundledJSComponent
from panel.io.document import hold
from panel.io.resources import DIST_DIR
from panel.io.state import state
from panel.models.esm import DataEvent
from panel.pane.base import Pane
from panel.reactive import Reactive, ReactiveData
from panel.util import datetime_types, updating
from panel.util.dataframe import (
    column_names, is_dataframe, is_indexless, to_column_data, to_narwhals,
)

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

    SortLiteral = t.Literal["asc", "desc"]

PERSPECTIVE_VERSION = "5.12.0"

DEFAULT_THEME = "pro"

THEMES = [
    "blueprint", "botanical", "dracula", "eggplant", "gruvbox", "gruvbox-dark",
    "ledger", "material", "material-dark", "monokai", "nord", "phosphor", "pro",
    "pro-dark", "solarized", "solarized-dark", "vaporwave", "velvet",
]

_STRETCH_HEIGHT = ("stretch_height", "stretch_both", "scale_height", "scale_both")


def deconstruct_pandas(data, kwargs=None):
    """
    Given a dataframe, flatten it by resetting the index and memoizing
    the pivots that were applied.

    This code was copied from the Perspective repository and is
    reproduced under Apache 2.0 license. See the original at:

    https://github.com/finos/perspective/blob/master/python/perspective/perspective/core/data/pd.py

    Parameters
    ----------
    data: (pandas.DataFrame)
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
        kwargs["group_by"].extend([str(c) for c in data.index.names])

        if None in data.columns.names:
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
            for _ in kwargs["group_by"]:
                data = data.unstack()
            data = pd.DataFrame(data)

        i = 0
        new_names = list(data.index.names)
        for j, val in enumerate(data.index.names):
            if val is None:
                new_names[j] = "index" if i == 0 else f"index-{i}"
                i += 1
            else:
                if str(val) not in kwargs["group_by"]:
                    kwargs["split_by"].append(str(val))

        data.index.names = new_names
        data = data.reset_index()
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
        kwargs["group_by"].extend(list(data.index.names))
        data = data.reset_index()

    if isinstance(data, pd.DataFrame):
        if "index" not in [str(c).lower() for c in data.columns]:
            data = data.reset_index(col_fill="index")

        if not kwargs["columns"]:
            kwargs["columns"].extend([str(c) for c in data.columns])
            data.columns = kwargs["columns"]

    if isinstance(data, pd.Series):
        flattened = data.reset_index()
        flattened.name = data.name
        flattened.columns = [str(c) for c in flattened.columns]
        data = flattened

    return data, kwargs


class PerspectiveClickEvent(ModelEvent):

    event_name = 'perspective-click'

    def __init__(self, model, config, column_names, row):
        self.config = config
        self.column_names = column_names
        self.row = row
        super().__init__(model=model)

    def __repr__(self):
        return (
            f'{type(self).__name__}(config={self.config}, '
            f'column_names={self.column_names}, row={self.row})'
        )


class Plugin(Enum):
    """Viewer plugins. Pass the string value, for example `Plugin.GRID.value`, to `plugin`."""

    HYPERGRID = "hypergrid"
    GRID = "datagrid"
    # Keep d3_ names for apps written before the switch to WebGL.
    YBAR_D3 = "d3_y_bar"
    XBAR_D3 = "d3_x_bar"
    XYLINE_D3 = "d3_xy_line"
    YLINE_D3 = "d3_y_line"
    YAREA_D3 = "d3_y_area"
    YSCATTER_D3 = "d3_y_scatter"
    XYSCATTER_D3 = "d3_xy_scatter"
    TREEMAP_D3 = "d3_treemap"
    SUNBURST_D3 = "d3_sunburst"
    HEATMAP_D3 = "d3_heatmap"
    CANDLESTICK = "d3_candlestick"
    CANDLESTICK_D3 = "d3_candlestick"  # noqa: PIE796
    OHLC = "d3_ohlc"
    OHLC_D3 = "d3_ohlc"  # noqa: PIE796
    BOX = "box"
    DENSITY = "density"
    MAP_SCATTER = "map_scatter"
    MAP_LINE = "map_line"
    MAP_DENSITY = "map_density"

    @staticmethod
    def options() -> list[str]:
        """Return the accepted values of `Perspective.plugin`."""
        return [c.value for c in Plugin]


class Perspective(_BundledJSComponent, Pane, ReactiveData):
    """
    Display a pivot table or WebGL chart with the Perspective viewer.

    Reference: https://panel.holoviz.org/reference/panes/Perspective.html

    :Example:

    >>> Perspective(df, plugin='datagrid', theme='pro-dark')
    """

    aggregates = param.Dict(default=None, nested_refs=True, doc="""
      Aggregation by column when grouping rows, for example {"x": "distinct count"}.""")

    columns: list[str | int] = param.List(default=None, item_type=(str, int), nested_refs=True, doc="""
      Columns to display, in order. By default the viewer shows all columns.""")  # type: ignore[assignment, ty:invalid-assignment]

    columns_config = param.Dict(default=None, nested_refs=True, doc="""
      Display options keyed by column name, such as number formats and colors.""")

    editable = param.Boolean(default=True, allow_None=True, doc="""
      Whether the cells of the datagrid can be edited. Edits are applied
      to the data in the browser and are not synced back to Python.""")

    expressions = param.ClassSelector(class_=(dict, list), default=None, nested_refs=True, doc="""
      Expressions for computed columns, as a list or a mapping from names to
      expressions, for example {"total": '"x" + "y"'}.""")

    split_by: list[str | int] = param.List(default=None, item_type=(str, int), nested_refs=True, doc="""
      Columns whose distinct values form column groups in the pivot table.""")  # type: ignore[assignment, ty:invalid-assignment]

    filters: list[tuple[str | int, str, t.Any] | list[t.Any]] | None = param.List(
        default=None, item_type=(tuple, list), nested_refs=True, doc="""
      Row filters, for example [["x", "<", 3], ["y", "contains", "abc"]].""")  # type: ignore[assignment, ty:invalid-assignment]

    min_width = param.Integer(default=420, bounds=(0, None), allow_None=True, doc="""
        Minimal width of the component (in pixels) if width is adjustable.""")

    object = param.Parameter(doc="""
      Data to display: a dictionary of lists or arrays, a pandas or Polars
      DataFrame, or a PyArrow Table.""")

    group_by: list[str | int] = param.List(default=None, item_type=(str, int), doc="""
      Columns to group rows by, from the outermost to the innermost group.""")  # type: ignore[assignment, ty:invalid-assignment]

    selectable = param.Boolean(default=True, allow_None=True, doc="""
      Whether rows can be selected when the datagrid is not editable.""")

    sort: list[str | int | tuple[str, SortLiteral] | list[str]] | None = param.List(
        default=None, item_type=(str, int, tuple, list), doc="""
      Sort order by column, for example [["x", "desc"]].""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin: t.Literal[
        "hypergrid", "datagrid", "d3_y_bar", "d3_x_bar", "d3_xy_line", "d3_y_line",
        "d3_y_area", "d3_y_scatter", "d3_xy_scatter", "d3_treemap", "d3_sunburst",
        "d3_heatmap", "d3_candlestick", "d3_ohlc", "box", "density",
        "map_scatter", "map_line", "map_density",
    ] = param.Selector(default=Plugin.GRID.value, objects=Plugin.options(), doc="""
      Viewer plugin, for example "datagrid" or "d3_xy_scatter".""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin_config = param.Dict(default={}, nested_refs=True, doc="""
      Options for the current plugin, such as "scroll_lock" for the datagrid.""")

    settings = param.Boolean(default=True, doc="""
      Whether to show the settings menu.""")

    theme: t.Literal[
        "blueprint", "botanical", "dracula", "eggplant", "gruvbox", "gruvbox-dark",
        "ledger", "material", "material-dark", "monokai", "nord", "phosphor", "pro",
        "pro-dark", "solarized", "solarized-dark", "vaporwave", "velvet",
    ] = param.Selector(default=DEFAULT_THEME, objects=THEMES, doc="""
      Viewer theme. Defaults to "pro-dark" when pn.config.theme is "dark"
      and "pro" otherwise.""")  # type: ignore[assignment, ty:invalid-assignment]

    title = param.String(default=None, doc="""
      Title for the Perspective viewer.""")

    _schema = param.Dict(default={}, doc="Column name to Perspective type schema.")

    _source = param.ClassSelector(
        class_=ColumnDataSource, doc="ColumnDataSource syncing table data."
    )

    _bundle = DIST_DIR / "perspective.bundle.js"
    # The viewer needs the CSS text to register @property outside its shadow root.
    _bundle_css: t.ClassVar[list[Path]] = []
    _bundle_files = {
        "perspective.bundle.css": "text/css",
        "perspective-migrate.wasm": "application/wasm",
        "perspective-server.wasm": "application/wasm",
        "perspective-viewer.wasm": "application/wasm",
    }
    _esm = Path(__file__).with_name("perspective.js")
    _importmap = {
        "imports": {
            f"@perspective-dev/{pkg}": f"https://cdn.jsdelivr.net/npm/@perspective-dev/{pkg}@{PERSPECTIVE_VERSION}"
            for pkg in ("client", "server", "viewer", "viewer-datagrid", "viewer-charts")
        }
    }

    priority: t.ClassVar[float | bool | None] = None

    _data_params: t.ClassVar[list[str]] = ["object"]

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        "object": None,
        "selection": None,
        "_schema": "schema",
        "_source": "source",
    }

    # The source and schema are updated together by _sync_cds, never by Pane.
    _rerender_params: t.ClassVar[list[str]] = []

    _updates: t.ClassVar[bool] = True

    THEME_CONFIGURATION: t.ClassVar[dict[str, str]] = {"default": "pro", "dark": "pro-dark"}

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        if isinstance(object, dict) and all(isinstance(v, (list, np.ndarray)) for v in object.values()):
            return 0 if object else None
        elif "pandas" in sys.modules:
            import pandas as pd

            if isinstance(object, pd.DataFrame):
                return 0
        if is_dataframe(object):
            return 0
        return False

    def __init__(self, object=None, **params):
        click_handler = params.pop("on_click", None)
        self._on_click_callbacks: list[Callable[[PerspectiveClickEvent], None]] = []
        if "theme" not in params:
            params["theme"] = self.THEME_CONFIGURATION.get(config.theme, DEFAULT_THEME)
        super().__init__(object=object, **params)
        if click_handler:
            self.on_click(click_handler)

    @property
    def _synced_params(self) -> list[str]:
        ignored = {"name", "default_layout", "loading", "background", *self._rename}
        return [p for p in self.param if p not in ignored and not p.startswith("_")]

    def _get_data(self):
        if self.object is None:
            return {}, {}
        # ReactiveData needs the data before PaneBase validates it.
        if self.applies(self.object) is False:
            self._type_error(self.object)
        processed = self.object
        if isinstance(self.object, dict):
            ncols = len(self.object)
            df = data = self.object
        elif is_indexless(self.object):
            df = self.object
            data = self._indexless_data(df)
            ncols = len(data)
        else:
            # stream() and patch() address the original frame, and keeping a
            # reference makes pandas copy the shared columns before writing.
            processed = self.object.copy(deep=False)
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
            raise ValueError(
                "Integer columns must be unique when converted to strings."
            )
        return processed, {str(k): v for k, v in data.items()}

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
    def _get_schema(data: dict[str, t.Any] | None) -> dict[str, str]:
        schema: dict[str, str] = {}
        for col, array in (data or {}).items():
            if not isinstance(array, np.ndarray):
                array = np.asarray(array)
            kind = array.dtype.kind
            if kind == "M":
                schema[col] = "datetime"
            elif kind in "ui":
                schema[col] = "integer"
            elif kind == "b":
                schema[col] = "boolean"
            elif kind == "f":
                schema[col] = "float"
            elif kind in "sU":
                schema[col] = "string"
            else:
                if len(array):
                    value = array[0]
                    if isinstance(value, datetime_types) and type(value) is not dt.date:
                        schema[col] = "datetime"
                    elif isinstance(value, dt.date):
                        schema[col] = "date"
                    elif isinstance(value, str):
                        schema[col] = "string"
                    elif isinstance(value, (float, np.floating)):
                        schema[col] = "float"
                    elif isinstance(value, (int, np.integer)):
                        schema[col] = "integer"
                    else:
                        schema[col] = "string"
                else:
                    schema[col] = "string"
        return schema

    @updating
    def _sync_cds(self, *events: param.parameterized.Event) -> None:
        self._processed, self._data = self._get_data()
        schema = self._get_schema(self._data)
        schema_changed = schema != self._schema
        if schema_changed:
            with param.discard_events(self):
                self._schema = schema
        msg = {"data": self._data}
        named_events = {event.name: event for event in events}
        for ref, (m, _) in self._models.copy().items():
            doc = m.document
            # A schema change must reload the viewer with the new rows.
            with hold(doc) if schema_changed and doc is not None else nullcontext():
                self._apply_update(named_events, msg, m.source, ref)
                if schema_changed:
                    self._apply_update(named_events, {"schema": schema}, m, ref)

    def _apply_stream(self, ref, model, stream, rollover, data):
        # BokehJS leaves stale rows in numeric columns when the window shrinks.
        source = model.source
        if rollover is not None and len(next(iter(source.data.values()), ())) > rollover:
            # A held event must not serialize the result of a later stream.
            hint = ColumnDataChangedEvent(source.document, source, 'data', data=data)
            old = dict(source.data)
            dict.update(source.data, data)
            source.trigger('data', old, source.data, hint=hint)
            return
        super()._apply_stream(ref, model, stream, rollover, data)
        # Bokeh concatenates onto its own copy of each column, share ours instead
        dict.update(model.source.data, data)

    def _apply_patch(self, ref, model, patch):
        data = model.source.data
        # Bokeh patches in place, which must not write into the shared columns
        dict.update(data, {col: np.array(data[col]) for col in patch})
        super()._apply_patch(ref, model, patch)
        dict.update(data, self._data)

    def _update_model(
        self,
        events: dict[str, param.parameterized.Event],
        msg: dict[str, t.Any],
        root: Model,
        model: Model,
        doc: Document,
        comm: Comm | None,
    ) -> None:
        # SyncableData calls _apply_update directly on the ColumnDataSource and
        # its Selection model, which do not have ReactiveESM's data/children attrs.
        if not isinstance(model, self._bokeh_model):
            Reactive._update_model(self, events, msg, root, model, doc, comm)
            return
        super()._update_model(events, msg, root, model, doc, comm)

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        props = super()._get_properties(doc)
        schema = self._get_schema(self._data)
        with param.discard_events(self):
            self._schema = schema
        props["data"].source = ColumnDataSource(data=self._data)
        props["data"].source.selected.indices = self.selection
        props["data"].schema = schema
        props["_data_aliases"] = [
            "aggregates", "columns", "columns_config", "editable", "expressions",
            "filters", "group_by", "plugin", "plugin_config", "schema", "selectable",
            "settings", "sort", "source", "split_by", "theme", "title",
        ]
        sizing_mode = props.get("sizing_mode") or self.sizing_mode
        if props.get("height") is None and sizing_mode not in _STRETCH_HEIGHT:
            props["height"] = 300 if self.settings else 150
        return props

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        if "theme" in params and params["theme"] and "material" in params["theme"]:
            params["theme"] = params["theme"].replace("material", "pro")
        props = super()._process_param_change(params)
        for p in ("columns", "group_by", "split_by"):
            if props.get(p):
                props[p] = [None if col is None else str(col) for col in props[p]]
        if "settings" in params and self.height is None and self.sizing_mode not in _STRETCH_HEIGHT:
            props["height"] = 300 if params["settings"] else 150
        if props.get("sort"):
            props["sort"] = [[str(col), *args] for col, *args in props["sort"]]
        if props.get("filters"):
            props["filters"] = [[str(col), *args] for col, *args in props["filters"]]
        if props.get("aggregates"):
            props["aggregates"] = {str(col): agg for col, agg in props["aggregates"].items()}
        if isinstance(props.get("expressions"), list):
            props["expressions"] = {
                f"expression_{i}": exp for i, exp in enumerate(props["expressions"])
            }
        return props

    def _as_digit(self, col: t.Any) -> t.Any:
        if self._processed is None or col is None:
            return col
        columns = column_names(self._processed)
        if col in columns:
            return col
        elif isinstance(col, str) and col.isdigit() and int(col) in columns:
            return int(col)
        return col

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        params = super()._process_property_change(props)
        for prop in ("columns", "group_by", "split_by"):
            if prop not in params or params[prop] is None:
                continue
            params[prop] = [self._as_digit(col) for col in params[prop]]
        if params.get("sort"):
            params["sort"] = [[self._as_digit(col), *args] for col, *args in params["sort"]]
        if params.get("filters"):
            params["filters"] = [[self._as_digit(col), *args] for col, *args in params["filters"]]
        if params.get("aggregates"):
            params["aggregates"] = {self._as_digit(col): agg for col, agg in params["aggregates"].items()}
        return params

    def _process_event(self, event: Event) -> None:
        super()._process_event(event)
        if isinstance(event, DataEvent) and isinstance(event.data, dict) and event.data.get("type") == "click":
            click = PerspectiveClickEvent(
                event.model, event.data.get("config") or {}, event.data.get("column_names") or [],
                event.data.get("row") or {},
            )
            for cb in self._on_click_callbacks:
                state.execute(partial(cb, click), schedule=False)

    def on_click(self, callback: Callable[[PerspectiveClickEvent], None]) -> None:
        """
        Register a callback to be executed when any row is clicked.
        The callback is given a PerspectiveClickEvent declaring the
        config, column names, and row values of the row that was
        clicked.

        Parameters
        ----------
        callback: callable
            The callback to run on click events.
        """
        self._on_click_callbacks.append(callback)
