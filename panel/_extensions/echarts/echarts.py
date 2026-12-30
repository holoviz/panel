from __future__ import annotations

import sys
import typing as t

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from threading import Lock
from weakref import WeakSet

import numpy as np
import param

from bokeh.events import ModelEvent
from bokeh.models import CustomJS

from panel.config import config
from panel.custom import _BundledJSComponent
from panel.io.resources import DIST_DIR
from panel.pane.base import Pane
from panel.viewable import Viewable

if t.TYPE_CHECKING:
    from collections.abc import Callable

ECHARTS_VERSION = '6.1.0'
_GL_COMPONENTS = {'cartesian3D', 'globe', 'grid3D', 'geo3D', 'xAxis3D', 'yAxis3D', 'zAxis3D', 'mapbox3D', 'maptalks3D'}
_GL_SERIES = {'surface', 'flowGL', 'graphGL', 'scatterGL', 'linesGL', 'polygons3D', 'line3D', 'lines3D', 'bar3D', 'scatter3D', 'map3D'}

# Callback arguments can appear later in the layout. Resolve only panes
# with JS callbacks, without walking every Panel tree on each layout change.
_js_panes: WeakSet[ECharts] = WeakSet()
_JS_PANES_LOCK = Lock()


def _needs_gl(option):
    if not option:
        return False
    if _GL_COMPONENTS.intersection(option):
        return True
    series = option.get('series') or []
    for item in [series] if isinstance(series, dict) else series:
        if item and (item.get('type') in _GL_SERIES or item.get('coordinateSystem') in _GL_COMPONENTS):
            return True
    return (
        _needs_gl(option.get('baseOption'))
        or any(_needs_gl(o) for o in option.get('options') or [])
        or any(_needs_gl(m.get('option')) for m in option.get('media') or [])
    )


def _serialize(value):
    if value is None or type(value) in (str, int, float, bool):
        return value
    if isinstance(value, dict):
        # Bokeh sends non-string keys as a JS Map, not an ECharts option object.
        result = {str(key): _serialize(item) for key, item in value.items()}
        if len(result) != len(value):
            raise ValueError('ECharts keys must be unique when converted to strings.')
        return result
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_serialize(item) for item in value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, np.ndarray):
        # datetime64[ns].tolist() gives nanoseconds, but ECharts reads milliseconds.
        if value.dtype.kind == 'M':
            value = value.astype('datetime64[ms]')
        items = value.tolist()
        return _serialize(items) if value.dtype.hasobject else items
    module = type(value).__module__.split('.')[0]
    if module == 'pyecharts':
        if hasattr(value, 'js_code'):
            return value.js_code
        if hasattr(value, 'opts'):
            return _serialize(value.opts)
    if module == 'pandas':
        if hasattr(value, 'columns'):
            return _serialize(value.to_dict(orient='list'))
        if hasattr(value, 'tolist'):
            return _serialize(value.tolist())
    if module == 'polars':
        if hasattr(value, 'columns') and hasattr(value, 'to_dict'):
            return _serialize(value.to_dict(as_series=False))
        if hasattr(value, 'to_list'):
            return _serialize(value.to_list())
    if module == 'pyarrow':
        if hasattr(value, 'to_pydict'):
            return _serialize(value.to_pydict())
        if hasattr(value, 'to_pylist'):
            return _serialize(value.to_pylist())
        if hasattr(value, 'as_py'):
            return _serialize(value.as_py())
    if callable(value):
        raise TypeError('ECharts options cannot contain Python functions. Use a template string or pyecharts JsCode.')
    return value


def _setup_js_callbacks(root_view, root_model):
    ref = root_model.ref['id']
    with _JS_PANES_LOCK:
        panes = list(_js_panes)
    for pane in panes:
        if ref in pane._models:
            data = pane._models[ref][0].data
            events = pane._get_js_events(ref, data._js_events)
            if events != data._js_events:
                data._js_events = events


class EChartsEvent(ModelEvent):
    """An ECharts event with its original type, payload and matching query."""

    event_name = 'echarts_event'

    def __init__(self, model, type=None, data=None, query=None):
        super().__init__(model=model)
        self.type = type
        self.data = data
        self.query = query


class _Chart(_BundledJSComponent):
    _dark = param.Boolean(default=False, doc='Whether the Panel session uses its dark theme.')

    _bundle = DIST_DIR / 'echarts.bundle.js'
    _bundle_files = {'echarts-gl.js': ('text/javascript', '_gl')}
    _esm = Path(__file__).with_name('echarts.js')
    _importmap = {'imports': {
        'echarts': f'https://cdn.jsdelivr.net/npm/echarts@{ECHARTS_VERSION}/dist/echarts.min.js',
        'echarts-gl': 'https://cdn.jsdelivr.net/npm/echarts-gl@2.1.0/dist/echarts-gl.min.js',
    }}

    @staticmethod
    def _prepare_bundle(modules, dist):
        from .build import prepare_bundle
        prepare_bundle(modules, dist)

    __abstract = True

    def _apply_implicit_size(self, props):
        # A JSComponent has no intrinsic size until ECharts creates its canvas.
        mode = props.get('sizing_mode', self.sizing_mode) or 'fixed'
        for dimension in ('width', 'height'):
            minimum = f'min_{dimension}'
            if getattr(self, minimum) is not None:
                continue
            if dimension in props and props[dimension] is not None:
                props.setdefault(minimum, None)  # Clear any previous fallback.
            elif getattr(self, dimension) is None and props.keys() & {dimension, minimum, f'{dimension}_policy', 'sizing_mode'}:
                props[minimum] = 0 if dimension in mode or 'both' in mode else 100

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['data']._dark = config.theme == 'dark'
        props['class_name'] = 'ECharts' if isinstance(self, ECharts) else 'Gauge'
        return props


class ECharts(_Chart, Pane):
    """Display an Apache ECharts option dictionary or a pyecharts chart.

    Reference: https://panel.holoviz.org/reference/panes/ECharts.html

    Assign a new `object` to update the chart. ECharts merges options by
    default. Set `options={'replaceMerge': ['series']}` to drop old series.
    """

    maps = param.Dict(default={}, doc="""
        GeoJSON objects keyed by the map names used in `geo` or `series`.
        Each map is registered before ECharts reads the chart options.""")

    object = param.Parameter(default=None, doc="""
        An ECharts option dictionary or a pyecharts chart.""")

    options = param.Dict(default=None, doc="""
        Settings passed as the second argument to `setOption`, such as
        `replaceMerge`, `notMerge`, `lazyUpdate` and `silent`.""")

    renderer: param.Selector[str] = param.Selector(default='canvas', objects=['canvas', 'svg'], doc="""
        Render to an HTML canvas or SVG. WebGL charts require canvas.""")

    theme: param.Selector[str] = param.Selector(default='default', objects=['default', 'light', 'dark', 'v6'], doc="""
        Use the classic palette, force light or dark mode, or select `v6`
        for the new ECharts default. `default` follows the app's dark mode.""")

    _event_config = param.Dict(default={}, doc='Queries with Python handlers, grouped by event type.')
    _gl = param.Boolean(default=False, doc='Whether the current chart needs echarts-gl.')
    _js_events = param.Dict(default={}, doc='JavaScript handlers resolved for this root.')

    priority = None
    _rerender_params = []
    _updates = True

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        self._py_callbacks: defaultdict[str, list[tuple[str | dict | None, Callable]]] = defaultdict(list)
        self._js_callbacks = defaultdict(list)

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        # A root's resolved CustomJS callbacks and assets must stay local to it.
        return tuple(p for p in super()._linked_properties if not p.startswith('_'))

    @classmethod
    def applies(cls, object, **params):
        if isinstance(object, dict):
            return 0
        if cls.is_pyecharts(object):
            return 0.8
        return None

    @classmethod
    def is_pyecharts(cls, obj):
        """Check for a chart without importing the optional dependency on startup."""
        if 'pyecharts' not in sys.modules:
            return False
        from pyecharts.charts.base import Base

        return isinstance(obj, Base) and hasattr(obj, 'get_options')

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        if 'maps' in props:
            props['maps'] = _serialize(props['maps'] or {})
        if 'object' in props:
            obj = props['object']
            if self.is_pyecharts(obj):
                for dimension in ('width', 'height'):
                    value = str(getattr(obj, dimension)).removesuffix('px')
                    if getattr(self, dimension) is None and value.isdigit():
                        props[dimension] = int(value)
                obj = obj.get_options()
            props['object'] = option = _serialize(obj or {})
            if option.get('responsive'):
                props['sizing_mode'] = 'stretch_both'
        self._apply_implicit_size(props)
        return props

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['_data_aliases'] = ['options', 'renderer', 'theme']
        data = props['data']
        data._event_config = self._event_config
        data._gl = _needs_gl(data.object)
        return props

    def _update_model(self, events, msg, root, model, doc, comm):
        if 'object' in msg:
            option = msg['object']
            # A merge patch need not repeat the existing GL series or axes.
            merge = option and not (self.options or {}).get('notMerge')
            if model.data._gl:
                if not merge and not _needs_gl(option):
                    msg = dict(msg, _gl=False)
            elif _needs_gl(option):
                msg = dict(msg, _gl=True)
        super()._update_model(events, msg, root, model, doc, comm)

    def _handle_echarts(self, event):
        data = event.data.copy()
        payload = data.pop('detail')
        if 'event' in payload['data']:
            payload['data']['event'].update(data)
        chart_event = EChartsEvent(event.model, **payload)
        for query, callback in self._py_callbacks.get(chart_event.type, []):
            if query == chart_event.query:
                callback(chart_event)

    def on_event(self, event, callback, query=None):
        """Call `callback(event)` for an ECharts query such as `series.bar` or `{'seriesIndex': 0}`."""
        if isinstance(query, dict):
            query = _serialize(query)
        self._py_callbacks[event].append((query, callback))
        queries = self._event_config.get(event, [])
        if query in queries:
            return
        self._event_config = {**self._event_config, event: [*queries, query]}
        for ref, (model, _) in self._models.copy().items():
            self._apply_update({}, {'_event_config': self._event_config}, model, ref)

    def _get_js_events(self, ref, existing):
        handlers = defaultdict(list)
        for event, specs in self._js_callbacks.items():
            previous = existing.get(event, [])
            for index, (query, callback, args) in enumerate(specs):
                models = {name: obj._models[ref][0] for name, obj in args.items() if ref in obj._models}
                if index < len(previous):
                    # Registrations are append-only. Only the argument models can change.
                    current = previous[index]['callback']
                    defaults = {} if isinstance(callback, str) else callback.args
                    if all(current.args.get(k) is models.get(k, defaults.get(k)) for k in args):
                        handlers[event].append(previous[index])
                        continue
                if isinstance(callback, str):
                    callback = CustomJS(code=callback, args=models)
                elif models:
                    callback = callback.clone(args={**callback.args, **models})
                handlers[event].append({'query': query, 'callback': callback})
        return dict(handlers)

    def js_on_event(self, event, callback, query=None, **args):
        """Run JavaScript or a Bokeh CustomJS callback when an ECharts event matches.

        `cb_obj` is the chart and `cb_data` is the event. Pass other Panel
        components as keyword arguments to access their models by name.
        """
        if isinstance(query, dict):
            query = _serialize(query)
        self._js_callbacks[event].append((query, callback, args))
        with _JS_PANES_LOCK:
            _js_panes.add(self)
        for ref, (model, _) in self._models.copy().items():
            self._apply_update({}, {'_js_events': self._get_js_events(ref, model.data._js_events)}, model, ref)


Viewable._preprocessing_hooks.append(_setup_js_callbacks)
