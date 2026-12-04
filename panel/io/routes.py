"""
Helpers for routes that capture the subpath below an application's route.
"""
from __future__ import annotations

import re

_SUBPATH_ROUTE = re.compile(r'\(\?:/\(\?P<(?P<name>[A-Za-z_][A-Za-z0-9_]*)>\.\*\)\)\?$')
_SUBPATH_TEMPLATE = re.compile(r'(?:^|/)\{(?P<name>[A-Za-z_][A-Za-z0-9_]*):path\}$')


def subpath_param(route: str | None) -> str | None:
    """
    The name of the route parameter capturing the subpath of an app
    served on a route ending in ``{name:path}``, given either the route
    template or the regex it compiles to.
    """
    if not route:
        return None
    match = _SUBPATH_TEMPLATE.search(route) or _SUBPATH_ROUTE.search(route)
    return match.group('name') if match else None
