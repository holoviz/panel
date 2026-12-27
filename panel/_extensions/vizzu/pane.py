"""
Vizzu pane built on Panel's JSComponent and Vizzu ESM/WASM library.
"""
from __future__ import annotations

import sys
import typing as t

from pathlib import Path

import bokeh.core.properties as bp
import numpy as np
import param

from bokeh.models import ColumnDataSource

from panel.custom import _BundledJSComponent
from panel.io.resources import DIST_DIR
from panel.pane.base import Pane
from panel.reactive import Reactive, SyncableData, _repeat_slice_scalars
from panel.util import isdatetime, updating
from panel.util.dataframe import is_dataframe, is_indexless, to_column_data

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from bokeh.models.sources import Patches
    from pyviz_comms import Comm

VIZZU_VERSION = "0.17.1"

_STRETCH_WIDTH = ("stretch_width", "stretch_both", "scale_width", "scale_both")
_STRETCH_HEIGHT = ("stretch_height", "stretch_both", "scale_height", "scale_both")


def _column_type(values) -> str:
    try:
        array = np.asarray(values)
    except ValueError:  # Ragged lists cannot form a NumPy array.
        return "dimension"
    if array.ndim > 1:
        return "dimension"
    if array.dtype.kind == "M":
        return "datetime"
    if array.dtype.kind in "uif":
        return "measure"
    if array.dtype.kind != "O" or not len(array):
        return "dimension"

    value = array[0]
    if isinstance(value, (bool, list)):
        return "dimension"
    if isdatetime(value) or ("pandas" in sys.modules and isinstance(value, sys.modules["pandas"].Period)):
        return "datetime"
    if isinstance(value, (float, np.float64, np.int_, int)):
        return "measure"
    return "dimension"


class Vizzu(_BundledJSComponent, Pane, SyncableData):
    """
    The `Vizzu` pane provides an interactive animated charting component
    built on the Vizzu library.

    Reference: https://panel.holoviz.org/reference/panes/Vizzu.html

    :Example:

    >>> Vizzu(df, config={'x': 'Name', 'y': 'Weight', 'geometry': 'rectangle'})
    """

    animation = param.Dict(default={}, nested_refs=True, doc="""
        Vizzu animation options. A duration here overrides the duration parameter.""")

    click = param.Dict(default=None, doc="""
        Target and event details from the latest click, or None before the first click.""")

    column_types = param.Dict(default={}, nested_refs=True, doc="""
        Map column names to 'dimension' or 'measure' to override inferred types.""")

    config = param.Dict(default={}, nested_refs=True, doc="""
        Vizzu chart configuration, including channels, geometry and an optional preset.""")

    duration = param.Integer(default=500, doc="""
        Duration of transitions between chart states in milliseconds.""")

    style = param.Dict(default={}, nested_refs=True, doc="""
        Vizzu style settings for the chart, plot, axes and labels.""")

    tooltip = param.Boolean(default=False, doc="""
        Show tooltips when hovering over chart markers.""")

    _columns = param.List(default=[], doc="""
        Column names and types passed to Vizzu.""")

    # JSComponent requires a parameter for each linked data model property.
    _source = param.ClassSelector(class_=ColumnDataSource, precedence=-1, doc="""
        Per-view data source for streaming and patching chart data.""")

    _bundle = DIST_DIR / "vizzu.bundle.js"
    _bundle_files = {"cvizzu.wasm": "application/octet-stream"}
    _esm = Path(__file__).with_name("vizzu.js")

    _importmap = {
        "imports": {
            "vizzu": f"https://cdn.jsdelivr.net/npm/vizzu@{VIZZU_VERSION}/dist/vizzu.min.js",
        }
    }

    _data_params: t.ClassVar[list[str]] = ["object"]

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        "click": None,
        "column_types": None,
        "object": None,
        "selection": None,
    }

    _rerender_params: t.ClassVar[list[str]] = []

    _updates: t.ClassVar[bool] = True

    def __init__(self, object=None, **params):
        click_handler = params.pop("on_click", None)
        self._event_handlers: list[Callable[[dict[str, t.Any]], None]] = []
        super().__init__(object=object, **params)
        self._internal_callbacks.append(
            self.param.watch(self._update_columns, "column_types")
        )
        if click_handler:
            self.on_click(click_handler)

    @property
    def _synced_params(self) -> list[str]:
        # Pane excludes private parameters, but Vizzu needs _columns and _source.
        ignored = {"name", "default_layout", "loading", "background", *self._rename}
        return [p for p in self.param if p not in ignored]

    @property
    def _linkable_params(self) -> list[str]:
        return [p for p in super()._linkable_params if not p.startswith("_")]

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        if isinstance(object, dict) and all(isinstance(v, (list, np.ndarray)) for v in object.values()):
            return 0 if object else None
        if is_dataframe(object):
            return 0
        return False

    def _get_data(self):
        if self.object is None:
            return {}, {}
        if isinstance(self.object, dict):
            cols = data = dict(self.object)
        elif is_indexless(self.object):
            data = self.object
            cols = to_column_data(data)
        else:
            data = self.object
            cols = ColumnDataSource.from_df(self.object)
        return data, {str(k): v for k, v in cols.items()}

    def _get_columns(self) -> list[dict[str, str]]:
        if self._data is None:
            return []
        return [
            {"name": name, "type": self.column_types[name] if name in self.column_types else _column_type(values)}
            for name, values in self._data.items()
        ]

    def _update_columns(self, *events) -> None:
        self._columns = self._get_columns()

    @updating
    def _sync_cds(self, *events: param.parameterized.Event) -> None:
        self._processed, self._data = self._get_data()
        self._columns = self._get_columns()
        msg = {"data": self._data}
        named_events = {event.name: event for event in events}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update(named_events, msg, self._get_source(m), ref)

    @updating
    def _update_selected(
        self, *events: param.parameterized.Event, indices: list[int] | None = None
    ) -> None:
        indices = self.selection if indices is None else indices
        msg = {"indices": indices}
        named_events = {event.name: event for event in events}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update(named_events, msg, self._get_source(m).selected, ref)

    def _apply_stream(
        self, ref: str, model: Model, stream: dict[str, t.Any], rollover: int | None,
        data: dict[str, t.Any],
    ) -> None:
        self._changing[ref] = ["data"]
        try:
            self._get_source(model).stream(stream, rollover)
        finally:
            del self._changing[ref]

    def _get_source(self, model: Model) -> ColumnDataSource:
        assert isinstance(model, self._bokeh_model)
        data: t.Any = model.data  # The data model is generated from Vizzu's parameters.
        return data._source

    def _apply_patch(self, ref: str, model: Model, patch: Patches) -> None:
        source = self._get_source(model)
        patch = _repeat_slice_scalars(patch, source.data)
        self._changing[ref] = ["data"]
        try:
            source.patch(patch)
        finally:
            del self._changing[ref]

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
        props["data"]._source = ColumnDataSource(data=self._data)
        props["_data_aliases"] = ["animation", "config", "duration", "style", "tooltip"]
        sizing_mode = props.get("sizing_mode") or self.sizing_mode
        if props.get("width") is None and sizing_mode not in _STRETCH_WIDTH:
            props["width"] = 300
        if props.get("height") is None and sizing_mode not in _STRETCH_HEIGHT:
            props["height"] = 300
        return props

    def _handle_msg(self, data: t.Any) -> None:
        if isinstance(data, dict) and data.get("type") == "click":
            click_data = data.get("data")
            if not isinstance(click_data, dict):
                return
            self.click = click_data
            for handler in self._event_handlers:
                handler(click_data)

    def animate(
        self, anim: dict[str, t.Any], options: int | dict[str, t.Any] | None = None
    ) -> None:
        """
        Updates the chart with a new configuration, data or style.
        """
        if not any(key in anim for key in ("config", "data", "style")):
            anim = {"config": anim}
        updates: dict[str, t.Any] = {}
        for p, value in anim.items():
            if p == "data":
                if isinstance(self.object, dict) and isinstance(value, dict):
                    updates["object"] = dict(self.object, **value)
                else:
                    updates["object"] = value
                continue
            if p not in self.param:
                raise ValueError(
                    f"Could not update {p!r}. You must pass either a dictionary "
                    "containing config, data and/or style values OR a single "
                    "config dictionary. "
                )
            updates[p] = dict(getattr(self, p), **value)
        if isinstance(options, int):
            self.duration = options
        elif isinstance(options, dict):
            self.animation = options
        self.param.update(updates)

    def on_click(self, callback: Callable[[dict[str, t.Any]], None]) -> None:
        """
        Register a callback to be executed when any element in the
        chart is clicked on.

        Parameters
        ----------
        callback: callable
            The callback to run on click events.
        """
        self._event_handlers.append(callback)


# A Bokeh Instance keeps the source in the document so stream and patch events reach the browser.
Vizzu._data_model = type(
    f"{Vizzu._data_model.__name__}Source",
    (Vizzu._data_model,),
    {"_source": bp.Nullable(bp.Instance(ColumnDataSource))},
)
