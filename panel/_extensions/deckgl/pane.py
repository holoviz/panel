"""
DeckGL pane built on Panel's JSComponent, deck.gl 9, and MapLibre GL 5.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
import sys
import typing as t

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path

import numpy as np
import param

from bokeh.core.serialization import Serializer
from bokeh.embed.bundle import extension_dirs
from bokeh.models import ColumnDataSource

from panel.custom import _BundledJSComponent
from panel.io.document import hold, unlocked
from panel.io.notebook import push
from panel.io.resources import (
    DIST_DIR, get_resource_mode, notebook_extension_url,
)
from panel.io.state import set_curdoc, state
from panel.models.esm import DataEvent, ESMEvent
from panel.pane.base import Pane
from panel.util import classproperty
from panel.util.dataframe import is_dataframe, is_indexless, to_column_data

if t.TYPE_CHECKING:
    from bokeh.document import Document
    from bokeh.events import Event
    from bokeh.model import Model
    from bokeh.models.sources import DataDict

DECKGL_VERSION = "9.4.2"
MAPLIBRE_VERSION = "5.24.1"
LOADERS_VERSION = "4.5.5"
LUMA_VERSION = "9.4.3"

_STRETCH_WIDTH = ("stretch_width", "stretch_both", "scale_width", "scale_both")
_STRETCH_HEIGHT = ("stretch_height", "stretch_both", "scale_height", "scale_both")

_OSM_RASTER_STYLE: dict[str, t.Any] = {
    "version": 8,
    "sources": {
        "osm": {
            "type": "raster",
            "tiles": ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
            "tileSize": 256,
            "attribution": "&copy; OpenStreetMap Contributors",
            "maxzoom": 19,
        }
    },
    "layers": [
        {
            "id": "osm",
            "type": "raster",
            "source": "osm",
        }
    ],
}

_BLANK_STYLE: dict[str, t.Any] = {
    "version": 8,
    "sources": {},
    "layers": [],
}

BASEMAPS: dict[str, str | dict[str, t.Any]] = {
    "carto-positron": "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
    "carto-dark-matter": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    "carto-voyager": "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json",
    "carto-positron-nolabels": "https://basemaps.cartocdn.com/gl/positron-nolabels-gl-style/style.json",
    "carto-dark-matter-nolabels": "https://basemaps.cartocdn.com/gl/dark-matter-nolabels-gl-style/style.json",
    "carto-voyager-nolabels": "https://basemaps.cartocdn.com/gl/voyager-nolabels-gl-style/style.json",
    "openfreemap-liberty": "https://tiles.openfreemap.org/styles/liberty",
    "openfreemap-bright": "https://tiles.openfreemap.org/styles/bright",
    "openfreemap-positron": "https://tiles.openfreemap.org/styles/positron",
    "osm": _OSM_RASTER_STYLE,
    "blank": _BLANK_STYLE,
}


_LAYER_MODULES: dict[str, _LayerModule] = {}

_SOURCE_CACHE: dict[Path, tuple[float, str, str]] = {}


def _is_url(module: str) -> bool:
    return "://" in module or module.startswith(("//", "data:", "blob:"))


def _layer_module_path(module: str | os.PathLike) -> Path | None:
    if isinstance(module, os.PathLike):
        return Path(module).absolute()
    if not _is_url(module) and Path(module).is_file():
        return Path(module).absolute()
    return None


def _read_module_source(path: Path) -> tuple[str, str]:
    mtime = path.stat().st_mtime
    cached = _SOURCE_CACHE.get(path)
    if cached is None or cached[0] != mtime:
        source = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
        _SOURCE_CACHE[path] = cached = (mtime, source, digest)
    return cached[1], cached[2]


def _extension_resource_path(path: Path) -> tuple[str, Path] | None:
    """
    The `static/extensions/<name>/...` path of a file in a Bokeh extension
    dir, and the directory it was found in.
    """
    for ext, dist_dir in extension_dirs.items():
        root = Path(dist_dir).absolute()
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        return f"static/extensions/{ext}/{rel.as_posix()}", root
    return None


def _jupyter_serves_extension(ext_path: str, root: Path) -> bool:
    """
    Whether Panel's Jupyter server extension can serve files from `root`.

    `extension_dirs` registered in the kernel are invisible to the Jupyter
    server process, which only finds an extension by convention: the
    `dist` directory of an importable package named like the extension
    with dashes replaced by underscores (see Panel's `find_extension_dist`).
    """
    module = ext_path.split("/")[2].replace("-", "_")
    if not module.isidentifier():
        return False
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return False
    if spec is None or spec.origin in (None, "namespace") or not spec.submodule_search_locations:
        return False
    root = root.resolve()
    for search_location in spec.submodule_search_locations:
        location = Path(search_location).resolve()
        if (location / "dist").resolve() == root and not _implicit_cwd_package(location):
            return True
    return False


def _implicit_cwd_package(location: Path) -> bool:
    # The server skips packages it can only import through the implicit
    # '' sys.path entry, which usually points at the notebook root.
    cwd = Path.cwd().resolve()
    if location.parent != cwd:
        return False
    implicit = explicit = False
    for entry in sys.path:
        if entry in ("", "."):
            implicit = True
        elif Path(entry).resolve() == cwd:
            explicit = True
    return implicit and not explicit


def _layer_module_url(ext_path: str, root: Path, doc: Document | None) -> str | None:
    if doc is not None and doc.session_context and doc.session_context.server_context:
        return (f"{state.rel_path}/" if state.rel_path else "./") + ext_path
    if not _jupyter_serves_extension(ext_path, root):
        return None
    return notebook_extension_url(ext_path)


def _layer_module_spec(name: str, module: str | Path, doc: Document | None) -> dict[str, t.Any]:
    path = _layer_module_path(module)
    if path is None:
        return {"name": name, "url": os.fspath(module), "key": os.fspath(module)}
    url = None
    if get_resource_mode() != "inline" and (found := _extension_resource_path(path)):
        url = _layer_module_url(*found, doc)
    if url is not None:
        version = hashlib.sha256(str(path.stat().st_mtime).encode("utf-8")).hexdigest()[:16]
        url = f"{url}?v={version}"
        return {"name": name, "url": url, "key": url}
    source, digest = _read_module_source(path)
    return {"name": name, "source": source, "key": f"{name}:{digest}"}


def _collect_types(obj: t.Any, types: set[str]) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "@@type" and isinstance(value, str):
                types.add(value)
            elif key != "data":
                _collect_types(value, types)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_types(item, types)


def _to_wire_buffer(buffer: t.Any) -> bytes | np.ndarray:
    # Bokeh sends bytes and ndarrays as binary buffers but not memoryviews,
    # so other buffers become a zero-copy uint8 view.
    if isinstance(buffer, bytes):
        return buffer
    if isinstance(buffer, np.ndarray):
        array = np.ascontiguousarray(buffer)
    else:
        try:
            array = np.frombuffer(memoryview(buffer).cast("B"), dtype=np.uint8)
        except TypeError:
            raise TypeError(
                f"Layer message buffers must be bytes-like or NumPy arrays, got {type(buffer).__name__}."
            ) from None
    return array.reshape(-1).view(np.uint8)


def _from_wire_buffer(buffer: t.Any) -> memoryview:
    if isinstance(buffer, np.ndarray):
        return memoryview(np.ascontiguousarray(buffer).reshape(-1).view(np.uint8))
    return memoryview(buffer).cast("B")


def lower_camel_case_keys(attrs: dict[str, t.Any]) -> None:
    """Convert all snake_case keys in a dictionary to lowerCamelCase in place."""
    for snake_key in list(attrs.keys()):
        if "_" not in snake_key:
            continue
        camel_key = lower_first_letter(to_camel_case(snake_key))
        attrs[camel_key] = attrs.pop(snake_key)


def to_camel_case(snake_case: str) -> str:
    """Convert a snake_case string to CamelCase."""
    output_str = ""
    should_upper_case = False
    for c in snake_case:
        if c == "_":
            should_upper_case = True
            continue
        output_str = output_str + c.upper() if should_upper_case else output_str + c
        should_upper_case = False
    return output_str


def lower_first_letter(s: str) -> str:
    return s[:1].lower() + s[1:] if s else ""


def recurse_data(data: t.Any) -> t.Any:
    if hasattr(data, "to_json"):
        data = data.__dict__
    if isinstance(data, dict):
        data = dict(data)
        lower_camel_case_keys(data)
        data = {
            k: recurse_data(v) if k != "data" else v
            for k, v in data.items()
        }
    elif isinstance(data, list):
        data = [recurse_data(d) for d in data]
    return data


def _resolve_map_style(style: str | dict[str, t.Any] | None) -> str | dict[str, t.Any] | None:
    if isinstance(style, str) and style in BASEMAPS:
        resolved = BASEMAPS[style]
        return copy.deepcopy(resolved) if isinstance(resolved, dict) else resolved
    if isinstance(style, dict):
        return copy.deepcopy(style)
    return style


def _sanitize_json_value(value: t.Any) -> t.Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        fval = float(value)
        return None if (math.isnan(fval) or math.isinf(fval)) else fval
    if isinstance(value, np.ndarray):
        return [_sanitize_json_value(v) for v in value.tolist()]
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(v) for v in value]
    return str(value)


def _is_geo_interface(obj: t.Any) -> bool:
    return not isinstance(obj, (dict, list, tuple, str, bytes)) and hasattr(obj, "__geo_interface__")


def _geo_to_geojson(obj: t.Any) -> dict[str, t.Any]:
    return t.cast("dict[str, t.Any]", _sanitize_json_value(obj.__geo_interface__))


def _is_binary_data(obj: t.Any) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("attributes"), dict)


def _process_binary_data(data: dict[str, t.Any]) -> tuple[dict[str, np.ndarray], dict[str, t.Any]]:
    raw_length = data.get("length")
    length: int | None = int(raw_length) if raw_length is not None else None
    columns: dict[str, np.ndarray] = {}
    attr_meta: dict[str, dict[str, t.Any]] = {}

    for attr_name, spec in data["attributes"].items():
        if isinstance(spec, dict):
            arr = np.ascontiguousarray(spec["value"])
            size = spec.get("size")
            extra = {k: v for k, v in spec.items() if k not in ("value", "size")}
        else:
            arr = np.ascontiguousarray(spec)
            size = None
            extra = {}

        if arr.ndim == 2:
            if size is None:
                size = int(arr.shape[1])
            if length is None:
                length = int(arr.shape[0])
        elif arr.ndim == 1:
            if size is None:
                size = 1
            if length is None:
                length = int(arr.shape[0] // int(size))
            if int(size) > 1 and arr.size == length * int(size):
                arr = arr.reshape(length, int(size))
        else:
            raise ValueError(
                f"Binary attribute {attr_name!r} must be a 1D or 2D array, got {arr.ndim}D."
            )

        columns[str(attr_name)] = arr
        attr_meta[str(attr_name)] = {"size": int(size), "dtype": arr.dtype.name, **extra}

    return columns, {
        "__panel_deckgl_binary__": True,
        "length": int(length or 0),
        "attributes": attr_meta,
    }


def _process_image(image: np.ndarray) -> np.ndarray:
    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] not in (3, 4):
        raise ValueError(
            "BitmapLayer image must be a uint8 array of shape (height, width, 3) or "
            f"(height, width, 4), got {image.dtype} array of shape {image.shape}."
        )
    # WebGL2 textures need an alpha channel, and copying lets the next update
    # detect arrays that were modified in place.
    rgba = np.full((*image.shape[:2], 4), 255, dtype=np.uint8)
    rgba[..., :image.shape[2]] = image
    return rgba


def _normalize_bounds(
    bounds: Sequence[Sequence[float]] | Sequence[float],
) -> list[list[float]]:
    if len(bounds) == 4 and all(isinstance(v, (int, float, np.number)) for v in bounds):
        b = [float(t.cast("float", v)) for v in bounds]
        return [[b[0], b[1]], [b[2], b[3]]]
    if len(bounds) == 2:
        sw = t.cast("Sequence[float]", bounds[0])
        ne = t.cast("Sequence[float]", bounds[1])
        if len(sw) == 2 and len(ne) == 2:
            return [[float(sw[0]), float(sw[1])], [float(ne[0]), float(ne[1])]]
    raise ValueError(
        "bounds must be [[min_lng, min_lat], [max_lng, max_lat]] or [min_lng, min_lat, max_lng, max_lat]."
    )


class DeckGLPickEvent:
    """Base event emitted for DeckGL pointer interactions."""

    event_name: str = "deckgl-pick"

    def __init__(
        self,
        coordinate: list[float] | None = None,
        index: int = -1,
        layer: str | None = None,
        x: float | None = None,
        y: float | None = None,
        object: t.Any = None,
    ) -> None:
        self.coordinate = coordinate
        self.lng_lat = coordinate
        self.index = index
        self.layer = layer
        self.x = x
        self.y = y
        self.object = object

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(coordinate={self.coordinate!r}, index={self.index!r}, "
            f"layer={self.layer!r}, x={self.x!r}, y={self.y!r}, object={self.object!r})"
        )


class DeckGLClickEvent(DeckGLPickEvent):
    """Event emitted when the user clicks on a DeckGL plot."""

    event_name = "deckgl-click"


class DeckGLHoverEvent(DeckGLPickEvent):
    """Event emitted when the user hovers over a DeckGL plot."""

    event_name = "deckgl-hover"


class DeckGLLayerMessage:
    """
    A message sent by a layer in the browser to Python over its layer channel.

    Attributes
    ----------
    layer: str
        The id of the layer that sent the message.
    msg: Any
        The JSON payload of the message.
    buffers: list[memoryview]
        The binary buffers sent alongside the message.
    """

    def __init__(
        self,
        pane: DeckGL,
        layer: str,
        msg: t.Any = None,
        buffers: Sequence[memoryview] = (),
        model: Model | None = None,
    ) -> None:
        self.layer = layer
        self.msg = msg
        self.buffers = list(buffers)
        self._pane = pane
        self._model = model

    def reply(self, msg: t.Any = None, buffers: Sequence[t.Any] | None = None) -> None:
        """
        Send a message back to the layer in the view the message came from.

        May be called after the handler returned, e.g. from an async task
        or a thread.
        """
        self._pane._send_layer_payload(self.layer, msg, buffers, model=self._model)

    def __repr__(self) -> str:
        sizes = [b.nbytes for b in self.buffers]
        return f"{type(self).__name__}(layer={self.layer!r}, msg={self.msg!r}, buffers={sizes!r})"


class _LayerModule(t.NamedTuple):
    name: str
    module: str | Path
    layers: frozenset[str] | None


class DeckGL(_BundledJSComponent, Pane):
    """
    The `DeckGL` pane renders Deck.gl JSON specifications as well as
    PyDeck plots inside Panel.

    Reference: https://panel.holoviz.org/reference/panes/DeckGL.html

    :Example:

    >>> DeckGL(some_deckgl_dict_or_pydeck_object, height=600)
    """

    click_state = param.Dict(default={}, doc="""
        Last click: coordinate, lngLat, index and, for a picked layer, its id in layer.""")

    configuration = param.String(default="", doc="""
        JSON or JavaScript expression configuring the deck.gl JSONConverter.""")

    hover_state = param.Dict(default={}, doc="""
        Last hover: coordinate, lngLat, index and, for a picked layer, its id in layer.""")

    interleaved = param.Boolean(default=False, doc="""
        Render deck.gl layers inside the MapLibre GL WebGL context using
        MapboxOverlay so layers can interleave with basemap layers via `beforeId`.""")

    layer_modules = param.Dict(default={}, doc="""
        Extra layer modules for this pane, mapping a module name to a URL
        or a local file path. They are loaded in addition to the modules
        registered with `DeckGL.register_layer_module` and override
        registered modules of the same name.""")

    map_style = param.ClassSelector(default=None, class_=(str, dict), doc="""
        Basemap style preset name (see `BASEMAPS`), MapLibre/Mapbox style URL,
        or inline MapLibre style JSON dict. Overrides `mapStyle` in `object`.""")

    mapbox_api_key = param.String(default=None, doc="""
        Access token for mapbox:// styles. None uses the PyDeck object's
        Mapbox key, if available. An empty string disables that fallback.""")

    throttle = param.Dict(default={"view": 200, "hover": 200}, doc="""
        Throttling timeout (in milliseconds) for view state and hover
        events sent from the frontend.""")

    tooltips = param.ClassSelector(default=True, class_=(bool, dict), doc="""
        Use the PyDeck or default tooltip (True), disable it (False), or supply
        a text or HTML template, optionally keyed by layer id or index.""")

    view_state = param.Dict(default={}, doc="""
        The current view state of the DeckGL plot. Assigning a dict with
        `longitude`, `latitude`, and optionally `zoom`, `pitch`, `bearing`
        moves the camera.""")

    _spec = param.Dict(default={}, doc="Top-level Deck.gl JSON specification.")

    _layers = param.List(default=[], doc="Normalized Deck.gl layer specifications.")

    _initial_view_state = param.Dict(default={}, doc="Initial camera view state.")

    _data_sources = param.List(default=[], item_type=ColumnDataSource, doc="ColumnDataSources for layer data.")

    _layer_modules = param.List(default=[], doc="Layer modules the frontend loads.")

    _bundle = DIST_DIR / "deckgl.bundle.js"
    # Both libraries reject a second copy, e.g. from panel-deckgl on the same page.
    _bundle_globals = ("deck", "luma")
    _esm = Path(__file__).with_name("deckgl.js")
    _esm_css = "maplibre-gl/dist/maplibre-gl.css"
    _esm_shared = {"tooltips": Path(__file__).with_name("tooltips.js")}

    _importmap = {
        "imports": {
            "@deck.gl/core": f"https://cdn.jsdelivr.net/npm/@deck.gl/core@{DECKGL_VERSION}",
            "@deck.gl/layers": f"https://cdn.jsdelivr.net/npm/@deck.gl/layers@{DECKGL_VERSION}",
            "@deck.gl/aggregation-layers": f"https://cdn.jsdelivr.net/npm/@deck.gl/aggregation-layers@{DECKGL_VERSION}",
            "@deck.gl/geo-layers": f"https://cdn.jsdelivr.net/npm/@deck.gl/geo-layers@{DECKGL_VERSION}",
            "@deck.gl/mesh-layers": f"https://cdn.jsdelivr.net/npm/@deck.gl/mesh-layers@{DECKGL_VERSION}",
            "@deck.gl/extensions": f"https://cdn.jsdelivr.net/npm/@deck.gl/extensions@{DECKGL_VERSION}",
            "@deck.gl/json": f"https://cdn.jsdelivr.net/npm/@deck.gl/json@{DECKGL_VERSION}",
            "@deck.gl/mapbox": f"https://cdn.jsdelivr.net/npm/@deck.gl/mapbox@{DECKGL_VERSION}",
            "@deck.gl/carto": f"https://cdn.jsdelivr.net/npm/@deck.gl/carto@{DECKGL_VERSION}",
            "@loaders.gl/core": f"https://cdn.jsdelivr.net/npm/@loaders.gl/core@{LOADERS_VERSION}",
            "@loaders.gl/csv": f"https://cdn.jsdelivr.net/npm/@loaders.gl/csv@{LOADERS_VERSION}",
            "@loaders.gl/json": f"https://cdn.jsdelivr.net/npm/@loaders.gl/json@{LOADERS_VERSION}",
            "@loaders.gl/3d-tiles": f"https://cdn.jsdelivr.net/npm/@loaders.gl/3d-tiles@{LOADERS_VERSION}",
            "@luma.gl/core": f"https://cdn.jsdelivr.net/npm/@luma.gl/core@{LUMA_VERSION}",
            "@luma.gl/engine": f"https://cdn.jsdelivr.net/npm/@luma.gl/engine@{LUMA_VERSION}",
            "maplibre-gl": f"https://cdn.jsdelivr.net/npm/maplibre-gl@{MAPLIBRE_VERSION}",
        }
    }

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        "object": None,
        "map_style": None,
        "layer_modules": None,
        "_layers": "layers",
        "_initial_view_state": "initialViewState",
        "_data_sources": "data_sources",
        "_spec": "spec",
    }

    _rerender_params: t.ClassVar[list[str]] = ["object", "map_style", "layer_modules"]

    _pydeck_encoders_are_added: t.ClassVar[bool] = False

    _updates: t.ClassVar[bool] = True

    priority: t.ClassVar[float | bool | None] = None

    def __init__(self, object=None, **params: t.Any) -> None:
        click_handler = params.pop("on_click", None)
        hover_handler = params.pop("on_hover", None)
        self._on_click_callbacks: list[Callable[[DeckGLClickEvent], None]] = []
        self._on_hover_callbacks: list[Callable[[DeckGLHoverEvent], None]] = []
        self._layer_msg_callbacks: dict[str, list[Callable[[DeckGLLayerMessage], t.Any]]] = defaultdict(list)
        super().__init__(object=object, **params)
        if click_handler is not None:
            self.on_click(click_handler)
        if hover_handler is not None:
            self.on_hover(hover_handler)

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        # Deck-derived model values must not become overrides on the pane.
        return ("click_state", "hover_state", "view_state")

    @classmethod
    def register_layer_module(
        cls,
        name: str,
        module: str | os.PathLike,
        layers: Sequence[str] | None = None,
    ) -> None:
        """
        Register an ES module that provides extra deck.gl layer classes.

        The module's default export is either a JSONConverter configuration
        (`{"classes": {...}, "functions": {...}, ...}` or just a mapping of
        class names to classes) or a function returning one. The function
        is called with the bundle's own deck.gl, luma.gl and loaders.gl
        modules keyed by package name, e.g. `imports["@deck.gl/core"]`, and
        may return a Promise.

        Parameters
        ----------
        name: str
            Unique name of the module; registering a name again replaces it.
        module: str or os.PathLike
            A URL, or the path of a local file. Files inside a registered
            Bokeh extension directory are served from it in `panel serve`
            and Jupyter, all other files are inlined into the page.
        layers: list[str] or None
            The `@@type` names the module provides. If given, the module is
            only loaded by panes whose specification uses one of them,
            otherwise every pane loads it.
        """
        path = _layer_module_path(module)
        if isinstance(module, os.PathLike) and (path is None or not path.is_file()):
            raise FileNotFoundError(f"Layer module {os.fspath(module)!r} does not exist.")
        if isinstance(layers, str):
            layers = [layers]
        _LAYER_MODULES[name] = _LayerModule(
            name, path if path is not None else os.fspath(module), None if layers is None else frozenset(layers)
        )

    @classmethod
    def unregister_layer_module(cls, name: str) -> None:
        """Remove a layer module registered with `register_layer_module`."""
        _LAYER_MODULES.pop(name, None)

    @classproperty
    def layer_module_registry(cls) -> dict[str, str | Path]:
        """The registered layer modules, mapping name to URL or path."""
        return {name: entry.module for name, entry in _LAYER_MODULES.items()}

    def _resolve_layer_modules(
        self, spec: dict[str, t.Any], layers: list[t.Any], doc: Document | None
    ) -> list[dict[str, t.Any]]:
        types: set[str] = set()
        _collect_types(spec, types)
        _collect_types(layers, types)
        modules: dict[str, str | Path] = {}
        for name, entry in _LAYER_MODULES.items():
            if entry.layers is None or entry.layers & types:
                modules[name] = entry.module
        for name, module in self.layer_modules.items():
            path = _layer_module_path(module)
            modules[name] = path if path is not None else module
        return [_layer_module_spec(name, module, doc) for name, module in modules.items()]

    @property
    def _synced_params(self) -> list[str]:
        ignored = ["name", "default_layout", "loading", "background", "object", "map_style", "layer_modules"]
        return [p for p in self.param if p not in ignored]

    @property
    def _linkable_params(self) -> list[str]:
        return [
            p
            for p in self._synced_params
            if not p.startswith("_") and self._property_mapping.get(p, False) is not None
        ]

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        if cls.is_pydeck(object):
            # Prefer the built-in pane over panel-deckgl 0.1.0 when both are loaded.
            return 0.81
        elif isinstance(object, (dict, str)):
            return 0
        return False

    @classmethod
    def is_pydeck(cls, obj: t.Any) -> bool:
        if "pydeck" in sys.modules:
            import pydeck

            return isinstance(obj, pydeck.bindings.deck.Deck)
        return False

    @classmethod
    def _process_data(cls, data: list[dict[str, t.Any]]) -> dict[str, np.ndarray]:
        columns: dict[str, list[t.Any]] = defaultdict(list)
        for d in data:
            for col, val in d.items():
                columns[col].append(val)
        return {col: cls._to_array(vals) for col, vals in columns.items()}

    @classmethod
    def _to_array(cls, vals: list[t.Any]) -> np.ndarray:
        # ColumnDataSource.stream flattens multidimensional numeric arrays.
        if any(isinstance(v, (list, tuple, np.ndarray)) for v in vals):
            array = np.empty(len(vals), dtype=object)
            for i, v in enumerate(vals):
                array[i] = v
            return array
        return np.asarray(vals)

    @classmethod
    def _to_lists(cls, value):
        # deck.gl needs nested lists of points, but BokehJS turns a nested
        # array into a single flat typed array.
        if isinstance(value, np.ndarray):
            if value.dtype != object:
                return value.tolist()
            value = value.tolist()
        if isinstance(value, dict):
            return {k: cls._to_lists(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)) and any(isinstance(v, (dict, list, tuple, np.ndarray)) for v in value):
            return [cls._to_lists(v) for v in value]
        return value

    @classmethod
    def _normalize_columns(cls, columns: dict[str, np.ndarray]) -> None:
        for col, values in columns.items():
            if values.dtype == object:
                rows = np.empty(len(values), dtype=object)
                rows[:] = [cls._to_lists(v) for v in values]
                columns[col] = rows

    @staticmethod
    def _columns_equal(left: t.Any, right: t.Any) -> bool:
        try:
            return bool(np.array_equal(left, right))
        except ValueError:
            if len(left) != len(right):
                return False
            return all(bool(np.array_equal(a, b)) for a, b in zip(left, right))

    @classmethod
    def _dataframe_to_column_data(cls, df: t.Any) -> dict[str, np.ndarray]:
        if is_indexless(df):
            raw = to_column_data(df)
            return {
                str(col): cls._to_array(arr.tolist()) if arr.dtype == object else arr
                for col, arr in raw.items()
            }
        return t.cast("dict[str, np.ndarray]", ColumnDataSource.from_df(df))

    @classmethod
    def _update_sources(cls, json_data: dict[str, t.Any], sources: list[ColumnDataSource]) -> None:
        layers = json_data.get("layers", [])

        source_columns: dict[tuple[str, ...], list[tuple[int, ColumnDataSource]]] = defaultdict(list)
        for i, source in enumerate(sources):
            key = tuple(sorted(str(k) for k in source.data.keys()))
            source_columns[key].append((i, source))

        unprocessed: list[tuple[dict[str, t.Any], str, dict[str, np.ndarray], dict[str, t.Any] | None]] = []
        unused = list(sources)
        for layer in layers:
            data = layer.get("data")
            prop = "data"
            binary_meta: dict[str, t.Any] | None = None
            if layer.get("@@type") == "BitmapLayer" and isinstance(layer.get("image"), np.ndarray):
                prop = "image"
                columns = {"image": _process_image(layer["image"])}
                binary_meta = {"__panel_deckgl_image__": True}
            elif _is_geo_interface(data):
                layer["data"] = _geo_to_geojson(data)
                continue
            elif _is_binary_data(data):
                columns, binary_meta = _process_binary_data(data)
            elif is_dataframe(data):
                columns = cls._dataframe_to_column_data(data)
            elif isinstance(data, list) and data and isinstance(data[0], dict):
                columns = cls._process_data(data)
            else:
                continue

            cls._normalize_columns(columns)

            key = tuple(sorted(str(k) for k in columns.keys()))
            existing = source_columns.get(key)
            if existing:
                index, cds = existing.pop(0)
                if binary_meta is not None:
                    binary_meta["source"] = index
                    layer[prop] = binary_meta
                else:
                    layer[prop] = index
                updates = {}
                for col, values in columns.items():
                    if not cls._columns_equal(columns[col], cds.data[col]):
                        updates[col] = values
                if updates:
                    cds.data.update(updates)
                unused.remove(cds)
            else:
                unprocessed.append((layer, prop, columns, binary_meta))

        for layer, prop, columns, binary_meta in unprocessed:
            source_data = t.cast("DataDict", columns)
            if unused:
                cds = unused.pop()
                cds.data = source_data
            else:
                cds = ColumnDataSource(source_data)
                sources.append(cds)
            idx = sources.index(cds)
            if binary_meta is not None:
                binary_meta["source"] = idx
                layer[prop] = binary_meta
            else:
                layer[prop] = idx

    @classmethod
    def _add_pydeck_encoders(cls) -> None:
        if cls._pydeck_encoders_are_added or "pydeck" not in sys.modules:
            return

        from pydeck.types import Function, String

        def pydeck_string_encoder(obj, serializer):
            return obj.value

        def pydeck_function_encoder(obj, serializer):
            return obj.serialize()

        Serializer._encoders[String] = pydeck_string_encoder
        Serializer._encoders[Function] = pydeck_function_encoder
        cls._pydeck_encoders_are_added = True

    @staticmethod
    def _apply_pydeck_defaults(obj: t.Any, props: dict[str, t.Any]) -> None:
        widget = getattr(obj, "deck_widget", None)
        if props.get("tooltips") is True:
            props["tooltips"] = widget.tooltip if widget is not None else getattr(obj, "_tooltip", True)
        if props.get("configuration") == "":
            if widget is not None:
                props["configuration"] = widget.configuration or ""
            else:
                import pydeck as pdk

                props["configuration"] = pdk.settings.configuration or ""
        if "mapbox_api_key" in props and props["mapbox_api_key"] is None:
            props["mapbox_api_key"] = getattr(obj, "mapbox_key", None) or ""

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        if self.object is not None and not isinstance(self.object, (str, dict)):
            self._apply_pydeck_defaults(self.object, props)
        elif "mapbox_api_key" in props:
            props["mapbox_api_key"] = props["mapbox_api_key"] or ""
        return props

    def _transform_deck_object(self, obj: t.Any):
        data = dict(obj.__dict__)
        data.pop("deck_widget", None)
        data.pop("mapbox_key", None)
        settings = {
            "tooltips": self.tooltips,
            "configuration": self.configuration,
            "mapbox_api_key": self.mapbox_api_key,
        }
        self._apply_pydeck_defaults(obj, settings)

        data = {k: v for k, v in recurse_data(data).items() if v is not None}

        if "initialViewState" in data:
            data["initialViewState"] = {
                k: v for k, v in data["initialViewState"].items() if v is not None
            }

        self._add_pydeck_encoders()

        return data, settings["tooltips"], settings["configuration"], settings["mapbox_api_key"]

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        if obj is None:
            data: dict[str, t.Any] = {}
            mapbox_api_key = self.mapbox_api_key
            tooltip = self.tooltips
            configuration = self.configuration
        elif isinstance(obj, (str, dict)):
            if isinstance(obj, str):
                data = json.loads(obj)
            else:
                data = dict(obj)
                data["layers"] = [dict(layer) for layer in data.get("layers", [])]
                if "views" in data:
                    data["views"] = [dict(view) for view in data["views"]]
            mapbox_api_key = self.mapbox_api_key
            tooltip = self.tooltips
            configuration = self.configuration
        else:
            data, tooltip, configuration, mapbox_api_key = self._transform_deck_object(obj)

        for view in data.get("views", []):
            if view.get("width", False) is None:
                view.pop("width")
            if view.get("height", False) is None:
                view.pop("height")

        if self.map_style is not None:
            data["mapStyle"] = _resolve_map_style(self.map_style)
        elif "mapStyle" in data:
            data["mapStyle"] = _resolve_map_style(data["mapStyle"])

        return {
            "data": data,
            "tooltip": tooltip,
            "configuration": configuration,
            "mapbox_api_key": mapbox_api_key or "",
        }

    def _deck_properties(self, doc: Document | None, sources: list[ColumnDataSource]) -> dict[str, t.Any]:
        transformed = self._transform_object(self.object)
        spec = transformed.pop("data")
        self._update_sources(spec, sources)
        layers = spec.pop("layers", [])
        initial_view_state = spec.pop("initialViewState", {})

        return {
            "spec": spec,
            "layers": layers,
            "initialViewState": initial_view_state,
            "data_sources": sources,
            "_layer_modules": self._resolve_layer_modules(spec, layers, doc),
            "tooltips": transformed["tooltip"],
            "configuration": transformed["configuration"],
            "mapbox_api_key": transformed["mapbox_api_key"],
        }

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        props = super()._get_properties(doc)
        props["data"].update(**self._deck_properties(doc, []))
        props["_data_aliases"] = [
            "layers", "initialViewState", "data_sources", "configuration", "mapbox_api_key", "throttle",
            "click_state", "hover_state", "view_state", ("tooltip", "tooltips"),
            ("clickState", "click_state"), ("hoverState", "hover_state"), ("viewState", "view_state"),
        ]

        sizing_mode = props.get("sizing_mode") or self.sizing_mode
        if props.get("width") is None and sizing_mode not in _STRETCH_WIDTH:
            props["width"] = 600
        if props.get("height") is None and sizing_mode not in _STRETCH_HEIGHT:
            props["height"] = 400
        return props

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        if model is None:
            return
        doc = model.document
        data_model = model.data  # type: ignore[attr-defined]
        with hold(doc):
            updates = self._deck_properties(doc, list(data_model.data_sources))
            data_model.update(**updates)

    def _process_event(self, event: Event) -> None:
        data = getattr(event, "data", None)
        if isinstance(event, DataEvent) and isinstance(data, dict) and data.get("type") == "layer_msg":
            self._handle_layer_msg(data, getattr(event, "model", None))
            return
        super()._process_event(event)

    def _handle_layer_msg(self, data: dict[str, t.Any], model: Model | None) -> None:
        layer = data.get("layer")
        callbacks = self._layer_msg_callbacks.get(layer) if isinstance(layer, str) else None
        if not callbacks:
            return
        message = DeckGLLayerMessage(
            self,
            t.cast("str", layer),
            data.get("msg"),
            [_from_wire_buffer(b) for b in data.get("buffers") or []],
            model=model,
        )
        for callback in list(callbacks):
            state.execute(partial(callback, message), schedule=False)

    def _send_layer_payload(
        self,
        layer: str,
        msg: t.Any = None,
        buffers: Sequence[t.Any] | None = None,
        model: Model | None = None,
    ) -> None:
        payload = {
            "type": "layer_msg",
            "layer": layer,
            "msg": msg,
            "buffers": [_to_wire_buffer(b) for b in buffers or []],
        }
        fake_roots = getattr(state, "_fake_roots", ())
        for ref, (target, _) in self._models.copy().items():
            if ref not in state._views or ref in fake_roots or (model is not None and target is not model):
                continue
            event = ESMEvent(model=target, data=payload)
            _, root, doc, comm = state._views[ref]
            if comm or state._unblocked(doc) or not doc.session_context:
                with unlocked():
                    doc.callbacks.send_event(event)
                if comm and "embedded" not in root.tags:
                    push(doc, comm)
            else:
                doc.add_next_tick_callback(partial(doc.callbacks.send_event, event))

    def on_layer_msg(self, layer: str, callback: Callable[[DeckGLLayerMessage], t.Any]) -> None:
        """
        Register a callback for messages a layer sends with
        `context.userData.panelChannel(layerId).send(msg, buffers)`.

        The callback receives a `DeckGLLayerMessage` with the `layer` id,
        the JSON `msg` and a list of `buffers` (memoryviews), and may be
        async. Use `message.reply(msg, buffers)` to answer the view that
        sent the message, at any time.
        """
        self._layer_msg_callbacks[layer].append(callback)

    def remove_layer_msg_callback(
        self, layer: str, callback: Callable[[DeckGLLayerMessage], t.Any] | None = None
    ) -> None:
        """
        Remove a callback registered with `on_layer_msg`, or all callbacks
        for the layer if no callback is given.
        """
        if callback is None:
            self._layer_msg_callbacks.pop(layer, None)
        elif callback in self._layer_msg_callbacks.get(layer, []):
            self._layer_msg_callbacks[layer].remove(callback)

    def send_layer_msg(self, layer: str, msg: t.Any = None, buffers: Sequence[t.Any] | None = None) -> None:
        """
        Send a message to the layer with the given id in every view of
        this pane.

        Parameters
        ----------
        layer: str
            The layer id.
        msg: Any
            A JSON serializable payload.
        buffers: list of bytes-like objects or NumPy arrays
            Binary payloads, delivered to the layer as ArrayBuffers
            without any text encoding.
        """
        self._send_layer_payload(layer, msg, buffers)

    def _handle_msg(self, data: t.Any) -> None:
        if not isinstance(data, dict):
            return
        msg_type = data.get("type")
        event_type: type[DeckGLClickEvent] | type[DeckGLHoverEvent]
        callbacks: list[Callable[[t.Any], None]]
        if msg_type == "click":
            event_type, callbacks = DeckGLClickEvent, list(self._on_click_callbacks)
        elif msg_type == "hover":
            event_type, callbacks = DeckGLHoverEvent, list(self._on_hover_callbacks)
        else:
            return
        event = event_type(
            coordinate=data.get("coordinate"),
            index=data.get("index", -1),
            layer=data.get("layer"),
            x=data.get("x"),
            y=data.get("y"),
            object=data.get("object"),
        )
        for callback in callbacks:
            state.execute(partial(callback, event), schedule=False)

    def on_click(self, callback: Callable[[DeckGLClickEvent], None]) -> None:
        """
        Register a callback invoked when the user clicks on the map.

        The callback receives a `DeckGLClickEvent` with `coordinate`, `lng_lat`,
        `index`, `layer`, `x`, `y`, and `object`.
        """
        self._on_click_callbacks.append(callback)

    def on_hover(self, callback: Callable[[DeckGLHoverEvent], None]) -> None:
        """
        Register a callback invoked when the user hovers over the map.

        The callback receives a `DeckGLHoverEvent` with `coordinate`, `lng_lat`,
        `index`, `layer`, `x`, `y`, and `object`.
        """
        self._on_hover_callbacks.append(callback)

    def fly_to(
        self,
        longitude: float,
        latitude: float,
        zoom: float | None = None,
        pitch: float | None = None,
        bearing: float | None = None,
        duration: int = 1000,
        **kwargs: t.Any,
    ) -> None:
        """
        Smoothly animate the camera to a target longitude, latitude, and optional
        zoom, pitch, and bearing.
        """
        target: dict[str, t.Any] = {
            "longitude": float(longitude),
            "latitude": float(latitude),
            **kwargs,
        }
        if zoom is not None:
            target["zoom"] = float(zoom)
        if pitch is not None:
            target["pitch"] = float(pitch)
        if bearing is not None:
            target["bearing"] = float(bearing)
        self._send_msg({"type": "fly_to", "view_state": target, "duration": int(duration)})

    def fit_bounds(
        self,
        bounds: Sequence[Sequence[float]] | Sequence[float],
        padding: int | dict[str, int] = 40,
        max_zoom: float | None = None,
        duration: int = 0,
    ) -> None:
        """
        Fit the camera to geographic bounds given as
        `[[min_lng, min_lat], [max_lng, max_lat]]` or `[min_lng, min_lat, max_lng, max_lat]`.
        """
        normalized = _normalize_bounds(bounds)
        self._send_msg(
            {
                "type": "fit_bounds",
                "bounds": normalized,
                "padding": padding,
                "max_zoom": float(max_zoom) if max_zoom is not None else None,
                "duration": int(duration),
            }
        )

    @staticmethod
    def _resolve_layer_source(model: Model, layer: int | str) -> ColumnDataSource:
        data_model = model.data  # type: ignore[attr-defined]
        layers = data_model.layers
        sources = data_model.data_sources
        if isinstance(layer, str):
            target = next((item for item in layers if item.get("id") == layer), None)
            if target is None:
                raise KeyError(f"No DeckGL layer found with id {layer!r}.")
        else:
            target = layers[layer]
        data_ref = target.get("data")
        if isinstance(data_ref, int):
            return sources[data_ref]
        if isinstance(data_ref, dict) and data_ref.get("__panel_deckgl_binary__"):
            return sources[data_ref["source"]]
        raise ValueError("Target layer does not use a ColumnDataSource and cannot be streamed or patched.")

    @classmethod
    def _coerce_stream_data(
        cls,
        new_data: t.Any,
        existing_data: Mapping[str, t.Any],
    ) -> dict[str, t.Any]:
        if is_dataframe(new_data):
            stream_dict: dict[str, t.Any] = cls._dataframe_to_column_data(new_data)
        elif isinstance(new_data, list):
            if not new_data:
                return {}
            if not isinstance(new_data[0], dict):
                raise ValueError("List data passed to stream() must contain row dicts.")
            stream_dict = cls._process_data(new_data)
        elif isinstance(new_data, Mapping):
            stream_dict = {}
            for k, v in new_data.items():
                if isinstance(v, np.ndarray):
                    current = existing_data.get(k)
                    if v.ndim > 1 and isinstance(current, np.ndarray) and current.dtype == object:
                        v = cls._to_array(list(v))
                    stream_dict[str(k)] = v
                elif isinstance(v, (list, tuple)):
                    stream_dict[str(k)] = cls._to_array(list(v))
                else:
                    stream_dict[str(k)] = cls._to_array([v])
        else:
            raise ValueError(
                f"Unsupported data type {type(new_data).__name__} for stream(); "
                "expected a dict, list of dicts, or DataFrame."
            )

        existing_keys = set(existing_data.keys())
        if "index" in existing_keys and "index" not in stream_dict:
            first_col = next(iter(stream_dict.values()))
            n_new = len(first_col)
            first_existing = next(iter(existing_data.values()))
            cur_len = len(first_existing)
            stream_dict["index"] = np.arange(cur_len, cur_len + n_new)
        elif "index" not in existing_keys and "index" in stream_dict:
            stream_dict = {k: v for k, v in stream_dict.items() if k != "index"}
        cls._normalize_columns(stream_dict)
        return stream_dict

    @staticmethod
    def _stream_binary(cds: ColumnDataSource, updates: dict[str, t.Any], rollover: int | None) -> None:
        # Bokeh's stream only accepts 1D columns, but binary attributes have one vector per row.
        if updates.keys() != cds.data.keys():
            raise ValueError("Must stream updates to all existing binary attributes.")
        columns: DataDict = {}
        for name, column in cds.data.items():
            current = np.asarray(column)
            values = updates[name]
            if values.dtype == object:
                values = values.tolist()
            rows = np.asarray(values, dtype=current.dtype)
            if rows.ndim == 1 and current.ndim == 2:
                rows = rows.reshape(-1, current.shape[1])
            columns[name] = np.concatenate((current, rows))
        if len({len(column) for column in columns.values()}) != 1:
            raise ValueError("All streaming column updates must be the same length.")
        if rollover is not None:
            columns = {name: col[max(0, len(col) - rollover):] for name, col in columns.items()}
        cds.data = columns

    def _apply_to_models(self, fn: Callable[[Model], None]) -> None:
        for ref, (model, _) in self._models.copy().items():
            if ref in state._views:
                _, root, doc, comm = state._views[ref]
                if comm or state._unblocked(doc) or not doc.session_context:
                    with unlocked():
                        fn(model)
                    if comm and "embedded" not in root.tags:
                        push(doc, comm)
                else:
                    with set_curdoc(doc):
                        state.execute(partial(fn, model), schedule=True)
            else:
                fn(model)

    def stream(
        self,
        new_data: t.Any,
        layer: int | str = 0,
        rollover: int | None = None,
    ) -> None:
        """
        Incrementally append rows to a layer's `ColumnDataSource`.

        Parameters
        ----------
        new_data: dict, list of dicts, or DataFrame
            New rows to append to the layer.
        layer: int or str, default=0
            Layer index or layer `id` to stream into.
        rollover: int or None, default=None
            Optional maximum number of rows to retain.
        """
        def _do_stream(model: Model) -> None:
            cds = self._resolve_layer_source(model, layer)
            stream_dict = self._coerce_stream_data(new_data, cds.data)
            if not stream_dict:
                return
            if any(isinstance(col, np.ndarray) and col.ndim == 2 for col in cds.data.values()):
                self._stream_binary(cds, stream_dict, rollover)
            else:
                cds.stream(stream_dict, rollover=rollover)

        self._apply_to_models(_do_stream)

    def patch(
        self,
        patch_value: dict[str, list[tuple[int | slice, t.Any]]],
        layer: int | str = 0,
    ) -> None:
        """
        Incrementally patch values in a layer's `ColumnDataSource`.

        Parameters
        ----------
        patch_value: dict
            Mapping of column names to lists of `(index_or_slice, value)` tuples,
            matching `ColumnDataSource.patch`.
        layer: int or str, default=0
            Layer index or layer `id` to patch.
        """
        def _do_patch(model: Model) -> None:
            cds = self._resolve_layer_source(model, layer)
            patches = dict(patch_value)
            for col, edits in patch_value.items():
                current = cds.data.get(col)
                if isinstance(current, np.ndarray) and current.dtype == object:
                    patches[col] = [(index, self._to_lists(value)) for index, value in edits]
            cds.patch(patches)

        self._apply_to_models(_do_patch)
