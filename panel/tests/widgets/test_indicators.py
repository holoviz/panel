import pytest

from panel.config import config
from panel.widgets.indicators import (
    Dial, Gauge, LinearGauge, Number, Tqdm, Trend,
)


def test_number_none(document, comm):
    number = Number(value=None, label='Value')

    model = number.get_root(document, comm)

    assert model.text.endswith("&lt;div style=&quot;font-size: 54pt; color: currentcolor&quot;&gt;-&lt;/div&gt;")

    number.nan_format = 'nan'

    assert model.text.endswith("&lt;div style=&quot;font-size: 54pt; color: currentcolor&quot;&gt;nan&lt;/div&gt;")


def test_number_thresholds(document, comm):
    number = Number(value=0, colors=[(0.33, 'green'), (0.66, 'yellow'), (1, 'red')])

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


def test_gauge_process_param_change():
    gauge = Gauge(label="G", value=50, bounds=(0, 100))
    msg = gauge._process_param_change({
        'value': 50, 'bounds': (0, 100), 'tooltip_format': '{b} : {c}%',
        'show_ticks': True, 'show_labels': True, 'title_size': 18,
        'format': '{value}%', 'start_angle': 225, 'end_angle': -45,
        'num_splits': 10, 'annulus_width': 10,
    })
    assert 'data' in msg
    assert msg['data']['series'][0]['type'] == 'gauge'
    assert msg['data']['series'][0]['data'][0]['value'] == 50
    assert msg['data']['series'][0]['min'] == 0
    assert msg['data']['series'][0]['max'] == 100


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
    assert msg['data']['series'][0]['axisLine']['lineStyle']['color'] == [
        (0.5, 'green'), (1, 'red')
    ]


def test_gauge_warns_without_extension(caplog):
    import logging

    from panel.config import panel_extension
    original = list(panel_extension._loaded_extensions)
    try:
        panel_extension._loaded_extensions.clear()
        with caplog.at_level(logging.WARNING):
            Gauge(label="G", value=50, bounds=(0, 100))
        assert "Gauge requires the ECharts library" in caplog.text
    finally:
        panel_extension._loaded_extensions.extend(original)


def test_tqdm_color():
    tqdm = Tqdm()
    tqdm.text_pane.styles={'color': 'green'}
    for _ in tqdm(range(2)):
        pass
    assert tqdm.text_pane.styles["color"]=="green"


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


def test_gauge_background_is_transparent():
    assert Gauge(value=25)._process_param_change({})['data']['backgroundColor'] == 'transparent'


def test_trend_stream_updates_auto_values(document, comm):
    pd = pytest.importorskip('pandas')
    trend = Trend(data=pd.DataFrame({'x': [0, 1], 'y': [1., 2.]}))
    model = trend.get_root(document, comm)

    trend.stream(pd.DataFrame({'x': [2], 'y': [5.]}))

    assert model.value == 5.0
    assert model.value_change == 1.5


@pytest.mark.parametrize("bounds", [(0, 100), (100, 200), (-100, -20)])
@pytest.mark.parametrize("horizontal", [False, True])
def test_linear_gauge_bar_respects_bounds(document, comm, bounds, horizontal):
    value = sum(bounds) / 2
    gauge = LinearGauge(
        value=value, bounds=bounds, horizontal=horizontal
    )
    model = gauge.get_root(document, comm)
    source = model.select_one({"name": "bar_source"})

    assert source.data["y0"][0] == bounds[0]
    assert source.data["y1"][0] == value
    assert source.data["y1"][-1] == bounds[1]


@pytest.mark.parametrize("horizontal", [False, True])
def test_linear_gauge_boundary_ticks_respect_bounds(document, comm, horizontal):
    gauge = LinearGauge(
        value=50,
        bounds=(20, 100),
        colors=[(0.5, "green"), (1, "red")],
        show_boundaries=True,
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)
    axis = model.xaxis[0] if horizontal else model.yaxis[0]

    assert axis.ticker.ticks == pytest.approx([20, 60, 100])


def test_linear_gauge_colors_respect_bounds(document, comm):
    gauge = LinearGauge(
        value=150,
        bounds=(100, 200),
        colors=["green", "gold", "red"],
    )
    model = gauge.get_root(document, comm)
    source = model.select_one({"name": "bar_source"})

    assert source.data["color"][0] == "gold"
    assert source.data["y1"][-1] == 200


@pytest.mark.parametrize("horizontal", [False, True])
def test_linear_gauge_label_respects_bounds(document, comm, horizontal):
    from bokeh.models import Text

    gauge = LinearGauge(
        value=150, bounds=(100, 200), horizontal=horizontal
    )
    model = gauge.get_root(document, comm)
    glyph = next(
        renderer.glyph
        for renderer in model.renderers
        if isinstance(renderer.glyph, Text)
    )

    assert (glyph.x if horizontal else glyph.y) == 100


@pytest.mark.parametrize("horizontal", [False, True])
def test_linear_gauge_boundary_ticks_update(document, comm, horizontal):
    gauge = LinearGauge(
        value=50,
        colors=[(0.5, "green"), (1, "red")],
        show_boundaries=True,
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)

    gauge.bounds = (20, 100)

    axis = model.xaxis[0] if horizontal else model.yaxis[0]
    assert axis.ticker.ticks == pytest.approx([20, 60, 100])


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize(
    "value, color",
    [(28, "green"), (36, "green"), (50, "red"), (70, "red")],
)
def test_linear_gauge_uneven_thresholds(
    document, comm, horizontal, value, color
):
    gauge = LinearGauge(
        bounds=(20, 100),
        value=value,
        colors=[(0.2, "green"), (1, "red")],
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)
    source = model.select_one({"name": "bar_source"})

    assert source.data["color"][0] == color
    assert source.data["y0"][0] == 20
    assert source.data["y1"][0] == value
    assert source.data["y1"][-1] == 100


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize(
    "bounds, new_value",
    [((-100, -20), -60), ((100, 200), 150)],
)
def test_linear_gauge_bounds_change_outside_value(
    document, comm, horizontal, bounds, new_value
):
    gauge = LinearGauge(
        value=25,
        colors=["green", "gold", "red"],
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)

    gauge.bounds = bounds

    source = model.select_one({"name": "bar_source"})
    assert source.data["y0"][0] == bounds[0]
    assert source.data["y1"][-1] == bounds[1]

    for start, end in zip(source.data["y0"], source.data["y1"]):
        assert bounds[0] <= start <= end <= bounds[1]

    gauge.value = new_value

    source = model.select_one({"name": "bar_source"})
    assert source.data["y1"][0] == new_value
    assert source.data["color"][0] == "gold"


@pytest.mark.parametrize("horizontal", [False, True])
def test_linear_gauge_exact_boundary_tick(
    document, comm, horizontal
):
    gauge = LinearGauge(
        value=0.05,
        bounds=(-0.2, 0.1),
        colors=[(0.5, "green"), (1, "red")],
        show_boundaries=True,
        horizontal=horizontal,
    )
    model = gauge.get_root(document, comm)
    axis = model.xaxis[0] if horizontal else model.yaxis[0]

    assert axis.ticker.ticks[0] == -0.2
    assert axis.ticker.ticks[-1] == 0.1


def test_linear_gauge_axis_visibility_on_orientation_change(document, comm):
    gauge = LinearGauge(horizontal=False)
    model = gauge.get_root(document, comm)

    assert model.yaxis[0].visible
    assert not model.xaxis[0].visible

    gauge.horizontal = True

    assert model.xaxis[0].visible
    assert not model.yaxis[0].visible

    gauge.horizontal = False

    assert model.yaxis[0].visible
    assert not model.xaxis[0].visible
