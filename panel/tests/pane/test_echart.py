from decimal import Decimal

import pytest

from bokeh.core.serialization import Serializer
from bokeh.models import CustomJS

from panel.layout import Row
from panel.pane import ECharts, Markdown, panel

ECHART = {
    "xAxis": {
        "type": 'category',
        "data": ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    },
    "yAxis": {
        "type": 'value'
    },
    "series": [{
        "data": [820, 932, 901, 934, 1290, 1330, 1320],
        "type": 'line'
    }]
}

def test_echart(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    model = echart.get_root(document, comm)
    assert model.data.object == ECHART

def test_echart_event(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    echart.on_event('click', print)
    model = echart.get_root(document, comm)

    assert model.data.object == ECHART
    assert model.data._event_config == {'click': [None]}

def test_echart_event_query(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    echart.on_event('click', print, 'series.line')
    model = echart.get_root(document, comm)
    assert model.data.object == ECHART
    assert model.data._event_config == {'click': ['series.line']}

def test_dict_query_registration(document, comm):
    pane = ECharts(ECHART)
    query = {'seriesIndex': 0, 'dataIndex': 2}
    pane.on_event('click', print, query)
    model = pane.get_root(document, comm)
    assert model.data._event_config == {'click': [query]}
    pane.on_event('click', print, {'dataIndex': 2, 'seriesIndex': 0})
    pane.on_event('click', print, {'seriesName': 'Sales'})
    assert model.data._event_config == {'click': [query, {'seriesName': 'Sales'}]}


def test_reused_dict_query(document, comm):
    pane = ECharts(ECHART)
    query = {'seriesIndex': 0}
    pane.on_event('click', print, query)
    query['seriesIndex'] = 1
    pane.on_event('click', print, query)
    model = pane.get_root(document, comm)
    assert model.data._event_config['click'] == [{'seriesIndex': 0}, {'seriesIndex': 1}]


def test_echart_js_event(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    echart.js_on_event('click', 'console.log(cb_data)')
    model = echart.get_root(document, comm)
    assert model.data.object == ECHART
    assert 'click' in model.data._js_events
    assert len(model.data._js_events['click']) == 1
    assert model.data._js_events['click'][0]['callback'].code == 'console.log(cb_data)'

def test_echart_js_event_with_arg(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    md = Markdown()
    echart.js_on_event('click', 'console.log(cb_data)', md=md)
    root = Row(echart, md).get_root(document, comm)
    ref = root.ref['id']
    model = echart._models[ref][0]
    assert model.data.object == ECHART
    assert 'click' in model.data._js_events
    assert len(model.data._js_events['click']) == 1
    handler = model.data._js_events['click'][0]
    assert handler['callback'].code == 'console.log(cb_data)'
    assert handler['callback'].args == {'md': md._models[ref][0]}

def test_echart_js_event_after_adding_item(document, comm):
    layout = Row(Markdown('A'))
    root = layout.get_root(document, comm)
    ref = root.ref['id']

    echart = ECharts(ECHART, width=500, height=500)
    echart.js_on_event('click', 'console.log(cb_data)')
    layout.append(Row(echart))

    model = echart._models[ref][0]
    assert len(model.data._js_events['click']) == 1
    assert model.data._js_events['click'][0]['callback'].code == 'console.log(cb_data)'

def test_echart_js_event_with_arg_added_later(document, comm):
    echart = ECharts(ECHART, width=500, height=500)
    md = Markdown()
    echart.js_on_event('click', 'console.log(cb_data)', md=md)
    layout = Row(echart)
    root = layout.get_root(document, comm)
    ref = root.ref['id']
    model = echart._models[ref][0]
    assert model.data._js_events['click'][0]['callback'].args == {}

    layout.append(md)

    callback = model.data._js_events['click'][0]['callback']
    assert callback.args == {'md': md._models[ref][0]}
    layout.append(Markdown('Unrelated'))
    assert model.data._js_events['click'][0]['callback'] is callback
    layout.remove(md)
    assert model.data._js_events['click'][0]['callback'].args == {}


def test_register_js_callback_during_preprocessing(monkeypatch):
    """Resolving one pane's callback can register a handler on another pane."""
    pane = ECharts(ECHART)
    other = ECharts(ECHART)
    pane.js_on_event('click', 'console.log(cb_data)')
    resolve = pane._get_js_events

    def register_and_resolve(ref, existing):
        other.js_on_event('click', 'console.log(cb_data)')
        return resolve(ref, existing)

    monkeypatch.setattr(pane, '_get_js_events', register_and_resolve)
    assert pane.get_root().data._js_events['click']
    assert other.get_root().data._js_events['click']


def test_explicit_dimensions_replace_implicit_size():
    pane = ECharts(ECHART, sizing_mode='stretch_width')
    model = pane.get_root()
    assert model.min_height == 100
    pane.height = 60
    assert model.height == 60
    assert model.min_height is None
    pane.height = None
    assert model.min_height == 100
    pane.min_height = 30
    assert model.min_height == 30


def test_arrow_scalar_and_series():
    pa = pytest.importorskip('pyarrow')
    options = {'title': {'text': pa.scalar('Sales')}, 'series': [{'data': pa.array([4, None])}]}
    model = ECharts(options).get_root()
    assert model.data.object == {'title': {'text': 'Sales'}, 'series': [{'data': [4, None]}]}


def test_pandas_columns():
    pd = pytest.importorskip('pandas')
    source = {'amount': pd.Series([2, 4])}
    model = ECharts({'dataset': {'source': source}}).get_root()
    assert model.data.object['dataset']['source'] == {'amount': [2, 4]}


@pytest.mark.parametrize('as_dict', [False, True])
def test_integer_column_names(as_dict):
    pd = pytest.importorskip('pandas')
    frame = pd.DataFrame([[10, 20], [30, 40]])
    source = frame.to_dict(orient='list') if as_dict else frame
    model = ECharts({'dataset': {'source': source}}).get_root()
    assert model.data.object['dataset']['source'] == {'0': [10, 30], '1': [20, 40]}


def test_column_name_collision():
    """Stringifying column names must not silently overwrite a column."""
    with pytest.raises(ValueError, match='unique'):
        ECharts({'dataset': {'source': {1: [10], '1': [20]}}}).get_root()


@pytest.mark.parametrize('library', ['pandas', 'polars', 'pyarrow'])
def test_decimal_columns(library):
    lib = pytest.importorskip(library)
    columns = {'amount': [Decimal('1.25'), None]}
    source = lib.table(columns) if library == 'pyarrow' else lib.DataFrame(columns)
    model = ECharts({'dataset': {'source': source}}).get_root()
    Serializer().encode(model.data.object)
    assert model.data.object['dataset']['source'] == {'amount': [1.25, None]}


@pytest.mark.parametrize('library', ['numpy', 'pandas', 'polars'])
def test_nested_object_options(library):
    pytest.importorskip('pyecharts')
    from pyecharts.commons.utils import JsCode

    lib = pytest.importorskip(library)

    def series(formatter):
        values = [{'value': 2, 'label': {'formatter': formatter}}]
        if library == 'numpy':
            return lib.array(values, dtype=object)
        if library == 'pandas':
            return lib.Series(values, dtype=object)
        return lib.Series(values, dtype=lib.Object)

    js = JsCode('p => p.value')
    model = ECharts({'series': [{'data': series(js)}]}).get_root()
    assert model.data.object['series'][0]['data'][0]['label']['formatter'] == js.js_code
    with pytest.raises(TypeError, match='Python functions'):
        ECharts({'series': [{'data': series(lambda p: p.value)}]}).get_root()


def test_serialize_maps():
    import numpy as np

    points = np.array([[[0, 0], [1, 0], [1, 1], [0, 0]]])
    polygon = {'type': 'Polygon', 'coordinates': points}
    pane = ECharts(maps={'island': polygon})
    assert pane.get_root().data.maps['island']['coordinates'] == points.tolist()
    assert polygon['coordinates'] is points
    with pytest.raises(TypeError, match='Python functions'):
        ECharts(maps={'island': dict(polygon, coordinates=lambda: points)}).get_root()


def test_datetime_dataset():
    import numpy as np

    dates = np.array(['2026-04-02', 'NaT'], dtype='datetime64[ns]')
    pane = ECharts({'dataset': {'source': {'when': dates}}})
    values = pane.get_root().data.object['dataset']['source']['when']
    assert values[0].isoformat() == '2026-04-02T00:00:00'
    assert values[1] is None


def test_pyecharts_dimensions_and_update(document):
    pytest.importorskip('pyecharts')
    from pyecharts.charts import Bar
    from pyecharts.options import InitOpts

    chart = Bar(InitOpts(width='650px', height='380px')).add_xaxis(['A']).add_yaxis('amt', [21])
    assert ECharts.applies(chart) == 0.8
    assert isinstance(panel(chart), ECharts)
    pane = ECharts(chart, height=222)
    model = pane.get_root(document)
    assert (model.width, model.height) == (650, 222)
    pane.object = dict(ECHART, responsive=True)
    assert model.sizing_mode == 'stretch_both'
    assert model.data.object == pane.object


def test_pyecharts_composite(composite_chart):
    assert ECharts.applies(composite_chart) == 0.8
    model = ECharts(composite_chart).get_root()
    option = model.data.object
    assert option.get('baseOption', option)['series'][0]['type'] == 'bar'
    assert f'{model.width}px' == composite_chart.width
    assert f'{model.height}px' == composite_chart.height


def test_pyecharts_containers_are_not_charts():
    pytest.importorskip('pyecharts')
    from pyecharts.charts import Page, Tab

    assert ECharts.applies(Page()) is None
    assert ECharts.applies(Tab()) is None


def test_options_and_validation():
    assert ECharts.applies({}) == 0
    assert ECharts.applies(1) is None
    pane = ECharts(ECHART, options={'replaceMerge': ['series']})
    assert pane.get_root().data.options == {'replaceMerge': ['series']}
    for key in ('renderer', 'theme'):
        with pytest.raises(ValueError):
            setattr(pane, key, 'bad')
    with pytest.raises(TypeError, match='Python functions'):
        ECharts({'tooltip': {'formatter': lambda x: x}}).get_root()


def test_callbacks_registered_after_render(document, comm):
    pane = ECharts(ECHART)
    model = pane.get_root(document, comm)
    pane.on_event('click', print, query='series.bar')
    pane.on_event('click', print)
    assert model.data._event_config == {'click': ['series.bar', None]}
    callback = CustomJS(code='console.log(cb_obj)')
    pane.js_on_event('click', callback)
    assert model.data._js_events['click'][0]['callback'] is callback


@pytest.mark.parametrize('library', ['numpy', 'pandas', 'polars', 'pyarrow'])
def test_dataset(library):
    lib = pytest.importorskip(library)
    columns = {'label': ['x', 'y'], 'amount': [4, None]}
    if library == 'numpy':
        expected = [['x', 4], ['y', None]]
        source = lib.array(expected, dtype=object)
    else:
        expected = columns
        if library == 'pandas':
            source = lib.DataFrame(columns, dtype=object)
        else:
            source = lib.table(columns) if library == 'pyarrow' else lib.DataFrame(columns)
    options = {'dataset': [{'source': source, 'id': 'first'}, {'transform': {'type': 'filter'}}]}
    model = ECharts(options).get_root()
    assert model.data.object['dataset'] == [{'source': expected, 'id': 'first'}, {'transform': {'type': 'filter'}}]
    assert options['dataset'][0]['source'] is source


@pytest.mark.parametrize('option', [
    {'globe': {}}, {'series': {'type': 'graphGL'}}, {'baseOption': {'grid3D': {}}},
    {'options': [{'series': [{'type': 'bar3D'}]}]}, {'media': [{'option': {'geo3D': {}}}]},
    {'series': {'coordinateSystem': 'cartesian3D'}},
])
def test_gl_detection(option):
    pane = ECharts(option)
    model = pane.get_root()
    assert model.data._gl
    pane.object = {'title': {'text': 'Updated'}}
    assert model.data._gl
    pane.param.update(options={'notMerge': True}, object=ECHART)
    assert not model.data._gl
