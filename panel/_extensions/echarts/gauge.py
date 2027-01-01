from __future__ import annotations

import re

from typing import Any

import param

from panel.widgets.indicators import ValueIndicator

from .echarts import _Chart, _serialize

_VALUE_FORMAT = re.compile(r'{value:([^{}]*)}')


class Gauge(_Chart, ValueIndicator):
    """Display a numeric reading as a needle on a circular scale.

    Reference: https://panel.holoviz.org/reference/indicators/Gauge.html

    Use fractional thresholds in `colors`, for example
    `[(0.8, 'green'), (1, 'red')]` for a red band over the last fifth.
    """

    annulus_width = param.Integer(default=10, doc="""
      Width of the gauge annulus.""")

    bounds = param.Range(default=(0, 100), doc="""
      The lower and upper bounds of the gauge.""")

    colors = param.List(default=None, item_type=tuple, doc="""
      Color thresholds for the Gauge, specified as a list of tuples
      of the fractional threshold and the color to switch to.""")

    custom_opts = param.Dict(doc="""
      Additional options to pass to the ECharts Gauge definition.""")

    end_angle = param.Number(default=-45, doc="""
      Angle at which the gauge ends, in degrees.""")

    format = param.String(default='{value}%', doc="""
      ECharts value template, or a numeric Python format such as `{value:.2f} MPa`.""")

    height = param.Integer(default=300, bounds=(0, None), allow_None=True, allow_refs=False, doc="""
      Height of the gauge in pixels.""")

    # JSComponent would otherwise make the Widget label alias constant.
    name = param.String(default='', constant=False, allow_None=False, doc="""
      Alias for label.""")

    num_splits = param.Integer(default=10, doc="""
      Number of splits along the gauge.""")

    show_labels = param.Boolean(default=True, doc="""
      Whether to label the ticks along the dial.""")

    show_ticks = param.Boolean(default=True, doc="""
      Whether to show ticks along the dial.""")

    start_angle = param.Number(default=225, doc="""
      Angle at which the gauge starts.""")

    title_size = param.Integer(default=18, allow_None=True, doc="""
      Size of the title font in pixels.""")

    tooltip_format = param.String(default='{b} : {c}%', doc="""
      Formatting string for the hover tooltip.""")

    value = param.Number(default=25, allow_None=True, doc="""
      Reading within the declared bounds.""")

    width = param.Integer(default=300, bounds=(0, None), allow_None=True, allow_refs=False, doc="""
      Width of the gauge in pixels.""")

    _spec = param.Dict(doc="""The ECharts gauge option dictionary.""")

    _linked_properties = ValueIndicator._linked_properties
    _model_props = ('disabled', 'height', 'width')

    # Only the computed series goes to the browser, not a second set of inputs.
    _rename = dict.fromkeys((
        'annulus_width', 'bounds', 'colors', 'custom_opts', 'end_angle', 'format',
        'num_splits', 'show_ticks', 'show_labels', 'start_angle', 'tooltip_format',
        'title_size', 'value',
    ))

    def __init__(self, **params):
        super().__init__(**params)
        self._update_value_bounds()

    @property
    def _linkable_params(self) -> list[str]:
        return [p for p in super()._linkable_params if not p.startswith('_')]

    @param.depends('bounds', watch=True)
    def _update_value_bounds(self):
        self.param.value.bounds = self.bounds

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        value = params.get('value', self.value)
        formatter = params.get('format', self.format)
        if '{value:' in formatter:
            formatter = _VALUE_FORMAT.sub(lambda m: format(value, m[1]) if value is not None else '-', formatter)
        vmin, vmax = params.get('bounds', self.bounds)
        data: dict[str, Any] = {
            # Keeps the surrounding surface visible under dark ECharts themes.
            'backgroundColor': 'transparent',
            'tooltip': {
                'formatter': params.get('tooltip_format', self.tooltip_format)
            },
            'series': [{
                'name': 'Gauge',
                'type': 'gauge',
                'axisTick': {'show': params.get('show_ticks', self.show_ticks)},
                'axisLabel': {'show': params.get('show_labels', self.show_labels)},
                'title': {'fontWeight': 'bold', 'fontSize': params.get('title_size', self.title_size)},
                'splitLine': {'show': True},
                'radius': '100%',
                'detail': {'formatter': formatter},
                'min': vmin,
                'max': vmax,
                'startAngle': params.get('start_angle', self.start_angle),
                'endAngle': params.get('end_angle', self.end_angle),
                'splitNumber': params.get('num_splits', self.num_splits),
                'data': [{'value': value, 'name': self.label}],
                'axisLine': {
                    'lineStyle': {
                        'width': params.get('annulus_width', self.annulus_width),
                    }
                }
            }]
        }
        mode = props.get('sizing_mode', self.sizing_mode) or 'fixed'
        if 'stretch' in mode:
            data['responsive'] = True
        for dimension in ('width', 'height'):
            if dimension not in props and 'sizing_mode' not in props:
                continue
            if mode in ('stretch_both', f'stretch_{dimension}'):
                props[dimension] = None
            else:
                props.setdefault(dimension, getattr(self, dimension))
        self._apply_implicit_size(props)
        colors = params.get('colors', self.colors)
        if colors:
            # ECharts draws each color up to its threshold in list order.
            data['series'][0]['axisLine']['lineStyle']['color'] = sorted(
                colors, key=lambda threshold: threshold[0]
            )
        data = _serialize(data)
        custom_opts = params.get('custom_opts', self.custom_opts)
        if custom_opts:
            gauge = data['series'][0]
            for k, v in _serialize(custom_opts).items():
                if isinstance(gauge.get(k), dict) and isinstance(v, dict):
                    gauge[k].update(v)
                else:
                    gauge[k] = v
        props['_spec'] = data
        return props
