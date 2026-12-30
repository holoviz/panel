"""
Pane class which render plots from different libraries
"""
from __future__ import annotations

import re
import sys
import typing as t
import weakref

from functools import partial
from html import escape
from io import BytesIO

import param

from bokeh.models import (
    CustomJS, LayoutDOM, Model, Spacer as BkSpacer,
)
from bokeh.themes import Theme
from bokeh.util.callback_manager import _nargs

from ..io import remove_root, state
from ..io.notebook import push
from ..io.resources import stylesheet_scope
from ..io.state import set_curdoc
from ..util import _UpdateLock, thread_local_flag
from ..util.parameters import get_params_to_inherit
from ..viewable import Layoutable
from .base import Pane
from .image import (
    PDF, PNG, SVG, Image,
)
from .ipywidget import IPyWidget
from .markup import HTML

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.document import Document
    from pyviz_comms import Comm

FOLIUM_BEFORE = '<div style="width:100%;"><div style="position:relative;width:100%;height:0;padding-bottom:60%;">'
FOLIUM_AFTER = '<div style="width:100%;height:100%"><div style="position:relative;width:100%;height:100%;padding-bottom:0%;">'
_UNSET = object()


class _PendingProps(weakref.WeakKeyDictionary['Model', dict[str, tuple[int, t.Any]]]):

    def __reduce__(self):
        # Pending scheduled writes belong to the live pane's sessions.
        return type(self), ()

    def __deepcopy__(self, memo):
        return type(self)()


class _BokehNotebookCallback:

    def __init__(self, callback, callbacks, doc: Document, comm: Comm):
        self.callback = callback
        self.callbacks = callbacks
        self.doc = doc
        self.comm = comm
        self.owners = 0

    def _replace(self, old, new) -> None:
        if old in self.callbacks:
            self.callbacks[self.callbacks.index(old)] = new

    def __call__(self, arg, *args) -> None:
        hold = self.doc.callbacks.hold_value
        self.doc.hold('combine')
        # The user must be able to unregister the original callback while it runs.
        self._replace(self, self.callback)
        try:
            if args or _nargs(self.callback):
                self.callback(arg, *args)
            else:
                self.callback()
        finally:
            if self.owners:
                self._replace(self.callback, self)
            # push consumes the held patch events, so it must precede unhold.
            try:
                push(self.doc, self.comm)
            finally:
                if hold is None:
                    self.doc.unhold()
                else:
                    self.doc.hold(hold)

    def release(self) -> None:
        self.owners -= 1
        if not self.owners:
            self._replace(self, self.callback)


class Bokeh(Pane):
    """
    The Bokeh pane allows displaying any displayable Bokeh model inside a
    Panel app.

    Reference: https://panel.holoviz.org/reference/panes/Bokeh.html

    :Example:

    >>> Bokeh(some_bokeh_figure)
    """

    autodispatch = param.Boolean(default=True, doc="""
        Whether to automatically dispatch events inside bokeh on_change
        and on_event callbacks in the notebook.""")

    theme = param.ClassSelector(default=None, class_=(Theme, str), doc="""
        Bokeh theme to apply to the plot. The theme is set on the Bokeh
        Document, so it applies to all Bokeh and HoloViews plots rendered
        in the same Document and the theme set last takes effect.""")

    priority: t.ClassVar[float | bool | None] = 0.8

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'autodispatch': None, 'theme': None
    }

    # Exclude wrapper metadata and Panel-only styling from Bokeh model sync.
    _synced_layout_params: t.ClassVar[tuple[str, ...]] = tuple(
        p for p in Layoutable.param if p not in ('design', 'name')
    )
    _min_affecting_params: t.ClassVar[frozenset[str]] = frozenset({
        'width', 'height', 'min_width', 'min_height', 'sizing_mode'
    })

    # Whether layout properties are being synced from the Bokeh model
    # rather than set by the user
    _syncing_props = thread_local_flag()

    def __init__(self, object=None, **params):
        super().__init__(object, **params)
        self._callback_wrappers: dict[str, list[_BokehNotebookCallback]] = {}
        self._orig_object: weakref.ref[Model] | None = None
        self._orig_props: dict[str, t.Any] = {}
        self._derived_overrides: set[str] = set()
        self._pending_resets: set[str] = set()
        self._pending_lock = _UpdateLock()
        self._pending_props: _PendingProps = _PendingProps()
        self._overrides = [
            p for p in self._explicit_layout_params
            if p in self._synced_layout_params
        ]
        for watcher in list(self._internal_callbacks):
            if watcher.fn == self._update_pane:
                self.param.unwatch(watcher)
                self._internal_callbacks.remove(watcher)

    def __getstate__(self):
        state = super().__getstate__()
        state['_callback_wrappers'] = {}
        state['_orig_object'] = None
        state['_orig_props'] = {}
        state['_derived_overrides'] = set()
        state['_pending_resets'] = set()
        return state

    def _link_params(self) -> None:
        params = [*self._rerender_params, *self._synced_params]
        if params:
            watcher = self.param.watch(self._param_change, params)
            self._internal_callbacks.append(watcher)

    def clone(self, object: t.Any | None = None, **params):
        inherited = {
            k: v for k, v in get_params_to_inherit(self).items()
            if k not in self._synced_layout_params
        }
        for k in self._overrides:
            inherited[k] = self._copy_prop(getattr(self, k))
        params = dict(inherited, **params)
        old_object = params.pop('object', None)
        if object is None:
            object = old_object
        return type(self)(object, **params)

    @staticmethod
    def _copy_prop(value: t.Any) -> t.Any:
        if isinstance(value, list):
            return list(value)
        if isinstance(value, dict):
            return dict(value)
        return value

    def _orig_model(self) -> Model | None:
        return self._orig_object() if self._orig_object is not None else None

    def _reset_orig_props(self, model: Model | None) -> None:
        if model is None:
            self._orig_object = None
            self._orig_props = {}
            self._derived_overrides = set()
            self._pending_resets = set()
        elif model is not self._orig_model():
            self._orig_object = weakref.ref(model)
            self._orig_props = {}
            self._derived_overrides = set()
            self._pending_resets = set()

    def _mark_pending(self, model: Model, msg: Mapping[str, t.Any]) -> None:
        if not msg:
            return
        with self._pending_lock:
            pending = self._pending_props.get(model)
            if pending is None:
                pending = {}
                self._pending_props[model] = pending
            for k, v in msg.items():
                count = pending[k][0] if k in pending else 0
                pending[k] = (count + 1, self._copy_prop(v))

    def _unmark_pending(self, model: Model, keys: t.Iterable[str]) -> None:
        with self._pending_lock:
            pending = self._pending_props.get(model)
            if not pending:
                return
            for k in keys:
                entry = pending.get(k)
                if entry is None:
                    continue
                if entry[0] <= 1:
                    del pending[k]
                else:
                    pending[k] = (entry[0] - 1, entry[1])
            if not pending:
                self._pending_props.pop(model, None)

    def _pending_keys(self, model: Model) -> set[str]:
        with self._pending_lock:
            pending = self._pending_props.get(model)
            return set(pending) if pending else set()

    def _effective_model_prop(self, model: Model, prop: str) -> t.Any:
        with self._pending_lock:
            pending = self._pending_props.get(model)
            if pending and prop in pending:
                return self._copy_prop(pending[prop][1])
        return self._copy_prop(getattr(model, prop, None))

    def _record_orig_prop(self, model: Model, prop: str) -> None:
        if prop not in self._orig_props and hasattr(model, prop):
            self._orig_props[prop] = self._effective_model_prop(model, prop)

    def _param_change(self, *events: param.parameterized.Event) -> None:
        if self._object_changing or self._syncing_props:
            return
        object_events = tuple(e for e in events if e.name in self._rerender_params)
        layout_events = [e for e in events if e.name in self._synced_layout_params]
        if object_events:
            self._reset_orig_props(self.object)
        removed = self._track_overrides(*layout_events)
        if not object_events:
            self._pending_resets.difference_update(self._overrides)
            if removed and self.object is not None and self.object is self._orig_model():
                self._pending_resets.update(removed)
        if object_events or layout_events:
            self._sync_properties(skip={e.name for e in layout_events})
        if object_events:
            self._update_pane(*object_events)
            return
        active = tuple(
            e for e in events
            if e.name in self._overrides or e.name in removed
            or (e.name == 'design' and 'stylesheets' in self._overrides)
        )
        if not active:
            return
        models = self._models.copy()
        if not models:
            return
        self._stamp_sync(active)
        named_events = {event.name: event for event in active}
        computed: dict[tuple[Document | None, Model], dict[str, t.Any]] = {}
        applied_delta = None
        for ref, (model, _) in models.items():
            view = state._views.get(ref)
            doc = model.document if view is None else view[2]
            cache_key = (doc, model)
            if cache_key in computed:
                properties = computed[cache_key]
            else:
                with set_curdoc(doc), stylesheet_scope(doc):
                    properties, delta = self._compute_update_properties(*active, doc=doc)
                computed[cache_key] = properties
                applied_delta = delta
            if not properties:
                continue
            self._apply_update(named_events, dict(properties), model, ref)
        if applied_delta is not None:
            self._retire_snapshots(applied_delta)

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        return isinstance(object, LayoutDOM)

    def _wrap_bokeh_callbacks(self, ref, bokeh_model, doc, comm):
        wrappers = []
        for model in bokeh_model.select({'type': Model}):
            for registry in (model._callbacks, model._event_callbacks):
                for callbacks in registry.values():
                    for i, cb in enumerate(callbacks):
                        # A shared model may already be wrapped by another pane.
                        if isinstance(cb, _BokehNotebookCallback) and cb.doc is doc and cb.comm is comm:
                            wrapper = cb
                        else:
                            original = cb.callback if isinstance(cb, _BokehNotebookCallback) else cb
                            wrapper = callbacks[i] = _BokehNotebookCallback(original, callbacks, doc, comm)
                        wrapper.owners += 1
                        wrappers.append(wrapper)
        if wrappers:
            self._callback_wrappers[ref] = wrappers

    def _release_callback_wrappers(self, ref: str) -> None:
        for wrapper in self._callback_wrappers.pop(ref, ()):
            wrapper.release()

    def _apply_update(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        model: Model, ref: str
    ) -> bool:
        keys = tuple(msg)
        self._mark_pending(model, msg)
        try:
            applied = super()._apply_update(events, msg, model, ref)
        except BaseException:
            self._unmark_pending(model, keys)
            raise
        if applied:
            self._unmark_pending(model, keys)
        return applied

    def _scheduled_update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None,
        curdoc_events: dict[str, t.Any]
    ) -> None:
        keys = tuple(msg)
        try:
            super()._scheduled_update_model(events, msg, root, model, doc, comm, curdoc_events)
        finally:
            self._unmark_pending(model, keys)

    def _cleanup_model_callbacks(self, model: Model, ref: str) -> None:
        self._release_callback_wrappers(ref)
        with self._pending_lock:
            if not any(m is model for m, _ in self._models.values()):
                self._pending_props.pop(model, None)

    def _track_overrides(self, *events) -> set[str]:
        if self._syncing_props:
            return set()
        overrides = list(self._overrides)
        removed: set[str] = set()
        for e in events:
            if e.name in overrides and self.param[e.name].default == e.new:
                if e.name in ('visible', 'css_classes'):
                    if e.name in self._orig_props:
                        orig = self._orig_props[e.name]
                    elif self.object is not None and hasattr(self.object, e.name):
                        orig = self._effective_model_prop(self.object, e.name)
                    else:
                        orig = _UNSET
                    if orig != e.new:
                        continue
                overrides.remove(e.name)
                removed.add(e.name)
            elif e.name not in overrides:
                overrides.append(e.name)
        self._overrides = overrides
        return removed

    def _recompute_derived_minima(
        self, props: dict[str, t.Any], model: Model,
        touched: set[str], restored_names: set[str]
    ) -> tuple[set[str], set[str], set[str]]:
        derived_add: set[str] = set()
        derived_discard: set[str] = set()
        retire_orig: set[str] = set()
        if touched.isdisjoint(self._min_affecting_params):
            return derived_add, derived_discard, retire_orig
        if 'sizing_mode' in self._overrides:
            eff_sm = props.get('sizing_mode', self.sizing_mode)
        elif 'sizing_mode' in props:
            eff_sm = props['sizing_mode']
        elif 'sizing_mode' in self._orig_props:
            eff_sm = self._orig_props['sizing_mode']
        else:
            eff_sm = self._effective_model_prop(model, 'sizing_mode')

        for dim, min_dim in (('width', 'min_width'), ('height', 'min_height')):
            if min_dim in self._overrides:
                derived_discard.add(min_dim)
                continue
            orig_min = (
                self._copy_prop(self._orig_props[min_dim])
                if min_dim in self._orig_props
                else self._effective_model_prop(model, min_dim)
            )
            derived = False
            derived_val = None
            if orig_min is None:
                if (
                    'sizing_mode' in self._overrides
                    and eff_sm is not None
                    and (dim in eff_sm or 'both' in eff_sm)
                ):
                    derived = True
                    derived_val = 0
                elif (
                    dim in self._overrides
                    and eff_sm is None
                    and (dim_val := props.get(dim, getattr(self, dim))) is not None
                ):
                    derived = True
                    derived_val = dim_val
            if derived:
                self._record_orig_prop(model, min_dim)
                derived_add.add(min_dim)
                props[min_dim] = derived_val
            elif min_dim in self._derived_overrides or min_dim in restored_names:
                props[min_dim] = orig_min
                derived_discard.add(min_dim)
                retire_orig.add(min_dim)
            else:
                props.pop(min_dim, None)
        return derived_add, derived_discard, retire_orig

    def _compute_sync_props(
        self, applied: dict[str, t.Any], restored: dict[str, t.Any],
        model: Model | None, doc: Document | None,
        *, fallback_unrecorded: bool = True
    ) -> tuple[dict[str, t.Any], tuple[set[str], set[str], set[str], set[str]]]:
        if model is not None:
            self._reset_orig_props(model)
            for k in applied:
                self._record_orig_prop(model, k)

        if applied:
            changes = dict(applied)
            if 'design' in changes or not changes.keys().isdisjoint(self._stylesheet_params):
                changes.setdefault('stylesheets', list(self.stylesheets))
                if design := self._design:
                    params, _ = design.params(self, doc)
                    if 'stylesheets' in params:
                        changes['stylesheets'] = params['stylesheets'] + changes['stylesheets']
            props = self._process_param_change(changes)
        else:
            props = {}

        restored_names: set[str] = set()
        retire_orig: set[str] = set()
        for k, fallback in restored.items():
            restored_names.add(k)
            if k in ('min_width', 'min_height') and model is not None:
                continue
            if k in self._orig_props:
                props[k] = self._copy_prop(self._orig_props[k])
                retire_orig.add(k)
            elif fallback_unrecorded:
                props[k] = fallback

        derived_add: set[str] = set()
        derived_discard: set[str] = set()
        if model is not None:
            derived_add, derived_discard, derived_retire = self._recompute_derived_minima(
                props, model, set(applied) | restored_names, restored_names
            )
            retire_orig |= derived_retire
        return props, (derived_add, derived_discard, retire_orig, restored_names)

    def _retire_snapshots(
        self, delta: tuple[set[str], set[str], set[str], set[str]]
    ) -> None:
        derived_add, derived_discard, retire_orig, restored_names = delta
        self._derived_overrides.update(derived_add)
        self._derived_overrides.difference_update(derived_discard)
        for k in retire_orig:
            self._orig_props.pop(k, None)
        self._pending_resets.difference_update(restored_names)

    def _compute_update_properties(
        self, *events: param.parameterized.Event, doc: Document
    ) -> tuple[dict[str, t.Any], tuple[set[str], set[str], set[str], set[str]]]:
        applied: dict[str, t.Any] = {}
        restored: dict[str, t.Any] = {}
        for event in events:
            if event.name in self._overrides or event.name == 'design':
                applied[event.name] = event.new
            else:
                restored[event.name] = event.new
        for k in self._pending_resets:
            if k not in applied and k not in restored:
                restored[k] = getattr(self, k)
        return self._compute_sync_props(applied, restored, self.object, doc)

    def _update_properties(
        self, *events: param.parameterized.Event, doc: Document
    ) -> dict[str, t.Any]:
        props, delta = self._compute_update_properties(*events, doc=doc)
        self._retire_snapshots(delta)
        return props

    def _is_compatible_prop(self, name: str, value: t.Any) -> bool:
        try:
            self.param[name]._validate(value)
        except (TypeError, ValueError):
            return False
        return True

    def _sync_properties(self, skip=()):
        if self.object is None:
            self._reset_orig_props(None)
            return
        self._reset_orig_props(self.object)
        skip_derived = self._derived_overrides if self.object is self._orig_model() else ()
        skip_resets = self._pending_resets if self.object is self._orig_model() else ()
        skip_pending = self._pending_keys(self.object)
        self._syncing_props = True
        try:
            self.param.update({
                p: v for p, v in self.object.properties_with_values().items()
                if p not in self._overrides and p not in skip_derived
                and p not in skip_resets and p not in skip_pending and p not in skip
                and p in self._synced_layout_params and p != 'css_classes'
                and self._is_compatible_prop(p, v)
            })
        finally:
            self._syncing_props = False

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if root is None:
            return self.get_root(doc, comm)

        if self.object is None:
            self._reset_orig_props(None)
            model = BkSpacer()
        else:
            model = self.object
            self._reset_orig_props(model)
            if self._overrides or self._pending_resets:
                applied = {o: getattr(self, o) for o in self._overrides}
                restored = {
                    k: getattr(self, k) for k in self._pending_resets
                    if k not in applied
                }
                props, delta = self._compute_sync_props(
                    applied, restored, model, doc, fallback_unrecorded=False
                )
                if props:
                    self._resolve_stylesheets(props, doc)
                    model.update(**props)
                self._retire_snapshots(delta)

        ref = root.ref['id']
        self._release_callback_wrappers(ref)
        if comm and self.autodispatch:
            self._wrap_bokeh_callbacks(ref, model, doc, comm)

        for js in model.select({'type': CustomJS}):
            js.code = js.code.replace(model.ref['id'], ref)

        if model._document and doc is not model._document:
            remove_root(model, doc)

        self._models[ref] = (model, parent)

        # Bokeh re-applies the document theme to every model when it is
        # attached, which discards themes applied per model.
        self._design.apply_bokeh_theme_to_model(model, self.theme)
        if self.theme:
            doc.theme = self.theme

        return model

    @param.depends('theme', watch=True)
    def _update_theme(self):
        if not self.theme:
            return
        for (model, _) in self._models.copy().values():
            if (doc := model.document):
                self._update_document(doc, partial(setattr, doc, 'theme', self.theme))

_width_regex = re.compile(rb'width="[\d\.]+pt"')
_height_regex = re.compile(rb'height="[\d\.]+pt"')

def _make_matplotlib_svg_responsive(input_str):
    output_str = _width_regex.sub(b'width="100%"', input_str)
    output_str = _height_regex.sub(b'height="100%"', output_str)
    return output_str

def _make_matplotlib_svg_not_preserve_aspect_ratio(input_str):
    return input_str.replace(b'height="100%"', b'height="100%" preserveAspectRatio="none"')

class Matplotlib(Image, IPyWidget):
    """
    The `Matplotlib` pane allows displaying any displayable Matplotlib figure
    inside a Panel app.

    - It will render the plot to PNG at the declared DPI and then embed it.
    - If you find the figure to be clipped on the edges, you can set `tight=True`
    to automatically resize objects to fit within the pane.
    - If you have installed `ipympl` you will also be able to use the
    interactive backend.

    Reference: https://panel.holoviz.org/reference/panes/Matplotlib.html

    :Example:

    >>> Matplotlib(some_matplotlib_figure, dpi=144)
    """

    dpi = param.Integer(default=144, bounds=(1, None), doc="""
        Scales the dpi of the matplotlib figure.""")

    encode = param.Boolean(default=False, doc="""
        Whether to encode SVG out as base64.""")

    format: t.Literal['png', 'svg'] = param.Selector(
        default='png', objects=['png', 'svg'], doc="""
        The format to render the plot as if the plot is not interactive.""")  # type: ignore[assignment, ty:invalid-assignment]

    high_dpi = param.Boolean(default=True, doc="""
        Whether to optimize output for high-dpi displays. PNG output
        is rendered at twice the dpi and displayed at the size given
        by dpi, so it is sharp on displays with a device pixel ratio
        of up to 2. An interactive plot is always drawn at the
        browser's device pixel ratio.""")

    interactive = param.Boolean(default=False, constant=True, doc="""
        Whether to render interactive matplotlib plot with ipympl.""")

    object = param.Parameter(default=None, allow_refs=True, doc="""
        The Matplotlib Figure being wrapped, which will be rendered as a
        Bokeh model.""")

    tight = param.Boolean(default=False, doc="""
        Automatically adjust the figure size to fit the
        subplots and other artist elements.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'object': 'text', 'interactive': None, 'dpi': None,  'tight': None,
        'high_dpi': None, 'format': None, 'encode': None
    }

    _rerender_params = PNG._rerender_params + [
        'interactive', 'object', 'dpi', 'tight', 'high_dpi'
    ]

    _num = 0

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        if 'matplotlib' not in sys.modules:
            return False
        from matplotlib.figure import Figure
        is_fig = isinstance(object, Figure)
        if is_fig and object.canvas is None:
            raise ValueError('Matplotlib figure has no canvas and '
                             'cannot be rendered.')
        return is_fig

    def __init__(self, object=None, **params):
        super().__init__(object, **params)
        self._managers = {}

    def _cleanup(self, root: Model | None = None) -> None:
        super()._cleanup(root)
        if root is not None:
            self._managers.pop(root.ref['id'], None)

    def _get_widget(self, fig):
        import matplotlib.backends
        old_backend = getattr(matplotlib.backends, 'backend', 'agg')

        from ipympl.backend_nbagg import Canvas, FigureManager
        from matplotlib._pylab_helpers import Gcf

        matplotlib.use(old_backend)

        def closer(event):
            canvas.mpl_disconnect(cid)
            Gcf.destroy(manager)

        canvas = Canvas(fig)
        fig.patch.set_alpha(0)
        manager = FigureManager(canvas, self._num)
        self._num += 1
        cid = canvas.mpl_connect('close_event', closer)
        state.onload(partial(self._initialize_canvas, manager.canvas))
        return manager

    @property
    def _img_type(self):
        if self.format == 'png':
            return PNG
        elif self.format == 'svg':
            return SVG
        else:
            return PDF

    @property
    def filetype(self):
        return self._img_type.filetype

    def _imgshape(self, data):
        try:
            width, height = self._img_type._imgshape(data)
        except TypeError:
            width, height = self._img_type._imgshape(self, data)
        if self._render_high_dpi:
            return width // 2, height // 2
        return width, height

    @property
    def _render_high_dpi(self) -> bool:
        return self.high_dpi and self.format == 'png'

    def _format_html(
        self, src: str, width: str | None = None, height: str | None = None
    ):
        return self._img_type._format_html(self, src, width, height)

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        if self.interactive:
            return {}
        return self._img_type._transform_object(self, obj)

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if not self.interactive:
            return self._img_type._get_model(self, doc, root, parent, comm)
        self.object.set_dpi(self.dpi)
        manager = self._get_widget(self.object)
        properties = self._get_properties(doc)
        model = self._get_ipywidget(
            manager.canvas, doc, root, comm, **properties
        )
        manager.canvas.draw()
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        self._managers[root.ref['id']] = manager
        return model

    def _initialize_canvas(self, canvas):
        # ipympl's frontend sizes the canvas by the browser's device pixel
        # ratio, so the figure must be drawn at that ratio times the dpi.
        # The frontend's own ratio message does not reach the server, so
        # take the ratio from the browser info. Matplotlib scales the
        # figure dpi from _original_dpi.
        canvas.figure._original_dpi = self.dpi
        browser = state.browser_info
        ratio = browser.device_pixel_ratio if browser else None
        canvas._handle_set_device_pixel_ratio(ratio or 1)
        canvas._handle_message(None, {'type': 'initialized'}, None)

    def _update(self, ref: str, model: Model) -> None:
        if not self.interactive:
            props = self._get_properties(model.document)
            model.update(**props)
            return
        manager = self._managers[ref]
        if self.object is not manager.canvas.figure:
            self.object._original_dpi = self.dpi
            self.object.set_dpi(self.dpi * manager.canvas.device_pixel_ratio)
            self.object.patch.set_alpha(0)
            manager.canvas.figure = self.object
            self.object.set_canvas(manager.canvas)
            if hasattr(manager.canvas, '_size'):
                cw, ch = manager.canvas._size
            elif hasattr(manager.canvas, '_width'):
                cw, ch = manager.canvas._width, manager.canvas._height
            event = {'width': cw, 'height': ch}
            manager.canvas.handle_resize(event)
        manager.canvas.draw_idle()

    def _data(self, obj):
        if obj is None:
            return

        try:
            obj.set_dpi(self.dpi)
        except Exception as ex:
            raise Exception("The Matplotlib backend is not configured. Try adding `matplotlib.use('agg')`") from ex
        b = BytesIO()

        if self.tight:
            bbox_inches = 'tight'
        else:
            bbox_inches = None

        obj.canvas.print_figure(
            b,
            format=self.format,
            facecolor=obj.get_facecolor(),
            edgecolor=obj.get_edgecolor(),
            dpi=self.dpi * 2 if self._render_high_dpi else self.dpi,
            bbox_inches=bbox_inches
        )
        value = b.getvalue()

        if self.format=="svg":
            value = _make_matplotlib_svg_responsive(value)
            if not self.fixed_aspect:
                value = _make_matplotlib_svg_not_preserve_aspect_ratio(value)

        return value

class RGGPlot(PNG):
    """
    An RGGPlot pane renders an r2py-based ggplot2 figure to png
    and wraps the base64-encoded data in a bokeh Div model.
    """

    height = param.Integer(default=400, allow_None=True)

    width = param.Integer(default=400, allow_None=True)

    dpi = param.Integer(default=144, bounds=(1, None), doc="""
        Scales the dpi of the ggplot figure.""")

    _rerender_params = PNG._rerender_params + ['object', 'dpi', 'width', 'height']

    _rename: t.ClassVar[Mapping[str, str | None]] = {'dpi': None}

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        return type(object).__name__ == 'GGPlot' and hasattr(object, 'r_repr')

    def _data(self, obj):
        from rpy2 import robjects
        from rpy2.robjects.lib import grdevices
        with grdevices.render_to_bytesio(grdevices.png,
                 type="cairo-png", width=self.width, height=self.height,
                 res=self.dpi, antialias="subpixel") as b:
            robjects.r("print")(obj)
        return b.getvalue()


class YT(HTML):
    """
    YT panes wrap plottable objects from the YT library.
    By default, the height and width are calculated by summing all
    contained plots, but can optionally be specified explicitly to
    provide additional space.
    """

    priority: t.ClassVar[float | bool | None] = 0.5

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        return (getattr(object, '__module__', '').startswith('yt.') and
                hasattr(object, "plots") and
                hasattr(object, "_repr_html_"))


class Folium(HTML):
    """
    The Folium pane wraps Folium map components.
    """

    sizing_mode: t.Literal[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both'
    ] | None = param.Selector(default='stretch_width', objects=[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both', None])  # type: ignore[assignment, ty:invalid-assignment]

    priority: t.ClassVar[float | bool | None] = 0.6

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        return (getattr(object, '__module__', '').startswith('folium.') and
                hasattr(object, "_repr_html_"))

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        text = '' if obj is None else obj
        if hasattr(text, '_repr_html_'):
            text = text._repr_html_().replace(FOLIUM_BEFORE, FOLIUM_AFTER)
        return dict(object=escape(text))
