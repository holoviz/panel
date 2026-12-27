from __future__ import annotations

import inspect
import threading
import typing as t
import weakref

from contextlib import contextmanager

import param

from param.parameterized import _InstancePrivate, _instantiate_param_obj

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _weak_callback(method: Callable) -> tuple[Callable, list[param.parameterized.Watcher]]:
    watchers: list[param.parameterized.Watcher] = []

    # A global finalizer would keep the watchers' owners alive, possibly including the pane.
    def remove(_):
        for watcher in watchers:
            watcher.remove()
        watchers.clear()

    method_ref = weakref.WeakMethod(method, remove)

    def update(*events):
        if (callback := method_ref()) is not None:
            return callback(*events)

    return update, watchers


def watch_weakly(
    owner: param.Parameterized | type[param.Parameterized], method: Callable,
    names: str | list[str], what: str = 'value',
) -> param.parameterized.Watcher:
    """Watch parameters with a bound method without keeping its instance alive."""
    update, watchers = _weak_callback(method)
    watcher = owner.param.watch(update, names, what)
    watchers.append(watcher)
    return watcher


def watch_ref_weakly(reference: t.Any, method: Callable) -> list[param.parameterized.Watcher]:
    """Release all direct inputs of a reference when the method's instance is collected."""
    update, watchers = _weak_callback(method)
    watchers.extend(param.parameterized.watch_ref(reference, update))
    return watchers


def should_inherit(parameterized: param.Parameterized, p: str, v: t.Any) -> t.Any:
    pobj = type(parameterized).param[p]
    return v is not pobj.default and not pobj.readonly and (v is not None or pobj.allow_None)


def get_params_to_inherit(parameterized: param.Parameterized) -> dict:
    params = {}
    for p in parameterized.param:
        if p == 'name':
            continue
        v = getattr(parameterized, p)
        if should_inherit(parameterized, p, v):
            params[p] = v
    return params


def get_method_owner(meth):
    """
    Returns the instance owning the supplied instancemethod or
    the class owning the supplied classmethod.
    """
    if inspect.ismethod(meth):
        return meth.__self__


# Objects inside edit_readonly with the parameters it unlocked on them
_EDITING: dict[int, list] = {}
_EDITING_LOCK = threading.Lock()


def _init_parameter(obj: param.Parameterized, name: str, p: param.Parameter) -> param.Parameter:
    # Before Parameterized.__init__, obj.param[name] still returns the class descriptor.
    cls = type(obj)._param__private
    if not p.per_instance or cls.disable_instance_params:
        return p
    private = obj.__dict__.get('_param__private')
    if private is None:
        private = obj.__dict__['_param__private'] = _InstancePrivate(explicit_no_refs=cls.explicit_no_refs)
    if name not in private.params:
        private.params[name] = _instantiate_param_obj(p, obj)
    return private.params[name]


def _locked_parameters(parameterized: param.Parameterized | type[param.Parameterized]) -> list[tuple]:
    # Only touch the locked parameters: this runs on every value sync and
    # toggling every parameter of a widget dominated its cost.
    private = parameterized._param__private
    locked = []
    for name, p in parameterized.param.objects("existing").items():
        if not (p.readonly or p.constant):
            continue
        had_copy = p.owner is parameterized
        if isinstance(parameterized, type) or private.initialized:
            p = parameterized.param[name]
        else:
            p = _init_parameter(parameterized, name, p)
        locked.append((name, p, p.readonly, p.constant, had_copy))
    return locked


def _set_readonly_flags(
    parameterized: param.Parameterized | type[param.Parameterized],
    locked: list[tuple], events: list[tuple], *, restore: bool,
) -> BaseException | None:
    # Param cannot update a readonly reference, even if Reactive made the
    # copy before this edit (panel-material-ui<0.17 binds Page.busy this way).
    refs = getattr(parameterized._param__private, 'refs', {})
    error = None
    for name, p, readonly, constant, had_copy in locked:
        if restore and name in refs and p.owner is parameterized and (readonly or not had_copy):
            continue
        for attr, original in (('readonly', readonly), ('constant', constant)):
            value = original if restore else False
            try:
                # Defer only the notifications. Param batching would combine
                # separate calls to a watcher registered on multiple parameters.
                old = getattr(p, attr)
                object.__setattr__(p, attr, value)
                if attr in p.watchers:
                    events.append((p, attr, old, value))
            except BaseException as exc:
                if error is None:
                    error = exc
    return error


# This functionality should be contributed to param
# See https://github.com/holoviz/param/issues/379
@contextmanager
def edit_readonly(parameterized: param.Parameterized | type[param.Parameterized]) -> Iterator:
    """
    Temporarily set parameters on Parameterized object to readonly=False
    to allow editing them.
    """
    # Nested and concurrent blocks on the same object share one unlock,
    # which is undone when the last of them exits.
    key = id(parameterized)
    events: list[tuple] = []
    with _EDITING_LOCK:
        entry = _EDITING.get(key)
        if entry is None:
            locked = _locked_parameters(parameterized)
            error = _set_readonly_flags(parameterized, locked, events, restore=False)
            if error is not None:
                _set_readonly_flags(parameterized, locked, [], restore=True)
                raise error
            entry = _EDITING[key] = [0, locked]
        entry[0] += 1

    # Watchers can enter another edit, even on this same object.
    error = None
    try:
        for p, attr, old, new in events:
            p._trigger_event(attr, old, new)
        yield
    except BaseException as exc:
        error = exc

    # Finish all restoration before propagating the first failure.
    events.clear()
    with _EDITING_LOCK:
        entry[0] -= 1
        if not entry[0]:
            del _EDITING[key]
            restore_error = _set_readonly_flags(parameterized, entry[1], events, restore=True)
            if error is None:
                error = restore_error
    for p, attr, old, new in events:
        try:
            p._trigger_event(attr, old, new)
        except BaseException as exc:
            if error is None:
                error = exc
    if error is not None:
        raise error


def extract_dependencies(function):
    """
    Extract references from a method or function that declares the references.
    """
    subparameters = list(function._dinfo['dependencies'])+list(function._dinfo['kw'].values())
    params = []
    for p in subparameters:
        if isinstance(p, str):
            owner = get_method_owner(function)
            *subps, p = p.split('.')
            for subp in subps:
                owner = getattr(owner, subp, None)
                if owner is None:
                    raise ValueError(f'Cannot depend on undefined sub-parameter {p!r}.')
            if p in owner.param:
                pobj = owner.param[p]
                if pobj not in params:
                    params.append(pobj)
            else:
                for sp in extract_dependencies(getattr(owner, p)):
                    if sp not in params:
                        params.append(sp)
        elif p not in params:
            params.append(p)
    return params


def recursive_parameterized(parameterized: param.Parameterized, objects=None) -> list[param.Parameterized]:
    """
    Recursively searches a Parameterized object for other Parmeterized
    objects.
    """
    objects = [] if objects is None else objects
    objects.append(parameterized)
    for p in parameterized.param.values().values():
        if isinstance(p, param.Parameterized) and not any(p is o for o in objects):
            recursive_parameterized(p, objects)
    return objects


class CodeTheme(param.ClassSelector):
    """
    A code theme, validated when it is set rather than when it renders.
    """

    def _validate(self, val):
        super()._validate(val)
        if val is not None:
            from ..theme.code import code_theme_css
            code_theme_css(val)
