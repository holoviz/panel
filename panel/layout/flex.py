from __future__ import annotations

import typing as t

from collections.abc import Mapping
from pathlib import Path

import param

from param.parameterized import iscoroutinefunction, resolve_ref

from ..reactive import ReactiveHTML
from .base import ListLike

if t.TYPE_CHECKING:
    from typing_extensions import Self


class FlexBox(ListLike, ReactiveHTML):
    """
    The `FlexBox` is a list-like layout (unlike `GridSpec`) that wraps objects
    into a CSS flex container.

    It has a list-like API with methods to `append`, `extend`, `clear`,
    `insert`, `pop`, `remove` and `__setitem__`, which makes it possible to
    interactively update and modify the layout. It exposes all the CSS options
    for controlling the behavior and layout of the flex box.

    Reference: https://panel.holoviz.org/reference/layouts/FlexBox.html

    :Example:

    >>> pn.FlexBox(
    ...    some_python_object, another_python_object, ...,
    ...    the_last_python_object
    ... )
    """

    align_content: t.Literal[
        'normal', 'flex-start', 'flex-end', 'center', 'space-between',
        'space-around', 'space-evenly', 'stretch', 'start', 'end',
        'baseline', 'first baseline', 'last baseline'
    ] = param.Selector(default='flex-start', objects=[
        'normal', 'flex-start', 'flex-end', 'center', 'space-between',
        'space-around', 'space-evenly', 'stretch', 'start', 'end',
        'baseline', 'first baseline', 'last baseline'], doc="""
        Defines how a flex container's lines align when there is extra
        space in the cross-axis.""")  # type: ignore[assignment, ty:invalid-assignment]

    align_items: t.Literal[
        'stretch', 'flex-start', 'flex-end', 'center', 'baseline',
        'first baseline', 'last baseline', 'start', 'end',
        'self-start', 'self-end'
    ] = param.Selector(default='flex-start', objects=[
        'stretch', 'flex-start', 'flex-end', 'center', 'baseline',
        'first baseline', 'last baseline', 'start', 'end',
        'self-start', 'self-end'], doc="""
        Defines the default behavior for how flex items are laid
        out along the cross axis on the current line.""")  # type: ignore[assignment, ty:invalid-assignment]

    flex_direction: t.Literal[
        'row', 'row-reverse', 'column', 'column-reverse'
    ] = param.Selector(default='row', objects=[
        'row', 'row-reverse', 'column', 'column-reverse'], doc="""
        This establishes the main-axis, thus defining the direction
        flex items are placed in the flex container.""")  # type: ignore[assignment, ty:invalid-assignment]

    flex_wrap: t.Literal['nowrap', 'wrap', 'wrap-reverse'] = param.Selector(
        default='wrap', objects=[
        'nowrap', 'wrap', 'wrap-reverse'], doc="""
        Whether and how to wrap items in the flex container.""")  # type: ignore[assignment, ty:invalid-assignment]

    gap = param.String(default='', doc="""
        Defines the spacing between flex items, supporting various units (px, em, rem, %, vw/vh).""")

    justify_content: t.Literal[
        'flex-start', 'flex-end', 'center', 'space-between', 'space-around',
        'space-evenly', 'start', 'end', 'left', 'right'
    ] = param.Selector(default='flex-start', objects=[
        'flex-start', 'flex-end', 'center', 'space-between', 'space-around',
        'space-evenly', 'start', 'end', 'left', 'right'], doc="""
        Defines the alignment along the main axis.""")  # type: ignore[assignment, ty:invalid-assignment]

    scroll: t.Literal[False, True, "both-auto", "y-auto", "x-auto", "both", "x", "y"] = param.Selector(
        default=False,
        objects=[False, True, "both-auto", "y-auto", "x-auto", "both", "x", "y"],
        doc="""Whether to add scrollbars if the content overflows the size
        of the container. Matches the scroll options of Column and Row.""")  # type: ignore[assignment, ty:invalid-assignment]

    _rename: t.ClassVar[Mapping[str, str | None]] = {'scroll': None}

    _template = (Path(__file__).parent / 'flexbox.html').read_text('utf-8')

    def __init__(self, *objects, **params):
        from ..pane.base import panel
        if 'sizing_mode' not in params:
            direction = params.get('flex_direction', self.flex_direction)
            if direction.startswith('row'):
                if params.get('width') is None:
                    params['sizing_mode'] = 'stretch_width'
            elif params.get('height') is None:
                params['sizing_mode'] = 'stretch_height'
        if objects:
            if 'objects' in params:
                raise ValueError(f"A {type(self).__name__}'s objects should be supplied either "
                                 "as positional arguments or as a keyword, "
                                 "not both.")
            params['objects'] = [panel(pane) for pane in objects]
        elif 'objects' in params:
            objects = params['objects']
            if not resolve_ref(objects) or iscoroutinefunction(objects):
                params['objects'] = [panel(pane) for pane in objects]
        super().__init__(**params)

    def _scroll_overflow(self, scroll: t.Any = None, direction: str | None = None) -> dict[str, str]:
        if scroll is None:
            scroll = self.scroll
        if direction is None:
            direction = self.flex_direction
        if not scroll:
            return {}
        if scroll is True:
            return (
                {'overflow-x': 'hidden', 'overflow-y': 'auto'}
                if direction.startswith('row')
                else {'overflow-x': 'auto', 'overflow-y': 'hidden'}
            )
        mapping = {
            'both-auto': {'overflow-x': 'auto', 'overflow-y': 'auto'},
            'x-auto': {'overflow-x': 'auto', 'overflow-y': 'hidden'},
            'y-auto': {'overflow-x': 'hidden', 'overflow-y': 'auto'},
            'both': {'overflow-x': 'scroll', 'overflow-y': 'scroll'},
            'x': {'overflow-x': 'scroll', 'overflow-y': 'hidden'},
            'y': {'overflow-x': 'hidden', 'overflow-y': 'scroll'},
        }
        return mapping.get(scroll, {})

    def _merged_styles(self, styles: Mapping[str, t.Any] | None) -> dict[str, t.Any]:
        overflow = self._scroll_overflow()
        merged = dict(styles or {})
        for key in ('overflow-x', 'overflow-y'):
            if key in overflow:
                merged.setdefault(key, overflow[key])
            elif key not in (self.styles or {}):
                merged.pop(key, None)
        return merged

    def _get_properties(self, doc=None) -> dict[str, t.Any]:
        props = super()._get_properties(doc)
        if self._scroll_overflow():
            props['styles'] = self._merged_styles(props.get('styles'))
        return props

    @param.depends('scroll', 'flex_direction', 'styles', watch=True)
    def _sync_scroll_styles(self):
        for model, _ in self._models.copy().values():
            model.styles = self._merged_styles(self.styles)

    def clone(self, *objects: t.Any, **params: t.Any) -> Self:
        return super().clone(*objects, **params)

    def select(self, selector=None):
        """
        Iterates over the Viewable and any potential children in the
        applying the Selector.

        Parameters
        ----------
        selector: type or callable or None
          The selector allows selecting a subset of Viewables by
          declaring a type or callable function to filter by.

        Returns
        -------
        viewables: list(Viewable)
        """
        objects = super().select(selector)
        for obj in self:
            objects += obj.select(selector)
        return objects
