"""
Utilities for manipulating bokeh models.
"""
from __future__ import annotations

import textwrap
import threading
import typing as t

from contextlib import contextmanager
from copy import copy
from functools import cached_property, wraps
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

_DATA_EVENTS = (ModelChangedEvent, ColumnDataChangedEvent, ColumnsStreamedEvent, ColumnsPatchedEvent)
_ROW_EVENTS = (ColumnsStreamedEvent, ColumnsPatchedEvent)
_DATA_CHANGES: WeakKeyDictionary[Model, int] = WeakKeyDictionary()
# Streams that are still to be sent to every client of a session
_UNSENT_STREAMS: WeakKeyDictionary[Model, WeakSet[ColumnsStreamedEvent]] = WeakKeyDictionary()
_DATA_LOCK = threading.Lock()

def _changes_data(event: DocumentChangedEvent) -> bool:
    return (
        isinstance(event, _DATA_EVENTS) and event.attr == 'data' and
        isinstance(event.model, ColumnDataSource)
    )

def number_data_change(doc: Document, event: DocumentChangedEvent) -> None:
    """
    Numbers the changes to a data source, which shows whether a message
    contains everything that happened since its data was replaced.
    """
    # Releasing a hold can trigger the same event again.
    if not _changes_data(event) or hasattr(event, '_panel_change'):
        return
    source = event.model  # type: ignore[attr-defined]
    # Notebooks can be sent changes that other clients are not and vice versa.
    session = doc.session_context is not None and getattr(doc, '_panel_notebook_patches', None) is None
    with _DATA_LOCK:
        _DATA_CHANGES[source] = change = _DATA_CHANGES.get(source, 0) + 1
        event._panel_change = change  # type: ignore[attr-defined]
        if session and isinstance(event, ColumnsStreamedEvent) and event.setter is None:
            _UNSENT_STREAMS.setdefault(source, WeakSet()).add(event)

def _sends_live_data(event: DocumentChangedEvent) -> bool:
    if isinstance(event, ColumnDataChangedEvent):
        return event.data is None
    return (
        isinstance(event, ModelChangedEvent) and isinstance(event.new, PropertyValueColumnData)
        and event.new is getattr(event.model, event.attr)
    )

def _without_rows(event: ColumnDataChangedEvent, streams: list[ColumnsStreamedEvent]) -> ColumnDataChangedEvent:
    event = copy(event)
    # The client may have been sent the rows of the other columns already.
    event.cols = None
    event.data = {
        col: values[:max(len(values) - sum(len(stream.data.get(col, ())) for stream in streams), 0)]
        for col, values in getattr(event.model, event.attr).items()
    }
    return event

def _rows_added_since(event: DocumentPatchedEvent, later: list[t.Any]) -> list[ColumnsStreamedEvent]:
    """
    The streams the client is sent after the event, if the data did not
    change in any other way since.
    """
    change = getattr(event, '_panel_change', None)
    if not isinstance(event, ColumnDataChangedEvent) or change is None:
        return []
    with _DATA_LOCK:
        unsent = list(_UNSENT_STREAMS.get(event.model, ()))
        latest = _DATA_CHANGES.get(event.model, 0)
    streams = {getattr(e, '_panel_change', None): e for e in [*unsent, *later]}
    if len(streams) < latest - change:
        return []
    added = [streams.get(number) for number in range(change + 1, latest + 1)]
    if (
        all(isinstance(e, ColumnsStreamedEvent) and e.rollover is None for e in added)
        and all(getattr(e, '_panel_change', 0) > change for e in later)
    ):
        return t.cast('list[ColumnsStreamedEvent]', added)
    return []

class _DataChanges:
    """The changes to one data source in a message."""

    def __init__(self, source: Model):
        self.events: list[t.Any] = []
        self.seen = 0
        # How many of the events there are up to the last that changes existing
        # rows, or that adds or changes rows.
        self.last_replaced = self.last_rows = 0
        self.latest = _DATA_CHANGES.get(source, 0)

    def add(self, event: t.Any) -> None:
        self.events.append(event)
        if not isinstance(event, ColumnsStreamedEvent) or event.rollover is not None:
            self.last_replaced = len(self.events)
        if isinstance(event, _ROW_EVENTS):
            self.last_rows = len(self.events)

    @cached_property
    def missing(self) -> int:
        """The latest change that is not in the message."""
        numbers = {getattr(event, '_panel_change', None) for event in self.events}
        number = self.latest
        while number in numbers:
            number -= 1
        return number

    def include_rows(self, event: DocumentPatchedEvent) -> bool:
        """Whether rows are changed later, and every change since is in the message."""
        change = getattr(event, '_panel_change', None)
        if self.last_rows <= self.seen or change is None or change < self.missing:
            return False
        later = {getattr(e, '_panel_change', None) for e in self.events[self.seen:]}
        return later.issuperset(range(change + 1, self.latest + 1))

def separate_data_changes(events: Sequence[DocumentPatchedEvent]) -> list[DocumentPatchedEvent]:
    """
    Ensures clients do not receive streamed rows and patches twice.

    Bokeh reads replaced data when it writes the change and not when it
    was made, so the data already includes later streams and patches. If
    those only added rows, the rows are taken out of the data, since a
    table whose rows do not change keeps its editor open. Otherwise the
    later changes in the same message are dropped, which reaches exactly
    the clients that are sent the data. That needs every change since to
    be in the message, as what was sent before or is sent after it can
    rely on the others.
    """
    with _DATA_LOCK:
        for event in events:
            if isinstance(event, ColumnsStreamedEvent) and event.model in _UNSENT_STREAMS:
                _UNSENT_STREAMS[event.model].discard(event)
    changes: dict[Model, _DataChanges] = {}
    for event in events:
        if _changes_data(event):
            source = event.model  # type: ignore[attr-defined]
            if source not in changes:
                changes[source] = _DataChanges(source)
            changes[source].add(event)
    result: list[DocumentPatchedEvent] = []
    included: set[Model] = set()
    for event in events:
        if _changes_data(event):
            source = event.model  # type: ignore[attr-defined]
            if source in included:
                continue
            made = changes[source]
            made.seen += 1
            if not _sends_live_data(event):
                pass
            elif made.seen == made.last_replaced and (added := _rows_added_since(event, made.events[made.seen:])):
                event = _without_rows(t.cast('ColumnDataChangedEvent', event), added)
            elif made.include_rows(event):
                included.add(source)
                if isinstance(event, ColumnDataChangedEvent) and event.cols is not None:
                    # What is dropped can affect the other columns too.
                    event = copy(event)
                    event.cols = None
        result.append(event)
    return result

def _separates_data_changes(create: Callable[..., patch_doc]) -> classmethod:
    @wraps(create)
    def wrapper(cls, events, *args, **kwargs):
        return create(cls, separate_data_changes(events) if events else events, *args, **kwargs)
    wrapper._panel_separates_data = True  # type: ignore[attr-defined]
    return classmethod(wrapper)

if not getattr(patch_doc.create, '_panel_separates_data', False):
    patch_doc.create = _separates_data_changes(patch_doc.create.__func__)  # type: ignore[method-assign,assignment,attr-defined]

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
