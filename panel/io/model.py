"""
Utilities for manipulating bokeh models.
"""
from __future__ import annotations

import textwrap
import threading
import typing as t

from contextlib import contextmanager, nullcontext
from copy import copy
from functools import wraps
from weakref import WeakKeyDictionary, WeakSet

import numpy as np

from bokeh.core.property.wrappers import PropertyValueColumnData
from bokeh.core.serialization import Serializer
from bokeh.document import Document
from bokeh.document.events import (
    ColumnDataChangedEvent, ColumnsPatchedEvent, ColumnsStreamedEvent,
    DocumentChangedEvent, DocumentPatchedEvent, ModelChangedEvent,
)
from bokeh.document.json import PatchJson
from bokeh.model import DataModel
from bokeh.models import ColumnDataSource, FlexBox, Model
from bokeh.protocol.messages.patch_doc import patch_doc

from .state import state

if t.TYPE_CHECKING:
    from collections.abc import (
        Callable, Iterable, Iterator, Sequence,
    )

    from bokeh.protocol.message import Message

#---------------------------------------------------------------------
# Private API
#---------------------------------------------------------------------

class comparable_array(np.ndarray):
    """
    Array subclass that allows comparisons.
    """

    def __eq__(self, other: t.Any) -> bool:
        return np.array_equal(self, other, equal_nan=True)

    def __ne__(self, other: t.Any) -> bool:
        return not np.array_equal(self, other, equal_nan=True)

def monkeypatch_events(events: Sequence[DocumentChangedEvent]) -> None:
    """
    Patch events applies patches to events that are to be dispatched
    avoiding various issues in Bokeh.
    """
    for e in events:
        # Patch ColumnDataChangedEvents which reference non-existing columns
        if isinstance(getattr(e, 'hint', None), ColumnDataChangedEvent):
            e.hint.cols = None # type: ignore
        # Patch ModelChangedEvents which change an array property (see https://github.com/bokeh/bokeh/issues/11735)
        elif (isinstance(e, ModelChangedEvent) and isinstance(e.model, DataModel) and
              isinstance(e.new, np.ndarray)):
                new_array = comparable_array(e.new.shape, e.new.dtype, e.new)
                e.new = new_array
                e.serializable_new = new_array

class _QueuedData:
    """Changes to one data source that are sent with the data it has when they are written."""

    def __init__(self):
        self.lock = threading.Lock()
        self.replaced = 0
        self.events: WeakSet[DocumentPatchedEvent] = WeakSet()
        # Changes that were given the data as it was, see _keep_queued_data.
        self.kept: WeakSet[DocumentPatchedEvent] = WeakSet()

_DATA_EVENTS = (ModelChangedEvent, ColumnDataChangedEvent, ColumnsStreamedEvent, ColumnsPatchedEvent)
_QUEUED_DATA: WeakKeyDictionary[Model, _QueuedData] = WeakKeyDictionary()

def _sends_live_data(event: DocumentChangedEvent) -> bool:
    if isinstance(event, ColumnDataChangedEvent):
        return event.data is None
    return isinstance(event, ModelChangedEvent) and isinstance(event.new, PropertyValueColumnData)

def queue_data_change(event: DocumentChangedEvent, sent: bool = False) -> None:
    """
    Registers a change that is about to be held or sent. Streams and
    patches that follow it must not be included in its data.
    """
    if _sends_live_data(event):
        queued = _QUEUED_DATA.setdefault(event.model, _QueuedData())  # type: ignore[attr-defined]
        with queued.lock:
            queued.replaced += 1
            queued.events.add(event)  # type: ignore[arg-type]
            event._panel_sent = sent  # type: ignore[attr-defined]

def resend_client_data(event: DocumentChangedEvent) -> DocumentChangedEvent:
    """
    A client is not sent the changes it made, but a replacement that was
    still queued overwrites them there, so it needs all of the data.
    """
    if event.setter is None or not isinstance(event, _DATA_EVENTS) or hasattr(event, '_panel_triggered'):
        return event
    event._panel_triggered = True  # type: ignore[union-attr]
    queued = _QUEUED_DATA.get(event.model)
    if queued is None:
        return event
    with queued.lock:
        overwritten = any(kept.setter is not event.setter for kept in queued.kept)
    if not overwritten or event.attr != 'data':
        return event
    return ColumnDataChangedEvent(
        event.document, event.model, event.attr, callback_invoker=event.callback_invoker
    )

@contextmanager
def data_change_callbacks(event: DocumentChangedEvent) -> Iterator[list[DocumentChangedEvent]]:
    """
    Runs the callbacks of a change, whose own changes are sent first.
    Yields a list that holds the event to send after them.
    """
    events = [event]
    live = _sends_live_data(event)
    if not live and not isinstance(event, (ColumnsStreamedEvent, ColumnsPatchedEvent)):
        yield events
        return
    queued = _QUEUED_DATA.setdefault(event.model, _QueuedData())  # type: ignore[attr-defined]
    with queued.lock:
        queued.events.discard(event)  # type: ignore[arg-type]
        replaced = queued.replaced
    yield events
    if not live and queued.replaced != replaced:
        # The client already has the replaced data, which included these rows.
        events[0] = replacement = ColumnDataChangedEvent(
            event.document, event.model, event.attr, setter=event.setter  # type: ignore[attr-defined]
        )
        if hasattr(event, '_panel_patch_connection'):
            replacement._panel_patch_connection = event._panel_patch_connection  # type: ignore[attr-defined]

def keeps_data(event: DocumentChangedEvent) -> bool:
    """Whether rows were added or patched after this change."""
    return getattr(event, '_panel_keeps_data', False)

def notebook_patch(event: DocumentPatchedEvent) -> DocumentPatchedEvent:
    """
    Copies an event for a notebook, which is sent changes at other times
    than the other clients of the Document.
    """
    patch = copy(event)
    patch.callback_invoker = None
    queue_data_change(patch, sent=True)
    return patch

def _copy_column(values: t.Any) -> t.Any:
    # Patches can also change an array inside a column.
    if isinstance(values, list):
        return [v.copy() if isinstance(v, np.ndarray) else v for v in values]
    values = copy(values)
    if isinstance(values, np.ndarray) and values.dtype == object:
        for i, value in enumerate(values):
            if isinstance(value, np.ndarray):
                values[i] = value.copy()
    return values

def _keep_queued_data(data: PropertyValueColumnData, doc: Document | None, source: Model) -> None:
    """
    Bokeh only reads replaced data when it writes the change. Gives the
    changes still in a queue the data as it is before rows are added or
    patched, otherwise the client receives those twice.
    """
    queued = _QUEUED_DATA.get(source)
    if queued is None or not queued.events:
        return
    from .document import held_events

    # What is not held overtakes the changes that are, which then have to include it.
    held = {id(event) for event in held_events(doc)}
    with queued.lock:
        events: list[t.Any] = [
            event for event in queued.events if event._panel_sent or id(event) in held  # type: ignore[attr-defined]
        ]
        if not events:
            return
        partial = all(isinstance(event, ColumnDataChangedEvent) and event.cols is not None for event in events)
        columns = {col for event in events for col in event.cols} if partial else set(data)
        kept = {col: _copy_column(values) for col, values in data.items() if col in columns}
        for event in events:
            queued.events.discard(event)
            queued.kept.add(event)
            if isinstance(event, ColumnDataChangedEvent):
                event.data = kept
                continue
            if event.new is data:
                event.new = kept
            # A later change has to stay behind the added rows.
            event.combine = lambda _: False
            event._panel_keeps_data = True

def _keeps_queued_data(method: Callable[..., None]) -> Callable[..., None]:
    @wraps(method)
    def wrapper(self, doc, source, *args, **kwargs):
        _keep_queued_data(self, doc, source)
        return method(self, doc, source, *args, **kwargs)
    wrapper._panel_keeps_queued_data = True  # type: ignore[attr-defined]
    return wrapper

def _serializes_queued_data(method: Callable[..., t.Any]) -> Callable[..., t.Any]:
    @wraps(method)
    def wrapper(self, serializer):
        if not _sends_live_data(self):
            return method(self, serializer)
        queued = _QUEUED_DATA.get(self.model)
        # Another thread must not add rows while the data is read.
        with queued.lock if queued else nullcontext():
            return method(self, serializer)
    return wrapper

if not getattr(PropertyValueColumnData._stream, '_panel_keeps_queued_data', False):
    PropertyValueColumnData._stream = _keeps_queued_data(PropertyValueColumnData._stream)  # type: ignore[method-assign]
    PropertyValueColumnData._patch = _keeps_queued_data(PropertyValueColumnData._patch)  # type: ignore[method-assign]
    ColumnDataChangedEvent.to_serializable = _serializes_queued_data(  # type: ignore[method-assign]
        ColumnDataChangedEvent.to_serializable
    )
    ModelChangedEvent.to_serializable = _serializes_queued_data(  # type: ignore[method-assign]
        ModelChangedEvent.to_serializable
    )

#---------------------------------------------------------------------
# Public API
#---------------------------------------------------------------------

class JSCode:

    def __init__(self, js_code):
        self.js_code = js_code

try:
    Serializer.register(JSCode, lambda obj, __: f"--x_x--0_0--{obj.js_code}--x_x--0_0--")  # type: ignore
except AssertionError:
    pass

def diff(
    doc: Document, binary: bool = True, events: list[DocumentChangedEvent] | None = None
) -> Message[t.Any] | None:
    """
    Returns a json diff required to update an existing plot with
    the latest plot data.
    """
    if events is None:
        events = list(doc.callbacks._held_events)
    if not events or state._hold:
        return None

    patch_events = [event for event in events if isinstance(event, DocumentPatchedEvent)]
    if not patch_events:
        return None
    monkeypatch_events(patch_events)
    serializer = Serializer(references=doc.models.synced_references, deferred=binary)
    patch_json = PatchJson(events=serializer.encode(patch_events))
    header = patch_doc.create_header()
    msg = patch_doc(header, {'use_buffers': binary}, patch_json)
    doc.callbacks._held_events = [e for e in doc.callbacks._held_events if e not in patch_events]
    doc.models.flush_synced(lambda model: not serializer.has_ref(model))
    if binary:
        for buffer in serializer.buffers:
            msg.add_buffer(buffer)
    return msg

def remove_root(obj: Model, replace: Document | None = None, skip: set[Model] | None = None) -> set[Model]:
    """
    Removes the document from any previously displayed bokeh object
    """
    models = set()
    for model in obj.select({'type': Model}):
        if skip and model in skip:
            continue
        prev_doc = model.document
        model._document = None
        if prev_doc:
            prev_doc.remove_root(model)
        if replace:
            model._document = replace
        models.add(model)
    return models

def add_to_doc(obj: Model, doc: Document, hold: bool = False, skip: set[Model] | None = None):
    """
    Adds a model to the supplied Document removing it from any existing Documents.
    """
    # Add new root
    models = remove_root(obj, skip=skip)
    doc.add_root(obj)
    if doc.callbacks.hold_value is None and hold:
        doc.hold()
    return models

def patch_cds_msg(model, msg):
    """
    Required for handling messages containing JSON serialized typed
    array from the frontend.
    """
    for event in msg.get('content', {}).get('events', []):
        if event.get('kind') != 'ModelChanged' or event.get('attr') != 'data':
            continue
        cds = model.select_one({'id': event.get('model').get('id')})
        if not isinstance(cds, ColumnDataSource):
            continue
        for col, values in event.get('new', {}).items():
            if isinstance(values, dict):
                event['new'][col] = [v for _, v in sorted(values.items())]

_DEFAULT_IGNORED_REPR = frozenset(['children', 'text', 'name', 'toolbar', 'renderers', 'below', 'center', 'left', 'right'])

def bokeh_repr(obj: Model, depth: int = 0, ignored: Iterable[str] | None = None) -> str:
    """
    Returns a string repr for a bokeh model, useful for recreating
    panel objects using pure bokeh.
    """
    if ignored is None:
        ignored = _DEFAULT_IGNORED_REPR

    from ..viewable import Viewable
    if isinstance(obj, Viewable):
        obj = obj.get_root(Document())

    r = ""
    cls = type(obj).__name__
    properties = sorted(obj.properties_with_values(include_defaults=False).items())
    props = []
    for k, v in properties:
        if k in ignored:
            continue
        if isinstance(v, Model):
            v = f'{type(v).__name__}()'
        else:
            v = repr(v)
        if len(v) > 30:
            v = v[:30] + '...'
        props.append(f'{k}={v}')
    props_repr = ', '.join(props)
    if isinstance(obj, FlexBox):
        r += f'{cls}(children=[\n'
        for child_obj in obj.children: # type: ignore
            r += textwrap.indent(bokeh_repr(child_obj, depth=depth+1) + ',\n', '  ')
        r += f'], {props_repr})'
    else:
        r += f'{cls}({props_repr})'
    return r

@contextmanager
def _discard_events(
    doc: Document, discard: Callable[[DocumentChangedEvent], bool] | None = None
) -> Iterator[None]:
    from .document import _document_hold  # document imports monkeypatch_events

    with _document_hold(doc).lock:
        callbacks = doc.callbacks
        held = callbacks.hold_value
        start = len(callbacks._held_events)
        callbacks._hold = 'collect'
        try:
            yield
        finally:
            callbacks._hold = held
            events = callbacks._held_events
            if discard is None:
                del events[start:]
            else:
                events[start:] = [e for e in events[start:] if not discard(e)]

def apply_changes_without_dispatch(doc, model, changes):
    def matches(event):
        return (
            isinstance(event, ModelChangedEvent) and event.model is model and
            event.attr in changes and event.new is changes[event.attr]
        )

    with _discard_events(doc, matches):
        model.update(**changes)
