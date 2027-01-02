import io
import logging

from decimal import Decimal

import pytest

from bokeh.core.serialization import Serializer
from bokeh.models import ColumnDataSource

from panel.config import config
from panel.widgets.indicators import (
    BooleanStatus, Dial, Gauge, LinearGauge, LoadingSpinner, Number, String,
    Tqdm, Trend,
)


@pytest.mark.parametrize(('indicator_cls', 'value'), [(Number, 42), (String, 'Ready')])
def test_indicator_label_update(indicator_cls, value, document, comm):
    indicator = indicator_cls(label='Original', value=value)
    model = indicator.get_root(document, comm)

    indicator.label = 'Updated'
    assert 'Updated' in model.text
    assert 'Original' not in model.text

    indicator.label = ''
    assert 'Updated' not in model.text
    assert str(value) in model.text


def test_boolean_status_preserves_indicator_and_user_css_classes(document, comm):
    status = BooleanStatus(value=True, color='danger')
    model = status.get_root(document, comm)
    assert model.css_classes == ['dot-filled', 'danger']

    status.css_classes = ['probe']
    assert model.css_classes == ['dot-filled', 'danger', 'probe']

    status.value = False
    assert model.css_classes == ['dot', 'probe']


def test_loading_spinner_preserves_classes_and_stylesheets(document, comm):
    spinner = LoadingSpinner(value=True, stylesheets=[':host { opacity: 0.5; }'])
    model = spinner.get_root(document, comm)
    assert model.css_classes == ['loader', 'spin', 'dark-light']

    spinner.css_classes = ['probe']
    assert model.css_classes == ['loader', 'spin', 'dark-light', 'probe']

    spinner.size = 50
    assert any('--loading-spinner-size: 50px' in str(s) for s in model.stylesheets)
    assert any('loadingspinner.css' in getattr(s, 'url', '') for s in model.stylesheets)
    assert ':host { opacity: 0.5; }' in model.stylesheets
    assert model.min_width == 50
    assert model.min_height == 50


def test_number_none(document, comm):
    number = Number(value=None, label='Value')

    model = number.get_root(document, comm)

    assert model.text.endswith("&lt;div style=&quot;font-size: 54pt; color: currentcolor&quot;&gt;-&lt;/div&gt;")

    number.nan_format = 'nan'

    assert model.text.endswith("&lt;div style=&quot;font-size: 54pt; color: currentcolor&quot;&gt;nan&lt;/div&gt;")


@pytest.mark.parametrize('value,expected', [(5, '5'), (None, '-'), (float('nan'), '-')])
@pytest.mark.parametrize('indicator', [Number, Dial, LinearGauge])
def test_nan_format_keeps_format_text(document, comm, indicator, value, expected):
    model = indicator(value=value, format='{value} nanoseconds').get_root(document, comm)

    if indicator is Number:
        assert f'&gt;{expected} nanoseconds&lt;' in model.text
    else:
        texts = [cds.data['text'] for cds in model.select({'type': ColumnDataSource}) if 'text' in cds.data]
        assert any(f'{expected} nanoseconds' in text for text in texts)


def test_number_thresholds(document, comm):
    number = Number(value=0, colors=[(0.33, 'green'), (0.66, 'yellow'), (1, 'red')])

    model = number.get_root(document, comm)

    assert 'green' in model.text

    number.value = 0.5

    assert 'yellow' in model.text

    number.value = 0.7

    assert 'red' in model.text


def test_number_thresholds_out_of_order(document, comm):
    number = Number(value=0, colors=[(1, 'red'), (0.33, 'green'), (0.66, 'yellow')])

    model = number.get_root(document, comm)

    assert 'green' in model.text

    number.value = 0.5

    assert 'yellow' in model.text

    number.value = 0.7

    assert 'red' in model.text


def test_dial_thresholds(document, comm):
    dial = Dial(value=0, colors=[(0.33, 'green'), (0.66, 'yellow'), (1, 'red')])

    model = dial.get_root(document, comm)

    cds = model.select(name='annulus_source')

    assert ['green', '#e8e8e8'] == cds.data['color']

    dial.value = 50

    assert ['yellow', '#e8e8e8'] == cds.data['color']

    dial.value = 72

    assert ['red', '#e8e8e8'] == cds.data['color']

def test_dial_thresholds_out_of_order(document, comm):
    dial = Dial(value=0, colors=[(1, 'red'), (0.33, 'green'), (0.66, 'yellow')])

    model = dial.get_root(document, comm)

    cds = model.select(name='annulus_source')

    assert ['green', '#e8e8e8'] == cds.data['color']

    dial.value = 50

    assert ['yellow', '#e8e8e8'] == cds.data['color']

    dial.value = 72

    assert ['red', '#e8e8e8'] == cds.data['color']



def test_dial_none(document, comm):
    dial = Dial(value=None, label='Value')

    model = dial.get_root(document, comm)

    cds = model.select(name='annulus_source')

    assert list(cds.data['starts']) == [9.861110273767961, 9.861110273767961]
    assert list(cds.data['ends']) == [9.861110273767961, 5.846852994181004]

    text_cds = model.select(name='label_source')

    assert text_cds.data['text'] == ['Value', '-%', '0%', '100%']

    dial.nan_format = 'nan'

    assert text_cds.data['text'] == ['Value', 'nan%', '0%', '100%']


def test_dial_thresholds_with_bounds(document, comm):
    dial = Dial(value=25, colors=[(0.33, 'green'), (0.66, 'yellow'), (1, 'red')],
                bounds=(25, 75))

    model = dial.get_root(document, comm)

    cds = model.select(name='annulus_source')

    assert ['green', '#e8e8e8'] == cds.data['color']

    dial.value = 50

    assert ['yellow', '#e8e8e8'] == cds.data['color']

    dial.value = 75

    assert ['red', '#e8e8e8'] == cds.data['color']


def test_dial_bounds():
    dial = Dial(bounds=(0, 20))

    with pytest.raises(ValueError):
        dial.value = 100


def test_gauge_bounds():
    dial = Gauge(bounds=(0, 20))

    with pytest.raises(ValueError):
        dial.value = 100


def test_gauge_layout_properties(document):
    gauge = Gauge()
    model = gauge.get_root(document)
    assert not {'disabled', 'height', 'width'}.intersection(model.data.properties())
    gauge.param.update(disabled=True, height=230, width=320)
    assert model.disabled
    assert (model.height, model.width) == (230, 320)
    gauge.disabled = False
    assert not model.disabled


def test_gauge_linkable_params():
    gauge = Gauge()
    assert 'width' in gauge._linkable_params
    assert not {'_dark', '_spec'}.intersection(gauge._linkable_params)


def test_gauge_creation():
    gauge = Gauge(label="Test", value=50, bounds=(0, 100))
    assert gauge.value == 50
    assert gauge.bounds == (0, 100)
    assert gauge.label == "Test"


def test_gauge_colors():
    gauge = Gauge(value=75, colors=[(0.4, 'green'), (0.8, 'yellow'), (1, 'red')])
    assert gauge.colors == [(0.4, 'green'), (0.8, 'yellow'), (1, 'red')]


def test_gauge_custom_opts():
    gauge = Gauge(value=50, custom_opts={'pointer': {'width': 5}})
    assert gauge.custom_opts == {'pointer': {'width': 5}}


def test_gauge_replace_title():
    gauge = Gauge(custom_opts={'title': None})
    assert gauge.get_root().data._spec['series'][0]['title'] is None


def test_gauge_serializes_custom_opts():
    import numpy as np
    pytest.importorskip('pyecharts')
    from pyecharts.commons.utils import JsCode

    formatter = JsCode('function(v) { return v + "!" }')
    gauge = Gauge(custom_opts={'detail': {'formatter': formatter}, 'center': np.array([50, 25])})
    series = gauge.get_root().data._spec['series'][0]
    assert series['detail']['formatter'] == formatter.js_code
    assert series['center'] == [50, 25]


def test_gauge_rejects_python_formatter():
    with pytest.raises(TypeError, match='Python functions'):
        Gauge(custom_opts={'detail': {'formatter': lambda v: str(v)}}).get_root()


def test_gauge_process_param_change():
    gauge = Gauge(label="G", value=50, bounds=(0, 100))
    msg = gauge._process_param_change({
        'value': 50, 'bounds': (0, 100), 'tooltip_format': '{b} : {c}%',
        'show_ticks': True, 'show_labels': True, 'title_size': 18,
        'format': '{value}%', 'start_angle': 225, 'end_angle': -45,
        'num_splits': 10, 'annulus_width': 10,
    })
    assert '_spec' in msg
    assert msg['_spec']['series'][0]['type'] == 'gauge'
    assert msg['_spec']['series'][0]['data'][0]['value'] == 50
    assert msg['_spec']['series'][0]['min'] == 0
    assert msg['_spec']['series'][0]['max'] == 100


def test_gauge_process_param_change_with_colors():
    gauge = Gauge(label="G", value=75, bounds=(0, 100),
                  colors=[(0.5, 'green'), (1, 'red')])
    msg = gauge._process_param_change({
        'value': 75, 'bounds': (0, 100), 'tooltip_format': '{b} : {c}%',
        'show_ticks': True, 'show_labels': True, 'title_size': 18,
        'format': '{value}%', 'start_angle': 225, 'end_angle': -45,
        'num_splits': 10, 'annulus_width': 10,
        'colors': [(0.5, 'green'), (1, 'red')],
    })
    assert msg['_spec']['series'][0]['axisLine']['lineStyle']['color'] == [
        (0.5, 'green'), (1, 'red')
    ]


def test_gauge_colors_out_of_order(document, comm):
    gauge = Gauge(value=30, colors=[(1, 'red'), (0.4, 'green'), (0.8, 'yellow')])

    model = gauge.get_root(document, comm)

    assert model.data._spec['series'][0]['axisLine']['lineStyle']['color'] == [
        (0.4, 'green'), (0.8, 'yellow'), (1, 'red')
    ]

    gauge.colors = [(1, 'red'), (0.5, 'green')]

    assert model.data._spec['series'][0]['axisLine']['lineStyle']['color'] == [
        (0.5, 'green'), (1, 'red')
    ]


def test_gauge_needs_no_named_extension(caplog, monkeypatch):
    from panel.config import panel_extension

    monkeypatch.setattr(panel_extension, '_loaded_extensions', [])
    with caplog.at_level(logging.WARNING):
        Gauge(label='G', value=50)
    assert 'Gauge requires the ECharts library' not in caplog.text


@pytest.mark.parametrize('params', [{'width': None}, {'sizing_mode': 'stretch_width'}])
def test_gauge_implicit_size(params):
    gauge = Gauge(height=None, **params)
    model = gauge.get_root()
    assert model.min_height == 100
    if gauge.width is None:
        assert model.min_width == 100
    gauge.height = 60
    assert model.min_height is None
    assert model.height == 60
    gauge.height = None
    assert model.min_height == 100


def test_gauge_switch_stretched_dimensions():
    gauge = Gauge(sizing_mode='stretch_width')
    model = gauge.get_root()
    assert (model.width, model.height) == (None, 300)
    gauge.width = 450
    assert model.width is None
    gauge.sizing_mode = 'stretch_height'
    assert (model.width, model.height) == (450, None)
    gauge.sizing_mode = 'stretch_both'
    assert (model.width, model.height) == (None, None)
    gauge.sizing_mode = 'fixed'
    assert (model.width, model.height) == (450, 300)


def test_gauge_background_is_transparent():
    assert Gauge(value=25)._process_param_change({})['_spec']['backgroundColor'] == 'transparent'


def test_gauge_decimal_values():
    gauge = Gauge(value=Decimal('1.25'), bounds=(0, Decimal('2.5')), colors=[(Decimal('0.5'), 'green')])
    spec = gauge.get_root().data._spec
    Serializer().encode(spec)
    series = spec['series'][0]
    assert series['data'][0]['value'] == 1.25
    assert series['max'] == 2.5
    assert series['axisLine']['lineStyle']['color'] == [(0.5, 'green')]


def test_gauge_numeric_format():
    """Support numeric precision without changing plain ECharts templates (#5928)."""
    gauge = Gauge(format='{value:0.2f} MPa', value=1.234)
    model = gauge.get_root()
    assert model.data._spec['series'][0]['detail']['formatter'] == '1.23 MPa'
    gauge.value = 2
    assert model.data._spec['series'][0]['detail']['formatter'] == '2.00 MPa'
    gauge.value = None
    assert model.data._spec['series'][0]['detail']['formatter'] == '- MPa'
    gauge.format = '{value}%'
    assert model.data._spec['series'][0]['detail']['formatter'] == '{value}%'


def test_gauge_update_bounds_label_and_style():
    gauge = Gauge(label='Temperature', custom_opts={'title': {'color': 'red'}})
    model = gauge.get_root()
    gauge.name = 'Room'
    assert gauge.label == 'Room'
    assert model.data._spec['series'][0]['data'] == [{'name': 'Room', 'value': 25}]
    gauge.bounds = (10, 50)
    series = model.data._spec['series'][0]
    assert series['data'] == [{'name': 'Room', 'value': 25}]
    assert series['title'] == {'fontSize': 18, 'fontWeight': 'bold', 'color': 'red'}
    assert (series['min'], series['max']) == (10, 50)
    with pytest.raises(ValueError):
        gauge.value = 60


def test_tqdm_color():
    tqdm = Tqdm()
    tqdm.text_pane.styles={'color': 'green'}
    for _ in tqdm(range(2)):
        pass
    assert tqdm.text_pane.styles["color"]=="green"


def test_tqdm_keeps_user_file():
    tqdm = Tqdm()
    out = io.StringIO()
    for _ in tqdm(range(2), file=out):
        pass
    assert out.getvalue()


def test_tqdm_pandas():
    pd = pytest.importorskip('pandas')
    tqdm = Tqdm()
    tqdm.pandas()
    pd.Series(range(3)).progress_apply(lambda x: x)
    assert tqdm.value == 3


@pytest.mark.parametrize(('theme', 'text', 'unfilled'), [
    ('default', 'black', '#e8e8e8'), ('dark', 'white', '#424242')
])
def test_dial_colors_follow_theme(document, comm, theme, text, unfilled):
    with config.set(theme=theme):
        model = Dial(value=25).get_root(document, comm)

    labels = model.select_one({'name': 'label_source'}).data['color']
    annulus = model.select_one({'name': 'annulus_source'}).data['color']
    needle = model.select_one({'name': 'needle_renderer'}).glyph
    assert labels[0] == labels[2] == text
    assert annulus[-1] == unfilled
    assert needle.fill_color == text


def test_dial_explicit_colors_override_theme(document, comm):
    with config.set(theme='dark'):
        model = Dial(value=25, label_color='red', needle_color='blue', unfilled_color='grey').get_root(document, comm)

    assert model.select_one({'name': 'label_source'}).data['color'][0] == 'red'
    assert model.select_one({'name': 'annulus_source'}).data['color'][-1] == 'grey'
    assert model.select_one({'name': 'needle_renderer'}).glyph.fill_color == 'blue'


@pytest.mark.parametrize(('kwargs', 'size'), [
    ({'max_width': 150}, (150, 250)),
    ({'max_height': 100}, (250, 100)),
    ({'width': 100, 'max_width': 150}, (100, 250)),
])
def test_dial_figure_size_respects_max_dimensions(document, comm, kwargs, size):
    model = Dial(value=25, **kwargs).get_root(document, comm)

    assert (model.width, model.height) == size


@pytest.mark.parametrize('sizing_mode', ['stretch_width', 'stretch_height', 'stretch_both'])
def test_dial_forwards_max_dimensions_to_figure(document, comm, sizing_mode):
    model = Dial(
        value=25, sizing_mode=sizing_mode, max_width=150, max_height=200
    ).get_root(document, comm)

    assert (model.max_width, model.max_height) == (150, 200)
    assert (model.width, model.height) == (150, 200)


def test_dial_max_dimensions_update_forwarded(document, comm):
    dial = Dial(value=25, sizing_mode='stretch_width')
    model = dial.get_root(document, comm)

    dial.max_width = 150
    dial.max_height = 100

    assert (model.max_width, model.max_height) == (150, 100)


def test_dial_max_width_update(document, comm):
    dial = Dial(value=25)
    model = dial.get_root(document, comm)

    dial.max_width = 150

    assert model.width == 150
    x_range = model.x_range
    assert (x_range.end-x_range.start)/(model.y_range.end-model.y_range.start) == pytest.approx(150/250)


def test_dial_needle_color_update(document, comm):
    dial = Dial(value=25)
    model = dial.get_root(document, comm)

    dial.needle_color = 'blue'

    assert model.select_one({'name': 'needle_renderer'}).glyph.fill_color == 'blue'
    assert model.select_one({'name': 'needle_hub_renderer'}).glyph.fill_color == 'blue'


def test_dial_is_transparent(document, comm):
    model = Dial(value=25).get_root(document, comm)

    assert model.background_fill_alpha == 0
    assert model.border_fill_alpha == 0


def test_dial_label_and_background_update(document, comm):
    dial = Dial(label='Speed', value=25)
    model = dial.get_root(document, comm)
    labels = model.select_one({'name': 'label_source'})

    assert labels.data['text'][0] == 'Speed'
    assert model.background_fill_alpha == 0
    assert model.background_fill_color == '#ffffff'

    dial.label = 'RPM'
    assert labels.data['text'][0] == 'RPM'

    dial.background = 'red'
    assert model.background_fill_alpha == 1
    assert model.background_fill_color == 'red'

    dial.background = None
    assert model.background_fill_alpha == 0
    assert model.background_fill_color == '#ffffff'

    dial.background = 'blue'
    assert model.background_fill_alpha == 1
    assert model.background_fill_color == 'blue'

    dial.background = 'transparent'
    assert model.background_fill_alpha == 0
    assert model.background_fill_color == '#ffffff'


def test_dial_hides_needle_for_none(document, comm):
    dial = Dial(value=None)
    model = dial.get_root(document, comm)
    needle = model.select_one({'name': 'needle_source'})

    assert list(needle.data['radius']) == [0]

    dial.value = 50

    assert list(needle.data['radius']) == [0.9]


@pytest.mark.parametrize(('width', 'height'), [(250, 250), (400, 200), (200, 400)])
def test_dial_ranges_preserve_aspect(document, comm, width, height):
    model = Dial(value=25, width=width, height=height).get_root(document, comm)

    x_span = model.x_range.end - model.x_range.start
    y_span = model.y_range.end - model.y_range.start
    assert x_span/width == pytest.approx(y_span/height)
    assert model.x_range.start < -1 and model.x_range.end > 1
    assert model.y_range.end > 1


def test_dial_ranges_follow_size(document, comm):
    dial = Dial(value=25)
    model = dial.get_root(document, comm)

    dial.width = 500

    x_span = model.x_range.end - model.x_range.start
    y_span = model.y_range.end - model.y_range.start
    assert x_span/500 == pytest.approx(y_span/250)


def test_dial_tick_labels_align_inwards(document, comm):
    model = Dial(value=25).get_root(document, comm)
    labels = model.select_one({'name': 'label_source'}).data

    assert labels['align'] == ['center', 'center', 'left', 'right']
    assert list(labels['rot']) == [0, 0, 0, 0]
    # Value row sits below the min/max labels to avoid overlapping them.
    assert labels['y'][1] < labels['y'][2]


def test_linear_gauge_is_transparent(document, comm):
    model = LinearGauge(value=25).get_root(document, comm)

    assert model.background_fill_alpha == 0
    assert model.border_fill_alpha == 0


def test_linear_gauge_none_value(document, comm):
    gauge = LinearGauge(value=None)

    model = gauge.get_root(document, comm)
    needle = model.select_one({'name': 'needle_source'})
    assert needle.data['text'] == ['-%']

    gauge.value = 30
    assert needle.data['text'] == ['30.00%']

    gauge.value = None
    assert needle.data['text'] == ['-%']


def test_linear_gauge_nonzero_lower_bound_horizontal(document, comm):
    gauge = LinearGauge(
        label='Temperature',
        value=50,
        bounds=(20, 100),
        format='{value:.0f} C',
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
        horizontal=True,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data
    needle = model.select_one({'name': 'needle_source'}).data

    assert bar['y0'] == [20, 50, 60.0]
    assert bar['y1'] == [50, 60.0, 100]
    assert bar['color'] == ['green', gauge._unfilled_color, gauge._unfilled_color]
    assert needle['y'] == [50]
    assert needle['text'] == ['50 C']
    assert model.xaxis.ticker.ticks == [20, 60.0, 100]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert len(text_renderers) == 1
    assert text_renderers[0].glyph.x == 20


def test_linear_gauge_nonzero_lower_bound_vertical(document, comm):
    gauge = LinearGauge(
        value=80,
        bounds=(20, 100),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
        horizontal=False,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data

    assert bar['y0'] == [20, 60.0, 80]
    assert bar['y1'] == [60.0, 80, 100]
    assert bar['color'] == ['green', 'red', gauge._unfilled_color]
    assert model.yaxis.ticker.ticks == [20, 60.0, 100]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert len(text_renderers) == 1
    assert text_renderers[0].glyph.y == 20


def test_linear_gauge_nonzero_bounds_color_selection(document, comm):
    gauge = LinearGauge(
        value=30,
        bounds=(20, 100),
        colors=[(0.2, 'green'), (1, 'red')],
        show_boundaries=False,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [20, 30]
    assert bar['y1'] == [30, 100]
    assert bar['color'] == ['green', gauge._unfilled_color]

    gauge.value = 50
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [20, 50]
    assert bar['y1'] == [50, 100]
    assert bar['color'] == ['red', gauge._unfilled_color]

    list_gauge = LinearGauge(
        value=80,
        bounds=(10, 110),
        colors=['green', 'gold', 'red'],
        show_boundaries=False,
    )
    list_model = list_gauge.get_root(document, comm)
    list_bar = list_model.select_one({'name': 'bar_source'}).data
    assert list_bar['y0'] == [10, 80]
    assert list_bar['y1'] == [80, 110]
    assert list_bar['color'] == ['red', list_gauge._unfilled_color]

    bands_gauge = LinearGauge(
        value=80,
        bounds=(10, 110),
        colors=['green', 'gold', 'red'],
        show_boundaries=True,
    )
    bands_model = bands_gauge.get_root(document, comm)
    bands_bar = bands_model.select_one({'name': 'bar_source'}).data
    assert bands_bar['color'] == ['green', 'gold', 'red', bands_gauge._unfilled_color]

    list_gauge.value = 60
    assert list_model.select_one({'name': 'bar_source'}).data['color'] == ['gold', list_gauge._unfilled_color]
    list_gauge.value = 40
    assert list_model.select_one({'name': 'bar_source'}).data['color'] == ['green', list_gauge._unfilled_color]


def test_linear_gauge_float_bounds_exact_ticks_and_boundary_color(document, comm):
    gauge = LinearGauge(
        value=0.0,
        bounds=(-0.2, 0.1),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data
    assert model.yaxis.ticker.ticks[0] == -0.2
    assert model.yaxis.ticker.ticks[-1] == 0.1
    assert bar['y1'][-1] == 0.1

    list_gauge = LinearGauge(
        value=0.0,
        bounds=(-0.2, 0.1),
        colors=['green', 'gold', 'red'],
        show_boundaries=True,
    )
    list_model = list_gauge.get_root(document, comm)
    assert list_model.yaxis.ticker.ticks[-1] == 0.1

    hidden = LinearGauge(
        value=0.2,
        bounds=(0.1, 0.3),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=False,
    )
    hidden_bar = hidden.get_root(document, comm).select_one({'name': 'bar_source'}).data
    shown = LinearGauge(
        value=0.2,
        bounds=(0.1, 0.3),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
    )
    shown_bar = shown.get_root(document, comm).select_one({'name': 'bar_source'}).data
    assert hidden_bar == {'y0': [0.1, 0.2], 'y1': [0.2, 0.3], 'color': ['green', hidden._unfilled_color]}
    assert shown_bar == {'y0': [0.1, 0.2], 'y1': [0.2, 0.3], 'color': ['green', shown._unfilled_color]}


def test_linear_gauge_clear_colors_removes_stale_ticks(document, comm):
    gauge = LinearGauge(
        value=50,
        bounds=(20, 100),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
    )
    model = gauge.get_root(document, comm)
    assert model.yaxis.ticker.ticks == [20, 60.0, 100]

    gauge.colors = None
    assert model.yaxis.ticker.ticks == [20, 100]

    gauge.value = 80
    assert model.yaxis.ticker.ticks == [20, 100]
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [20, 80]
    assert bar['y1'] == [80, 100]
    assert bar['color'] == [gauge.default_color, gauge._unfilled_color]

    no_colors = LinearGauge(
        value=50,
        bounds=(20, 100),
        colors=None,
        show_boundaries=True,
    )
    no_colors_model = no_colors.get_root(document, comm)
    assert no_colors_model.yaxis.ticker.ticks == [20, 100]


def test_linear_gauge_bounds_update_past_value_clamps_bar(document, comm):
    gauge = LinearGauge(value=25, colors=['green', 'gold', 'red'], show_boundaries=False)
    model = gauge.get_root(document, comm)

    gauge.bounds = (-100, -20)
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [-100]
    assert bar['y1'] == [-20]
    assert bar['color'] == ['red']

    gauge.value = -60
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [-100, -60]
    assert bar['y1'] == [-60, -20]
    assert bar['color'] == ['gold', gauge._unfilled_color]

    gauge.bounds = (50, 100)
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [50]
    assert bar['y1'] == [100]
    assert bar['color'] == [gauge._unfilled_color]

    bands = LinearGauge(value=25, colors=['green', 'gold', 'red'], show_boundaries=True)
    bands_model = bands.get_root(document, comm)

    bands.bounds = (-100, -20)
    bands_bar = bands_model.select_one({'name': 'bar_source'}).data
    assert bands_bar['y0'][0] == -100
    assert bands_bar['y1'][-1] == -20
    assert bands_bar['color'] == ['green', 'gold', 'red']

    bands.bounds = (50, 100)
    bands_bar = bands_model.select_one({'name': 'bar_source'}).data
    assert bands_bar['y0'][0] == 50
    assert bands_bar['y1'][-1] == 100
    assert bands_bar['color'] == [bands._unfilled_color] * 3


def test_linear_gauge_negative_bounds(document, comm):
    gauge = LinearGauge(
        value=0,
        bounds=(-50, 50),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
        horizontal=True,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data

    assert bar['y0'] == [-50, 0.0]
    assert bar['y1'] == [0.0, 50]
    assert bar['color'] == ['green', gauge._unfilled_color]
    assert model.xaxis.ticker.ticks == [-50, 0.0, 50]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert text_renderers[0].glyph.x == -50


def test_linear_gauge_bounds_update_refreshes_ticks_and_label(document, comm):
    gauge = LinearGauge(
        value=50,
        bounds=(20, 100),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
        horizontal=True,
    )
    model = gauge.get_root(document, comm)
    assert model.xaxis.ticker.ticks == [20, 60.0, 100]

    gauge.bounds = (10, 90)
    bar = model.select_one({'name': 'bar_source'}).data
    assert model.x_range.start == 10
    assert model.x_range.end == 90
    assert model.xaxis.ticker.ticks == [10, 50.0, 90]
    assert bar['y0'] == [10, 50.0]
    assert bar['y1'] == [50.0, 90]
    assert bar['color'] == ['green', gauge._unfilled_color]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert text_renderers[0].glyph.x == 10


def test_linear_gauge_none_value_with_nonzero_bounds(document, comm):
    gauge = LinearGauge(
        value=None,
        bounds=(20, 100),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data
    assert bar['y0'] == [20, 60.0]
    assert bar['y1'] == [60.0, 100]
    assert bar['color'] == [gauge._unfilled_color, gauge._unfilled_color]


@pytest.mark.parametrize('horizontal', [False, True])
@pytest.mark.parametrize(
    ('bounds', 'colors', 'at_threshold', 'just_above'),
    [
        ((1, 101), [(0.29, 'green'), (1, 'red')], 30, 30.001),
        ((0, 100), [(0.29, 'green'), (1, 'red')], 29, 29.001),
        ((0, 100), [(0.14, 'green'), (1, 'red')], 14, 14.001),
        ((-0.1, 5.9), [(0.2, 'green'), (1, 'red')], 1.1, 1.101),
        ((-0.1, 5.9), [(0.29, 'green'), (1, 'red')], 1.64, 1.641),
        ((1e12, 1e12 + 1), [(0.5, 'green'), (1, 'red')], 1e12 + 0.5, 1e12 + 0.5005),
        ((1e15, 1e15 + 1), [(0.5, 'green'), (1, 'red')], 1e15 + 0.5, 1e15 + 0.75),
    ],
)
def test_linear_gauge_threshold_rounding(
    document, comm, horizontal, bounds, colors, at_threshold, just_above
):
    hidden = LinearGauge(
        value=at_threshold,
        bounds=bounds,
        colors=colors,
        show_boundaries=False,
        horizontal=horizontal,
    )
    hidden_model = hidden.get_root(document, comm)
    hidden_bar = hidden_model.select_one({'name': 'bar_source'}).data
    assert hidden_bar['color'] == ['green', hidden._unfilled_color]

    shown = LinearGauge(
        value=at_threshold,
        bounds=bounds,
        colors=colors,
        show_boundaries=True,
        horizontal=horizontal,
    )
    shown_model = shown.get_root(document, comm)
    shown_bar = shown_model.select_one({'name': 'bar_source'}).data
    assert shown_bar['color'] == ['green', shown._unfilled_color]

    hidden.value = just_above
    assert hidden_model.select_one({'name': 'bar_source'}).data['color'] == [
        'red', hidden._unfilled_color
    ]

    shown.value = just_above
    assert shown_model.select_one({'name': 'bar_source'}).data['color'] == [
        'green', 'red', shown._unfilled_color
    ]


@pytest.mark.parametrize('show_boundaries', [False, True])
def test_linear_gauge_large_offset_unit_span_renders_segments(document, comm, show_boundaries):
    vmin, vmax = 1e15, 1e15 + 1
    value = 1e15 + 0.75

    default_gauge = LinearGauge(
        value=value,
        bounds=(vmin, vmax),
        show_boundaries=show_boundaries,
    )
    default_bar = default_gauge.get_root(document, comm).select_one({'name': 'bar_source'}).data
    assert default_bar == {
        'y0': [vmin, value],
        'y1': [value, vmax],
        'color': [default_gauge.default_color, default_gauge._unfilled_color],
    }

    colored_gauge = LinearGauge(
        value=value,
        bounds=(vmin, vmax),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=show_boundaries,
    )
    colored_bar = colored_gauge.get_root(document, comm).select_one({'name': 'bar_source'}).data
    if show_boundaries:
        assert colored_bar == {
            'y0': [vmin, vmin + 0.5, value],
            'y1': [vmin + 0.5, value, vmax],
            'color': ['green', 'red', colored_gauge._unfilled_color],
        }
    else:
        assert colored_bar == {
            'y0': [vmin, value],
            'y1': [value, vmax],
            'color': ['red', colored_gauge._unfilled_color],
        }


@pytest.mark.parametrize('horizontal', [False, True])
def test_linear_gauge_partial_color_thresholds_extend_to_vmax(document, comm, horizontal):
    gauge = LinearGauge(
        value=90,
        bounds=(20, 100),
        colors=[(0.25, 'green'), (0.75, 'red')],
        show_boundaries=True,
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)
    bar = model.select_one({'name': 'bar_source'}).data
    axis = model.xaxis[0] if horizontal else model.yaxis[0]
    assert bar['y0'] == [20, 40.0, 90]
    assert bar['y1'] == [40.0, 90, 100]
    assert bar['color'] == ['green', 'red', gauge._unfilled_color]
    assert axis.ticker.ticks == [20, 40.0, 100]

    hidden = LinearGauge(
        value=90,
        bounds=(20, 100),
        colors=[(0.25, 'green'), (0.75, 'red')],
        show_boundaries=False,
        horizontal=horizontal,
    )
    hidden_bar = hidden.get_root(document, comm).select_one({'name': 'bar_source'}).data
    assert hidden_bar['y0'] == [20, 90]
    assert hidden_bar['y1'] == [90, 100]
    assert hidden_bar['color'] == ['red', hidden._unfilled_color]

    neg_gauge = LinearGauge(
        value=70,
        bounds=(-20, 80),
        colors=[(0.5, 'green'), (0.8, 'gold')],
        show_boundaries=True,
        horizontal=horizontal,
    )
    neg_model = neg_gauge.get_root(document, comm)
    neg_bar = neg_model.select_one({'name': 'bar_source'}).data
    neg_axis = neg_model.xaxis[0] if horizontal else neg_model.yaxis[0]
    assert neg_bar['y0'] == [-20, 30.0, 70]
    assert neg_bar['y1'] == [30.0, 70, 80]
    assert neg_bar['color'] == ['green', 'gold', neg_gauge._unfilled_color]
    assert neg_axis.ticker.ticks == [-20, 30.0, 80]


def test_linear_gauge_orientation_change_updates_ticks_and_label(document, comm):
    gauge = LinearGauge(
        value=50,
        bounds=(20, 100),
        colors=[(0.5, 'green'), (1, 'red')],
        show_boundaries=True,
        horizontal=False,
    )
    model = gauge.get_root(document, comm)
    assert model.yaxis[0].visible
    assert not model.xaxis[0].visible
    assert model.yaxis[0].ticker.ticks == [20, 60.0, 100]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert text_renderers[0].glyph.y == 20

    gauge.horizontal = True
    assert model.xaxis[0].visible
    assert not model.yaxis[0].visible
    assert model.x_range.start == 20
    assert model.x_range.end == 100
    assert model.xaxis[0].ticker.ticks == [20, 60.0, 100]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert text_renderers[0].glyph.x == 20

    gauge.horizontal = False
    assert model.yaxis[0].visible
    assert not model.xaxis[0].visible
    assert model.y_range.start == 20
    assert model.y_range.end == 100
    assert model.yaxis[0].ticker.ticks == [20, 60.0, 100]
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]
    assert text_renderers[0].glyph.y == 20


def test_linear_gauge_display_updates(document, comm):
    gauge = LinearGauge(label='Load', value=25)
    model = gauge.get_root(document, comm)
    bar_source = model.select_one({'name': 'bar_source'})
    needle = model.select_one({'name': 'needle_renderer'})
    text_renderers = [r for r in model.renderers if hasattr(r.glyph, 'text')]

    assert model.name == 'Load'
    assert model.xaxis[0].axis_label == 'Load'
    assert model.yaxis[0].axis_label == 'Load'

    gauge.label = 'Usage'
    assert model.name == 'Usage'
    assert model.xaxis[0].axis_label == 'Usage'
    assert model.yaxis[0].axis_label == 'Usage'

    gauge.default_color = 'green'
    assert bar_source.data['color'][0] == 'green'

    gauge.unfilled_color = 'gray'
    assert bar_source.data['color'][1] == 'gray'

    gauge.needle_color = 'red'
    assert needle.glyph.line_color == 'red'
    assert needle.glyph.fill_color == 'red'

    gauge.value_size = '20px'
    assert text_renderers[0].glyph.text_font_size == '20px'


def test_linear_gauge_show_boundaries_live_toggle(document, comm):
    gauge = LinearGauge(colors=['red', 'green'], value=65, show_boundaries=False)
    model = gauge.get_root(document, comm)
    bar_source = model.select_one({'name': 'bar_source'})

    assert model.yaxis[0].ticker.ticks == [0, 100]
    assert list(bar_source.data['y0']) == [0, 65]
    assert list(bar_source.data['y1']) == [65, 100]
    assert list(bar_source.data['color']) == ['green', gauge._unfilled_color]

    gauge.show_boundaries = True
    assert model.yaxis[0].ticker.ticks == [0, 50.0, 100]
    assert list(bar_source.data['y0']) == [0, 50.0, 65]
    assert list(bar_source.data['y1']) == [50.0, 65, 100]
    assert list(bar_source.data['color']) == ['red', 'green', gauge._unfilled_color]

    gauge.show_boundaries = False
    assert model.yaxis[0].ticker.ticks == [0, 100]
    assert list(bar_source.data['y0']) == [0, 65]
    assert list(bar_source.data['y1']) == [65, 100]
    assert list(bar_source.data['color']) == ['green', gauge._unfilled_color]


def test_trend_plot_y_updates_auto_values(document, comm):
    trend = Trend(data={'x': [0, 1], 'y': [1, 2], 'sales': [10, 15]})
    model = trend.get_root(document, comm)

    trend.plot_y = 'sales'

    assert model.value == 15
    assert model.value_change == 0.5


def test_trend_patch_updates_auto_values(document, comm):
    trend = Trend(data={'x': [0, 1, 2], 'y': [1., 2., 3.]})
    model = trend.get_root(document, comm)

    trend.patch({'y': [(2, 6.)]})

    assert model.value == 6.
    assert model.value_change == 2.


def test_trend_stream_updates_auto_values(document, comm):
    pd = pytest.importorskip('pandas')
    trend = Trend(data=pd.DataFrame({'x': [0, 1], 'y': [1., 2.]}))
    model = trend.get_root(document, comm)

    trend.stream(pd.DataFrame({'x': [2], 'y': [5.]}))

    assert model.value == 5.0
    assert model.value_change == 1.5


@pytest.mark.parametrize('ys, change', [
    ([4, 2], -0.5), ([2, 4], 1), ([-4, -2], 0.5), ([-2, -4], -1), ([-2, 2], 2), ([0, 2], 0)
])
def test_trend_auto_value_change_sign(document, comm, ys, change):
    trend = Trend(data={'x': [0, 1], 'y': ys})
    model = trend.get_root(document, comm)
    assert model.value_change == change
