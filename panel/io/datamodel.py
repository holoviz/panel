from __future__ import annotations

import sys
import typing as t
import weakref

from functools import partial
from itertools import chain
from weakref import WeakKeyDictionary

import bokeh.core.properties as bp
import param as pm

from bokeh.core.property.bases import Property
from bokeh.document.events import ModelChangedEvent
from bokeh.model import DataModel, Model
from bokeh.models import ColumnDataSource

from ..reactive import Syncable
from ..viewable import Child, Children, Viewable
from .document import (
    _IN_THREADED_HOLD, _document_hold, _is_destroyed, unlocked,
)
from .model import _themed_values, comparable_array
from .notebook import push
from .state import set_curdoc, state


class Parameterized(Property):
    """ Accept a Parameterized object.

    This property only exists to support type validation, e.g. for "accepts"
    clauses. It is not serializable itself, and is not useful to add to
    Bokeh models directly.

    """
    def validate(self, value, detail=True):
        super().validate(value, detail)

        if isinstance(value, pm.Parameterized):
            return

        msg = "" if not detail else f"expected param.Parameterized, got {value!r}"
        raise ValueError(msg)


class PolarsDataFrame(Property):
    """ Accept Polars DataFrame values.

    This property only exists to support type validation, e.g. for "accepts"
    clauses. It is not serializable itself, and is not useful to add to
    Bokeh models directly.

    """

    def validate(self, value: t.Any, detail: bool = True) -> None:
        super().validate(value, detail)

        if 'polars' in sys.modules:
            import polars as pl
            if isinstance(value, (pl.DataFrame, pl.LazyFrame)):
                return

        msg = "" if not detail else f"expected Pandas DataFrame, got {value!r}"
        raise ValueError(msg)


class ParameterizedList(Property):
    """ Accept a list of Parameterized objects.

    This property only exists to support type validation, e.g. for "accepts"
    clauses. It is not serializable itself, and is not useful to add to
    Bokeh models directly.

    """

    def validate(self, value, detail=True):
        super().validate(value, detail)

        if isinstance(value, list) and all(isinstance(v, pm.Parameterized) for v in value):
            return

        msg = "" if not detail else f"expected list of param.Parameterized, got {value!r}"
        raise ValueError(msg)


_DATA_MODELS: WeakKeyDictionary[type[pm.Parameterized], type[DataModel]] = WeakKeyDictionary()

# The Bokeh Color property has `_default_help` set which causes
# an error to be raise when Nullable is called on it. This converter
# overrides the Bokeh _help to set it to None and avoid the error.
# See https://github.com/holoviz/panel/issues/3058
def color_param_to_ppt(p, kwargs):
    ppt = bp.Color(**kwargs)
    ppt._help = None
    return ppt


def list_param_to_ppt(p, kwargs):
    item_type = bp.Any
    if isinstance(p.item_type, tuple) and all(issubclass(t, pm.Parameterized) or t is dict for t in p.item_type):
        return bp.List(bp.Either(bp.Dict(bp.String, bp.Any), bp.Instance(DataModel))), [(ParameterizedList, lambda ps: [create_linked_datamodel(p) for p in ps])]
    elif not isinstance(p.item_type, type):
        pass
    elif issubclass(p.item_type, Viewable):
        item_type = bp.Instance(Model)
    elif issubclass(p.item_type, Model):
        item_type = bp.Instance(p.item_type)
    elif issubclass(p.item_type, pm.Parameterized):
        return bp.List(bp.Instance(DataModel)), [(ParameterizedList, lambda ps: [create_linked_datamodel(p) for p in ps])]
    return bp.List(item_type, **kwargs)

def class_selector_to_model(p, kwargs):
    if isinstance(p.class_, type) and issubclass(p.class_, Viewable):
        return bp.Nullable(bp.Instance(Model), **kwargs)
    elif isinstance(p.class_, type) and issubclass(p.class_, Model) and p.is_instance:
        return bp.Instance(p.class_, **kwargs)
    elif isinstance(p.class_, type) and issubclass(p.class_, pm.Parameterized):
        return (bp.Instance(DataModel, **kwargs), [(Parameterized, create_linked_datamodel)])
    else:
        return bp.Any(**kwargs)

def bytes_param(p, kwargs):
    kwargs['default'] = None
    return bp.Nullable(bp.Bytes, **kwargs)

def df_to_dict(df):
    if 'polars' in sys.modules:
        import polars as pl
        if isinstance(df, pl.LazyFrame):
            df = df.collect()
        if isinstance(df, pl.DataFrame):
            df = df.to_pandas()
    return ColumnDataSource._data_from_df(df)

PARAM_MAPPING = {
    pm.Array: lambda p, kwargs: bp.Array(bp.Any, **kwargs),
    pm.Boolean: lambda p, kwargs: bp.Bool(**kwargs),
    pm.Bytes: lambda p, kwargs: bytes_param(p, kwargs),
    pm.CalendarDate: lambda p, kwargs: bp.Date(**kwargs),
    pm.CalendarDateRange: lambda p, kwargs: bp.Tuple(bp.Date, bp.Date, **kwargs),
    pm.ClassSelector: class_selector_to_model,
    pm.Color: color_param_to_ppt,
    pm.DataFrame: lambda p, kwargs: (
        bp.ColumnData(bp.Any, bp.Seq(bp.Any), **kwargs),
        [(bp.PandasDataFrame, df_to_dict), (PolarsDataFrame, df_to_dict)]
    ),
    pm.DateRange: lambda p, kwargs: bp.Tuple(bp.Datetime, bp.Datetime, **kwargs),
    pm.Date: lambda p, kwargs: bp.Datetime(**kwargs),
    pm.Dict: lambda p, kwargs: bp.Dict(bp.String, bp.Any, **kwargs),
    pm.Event: lambda p, kwargs: bp.Bool(**kwargs),
    pm.Integer: lambda p, kwargs: bp.Int(**kwargs),
    pm.List: list_param_to_ppt,
    pm.Number: lambda p, kwargs: bp.Either(bp.Float, bp.Bool, **kwargs),
    pm.NumericTuple: lambda p, kwargs: bp.Any(**kwargs),
    pm.Range: lambda p, kwargs: bp.Tuple(bp.Float, bp.Float, **kwargs),
    pm.String: lambda p, kwargs: bp.String(**kwargs),
    pm.Tuple: lambda p, kwargs: bp.Any(**kwargs),
    Child: lambda p, kwargs: bp.Nullable(bp.Instance(Model), **kwargs),
    Children: lambda p, kwargs: bp.List(bp.Instance(Model), **kwargs),
}


def construct_data_model(parameterized, name=None, ignore=[], types={}, extras={}):
    """
    Dynamically creates a Bokeh DataModel class from a Parameterized
    object.

    Parameters
    ----------
    parameterized: param.Parameterized | type[param.Parameterized]
        The Parameterized class or instance from which to create the
        DataModel
    name: str or None
        Name of the dynamically created DataModel class
    ignore: list(str)
        List of parameters to ignore.
    types: dict
        A dictionary mapping from parameter name to a Parameter type,
        making it possible to override the default parameter types.
    extras: dict
        Additional properties to define on the DataModel.

    Returns
    -------
    DataModel
    """
    properties = {'themed_values': _themed_values}
    for pname in parameterized.param:
        if pname in ignore:
            continue
        p = parameterized.param[pname]
        if p.precedence and p.precedence < 0:
            continue
        ptype = types.get(pname, type(p))
        prop = PARAM_MAPPING.get(ptype)
        if isinstance(parameterized, Syncable) or (isinstance(parameterized, type) and issubclass(parameterized, Syncable)):
            pname = parameterized._property_mapping.get(pname, pname)
        if pname == 'name' or pname is None:
            continue
        nullable = getattr(p, 'allow_None', False)
        default = p.default
        if ptype is pm.String and not isinstance(p, pm.String) and default is not None:
            default = str(default)
        kwargs = {'default': default, 'help': p.doc}
        if prop is None:
            bk_prop, accepts = bp.Any(**kwargs), []
        else:
            bkp = prop(p, {} if nullable else kwargs)
            bk_prop, accepts = bkp if isinstance(bkp, tuple) else (bkp, [])
            if nullable:
                bk_prop = bp.Nullable(bk_prop, **kwargs)
        is_valid = bk_prop.is_valid(default)
        for bkp, convert in accepts:
            bk_prop = bk_prop.accepts(bkp, convert)
        properties[pname] = bk_prop
        if not is_valid:
            for tp, converter in bk_prop.alternatives:
                if tp.is_valid(default):
                    bk_prop._default = default = converter(default)
    for pname, ptype in extras.items():
        if issubclass(ptype, pm.Parameter):
            ptype = PARAM_MAPPING.get(ptype)(None, {})
        properties[pname] = ptype
    name = name or parameterized.name
    return type(name, (DataModel,), properties)


def create_linked_datamodel(obj, root=None):
    """
    Creates a Bokeh DataModel from a Parameterized class or instance
    which automatically links the parameters bi-directionally.

    Parameters
    ----------
    obj: param.Parameterized
       The Parameterized class to create a linked DataModel for.

    Returns
    -------
    DataModel instance linked to the Parameterized object.
    """
    if isinstance(obj, type) and issubclass(obj, pm.Parameterized):
        cls = obj
    elif isinstance(obj, pm.Parameterized):
        cls = type(obj)
    else:
        raise TypeError('Can only create DataModel for Parameterized class or instance.')
    if cls in _DATA_MODELS:
        model = _DATA_MODELS[cls]
    else:
        _DATA_MODELS[cls] = model = construct_data_model(obj)
    properties = model.properties()
    props = {k: v for k, v in obj.param.values().items() if k in properties}
    root_id = root.id if root else None
    if root_id:
        props['name'] = f"{root_id}-{id(obj)}"
    model = model(**props)
    changing = []
    outgoing = {}
    missing = object()

    def cb_bokeh(attr, old, new):
        if attr in outgoing:
            expected_old, expected_new = outgoing[attr]
            # monkeypatch_events wraps the event value but not the callback argument.
            while isinstance(expected_new, comparable_array) and expected_new is not new:
                expected_new = expected_new.base
            if old is expected_old or new is expected_new:
                del outgoing[attr]
                return
        try:
            changing.append(attr)
            obj.param.update(**{attr: new})
        finally:
            changing.remove(attr)

    def dispatch(attr, callback, *args, old=missing, new=missing):
        # Bokeh may convert the new value during setattr. Held events only expose new.
        previous = outgoing.get(attr)
        outgoing[attr] = (old, new)
        try:
            callback(*args)
        finally:
            if previous is None:
                outgoing.pop(attr, None)
            else:
                outgoing[attr] = previous

    def guard_held_events(doc, entry, model, attr):
        # A Python write supersedes earlier edits even if Bokeh emits no new event.
        for event in chain(doc.callbacks._held_events, entry.suspended or ()):
            if not isinstance(event, ModelChangedEvent) or event.model is not model or event.attr != attr:
                continue
            invoker = event.callback_invoker
            if invoker is None or (isinstance(invoker, partial) and invoker.func is dispatch):
                continue
            event.callback_invoker = partial(dispatch, event.attr, invoker, new=event.new)

    def set_property(model, attr, value):
        doc = model.document
        if doc is None:
            setattr(model, attr, value)
            return
        if _is_destroyed(doc):
            return
        entry = _document_hold(doc)
        with entry.lock:
            if doc.callbacks.hold_value or (entry.count and doc in _IN_THREADED_HOLD.get()):
                setattr(model, attr, value)
                guard_held_events(doc, entry, model, attr)
                return
            if entry.suspended is not None:
                guard_held_events(doc, entry, model, attr)

        # Run user callbacks outside the lock. A hold can start during the write.
        setattr(model, attr, value)
        if attr in outgoing:
            with entry.lock:
                guard_held_events(doc, entry, model, attr)

    def update_model(update):
        model = model_ref()
        if model is None:
            return
        for attr, value in update.items():
            dispatch(attr, set_property, model, attr, value, old=getattr(model, attr))

    def cb_param(*events):
        update = {
            event.name: event.new for event in events
            if event.name not in changing
        }
        model = model_ref()
        if not update or model is None:
            return
        ref = root_id or next((
            tag.removeprefix('__ref:') for tag in model.tags if tag.startswith('__ref:')
        ), None)

        view = state._views.get(ref) if ref else None
        if view is None:
            update_model(update)
            return
        _, root_model, doc, comm = view
        if _is_destroyed(doc):
            return
        if comm or state._unblocked(doc) or not doc.session_context:
            with unlocked():
                update_model(update)
            if comm and 'embedded' not in root_model.tags:
                push(doc, comm)
        else:
            with set_curdoc(doc):
                state.execute(partial(update_model, update), schedule=True)

    linked = [p for p in obj.param if p in properties]
    for p in linked:
        model.on_change(p, cb_bokeh)

    watcher = obj.param.watch(cb_param, linked)
    model_ref = weakref.ref(model, lambda _: obj.param.unwatch(watcher))

    return model
