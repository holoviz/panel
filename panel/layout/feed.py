from __future__ import annotations

import typing as t

import param

from ..models.feed import Feed as PnFeed, ScrollButtonClick, ScrollLatestEvent
from ..util import edit_readonly
from .base import Column

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

    from ..viewable import Viewable


class Feed(Column):
    """
    The `Feed` class inherits from the `Column` layout, thereby enabling the arrangement of
    multiple panel objects within a vertical container. However, it restrictively manages the number
    of objects displayed at any moment. This layout is particularly useful for efficiently
    rendering a substantial number of objects.

    Similar to `Column`, the `Feed` provides a list-like API, including methods such as `append`,
    `extend`, `clear`, `insert`, `pop`, `remove`, and `__setitem__`. These methods facilitate
    interactive updates and modifications to the layout.

    Reference: https://panel.holoviz.org/reference/layouts/Feed.html

    :Example:

    >>> pn.Feed(some_widget, some_pane, some_python_object, ..., python_object_1002)
    """

    load_buffer = param.Integer(default=50, bounds=(0, None), doc="""
        The number of objects loaded on each side of the visible objects.
        When scrolled halfway into the buffer, the feed will automatically
        load additional objects while unloading objects on the opposite side.""")

    scroll: t.Literal[
        False, True, "both-auto", "y-auto", "x-auto", "both", "x", "y"
    ] = param.Selector(
        default="y",
        objects=[False, True, "both-auto", "y-auto", "x-auto", "both", "x", "y"],
        doc="""Whether to add scrollbars if the content overflows the size
        of the container. If "both-auto", will only add scrollbars if
        the content overflows in either directions. If "x-auto" or "y-auto",
        will only add scrollbars if the content overflows in the
        respective direction. If "both", will always add scrollbars.
        If "x" or "y", will always add scrollbars in the respective
        direction. If False, overflowing content will be clipped.
        If True, will only add scrollbars in the direction of the container,
        (e.g. Column: vertical, Row: horizontal).""")  # type: ignore[assignment, ty:invalid-assignment]

    visible_range = param.Range(readonly=True, doc="""
        Read-only upper and lower bounds of the currently visible feed objects.
        This list is automatically updated based on scrolling.""")

    _bokeh_model: t.ClassVar[type[Model]] = PnFeed

    _direction = 'vertical'

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'objects': 'children', 'visible_range': 'visible_children',
        'load_buffer': None,
    }

    def __init__(self, *objects, **params):
        # Only a scrolling Feed clips a viewport to virtualize against, so it
        # needs a bounding height to avoid loading everything (#8661). A
        # non-scrolling Feed renders all its objects (see _synced_range) and must
        # not get a height, which would clip it rather than let the page scroll.
        if params.get('scroll', type(self).param.scroll.default):
            for height_param in ["height", "min_height", "max_height"]:
                if height_param in params:
                    break
            else:
                # sets a default height to prevent infinite load
                params["height"] = 300

        super().__init__(*objects, **params)
        self._last_synced = None
        self.param.watch(self._trigger_view_latest, 'objects')

    @param.depends("visible_range", "load_buffer", watch=True)
    def _trigger_get_objects(self):
        # A non-scrolling Feed renders every object up front (see _synced_range),
        # so there is nothing further to load as visible_range changes.
        if self.visible_range is None or not self.scroll:
            return

        # visible start, end / synced start, end
        vs, ve = self.visible_range
        ss, se = self._last_synced
        half_buffer = self.load_buffer // 2

        top_trigger = (vs - ss) < half_buffer
        bottom_trigger = (se - ve) < half_buffer
        invalid_trigger = (
            # to prevent being trapped and unable to scroll
            ve - vs < self.load_buffer and
            ve - vs < len(self.objects)
        )
        if top_trigger or bottom_trigger or invalid_trigger:
            self.param.trigger("objects")

    def _trigger_view_latest(self, event):
        if (event.type == 'triggered' or not self.view_latest or
            not event.new or event.new[-1] in event.old):
            return
        self.scroll_to_latest()

    @property
    def _synced_range(self):
        n = len(self.objects)
        if not self.scroll:
            # A non-scrolling Feed cannot clip a viewport to virtualize against,
            # so it renders every object; the frontend measures visible_range
            # against the page viewport instead (#8661).
            return (0, n)
        if self.visible_range:
            return (
                max(self.visible_range[0] - self.load_buffer, 0),
                min(self.visible_range[-1] + self.load_buffer, n)
            )
        elif self.view_latest:
            return (max(n - self.load_buffer * 2, 0), n)
        else:
            return (0, min(self.load_buffer, n))

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = super()._get_model(doc, root, parent, comm)
        self._register_events('scroll_button_click', model=model, doc=doc, comm=comm)
        return model

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        if 'visible_children' in props:
            visible = props.pop('visible_children')
            for model, _ in self._models.copy().values():
                refs = [c.ref['id'] for c in model.children]
                if visible and visible[0] in refs:
                    indexes = sorted(refs.index(v) for v in visible if v in refs)
                    break
            else:
                return super()._process_property_change(props)
            # The range the rendered children were synced from, which the
            # current visible_range and load_buffer may no longer give.
            offset = (self._last_synced or self._synced_range)[0]
            n = len(self.objects)
            visible_range = [
                max(offset + indexes[0], 0),
                min(offset + indexes[-1], n)
            ]
            if visible_range[0] >= visible_range[1]:
                visible_range[0] = visible_range[1] - self.load_buffer
            props['visible_range'] = tuple(visible_range)
        return super()._process_property_change(props)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        params.pop('visible_range', None)
        return super()._process_param_change(params)

    def _get_objects(
        self, model: Model, old_objects: list[Viewable], doc: Document,
        root: Model, comm: Comm | None = None
    ):
        # If no previously visible objects are visible now, reset the visible range
        events = self._in_process__events.get(doc, {})
        current_objects = list(self.objects)
        current_ids = {id(obj) for obj in current_objects}
        if self._last_synced and 'visible_range' not in events and not any(id(obj) in current_ids for obj in old_objects[slice(*self._last_synced)]):
            with edit_readonly(self):
                self.visible_range = None

        from ..pane.base import RerenderError
        new_models, old_models = [], []
        self._last_synced = self._synced_range

        for obj in old_objects:
            if id(obj) not in current_ids:
                obj._release_model(root, model)

        ref = root.ref['id']
        for i in range(*self._last_synced):
            pane = current_objects[i]
            if ref in pane._models:
                old_models.append(pane._models[ref][0])
            try:
                child = pane._acquire_model(doc, root, model, comm)
            except RerenderError as e:
                if e.layout is not None and e.layout is not self:
                    raise e
                e.layout = None
                return self._get_objects(model, current_objects[:i], doc, root, comm)
            new_models.append(child)
        return new_models, old_models

    def _process_event(self, event: ScrollButtonClick | None = None) -> None:
        """
        Process a scroll button click event.
        """
        if not self.visible_range:
            return

        n = len(self.objects)
        n_visible = self.visible_range[-1] - self.visible_range[0]
        with edit_readonly(self):
            # plus one to center on the last object
            self.visible_range = (min(max(n - n_visible + 1, 0), n), n)

    def scroll_to(self, index: int):
        """
        Scrolls to the object at the provided index, loading it if necessary.

        Parameters
        ----------
        index: int
            Index of the object to scroll to.
        """
        n = len(self.objects)
        if self._last_synced and 0 <= index < n:
            start, end = self._last_synced
            vs, ve = self.visible_range or (0, 1)
            last = min(index + max(ve - vs, 1), n)
            if index < start or last > end:
                with edit_readonly(self):
                    self.visible_range = (index, last)
                # The update may only be scheduled, leaving _last_synced outdated
                start = self._synced_range[0]
            index -= start
        super().scroll_to(index)

    def scroll_to_latest(self, scroll_limit: float | None = None) -> None:
        """
        Scrolls the Feed to the latest entry.

        Parameters
        ----------
        scroll_limit : float, optional
            Maximum pixel distance from the latest object in the Feed to
            trigger scrolling. If the distance exceeds this limit, scrolling will not occur.
            If this is not set, it will always scroll to the latest while setting this to 0 disables scrolling.
        """
        rerender = self._last_synced and self._last_synced[-1] < len(self.objects)
        if rerender:
            self._process_event()
        self._send_event(ScrollLatestEvent, rerender=rerender, scroll_limit=scroll_limit)
