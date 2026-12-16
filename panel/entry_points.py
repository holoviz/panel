""" This module defines a function for iterating over entry points
as well as for loading them.
It is copied almost entirely from the entrypoint handling in the excellent
Hypothesis package https://github.com/HypothesisWorks/hypothesis.
"""

import importlib.metadata

from collections.abc import Iterable, Iterator


def entry_points_for(group: str) -> Iterator[importlib.metadata.EntryPoint]:
    yield from importlib.metadata.entry_points(group=group)


def entry_points_by_group(
    groups: Iterable[str]
) -> dict[str, list[importlib.metadata.EntryPoint]]:
    """
    Reads several groups at once. Reading one group already scans every
    installed distribution, so this costs the same as reading one.
    """
    entry_points = importlib.metadata.entry_points()
    return {group: list(entry_points.select(group=group)) for group in groups}


def load_entry_points(group: str) -> None:
    for entry in entry_points_for(group):  # pragma: no cover
        hook = entry.load()
        if callable(hook):
            hook()
