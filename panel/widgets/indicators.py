"""
Indicators
==========

Indicators can be used to indicate status or progress

Check out the Panel gallery of indicators
https://panel.holoviz.org/reference/index.html#indicators for inspiration.

How to use indicators
---------------------

>>> pn.indicators.Number(
...    label='Rate', value=72, format='{value}%',
...    colors=[(80, 'green'), (100, 'red')]
... )
"""
from __future__ import annotations

import asyncio
import io
import math
import sys
import time
import typing as t

from html import escape
from math import pi
from string import Formatter

import numpy as np
import param

from bokeh.models import ColumnDataSource, FixedTicker, Tooltip

from .._param import Align, Margin
from ..config import config
from ..io.resources import CDN_DIST
from ..layout import Column, Panel, Row
from ..models import (
    HTML, Progress as _BkProgress, TooltipIcon as _BkTooltipIcon,
    TrendIndicator as _BkTrendIndicator,
)
from ..pane.markup import Str
from ..reactive import SyncableData
from ..util import PARAM_NAME_PATTERN, updating
from ..viewable import Viewable
from .base import Widget

if t.TYPE_CHECKING:
    from _thread import LockType
    from collections.abc import Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm
try:
    from tqdm.asyncio import tqdm as _tqdm
except ImportError:
    _tqdm = None  # type: ignore

RED   = "#d9534f"
GREEN = "#5cb85c"
BLUE  = "#428bca"


class _NaNFormatter(Formatter):
    """
    Replaces nan in the formatted value but not in the text around it.
    """

    def __init__(self, nan_format: str):
        self._nan_format = nan_format

    def format_field(self, value: t.Any, format_spec: str) -> str:
        return super().format_field(value, format_spec).replace('nan', self._nan_format)


class Indicator(Widget):
    """
    Indicator is a baseclass for widgets which indicate some state.
    """

    sizing_mode: t.Literal[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both'
    ] | None = param.Selector(default='fixed', objects=[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both', None])  # type: ignore[assignment, ty:invalid-assignment]

    _linked_properties: tuple[str,...] = ()

    _rename: t.ClassVar[Mapping[str, str | None]] = {'label': None}

    __abstract = True


class BooleanIndicator(Indicator):
    """
    BooleanIndicator is an abstract baseclass for indicators that
    visually indicate a boolean value.
    """

    throttle = param.Integer(default=500, doc=""""
        Throttles value change events, ensuring that they only toggle
        off after a minimum time specified in milliseconds has passed.""")

    value = param.Boolean(default=False, doc="""
        Whether the indicator is active or not.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {'throttle': None}

    __abstract = True

    def __init__(self, **params):
        super().__init__(**params)
        self._last__updated = time.monotonic()
        self._reset__task = None

    def _throttle_events(self, events):
        try:
            io_loop = asyncio.get_running_loop()
        except RuntimeError:
            return events
        if not io_loop.is_running():
            return events

        throttled_events = {}
        async def schedule_off():
            await asyncio.sleep(self.throttle/1000)
            if self._reset__task:
                self.param.trigger('value')
            self._reset__task = None

        for k, e in events.items():
            if e.name != 'value':
                throttled_events[k] = e
                continue
            new_time = time.monotonic()
            if ((new_time - self._last__updated) < self.throttle/1000) and not e.new:
                if self._reset__task:
                    self._reset__task.cancel()
                self._reset__task = asyncio.create_task(schedule_off())
                continue
            elif self._reset__task and e.new:
                self._last__updated = new_time
                self._reset__task.cancel()
                self._reset__task = None
                continue
            throttled_events[k] = e
            self._last__updated = new_time
        return throttled_events

    def _update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None
    ) -> None:
        events = self._throttle_events(events)
        if not events:
            return
        super()._update_model(events, msg, root, model, doc, comm)


class BooleanStatus(BooleanIndicator):
    """
    The `BooleanStatus` is a boolean indicator providing a visual
    representation of a boolean status as filled or non-filled circle.

    If the value is set to `True` the indicator will be filled while
    setting it to `False` will cause it to be non-filled.

    Reference: https://panel.holoviz.org/reference/indicators/BooleanStatus.html

    :Example:

    >>> BooleanStatus(value=True, color='primary', width=100, height=100)
    """

    color: t.Literal[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning', 'light', 'dark'
    ] = param.Selector(default='dark', objects=[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning', 'light', 'dark'], doc="""
        The color of the circle, one of 'primary', 'secondary', 'success', 'info', 'danger',
        'warning', 'light', 'dark'""")  # type: ignore[assignment, ty:invalid-assignment]

    height = param.Integer(default=20, allow_None=True, doc="""
        height of the circle.""")

    width = param.Integer(default=20, allow_None=True, doc="""
        Width of the circle.""")

    value = param.Boolean(default=False, doc="""
        Whether the indicator is active or not.""")

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {'value': None, 'color': None}

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/booleanstatus.css']

    _widget_type: t.ClassVar[type[Model]] = HTML

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        msg = super()._process_param_change(params)
        value = msg.pop('value', None)
        color = msg.pop('color', None)
        if value is None and not color:
            return msg
        msg['css_classes'] = ['dot-filled', self.color] if self.value else ['dot']
        return msg


class LoadingSpinner(BooleanIndicator):
    """
    The `LoadingSpinner` is a boolean indicator providing a visual
    representation of the loading status.

    If the value is set to `True` the spinner will rotate while
    setting it to `False` will disable the rotating segment.

    Reference: https://panel.holoviz.org/reference/indicators/LoadingSpinner.html

    :Example:

    >>> LoadingSpinner(value=True, color='primary', bgcolor='light', width=100, height=100)
    """

    bgcolor: t.Literal['dark', 'light'] = param.Selector(
        default='light', objects=['dark', 'light'], doc="""
        The color of spinner background segment, either 'light' or 'dark'.""")  # type: ignore[assignment, ty:invalid-assignment]

    color: t.Literal[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning',
        'light', 'dark'
    ] = param.Selector(default='dark', objects=[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning',
        'light', 'dark'], doc="""
        The color of the spinning segment, one of 'primary', 'secondary',
        'success', 'info', 'warn', 'danger', 'light', 'dark'.""")  # type: ignore[assignment, ty:invalid-assignment]

    size = param.Integer(default=125, doc="""
        Size of the spinner in pixels.""")

    value = param.Boolean(default=False, doc="""
        Whether the indicator is active or not.""")

    _rename = {'label': 'text'}

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {
        'value': None, 'color': None, 'bgcolor': None, 'size': None
    }

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/loadingspinner.css']

    _widget_type: t.ClassVar[type[Model]] = HTML

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        msg = super()._process_param_change(params)
        if 'text' in msg:
            text = msg.pop('text')
            if not PARAM_NAME_PATTERN.match(text):
                msg['text'] = escape(f'<span><b>{text}</b></span>')
        value = msg.pop('value', None)
        color = msg.pop('color', None)
        bgcolor = msg.pop('bgcolor', None)
        if msg.get('sizing_mode') == 'fixed':
            msg['sizing_mode'] = None
        if 'size' in msg or 'height' in msg or 'stylesheets' in msg:
            if 'width' in msg and msg['width'] == msg.get('height'):
                del msg['width']
            size = int(min(msg.pop('height', self.height) or float('inf'), msg.pop('size', self.size)))
            msg['stylesheets'] = (
                [f':host {{ --loading-spinner-size: {size}px; }}'] +
                msg.get('stylesheets', [])
            )
            msg['min_width'] = msg['min_height'] = size
        if value is None and not (color or bgcolor):
            return msg
        color_cls = f'{self.color}-{self.bgcolor}'
        msg['css_classes'] = ['loader', 'spin', color_cls] if self.value else ['loader', self.bgcolor]
        return msg


def _theme_text_color() -> str:
    # Bokeh glyph colors cannot reference the CSS variables of the theme.
    return 'white' if config.theme == 'dark' else 'black'


class ValueIndicator(Indicator):
    """
    A ValueIndicator provides a visual representation for a numeric
    value.
    """

    value = param.Number(default=None, allow_None=True)

    __abstract = True

    @property
    def _needle_color(self) -> str:
        return getattr(self, 'needle_color', None) or _theme_text_color()

    @property
    def _unfilled_color(self) -> str:
        if getattr(self, 'unfilled_color', None):
            return self.unfilled_color
        return '#424242' if config.theme == 'dark' else 'whitesmoke'


class Progress(ValueIndicator):
    """
    The `Progress` widget displays the progress towards some target
    based on the current `value` and the `max` value.

    If no `value` is set, the `Progress` widget is in indeterminate
    mode and will animate depending on whether it is `active` or
    not. A more beautiful indicator for this use case is the
    `LoadingSpinner`.

    Reference: https://panel.holoviz.org/reference/indicators/Progress.html

    :Example:

    >>> Progress(value=20, max=100, bar_color="primary")
    """

    active = param.Boolean(default=True, doc="""
        If no value is set the active property toggles animation of the
        progress bar on and off.""")

    bar_color: t.Literal[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning',
        'light', 'dark'
    ] = param.Selector(default='success', objects=[
        'primary', 'secondary', 'success', 'info', 'danger', 'warning',
        'light', 'dark'], doc="""
        The color of the bar, one of 'primary', 'secondary', 'success',
        'info', 'warning', 'danger', 'light', 'dark'.""")  # type: ignore[assignment, ty:invalid-assignment]

    max = param.Integer(default=100, doc="The maximum value of the progress bar.")

    sizing_mode: t.Literal[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both'
    ] | None = param.Selector(default=None, objects=[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both', None])  # type: ignore[assignment, ty:invalid-assignment]

    value = param.Integer(default=-1, bounds=(-1, None), allow_None=True, doc="""
        The current value of the progress bar. If set to -1 the progress
        bar will be indeterminate and animate depending on the active
        parameter.""")  # type: ignore[assignment]

    width = param.Integer(default=300, allow_None=True)

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/progress.css']

    _widget_type: t.ClassVar[type[Model]] = _BkProgress

    @param.depends('max', watch=True)
    def _update_value_bounds(self):
        self.param.value.bounds = (-1, self.max)

    def __init__(self,**params):
        super().__init__(**params)
        self._update_value_bounds()


class Number(ValueIndicator):
    """
    The `Number` indicator renders the `value` as text optionally
    colored according to the `colors` thresholds.

    Reference: https://panel.holoviz.org/reference/indicators/Number.html

    :Example:

    >>> Number(label='Rate', value=72, format='{value}%', colors=[(80, 'green'), (100, 'red')]
    """

    default_color = param.String(default='currentcolor', doc="""
        The color of the Number indicator if no colors are provided""")

    colors: list[tuple[float | int, str]] | None = param.List(default=None, item_type=tuple, doc="""
        Color thresholds for the Number indicator, specified as a tuple of the absolute thresholds
        and the color to switch to.""")  # type: ignore[assignment, ty:invalid-assignment]

    format = param.String(default='{value}', doc="""
        A formatter string which accepts a {value}.""")

    font_size = param.String(default='54pt', doc="""
        The size of number itself.""")

    nan_format = param.String(default='-', doc="""
        How to format nan values.""")

    title_size = param.String(default='18pt', doc="""
        The size of the title given by the label.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {'label': None}

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {
        'value': None, 'colors': None, 'default_color': None,
        'font_size': None, 'format': None, 'nan_format': None,
        'title_size': None
    }

    _widget_type: t.ClassVar[type[Model]] = HTML

    def __init__(self, **params):
        if "sizing_mode" not in params:
            params["sizing_mode"] = None
        super().__init__(**params)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        if not any(p in self._source_transforms or p == 'name' for p in props):
            return props
        font_size = props.pop('font_size', self.font_size)
        title_font_size = props.pop('title_size', self.title_size)
        label = props.pop('label', self.label)
        format = props.pop('format', self.format)
        value = props.pop('value', self.value)
        nan_format = props.pop('nan_format', self.nan_format)
        color = props.pop('default_color', self.default_color)
        colors = props.pop('colors', self.colors)
        for val, clr in sorted(colors or [], key=lambda threshold: threshold[0])[::-1]:
            if value is not None and value <= val:
                color = clr
        if value is None:
            value = float('nan')
        value = _NaNFormatter(nan_format).format(format, value=value)
        text = f'<div style="font-size: {font_size}; color: {color}">{value}</div>'
        if self.label:
            title_font_size = props.pop('title_size', self.title_size)
            text = f'<div style="font-size: {title_font_size}; color: {color}">{label}</div>\n{text}'
        props['text'] = escape(text)
        return props


class String(ValueIndicator):
    """
    The String indicator renders a string with a title.
    """

    default_color = param.String(default='currentcolor', doc="""
        The color of the indicator if no colors are provided""")

    font_size = param.String(default='54pt', doc="""
        The size of number itself.""")

    title_size = param.String(default='18pt', doc="""
        The size of the title given by the label.""")

    value: str | None = param.String(default=None, allow_None=True, doc="""
        The string to display""")  # type: ignore[assignment, ty:invalid-assignment]

    _rename: t.ClassVar[Mapping[str, str | None]] = {}

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {
        'value': None, 'default_color': None, 'font_size': None, 'title_size': None
    }

    _widget_type: t.ClassVar[type[Model]] = HTML

    def __init__(self, **params):
        if "sizing_mode" not in params:
            params["sizing_mode"] = None
        super().__init__(**params)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        if not any(p in self._source_transforms or p == 'name' for p in props):
            return props
        font_size = props.pop('font_size', self.font_size)
        title_font_size = props.pop('title_size', self.title_size)
        label = props.pop('label', self.label)
        value = props.pop('value', self.value)
        color = props.pop('default_color', self.default_color)
        text = f'<div style="font-size: {font_size}; color: {color}">{value}</div>'
        if self.label:
            title_font_size = props.pop('title_size', self.title_size)
            text = f'<div style="font-size: {title_font_size}; color: {color}">{label}</div>\n{text}'
        props['text'] = escape(text)
        return props


class Gauge(ValueIndicator):
    """
    A `Gauge` represents a value in some range as a position on
    speedometer or gauge. It is similar to a `Dial` but visually a lot
    busier. Requires the ECharts extension to be loaded.

    Reference: https://panel.holoviz.org/reference/indicators/Gauge.html

    :Example:

    >>> pn.extension('echarts')
    >>> Gauge(label='Speed', value=79, bounds=(0, 200), colors=[(0.4, 'green'), (1, 'red')])
    """

    annulus_width = param.Integer(default=10, doc="""
      Width of the gauge annulus.""")

    bounds = param.Range(default=(0, 100), doc="""
      The upper and lower bound of the dial.""")

    colors: list[tuple[float | int, str]] | None = param.List(default=None, item_type=tuple, doc="""
      Color thresholds for the Gauge, specified as a list of tuples
      of the fractional threshold and the color to switch to.""")  # type: ignore[assignment, ty:invalid-assignment]

    custom_opts = param.Dict(doc="""
      Additional options to pass to the ECharts Gauge definition.""")

    height = param.Integer(default=300, bounds=(0, None), allow_None=True)

    end_angle = param.Number(default=-45, doc="""
      Angle at which the gauge ends.""")

    format = param.String(default='{value}%', doc="""
      Formatting string for the value indicator.""")

    num_splits = param.Integer(default=10, doc="""
      Number of splits along the gauge.""")

    show_ticks = param.Boolean(default=True, doc="""
      Whether to show ticks along the dials.""")

    show_labels = param.Boolean(default=True, doc="""
      Whether to show tick labels along the dials.""")

    start_angle = param.Number(default=225, doc="""
      Angle at which the gauge starts.""")

    tooltip_format = param.String(default='{b} : {c}%', doc="""
      Formatting string for the hover tooltip.""")

    title_size = param.Integer(default=18, allow_None=True, doc="""
      Size of title font.""")

    value = param.Number(default=25, allow_None=True, doc="""
      Value to indicate on the gauge a value within the declared bounds.""")

    width = param.Integer(default=300, bounds=(0, None), allow_None=True)

    _rename: t.ClassVar[Mapping[str, str | None]] = {}

    _source_transforms: t.ClassVar[Mapping[str, str | None]] = {
        'annulus_width': None, 'bounds': None, 'colors': None,
        'custom_opts': None, 'end_angle': None, 'format': None,
        'num_splits': None, 'show_ticks': None, 'show_labels': None,
        'start_angle': None, 'tooltip_format': None, 'title_size': None,
        'value': None
    }

    @property
    def _widget_type(self):
        if 'panel.models.echarts' not in sys.modules:
            from ..models.echarts import ECharts
        else:
            ECharts = sys.modules['panel.models.echarts'].ECharts
        return ECharts

    def __init__(self, **params):
        from ..config import panel_extension
        if 'echarts' not in panel_extension._loaded_extensions:
            self.param.warning(
                "Gauge requires the ECharts library. Ensure you call "
                "pn.extension('echarts') before using Gauge components."
            )
        super().__init__(**params)
        self._update_value_bounds()

    @param.depends('bounds', watch=True)
    def _update_value_bounds(self):
        self.param.value.bounds = self.bounds

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        vmin, vmax = props.pop('bounds', self.bounds)
        props['data'] = data = {
            # Keeps the surrounding surface visible under dark ECharts themes.
            'backgroundColor': 'transparent',
            'tooltip': {
                'formatter': props.pop('tooltip_format', self.tooltip_format)
            },
            'series': [{
                'name': 'Gauge',
                'type': 'gauge',
                'axisTick': {'show': props.pop('show_ticks', self.show_ticks)},
                'axisLabel': {'show': props.pop('show_labels', self.show_labels)},
                'title': {'fontWeight': 'bold', 'fontSize': props.pop('title_size', self.title_size)},
                'splitLine': {'show': True},
                'radius': '100%',
                'detail': {'formatter': props.pop('format', self.format)},
                'min': vmin,
                'max': vmax,
                'startAngle': props.pop('start_angle', self.start_angle),
                'endAngle': props.pop('end_angle', self.end_angle),
                'splitNumber': props.pop('num_splits', self.num_splits),
                'data': [{'value': props.pop('value', self.value), 'name': self.label}],
                'axisLine': {
                    'lineStyle': {
                        'width': props.pop('annulus_width', self.annulus_width),
                    }
                }
            }]
        }
        sm = self.sizing_mode
        if sm is not None and 'stretch' in sm:
            data['responsive'] = True  # type: ignore[assignment]
            if 'width' in props and ('both' in sm or 'width' in sm):
                del props['width']
            if 'height' in props  and ('both' in sm or 'height' in sm):
                del props['height']
        colors = props.pop('colors', self.colors)
        if colors:
            # ECharts draws each color up to its threshold in list order.
            props['data']['series'][0]['axisLine']['lineStyle']['color'] = sorted(
                colors, key=lambda threshold: threshold[0]
            )
        custom_opts = props.pop('custom_opts', self.custom_opts)
        if custom_opts:
            gauge = props['data']['series'][0]
            for k, v in custom_opts.items():
                if k not in gauge or not isinstance(gauge[k], dict):
                    gauge[k] = v
                else:
                    gauge[k].update(v)
        return props


class Dial(ValueIndicator):
    """
    A `Dial` represents a value in some range as a position on an
    annular dial. It is similar to a `Gauge` but more minimal
    visually.

    Reference: https://panel.holoviz.org/reference/indicators/Dial.html

    :Example:

    >>> Dial(label='Speed', value=79, format="{value} km/h", bounds=(0, 200), colors=[(0.4, 'green'), (1, 'red')])
    """

    annulus_width = param.Number(default=0.2, doc="""
      Width of the radial annulus as a fraction of the total.""")

    background: str | None = param.Parameter(default=None, doc="""
        Background color of the component.""")  # type: ignore[assignment, ty:invalid-assignment]

    bounds = param.Range(default=(0, 100), doc="""
      The upper and lower bound of the dial.""")

    colors: list[tuple[float | int, str]] | None = param.List(default=None, item_type=tuple, doc="""
      Color thresholds for the Dial, specified as a list of tuples
      of the fractional threshold and the color to switch to.""")  # type: ignore[assignment, ty:invalid-assignment]

    default_color = param.String(default='lightblue', doc="""
      Color of the radial annulus if not color thresholds are supplied.""")

    end_angle = param.Number(default=25, doc="""
      Angle at which the dial ends.""")

    format = param.String(default='{value}%', doc="""
      Formatting string for the value indicator and lower/upper bounds.""")

    height = param.Integer(default=250, allow_None=True, bounds=(1, None))

    label_color = param.String(default=None, allow_None=True, doc="""
      Color for all extraneous labels. Defaults to black, or white in
      the dark theme.""")

    nan_format = param.String(default='-', doc="""
      How to format nan values.""")

    needle_color = param.String(default=None, allow_None=True, doc="""
      Color of the Dial needle. Defaults to black, or white in the dark
      theme.""")

    needle_width = param.Number(default=0.1, doc="""
      Radial width of the needle.""")

    start_angle = param.Number(default=-205, doc="""
      Angle at which the dial starts.""")

    tick_size = param.String(default=None, doc="""
      Font size of the Dial min/max labels.""")

    title_size = param.String(default=None, doc="""
      Font size of the Dial title.""")

    unfilled_color = param.String(default=None, allow_None=True, doc="""
      Color of the unfilled region of the Dial. Defaults to a light or
      dark grey depending on the theme.""")

    value_size = param.String(default=None, doc="""
      Font size of the Dial value label.""")

    value = param.Number(default=25, allow_None=True, doc="""
      Value to indicate on the dial a value within the declared bounds.""")

    width = param.Integer(default=250, bounds=(1, None), allow_None=True)

    _manual_params: t.ClassVar[list[str]] = [
        'value', 'start_angle', 'end_angle', 'bounds',
        'annulus_width', 'format', 'background', 'needle_width',
        'tick_size', 'title_size', 'value_size', 'colors',
        'default_color', 'unfilled_color', 'height',
        'width', 'max_width', 'max_height', 'nan_format',
        'needle_color', 'label_color'
    ]

    _data_params: t.ClassVar[list[str]] = _manual_params

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'background': 'background_fill_color'
    }

    def __init__(self, **params):
        super().__init__(**params)
        self._update_value_bounds()

    @param.depends('bounds', watch=True)
    def _update_value_bounds(self):
        self.param.value.bounds = self.bounds

    @property
    def _unfilled_color(self) -> str:
        # Without an outline, whitesmoke is indistinguishable from a white page.
        if self.unfilled_color:
            return self.unfilled_color
        return '#424242' if config.theme == 'dark' else '#e8e8e8'

    def _angles(self) -> tuple[float, float, float]:
        start = (np.radians(360-self.start_angle) - pi % (2*pi)) + pi
        end = (np.radians(360-self.end_angle) - pi % (2*pi)) + pi
        distance = (abs(end-start) % (pi*2))
        if end>start:
            distance = (pi*2)-distance
        return start, end, distance

    def _size(self) -> tuple[int, int]:
        height = self.height or self.width or 250
        width = self.width or height
        if self.max_width:
            width = min(width, self.max_width)
        if self.max_height:
            height = min(height, self.max_height)
        return width, height

    def _font_sizes(self) -> tuple[str, str, str]:
        scale = min(self._size())/400
        title_size = self.title_size if self.title_size else '%spt' % (scale*32)
        value_size = self.value_size if self.value_size else '%spt' % (scale*48)
        tick_size = self.tick_size if self.tick_size else '%spt' % (scale*18)
        return title_size, value_size, tick_size

    @staticmethod
    def _font_px(size: str) -> float:
        # Only reserves layout space, so a rough guess for unknown units is fine.
        try:
            if size.endswith('pt'):
                return float(size[:-2])*4/3
            elif size.endswith('px'):
                return float(size[:-2])
            elif size.endswith('em'):
                return float(size[:-2])*16
        except ValueError:
            pass
        return 16

    def _tick_anchors(self, start: float, end: float) -> list[tuple[float, float, str]]:
        # Horizontal labels hung below each arc end, aligned so they grow
        # towards the center instead of out of the plot.
        inner_radius = 1-self.annulus_width
        anchors = []
        for angle in (start, end):
            cos, sin = np.cos(angle), np.sin(angle)
            y = min(sin, sin*inner_radius) - 0.04
            if cos < -0.1:
                anchors.append((cos, y, 'left'))
            elif cos > 0.1:
                anchors.append((cos, y, 'right'))
            else:
                anchors.append((cos*(1-self.annulus_width/2.), y, 'center'))
        return anchors

    def _text_height(self, size: str) -> float:
        # Font sizes are in screen units, so convert them with the
        # resolution the dial would have if it filled the plot.
        width, height = self._size()
        return self._font_px(size)*1.2*2/min(width, height)

    def _value_y(self, start: float, end: float) -> float:
        # Keep the value below the min/max labels so the two never overlap.
        tick_height = self._text_height(self._font_sizes()[2])
        tick_bottom = min(y for _, y, _ in self._tick_anchors(start, end)) - tick_height
        return min(-0.5, tick_bottom)

    def _get_ranges(self) -> tuple[tuple[float, float], tuple[float, float]]:
        start, end, distance = self._angles()
        angles = np.linspace(start, start-distance, 361)
        radii = np.array([[1], [1-self.annulus_width]])
        xs, ys = np.cos(angles)*radii, np.sin(angles)*radii
        xmin, xmax = xs.min(), xs.max()
        ymax = ys.max()
        value_bottom = self._value_y(start, end) - self._text_height(self._font_sizes()[1])
        ymin = min(ys.min(), value_bottom)

        width, height = self._size()
        pad = 0.03
        units = max((xmax-xmin+2*pad)/width, (ymax-ymin+2*pad)/height)
        cx, cy = (xmin+xmax)/2, (ymin+ymax)/2
        dx, dy = units*width/2, units*height/2
        return (cx-dx, cx+dx), (cy-dy, cy+dy)

    def _get_data(self, properties):
        vmin, vmax = self.bounds
        value = self.value
        if value is None:
            value = float('nan')
        fraction = (value-vmin)/(vmax-vmin)
        start, end, distance = self._angles()
        radial_fraction = distance*fraction
        angle = start if np.isnan(fraction) else (start-radial_fraction)
        inner_radius = 1-self.annulus_width

        colors = sorted(self.colors or [], key=lambda threshold: threshold[0])
        color = self.default_color
        for val, clr in colors[::-1]:
            if fraction <= val:
                color = clr

        annulus_data = {
            'starts': np.array([start, angle]),
            'ends' :  np.array([angle, end]),
            'color':  [color, self._unfilled_color],
            'radius': np.array([inner_radius, inner_radius])
        }

        x0s, y0s, x1s, y1s, clrs = [], [], [], [], []
        for (val, _), (_, clr) in zip(colors[:-1], colors[1:]):
            tangle = start-(distance*val)
            if (vmin + val * (vmax-vmin)) <= value:
                continue
            x0, y0 = np.cos(tangle), np.sin(tangle)
            x1, y1 = x0*inner_radius, y0*inner_radius
            x0s.append(x0)
            y0s.append(y0)
            x1s.append(x1)
            y1s.append(y1)
            clrs.append(clr)

        threshold_data = {
            'x0': x0s, 'y0': y0s, 'x1': x1s, 'y1': y1s, 'color': clrs
        }

        center_radius = 1-self.annulus_width/2.
        x, y = np.cos(angle)*center_radius, np.sin(angle)*center_radius
        needle_start = pi+angle-(self.needle_width/2.)
        needle_end = pi+angle+(self.needle_width/2.)
        # The wedge's blunt end sits at the origin, so the hub must be
        # wider than the needle base to cover it.
        needle_base = self.needle_width*center_radius
        needle_data = {
            'x':      np.array([x]),
            'y':      np.array([y]),
            'start':  np.array([needle_start]),
            'end':    np.array([needle_end]),
            'radius': np.array([0 if np.isnan(fraction) else center_radius]),
            'hub_radius': np.array([max(0.05, needle_base*0.7)])
        }

        value = _NaNFormatter(self.nan_format).format(self.format, value=value)
        min_value = self.format.format(value=vmin)
        max_value = self.format.format(value=vmax)
        (tminx, tminy, tmin_align), (tmaxx, tmaxy, tmax_align) = self._tick_anchors(start, end)
        title_size, value_size, tick_size = self._font_sizes()

        label_color = self.label_color or _theme_text_color()
        text_data= {
            'x':    np.array([0, 0, tminx, tmaxx]),
            'y':    np.array([-.2, self._value_y(start, end), tminy, tmaxy]),
            'text': [self.label, value, min_value, max_value],
            'rot':  np.array([0, 0, 0, 0]),
            'align': ['center', 'center', tmin_align, tmax_align],
            'size': [title_size, value_size, tick_size, tick_size],
            'color': [label_color, color, label_color, label_color]
        }
        return annulus_data, needle_data, threshold_data, text_data

    def _get_model(self, doc, root=None, parent=None, comm=None):
        from bokeh.plotting import figure
        properties = self._get_properties(doc)
        x_range, y_range = self._get_ranges()
        width, height = self._size()
        model = figure(
            x_range=x_range, y_range=y_range, tools=[],
            outline_line_color=None, toolbar_location=None,
            border_fill_alpha=0, min_border=0,
            width=width, height=height, max_width=self.max_width,
            max_height=self.max_height, **properties
        )
        model.xaxis.visible = False
        model.yaxis.visible = False
        model.grid.visible = False
        if self.background in (None, "transparent"):
            model.background_fill_alpha = 0
        else:
            model.background_fill_alpha = 1
            model.background_fill_color = self.background

        annulus, needle, threshold, text = self._get_data(properties)

        # Draw annulus
        annulus_source = ColumnDataSource(data=annulus, name='annulus_source')
        model.annular_wedge(
            x=0, y=0, inner_radius='radius', outer_radius=1, start_angle='starts',
            end_angle='ends', line_color=None, color='color', direction='clock',
            source=annulus_source
        )

        # Draw needle
        needle_source = ColumnDataSource(data=needle, name='needle_source')
        model.wedge(
            x='x', y='y', radius='radius', start_angle='start', end_angle='end',
            fill_color=self._needle_color, line_color=self._needle_color,
            source=needle_source, name='needle_renderer'
        )
        model.circle(
            x=0, y=0, radius='hub_radius', fill_color=self._needle_color,
            line_color=None, source=needle_source, name='needle_hub_renderer'
        )

        # Draw thresholds
        threshold_source = ColumnDataSource(data=threshold, name='threshold_source')
        model.segment(
            x0='x0', x1='x1', y0='y0', y1='y1', line_color='color', source=threshold_source,
            line_width=2
        )

        # Draw labels
        text_source = ColumnDataSource(data=text, name='label_source')
        model.text(
            x='x', y='y', text='text', font_size='size', text_align='align',
            text_color='color', source=text_source, text_baseline='top',
            angle='rot'
        )

        # Apply theme
        self._design.apply_bokeh_theme_to_model(model)

        if root is None:
            root = model
        self._models[root.ref['id']] = (model, parent)
        return model

    def _manual_update(self, events, model, doc, root, parent, comm):
        update_data = False
        for event in events:
            if event.name in ('width', 'height', 'max_width', 'max_height'):
                width, height = self._size()
                model.update(
                    width=width, height=height,
                    max_width=self.max_width, max_height=self.max_height
                )
                update_data = True
            if event.name in self._data_params:
                update_data = True
            if event.name == 'needle_color':
                needle_r = model.select_one({'name': 'needle_renderer'})
                needle_r.glyph.line_color = self._needle_color
                needle_r.glyph.fill_color = self._needle_color
                model.select_one({'name': 'needle_hub_renderer'}).glyph.fill_color = self._needle_color
        if not update_data:
            return
        properties = self._get_properties(doc)
        (x0, x1), (y0, y1) = self._get_ranges()
        model.x_range.update(start=x0, end=x1)
        model.y_range.update(start=y0, end=y1)
        annulus, needle, threshold, labels = self._get_data(properties)
        model.select(name='annulus_source').data.update(annulus)
        model.select(name='needle_source').data.update(needle)
        model.select(name='threshold_source').data.update(threshold)
        model.select(name='label_source').data.update(labels)


class LinearGauge(ValueIndicator):
    """
    A LinearGauge represents a value in some range as a position on an
    linear scale. It is similar to a Dial/Gauge but visually more
    compact.

    Reference: https://panel.holoviz.org/reference/indicators/LinearGauge.html

    :Example:

    >>> LinearGauge(value=30, default_color='red', bounds=(0, 100))
    """

    bounds = param.Range(default=(0, 100), doc="""
      The upper and lower bound of the gauge.""")

    default_color = param.String(default='lightblue', doc="""
      Color of the radial annulus if not color thresholds are supplied.""")

    colors: list[tuple[float | int, str]] | None = param.Parameter(default=None, doc="""
      Color thresholds for the gauge, specified as a list of tuples
      of the fractional threshold and the color to switch to.""")  # type: ignore[assignment, ty:invalid-assignment]

    format = param.String(default='{value:.2f}%', doc="""
      Formatting string for the value indicator and lower/upper bounds.""")

    height = param.Integer(default=300, bounds=(1, None), allow_None=True)

    horizontal = param.Boolean(default=False, doc="""
      Whether to display the linear gauge horizontally.""")

    nan_format = param.String(default='-', doc="""
      How to format nan values.""")

    needle_color = param.String(default=None, allow_None=True, doc="""
      Color of the gauge needle. Defaults to black, or white in the dark
      theme.""")

    show_boundaries = param.Boolean(default=False, doc="""
      Whether to show the boundaries between colored regions.""")

    unfilled_color = param.String(default=None, allow_None=True, doc="""
      Color of the unfilled region of the LinearGauge. Defaults to a
      light or dark grey depending on the theme.""")

    title_size = param.String(default=None, doc="""
      Font size of the gauge title.""")

    tick_size = param.String(default=None, doc="""
      Font size of the gauge tick labels.""")

    value_size = param.String(default=None, doc="""
      Font size of the gauge value label.""")

    value = param.Number(default=25, allow_None=True, doc="""
      Value to indicate on the dial a value within the declared bounds.""")

    width = param.Integer(default=125, bounds=(1, None), allow_None=True)

    _manual_params = [
        'value', 'bounds', 'format', 'title_size', 'value_size',
        'horizontal', 'height', 'colors', 'tick_size',
        'unfilled_color', 'width', 'nan_format', 'needle_color'
    ]

    _data_params = [
        'value', 'bounds', 'format', 'nan_format', 'needle_color',
        'colors'
    ]

    _rerender_params = ['horizontal']

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'background': 'background_fill_color',
        'label': 'name',
        'show_boundaries': None,
        'default_color': None
    }

    _updates = False

    def __init__(self, **params):
        super().__init__(**params)
        self._update_value_bounds()

    @param.depends('bounds', watch=True)
    def _update_value_bounds(self):
        self.param.value.bounds = self.bounds

    @property
    def _value(self) -> float:
        # None renders like nan, the same as the Number indicator
        return float('nan') if self.value is None else self.value

    @property
    def _clamped_value(self) -> float:
        vmin, vmax = self.bounds
        value = self._value
        return min(max(value, vmin), vmax) if math.isfinite(value) else vmin

    def _scale_fraction(self, fraction: float) -> float:
        vmin, vmax = self.bounds
        if fraction == 0:
            return vmin
        if fraction == 1:
            return vmax
        return vmin + fraction * (vmax - vmin)

    def _le(self, a: float, b: float) -> bool:
        vmin, vmax = self.bounds
        return a <= b or math.isclose(a, b, rel_tol=0.0, abs_tol=1e-12 * abs(vmax - vmin))

    @property
    def _color_thresholds(self) -> list[tuple[float, str]]:
        if not self.colors:
            return []
        _, vmax = self.bounds
        ncolors = len(self.colors)
        thresholds = []
        for i, c in enumerate(self.colors):
            fraction, color = c if isinstance(c, tuple) else ((i + 1) / ncolors, c)
            thresholds.append((self._scale_fraction(fraction), color))
        if thresholds[-1][0] < vmax:
            thresholds[-1] = (vmax, thresholds[-1][1])
        return thresholds

    @property
    def _color_intervals(self) -> list[tuple[float, str]]:
        _, vmax = self.bounds
        clamped = self._clamped_value
        thresholds = self._color_thresholds
        if not thresholds:
            return [(clamped, self.default_color), (vmax, self._unfilled_color)]
        if self.show_boundaries:
            return thresholds
        color = next(
            (clr for threshold, clr in thresholds if self._le(clamped, threshold)),
            thresholds[-1][1],
        )
        return [(clamped, color), (vmax, self._unfilled_color)]

    def _get_data(self, properties):
        vmin, _ = self.bounds
        value = self._value
        clamped = self._clamped_value
        unfilled = self._unfilled_color
        colors, values = [], [vmin]
        above = not math.isfinite(value)
        prev = vmin
        for val, color in self._color_intervals:
            if self._le(val, prev):
                continue
            if above:
                color = unfilled
            elif not self._le(val, clamped):
                if not self._le(clamped, prev):
                    colors.append(color)
                    values.append(clamped)
                above = True
                color = unfilled
            colors.append(color)
            values.append(val)
            prev = val
        formatted = _NaNFormatter(self.nan_format).format(self.format, value=value)
        return (
            {'y0': values[:-1], 'y1': values[1:], 'color': colors},
            {'y': [value], 'text': [formatted]}
        )

    def _get_model(self, doc, root=None, parent=None, comm=None):
        from bokeh.plotting import figure

        params = self._get_properties(doc)
        model = figure(
            outline_line_color=None, toolbar_location=None, tools=[],
            x_axis_location='above', y_axis_location='right',
            background_fill_alpha=0, border_fill_alpha=0, **params
        )
        model.grid.visible = False
        model.xaxis.major_label_standoff = 2
        model.yaxis.major_label_standoff = 2
        model.xaxis.axis_label_standoff = 2
        model.yaxis.axis_label_standoff = 2
        self._update_name(model)
        self._update_title_size(model)
        self._update_tick_size(model)
        self._update_figure(model)
        self._update_axes(model)
        self._update_renderers(model)
        self._update_bounds(model)
        self._design.apply_bokeh_theme_to_model(model)
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        return model

    def _update_name(self, model):
        model.xaxis.axis_label = self.name
        model.yaxis.axis_label = self.name

    def _update_title_size(self, model):
        title_size = self.title_size or f'{self.width/6}px'
        model.xaxis.axis_label_text_font_size = title_size
        model.yaxis.axis_label_text_font_size = title_size

    def _update_tick_size(self, model):
        tick_size = self.tick_size or f'{self.width/9}px'
        model.xaxis.major_label_text_font_size = tick_size
        model.yaxis.major_label_text_font_size = tick_size

    def _update_renderers(self, model):
        model.renderers = []
        properties = self._get_properties(model.document)
        data, needle_data = self._get_data(properties)
        bar_source = ColumnDataSource(data=data, name='bar_source')
        needle_source = ColumnDataSource(data=needle_data, name='needle_source')
        if self.horizontal:
            model.hbar(
                y=0.1, left='y0', right='y1', height=1, color='color',
                source=bar_source
            )
            wedge_params = {'y': 0.5, 'x': 'y', 'angle': np.deg2rad(180)}
            text_params = {
                'y': -0.4, 'x': self.bounds[0], 'text_align': 'left',
                'text_baseline': 'top'
            }
        else:
            model.vbar(
                x=0.1, bottom='y0', top='y1', width=0.9, color='color',
                source=bar_source
            )
            wedge_params = {'x': 0.5, 'y': 'y', 'angle': np.deg2rad(90)}
            text_params = {
                'x': -0.4, 'y': self.bounds[0], 'text_align': 'left',
                'text_baseline': 'bottom', 'angle': np.deg2rad(90)
            }
        model.scatter(
            fill_color=self._needle_color, line_color=self._needle_color,
            source=needle_source, name='needle_renderer', marker='triangle',
            size=int(self.width/8), level='overlay', **wedge_params
        )
        value_size = self.value_size or f'{self.width/8}px'
        model.text(
            text='text', source=needle_source, text_font_size=value_size,
            text_color=_theme_text_color(), **text_params
        )

    def _update_bounds(self, model):
        if self.horizontal:
            x_range, y_range = tuple(self.bounds), (-0.8, 0.5)
        else:
            x_range, y_range = (-0.8, 0.5), tuple(self.bounds)
        model.x_range.update(start=x_range[0], end=x_range[1])
        model.y_range.update(start=y_range[0], end=y_range[1])

    def _update_axes(self, model):
        vmin, vmax = self.bounds
        if self.show_boundaries and self.colors:
            ticks = list(dict.fromkeys([vmin, *(val for val, _ in self._color_thresholds)]))
        else:
            ticks = [vmin, vmax]
        ticker = FixedTicker(ticks=ticks)
        if self.horizontal:
            model.xaxis.visible = True
            model.xaxis.ticker = ticker
            model.yaxis.visible = False
        else:
            model.xaxis.visible = False
            model.yaxis.visible = True
            model.yaxis.ticker = ticker

    def _update_figure(self, model):
        params = self._get_properties(model.document)
        if self.horizontal:
            params.update(width=self.height, height=self.width)
        else:
            params.update(width=self.width, height=self.height)
        model.update(**params)

    def _manual_update(self, events, model, doc, root, parent, comm):
        update_data = False
        for event in events:
            if event.name in ('width', 'height'):
                self._update_figure(model)
            elif event.name == 'bounds':
                self._update_bounds(model)
                self._update_axes(model)
                self._update_renderers(model)
            elif event.name in self._data_params:
                if event.name == 'colors' and self.show_boundaries:
                    self._update_axes(model)
                update_data = True
            elif event.name == 'needle_color':
                needle_r = model.select(name='needle_renderer')
                needle_r.glyph.line_color = self._needle_color
                needle_r.glyph.fill_color = self._needle_color
            elif event.name == 'horizontal':
                self._update_bounds(model)
                self._update_figure(model)
                self._update_axes(model)
                self._update_renderers(model)
            elif event.name == 'name':
                self._update_name(model)
            elif event.name == 'tick_size':
                self._update_tick_size(model)
            elif event.name == 'title_size':
                self._update_title_size(model)
        if not update_data:
            return
        properties = self._get_properties(model.document)
        data, needle_data = self._get_data(properties)
        model.select(name='bar_source').data.update(data)
        model.select(name='needle_source').data.update(needle_data)


class Trend(SyncableData, Indicator):
    """
    The `Trend` indicator enables the user to display a dashboard kpi
    card.

    The card can be layout out as:

    * a column (text and plot on top of each other) or a row (text and
    * plot after each other)

    Reference: https://panel.holoviz.org/reference/indicators/Trend.html

    :Example:

    >>> data = {'x': np.arange(50), 'y': np.random.randn(50).cumsum()}
    >>> Trend(label='Price', data=data, plot_type='area', width=200, height=200)
    """

    data: t.Any = param.Parameter(doc="""
      The plot data declared as a dictionary of arrays or a DataFrame.""")  # type: ignore[assignment, ty:invalid-assignment]

    layout: t.Literal["column", "row"] = param.Selector(
        default="column", objects=["column", "row"], doc="""
        The layout of the indicator, either a column (text and plot on top of each other)
        or a row (text and plot after each other).""")  # type: ignore[assignment, ty:invalid-assignment]

    plot_x = param.String(default="x", doc="""
      The name of the key in the plot_data to use on the x-axis.""")

    plot_y = param.String(default="y", doc="""
      The name of the key in the plot_data to use on the y-axis.""")

    plot_color = param.String(default=BLUE, doc="""
      The color to use in the plot.""")

    plot_type: t.Literal["line", "step", "area", "bar"] = param.Selector(
        default="bar", objects=["line", "step", "area", "bar"], doc="""
      The plot type to render the plot data as.""")  # type: ignore[assignment, ty:invalid-assignment]

    pos_color = param.String(GREEN, doc="""
      The color used to indicate a positive change.""")

    neg_color = param.String(RED, doc="""
      The color used to indicate a negative change.""")

    sizing_mode: t.Literal[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both'
    ] | None = param.Selector(default=None, objects=[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both', None])  # type: ignore[assignment, ty:invalid-assignment]

    label = param.String(constant=False, doc="""The label or a short description of the card.""")  # type: ignore[assignment]

    value = param.Parameter(default='auto', doc="""
      The primary value to be displayed.""")

    value_change: t.Any = param.Parameter(default='auto', doc="""
      A secondary value. For example the change in percent.""")  # type: ignore[assignment, ty:invalid-assignment]

    _data_params: t.ClassVar[list[str]] = ['data']

    _manual_params: t.ClassVar[list[str]] = ['data']

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'data': None, 'label': 'title', 'selection': None
    }

    _widget_type: t.ClassVar[type[Model]] = _BkTrendIndicator

    def _get_data(self):
        if self.data is None:
            return None, {self.plot_x: [], self.plot_y: []}
        elif isinstance(self.data, dict):
            return self.data, self.data
        processed = ColumnDataSource.from_df(self.data)
        if (
            self.plot_x in getattr(self.data, 'columns', []) and
            np.issubdtype(self.data[self.plot_x].dtype, np.datetime64)
        ):
            x_ns = self.data[self.plot_x].astype(np.int64).to_numpy()
            diffs = np.diff(x_ns)
            positive_diffs = diffs[diffs > 0]
            min_diff = positive_diffs.min() if len(positive_diffs) else 1
            processed = dict(processed)
            processed[self.plot_x] = (
                (x_ns - x_ns[0]) / min_diff if len(x_ns) else x_ns.astype(float)
            )
        return self.data, processed

    def _init_params(self):
        props = super()._init_params()
        self._processed, self._data = self._get_data()
        props['source'] = ColumnDataSource(data=self._data)
        return props

    def _trigger_auto_values(self):
        trigger = []
        if self.value == 'auto':
            trigger.append('value')
        if self.value_change == 'auto':
            trigger.append('value_change')
        if trigger:
            self.param.trigger(*trigger)

    @updating
    def _stream(self, stream, rollover=None):
        self._trigger_auto_values()
        super()._stream(stream, rollover)

    def _update_cds(self, *events):
        super()._update_cds(*events)
        self._trigger_auto_values()

    def _update_data(self, data):
        if isinstance(data, _BkTrendIndicator):
            return
        super()._update_data(data)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        ys = self._data.get(self.plot_y, [])
        if 'value' in props and props['value'] == 'auto':
            if len(ys):
                props['value'] = ys[-1]
            else:
                props['value'] = 0
        if 'value_change' in props and props['value_change'] == 'auto':
            if len(ys) > 1:
                y1, y2 = self._data.get(self.plot_y)[-2:]
                props['value_change'] = 0 if y1 == 0 else (y2/y1 - 1)
            else:
                props['value_change'] = 0
        return props


MARGIN = {
    "text_pane": {"column": (5, 10, 0, 10), "row": (0, 10, 0, 10)},
    "progress": {"column": (0, 10, 5, 10), "row": (12, 10, 0, 10)},
}



class _NullFile(io.TextIOBase):
    """
    File-like object that discards everything written to it.

    Used instead of opening os.devnull, so no file handle is left open.
    """

    encoding = 'utf-8'

    def write(self, s):
        return len(s)


class ptqdm(_tqdm or object):  # type: ignore

    def __init__(self, *args, **kwargs):
        if _tqdm is None:
            raise ImportError("tqdm is required for this indicator")
        self._indicator = kwargs.pop('indicator')
        super().__init__(*args, **kwargs)

    def display(self, msg=None, pos=None, bar_style=None):
        super().display(msg, pos)
        styles = self._indicator.text_pane.styles or {}
        if "color" not in styles:
            color = self.colour or 'black'
            self._indicator.text_pane.styles = dict(styles, color=color)
        if self.total is not None and self.n is not None:
            self._indicator.max = int(self.total) # Can be numpy.int64
            self._indicator.value = int(self.n)
            self._indicator.text = self._to_text(**self.format_dict)
        return True

    def _to_text(self, n, total, **kwargs):
        return self.format_meter(n, total, **{**kwargs, "ncols": 0})

    def close(self):
        super().close()
        if not self.leave:
            self._indicator.reset()
        return _tqdm


class Tqdm(Indicator):
    """
    The `Tqdm` indicator wraps the well known `tqdm` progress
    indicator and displays the progress towards some target in your
    Panel app.

    Reference: https://panel.holoviz.org/reference/indicators/Tqdm.html

    :Example:

    >>> tqdm = Tqdm()
    >>> for i in tqdm(range(0,10), desc="My loop", leave=True, colour='#666666'):
    ...     time.sleep(timeout)
    """

    value = param.Integer(default=0, bounds=(-1, None), doc="""
        The current value of the progress bar. If set to -1 the progress
        bar will be indeterminate and animate depending on the active
        parameter.""")

    layout = param.ClassSelector(class_=(Column, Row), precedence=-1, constant=True, doc="""
        The layout for the text and progress indicator.""",)

    lock = param.ClassSelector(class_=object, default=None,
                               doc="""The `multithreading.Lock` or `multiprocessing.Lock` object to be used by Tqdm.""",)

    max = param.Integer(default=100, doc="The maximum value of the progress bar.")

    progress = param.ClassSelector(class_=Viewable, allow_refs=False, precedence=-1, doc="""
        The Progress indicator used to display the progress.""",)

    text = param.String(default='', doc="""
        The current tqdm style progress text.""")

    text_pane = param.ClassSelector(class_=Str, precedence=-1, doc="""
        The pane to display the text to.""")

    margin = Margin(default=0, doc="""
        Allows to create additional space around the component. May
        be specified as a two-tuple of the form (vertical, horizontal)
        or a four-tuple (top, right, bottom, left).""")

    width = param.Integer(default=400, bounds=(0, None), allow_None=True, doc="""
        The width of the component (in pixels). This can be either
        fixed or preferred width, depending on width sizing policy.""")

    write_to_console = param.Boolean(default=False, doc="""
        Whether or not to also write to the console.""")

    _layouts: t.ClassVar[dict[type[Panel], str]] = {Row: 'row', Column: 'column'}

    _progress_type: t.ClassVar[type[Viewable]] = Progress

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'value': None, 'min': None, 'max': None, 'text': None, 'name': 'name'
    }

    def __init__(self, **params):
        layout = params.pop('layout', 'column')
        layout = self._layouts.get(layout, layout)
        if "text_pane" not in params:
            sizing_mode = 'stretch_width' if layout == 'column' else 'fixed'
            params["text_pane"] = Str(
                None, min_height=20, min_width=280, sizing_mode=sizing_mode,
                margin=MARGIN["text_pane"][layout],
            )
        # An explicit design=None opts the layout out of the session's design,
        # so the design is only forwarded when it was set on the Tqdm.
        layout_params = {
            p: params.get(p, getattr(self, p)) for p in Viewable.param
            if p != 'design' or 'design' in params
        }
        row = layout == 'row'
        params['layout'] = (Row if row else Column)(**layout_params)
        super().__init__(**params)

        if self.progress is None:
            from ..theme.base import resolve_component

            # Design-system progress bars may fix their mode at construction,
            # so the initial value and max have to be passed in up front.
            self.progress = resolve_component(self._progress_type)(
                value=self.value,
                max=self.max,
                active=False,
                sizing_mode="stretch_width",
                min_width=100,
                margin=MARGIN["progress"][layout],
            )
        items = [self.progress, self.text_pane]
        self.layout[:] = items if row else items[::-1]

        self.param.watch(self._update_layout, list(Viewable.param))

        self.progress.max = self.max
        self.progress.value = self.value
        self.text_pane.object = self.text
        # self._lock used by tqdm.contrib.concurrent.process_map
        try:
            from multiprocessing import Lock
            self._lock = params.pop('lock', Lock())
        except ImportError:
            # process_map won't work without a lock explicitly provided
            # but everything else will
            self._lock = params.pop('lock', None)

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = self.layout._get_model(doc, root, parent, comm)
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        return model

    def _cleanup(self, root: Model | None = None) -> None:
        super()._cleanup(root)
        self.layout._cleanup(root)

    def _update_layout(self, *events):
        self.layout.param.update(**{event.name: event.new for event in events})

    # used by tqdm.contrib.concurrent.process_map
    def get_lock(self) -> LockType:
        return self._lock

    # used by tqdm.contrib.concurrent.process_map
    def set_lock(self, lock: LockType) -> None:
        self._lock = lock

    @param.depends("text", watch=True)
    def _update_text(self):
        if self.text_pane:
            self.text_pane.object = self.text

    @param.depends("value", watch=True)
    def _update_value(self):
        if self.progress:
            self.progress.value = self.value

    @param.depends("max", watch=True)
    def _update_max(self):
        if self.progress:
            self.progress.max = self.max

    def __call__(self, *args, **kwargs):
        kwargs['indicator'] = self
        if not self.write_to_console and 'file' not in kwargs:
            kwargs['file'] = _NullFile()
        return ptqdm(*args, **kwargs)

    __call__.__doc__ = ptqdm.__doc__

    def pandas(self, *args, **kwargs):
        kwargs['indicator'] = self
        if not self.write_to_console and 'file' not in kwargs:
            kwargs['file'] = _NullFile()
        return ptqdm.pandas(*args, **kwargs)

    def reset(self):
        """Resets the parameters"""
        self.value = self.param.value.default
        self.text = self.param.text.default


class TooltipIcon(Widget):
    """
    The `TooltipIcon` displays a small `?` icon. When you hover over the `?` icon, the `value`
    will display.

    Use the `TooltipIcon` to provide

    - helpful information to users without taking up a lot of screen space
    - tooltips next to Panel widgets that do not support tooltips yet.

    Reference: https://panel.holoviz.org/reference/indicators/TooltipIcon.html

    :Example:

    >>> pn.widgets.TooltipIcon(value="This is a simple tooltip by using a string")
    """


    align = Align(default='center', doc="""
        Whether the object should be aligned with the start, end or
        center of its container. If set as a tuple it will declare
        (vertical, horizontal) alignment.""")

    value = param.ClassSelector(default="Description", class_=(str, Tooltip), doc="""
        The description in the tooltip.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'label': None,
        'name': None,
        'value': 'description',
    }

    _widget_type = _BkTooltipIcon


__all__ = [
    "BooleanIndicator",
    "BooleanStatus",
    "Dial",
    "Gauge",
    "LinearGauge",
    "LoadingSpinner",
    "Number",
    "Progress",
    "String",
    "TooltipIcon",
    "Tqdm",
    "Trend",
    "ValueIndicator",
]
