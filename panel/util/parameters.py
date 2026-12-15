from __future__ import annotations

import inspect
import typing as t
import weakref

from contextlib import contextmanager

import param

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


# This functionality should be contributed to param
# See https://github.com/holoviz/param/issues/379
@contextmanager
def edit_readonly(parameterized: param.Parameterized) -> Iterator:
    """
    Temporarily set parameters on Parameterized object to readonly=False
    to allow editing them.
    """
    # Only touch the locked parameters: this runs on every value sync and
    # toggling every parameter of a widget dominated its cost.
    locked = [
        (name, p, p.readonly, p.constant)
        for name, p in parameterized.param.objects("existing").items()
        if p.readonly or p.constant
    ]
    for _, p, _, _ in locked:
        p.readonly = False
        p.constant = False
    try:
        yield
    finally:
        # Setting a value while unlocked can create a per-instance copy of a
        # class-level parameter, which has to be locked again as well. Copies
        # bound to a reference stay writable so the reference can keep
        # updating them (panel-material-ui<0.17 links Page.busy this way).
        current = parameterized.param.objects("existing")
        refs = getattr(parameterized._param__private, 'refs', {})
        for name, p, readonly, constant in locked:
            targets = [p]
            copy = current.get(name, p)
            if copy is not p and name not in refs:
                targets.append(copy)
            for q in targets:
                q.readonly = readonly
                q.constant = constant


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
