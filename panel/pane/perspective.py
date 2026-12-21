from __future__ import annotations

import datetime as dt
import sys
import typing as t

from enum import Enum
from functools import partial

import numpy as np
import param

from bokeh.document.events import ColumnDataChangedEvent
from bokeh.models import ColumnDataSource
from pyviz_comms import JupyterComm

from ..config import config
from ..io.resources import imported_stylesheet
from ..io.state import state
from ..reactive import ReactiveData
from ..util import datetime_types, lazy_load
from ..util.dataframe import (
    column_names, is_dataframe, is_indexless, to_column_data, to_narwhals,
)
from ..viewable import Viewable
from .base import ModelPane

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

    from ..models.perspective import PerspectiveClickEvent

    SortLiteral = t.Literal["asc", "desc"]

DEFAULT_THEME = "pro"

THEMES = [
    'blueprint', 'botanical', 'dracula', 'eggplant', 'gruvbox', 'gruvbox-dark',
    'ledger', 'material', 'material-dark', 'monokai', 'nord', 'phosphor', 'pro',
    'pro-dark', 'solarized', 'solarized-dark', 'vaporwave', 'velvet',
]

class Plugin(Enum):
    """The plugins (grids/charts) available in Perspective.  Pass these into
    the `plugin` arg in `PerspectiveWidget` or `PerspectiveViewer`.
    """

    HYPERGRID = "hypergrid"
    GRID = "datagrid"
    # The d3_ names predate the WebGL charts that replaced d3fc upstream and
    # are kept so existing code keeps working.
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

    >>> Perspective(df, plugin='datagrid', theme='pro-dark')
    """

    aggregates = param.Dict(default=None, nested_refs=True, doc="""
      How to aggregate. For example {"x": "distinct count"}""")

    columns: list[str | int] = param.List(default=None, item_type=(str, int), nested_refs=True, doc="""
      A list of source columns to show as columns. For example ["x", "y"]""")  # type: ignore[assignment, ty:invalid-assignment]

    columns_config = param.Dict(default=None, nested_refs=True, doc="""
      Column configuration allowing specification of formatters, coloring
      and a variety of other attributes for each column.""")

    editable = param.Boolean(default=True, allow_None=True, doc="""
      Whether the cells of the datagrid can be edited. Edits are applied
      to the data in the browser and are not synced back to Python.""")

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
      Whether rows of the datagrid can be selected, when it is not editable.""")

    sort: list[str | int | tuple[str, SortLiteral] | list[str]] | None = param.List(
        default=None, item_type=(str, int, tuple, list), doc="""
      How to sort. For example[["x","desc"]]""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin: t.Literal[
        'hypergrid', 'datagrid', 'd3_y_bar', 'd3_x_bar', 'd3_xy_line', 'd3_y_line',
        'd3_y_area', 'd3_y_scatter', 'd3_xy_scatter', 'd3_treemap', 'd3_sunburst',
        'd3_heatmap', 'd3_candlestick', 'd3_ohlc', 'box', 'density',
        'map_scatter', 'map_line', 'map_density',
    ] = param.Selector(default=Plugin.GRID.value, objects=Plugin.options(), doc="""
      The name of a plugin to display the data. For example hypergrid or d3_xy_scatter.""")  # type: ignore[assignment, ty:invalid-assignment]

    plugin_config = param.Dict(default={}, nested_refs=True, doc="""
      Configuration for the PerspectiveViewerPlugin.""")

    settings = param.Boolean(default=True, doc="""
      Whether to show the settings menu.""")

    theme: t.Literal[
        'blueprint', 'botanical', 'dracula', 'eggplant', 'gruvbox', 'gruvbox-dark',
        'ledger', 'material', 'material-dark', 'monokai', 'nord', 'phosphor', 'pro',
        'pro-dark', 'solarized', 'solarized-dark', 'vaporwave', 'velvet',
    ] = param.Selector(default=DEFAULT_THEME, objects=THEMES, doc="""
      The style of the PerspectiveViewer. For example pro-dark. If not
      provided it follows pn.config.theme, as specified in the
      Perspective.THEME_CONFIGURATION dictionary.""")  # type: ignore[assignment, ty:invalid-assignment]

    title = param.String(default=None, doc="""
      Title for the Perspective viewer.""")

    priority: t.ClassVar[float | bool | None] = None

    _bokeh_model: t.ClassVar[type[Model] | None] = None

    _data_params: t.ClassVar[list[str]] = ['object']

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'selection': None
    }

    _updates: t.ClassVar[bool] = True

    THEME_CONFIGURATION: t.ClassVar[dict[str, str]] = {"default": "pro", "dark": "pro-dark"}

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
        if 'theme' not in params:
            params['theme'] = self.THEME_CONFIGURATION.get(config.theme, DEFAULT_THEME)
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
            raise ValueError("Integer columns must be unique when "
                             "converted to strings.")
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

    def _filter_properties(self, properties):
        ignored = list(Viewable.param)
        return [p for p in properties if p not in ignored]

    def _get_properties(self, doc, source=None):
        props = super()._get_properties(doc)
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

    def _process_param_change(self, params):
        if 'stylesheets' in params:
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

    def _update_cds(self, *events) -> None:
        # The pane updates the source together with the schema. A second
        # replacement can leave duplicate rows in Perspective.
        self._processed, self._data = self._get_data()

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
