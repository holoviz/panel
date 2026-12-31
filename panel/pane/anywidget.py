from __future__ import annotations

import hashlib
import sys
import threading
import typing as t
import weakref

from functools import partial

import param

from bokeh.core.serialization import Serializable, Serializer

from ..custom import AnyWidgetComponent
from ..layout.spacer import Spacer
from ..models.esm import DataEvent
from ..reactive import Reactive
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
# Keyed weakly by the class of the widget, so that both can be collected.
_COMPONENTS: weakref.WeakKeyDictionary[type, dict[tuple[str, ...], type[_WidgetComponent]]] = weakref.WeakKeyDictionary()

_LOCK = threading.RLock()


def _to_wire(value: t.Any, buffer: type = bytes) -> t.Any:
    """Turns a serialized trait or message into what Jupyter would send."""
    if isinstance(value, str) and value.startswith('IPY_MODEL_'):
        raise ValueError(
            'pn.pane.AnyWidget does not support widgets with child widgets, use pn.pane.IPyWidget.'
        )
    elif isinstance(value, (bytes, bytearray, memoryview)):
        return buffer(value)
    elif isinstance(value, dict):
        return {str(k): _to_wire(v, buffer) for k, v in value.items()}
    elif isinstance(value, (list, tuple)):
        return [_to_wire(v, buffer) for v in value]
    return value


def _equal(old: t.Any, new: t.Any) -> bool:
    try:
        return type(old) is type(new) and bool(old == new)
    except Exception:
        return False


def _trait_names(widget: t.Any) -> tuple[str, ...]:
    """The synced traits a widget adds to those every anywidget has."""
    from anywidget import AnyWidget as Base

    return tuple(sorted(
        name for name, trait in widget.traits(sync=True).items()
        if name not in ('_esm', '_css', '_anywidget_id') and trait.this_class not in Base.__mro__
    ))


class _Definition(Serializable):
    """Defines a data model for pages loaded before it existed. Others already have it."""

    def __init__(self, model: type) -> None:
        self.model = model

    def to_serializable(self, serializer: Serializer) -> t.Any:
        return None if serializer.has_ref(self.model) else serializer.encode(self.model)


class _WidgetLink:
    """All a widget holds on to: its mirror, and weakly the components rendering it."""

    def __init__(self, widget: t.Any) -> None:
        names = _trait_names(widget)
        # Fails for child widgets, which Param can't copy into the mirror.
        _to_wire(widget.get_state(names))
        self.components: weakref.WeakSet[_WidgetComponent] = weakref.WeakSet()
        self.mirror = param.Model.from_traitlets(  # type: ignore[attr-defined]
            widget, include=[name for name in names if not name.startswith('_')]
        )
        ref = weakref.ref(widget)

        def send(msg, buffers=None):
            widget = ref()
            type(widget)._send(widget, msg, buffers=buffers)
            if msg.get('method') == 'custom':
                for component in list(self.components):
                    component.send(_to_wire(msg['content']), buffers)

        # Below Widget.send, which subclasses override or call through super().
        widget._send = send
        widget.observe(self._on_trait)

    def _on_trait(self, change: t.Any) -> None:
        for component in list(self.components):
            component._update_from_widget(change.name)

    @classmethod
    def of(cls, widget: t.Any) -> _WidgetLink:
        with _LOCK:
            if '_panel_link' not in vars(widget):
                vars(widget)['_panel_link'] = cls(widget)
        return widget._panel_link


class _WidgetComponent(AnyWidgetComponent):
    """Renders a widget, with a subclass per widget class declaring its serialized traits."""

    _bundle_path = None
    _model_props = ('bundle',)
    _traits: t.ClassVar[tuple[str, ...]] = ()
    # Panel's caches for these would keep every generated class alive.
    _property_mapping = AnyWidgetComponent._property_mapping

    __abstract = True

    def __init__(self, widget: t.Any, **params: t.Any) -> None:
        self._widget = widget
        super().__init__(**params)
        self._update_css()
        # Subscribed first, so that no change made meanwhile is lost.
        _WidgetLink.of(widget).components.add(self)
        self._update_from_widget(*self._traits)

    @classmethod
    def _from_widget(cls, widget: t.Any, **params: t.Any) -> _WidgetComponent:
        # Each anywidget adds traits to itself, which gives it its own class.
        widget_cls = next(c for c in type(widget).__mro__ if '_anywidget_id' not in vars(c))
        names = _trait_names(widget)
        with _LOCK:
            classes = _COMPONENTS.setdefault(widget_cls, {})
            if names not in classes:
                classes[names] = type(widget_cls.__name__, (cls,), {
                    '_traits': names, **{_PREFIX + name: param.Parameter() for name in names},
                })
        return classes[names](widget, **params)

    def _class_cached(self, key: str, compute: t.Callable[[], t.Any]) -> t.Any:
        return compute()

    def _update_css(self) -> None:
        self._stylesheets = [str(getattr(self._widget, '_css', ''))]  # type: ignore[misc]
        self.param.trigger('stylesheets')

    def _update_from_widget(self, *names: str) -> None:
        if '_esm' in names:
            self._update_esm()
        if '_css' in names:
            self._update_css()
        state = self._widget.get_state([name for name in names if name in self._traits])
        values = {_PREFIX + name: _to_wire(value) for name, value in state.items()}
        self.param.update({k: v for k, v in values.items() if not _equal(getattr(self, k), v)})

    def _process_events(self, events: dict[str, t.Any]) -> None:
        super()._process_events(events)
        state = {}
        for field, value in events.items():
            name = field.removeprefix(_PREFIX)
            # Custom deserializers can depend on the memoryviews Jupyter passes.
            custom = self._widget.trait_metadata(name, 'from_json') is not None
            state[name] = _to_wire(value, memoryview) if custom else value
        try:
            self._widget.set_state(state)
        finally:
            # A value the widget rejects or coerces need not notify.
            self._update_from_widget(*state)

    def _process_event(self, event: Event) -> None:
        if isinstance(event, DataEvent):
            self._widget._handle_custom_msg(event.data, [memoryview(b) for b in event.buffers or ()])
        else:
            super()._process_event(event)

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
        # Becomes a CSS class, and the widget's CSS may have a rule for its name.
        props['_defs'] = [_Definition(self._data_model)]
        return {**props, **self._esm_props(), 'class_name': 'AnyWidget', 'trait_prefix': _PREFIX}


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
        create = Spacer if obj is None else partial(_WidgetComponent._from_widget, obj)
        component = create(**{p: getattr(self, p) for p in _LAYOUT_PARAMS})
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

    def _cleanup(self, root: Model | None = None) -> None:
        if root and (rendered := self._rendered.pop(root.ref['id'], None)):
            rendered._cleanup(root)
        super()._cleanup(root)
