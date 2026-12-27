"""
The Swipe layout enables you to quickly compare two panels.
"""
from __future__ import annotations

import typing as t

from pathlib import Path

import param

from ..custom import Children, _BundledJSComponent
from ..io.resources import CDN_DIST, DIST_DIR
from .base import ListLike


class Swipe(ListLike, _BundledJSComponent):
    """
    Compare two panels laid out on top of each other. Drag the divider
    or focus it and use the arrow keys to reveal more of either panel.
    """

    end = param.Integer(default=100, bounds=(0, 100), doc="""
        Maximum position of the divider as a percentage of the width.""")

    objects = Children(default=[], bounds=(0, 2), doc="""
        The list of child objects that make up the layout.""")

    slider_color = param.Color(default="black", doc="""
        The color of the slider.""")

    slider_width = param.Integer(default=5, bounds=(0, 25), doc="""
        The width of the slider in pixels.""")

    start = param.Integer(default=0, bounds=(0, 100), doc="""
        Minimum position of the divider as a percentage of the width.""")

    value = param.Integer(default=50, bounds=(0, 100), doc="""
        Position of the divider as a percentage from the left edge.""")

    _bundle = DIST_DIR / 'swipe.bundle.js'
    _esm = Path(__file__).with_suffix('.js')
    _render_policy = 'manual'
    _source_transforms = {'objects': None}
    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/swipe.css']

    def __init__(self, *objects, **params):
        if not objects and not params.get('objects'):
            params['objects'] = [None, None]
        super().__init__(*objects, **params)

    @param.depends('start', 'end', watch=True, on_init=True)
    def _sync_bounds(self):
        self.param.value.bounds = (min(self.start, self.end), self.end)
        self.value = self.param.value.crop_to_bounds(self.value)

    @property
    def before(self):
        return self[0] if len(self) else None

    @before.setter
    def before(self, before):
        self[:1] = [before]

    @property
    def after(self):
        return self[1] if len(self) > 1 else None

    @after.setter
    def after(self, after):
        self[1:2] = [after] if len(self) else [None, after]
