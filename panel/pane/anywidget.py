from __future__ import annotations

import hashlib
import sys
import threading
import typing as t
import weakref

from collections import deque

import param

from ..custom import AnyWidgetComponent
from ..io.state import state
from ..layout.spacer import Spacer
from ..models.esm import DataEvent, ESMEvent
from ..reactive import Reactive
from ..viewable import _SYNC_CLOCK
from .base import Pane

if t.TYPE_CHECKING:
    from bokeh.document import Document
    from bokeh.events import Event
    from bokeh.model import Model

# Loading only sets css_classes, so it doesn't have to be passed on.
_LAYOUT_PARAMS = [p for p in Reactive.param if p not in ('name', 'loading')]
_LOCK = threading.RLock()
_QUEUES: dict[Document, deque] = {}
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
    kinds = [(type(v), getattr(v, 'dtype', None), getattr(v, 'shape', None)) for v in (old, new)]
    if kinds[0] != kinds[1]:
        return False
    elif isinstance(old, dict):
        return old.keys() == new.keys() and all(_equal(v, new[k]) for k, v in old.items())
    elif isinstance(old, list):
        return len(old) == len(new) and all(map(_equal, old, new))
    try:
        same = old == new
        return bool(same.all() if hasattr(same, 'all') else same)
    except Exception:
        return False


def _trait_names(widget: t.Any) -> tuple[str, ...]:
    """The synced traits a widget adds to those every anywidget has."""
    return tuple(sorted(
        name for name, trait in widget.traits(sync=True).items()
        if name not in ('_esm', '_css', '_anywidget_id') and trait.this_class not in sys.modules['anywidget'].AnyWidget.__mro__
    ))


class _WidgetLink:
    """All a widget holds on to: its mirror, and weakly the components rendering it."""

    def __init__(self, widget: t.Any) -> None:
        self.components: weakref.WeakSet[_WidgetComponent] = weakref.WeakSet()
        self.lock = threading.RLock()
        # Held while an event is handled. If two sessions edit a widget at the same
        # time, traitlets skips validators and messages see half of an edit.
        self.event_lock = threading.RLock()
        # The answer expected for the command being handled, and the model that asked.
        self.command: tuple[t.Any, Model | None] = (None, None)
        self.mirror = param.Model.from_traitlets(  # type: ignore[attr-defined]
            widget, include=[name for name in _trait_names(widget) if not name.startswith('_')]
        )
        ref = weakref.ref(widget)

        def send(msg, buffers=None):
            widget = ref()
            type(widget)._send(widget, msg, buffers=buffers)
            if msg.get('method') == 'custom':
                # An observer can send before the other pages have the save it was called for.
                if widget._property_lock and not widget._cross_validation_lock:
                    self.update(widget)
                content = _to_wire(msg['content'])
                answer = isinstance(content, dict) and (content.get('kind'), content.get('id'))
                model = self.command[1] if answer == self.command[0] else None
                for component in list(self.components):
                    component._send_event(ESMEvent, model=model, data={'content': content}, buffers=buffers)
            elif msg.get('method') == 'update':
                self.update(widget, *msg['state'], *(path[0] for path in msg['buffer_paths']))

        # Below Widget.send, which subclasses override or call through super().
        widget._send = send
        widget.observe(self._on_trait)

    def _on_trait(self, change: t.Any) -> None:
        widget = change.owner
        if change.name in widget.keys:
            # Without a kernel ipywidgets doesn't add it. Sent when the hold ends.
            widget._states_to_send.add(change.name) if widget._holding_sync else self.update(widget, change.name)

    def update(self, widget: t.Any, *changed: str) -> None:
        # The property lock has the traits a browser saved together.
        names = {*changed, *(widget._property_lock.keys() - widget._states_to_send)}
        with self.lock:
            for component in list(self.components):
                component._update_from_widget(names)

    @classmethod
    def of(cls, widget: t.Any) -> _WidgetLink:
        with _LOCK:
            return vars(widget).get('_panel_link') or vars(widget).setdefault('_panel_link', cls(widget))


class _WidgetComponent(AnyWidgetComponent):
    """Renders any widget. Panel caches component classes forever, so none are generated."""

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

    @property
    def _stylesheets(self) -> list[str]:  # type: ignore[override]
        return [str(getattr(self._widget, '_css', ''))]

    def _get_state(self, names: t.Container[str]) -> dict[str, t.Any]:
        values = self._widget.get_state([name for name in self._traits if name in names])
        child_trait = getattr(sys.modules['anywidget'], 'WidgetTrait', ())
        if any(isinstance(trait, child_trait) and values.get(name) for name, trait in self._widget.traits().items()):
            raise ValueError(_CHILD_ERROR)
        return {name: _to_wire(value) for name, value in values.items()}

    def _update_from_widget(self, names: t.Container[str], root: str | None = None) -> None:
        # Has Panel call _resync on roots that are being rendered.
        next(_SYNC_CLOCK)
        if '_css' in names:
            self.param.trigger('stylesheets')
        values = self._get_state(names)
        for ref, (model, _) in self._models.copy().items():
            if root not in (None, ref) or self._get_live_view(ref) is None or ref in state._fake_roots:
                continue
            if '_esm' in names and model.esm != (esm := self._esm_props())['esm']:
                self._apply_update({}, esm, model, ref)
            # The model holds what the page has. Edited in place, as Bokeh would send patches
            # out of order with the messages, and none when 1 becomes True.
            changed = {k: v for k, v in values.items() if not _equal(model.traits.get(k), v)}
            model.traits.update(changed)
            if changed and model.document is not None:
                self._send_event(ESMEvent, model=model, data={'state': changed, 'save': getattr(model, '_save', 0)})

    def _update_model(self, events: t.Any, msg: dict[str, t.Any], *args: t.Any) -> None:
        with self._link.lock:
            # The source may have changed, or changed back, while the update was waiting.
            super()._update_model(events, {**msg, **self._esm_props()} if 'esm' in msg else msg, *args)

    def _resync(self, ref: str, since: int) -> None:
        super()._resync(ref, since)
        self._update_from_widget((*self._traits, '_esm'), ref)

    def _process_event(self, event: Event) -> None:
        if not isinstance(event, DataEvent):
            return
        with self._link.event_lock:
            if 'state' in event.data:
                self._save(event.model, **event.data)  # type: ignore[union-attr]
                return
            msg = event.data['content']
            self._link.command = (('anywidget-command-response', msg.get('id') if isinstance(msg, dict) else None), event.model)
            try:
                self._widget._handle_custom_msg(msg, [memoryview(b) for b in event.buffers or ()])
            finally:
                self._link.command = (None, None)

    def _save(self, model: t.Any, state: dict[str, t.Any], save: int) -> None:
        # Keeps the order, as a deserializer can depend on traits set before.
        saved = {k: v for k, v in state.items() if k in self._traits}
        with self._link.lock:
            model.traits.update(_to_wire(saved))
            model._save = save
        try:
            # Custom deserializers can depend on the memoryviews Jupyter passes.
            self._widget.set_state({
                k: _to_wire(v, memoryview if self._widget.trait_metadata(k, 'from_json') else bytes)
                for k, v in saved.items()
            })
        finally:
            # A value the widget rejects or coerces need not notify.
            self._link.update(self._widget, *saved)

    def _server_event(self, doc: Document, event: Event) -> None:
        # On the document, so that events of a closed session go with it.
        vars(doc).setdefault('_anywidget_events', deque()).append((self, event))
        super()._server_event(doc, event)

    def _process_bokeh_event(self, doc: Document, event: Event) -> None:
        # Events that wait for other edits can be overtaken, so take the page's earliest.
        component, event = (vars(doc).get('_anywidget_events') or deque([(self, event)])).popleft()
        super(_WidgetComponent, component)._process_bokeh_event(doc, event)

    def _event_queues(self, event: Event | None) -> dict[Document, deque]:
        return _QUEUES

    def _esm_props(self) -> dict[str, t.Any]:
        esm = str(self._widget._esm)
        if esm.startswith(('http://', 'https://')):
            esm = f'import * as mod from "{esm}"; export default mod.default ?? mod'
        # Naming a bundle keeps the browser from transpiling the source.
        return {'bundle': hashlib.sha256(esm.encode('utf-8')).hexdigest(), 'esm': esm}

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        return {
            **super()._get_properties(doc), **self._esm_props(), 'traits': self._get_state(self._traits),
            'class_name': 'AnyWidget',  # Not the widget's name, its CSS may have a rule for that.
            'data': AnyWidgetComponent._data_model(),  # Bokeh doesn't register private ones.
        }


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

    def _revert_invalid_object(self, event: param.parameterized.Event) -> None:
        try:
            super()._revert_invalid_object(event)
        except Exception:
            # The base only does this for a ValueError, but a serializer can raise anything.
            with param.parameterized.discard_events(self):
                self.object = event.old
            raise

    def _get_model(self, doc, root=None, parent=None, comm=None):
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
