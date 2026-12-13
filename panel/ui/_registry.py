"""
Resolves the components that separately installed packages register in the
``panel.ui.pane``, ``panel.ui.widgets`` and ``panel.ui.layout`` entry point
groups, so that they can be imported from the matching ``panel.ui`` module and
from the flat ``panel.ui`` namespace::

    [project.entry-points."panel.ui.pane"]
    VTK = "panel_vtk:VTK"

The groups are only read the first time a name the namespaces do not define is
requested, and a registered component is only imported when it is requested.
"""
from __future__ import annotations

import sys

from typing import TYPE_CHECKING, Any

import param

if TYPE_CHECKING:
    from importlib.metadata import EntryPoint

GROUPS: dict[str, str] = {
    'pane': 'panel.ui.pane',
    'widgets': 'panel.ui.widgets',
    'layout': 'panel.ui.layout',
}

# Components that moved out of Panel, keyed by namespace and mapped to the
# package that now registers them, e.g. {'pane': {'VTK': 'panel-vtk'}}
_moved: dict[str, dict[str, str]] = {namespace: {} for namespace in GROUPS}

_entry_points: dict[str, dict[str, EntryPoint]] | None = None

_components: dict[tuple[str, str], Any] = {}

_ambiguous_warned: set[str] = set()


def _package(entry_point: EntryPoint) -> str:
    return getattr(entry_point.dist, 'name', None) or entry_point.value


def _builtin_names() -> set[str]:
    # A name panel.ui defines in any of these modules is taken in all of them,
    # so the flat namespace never disagrees with the module namespaces.
    modules = ('panel.ui', *GROUPS.values())
    return {
        name for module in modules
        for name in getattr(sys.modules.get(module), '__all__', ())
    }


def _registered() -> dict[str, dict[str, EntryPoint]]:
    global _entry_points
    if _entry_points is not None:
        return _entry_points
    from ..entry_points import entry_points_by_group
    builtin = _builtin_names()
    groups = entry_points_by_group(GROUPS.values())
    registered: dict[str, dict[str, EntryPoint]] = {}
    for namespace, group in GROUPS.items():
        components = registered[namespace] = {}
        for entry_point in groups[group]:
            name, package = entry_point.name, _package(entry_point)
            if name in builtin:
                param.main.param.log(
                    param.DEBUG,
                    f'Ignoring the {name!r} component registered in the '
                    f'{group!r} entry point group by {package} since panel.ui '
                    'defines a component of the same name.'
                )
            elif name in components:
                first = components[name]
                param.main.param.warning(
                    f'The {name!r} component is registered in the {group!r} '
                    f'entry point group by both {_package(first)} and '
                    f'{package}, using the former.'
                )
            else:
                components[name] = entry_point
    _entry_points = registered
    return registered


def names(namespace: str | None = None) -> list[str]:
    """
    The component names registered in a namespace, or in all of them for
    the flat ``panel.ui`` namespace.
    """
    registered = _registered()
    namespaces = [namespace] if namespace else list(GROUPS)
    return [name for ns in namespaces for name in registered[ns]]


def _load(namespace: str, entry_point: EntryPoint) -> Any:
    key = (namespace, entry_point.name)
    if key not in _components:
        try:
            _components[key] = entry_point.load()
        except Exception as e:
            # Raised from a module __getattr__, an AttributeError would be
            # reported as the name not existing and hide the cause.
            raise ImportError(
                f'Could not import the {entry_point.name!r} component that '
                f'{_package(entry_point)} registers in the '
                f'{GROUPS[namespace]!r} entry point group as '
                f'{entry_point.value!r}: {type(e).__name__}: {e}'
            ) from e
    return _components[key]


def resolve(namespace: str | None, name: str) -> Any:
    """
    Returns the component registered under a name in a namespace, or in any
    namespace for the flat ``panel.ui`` namespace, where a name registered
    in several namespaces resolves in the order pane, widgets, layout.

    Raises an AttributeError if the name is not registered and an
    ImportError if the component moved out of Panel or fails to import.
    """
    module = 'panel.ui' if namespace is None else f'panel.ui.{namespace}'
    if name.startswith('_'):
        raise AttributeError(f'module {module!r} has no attribute {name!r}')
    registered = _registered()
    namespaces = [namespace] if namespace else list(GROUPS)
    matches = [(ns, registered[ns][name]) for ns in namespaces if name in registered[ns]]
    if not matches:
        for ns in namespaces:
            if package := _moved[ns].get(name):
                raise ImportError(
                    f'panel.ui.{ns}.{name} has moved out of Panel into the '
                    f'{package} package. Install it with `pip install {package}`.'
                )
        raise AttributeError(f'module {module!r} has no attribute {name!r}')
    ns, entry_point = matches[0]
    others = [(o, ep) for o, ep in matches[1:] if ep.value != entry_point.value]
    if others and name not in _ambiguous_warned:
        _ambiguous_warned.add(name)
        clashes = ', '.join(f'panel.ui.{o} by {_package(ep)}' for o, ep in others)
        param.main.param.warning(
            f'The {name!r} component is registered in panel.ui.{ns} by '
            f'{_package(entry_point)} and in {clashes}. panel.ui.{name} '
            f'resolves to the former, import it from panel.ui.{ns} to be explicit.'
        )
    return _load(ns, entry_point)
