"""
Utilities for manipulating bokeh models.
"""
from __future__ import annotations

import textwrap
import threading
import typing as t

from contextlib import contextmanager
from copy import copy
from weakref import WeakKeyDictionary, WeakSet

import numpy as np

from bokeh.core.property.wrappers import PropertyValueColumnData
from bokeh.core.serialization import Serializer
from bokeh.document import Document
from bokeh.document.events import (
    ColumnDataChangedEvent, ColumnsPatchedEvent, ColumnsStreamedEvent,
    DocumentChangedEvent, DocumentPatchedEvent, MessageSentEvent,
    ModelChangedEvent,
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

class _DataState:
    """The rows streamed to and patches made to one data source."""

    def __init__(self):
        self.changes = 0
        # The changes already included in the data sent to a notebook or to everyone else.
        self.included = {True: 0, False: 0}
        self.unsent: WeakSet[DocumentChangedEvent] = WeakSet()

_DATA_EVENTS = (ModelChangedEvent, ColumnDataChangedEvent, ColumnsStreamedEvent, ColumnsPatchedEvent)
_DATA_STATES: WeakKeyDictionary[Model, _DataState] = WeakKeyDictionary()
_DATA_LOCK = threading.Lock()

def _sends_live_data(event: DocumentChangedEvent) -> bool:
    if event.setter is not None:
        # The client that made the change is not sent it, but does need later changes.
        return False
    if isinstance(event, ColumnDataChangedEvent):
        return event.data is None
    return isinstance(event, ModelChangedEvent) and isinstance(event.new, PropertyValueColumnData)

def track_data_change(event: DocumentChangedEvent) -> None:
    """
    Numbers the changes to a data source in the order they were made, so
    that separate_data_changes knows which of them the client already has.
    """
    # Releasing a hold can trigger the same event again.
    if not isinstance(event, _DATA_EVENTS) or hasattr(event, '_panel_change'):
        return
    streamed = isinstance(event, (ColumnsStreamedEvent, ColumnsPatchedEvent))
    if not streamed and not _sends_live_data(event):
        return
    with _DATA_LOCK:
        state = _DATA_STATES.setdefault(event.model, _DataState())
        if streamed:
            state.changes += 1
            state.unsent.add(event)
        event._panel_change = state.changes  # type: ignore[union-attr]

def notebook_patch(event: DocumentPatchedEvent) -> DocumentPatchedEvent:
    """
    Copies an event for a notebook, which is sent changes at other times
    than the other clients of the Document.
    """
    patch = copy(event)
    patch.callback_invoker = None
    patch._panel_notebook = True  # type: ignore[attr-defined]
    if hasattr(patch, '_panel_change') and isinstance(patch, (ColumnsStreamedEvent, ColumnsPatchedEvent)):
        with _DATA_LOCK:
            _DATA_STATES[patch.model].unsent.add(patch)  # type: ignore[attr-defined]
    return patch

def _before_streams(event: DocumentPatchedEvent, state: _DataState, waiting: list[t.Any]) -> DocumentPatchedEvent | None:
    """
    The event with the data as it was when it was replaced, if only rows
    that are still to be sent were added since.
    """
    change = getattr(event, '_panel_change', None)
    if not isinstance(event, ColumnDataChangedEvent) or change is None:
        return None
    if any(e._panel_change <= change or not isinstance(e, ColumnsStreamedEvent) or e.rollover is not None for e in waiting):
        return None
    if len(waiting) != state.changes - change:
        return None
    if not waiting:
        return event
    event = copy(event)
    event.data = {
        col: values[:max(len(values) - sum(len(e.data.get(col, ())) for e in waiting), 0)]
        for col, values in getattr(event.model, event.attr).items()
        if event.cols is None or col in event.cols
    }
    return event

def separate_data_changes(events: Sequence[DocumentPatchedEvent]) -> list[DocumentPatchedEvent]:
    """
    Ensures the client does not receive streamed rows and patches twice.

    Bokeh reads replaced columns when it writes the change and not when it
    was made, so they include everything that happened while it waited.
    Rows that were only added are taken out again, since an unchanged
    table e.g. keeps its editor open. Otherwise what the replaced columns
    already include is dropped.
    """
    result: list[DocumentPatchedEvent] = []
    dropped: list[t.Any] = []
    with _DATA_LOCK:
        for event in events:
            state = _DATA_STATES.get(event.model) if isinstance(event, _DATA_EVENTS) else None
            if state is None:
                result.append(event)
                continue
            notebook = getattr(event, '_panel_notebook', False)
            if isinstance(event, (ColumnsStreamedEvent, ColumnsPatchedEvent)):
                state.unsent.discard(event)
                if getattr(event, '_panel_change', state.changes + 1) <= state.included[notebook]:
                    dropped.append(event)
                    continue
            elif _sends_live_data(event):
                waiting = [e for e in state.unsent if getattr(e, '_panel_notebook', False) == notebook]
                missing = any(e.model is event.model for e in dropped)
                separated = None if missing else _before_streams(event, state, waiting)
                if separated is not None:
                    state.included[notebook] = event._panel_change  # type: ignore[attr-defined]
                    event = separated
                else:
                    state.included[notebook] = state.changes
                    if isinstance(event, ColumnDataChangedEvent) and event.cols is not None:
                        # What is dropped may affect the other columns too.
                        event = copy(event)
                        event.cols = None
            result.append(event)
        if not result and dropped:
            # Bokeh cannot send an empty message.
            result.append(MessageSentEvent(dropped[-1].document, 'panel_unchanged', None))
    return result

def _create_patch(cls, events: list[DocumentPatchedEvent], **metadata: t.Any) -> patch_doc:
    return _bokeh_create_patch(cls, separate_data_changes(events), **metadata)

_bokeh_create_patch = patch_doc.create.__func__  # type: ignore[attr-defined]
patch_doc.create = classmethod(_create_patch)  # type: ignore[assignment,method-assign]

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
    patch_json = PatchJson(events=serializer.encode(separate_data_changes(patch_events)))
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
