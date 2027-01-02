"""
Defines Player widgets which offer media-player like controls.
"""
from __future__ import annotations

import typing as t

import param

from ..config import config
from ..io.resources import CDN_DIST
from ..models.widgets import (
    DiscretePlayer as _BkDiscretePlayer, Player as _BkPlayer,
)
from ..util import indexOf, isIn
from .base import Widget
from .select import SelectBase

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.model import Model


class PlayerBase(Widget):

    direction = param.Integer(default=0, doc="""
        Current play direction of the Player (-1: playing in reverse,
        0: paused, 1: playing)""")

    interval = param.Integer(default=500, doc="""
        Interval between updates, in milliseconds. Default is 500, i.e.
        two updates per second.""")

    loop_policy: t.Literal['once', 'loop', 'reflect'] = param.Selector(
        default='once', objects=['once', 'loop', 'reflect'], doc="""
        Policy used when player hits last frame""")  # type: ignore[assignment, ty:invalid-assignment]

    preview_duration = param.Integer(default=1500, bounds=(0, None), doc="""
        Duration (in milliseconds) for showing the current FPS when clicking
        the slower/faster buttons, before reverting to the icon.""")

    show_loop_controls = param.Boolean(default=True, doc="""
        Whether the loop controls radio buttons are shown""")

    show_value = param.Boolean(default=False, doc="""
        Whether to show the widget value""")

    step = param.Integer(default=1, bounds=(1, None), doc="""
        Number of frames to step forward and back by on each event.""")

    height = param.Integer(default=80, allow_None=True)

    value_align: t.Literal["start", "center", "end"] = param.Selector(
        objects=["start", "center", "end"], doc="""
        Location to display the value of the slider
        ("start", "center", "end")""")  # type: ignore[assignment, ty:invalid-assignment]

    width = param.Integer(default=510, allow_None=True, doc="""
      Width of this component. If sizing_mode is set to stretch
      or scale mode this will merely be used as a suggestion.""")

    scale_buttons = param.Number(default=1, doc="""
        The scaling factor to resize the buttons.""")

    visible_buttons = param.List(default=[
        'slower', 'first', 'previous', 'reverse', 'pause', 'play', 'next', 'last', 'faster'
    ], doc="""The buttons to display on the player.""")

    visible_loop_options = param.List(default=[
        'once', 'loop', 'reflect'
    ], doc="The loop options to display on the player.")

    _widget_type: t.ClassVar[type[Model]] = _BkPlayer

    _stylesheets: t.ClassVar[list[str]] = [f"{CDN_DIST}css/player.css"]

    __abstract = True

    def __init__(self, **params):
        if 'value' in params and 'value_throttled' in self.param:
            params['value_throttled'] = params['value']
        super().__init__(**params)
        self._sync_loop_policy()
        self._internal_callbacks.append(self.param.watch(self._sync_loop_policy, 'visible_loop_options'))

    def _sync_loop_policy(self, event=None):
        if self.visible_loop_options and self.loop_policy not in self.visible_loop_options:
            self.loop_policy = self.visible_loop_options[0]

    def _apply_throttling(self, props: dict[str, t.Any]) -> None:
        if config.throttled:
            props.pop('value', None)
            if 'value_throttled' in props:
                props['value'] = props['value_throttled']

    def play(self):
        self.direction = 1

    def pause(self):
        self.direction = 0

    def reverse(self):
        self.direction = -1



class Player(PlayerBase):
    """
    The `Player` provides controls to play and skip through a number of
    frames defined by explicit start and end values.  The speed at
    which the widget plays is defined by the `interval` (in milliseconds), but it is also
    possible to skip frames using the `step` parameter.

    Reference: https://panel.holoviz.org/reference/widgets/Player.html

    :Example:

    >>> Player(label='Player', start=0, end=100, value=32, loop_policy='loop', value_align='center')
    """

    start = param.Integer(default=0, doc="Lower bound on the slider value")

    end = param.Integer(default=10, doc="Upper bound on the slider value")

    value = param.Integer(default=0, doc="Current player value")

    value_throttled = param.Integer(default=0, constant=True, doc="""
        Current throttled player value.""")

    _supports_embed: bool = True

    def __init__(self, **params):
        if 'length' in params:
            if 'start' in params or 'end' in params:
                raise ValueError('Supply either length or start and end to Player not both')
            params['start'] = 0
            params['end'] = params.pop('length')-1
        elif params.get('start', 0) > 0 and 'value' not in params:
            params['value'] = params['start']
        super().__init__(**params)

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        self._apply_throttling(props)
        return super()._process_property_change(props)

    def _get_embed_state(self, root, values=None, max_opts=3):
        if values is None:
            values = list(range(self.start, self.end + 1, self.step))
        return (self, self._models[root.ref['id']][0], values,
                lambda x: x.value, 'value', 'cb_obj.value')



class DiscretePlayer(PlayerBase, SelectBase):
    """
    The `DiscretePlayer` provides controls to iterate through a list of
    discrete options.  The speed at which the widget plays is defined
    by the `interval` (in milliseconds), but it is also possible to skip items using the
    `step` parameter.

    Reference: https://panel.holoviz.org/reference/widgets/DiscretePlayer.html

    :Example:

    >>> DiscretePlayer(
    ...     label='Discrete Player',
    ...     options=[2, 4, 8, 16, 32, 64, 128], value=32,
    ...     loop_policy='loop',
    ...     value_align='start'
    ... )
    """

    interval = param.Integer(default=500, doc="Interval between updates")

    show_value = param.Boolean(default=True, doc="""
        Whether to show the widget value""")

    value = param.Parameter(doc="Current player value")

    value_throttled: t.Any = param.Parameter(constant=True, doc="Current player value")  # type: ignore[assignment, ty:invalid-assignment]

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {'value': None, 'value_throttled': None}

    _widget_type: t.ClassVar[type[Model]] = _BkDiscretePlayer

    def __init__(self, **params):
        super().__init__(**params)
        # Clear after Widget syncs value_throttled, regardless of batch order.
        self._internal_callbacks.append(self.param.watch(self._clear_selection, 'options', precedence=1))

    def _clear_selection(self, event):
        if not self.options:
            with param.edit_constant(self):
                self.param.update(value=None, value_throttled=None)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        values = self.values
        if 'options' in params:
            params['start'] = 0
            params['end'] = len(values) - 1
            if values and not isIn(self.value, values):
                self.value = values[0]
            if values:
                # The model holds the indexes of the values, which depend on the options
                params.setdefault('value', self.value)
                params.setdefault('value_throttled', self.value_throttled)
            params['options'] = self.labels
        if 'value' in params:
            value = params['value']
            if isIn(value, values):
                params['value'] = indexOf(value, values)
            elif values:
                self.value = values[0]
        if 'value_throttled' in params:
            throttled = params.pop('value_throttled')
            if isIn(throttled, values):
                params['value_throttled'] = indexOf(throttled, values)
        if not values and ('options' in params or 'value' in params):
            # The model requires integer indices even when there are no frames.
            params.update(value=0, value_throttled=0)
        return super()._process_param_change(params)

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        for prop in ('value', 'value_throttled'):
            if prop in props:
                value = props.pop(prop)
                if 0 <= value < len(self.options):
                    props[prop] = self.values[value]
        self._apply_throttling(props)
        return props
