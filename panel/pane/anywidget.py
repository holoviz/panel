from __future__ import annotations

import hashlib
import sys
import threading
import typing as t
import weakref

from collections import deque
from functools import cache

import param

from bokeh.core.properties import Any
from bokeh.core.serialization import Serializable, Serializer
from bokeh.model import DataModel

from ..custom import AnyWidgetComponent
from ..io.document import _is_destroyed
from ..io.state import state
from ..layout.spacer import Spacer
from ..models.esm import DataEvent, SaveEvent, StateEvent
from ..reactive import Reactive, ReactiveMetaBase
from ..viewable import _SYNC_CLOCK
from .base import Pane

if t.TYPE_CHECKING:
    from bokeh.document import Document
    from bokeh.events import Event
    from bokeh.model import Model
    from pyviz_comms import Comm

# Avoids clashes with Panel and Bokeh, removed again by models/anywidget_component.ts.
_PREFIX = 'trait_'

# Loading only sets css_classes, so it doesn't have to be passed on.
_LAYOUT_PARAMS = [p for p in Reactive.param if p not in ('name', 'loading')]
_LOCK = threading.RLock()
_CHILD_ERROR = 'pn.pane.AnyWidget does not support widgets with child widgets, use pn.pane.IPyWidget.'


def _to_wire(value: t.Any, buffer: type = bytes) -> t.Any:
    """Copies a serialized trait or message into what Jupyter would send."""
    if isinstance(value, str):
        if value.startswith(('IPY_MODEL_', 'anywidget:')):
            ref = 'IPY_MODEL_' + value.removeprefix('IPY_MODEL_').removeprefix('anywidget:')
            if sys.modules['ipywidgets'].widget_serialization['from_json'](ref, None) is not ref:
                raise ValueError(_CHILD_ERROR)
        return value
    elif isinstance(value, (bytes, bytearray, memoryview)):
        return buffer(value)
    elif isinstance(value, dict):
        return {str(k): _to_wire(v, buffer) for k, v in value.items()}
    elif isinstance(value, (list, tuple)):
        return [_to_wire(v, buffer) for v in value]
    return value.copy() if hasattr(value, 'dtype') else value


def _equal(old: t.Any, new: t.Any) -> bool:
    """Whether two values are the same in the browser, unlike 1 and True."""
    if type(old) is not type(new):
        return False
    elif isinstance(old, dict):
        return old.keys() == new.keys() and all(_equal(v, new[k]) for k, v in old.items())
    elif isinstance(old, list):
        return len(old) == len(new) and all(map(_equal, old, new))
    try:
        if hasattr(old, 'dtype'):
            return old.dtype == new.dtype and old.shape == new.shape and bool((old == new).all())
        return bool(old == new)
    except Exception:
        return False


def _trait_names(widget: t.Any) -> tuple[str, ...]:
    """The synced traits a widget adds to those every anywidget has."""
    from anywidget import AnyWidget as Base

    return tuple(sorted(
        name for name, trait in widget.traits(sync=True).items()
        if name not in ('_esm', '_css', '_anywidget_id') and trait.this_class not in Base.__mro__
    ))


@cache
def _data_model(names: tuple[str, ...]) -> type[DataModel]:
    """Shared by all widgets with these traits, as Bokeh never releases a data model."""
    name = ReactiveMetaBase._unique_model_name('AnyWidgetTraits')
    return type(name, (DataModel,), {_PREFIX + trait: Any() for trait in names})


class _Definition(Serializable):
    """Defines a data model for pages loaded before it existed. Others already have it."""

    def __init__(self, model: type) -> None:
        self.model = model

    def to_serializable(self, serializer: Serializer) -> t.Any:
        return None if serializer.has_ref(self.model) else serializer.encode(self.model)


class _WidgetLink:
    """All a widget holds on to: its mirror, and weakly the components rendering it."""

    def __init__(self, widget: t.Any) -> None:
        self.components: weakref.WeakSet[_WidgetComponent] = weakref.WeakSet()
        self.queues: dict[Document, deque] = {}
        self.arrived: weakref.WeakKeyDictionary[Document, deque] = weakref.WeakKeyDictionary()
        self.lock = threading.RLock()
        self.mirror = param.Model.from_traitlets(  # type: ignore[attr-defined]
            widget, include=[name for name in _trait_names(widget) if not name.startswith('_')]
        )
        ref = weakref.ref(widget)

        def send(msg, buffers=None):
            widget = ref()
            type(widget)._send(widget, msg, buffers=buffers)
            if msg.get('method') == 'custom':
                for component in list(self.components):
                    component.send(_to_wire(msg['content']), buffers)
            elif msg.get('method') == 'update':
                self.update(widget, *msg['state'], *(path[0] for path in msg['buffer_paths']))

        # Below Widget.send, which subclasses override or call through super().
        widget._send = send
        widget.observe(self._on_trait)

    def _on_trait(self, change: t.Any) -> None:
        widget = change.owner
        if change.name not in widget.keys:
            return
        elif widget._holding_sync:
            # Without a kernel ipywidgets doesn't add it. Sent when the hold ends.
            widget._states_to_send.add(change.name)
        else:
            self.update(widget, change.name)

    def update(self, widget: t.Any, *names: str) -> None:
        # Locked, so that the last state sent is the latest. Traits the browser
        # saved together are in the property lock, and go to other pages together.
        with self.lock:
            for component in list(self.components):
                component._update_from_widget({*names, *widget._property_lock})

    @classmethod
    def of(cls, widget: t.Any) -> _WidgetLink:
        with _LOCK:
            if '_panel_link' not in vars(widget):
                vars(widget)['_panel_link'] = cls(widget)
        return widget._panel_link


class _WidgetComponent(AnyWidgetComponent):
    """
    Renders any widget. Panel caches component classes forever, so none are generated.

    Traits are sent as events, in order with the messages and together when they
    were saved together. The data of each model holds what its page has.
    """

    _bundle_path = None
    _model_props = ('bundle',)
    _linked_properties: tuple[str, ...] = ()  # type: ignore[assignment]

    def __init__(self, widget: t.Any, **params: t.Any) -> None:
        self._widget = widget
        self._traits = _trait_names(widget)
        # Fails for child widgets, which Param can't copy into the mirror.
        self._get_state(self._traits)
        super().__init__(**params)
        self._link = _WidgetLink.of(widget)
        self._link.components.add(self)
        self._update_css()

    def _get_state(self, names: t.Container[str]) -> dict[str, t.Any]:
        values = self._widget.get_state([name for name in self._traits if name in names])
        child_trait = getattr(sys.modules['anywidget'], 'WidgetTrait', ())
        if any(isinstance(trait, child_trait) and values.get(name) for name, trait in self._widget.traits().items()):
            raise ValueError(_CHILD_ERROR)
        return {_PREFIX + name: _to_wire(value) for name, value in values.items()}

    def _update_css(self) -> None:
        self._stylesheets = [str(getattr(self._widget, '_css', ''))]  # type: ignore[misc]
        self.param.trigger('stylesheets')

    def _update_from_widget(self, names: t.Container[str]) -> None:
        # Has Panel call _resync on roots that are being rendered.
        next(_SYNC_CLOCK)
        if '_esm' in names:
            self._update_esm()
        if '_css' in names:
            self._update_css()
        values = self._get_state(names)
        for ref in list(self._models):
            self._send_state(ref, values)

    def _send_state(self, ref: str, values: dict[str, t.Any]) -> None:
        view, (model, _) = state._views.get(ref), self._models.get(ref, (None, None))
        if view is None or model is None or ref in state._fake_roots or _is_destroyed(view[2]):
            return
        # Set directly, as Bokeh would send a patch per trait, and none for 1 and True.
        known = model.data._property_values
        changed = {k: v for k, v in values.items() if not _equal(known.get(k), v)}
        known.update(changed)
        if changed and model.document is not None:
            self._send_event(StateEvent, model=model, data=changed)

    def _resync(self, ref: str, since: int) -> None:
        super()._resync(ref, since)
        self._update_esm()
        self._send_state(ref, self._get_state(self._traits))

    def _save(self, model: Model, data: dict[str, t.Any]) -> None:
        saved = {name: data[_PREFIX + name] for name in self._traits if _PREFIX + name in data}
        model.data._property_values.update({_PREFIX + k: _to_wire(v) for k, v in saved.items()})
        try:
            self._widget.set_state({
                # Custom deserializers can depend on the memoryviews Jupyter passes.
                k: _to_wire(v, memoryview if self._widget.trait_metadata(k, 'from_json') else bytes)
                for k, v in saved.items()
            })
        finally:
            # A value the widget rejects or coerces need not notify.
            self._link.update(self._widget, *saved)

    def _process_event(self, event: Event) -> None:
        if isinstance(event, SaveEvent):
            self._save(event.model, event.data)
        elif isinstance(event, DataEvent):
            self._widget._handle_custom_msg(event.data, [memoryview(b) for b in event.buffers or ()])
        else:
            super()._process_event(event)

    def _server_event(self, doc: Document, event: Event) -> None:
        self._link.arrived.setdefault(doc, deque()).append((self, event))
        super()._server_event(doc, event)

    def _process_bokeh_event(self, doc: Document, event: Event) -> None:
        # Events that wait for other edits can be overtaken, so take the earliest to arrive.
        arrived = self._link.arrived.get(doc)
        component, event = arrived.popleft() if arrived else (self, event)
        super(_WidgetComponent, component)._process_bokeh_event(doc, event)

    def _event_queues(self, event: Event | None) -> dict[Document, deque]:
        return self._link.queues

    def _esm_props(self) -> dict[str, str]:
        esm = str(self._widget._esm)
        if esm.startswith(('http://', 'https://')):
            esm = f'import * as mod from "{esm}"; export default mod.default ?? mod'
        # Naming a bundle keeps the browser from transpiling the source.
        return {'bundle': hashlib.sha256(esm.encode('utf-8')).hexdigest(), 'esm': esm}

    def _render_esm(self, compiled=True, server=False) -> str:  # type: ignore[override]
        return self._esm_props()['esm']

    def _update_esm(self) -> None:
        props = self._esm_props()
        for ref, (model, _) in self._models.copy().items():
            if model.esm != props['esm']:
                self._apply_update({}, dict(props), model, ref)

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        props = super()._get_properties(doc)
        data_model = _data_model(self._traits)
        props.update(_defs=[_Definition(data_model)], data=data_model(**self._get_state(self._traits)))
        # The class name becomes a CSS class, and the widget's CSS may have a rule for its own.
        return {**props, **self._esm_props(), 'class_name': 'AnyWidget', 'trait_prefix': _PREFIX}

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = super()._get_model(doc, root, parent, comm)
        self._register_events('save_event', model=model, doc=doc, comm=comm)
        return model


class AnyWidget(Pane):
    """
    The AnyWidget pane renders `anywidget.AnyWidget` instances without
    `ipywidgets_bokeh`. Their traits are parameters on `component`.

    Reference: https://panel.holoviz.org/reference/panes/AnyWidget.html

    :Example:

    >>> pane = AnyWidget(some_anywidget)
    >>> pn.bind(print, pane.component.param.value, watch=True)
    """

    # A widget with a value is itself a reference to that value.
    object = param.Parameter(default=None, allow_refs=False, doc="The anywidget instance to render.")

    # Below the IPyWidget pane, so that this one has to be used explicitly.
    priority: t.ClassVar[float | bool | None] = 0

    _synced_params: t.ClassVar[list[str]] = []  # type: ignore[misc] # The component syncs them.
    _validate_on_update = True

    def __init__(self, object=None, **params):
        self._component: t.Any = None
        self._rendered: dict[str, Reactive] = {}
        super().__init__(object, **params)
        self._internal_callbacks.append(self.param.watch(
            lambda *events: self._component.param.update({e.name: e.new for e in events}), _LAYOUT_PARAMS
        ))

    @classmethod
    def applies(cls, obj: t.Any) -> float | bool | None:
        return 'anywidget' in sys.modules and isinstance(obj, sys.modules['anywidget'].AnyWidget)

    @property
    def component(self) -> t.Any:
        """A `param.Model` linked to the traits, where e.g. `name` becomes `name_`."""
        return None if self.object is None else _WidgetLink.of(self.object).mirror

    def _check_object_type(self, obj: t.Any, **kwargs: t.Any) -> None:
        if not hasattr(getattr(param, 'Model', None), 'from_traitlets'):
            raise ImportError(f'pn.pane.AnyWidget requires param 2.7 or later, found {param.__version__}.')
        super()._check_object_type(obj)
        # Created here so that an unsupported widget leaves the pane as it was.
        layout = {p: getattr(self, p) for p in _LAYOUT_PARAMS}
        component = Spacer(**layout) if obj is None else _WidgetComponent(obj, **layout)
        if isinstance(self._component, _WidgetComponent):
            _WidgetLink.of(self._component._widget).components.discard(self._component)
        self._component = component

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if root is None:
            return self.get_root(doc, comm)
        if rendered := self._rendered.pop(root.ref['id'], None):
            rendered._cleanup(root)
        self._rendered[root.ref['id']] = self._component
        model = self._component._get_model(doc, root, parent, comm)
        self._models[root.ref['id']] = (model, parent)
        return model

    def _resync(self, ref: str, since: int) -> None:
        super()._resync(ref, since)
        if rendered := self._rendered.get(ref):
            rendered._resync(ref, since)

    def _cleanup(self, root: Model | None = None) -> None:
        if root and (rendered := self._rendered.pop(root.ref['id'], None)):
            rendered._cleanup(root)
        super()._cleanup(root)
