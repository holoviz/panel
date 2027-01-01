from __future__ import annotations

import typing as t

from pathlib import Path

import param

from ..config import config
from ..custom import Children, _BundledJSComponent
from ..io.resources import CDN_DIST, DIST_DIR
from .grid import GridSpec

if t.TYPE_CHECKING:
    from collections.abc import Mapping

GRIDSTACK_VERSION = '14.1.1'


class GridStack(_BundledJSComponent, GridSpec):  # type: ignore[misc, override]
    """
    The `GridStack` layout allows arranging multiple Panel objects in a grid
    using a simple API to assign objects to individual grid cells or to a grid
    span.

    Other layout containers function like lists, but a `GridSpec` has an API
    similar to a 2D array, making it possible to use 2D assignment to populate,
    index, and slice the grid.

    Reference: https://panel.holoviz.org/reference/layouts/GridStack.html

    :Example:

    >>> pn.extension()
    >>> gstack = GridStack(sizing_mode='stretch_both')
    >>> gstack[ : , 0: 3] = pn.Spacer(styles=dict(background='red'))
    >>> gstack[0:2, 3: 9] = pn.Spacer(styles=dict(background='green'))
    >>> gstack[2:4, 6:12] = pn.Spacer(styles=dict(background='orange'))
    >>> gstack[4:6, 3:12] = pn.Spacer(styles=dict(background='blue'))
    >>> gstack[0:2, 9:12] = pn.Spacer(styles=dict(background='purple'))
    """

    allow_drag = param.Boolean(default=True, doc="""
        Allow dragging the grid cells.""")

    allow_resize = param.Boolean(default=True, doc="""
        Allow resizing the grid cells.""")

    state: list[dict[str, t.Any]] = param.List(item_type=dict, doc="""
        Current state of the grid (updated as items are resized and
        dragged).""")  # type: ignore[assignment, ty:invalid-assignment]

    _item_ids = param.List(item_type=str)

    _items = Children()

    _bundle = DIST_DIR / 'gridstack.bundle.js'
    _esm = Path(__file__).with_suffix('.js')
    _esm_css = 'gridstack/dist/gridstack.min.css'
    _importmap = {'imports': {'gridstack': f'https://esm.sh/gridstack@{GRIDSTACK_VERSION}'}}
    _render_policy = 'manual'

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'nrows': 'nrows', 'ncols': 'ncols', 'objects': None,
    }

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/gridstack.css']

    # GridSpec already traverses the children exposed to JS through _items.
    select = GridSpec.select

    def __init__(self, **params):
        super().__init__(**params)
        self._update_sizing()

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        if not self._bundle_path:
            props['css_bundle'] = f'@import url("{config.npm_cdn}/gridstack@{GRIDSTACK_VERSION}/dist/gridstack.min.css");'
        return props

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        # A stale or duplicate state may already have been rejected by _update_objects.
        if 'state' in props:
            props['state'] = self.state
        return props

    def _positions(self):
        return [
            dict(id=str(id(obj)), x0=x0 or 0, y0=y0 or 0, x1=x1 or self.ncols, y1=y1 or self.nrows)
            for (y0, x0, y1, x1), obj in self.objects.items()
        ]

    @param.depends('state', watch=True)
    def _update_objects(self):
        positions = self._positions()
        if self.state == positions:
            return
        objects = {str(id(obj)): obj for obj in self}
        # A drag can arrive after another session has replaced a cell.
        if len(self.state) != len(objects) or {p['id'] for p in self.state} != objects.keys():
            self.state = positions
            return
        new_objects = {
            (p['y0'], p['x0'], p['y1'], p['x1']): objects[p['id']]
            for p in self.state
        }
        if len(new_objects) != len(objects):
            self.state = positions
            return
        self.objects = new_objects

    @param.depends('objects', 'ncols', 'nrows', 'width', 'height', 'sizing_mode', watch=True)
    def _update_sizing(self):
        if self._updating:
            return
        positions = self._positions()
        items = list(self)
        if items != self._items:
            self.param.update(_item_ids=[p['id'] for p in positions], _items=items, state=positions)
        elif positions != self.state:
            self.state = positions
        for pos, obj in zip(positions, items):
            width = pos['x1'] - pos['x0']
            height = pos['y1'] - pos['y0']
            properties = {}
            if self.sizing_mode not in ('fixed', None):
                properties['sizing_mode'] = self.sizing_mode
            if self.width and self.ncols and self.sizing_mode in (None, 'fixed', 'stretch_height', 'scale_height'):
                properties['width'] = int(width * self.width / self.ncols)
            if self.height and self.nrows and self.sizing_mode in (None, 'fixed', 'stretch_width', 'scale_width'):
                properties['height'] = int(height * self.height / self.nrows)
            obj.param.update(**{
                k: v for k, v in properties.items()
                if not obj.param[k].readonly and getattr(obj, k) != v
            })
