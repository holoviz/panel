from __future__ import annotations

import typing as t

from pathlib import Path

import param

from param.parameterized import iscoroutinefunction, resolve_ref

from ..io.resources import CDN_DIST
from ..reactive import ReactiveHTML
from .base import _SCROLL_MAPPING, ListLike

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.document import Document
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
        of the container. If True or "both-auto", will add scrollbars in
        whichever direction the content overflows. If "x-auto" or "y-auto",
        will only add scrollbars if the content overflows in the
        respective direction. If "both", will always add scrollbars.
        If "x" or "y", will always add scrollbars in the respective
        direction.""")  # type: ignore[assignment, ty:invalid-assignment]

    _rename: t.ClassVar[Mapping[str, str | None]] = {'scroll': None}

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {'scroll': None}

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/listpanel.css']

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

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        if self.scroll and 'css_classes' in params:
            scroll_class = _SCROLL_MAPPING.get(self.scroll, 'scrollable')
            params = dict(params, css_classes=(params['css_classes'] or []) + [scroll_class])
        return super()._process_param_change(params)

    def _update_properties(self, *events: param.parameterized.Event, doc: Document) -> dict[str, t.Any]:
        properties = super()._update_properties(*events, doc=doc)
        if 'css_classes' not in properties and any(e.name == 'scroll' for e in events):
            properties.update(self._process_param_change({'css_classes': self.css_classes}))
        return properties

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
