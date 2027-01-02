"""
Declares Syncable and Reactive classes which provides baseclasses
for Panel components which sync their state with one or more bokeh
models rendered on the frontend.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import inspect
import logging
import pathlib
import re
import sys
import textwrap
import threading
import typing as t
import uuid

from collections import (
    Counter, defaultdict, deque, namedtuple,
)
from contextvars import ContextVar
from functools import lru_cache, partial
from html import escape
from pprint import pformat
from types import MappingProxyType
from weakref import WeakKeyDictionary

import jinja2
import numpy as np
import param

from bokeh.core.property.descriptors import UnsetValueError
from bokeh.model import DataModel
from bokeh.model.util import visit_value_and_its_immediate_references
from bokeh.models import ColumnDataSource, ImportedStyleSheet, InlineStyleSheet
from bokeh.util.serialization import convert_datetime_array
from packaging.version import Version
from param.parameterized import (
    ParameterizedMetaclass, Watcher, _syncing, iscoroutinefunction,
    resolve_ref, resolve_value,
)

from .io.document import _is_destroyed, hold, unlocked
from .io.loading import loading_css
from .io.notebook import push, replace_inline_css
from .io.resource_spec import lazy_load_available, resource_spec
from .io.resources import (
    CDN_DIST, get_dist_path, imported_stylesheet, patch_stylesheet,
    process_raw_css, resolve_stylesheet, shared_inline_stylesheet,
    stylesheet_scope, stylesheet_url,
)
from .io.state import set_curdoc, state
from .models.reactive_html import (
    DOMEvent, ReactiveHTML as _BkReactiveHTML, ReactiveHTMLParser,
)
from .util import (
    HTML_SANITIZER, classproperty, edit_readonly, full_groupby,
    thread_local_flag, updating,
)
from .util.checks import import_available
from .util.dataframe import (
    ROW_INDEX, coerce_frame, column_names, column_to_numpy, concat_rows,
    copy_data, has_index, is_indexless, is_missing, patch_rows, set_values,
    to_column_data,
)
from .util.parameters import _init_parameter, watch_ref_weakly, watch_weakly
from .viewable import (
    _SYNC_CLOCK, Child, Children, Layoutable, Renderable, Viewable,
)

if t.TYPE_CHECKING:
    from collections.abc import (
        Callable, Iterable, Mapping, Sequence,
    )

    import pandas as pd

    from bokeh.document import Document
    from bokeh.events import Event
    from bokeh.model import Model, ModelEvent
    from bokeh.models.sources import DataDict, Patches
    from pandas.api.extensions import ExtensionArray
    from pyviz_comms import Comm

    from .layout.base import Panel as BasePanel
    from .links import Callback, JSLinkTarget, Link

    TData: t.TypeAlias = pd.DataFrame | DataDict
    TDataColumn: t.TypeAlias = np.ndarray | pd.Series | pd.Index | ExtensionArray | Sequence[t.Any]

log = logging.getLogger('panel.reactive')

T = t.TypeVar('T')

_fields = tuple(Watcher._fields+('target', 'links', 'transformed', 'bidirectional_watcher'))
LinkWatcher: tuple = namedtuple("Watcher", _fields) # type: ignore

# Parameter lists derived per Syncable subclass, see Syncable._class_cached
_CLASS_PARAM_CACHE: dict[tuple[type, str], tuple[int, t.Any]] = {}

# Literal default values per bokeh model class, see drop_default_properties
_BOKEH_DEFAULTS: dict[type[Model], dict[str, t.Any]] = {}

_IMMUTABLE_TYPES = (bool, int, float, str, tuple)

# Properties per bokeh model class whose type can hold a model reference
_REF_PROPERTIES: WeakKeyDictionary[type[Model], tuple[str, ...]] = WeakKeyDictionary()

# Serializes queueing frontend changes in Syncable._events with handing
# them over for processing, which can happen on another thread.
_EVENTS_LOCK = threading.Lock()

# Frontend changes being processed by the current call stack, keyed by
# (id(component), Document). Kept in a ContextVar since several threads
# can process changes of a shared component for the same Document.
_IN_PROCESS_EVENTS: ContextVar[Mapping[tuple[int, Document], dict[str, t.Any]]] = ContextVar(
    '_IN_PROCESS_EVENTS', default=MappingProxyType({})
)

_NO_EVENT = object()
_NO_EVENTS: Mapping[str, t.Any] = MappingProxyType({})


def _repeat_slice_scalars(patch: Patches, data: Mapping[str, t.Any]) -> Patches:
    """
    Bokeh >= 3.11 requires one value per row of a slice patch, so a
    scalar assigned to a slice has to be repeated.
    """
    return {
        column: [
            (index, [value] * len(range(*index.indices(len(data[column])))))
            if isinstance(index, slice) and column in data
            and (isinstance(value, (str, bytes)) or not hasattr(value, '__len__'))
            else (index, value)
            for index, value in column_patches
        ]
        for column, column_patches in patch.items()
    }


def _ref_properties(model_type: type[Model]) -> tuple[str, ...]:
    props = _REF_PROPERTIES.get(model_type)
    if props is None:
        _REF_PROPERTIES[model_type] = props = tuple(
            name for name in model_type.properties()
            if model_type.lookup(name).has_ref
        )
    return props


def _reference_values(model: Model) -> list[t.Any]:
    """
    Returns the values of a model that may hold references to other
    models, i.e. what properties_with_values(include_defaults=False)
    returns for the properties whose type can hold a reference, without
    querying all properties.
    """
    set_values = model._property_values
    unstable = model._unstable_default_values
    return [
        set_values[attr] if attr in set_values else unstable[attr]
        for attr in _ref_properties(type(model))
        if attr in set_values or attr in unstable
    ]


def _bokeh_defaults(model_type: type[Model]) -> dict[str, t.Any]:
    defaults = _BOKEH_DEFAULTS.get(model_type)
    if defaults is not None:
        return defaults
    defaults = {}
    overridden = model_type._overridden_defaults()
    for name, prop in model_type.properties(_with_props=True).items():
        # Callable defaults are generated per model and cannot be compared against
        if prop.readonly or callable(overridden.get(name, prop._default)):
            continue
        try:
            default = model_type.lookup(name).class_default(model_type)
        except Exception:
            continue
        if default is None or isinstance(default, _IMMUTABLE_TYPES):
            defaults[name] = default
        # Empty containers are the only mutable defaults that can be
        # compared against unambiguously; bokeh wraps them in its own
        # list and dict subclasses which must not affect the type check.
        elif isinstance(default, (list, dict)) and not default:
            defaults[name] = [] if isinstance(default, list) else {}
    _BOKEH_DEFAULTS[model_type] = defaults
    return defaults


def drop_default_properties(model_type: type[Model], properties: dict[str, t.Any]) -> dict[str, t.Any]:
    """
    Drops properties whose value equals the literal default of the
    bokeh model class. Bokeh neither stores nor serializes such values
    but validating them against the default on every model is costly,
    so this should be applied right before a model is constructed.
    Updates to existing models must not be filtered since resetting a
    property to its default has to reach the frontend.
    """
    defaults = _bokeh_defaults(model_type)
    filtered = {}
    for name, value in properties.items():
        if name in defaults:
            default = defaults[name]
            try:
                if value is default or (type(value) is type(default) and value == default):
                    continue
            except Exception:
                pass
        filtered[name] = value
    return filtered


def _on_change(model: Model, attr: str, callback: Callable[..., None]) -> None:
    """
    Registers a property change callback on a model. Bokeh's on_change
    inspects the signature of the callback on every registration,
    which dominates model creation when many properties are linked, so
    the callback is appended directly when the property is known to exist.
    """
    callbacks = getattr(model, '_callbacks', None)
    if callbacks is None or attr not in model.properties():
        model.on_change(attr, callback)
        return
    attr_callbacks = callbacks.setdefault(attr, [])
    if callback not in attr_callbacks:
        attr_callbacks.append(callback)


def _on_event(model: Model, events: Sequence[str], callback: Callable[[Event], None]) -> None:
    """
    Registers an event callback on a model. Like on_change, bokeh's
    on_event inspects the signature of the callback on every
    registration, so the callback, which is known to accept the event,
    is appended directly, subscribing the model to the events as
    bokeh does.
    """
    event_callbacks = getattr(model, '_event_callbacks', None)
    if event_callbacks is None:
        for event in events:
            model.on_event(event, callback)
        return
    for event in events:
        event_callbacks.setdefault(event, []).append(callback)
    model.subscribed_events.update(events)


class _PendingEvents(WeakKeyDictionary['Document', dict[str, t.Any]]):

    def __reduce__(self):
        # Session callbacks and their pending edits do not survive pickling.
        return type(self), ()


class Syncable(Renderable):
    """
    Syncable is an extension of the Renderable object which can not
    only render to a bokeh model but also sync the parameters on the
    object with the properties on the model.

    In order to bi-directionally link parameters with bokeh model
    instances the _link_params and _link_props methods define
    callbacks triggered when either the parameter or bokeh property
    values change. Since there may not be a 1-to-1 mapping between
    parameter and the model property the _process_property_change and
    _process_param_change may be overridden to apply any necessary
    transformations.
    """

    # Timeout if a notebook comm message is swallowed
    _timeout: t.ClassVar[int] = 20000

    # Timeout (in ms) before the first frontend change event is processed,
    # giving further changes sent shortly after a chance to be batched.
    # BokehJS already batches the changes made in one tick per message so
    # this mostly adds latency; subclasses may override it.
    _debounce: t.ClassVar[int] = 20

    # Property changes which should not be debounced
    _priority_changes: t.ClassVar[list[str]] = []

    # Any parameters that require manual updates handling for the models
    # e.g. parameters which affect some sub-model
    _manual_params: t.ClassVar[list[str]] = []

    # Mapping from parameter name to bokeh model property name
    _rename: t.ClassVar[Mapping[str, str | None]] = {}

    # Allows defining a mapping from model property name to a JS code
    # snippet that transforms the object before serialization
    _js_transforms: t.ClassVar[Mapping[str, str]] = {}

    # Transforms from input value to bokeh property value
    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {}
    _target_transforms: t.ClassVar[Mapping[str, str | None]] = {}

    # A list of stylesheets specified as paths relative to the
    # panel/dist directory
    _stylesheets: t.ClassVar[list[str]] = []

    # Property changes that should not trigger busy indicator
    _busy__ignore: t.ClassVar[list[str]] = []

    # Useful when updating model properties which trigger potentially
    # recursive events
    _updating = thread_local_flag()

    __abstract = True

    def __init__(self, **params):
        self._themer = None
        super().__init__(**params)

        # A widget can lose its last model during a move within a live session.
        self._events = _PendingEvents()

        # Model properties per root ref last changed from Python rather
        # than from the frontend
        self._python_changed: dict[str, set[str]] = {}

        # Any watchers associated with links between two objects
        self._links = []
        self._link_params()

        # A dictionary of bokeh property changes being processed
        self._changing = {}

        # The _SYNC_CLOCK value and thread of the last change of each
        # parameter applied to the models
        self._sync_versions: dict[str, tuple[int, int]] = {}
        self._pending_objects: dict[str, t.Any] = {}

        # Whether the component is watching the stylesheets
        self._watching_stylesheets = False

        # Sets up watchers to process manual updates to models
        if self._manual_params:
            self._internal_callbacks.append(
                self.param.watch(self._update_manual, self._manual_params)
            )

    @property
    def _in_process__events(self) -> dict[Document, dict[str, t.Any]]:
        """
        The frontend changes per Document that the current call stack
        is processing for this component.
        """
        frames = _IN_PROCESS_EVENTS.get()
        if not frames:
            return {}
        oid = id(self)
        return {doc: events for (fid, doc), events in frames.items() if fid == oid}

    #----------------------------------------------------------------
    # Model API
    #----------------------------------------------------------------

    @classproperty
    @lru_cache(maxsize=None)  # noqa: B019 (cls is not an instance)
    def _property_mapping(cls):
        rename = {}
        for scls in cls.__mro__[::-1]:
            if issubclass(scls, Syncable):
                rename.update(scls._rename)
        return rename

    def _class_cached(self, key: str, compute: Callable[[], T]) -> T:
        """
        Caches a value derived from the class-level parameters, e.g.
        the synced or linkable parameters, keyed by the concrete type.
        Parameters may be added to a class at runtime, so the entry is
        recomputed whenever the number of class parameters changes.
        """
        cls = type(self)
        nparams = len(cls.param.objects(instance=False))
        cached = _CLASS_PARAM_CACHE.get((cls, key))
        if cached is not None and cached[0] == nparams:
            return cached[1]
        value = compute()
        _CLASS_PARAM_CACHE[(cls, key)] = (nparams, value)
        return value

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        return self._class_cached('linked_properties', lambda: tuple(
            self._property_mapping.get(p, p) for p in self.param
            if p not in Viewable.param and self._property_mapping.get(p, p) is not None
        ))

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        return self._process_param_change(self._init_params())

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        """
        Transform bokeh model property changes into parameter updates.
        Should be overridden to provide appropriate mapping between
        parameter value and bokeh model change. By default uses the
        _rename class level attribute to map between parameter and
        property names.
        """
        inverted = {v: k for k, v in self._property_mapping.items()}
        return {inverted.get(k, k): v for k, v in props.items()}

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        """
        Transform parameter changes into bokeh model property updates.
        Should be overridden to provide appropriate mapping between
        parameter value and bokeh model change. By default uses the
        _rename class level attribute to map between parameter and
        property names.
        """
        properties = {
            self._property_mapping.get(k) or k: v for k, v in params.items()
            if self._property_mapping.get(k, False) is not None and
            k not in self._manual_params
        }
        if 'sizing_mode' in properties:
            sm = properties['sizing_mode']
            if sm and ('width' in sm or 'both' in sm) and self.min_width is None:
                properties['min_width'] = 0
            if sm and ('height' in sm or 'both' in sm) and self.min_height is None:
                properties['min_height'] = 0
        if 'width' in properties and self.sizing_mode is None:
            properties['min_width'] = properties['width']
        if 'height' in properties and self.sizing_mode is None:
            properties['min_height'] = properties['height']
        if 'stylesheets' in properties:
            from .config import config
            design = getattr(self, '_design', None)
            spinner_css = design.loading_css() if design else loading_css()
            stylesheets = [spinner_css, f'{get_dist_path()}css/loading.css']
            stylesheets += process_raw_css(config.raw_css)
            stylesheets += config.css_files
            stylesheets += [
                resolve_stylesheet(self, css_file, '_stylesheets')
                for css_file in self._stylesheets
            ]
            stylesheets += properties['stylesheets']
            wrapped = []
            for stylesheet in stylesheets:
                if not stylesheet:
                    continue
                if isinstance(stylesheet, str) and (stylesheet.split('?')[0].endswith('.css') or stylesheet.startswith('http')):
                    stylesheet = imported_stylesheet(stylesheet)
                wrapped.append(stylesheet)
            properties['stylesheets'] = wrapped
        return properties

    @property
    def _linkable_params(self) -> list[str]:
        """
        Parameters that can be linked in JavaScript via source transforms.
        """
        return self._class_cached('linkable_params', lambda: [
            p for p in self._synced_params if self._property_mapping.get(p, False) is not None
            and self._source_transforms.get(p, False) is not None and
            p not in ('design', 'stylesheets')
        ])

    @property
    def _synced_params(self) -> list[str]:
        """
        Parameters which are synced with properties using transforms
        applied in the _process_param_change method.
        """
        def compute():
            ignored = self._manual_params + ['default_layout', 'loading', 'background']
            return [p for p in self.param if p not in ignored]
        return self._class_cached('synced_params', compute)

    def _init_params(self) -> dict[str, t.Any]:
        params = {}
        for p in self._synced_params:
            v = getattr(self, p)
            if v is not None:
                params[p] = v
        return params

    def _link_params(self) -> None:
        params = self._synced_params
        if params:
            watcher = self.param.watch(self._param_change, params)
            self._internal_callbacks.append(watcher)

    def _link_props(
        self, model: Model | DataModel, properties: Sequence[str] | Sequence[tuple[str, str]],
        doc: Document, root: Model, comm: Comm | None = None
    ) -> None:
        from .config import config
        if config.embed:
            return
        ref = root.ref['id']

        # A newly built model hasn't seen the pending edits, so they aren't echoes.
        if self._events:
            with _EVENTS_LOCK:
                if pending := self._events.get(doc):
                    self._python_changed.setdefault(ref, set()).update(pending)

        # One callback per subpath is shared by all its properties
        callbacks: dict[str | None, Callable[..., None]] = {}
        for p in properties:
            if isinstance(p, tuple):
                _, p = p
            m = model
            if '.' in p:
                *parts, p = p.split('.')
                for sp in parts:
                    m = getattr(m, sp)
                subpath = '.'.join(parts)
            else:
                subpath = None
            callback = callbacks.get(subpath)
            if callback is None:
                if comm:
                    callback = partial(self._comm_change, doc, ref, comm, subpath)
                else:
                    callback = partial(self._server_change, doc, ref, subpath)
                callbacks[subpath] = callback
            _on_change(m, p, callback)

    def _manual_update(
        self, events: tuple[param.parameterized.Event, ...], model: Model, doc: Document,
        root: Model, parent: Model | None, comm: Comm | None
    ) -> None:
        """
        Method for handling any manual update events, i.e. events triggered
        by changes in the manual params.
        """

    def _stamp_sync(self, events: Iterable[param.parameterized.Event]) -> None:
        stamp = (next(_SYNC_CLOCK), threading.get_ident())
        versions = self._sync_versions
        for event in events:
            versions[event.name] = stamp

    def _update_manual(self, *events: param.parameterized.Event) -> None:
        self._stamp_sync(events)
        for ref, (model, parent) in self._models.copy().items():
            self._apply_manual_update(events, ref, model, parent)

    def _apply_manual_update(
        self, events: tuple[param.parameterized.Event, ...], ref: str,
        model: Model, parent: Model | None
    ) -> None:
        view = state._views.get(ref)
        if view is None or ref in state._fake_roots:
            return
        viewable, root, doc, comm = view
        if comm or state._unblocked(doc):
            with unlocked():
                self._manual_update(events, model, doc, root, parent, comm)
            if comm and 'embedded' not in root.tags:
                push(doc, comm)
        else:
            cb = partial(self._manual_update, events, model, doc, root, parent, comm)
            if doc.session_context:
                with set_curdoc(doc):
                    state.execute(cb, schedule=True)
            else:
                cb()

    def _resync(self, ref: str, since: int) -> None:
        versions = self._sync_versions
        old_objects = self._pending_objects.pop(ref, None)
        rendered = self._models.get(ref)
        if not versions or rendered is None:
            return
        # Changes made by the rendering thread itself, e.g. by hooks
        # run during the render, are not changes the render missed
        ident = threading.get_ident()
        changed = [
            name for name, (version, thread) in versions.copy().items()
            if version > since and thread != ident
        ]
        if not changed:
            return
        model, parent = rendered
        events = {
            name: param.parameterized.Event(
                what='value', name=name, obj=self, cls=type(self),
                old=getattr(self, name), new=getattr(self, name), type='changed'
            ) for name in changed
        }
        if old_objects is not None and 'objects' in events:
            events['objects'] = events['objects']._replace(old=old_objects)
        manual = tuple(e for e in events.values() if e.name in self._manual_params)
        if manual:
            self._apply_manual_update(manual, ref, model, parent)
        synced = self._synced_params
        events = {name: event for name, event in events.items() if name in synced}
        if not events:
            return
        view = state._views.get(ref)
        doc = model.document if view is None else view[2]
        with set_curdoc(doc), stylesheet_scope(doc):
            properties = self._update_properties(*events.values(), doc=doc)
        if properties:
            self._apply_update(events, properties, model, ref)

    def _scheduled_update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None,
        curdoc_events: dict[str, t.Any]
    ) -> None:
        if _is_destroyed(doc):
            return
        if not curdoc_events:
            self._update_model(events, msg, root, model, doc, comm)
            return
        token = _IN_PROCESS_EVENTS.set({**_IN_PROCESS_EVENTS.get(), (id(self), doc): curdoc_events})
        try:
            self._update_model(events, msg, root, model, doc, comm)
        finally:
            _IN_PROCESS_EVENTS.reset(token)

    def _apply_update(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        model: Model, ref: str
    ) -> bool:
        view = state._views.get(ref)
        if ref in state._fake_roots:
            return True
        if view is None:
            if 'objects' in events:
                # Resync needs the original children to release models removed during rendering.
                self._pending_objects.setdefault(ref, events['objects'].old)
                if ref not in self._models:
                    self._pending_objects.pop(ref, None)
            return True
        viewable, root, doc, comm = view
        # bokeh destroys the Document, clearing its models, before Panel's
        # session_destroyed callbacks drop the views, so watchers firing in
        # between must not touch the models.
        if _is_destroyed(doc):
            return True
        if isinstance(self, Reactive):
            self._resolve_stylesheets(msg, doc)
        if comm or not doc.session_context or state._unblocked(doc):
            with unlocked():
                self._update_model(events, msg, root, model, doc, comm)
            if comm and 'embedded' not in root.tags:
                push(doc, comm)
            return True
        else:
            frames = _IN_PROCESS_EVENTS.get()
            curdoc_events = dict(frames.get((id(self), doc), {})) if frames else {}
            cb = partial(self._scheduled_update_model, events, msg, root, model, doc, comm, curdoc_events)
            with set_curdoc(doc):
                state.execute(cb, schedule=True)
            return False

    def _filter_model_echoes(self, msg: dict[str, t.Any], ref: str, doc: Document) -> None:
        frames = _IN_PROCESS_EVENTS.get()
        curdoc_events = frames.get((id(self), doc), _NO_EVENTS) if frames else _NO_EVENTS
        pending = self._events.get(doc) if self._events else None
        python_changed = self._python_changed.get(ref)
        if not curdoc_events and not pending:
            return
        for attr, value in msg.copy().items():
            if (attr in curdoc_events and value is curdoc_events[attr] and
                not (python_changed and attr in python_changed)):
                # Do not apply change that originated directly from
                # the frontend since this may cause boomerang if a
                # new property value is already in-flight. Unless the
                # model was updated from Python since, e.g. by another
                # session sharing this component.
                del msg[attr]
                continue
            elif pending and attr in pending:
                # Compare against the last frontend-originated value
                # to distinguish a boomerang echo from a newer Python
                # update. Matching values are dropped; differing
                # values fall through so the Python update wins.
                with _EVENTS_LOCK:
                    # The changes may have been handed over for
                    # processing since they were looked up
                    pending = self._events.get(doc)
                    frontend_value = pending.pop(attr, _NO_EVENT) if pending else _NO_EVENT
                try:
                    is_boomerang = frontend_value is not _NO_EVENT and bool(value == frontend_value)
                except Exception:
                    is_boomerang = value is frontend_value
                if is_boomerang:
                    del msg[attr]

    def _update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None
    ) -> None:
        ref = root.ref['id']
        self._changing[ref] = attrs = []
        self._filter_model_echoes(msg, ref, doc)
        for attr, value in msg.items():
            # Bokeh raises UnsetValueError if the value is Undefined.
            try:
                model_val = getattr(model, attr)
            except UnsetValueError:
                attrs.append(attr)
                continue
            if not model.lookup(attr).property.matches(model_val, value):
                attrs.append(attr)
            elif attr == 'data' and isinstance(model, ColumnDataSource) and model.document is not None:
                # Bokeh notifies on every data assignment to a source in a
                # document, so an unchanged value still echoes back as a change.
                attrs.append(attr)

        if attrs:
            self._python_changed.setdefault(ref, set()).update(attrs)
        try:
            model.update(**msg)
        finally:
            changing = [
                attr for attr in self._changing.get(ref, [])
                if attr not in attrs
            ]
            if changing:
                self._changing[ref] = changing
            elif ref in self._changing:
                del self._changing[ref]

    def _cleanup_model_callbacks(self, model: Model, ref: str) -> None:
        model._callbacks = {}
        model._event_callbacks = defaultdict(list)

    def _cleanup(self, root: Model | None = None) -> None:
        super()._cleanup(root)
        if root is None:
            return
        ref = root.ref['id']
        self._python_changed.pop(ref, None)
        if ref in self._models:
            model, _ = self._models.pop(ref, None)
            self._cleanup_model_callbacks(model, ref)
        self._pending_objects.pop(ref, None)
        if not self._models and self._watching_stylesheets:
            self._watching_stylesheets.set()
            if self._watching_stylesheets in state._watch_events:
                state._watch_events.remove(self._watching_stylesheets)
            self._watching_stylesheets = False
        comm, client_comm = self._comms.pop(ref, (None, None))
        if comm:
            try:
                comm.close()
            except Exception:
                pass
        if client_comm:
            try:
                client_comm.close()
            except Exception:
                pass

    def _update_properties(
        self, *events: param.parameterized.Event, doc: Document
    ) -> dict[str, t.Any]:
        changes = {event.name: event.new for event in events}
        return self._process_param_change(changes)

    def _setup_autoreload(self):
        from .config import config
        paths = [sts for sts in self._stylesheets if isinstance(sts, pathlib.PurePath)]
        if (self._watching_stylesheets or not (config.autoreload and paths and import_available('watchfiles'))):
            return
        self._watching_stylesheets = event = asyncio.Event()
        state._watch_events.append(event)
        state.execute(self._watch_stylesheets)

    async def _watch_stylesheets(self):
        import watchfiles
        base_dir = pathlib.Path(inspect.getfile(type(self))).parent
        paths = []
        for sts in self._stylesheets:
            if isinstance(sts, pathlib.PurePath):
                if not sts.absolute().is_file():
                    sts = base_dir / sts
                if sts.is_file():
                    paths.append(sts)
        async for _ in watchfiles.awatch(*paths, stop_event=self._watching_stylesheets):
            self.param.trigger('stylesheets')

    def _param_change(self, *events: param.parameterized.Event) -> None:
        self._stamp_sync(events)
        named_events = {event.name: event for event in events}
        for ref, (model, _) in self._models.copy().items():
            # Resolve the design and config of the session the model was
            # rendered in, not the session that triggered the change.
            view = state._views.get(ref)
            doc = model.document if view is None else view[2]
            with set_curdoc(doc), stylesheet_scope(doc):
                properties = self._update_properties(*events, doc=doc)
            if not properties:
                continue
            self._apply_update(named_events, properties, model, ref)

    def _process_events(self, events: dict[str, t.Any]) -> None:
        self._log('received events %s', events)
        # Property converters can consume entries before raising.
        redacted = self._log_redacted and self._redacted_keys(events)
        busy_event_id = None
        if any(e for e in events if e not in self._busy__ignore):
            busy_event_id = f'events-{uuid.uuid4().hex}'
            state._add_busy_event(busy_event_id)
        token = None
        try:
            params = {}
            doc = state.curdoc
            if events and doc:
                frame = dict(events)
                token = _IN_PROCESS_EVENTS.set({**_IN_PROCESS_EVENTS.get(), (id(self), doc): frame})
            params = self._process_property_change(events)
            with edit_readonly(self):
                self_params = {k: v for k, v in params.items() if '.' not in k}
                with _syncing(self, list(self_params)):
                    self.param.update(**self_params)
            for k, v in params.items():
                if '.' not in k:
                    continue
                *subpath, p = k.split('.')
                obj = self
                for sp in subpath:
                    obj = getattr(obj, sp)
                with edit_readonly(obj):
                    with _syncing(obj, [p]):
                        obj.param.update(**{p: v})
        except Exception as e:
            msg = f'Callback failed for object named {self.name!r}'
            if params:
                label = 'property' if len(params) == 1 else 'properties'
                msg += f' changing {label} {pformat(self._redact(params))}'
            if redacted or self._redacted_keys(params):
                # Outer handlers may log the exception, including its cause.
                msg += f'\n{type(e).__name__} (details withheld, the update contains redacted values)'
                log.error(msg)
                raise RuntimeError(msg) from None
            log.exception(msg)
            raise
        finally:
            if token is not None:
                # Contexts copied in the meantime, e.g. by tasks started
                # from watchers, must not treat these changes as in process
                frame.clear()
                _IN_PROCESS_EVENTS.reset(token)
            self._log('finished processing events %s', events)
            if busy_event_id is not None:
                state._remove_busy_event(busy_event_id)

    def _process_bokeh_event(self, doc: Document, event: Event) -> None:
        with set_curdoc(doc):
            self._log('received bokeh event %s', event)
            busy_event_id = f'bokeh-events-{uuid.uuid4().hex}'
            state._add_busy_event(busy_event_id)
            try:
                self._process_event(event)
            finally:
                self._log('finished processing bokeh event %s', event)
                state._remove_busy_event(busy_event_id)

    def _event_queues(self, event: Event | None) -> dict[Document, deque] | None:
        return None

    def _submit_events(self, doc: Document, event: Event | None = None, comm: Comm | None = None) -> None:
        if event is not None:
            callback = partial(self._process_bokeh_event, doc, event)
        elif comm is not None:
            callback = partial(self._schedule_change, doc, comm)
        else:
            callback = partial(self._change_event, doc)

        queues = self._event_queues(event)
        if queues is not None:
            with _EVENTS_LOCK:
                if event is None:
                    # Later edits must not be folded into an earlier queued change.
                    callback = partial(callback, self._events.pop(doc, {}))
                queue = queues.setdefault(doc, deque())
                queue.append(callback)
                if len(queue) > 1:
                    return
        self._submit_callback(doc, callback, queues)

    def _submit_callback(self, doc: Document, callback: Callable[[], None], queues: dict[Document, deque] | None) -> None:
        pool = state._thread_pool
        try:
            if pool is None:
                raise RuntimeError('The thread pool was shut down before the event could be submitted.')
            future = pool.submit(callback)
        except RuntimeError:
            # No future will advance the queue after a rejected submission.
            if queues is not None:
                with _EVENTS_LOCK:
                    del queues[doc]
            raise
        future.add_done_callback(partial(state._handle_future_exception, doc=doc))
        if queues is not None:
            future.add_done_callback(partial(self._advance_events, doc, queues))

    def _advance_events(self, doc: Document, queues: dict[Document, deque], future) -> None:
        with _EVENTS_LOCK:
            queue = queues[doc]
            queue.popleft()
            if not queue:
                del queues[doc]
                return
            callback = queue[0]
        self._submit_callback(doc, callback, queues)

    async def _change_coroutine(self, doc: Document, event_id: str | None = None) -> None:
        if event_id is not None:
            # Determine if change event was already processed
            callbacks = state._change_callbacks.get(doc, {})
            if event_id not in callbacks:
                return
            del callbacks[event_id]
            if not callbacks and doc in state._change_callbacks:
                del state._change_callbacks[doc]

        if state._thread_pool:
            self._submit_events(doc)
        else:
            with set_curdoc(doc):
                try:
                    self._change_event(doc)
                except Exception as e:
                    state._handle_exception(e)

    async def _event_coroutine(self, doc: Document, event: Event) -> None:
        callbacks = state._change_callbacks.get(doc, {})
        for cb in list(callbacks.values()):
            await cb()

        if state._thread_pool:
            self._submit_events(doc, event)
        else:
            # This coroutine runs on the event loop, so processing the event
            # here would block it until a sync callback returns, holding back
            # any update the callback makes. A locked next-tick callback runs
            # on a worker thread instead, like events processed directly.
            doc.add_next_tick_callback(
                state._handle_exception_wrapper(partial(self._process_bokeh_event, doc, event), doc)
            )

    def _change_event(self, doc: Document, events: dict[str, t.Any] | None = None) -> None:
        with state._startup_change_lock(doc, self), set_curdoc(doc):
            if events is None:
                with _EVENTS_LOCK:
                    events = self._events.pop(doc, {})
            if events:
                self._process_events(events)

    def _schedule_change(self, doc: Document, comm: Comm | None, events: dict[str, t.Any] | None = None) -> None:
        with hold(doc, comm=comm):
            self._change_event(doc, events)

    def _comm_change(
        self, doc: Document, ref: str, comm: Comm | None, subpath: str | None,
        attr: str, old: t.Any, new: t.Any
    ) -> None:
        if subpath:
            attr = f'{subpath}.{attr}'
        if attr in self._changing.get(ref, []):
            self._changing[ref].remove(attr)
            return
        if python_changed := self._python_changed.get(ref):
            python_changed.discard(attr)

        with _EVENTS_LOCK:
            self._events.setdefault(doc, {})[attr] = new
        if state._thread_pool:
            self._submit_events(doc, comm=comm)
        else:
            try:
                self._schedule_change(doc, comm)
            except Exception as e:
                state._handle_exception(e)

    def _comm_event(self, doc: Document, event: Event) -> None:
        if state._thread_pool:
            self._submit_events(doc, event)
        else:
            try:
                self._process_bokeh_event(doc, event)
            except Exception as e:
                state._handle_exception(e)

    def _register_events(self, *event_names: str, model: Model, doc: Document, comm: Comm | None) -> None:
        method = self._comm_event if comm else self._server_event
        _on_event(model, event_names, partial(method, doc))

    def _server_event(self, doc: Document, event: Event) -> None:
        if doc.session_context and (not state._unblocked(doc) or doc in state._change_callbacks):
            cb = partial(self._event_coroutine, doc, event)
            with set_curdoc(doc):
                state.execute(cb, schedule=True)
        else:
            self._comm_event(doc, event)

    def _server_change(
        self, doc: Document, ref: str, subpath: str | None, attr: str,
        old: t.Any, new: t.Any
    ) -> None:
        if subpath:
            attr = f'{subpath}.{attr}'
        if attr in self._changing.get(ref, []):
            self._changing[ref].remove(attr)
            return
        if python_changed := self._python_changed.get(ref):
            python_changed.discard(attr)

        with _EVENTS_LOCK:
            pending = self._events.get(doc)
            if pending:
                # A change event is already scheduled for this Document
                pending[attr] = new
                return
            self._events[doc] = {attr: new}

        if doc.session_context:
            event_id = uuid.uuid4().hex
            cb = partial(self._change_coroutine, doc, event_id=event_id)
            if doc in state._change_callbacks:
                state._change_callbacks[doc][event_id] = cb
            else:
                state._change_callbacks[doc] = {event_id: cb}
            if attr in self._priority_changes:
                with set_curdoc(doc):
                    state.execute(cb, schedule=True)
            else:
                doc.add_timeout_callback(cb, self._debounce) # type: ignore
        else:
            try:
                self._change_event(doc)
            except Exception as e:
                state._handle_exception(e)


class Reactive(Syncable, Viewable):
    """
    Reactive is a Viewable object that also supports syncing between
    the objects parameters and the underlying bokeh model either via
    the defined pyviz_comms.Comm type or using bokeh server.

    In addition it defines various methods which make it easy to link
    the parameters to other objects.
    """

    # Parameter values which should not be treated like references
    _ignored_refs: t.ClassVar[tuple[str,...]] = ()

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'design': None, 'loading': None
    }

    # Parameters rendered into the model's stylesheets, so a change to
    # any of them has to resend the design's stylesheets too
    _stylesheet_params: t.ClassVar[tuple[str, ...]] = ('stylesheets',)

    __abstract = True

    def __init__(self, refs=None, **params):
        cls = type(self)
        pobjs = cls.param.objects(False)
        # Class Parameters are shared by all instances so refs only have to
        # be enabled once per class; the count catches Parameters added to
        # the class afterwards via cls.param.add_parameter.
        count, readonly = cls.__dict__.get('_refs_enabled', (None, ()))
        if count != len(pobjs):
            no_refs = cls._param__private.explicit_no_refs
            readonly = []
            for name, pobj in pobjs.items():
                if name not in no_refs and not isinstance(pobj, Child):
                    pobj.allow_refs = True
                if pobj.readonly:
                    readonly.append((name, pobj))
            cls._refs_enabled = (len(pobjs), readonly)

        # edit_readonly may have made copies before references were enabled.
        private = self.__dict__.get('_param__private')
        if private is not None:
            for name, pobj in private.params.items():
                pobj.allow_refs = pobjs[name].allow_refs
        # Material components edit existing parameters in on_init callbacks.
        for name, pobj in readonly:
            _init_parameter(self, name, pobj)

        if refs is not None:
            self._refs = refs
            if iscoroutinefunction(refs):
                param.parameterized.async_executor(self._async_refs)
            else:
                params.update(resolve_value(self._refs))
            if hasattr(param.parameterized, 'watch_ref'):
                watch_ref_weakly(self._refs, self._sync_refs)
            else:
                for _, group in full_groupby(resolve_ref(self._refs), lambda p: id(p.owner)):
                    watch_weakly(group[0].owner, self._sync_refs, [p.name for p in group])
        super().__init__(**params)

    def _sync_refs(self, *_):
        resolved = resolve_value(self._refs)
        self.param.update(resolved)

    async def _async_refs(self, *_):
        resolved = resolve_value(self._refs)
        if inspect.isasyncgenfunction(self._refs):
            async for val in resolved:
                self.param.update(val)
        else:
            self.param.update(await resolved)

    #----------------------------------------------------------------
    # Private API
    #----------------------------------------------------------------

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        design = self._design
        params: dict[str, t.Any] = design.params(self, doc)[0] if design else {}
        for k, v in self._init_params().items():
            if k in ('stylesheets', 'tags') and k in params:
                params[k] = v = params[k] + v
            elif k not in params or self.param[k].default is not v:
                params[k] = v
        with stylesheet_scope(doc):
            properties = self._process_param_change(params)
        self._resolve_stylesheets(properties, doc)
        return properties

    def _resolve_stylesheets(self, properties: dict[str, t.Any], doc: Document | None) -> None:
        if 'stylesheets' not in properties:
            return
        loading_cache: dict[str, InlineStyleSheet] | None = None
        spinner_css: str | None = None
        if doc:
            state._stylesheets[doc] = css_cache = state._stylesheets.get(doc, {})
            loading_cache = state._loading_stylesheets.setdefault(doc, {})
            design = getattr(self, '_design', None)
            spinner_css = design.loading_css() if design else loading_css()
        else:
            css_cache = {}
        if doc and 'dist_url' in doc._template_variables:
            dist_url = doc._template_variables['dist_url']
        else:
            dist_url = CDN_DIST
        # Documents rendered with inline resources, e.g. in a notebook, must
        # keep inlining updates since the CDN may not serve these files.
        inline_cache = state._inline_stylesheets.get(doc) if doc else None
        stylesheets = []
        for stylesheet in properties['stylesheets']:
            if isinstance(stylesheet, str):
                # Bokeh serializes a raw CSS string inline on every model,
                # so the loading indicator CSS is wrapped in one shared
                # InlineStyleSheet per Document instead.
                if doc is not None and loading_cache is not None and stylesheet == spinner_css:
                    stylesheet = shared_inline_stylesheet(stylesheet, loading_cache, doc)
            elif isinstance(stylesheet, ImportedStyleSheet):
                url = stylesheet_url(stylesheet)
                if url is None:
                    # The stylesheet was destroyed along with the Document
                    # it was rendered into and its url cannot be recovered.
                    # Adding it to the model would make the Document
                    # unserializable so we have to drop it.
                    continue
                cached = css_cache.get(url)
                if cached is not None and stylesheet_url(cached) is not None and cached.document in (None, doc):
                    stylesheet = cached
                else:
                    if stylesheet.document is not None and stylesheet.document is not doc:
                        stylesheet = ImportedStyleSheet(url=url)
                    css_cache[url] = stylesheet
                patch_stylesheet(stylesheet, dist_url)
                if inline_cache is not None:
                    stylesheet = replace_inline_css(stylesheet, inline_cache)
            stylesheets.append(stylesheet)
        properties['stylesheets'] = stylesheets

    def _update_properties(self, *events: param.parameterized.Event, doc: Document) -> dict[str, t.Any]:
        changes = {event.name: event.new for event in events}
        if not changes.keys().isdisjoint(self._stylesheet_params) and (design := self._design):
            changes.setdefault('stylesheets', self.stylesheets)
            params, _ = design.params(self, doc)
            if 'stylesheets' in params:
                changes['stylesheets'] = params['stylesheets'] + changes['stylesheets']
        return self._process_param_change(changes)

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def link(
        self, target: param.Parameterized, callbacks: dict[str, str | Callable] | None=None,
        bidirectional: bool = False, **links: str
    ) -> Watcher:
        """
        Links the parameters on this `Reactive` object to attributes on the
        target `Parameterized` object.

        Supports two modes, either specify a
        mapping between the source and target object parameters as keywords or
        provide a dictionary of callbacks which maps from the source
        parameter to a callback which is triggered when the parameter
        changes.

        Parameters
        ----------
        target: param.Parameterized
          The target object of the link.
        callbacks: dict | None
          Maps from a parameter in the source object to a callback.
        bidirectional: bool
          Whether to link source and target bi-directionally
        links: dict
          Maps between parameters on this object to the parameters
          on the supplied object.
        """
        if links and callbacks:
            raise ValueError('Either supply a set of parameters to '
                             'link as keywords or a set of callbacks, '
                             'not both.')
        elif not links and not callbacks:
            raise ValueError('Declare parameters to link or a set of '
                             'callbacks, neither was defined.')
        elif callbacks and bidirectional:
            raise ValueError('Bidirectional linking not supported for '
                             'explicit callbacks. You must define '
                             'separate callbacks for each direction.')

        # Keyed by thread so a change propagating on one thread does
        # not suppress a concurrent change made on another thread
        _updating = []
        def link_cb(*events):
            for event in events:
                key = (threading.get_ident(), event.name)
                if key in _updating: continue
                _updating.append(key)
                try:
                    if callbacks:
                        callbacks[event.name](target, event)
                    else:
                        _is_hv_stream = (
                            'holoviews' in sys.modules and
                            isinstance(target, sys.modules['holoviews'].streams.Stream)
                        )
                        if _is_hv_stream:
                            target.event(**{links[event.name]: event.new})
                        else:
                            setattr(target, links[event.name], event.new)
                finally:
                    _updating.remove(key)
        params = list(callbacks) if callbacks else list(links)
        cb = self.param.watch(link_cb, params)

        bidirectional_watcher = None
        if bidirectional:
            _reverse_updating = []
            reverse_links = {v: k for k, v in links.items()}
            def reverse_link(*events):
                for event in events:
                    key = (threading.get_ident(), event.name)
                    if key in _reverse_updating: continue
                    _reverse_updating.append(key)
                    try:
                        setattr(self, reverse_links[event.name], event.new)
                    finally:
                        _reverse_updating.remove(key)
            bidirectional_watcher = target.param.watch(reverse_link, list(reverse_links))

        link_args = tuple(cb)
        # Compatibility with Param versions where precedence is dropped
        # from iterator for backward compatibility with older Panel versions
        if 'precedence' in Watcher._fields and len(link_args) < len(Watcher._fields):
            link_args += (cb.precedence,)
        link = LinkWatcher(*(link_args+(target, links, callbacks is not None, bidirectional_watcher)))
        self._links.append(link)
        return cb

    def controls(self, parameters: list[str] = [], jslink: bool = True, **kwargs) -> BasePanel:
        """
        Creates a set of widgets which allow manipulating the parameters
        on this instance. By default all parameters which support
        linking are exposed, but an explicit list of parameters can
        be provided.

        Parameters
        ----------
        parameters: list(str)
           An explicit list of parameters to return controls for.
        jslink: bool
           Whether to use jslinks instead of Python based links.
           This does not allow using all types of parameters.
        kwargs: dict
           Additional kwargs to pass to the Param pane(s) used to
           generate the controls widgets.

        Returns
        -------
        A layout of the controls
        """
        from .layout import Tabs, WidgetBox
        from .param import Param
        from .widgets import LiteralInput

        if parameters:
            linkable = parameters
        elif jslink:
            linkable = self._linkable_params
        else:
            linkable = list(self.param)

        params = [p for p in linkable if p not in Viewable.param]
        controls = Param(self.param, parameters=params, default_layout=WidgetBox,
                         name='Controls', **kwargs)
        layout_params = [p for p in linkable if p in Viewable.param]
        if 'name' not in layout_params and self._property_mapping.get('name', False) is not None and not parameters:
            layout_params.insert(0, 'name')
        style = Param(self.param, parameters=layout_params, default_layout=WidgetBox,
                      name='Layout', **kwargs)
        if jslink:
            for p in params:
                widget = controls._widgets[p]
                widget.jslink(self, value=p, bidirectional=True)._strict = False
                if isinstance(widget, LiteralInput):
                    widget.serializer = 'json'
            for p in layout_params:
                widget = style._widgets[p]
                widget.jslink(self, value=p, bidirectional=p != 'loading')._strict = False
                if isinstance(widget, LiteralInput):
                    widget.serializer = 'json'

        if params and layout_params:
            return Tabs(controls.layout[0], style.layout[0])
        elif params:
            return controls.layout[0]
        return style.layout[0]

    def jscallback(self, args: dict[str, t.Any]={}, **callbacks: str) -> Callback:
        """
        Allows defining a JS callback to be triggered when a property
        changes on the source object. The keyword arguments define the
        properties that trigger a callback and the JS code that gets
        executed.

        Parameters
        ----------
        args: dict
          A mapping of objects to make available to the JS callback
        callbacks: dict
          A mapping between properties on the source model and the code
          to execute when that property changes

        Returns
        -------
        callback: Callback
          The Callback which can be used to disable the callback.
        """
        from .links import Callback
        return Callback(self, code=callbacks, args=args)

    def jslink(
        self,
        target: JSLinkTarget,
        code: dict[str, str] | None = None,
        args: dict | None = None,
        bidirectional: bool = False,
        **links: str
    ) -> Link:
        """
        Links properties on the this Reactive object to those on the
        target Reactive object in JS code.

        Supports two modes, either specify a
        mapping between the source and target model properties as
        keywords or provide a dictionary of JS code snippets which
        maps from the source parameter to a JS code snippet which is
        executed when the property changes.

        Parameters
        ----------
        target: panel.viewable.Viewable | bokeh.model.Model | holoviews.core.dimension.Dimensioned
          The target to link the value to.
        code: dict
          Custom code which will be executed when the widget value
          changes.
        args: dict
          A mapping of objects to make available to the JS callback
        bidirectional: boolean
          Whether to link source and target bi-directionally
        links: dict
          A mapping between properties on the source model and the
          target model property to link it to.

        Returns
        -------
        link: GenericLink
          The GenericLink which can be used unlink the widget and
          the target model.
        """
        if links and code:
            raise ValueError('Either supply a set of properties to '
                             'link as keywords or a set of JS code '
                             'callbacks, not both.')
        elif not links and not code:
            raise ValueError('Declare parameters to link or a set of '
                             'callbacks, neither was defined.')
        if args is None:
            args = {}

        from .links import Link, assert_source_syncable, assert_target_syncable
        mapping = code or links
        assert_source_syncable(self, mapping)
        if isinstance(target, Syncable) and code is None:
            assert_target_syncable(self, target, mapping)
        return Link(self, target, properties=links, code=code, args=args,
                    bidirectional=bidirectional)

    def _send_event(self, Event: ModelEvent, **event_kwargs: t.Any):
        """
        Send an event to the frontend

        Parameters
        ----------
        Event: Bokeh.Event
            The event to send to the frontend
        event_kwargs: dict
            Additional keyword arguments to pass to the event
            This will create the following event:
            Event(model=model, **event_kwargs)
        """
        for ref, (model, _) in self._models.copy().items():
            view = state._views.get(ref)
            if view is None or ref in state._fake_roots:
                continue
            event = Event(model=model, **event_kwargs)
            _viewable, root, doc, comm = view
            if comm or state._unblocked(doc) or not doc.session_context:
                with unlocked():
                    doc.callbacks.send_event(event)
                if comm and 'embedded' not in root.tags:
                    push(doc, comm)
            else:
                cb = partial(doc.callbacks.send_event, event)
                doc.add_next_tick_callback(cb)


class SyncableData(Reactive):
    """
    A baseclass for components which sync one or more data parameters
    with the frontend via a ColumnDataSource.
    """

    selection = param.List(default=[], item_type=int, doc="""
        The currently selected rows in the data.""")

    # Parameters which when changed require an update of the data
    _data_params: t.ClassVar[list[str]] = []

    _rename: t.ClassVar[Mapping[str, str | None]] = {'selection': None}

    __abstract = True

    def __init__(self, **params):
        super().__init__(**params)
        self._data = None
        self._processed = None
        self._old_value = None
        callbacks = [self.param.watch(self._validate, self._data_params)]
        if self._data_params:
            callbacks.append(
                self.param.watch(self._update_cds, self._data_params)
            )
        callbacks.append(self.param.watch(self._update_selected, 'selection'))
        self._internal_callbacks += callbacks
        self._validate()
        self._update_cds()

    def _validate(self, *events: param.parameterized.Event) -> None:
        """
        Allows implementing validation for the data parameters.
        """

    def _get_data(self) -> tuple[TData, DataDict]:
        """
        Implemented by subclasses converting data parameter(s) into
        a ColumnDataSource compatible data dictionary.

        Returns
        -------
        processed: object
          Raw data after pre-processing (e.g. after filtering)
        data: dict
          Dictionary of columns used to instantiate and update the
          ColumnDataSource
        """
        raise NotImplementedError()

    def _update_column(self, column: str, array: TDataColumn) -> None:
        """
        Implemented by subclasses converting changes in columns to
        changes in the data parameter.

        Parameters
        ----------
        column: str
          The name of the column to update.
        array: numpy.ndarray
          The array data to update the column with.
        """
        data = getattr(self, self._data_params[0])
        if is_indexless(data):
            positions = range(len(data))
            with param.discard_events(self):
                self.param.update(**{self._data_params[0]: set_values(data, column, positions, array)})
            if is_indexless(self._processed):
                self._processed = set_values(self._processed, column, positions, array)
            return
        data[column] = array
        if self._processed is not None:
            self._processed[column] = array

    def _update_data(self, data: TData) -> None:
        self.param.update(**{self._data_params[0]: data})

    def _manual_update(
        self, events: tuple[param.parameterized.Event, ...], model: Model,
        doc: Document, root: Model, parent: Model | None, comm: Comm
    ) -> None:
        for event in events:
            if event.type == 'triggered' and self._updating:
                continue
            elif hasattr(self, '_update_' + event.name):
                getattr(self, '_update_' + event.name)(model)

    def _sent_by_stream(self, events: tuple[param.parameterized.Event, ...]) -> bool:
        # stream and patch trigger the data parameter after they have
        # sent the changes to the frontend themselves
        return bool(self._updating and events and all(e.type == 'triggered' for e in events))

    def _update_cds(self, *events: param.parameterized.Event) -> None:
        if self._sent_by_stream(events):
            self._processed, self._data = self._get_data()
            return
        self._sync_cds(*events)

    @updating
    def _sync_cds(self, *events: param.parameterized.Event) -> None:
        self._processed, self._data = self._get_data()
        msg = {'data': self._data}
        named_events = {event.name: event for event in events}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update(named_events, msg, m.source, ref)

    @updating
    def _update_selected(
        self, *events: param.parameterized.Event, indices: list[int] | None = None
    ) -> None:
        indices = self.selection if indices is None else indices
        msg = {'indices': indices}
        named_events = {event.name: event for event in events}
        for ref, (m, _) in self._models.copy().items():
            self._apply_update(named_events, msg, m.source.selected, ref)

    def _scheduled_data_update(
        self, apply: Callable[..., None], ref: str, model: Model, *args: t.Any
    ) -> None:
        entry = self._models.get(ref)
        if entry is None or entry[0] is not model or self._get_live_view(ref) is None:
            return
        apply(ref, model, *args)

    def _apply_stream(
        self, ref: str, model: Model, stream: DataDict, rollover: int | None, data: DataDict
    ) -> None:
        self._changing[ref] = ['data']
        try:
            model.source.stream(stream, rollover)
        finally:
            del self._changing[ref]

    @updating
    def _stream(self, stream: DataDict, rollover: int | None = None) -> None:
        self._processed, self._data = self._get_data()
        for ref, (m, _) in self._models.copy().items():
            view = self._get_live_view(ref)
            if view is None or ref in state._fake_roots:
                continue
            _, root, doc, comm = view
            if comm or not doc.session_context or state._unblocked(doc):
                with unlocked():
                    self._apply_stream(ref, m, stream, rollover, self._data)
                if comm and 'embedded' not in root.tags:
                    push(doc, comm)
            else:
                cb = partial(self._scheduled_data_update, self._apply_stream, ref, m, stream, rollover, self._data)
                with set_curdoc(doc):
                    state.execute(cb, schedule=True)

    def _apply_patch(self, ref: str, model: Model, patch: Patches) -> None:
        patch = _repeat_slice_scalars(patch, model.source.data)
        self._changing[ref] = ['data']
        try:
            model.source.patch(patch)
        finally:
            del self._changing[ref]

    @updating
    def _patch(self, patch: Patches) -> None:
        for ref, (m, _) in self._models.copy().items():
            view = self._get_live_view(ref)
            if view is None or ref in state._fake_roots:
                continue
            _, root, doc, comm = view
            if comm or not doc.session_context or state._unblocked(doc):
                with unlocked():
                    self._apply_patch(ref, m, patch)
                if comm and 'embedded' not in root.tags:
                    push(doc, comm)
            else:
                cb = partial(self._scheduled_data_update, self._apply_patch, ref, m, patch)
                with set_curdoc(doc):
                    state.execute(cb, schedule=True)

    def _update_manual(self, *events: param.parameterized.Event) -> None:
        """
        Skip events triggered internally
        """
        processed_events = []
        for e in events:
            if e.name == self._data_params[0] and e.type == 'triggered' and self._updating:
                continue
            processed_events.append(e)
        super()._update_manual(*processed_events)

    def stream(
        self, stream_value: pd.DataFrame | pd.Series | DataDict,
        rollover: int | None = None, reset_index: bool = True
    ) -> None:
        """
        Streams (appends) the `stream_value` provided to the existing
        value in an efficient manner.

        Parameters
        ----------
        stream_value: (pd.DataFrame | pd.Series | Dict)
          The new value(s) to append to the existing value.
        rollover: (int | None, default=None)
           A maximum column size, above which data from the start of
           the column begins to be discarded. If None, then columns
           will continue to grow unbounded.
        reset_index (bool, default=True):
          If True and the stream_value is a DataFrame, then its index
          is reset. Helps to keep the index unique and named `index`.

        Raises
        ------
        ValueError: Raised if the stream_value is not a supported type.

        Examples
        --------

        Stream a Series to a DataFrame
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> stream_value = pd.Series({"x": 4, "y": "d"})
        >>> obj.stream(stream_value)
        >>> obj.value.to_dict("list")
        {'x': [1, 2, 4], 'y': ['a', 'b', 'd']}

        Stream a Dataframe to a Dataframe
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> stream_value = pd.DataFrame({"x": [3, 4], "y": ["c", "d"]})
        >>> obj.stream(stream_value)
        >>> obj.value.to_dict("list")
        {'x': [1, 2, 3, 4], 'y': ['a', 'b', 'c', 'd']}

        Stream a Dictionary row to a DataFrame
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> stream_value = {"x": 4, "y": "d"}
        >>> obj.stream(stream_value)
        >>> obj.value.to_dict("list")
        {'x': [1, 2, 4], 'y': ['a', 'b', 'd']}

        Stream a Dictionary of Columns to a Dataframe
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> stream_value = {"x": [3, 4], "y": ["c", "d"]}
        >>> obj.stream(stream_value)
        >>> obj.value.to_dict("list")
        {'x': [1, 2, 3, 4], 'y': ['a', 'b', 'c', 'd']}
        """
        if is_indexless(self._processed):
            self._stream_indexless(stream_value, rollover)
            return
        if 'pandas' in sys.modules:
            import pandas as pd
        else:
            pd = None # type: ignore
        if pd and isinstance(stream_value, pd.DataFrame):
            if isinstance(self._processed, dict):
                self.stream(stream_value.to_dict(), rollover)  # type: ignore
                return
            if reset_index:
                value_index_start = self._processed.index.max() + 1 if len(self._processed) else 0
                stream_value = stream_value.reset_index(drop=True)
                stream_value.index += value_index_start
                stream_value.index.name = self._processed.index.name
            combined = pd.concat([self._processed, stream_value])
            if rollover is not None:
                combined = combined.iloc[-rollover:]
            with param.discard_events(self):
                self._update_data(combined)
            try:
                self._updating = True
                self.param.trigger(self._data_params[0])
            finally:
                self._updating = False
            self._stream(stream_value, rollover)
        elif pd and isinstance(stream_value, pd.Series):
            if isinstance(self._processed, dict):
                self.stream({k: [v] for k, v in stream_value.to_dict().items()}, rollover)  # type: ignore
                return
            value_index_start = self._processed.index.max() + 1 if len(self._processed) else 0
            self._processed.loc[value_index_start] = stream_value
            combined = self._processed
            if rollover is not None:
                combined = combined.iloc[-rollover:]
            with param.discard_events(self):
                self._update_data(combined)
            self._stream(combined.iloc[-1:], rollover)
        elif isinstance(stream_value, dict):
            if isinstance(self._processed, dict):
                if not all(col in stream_value for col in self._data):
                    raise ValueError("Stream update must append to all columns.")
                for col, array in stream_value.items():
                    concatenated = np.concatenate([self._data[col], array])
                    if rollover is not None:
                        concatenated = concatenated[-rollover:]
                    self._update_column(col, concatenated)
                self._stream(stream_value, rollover)
            else:
                try:
                    stream_value = pd.DataFrame(stream_value)
                except ValueError:
                    stream_value = pd.Series(stream_value)
                self.stream(stream_value, rollover, reset_index)
        else:
            raise ValueError("The stream value provided is not a DataFrame, Series or Dict!")

    def _stream_indexless(self, stream_value: t.Any, rollover: int | None = None) -> None:
        """
        Streams to a DataFrame without an index, e.g. a Polars DataFrame,
        by building a new frame since these may be immutable.
        """
        stream_value = coerce_frame(stream_value, self._processed)
        combined = concat_rows(self._processed, stream_value, rollover)
        with param.discard_events(self):
            self._update_data(combined)
        try:
            self._updating = True
            self.param.trigger(self._data_params[0])
        finally:
            self._updating = False
        self._stream(to_column_data(stream_value), rollover)

    def patch(self, patch_value: pd.DataFrame | pd.Series | dict) -> None:
        """
        Efficiently patches (updates) the existing value with the `patch_value`.

        Parameters
        ----------
        patch_value: (pd.DataFrame | pd.Series | Dict)
          The value(s) to patch the existing value with.

        Raises
        ------
        ValueError: Raised if the patch_value is not a supported type.

        Examples
        --------

        Patch a DataFrame with a Dictionary row.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> patch_value = {"x": [(0, 3)]}
        >>> obj.patch(patch_value)
        >>> obj.value.to_dict("list")
        {'x': [3, 2], 'y': ['a', 'b']}

        Patch a Dataframe with a Dictionary of Columns.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> patch_value = {"x": [(slice(0, 2), (3,4))], "y": [(1,'d')]}
        >>> obj.patch(patch_value)
        >>> obj.value.to_dict("list")
        {'x': [3, 4], 'y': ['a', 'd']}

        Patch a DataFrame with a Series. Please note the index is used in the update.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> patch_value = pd.Series({"index": 1, "x": 4, "y": "d"})
        >>> obj.patch(patch_value)
        >>> obj.value.to_dict("list")
        {'x': [1, 4], 'y': ['a', 'd']}

        Patch a Dataframe with a Dataframe. Please note the index is used in the update.
        >>> value = pd.DataFrame({"x": [1, 2], "y": ["a", "b"]})
        >>> obj = pn.widgets.Tabulator(value)
        >>> patch_value = pd.DataFrame({"x": [3, 4], "y": ["c", "d"]})
        >>> obj.patch(patch_value)
        >>> obj.value.to_dict("list")
        {'x': [3, 4], 'y': ['c', 'd']}
        """
        data = getattr(self, self._data_params[0])
        if self._processed is None:
            self._patch(patch_value)
            return

        if 'pandas' in sys.modules:
            import pandas as pd
        else:
            pd = None # type: ignore

        def position(label):
            # DataFrame and Series patches are addressed by index label
            if pd and isinstance(data, pd.DataFrame):
                loc = data.index.get_loc(label)
                if not isinstance(loc, (int, np.integer)):
                    raise ValueError(
                        'Patching data with duplicate index values is not '
                        f'supported. Found this duplicate index: {label!r}'
                    )
                return int(loc)
            return int(label)

        patch_value_dict: dict[str, list[t.Any]] = {}
        if pd and isinstance(patch_value, pd.DataFrame):
            for column in patch_value.columns:
                patch_value_dict[column] = []
                for index in patch_value.index:
                    patch_value_dict[column].append((position(index), patch_value.loc[index, column]))
            self.patch(patch_value_dict)
        elif pd and isinstance(patch_value, pd.Series):
            if "index" in patch_value:  # Series orient is row
                patch_value_dict = {
                    str(k): [(position(patch_value["index"]), v)]
                    for k, v in patch_value.items()
                }
                patch_value_dict.pop("index")
            else:  # Series orient is column
                patch_value_dict = {
                    str(patch_value.name): [
                        (position(index), value) for index, value in patch_value.items()
                    ]
                }
            self.patch(patch_value_dict)
        elif isinstance(patch_value, dict):
            # Dictionary patches are addressed by row position, matching
            # the patches applied to the ColumnDataSource
            nrows = len(data[next(iter(data))]) if isinstance(data, dict) and data else len(data)
            for k, v in patch_value.items():
                for index, patch in v:
                    rows, values = patch_rows(index, patch, nrows)
                    if is_indexless(data):
                        data = set_values(data, k, rows, values)
                    elif pd and isinstance(data, pd.DataFrame):
                        data.iloc[rows, t.cast('int', data.columns.get_loc(k))] = values
                    else:
                        data[k][index] = patch
            with param.discard_events(self):
                self._update_data(data)
            self._processed, self._data = self._get_data()
            self._updating = True
            try:
                self._patch(patch_value)
            finally:
                self._updating = False
        else:
            raise ValueError(
                f"Patching with a patch_value of type {type(patch_value).__name__} "
                "is not supported. Please provide a DataFrame, Series or Dict."
            )


class ReactiveData(SyncableData):
    """
    An extension of SyncableData which bi-directionally syncs a data
    parameter between frontend and backend using a ColumnDataSource.
    """

    __abstract = True

    def _update_selection(self, indices: list[int]) -> None:
        self.selection = indices

    def _convert_column(
        self, values: np.ndarray, old_values: TDataColumn
    ) -> TDataColumn:
        dtype = getattr(old_values, 'dtype', np.dtype('O'))
        converted: TDataColumn | None = None
        if dtype.kind == 'M':
            if values.dtype.kind in 'if':
                tz = getattr(dtype, 'tz', None)
                if tz:
                    import pandas as pd

                    # The client holds UTC timestamps. Returned without an
                    # index so that assignment does not align on row labels.
                    converted = (
                        pd.to_datetime(values, unit="ms", utc=True)
                        .astype(dtype).array
                    )
                else:
                    # Timestamps converted from milliseconds to nanoseconds,
                    # to datetime.
                    converted = values.astype("datetime64[ms]").astype(dtype)
        elif dtype.kind == 'O':
            if (all(isinstance(ov, dt.date) or is_missing(ov) for ov in old_values) and
                not all(isinstance(iv, dt.date) for iv in values)):
                missing = [ov for ov in old_values if is_missing(ov)]
                if len(missing) < len(old_values):
                    has_time = all(
                        isinstance(ov, dt.datetime) or is_missing(ov) for ov in old_values
                    )
                    new_values = []
                    for iv in values:
                        if is_missing(iv):
                            iv = missing[0] if missing else None
                        else:
                            if not isinstance(iv, dt.date):
                                # The client holds UTC timestamps
                                iv = dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=float(iv))
                            if isinstance(iv, dt.datetime) and not has_time:
                                iv = iv.date()
                        new_values.append(iv)
                    converted = new_values
        elif 'pandas' in sys.modules:
            import pandas as pd
            tmp_values: np.ndarray | list[t.Any] | pd.api.extensions.ExtensionArray = values
            if Version(pd.__version__) >= Version('1.1.0'):
                from pandas.core.arrays.masked import BaseMaskedDtype
                if isinstance(dtype, BaseMaskedDtype):
                    tmp_values = [
                        dtype.na_value if v == '<NA>' else v for v in values
                    ]
            converted = pd.Series(tmp_values).astype(dtype).values
        elif dtype.kind not in 'SU':
            # Casting to a fixed width string dtype would truncate longer edits
            converted = values.astype(dtype)  # type: ignore
        return values if converted is None else converted

    @staticmethod
    def _object_edit_context(visible: pd.Series, column: pd.Series) -> pd.Series:
        # Only borrow a date type from hidden rows if the page is empty and the type is unambiguous.
        if len(visible) == len(column) or not visible.isna().all():
            return visible
        present = column.dropna()
        if all(isinstance(v, dt.datetime) for v in present) or all(type(v) is dt.date for v in present):
            return column
        return visible

    def _get_edit_data(self) -> tuple[TData, DataDict]:
        return self._get_data()

    def _process_data(self, data: Mapping[str, list | dict[int, t.Any] | np.ndarray]) -> None:
        if self._updating:
            return
        # Get old data to compare to
        old_raw, old_data = self._get_edit_data()
        # The pre-edit state reported on the value event and on Tabulator's
        # table-edit event must be the unprocessed data, so a separate snapshot
        # is only needed when old_raw was filtered, sorted or paginated.
        value = getattr(self, self._data_params[0])
        raw_is_value = old_raw is value
        old_raw = copy_data(old_raw)
        self._old_value = old_value = old_raw if raw_is_value else copy_data(value)
        indexless = is_indexless(old_raw)
        pandas_like = has_index(old_raw)
        columns = [col for col in column_names(old_raw) if col != ROW_INDEX]

        updated = False
        for field, values in data.items():
            col = self._renamed_cols.get(field, field)
            if col in self.indexes or col not in columns:
                continue
            if isinstance(values, dict):
                sorted_values = sorted(values.items(), key=lambda it: int(it[0]))
                values = [v for _, v in sorted_values]
            values = np.asarray(values)
            old_col: t.Any = column_to_numpy(old_raw, col) if indexless else old_raw[col]
            changed = None
            if pandas_like and field in old_data and len(old_data[field]) == len(values) == len(old_col):
                import pandas as pd

                # Compare client representations, but retain exact values outside the edit.
                previous = np.asarray(old_data[field])
                if previous.dtype.kind == 'M' and values.dtype.kind in 'if':
                    previous = previous.astype('datetime64[ms]')
                    previous = np.where(np.isnat(previous), np.nan, previous.astype('int64'))
                elif previous.dtype.kind == 'O' and values.dtype.kind in 'if':
                    previous = convert_datetime_array(previous)
                try:
                    before, after = pd.Series(previous), pd.Series(values)
                    equal = (
                        before.eq(after).to_numpy(dtype=bool, na_value=False) |
                        (before.isna() & after.isna()).to_numpy(dtype=bool)
                    )
                    changed = ~equal
                except Exception:
                    changed = None
            if changed is not None and not changed.any():
                continue
            object_col = pandas_like and old_col.dtype.kind == 'O'
            context = self._object_edit_context(old_col, old_value[col]) if object_col else old_col
            if changed is not None and getattr(old_col.dtype, 'kind', None) not in ('S', 'U'):
                try:
                    edits = self._convert_column(values[changed], context if object_col else old_col[changed])
                    if isinstance(old_col.dtype, pd.DatetimeTZDtype):
                        if values.dtype.kind == 'M':
                            edits = pd.to_datetime(edits, utc=True).tz_convert(old_col.dtype.tz)
                        edits = pd.Series(edits, dtype=old_col.dtype).array
                    converted: t.Any = old_col.array.copy()
                    converted[changed] = edits
                except (TypeError, ValueError):
                    converted = self._convert_column(values, context)
            else:
                converted = self._convert_column(values, context)

            isequal = None
            if not isinstance(old_raw, dict) and isinstance(converted, np.ndarray):
                try:
                    isequal = np.array_equal(old_col, converted, equal_nan=True)
                except Exception:
                    pass
            if isequal is None:
                try:
                    isequal = (old_col == converted).all() # type: ignore
                    if isequal and pandas_like:
                        # Comparisons involving NA are skipped by .all()
                        import pandas as pd
                        isequal = bool((pd.isna(old_col) == pd.isna(converted)).all())
                except Exception:
                    isequal = False
            if not isequal:
                self._update_column(col, converted)
                updated = True

        # If no columns were updated we don't have to sync data
        if not updated:
            return

        # Ensure we trigger events
        self._updating = True
        old_data = getattr(self, self._data_params[0])
        try:
            if old_data is self.value: # type: ignore
                with _syncing(self, ['value']):
                    with param.discard_events(self):
                        self.value = old_value
                    self.value = old_data
            else:
                self.param.trigger('value')
        finally:
            self._updating = False
        # Ensure that if the data was changed in a user
        # callback, we still send the updated data
        if old_data is not self.value:
            self._update_cds()

    def _process_events(self, events: dict[str, t.Any]) -> None:
        if 'data' in events:
            self._process_data(events.pop('data'))
        if 'indices' in events:
            self._updating = True
            try:
                self._update_selection(events.pop('indices'))
            finally:
                self._updating = False
        super()._process_events(events)  # noqa


class ReactiveMetaBase(ParameterizedMetaclass):

    _loaded_extensions: t.ClassVar[set[str]] = set()

    _name_counter: t.ClassVar[Counter] = Counter()
    _name_counter_lock: t.ClassVar[threading.Lock] = threading.Lock()

    @staticmethod
    def _unique_model_name(name: str) -> str:
        # Classes are defined concurrently when sessions run an app script
        # declaring them, and two of them must not share a model name
        with ReactiveMetaBase._name_counter_lock:
            ReactiveMetaBase._name_counter[name] += 1
            return f'{name}{ReactiveMetaBase._name_counter[name]}'


class ReactiveHTMLMetaclass(ReactiveMetaBase):
    """
    Parses the ReactiveHTML._template of the class and initializes
    variables, callbacks and the data model to sync the parameters and
    HTML attributes.
    """

    _script_regex: t.ClassVar[str] = r"script\([\"|'](.*)[\"|']\)"

    def __init__(mcs, name: str, bases: tuple[type, ...], dict_: Mapping[str, t.Any]):
        from .io.datamodel import PARAM_MAPPING, construct_data_model

        mcs.__original_doc__ = mcs.__doc__
        ParameterizedMetaclass.__init__(mcs, name, bases, dict(dict_))
        cls_name = mcs.__name__

        # Declarations are resolved while the class is created and then shared.
        # Freeze that mapping so an instance cannot change scripts for anyone else.
        scripts: Mapping[str, t.Any] = getattr(mcs, '_scripts', {})
        if '_scripts' in dict_ or not isinstance(scripts, MappingProxyType):
            mcs._scripts = MappingProxyType({
                key: tuple(value) if isinstance(value, list) else value
                for key, value in scripts.items()
            })

        # Validate _child_config
        for child, child_type in mcs._child_config.items():
            if child not in mcs.param:
                raise ValueError(
                    f"{cls_name}._child_config for {child!r} does not "
                    "match any parameters. Ensure the name of each "
                    "child config matches one of the parameters."
                )
            elif child_type not in ('model', 'template', 'literal'):
                raise ValueError(
                    f"{cls_name}._child_config for {child!r} child "
                    "parameter declares unknown type {child_type!r}. "
                    f"The '_child_config' mode must be one of 'model', "
                    "'template' or 'literal'."
                )

        mcs._parser = ReactiveHTMLParser(mcs)
        mcs._parser.feed(mcs._template)

        # Ensure syntactically valid jinja2 for loops
        if mcs._parser._open_for:
            raise ValueError(
                f"{cls_name}._template contains for loop without closing {{% endfor %}} statement."
            )

        # Ensure there are no open tags
        if mcs._parser._node_stack:
            raise ValueError(
                f"{cls_name}._template contains tags which were never "
                "closed. Ensure all tags in your template have a "
                "matching closing tag, e.g. if there is a tag <div>, "
                "ensure there is a matching </div> tag."
            )

        mcs._node_callbacks: dict[str, list[tuple[str, str]]]  = {}
        mcs._inline_callbacks = []
        for node, attrs in mcs._parser.attrs.items():
            for (attr, parameters, _template) in attrs:
                for p in parameters:
                    if p in mcs.param or '.' in p:
                        continue
                    if re.match(mcs._script_regex, p):
                        script = re.findall(mcs._script_regex, p)[0]
                        if script not in mcs._scripts:
                            raise ValueError(
                                f"{cls_name}._template inline callback "
                                f"references unknown script {script!r}, "
                                "ensure the referenced script is declared"
                                "in the _scripts dictionary."
                            )
                        if node not in mcs._node_callbacks:
                            mcs._node_callbacks[node] = []
                        mcs._node_callbacks[node].append((attr, p))
                    elif hasattr(mcs, p):
                        if node not in mcs._node_callbacks:
                            mcs._node_callbacks[node] = []
                        mcs._node_callbacks[node].append((attr, p))
                        mcs._inline_callbacks.append((node, attr, p))
                    else:
                        matches = difflib.get_close_matches(p, dir(mcs))
                        raise ValueError(
                            f"{cls_name}._template references unknown "
                            f"parameter or method '{p}', similar parameters "
                            f"and methods include {matches}."
                        )

        ignored = list(Reactive.param)
        types = {}
        no_refs = mcs._param__private.explicit_no_refs
        for child in mcs._parser.children.values():
            cparam = mcs.param[child]
            mode = mcs._child_config.get(child, 'model')
            # Keep widgets as model children unless the parameter opts into refs.
            if (mode == 'model' and type(cparam) is param.Parameter and
                not cparam.allow_refs and child not in no_refs):
                no_refs.append(child)
            if mode == 'literal':
                types[child] = param.String
            elif (type(cparam) not in PARAM_MAPPING or
                  isinstance(cparam, (param.List, param.Dict, param.Tuple)) or
                  (isinstance(cparam, param.ClassSelector) and
                   isinstance(cparam.class_, type) and
                   (not issubclass(cparam.class_, param.Parameterized) or
                    issubclass(cparam.class_, Reactive)))):
                # Any parameter which can be consistently serialized
                # (except) Panel Reactive objects can be reflected
                # on the data model
                ignored.append(child)
        ignored.remove('name')

        # Create model with unique name
        model_name = ReactiveMetaBase._unique_model_name(name)

        mcs._data_model = construct_data_model(
            mcs, name=model_name, ignore=ignored, types=types
        )


class ReactiveCustomBase(Reactive):

    _extension_name: t.ClassVar[str | None] = None

    __css__: t.ClassVar[list[str] | None] = None
    __javascript__: t.ClassVar[list[str] | None] = None
    __javascript_modules__: t.ClassVar[list[str] | None] = None

    @classmethod
    def _loaded(cls) -> bool:
        """
        Whether the component has been loaded.
        """
        return (
            cls._extension_name is None or
            (cls._extension_name in ReactiveMetaBase._loaded_extensions and
             (state._extensions is None or (cls._extension_name in state._extensions)))
        )

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        if 'stylesheets' in params:
            css = getattr(self, '__css__', []) or []
            if state.rel_path:
                css = [
                    ss if ss.startswith('http') else f'{state.rel_path}/{ss}'
                    for ss in css
                ]
            props['stylesheets'] = [
                imported_stylesheet(ss) for ss in css if ss
            ] + props['stylesheets']
        return props

    @classmethod
    def _patch_datamodel_ref(cls, props, ref, attrs: Iterable[str] | None = None):
        """
        Ensure all DataModels have reference to the root model to ensure
        that they can be cleaned up correctly.

        Only DataModels referenced from the DataModel's own property
        values are visited (optionally restricted to the given
        attributes): child components tag the DataModels they own
        themselves, so walking into their models, as a select over all
        references would, costs time proportional to the whole tree.
        Of the remaining properties only those whose type can hold a
        reference and which differ from their default can contain one.
        """
        ref_str = f"__ref:{ref}"
        models = [props]
        seen = set()
        while models:
            m = models.pop()
            if id(m) in seen:
                continue
            seen.add(id(m))
            if ref_str not in m.tags:
                m.tags.append(ref_str)
            if attrs is None:
                values = _reference_values(m)
            else:
                values = [getattr(m, attr) for attr in attrs]
                attrs = None
            def visit(sub):
                if isinstance(sub, DataModel):
                    models.append(sub)
            for value in values:
                visit_value_and_its_immediate_references(value, visit)

    def _set_on_model(self, msg: Mapping[str, t.Any], root: Model, model: Model) -> list[str]:
        if not msg:
            return []
        prev_changing = self._changing.get(root.ref['id'], [])
        changing = []
        transformed = {}
        for attr, value in msg.items():
            prop = model.lookup(attr).property
            old = getattr(model, attr)
            try:
                matches = bool(prop.matches(old, value))
            except Exception:
                for tp, converter in prop.alternatives:
                    if tp.is_valid(value):
                        value = converter(value)
                        break
                try:
                    matches = bool(prop.matches(old, value))
                except Exception:
                    matches = False
            if not matches:
                transformed[attr] = value
                changing.append(attr)
        if changing:
            self._python_changed.setdefault(root.ref['id'], set()).update(changing)
        self._changing[root.ref['id']] = changing
        try:
            model.update(**transformed)
        finally:
            if prev_changing:
                self._changing[root.ref['id']] = prev_changing
            else:
                del self._changing[root.ref['id']]
        if transformed and isinstance(model, DataModel):
            self._patch_datamodel_ref(model, root.ref['id'], attrs=transformed)
        return changing


class ReactiveHTML(ReactiveCustomBase, metaclass=ReactiveHTMLMetaclass):
    """
    The ReactiveHTML class enables you to create custom Panel components using HTML, CSS and/ or
    Javascript and without the complexities of Javascript build tools.

    A `ReactiveHTML` subclass provides bi-directional syncing of its parameters with arbitrary HTML
    elements, attributes and properties. The key part of the subclass is the `_template`
    variable. This is the HTML template that gets rendered and declares how to link parameters on the
    subclass to HTML.

    >>>    import panel as pn
    >>>    import param
    >>>    class CustomComponent(pn.reactive.ReactiveHTML):
    ...
    ...        index = param.Integer(default=0)
    ...
    ...        _template = '<img id="slideshow" src="https://picsum.photos/800/300?image=${index}" onclick="${_img_click}"></img>'
    ...
    ...        def _img_click(self, event):
    ...            self.index += 1
    >>>    CustomComponent(width=500, height=200).servable()

    HTML templates
    ~~~~~~~~~~~~~~

    A ReactiveHTML component is declared by providing an HTML template
    on the `_template` attribute on the class. Parameters are synced by
    inserting them as template variables of the form `${parameter_name}`,
    e.g.:

        <div class="${parameter_1}">${parameter_2}</div>

    will interpolate the parameter1 parameter on the class.
    In addition to providing attributes we can also provide children to an HTML
    tag. By default any parameter referenced as a child will be
    treated as a Panel components to be rendered into the containing
    HTML. This makes it possible to use ReactiveHTML to lay out other
    components.

    Children
    ~~~~~~~~

    As mentioned above parameters may be referenced as children of a
    DOM node and will, by default, be treated as Panel components to
    insert on the DOM node. However by declaring a `_child_config` we
    can control how the DOM nodes are treated. The `_child_config` is
    indexed by parameter name and may declare one of three rendering
    modes:

      - model (default): Create child and render child as a Panel
        component into it.
      - literal: Create child and set child as its innerHTML.
      - template: Set child as innerHTML of the container.

    If the type is 'template' the parameter will be inserted as is and
    the DOM node's innerHTML will be synced with the child parameter.

    DOM Events
    ~~~~~~~~~~

    In certain cases it is necessary to explicitly declare event
    listeners on the DOM node to ensure that changes in their
    properties are synced when an event is fired. To make this possible
    the HTML element in question must be given a unique id, e.g.:

        <input id="input_el"></input>

    Now we can use this name to declare set of `_dom_events` to
    subscribe to. The following will subscribe to change DOM events
    on the input element:

       {'input_el': ['change']}

    Once subscribed the class may also define a method following the
    `_{node}_{event}` naming convention which will fire when the DOM
    event triggers, e.g. we could define a `_input_el_change` method.
    Any such callback will be given a DOMEvent object as the first and
    only argument. The DOMEvent contains information about the event
    on the .data attribute and declares the type of event on the .type
    attribute.

    Inline callbacks
    ~~~~~~~~~~~~~~~~

    Instead of declaring explicit DOM events Python callbacks can also
    be declared inline, e.g.:

        <input id="input_el" onchange="${_input_change}"></input>

    will look for an `_input_change` method on the ReactiveHTML
    component and call it when the event is fired.

    Additionally we can invoke pure JS scripts defined on the class, e.g.:

        <input id="input_el" onchange="${script('some_script')}"></input>

    This will invoke the following script if it is defined on the class:

        _scripts = {
            'some_script': 'console.log(model, data, input_el, view)'
       }

    Scripts
    ~~~~~~~

    In addition to declaring callbacks in Python it is also possible
    to declare Javascript callbacks to execute when any synced
    attribute changes. Let us say we have declared an input element
    with a synced value parameter:

        <input id="input_el" value="${value}"></input>

    We can now declare a set of `_scripts`, which will fire whenever
    the value updates:

        _scripts = {
            'value': 'console.log(model, data, input_el)'
       }

    The Javascript is provided multiple objects in its namespace
    including:

      * data :  The data model holds the current values of the synced
                parameters, e.g. data.value will reflect the current
                value of the `input_el` node.
      * model:  The ReactiveHTML model which holds layout information
                and information about the children and events.
      * state:  An empty state dictionary which scripts can use to
                store state for the lifetime of the view.
      * view:   The Bokeh View class responsible for rendering the
                component. This provides access to method like
                `invalidate_layout` and `run_script` which allows
                invoking other scripts.
      * <node>: All named DOM nodes in the HTML template, e.g. the
                `input_el` node in the example above.

    `_scripts` is read-only after class creation; extend a parent with
    `{**Parent._scripts, ...}`.
    """

    _child_config: t.ClassVar[Mapping[str, str]] = {}

    _dom_events: t.ClassVar[Mapping[str, list[str]]] = {}

    _template: t.ClassVar[str] = ""

    _scripts: t.ClassVar[Mapping[str, str | list[str] | tuple[str, ...]]] = {}

    _script_assignment: t.ClassVar[str] = (
        r'(?:\+\+|--)[ ]*data\.([^\d\W]\w*)'
        r'|data\.([^\d\W]\w*)[ ]*(?:(?:\*\*|<<|>>>|>>|&&|\|\||\?\?|[-+*/\\%&^|])?=(?!=)|\+\+|--)'
    )

    __abstract = True

    def __init__(self, **params):
        from .pane import panel
        cls = type(self)
        for children_param in self._parser.children.values():
            mode = self._child_config.get(children_param, 'model')
            if children_param not in params or mode != 'model':
                continue
            child_value = params[children_param]
            if isinstance(child_value, list):
                children = []
                for pane in child_value:
                    if isinstance(pane, tuple):
                        name, pane = pane
                        children.append((name, panel(pane)))
                    else:
                        children.append(panel(pane))
                params[children_param] = children
            elif isinstance(child_value, dict):
                children = {}
                for key, pane in child_value.items():
                    children[key] = panel(pane)
                params[children_param] = children
            else:
                params[children_param] = children = panel(child_value)
            child_param = cls.param[children_param]
            try:
                if children_param not in self._param__private.explicit_no_refs:
                    children = resolve_value(children)
                if not ((isinstance(child_param, Children) and isinstance(children, list)) or
                        (isinstance(child_param, Child))):
                    child_param._validate(children)
            except Exception as e:
                raise RuntimeError(
                    f"{cls.__name__}._template declares {children_param!r} "
                    "parameter as a child, however the parameter is of type "
                    f"{type(child_param).__name__}. Either ensure that the parameter "
                    "can accept a Panel component, use literal template using the "
                    "Jinja2 templating syntax (i.e. {{ <param> }}) or declare the "
                    "child as a literal in the _child_config."
                ) from e
        super().__init__(**params)
        self._attrs = {}
        self._panes = {}
        self._event_callbacks = defaultdict(lambda: defaultdict(list))

    def _cleanup(self, root: Model | None = None) -> None:
        parent = self._models.get(root.ref['id'], (None,))[0] if root else None
        for _child, panes in self._panes.items():
            for pane in panes:
                pane._release_model(root, parent)
        super()._cleanup(root)

    @property
    def _linkable_params(self) -> list[str]:
        return [
            p for p in super()._linkable_params if p not in self._parser.children.values() and
            p != 'loading']

    @property
    def _child_names(self):
        return {}

    def _process_children(
        self, doc: Document, root: Model, model: Model, comm: Comm | None,
        children: dict[str, list[Model]]
    ) -> dict[str, list[Model]]:
        return children

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        if 'stylesheets' in params:
            css = getattr(self, '__css__', []) or []
            if state.rel_path:
                css = [
                    ss if ss.startswith('http') else f'{state.rel_path}/{ss}'
                    for ss in css
                ]
            props['stylesheets'] = [
                imported_stylesheet(ss) for ss in css if ss
            ] + props['stylesheets']
        return props

    def _init_params(self) -> dict[str, t.Any]:
        ignored = list(Reactive.param)
        for child in self._parser.children.values():
            if self._child_config.get(child) != 'literal':
                ignored.append(child)
        params = {
            p : getattr(self, p) for p in list(Layoutable.param)
            if getattr(self, p) is not None and p != 'name'
        }
        data_params, event_params = {}, []
        for k in self.param:
            pobj = self.param[k]
            v = getattr(self, k)
            if (
                (k in ignored and k != 'name') or
                ((pobj.precedence or 0) < 0) or
                (isinstance(v, Viewable) and not isinstance(pobj, param.ClassSelector))
            ):
                continue
            if v is not None and self._child_config.get(k) == 'literal':
                v = str(v)
            if isinstance(v, str):
                v = HTML_SANITIZER.clean(v)
            data_params[k] = v
            if isinstance(pobj, param.Event):
                event_params.append(k)
        html, nodes, self._attrs = self._get_template()
        params.update({
            'attrs': self._attrs,
            'callbacks': self._node_callbacks,
            'data': self._data_model(**self._process_param_change(data_params)),
            'events': self._get_events(),
            'event_params': event_params,
            'html': escape(textwrap.dedent(html)),
            'nodes': nodes,
            'looped': [node for node, _ in self._parser.looped],
            'scripts': {}
        })
        for trigger, scripts in self._scripts.items():
            if not isinstance(scripts, (list, tuple)):
                scripts = [scripts]
            params['scripts'][trigger] = [
                escape(textwrap.dedent(script).strip()) for script in scripts
            ]
        return params

    def _get_events(self) -> dict[str, dict[str, bool]]:
        events = {}
        for node, dom_events in self._dom_events.items():
            if isinstance(dom_events, list):
                events[node] = {e: True for e in dom_events}
            else:
                events[node] = dom_events
        for node, evs in self._event_callbacks.items():
            events[node] = node_events = events.get(node, {})
            for e in evs:
                if e not in node_events:
                    node_events[e] = False
        return events

    def _get_children(
        self, doc: Document, root: Model, model: Model, comm: Comm | None
    ) -> dict[str, list[Model]]:
        from .pane import panel
        old_models = model.children
        new_models: dict[str, list[Model]] = {parent: [] for parent in self._parser.children}
        new_panes: dict[str, list[Viewable] | dict[str, Viewable] | None] = {}
        internal_panes: dict[str, list[Viewable] | None] = {}

        for parent, children_param in self._parser.children.items():
            mode = self._child_config.get(children_param, 'model')
            if mode == 'literal':
                new_panes[parent] = None
                continue
            panes = getattr(self, children_param)
            if isinstance(panes, dict):
                for key, value in panes.items():
                    panes[key] = panel(value)
            elif isinstance(panes, list):
                for i, pane in enumerate(panes):
                    panes[i] = panel(pane)
            else:
                panes = [panel(panes)]
            new_panes[parent] = panes
            if isinstance(panes, dict):
                panes = list(panes.values())
            internal_panes[children_param] = panes

        for children_param, old_panes in self._panes.items():
            for old_pane in old_panes:
                if old_pane not in (internal_panes.get(children_param) or []):
                    old_pane._release_model(root, model)

        for parent, child_panes in new_panes.items():
            children_param = self._parser.children[parent]
            if isinstance(child_panes, dict):
                child_panes = list(child_panes.values())
            mode = self._child_config.get(children_param, 'model')
            if mode == 'literal' or child_panes is None:
                new_models[parent] = children_param
            elif children_param in self._panes:
                # Find existing models
                old_panes = self._panes[children_param]
                for pane in child_panes:
                    if pane in old_panes and root.ref['id'] in pane._models:
                        child, _ = pane._models[root.ref['id']]
                    else:
                        child = pane._acquire_model(doc, root, model, comm)
                    new_models[parent].append(child)
            elif parent in old_models:
                # Children parameter unchanged
                new_models[parent] = old_models[parent]
            else:
                new_models[parent] = [
                    pane._acquire_model(doc, root, model, comm)
                    for pane in child_panes
                ]
        self._panes = internal_panes
        return self._process_children(doc, root, model, comm, new_models)

    def _get_template(self) -> tuple[str, list[str], Mapping[str, list[tuple[str, list[str], str]]]]:
        # Replace loop variables with indexed child parameter e.g.:
        #   {% for obj in objects %}
        #     ${obj}
        #   {% endfor %}
        # becomes:
        #   {% for obj in objects %}
        #     ${objects[{{ loop.index0 }}]}
        #  {% endfor %}
        template_string = self._template
        for parent_var, obj in self._parser.loop_map.items():
            for var in self._parser.loop_var_map[parent_var]:
                template_string = template_string.replace(
                    '${%s}' % var, '${%s[{{ loop.index0 }}]}' % obj)  # noqa: UP031

        # Add index to templated loop node ids
        for dom_node, _ in self._parser.looped:
            replacement = 'id="%s-{{ loop.index0 }}"' % dom_node  # noqa: UP031
            if f'id="{dom_node}"' in template_string:
                template_string = template_string.replace(
                    f'id="{dom_node}"', replacement)
            else:
                template_string = template_string.replace(
                    f"id='{dom_node}'", replacement)

        # Render Jinja template
        template = jinja2.Template(template_string)
        context = {'param': self.param, '__doc__': self.__original_doc__, 'id': id}
        for p in self.param:
            value = getattr(self, p)
            context[p] = value
            if p in self._child_names:
                context[f'{p}_names'] = self._child_names[p]
        try:
            html = template.render(context)
        except Exception as e:
            raise RuntimeError(
                f"{type(self).__name__} could not render "
                f"template, errored with:\n\n{type(e).__name__}: {e}.\n"
                f"Full template:\n\n{template_string}"
            ) from e

        # Parse templated HTML
        parser = ReactiveHTMLParser(self.__class__, template=False)
        parser.feed(html)

        # Add node ids to all parsed nodes
        for name in list(parser.nodes):
            html = (
                html
                .replace(f"id='{name}'", f"id='{name}-${{id}}'")
                .replace(f'id="{name}"', f'id="{name}-${{id}}"')
            )

        # Parse attrs
        p_attrs: dict[str, list[tuple[str, list[str], str]]] = {}
        for node, attrs in parser.attrs.items():
            for (attr, parameters, tmpl) in attrs:
                param_attrs = []
                for p in parameters:
                    if p in self.param or '.' in p:
                        param_attrs.append(p)
                if node not in p_attrs:
                    p_attrs[node] = []
                p_attrs[node].append((attr, param_attrs, tmpl))

        # Remove child node template syntax
        for parent, child_name in self._parser.children.items():
            if (parent, child_name) in self._parser.looped:
                for i, _ in enumerate(getattr(self, child_name)):
                    html = html.replace(f'${{{child_name}[{i}]}}', '')
            else:
                html = html.replace(f'${{{child_name}}}', '')
        return html, parser.nodes, p_attrs

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        linked_properties = [p for pss in self._attrs.values() for _, ps, _ in pss for p in ps]
        for scripts in self._scripts.values():
            if not isinstance(scripts, (list, tuple)):
                scripts = [scripts]
            for script in scripts:
                for match in re.finditer(self._script_assignment, script):
                    p = next(g for g in match.groups() if g)
                    if p not in linked_properties:
                        linked_properties.append(p)
        for children_param in self._parser.children.values():
            if children_param in self._data_model.properties():
                linked_properties.append(children_param)
        return tuple(linked_properties)

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = _BkReactiveHTML(
            external_resources=resource_spec(type(self)),
            **self._get_properties(doc)
        )
        # See lazy_load: with lazy resource loading an undeclared component
        # still renders, so this only warns where that cannot work.
        if not self._loaded() and (comm or (root is not None and root.ref['id'] in state._views)):
            if lazy_load_available(notebook=bool(comm)):
                self.param.log(
                    param.DEBUG,
                    f'{type(self).__name__} was not imported on instantiation and will '
                    'load the resources it needs on demand. To load them up front '
                    'ensure you load it as part of the extension using:'
                    f'\n\npn.extension(\'{self._extension_name}\')\n'
                )
            else:
                where = 'a notebook' if comm else 'the served application'
                self.param.warning(
                    f'{type(self).__name__} was not imported on instantiation and may '
                    f'not render in {where}. Ensure you load it as part of the '
                    'extension using:'
                    f'\n\npn.extension(\'{self._extension_name}\')\n'
                )
        if self._extension_name:
            ReactiveMetaBase._loaded_extensions.add(self._extension_name)

        if not root:
            root = model

        ref = root.ref['id']
        data_model: DataModel = model.data # type: ignore
        self._patch_datamodel_ref(data_model, ref)
        model.update(children=self._get_children(doc, root, model, comm))
        self._register_events('dom_event', model=model, doc=doc, comm=comm)
        self._link_props(data_model, self._linked_properties, doc, root, comm)
        self._models[root.ref['id']] = (model, parent)
        return model

    def _process_event(self, event: Event) -> None:
        if not isinstance(event, DOMEvent):
            return
        cb = getattr(self, f"_{event.node}_{event.data['type']}", None)
        if cb is not None:
            cb(event)
        event_type = event.data['type']
        star_cbs = self._event_callbacks.get('*', {})
        node_cbs = self._event_callbacks.get(event.node, {})

        def match(node, pattern):
            return re.findall(re.sub(r'\{\{.*loop.index.*\}\}', r'\\d+', pattern), node)

        inline_cbs = {attr: [getattr(self, p)] for node, attr, p in self._inline_callbacks
                      if node == event.node or match(event.node, node)}
        event_cbs = (
            node_cbs.get(event_type, []) + node_cbs.get('*', []) +
            star_cbs.get(event_type, []) + star_cbs.get('*', []) +
            inline_cbs.get(event_type, [])
        )
        for cb in event_cbs:
            cb(event)

    def _update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None
    ) -> None:
        child_params = self._parser.children.values()
        new_children, model_msg, data_msg  = {}, {}, {}
        for prop, v in list(msg.items()):
            if prop in child_params:
                new_children[prop] = prop
                if self._child_config.get(prop) == 'literal':
                    data_msg[prop] = HTML_SANITIZER.clean(str(v)) if v is not None else None
                elif prop in model.data.properties():
                    data_msg[prop] = v
            elif prop in list(Reactive.param)+['events']:
                model_msg[prop] = v
            elif (
                (prop in self.param) and (
                    ((self.param[prop].precedence or 0) < 0) or
                    (isinstance(v, Viewable) and not isinstance(self.param[prop], param.ClassSelector))
                )
            ):
                continue
            elif isinstance(v, list) and all(isinstance(vs, param.Parameterized) for vs in v):
                from .io.datamodel import create_linked_datamodel
                old = getattr(model.data, prop)
                if isinstance(old, list):
                    mapping = {getattr(o, "name", o): o for o in old}
                    vals = []
                    for vs in v:
                        if (vname:=f"{root.ref['id']}-{id(vs)}") in mapping:
                            vals.append(mapping[vname])
                        else:
                            vals.append(create_linked_datamodel(vs, root))
                    v = vals
                data_msg[prop] = v
            elif isinstance(v, param.Parameterized):
                from .io.datamodel import create_linked_datamodel
                old = getattr(model.data, prop)
                if old.name == f"{root.ref['id']}-{id(v)}":
                    v = old
                else:
                    v = create_linked_datamodel(v, root)
                data_msg[prop] = v
            elif isinstance(v, str):
                data_msg[prop] = HTML_SANITIZER.clean(v)
            else:
                data_msg[prop] = v
        if new_children:
            if self._parser.looped:
                html, nodes, self._attrs = self._get_template()
                model_msg['attrs'] = self._attrs
                model_msg['nodes'] = nodes
                model_msg['html'] = escape(textwrap.dedent(html))
            children = self._get_children(doc, root, model, comm)
        else:
            children = None
        if children is not None:
            model_msg['children'] = children
        self._set_on_model(model_msg, root, model)
        self._set_on_model(data_msg, root, model.data)
        reset = {p: False for p in data_msg if p in model.event_params}
        if reset:
            self._set_on_model(reset, root, model.data)

    def on_event(self, node: str, event: str, callback: Callable) -> None:
        """
        Registers a callback to be executed when the specified DOM
        event is triggered on the named node. Note that the named node
        must be declared in the HTML. To create a named node you must
        give it an id of the form `id="name"`, where `name` will
        be the node identifier.

        Parameters
        ----------
        node: str
          Named node in the HTML identifiable via id of the form `id="name"`.
        event: str
          Name of the DOM event to add an event listener to.
        callback: callable
          A callable which will be given the DOMEvent object.
        """
        if node not in self._parser.nodes and node != '*':
            raise ValueError(f"Named node '{node}' not found. Available "
                             f"nodes include: {self._parser.nodes}.")
        self._event_callbacks[node][event].append(callback)
        events = self._get_events()
        for ref, (model, _) in self._models.copy().items():
            self._apply_update({}, {'events': events}, model, ref)

__all__ = (
    "Reactive",
    "ReactiveHTML",
    "ReactiveData"
)
