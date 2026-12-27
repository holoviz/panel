import pytest

pytest.importorskip('playwright')
from bokeh.models import CustomJS
from bokeh.resources import INLINE
from playwright.sync_api import expect

import panel as pn

from panel.pane import ECharts
from panel.tests.ui.webgl import browser as browser
from panel.tests.util import serve_component, wait_until
from panel.widgets.indicators import Gauge

pytestmark = pytest.mark.ui

data = [
    {"value": 12, "percent": 0.8},
    {"value": 23, "percent": 0.52},
    {"value": 33, "percent": 0.87},
    {"value": 3, "percent": 0.05},
    {"value": 33, "percent": 0.43},
]

def test_pyecharts_with_jscode(page):
    pytest.importorskip('pyecharts')
    from pyecharts import options as opts
    from pyecharts.charts import Bar
    from pyecharts.commons.utils import JsCode
    from pyecharts.globals import ThemeType

    c = (
        Bar(init_opts=opts.InitOpts(theme=ThemeType.LIGHT))
        .add_xaxis([1, 2, 3, 4, 5])
        .add_yaxis("product1", data, stack="stack1", category_gap="50%")
        .set_series_opts(
            label_opts=opts.LabelOpts(
                position="right",
                formatter=JsCode(
                    "function(x){return Number(x.data.percent * 100).toFixed() + '%';}"
                ),
            )
        )
    )

    pane = ECharts(c, renderer='svg')

    serve_component(page, pane)

    for v in data:
        expect(page.locator(f'text:has-text("{int(v["percent"]*100)}%")')).to_have_count(1)


def test_jscode_gradient(page):
    pytest.importorskip('pyecharts')
    from pyecharts.commons.utils import JsCode

    gradient = JsCode(
        "new echarts.graphic.LinearGradient(0, 0, 0, 1, [{offset: 0, color: '#83bff6'}, {offset: 1, color: '#188df0'}])"
    )
    chart = {'animation': False, 'series': [{'type': 'pie', 'data': [1], 'itemStyle': {'color': gradient}}]}
    serve_component(page, ECharts(chart, renderer='svg', width=300, height=300))
    expect(page.locator('svg linearGradient stop')).to_have_count(2)
    expect(page.locator('svg path[fill^="url("]')).to_be_visible()
    assert page.evaluate('typeof window.echarts') == 'undefined'


def test_pyecharts_composite(page, composite_chart):
    serve_component(page, ECharts(composite_chart, renderer='svg'))
    expect(page.locator('svg text', has_text='April')).to_be_visible()


@pytest.fixture(autouse=True)
def check_page_errors(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(error))
    yield
    assert not errors, [error.stack for error in errors]


BAR = {
    'animation': False,
    'xAxis': {'type': 'category', 'data': ['April']}, 'yAxis': {},
    'series': [{'type': 'bar', 'data': [82]}],
}
GEOJSON = {
    'type': 'FeatureCollection',
    'features': [{
        'type': 'Feature', 'properties': {'name': 'Island'},
        'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]},
    }],
}


@pytest.mark.parametrize(('component', 'params', 'width'), [
    (ECharts, {'object': BAR}, 100), (ECharts, {'object': BAR, 'width': 400}, 400),
    (ECharts, {'object': BAR, 'sizing_mode': 'stretch_width'}, None),
    (Gauge, {'width': None, 'height': None}, 100), (Gauge, {'sizing_mode': 'stretch_width', 'height': None}, None),
])
def test_implicit_size(page, component, params, width):
    """An unspecified dimension gets the same 100px fallback as Panel's HTMLBox."""
    serve_component(page, component(**params))
    canvas = page.locator('canvas')
    expect(canvas).to_be_visible()
    box = canvas.bounding_box()
    assert box['height'] == 100
    if width is None:
        assert box['width'] > page.viewport_size['width'] / 2
    else:
        assert box['width'] == width


@pytest.mark.parametrize('template', [
    pn.template.FastListTemplate, pn.template.BootstrapTemplate, pn.template.MaterialTemplate, pn.template.VanillaTemplate,
])
def test_dark_template(page, template):
    pane = ECharts(BAR, width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    gauge = Gauge(custom_opts={'animation': False})
    reference = ECharts(gauge._process_param_change({})['_spec'], theme='dark', width=300, height=300)
    gauges = pn.Row(gauge, reference, css_classes=['gauges'])
    serve_component(page, template(main=[pane, gauges], theme='dark'))
    page.wait_for_function('window.chart')
    assert page.evaluate('window.chart.getOption().darkMode') is True
    canvases = page.locator('.gauges canvas')
    expect(canvases).to_have_count(2)
    assert canvases.evaluate_all('nodes => nodes[0].toDataURL() === nodes[1].toDataURL()')


def test_datetime_axis_and_jscode_comment(page):
    import numpy as np
    pytest.importorskip('pyecharts')
    from pyecharts.commons.utils import JsCode

    dates = np.array(['2026-04-02', '2026-04-03'], dtype='datetime64[ns]')
    pane = ECharts({
        'animation': False,
        'dataset': {'source': {'when': dates, 'amount': [3, 5]}},
        'xAxis': {'type': 'time'}, 'yAxis': {},
        'series': [{'type': 'line', 'label': {'show': True, 'formatter': JsCode(
            'p => new Date(p.value[0]).toISOString().slice(0, 10) // UTC date'
        )}}],
    }, renderer='svg', width=400, height=300)
    serve_component(page, pane)
    expect(page.locator('svg text', has_text='2026-04-02')).to_be_visible()
    expect(page.locator('svg text', has_text='2026-04-03')).to_be_visible()


@pytest.mark.parametrize('empty', [{}, None])
def test_clear_restore_and_remount(page, empty):
    pane = ECharts(BAR, renderer='svg', width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    update = pn.widgets.Button(label='Next')
    layout = pn.Column(update, pane)
    steps = iter([
        lambda: pane.param.update(object=empty), lambda: pane.param.update(object=BAR),
        lambda: layout.remove(pane), lambda: layout.append(pane),
    ])
    update.on_click(lambda event: next(steps)())
    serve_component(page, layout)
    bar = page.locator('svg path[fill="#5470c6"]')
    button = page.get_by_role('button', name='Next')
    expect(bar).to_be_visible()
    button.click()
    expect(bar).to_have_count(0)
    button.click()
    expect(bar).to_be_visible()
    button.click()
    page.wait_for_function('window.chart.isDisposed()')
    button.click()
    expect(bar).to_be_visible()


def test_click_handlers(page):
    pane = ECharts(BAR, width=400, height=300)
    target = pn.widgets.TextInput()
    clicks = []
    pane.on_event('click', clicks.append)
    pane.on_event('click', clicks.append, 'series.bar')
    pane.on_event('click', clicks.append, 'series.line')
    pane.js_on_event('click', CustomJS(code='target.value = cb_data.name'), 'series.bar', target=target)
    serve_component(page, pn.Column(pane, target))
    page.locator('canvas').click(position={'x': 200, 'y': 150})
    wait_until(lambda: target.value == 'April' and len(clicks) >= 2, page)
    assert [event.query for event in clicks] == [None, 'series.bar']
    for event in clicks:
        assert event.type == 'click'
        assert event.data['value'] == 82
        assert event.data['event']['clientX'] >= 200
        assert event.data['event']['button'] == 0
        assert event.data['event']['detail'] == 1


def test_dict_query_click_handlers(page):
    pane = ECharts(BAR, width=400, height=300)
    clicks = []
    query = {'seriesIndex': 0}
    pane.on_event('click', clicks.append, {'seriesIndex': 1})
    pane.on_event('click', clicks.append, query)
    pane.on_event('click', clicks.append, dict(query))
    pane.js_on_event('click', 'window.clicked = cb_data.name', query)
    query['seriesIndex'] = 1
    serve_component(page, pane)
    page.locator('canvas').click(position={'x': 200, 'y': 150})
    page.wait_for_function('window.clicked === "April"')
    wait_until(lambda: len(clicks) >= 2, page)
    assert [event.query for event in clicks] == [{'seriesIndex': 0}, {'seriesIndex': 0}]


def test_js_callback_target(page):
    target = ECharts(BAR, width=400, height=300)
    button = pn.widgets.Button(label='Update')
    button.js_on_click(args={'target': target}, code="""
      target.options = {notMerge: true}
      target.renderer = 'svg'
      target.theme = 'v6'
      target.data.object = {...target.data.object, title: {text: 'Updated'}}
    """)
    serve_component(page, pn.Column(button, target))
    expect(page.locator('canvas')).to_be_visible()
    page.get_by_role('button', name='Update').click()
    expect(page.locator('svg text', has_text='Updated')).to_be_visible()
    expect(page.locator('svg path[fill="#5070dd"]')).to_be_visible()
    wait_until(lambda: target.options == {'notMerge': True}, page)


def test_attach_callbacks_after_render(page):
    pane = ECharts(BAR, width=400, height=300)
    target = pn.widgets.TextInput()
    attach = pn.widgets.Button(label='Attach')
    layout = pn.Column(pane, attach)
    clicks = []

    def attach_callbacks(event):
        pane.on_event('click', clicks.append)
        pane.js_on_event('click', 'target.value = cb_data.name', target=target)
        layout.append(target)

    attach.on_click(attach_callbacks)
    serve_component(page, layout)
    canvas = page.locator('canvas')
    expect(canvas).to_be_visible()
    page.get_by_role('button', name='Attach').click()
    expect(page.get_by_role('textbox')).to_be_visible()
    canvas.click(position={'x': 200, 'y': 150})
    expect(page.get_by_role('textbox')).to_have_value('April')
    wait_until(lambda: len(clicks) == 1, page)
    assert clicks[0].data['value'] == 82


def test_render_twice_on_same_view(page):
    """Re-enter the component directly, without Panel resetting listeners first."""
    serve_component(page, ECharts(BAR, width=400, height=300))
    expect(page.locator('canvas')).to_be_visible()
    counts = page.evaluate('''async () => {
        const view = Object.values(Bokeh.index).find(v => v.model.class_name === 'ECharts')
        const module = await view.model.render_module
        await module.default.render(view)
        return [view.model._esm_watchers.get('object').length,
                view.model._esm_watchers.get('_js_events').length,
                view._lifecycle_handlers.get('remove').length]
    }''')
    assert counts == [1, 1, 1]
    expect(page.locator('canvas')).to_be_visible()


def test_replace_merge_and_theme_switch(page):
    pane = ECharts(dict(BAR, series=BAR['series'] * 2), renderer='svg', options={'replaceMerge': ['series']}, width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    update = pn.widgets.Button(label='Update')
    update.on_click(lambda event: pane.param.update(object=BAR))
    theme = pn.widgets.Button(label='Theme')
    theme.on_click(lambda event: pane.param.update(theme='v6'))
    canvas = pn.widgets.Button(label='Canvas')
    canvas.on_click(lambda event: pane.param.update(renderer='canvas'))
    serve_component(page, pn.Column(pane, update, theme, canvas))
    expect(page.locator('svg path[fill="#5470c6"]')).to_be_visible()
    page.wait_for_function('window.chart?.getOption().series.length === 2')
    page.get_by_role('button', name='Update').click()
    page.wait_for_function('window.chart.getOption().series.filter(Boolean).length === 1')
    page.evaluate('window.old = window.chart')
    page.get_by_role('button', name='Theme').click()
    expect(page.locator('svg path[fill="#5070dd"]')).to_be_visible()
    assert page.evaluate('window.old.isDisposed()')
    page.get_by_role('button', name='Canvas').click()
    expect(page.locator('canvas')).to_be_visible()
    expect(page.locator('[_echarts_instance_] svg')).to_have_count(0)


def test_hidden_tab_and_multiple_views(page):
    pane = ECharts(BAR, renderer='svg', width=400, height=300)
    tabs = pn.Tabs(('Blank', pn.Spacer(height=300)), ('Chart', pane))
    clicks = []
    pane.on_event('click', clicks.append)
    remove = pn.widgets.Button(label='Remove')
    update = pn.widgets.Button(label='Update')
    layout = pn.Column(pane, tabs, remove, update)
    remove.on_click(lambda event: layout.remove(pane))
    update.on_click(lambda event: pane.param.update(object=dict(BAR, xAxis={'type': 'category', 'data': ['May']})))
    serve_component(page, layout)
    bars = page.locator('svg path[fill="#5470c6"]:visible')
    expect(bars).to_have_count(1)
    page.get_by_text('Chart', exact=True).click()
    expect(bars).to_have_count(2)
    assert bars.nth(1).bounding_box()['height'] > 80
    page.get_by_role('button', name='Remove').click()
    expect(bars).to_have_count(1)
    page.get_by_role('button', name='Update').click()
    expect(page.locator('svg text', has_text='May')).to_be_visible()
    bars.click()
    wait_until(lambda: len(clicks) == 1, page)
    assert clicks[0].data['name'] == 'May'


@pytest.mark.parametrize('pyecharts', [False, True])
def test_geojson(page, pyecharts):
    """Register a GeoJSON map before the geo component mounts (#8506, #3742)."""
    if pyecharts:
        pytest.importorskip('pyecharts')
        from pyecharts.charts import Geo
        from pyecharts.options import LabelOpts

        chart = Geo().add_schema(maptype='islands', label_opts=LabelOpts(is_show=True))
    else:
        chart = {'geo': {'map': 'islands', 'label': {'show': True}}}
    pane = ECharts(chart, maps={'islands': GEOJSON}, renderer='svg', width=400, height=300)
    serve_component(page, pane)
    expect(page.locator('svg text', has_text='Island')).to_be_visible()


def test_map_updates(page):
    """Keep parsed geometry on data updates but refresh it when the map changes."""
    import numpy as np

    option = {'geo': {'map': 'islands', 'label': {'show': True}}}
    pane = ECharts(option, maps={'islands': GEOJSON}, renderer='svg', width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    update = pn.widgets.Button(label='Update')
    update.on_click(lambda event: pane.param.update(object=dict(option, title={'text': 'Updated'})))
    replace = pn.widgets.Button(label='Replace')
    island = GEOJSON['features'][0]
    geometry = dict(island['geometry'], coordinates=np.array(island['geometry']['coordinates'], dtype=float))
    feature = dict(island, properties={'name': 'Atoll'}, geometry=geometry)
    replace.on_click(lambda event: pane.param.update(maps={'islands': dict(GEOJSON, features=[feature])}))
    serve_component(page, pn.Column(pane, update, replace))
    expect(page.locator('svg text', has_text='Island')).to_be_visible()
    region = "window.chart.getModel().getComponent('geo').coordinateSystem.getRegion('Island')"
    page.evaluate(f'window.island = {region}')
    page.get_by_role('button', name='Update').click()
    expect(page.locator('svg text', has_text='Updated')).to_be_visible()
    assert page.evaluate(f'window.island && window.island === {region}')
    page.get_by_role('button', name='Replace').click()
    expect(page.locator('svg text', has_text='Atoll')).to_be_visible()


@pytest.mark.parametrize('library', ['numpy', 'pandas', 'polars', 'pyarrow'])
def test_dataset_labels(page, library):
    lib = pytest.importorskip(library)
    table = {'month': ['April', 'May'], 'amount': [80, 90]}
    if library == 'numpy':
        source = lib.array([['month', 'amount'], ['April', 80], ['May', 90]], dtype=object)
    elif library in ('pandas', 'polars'):
        source = lib.DataFrame(table)
    else:
        source = lib.table(table)
    pane = ECharts({
        'dataset': {'source': source}, 'animation': False,
        'xAxis': {'type': 'category'}, 'yAxis': {},
        'series': [{'type': 'bar', 'label': {'show': True, 'formatter': '{b}: {@amount}'}}],
    }, renderer='svg', width=400, height=300)
    serve_component(page, pane)
    expect(page.locator('svg text', has_text='May: 90')).to_be_visible()


def test_pandas_integer_columns(page):
    pd = pytest.importorskip('pandas')
    pane = ECharts({
        'dataset': {'source': pd.DataFrame([[10, 20], [30, 40]])}, 'animation': False,
        'xAxis': {'type': 'category'}, 'yAxis': {},
        'series': [{'type': 'bar', 'label': {'show': True, 'formatter': '{b}: {@[1]}'}}],
    }, renderer='svg', width=400, height=300)
    serve_component(page, pane)
    expect(page.locator('svg text', has_text='30: 40')).to_be_visible()


@pytest.mark.parametrize('theme', ['default', 'light', 'dark'])
def test_dark_session(page, theme):
    pane = ECharts(BAR, width=400, height=300, theme=theme)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    with pn.config.set(theme='dark'):
        serve_component(page, pane)
    page.wait_for_function('window.chart')
    assert page.evaluate('window.chart.getOption().darkMode === true') == (theme != 'light')


def test_material_theme_toggle(page, panel_ui):
    pane = ECharts(BAR, width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    gauge = Gauge(value=50)
    with pn.config.set(design=panel_ui.MaterialUIDesign):
        serve_component(page, panel_ui.Column(panel_ui.ThemeToggle(variant='icon'), pane, gauge))
    expect(page.locator('[_echarts_instance_]')).to_have_count(2)
    page.wait_for_function('window.chart')
    assert not page.evaluate('window.chart.getOption().darkMode === true')
    instance = page.locator('.gauge').get_attribute('_echarts_instance_')
    page.get_by_role('button', name='Toggle theme').click()
    page.wait_for_function('window.chart?.getOption()?.darkMode === true', timeout=5000)
    expect(page.locator('.gauge')).not_to_have_attribute('_echarts_instance_', instance)


def test_second_shadow_theme_style(page):
    """The global MUI style can follow the component style in the same shadow root."""
    pane = ECharts(BAR, width=400, height=300)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    mount = pn.widgets.Button(label='Mount')
    layout = pn.Column(mount, css_classes=['chart-parent'])
    mount.on_click(lambda event: layout.append(pane))
    serve_component(page, layout)
    parent = page.locator('.chart-parent')
    parent.evaluate('''el => {
        for (const id of ['styles-panel-mui', 'global-styles-panel-mui']) {
            el.shadowRoot.append(Object.assign(document.createElement('style'), {id}))
        }
    }''')
    page.get_by_role('button', name='Mount').click()
    page.wait_for_function('window.chart')
    assert not page.evaluate('window.chart.getOption().darkMode === true')
    parent.evaluate('''el => {
        el.shadowRoot.getElementById('global-styles-panel-mui').textContent = '* { --code-color-scheme: dark; }'
    }''')
    page.wait_for_function('window.chart?.getOption()?.darkMode === true', timeout=5000)


@pytest.mark.parametrize('component', [ECharts, Gauge])
def test_resize_and_update_while_hidden(page, component):
    if component is ECharts:
        pane = ECharts(BAR, width=400, height=300)
        pane.js_on_event('rendered', 'window.chart = cb_obj')
        patch = {'object': {'title': {'text': 'Updated'}}}
    else:
        pane = Gauge(width=400, height=300, custom_opts={'animation': False})
        patch = {'value': 70}
    toggle = pn.widgets.Button(label='Toggle')
    toggle.on_click(lambda event: pane.param.update(visible=not pane.visible))
    update = pn.widgets.Button(label='Update')
    update.on_click(lambda event: pane.param.update(width=650, **patch))
    serve_component(page, pn.Column(toggle, update, pane))
    canvas = page.locator('canvas')
    expect(canvas).to_have_css('width', '400px')
    button = page.get_by_role('button', name='Toggle')
    button.click()
    expect(canvas).to_be_hidden()
    page.get_by_role('button', name='Update').click()
    button.click()
    expect(canvas).to_be_visible()
    expect(canvas).to_have_css('width', '650px')
    if component is ECharts:
        assert page.evaluate('window.chart.getWidth() === window.chart.getDom().clientWidth')
        assert page.evaluate('window.chart.getOption().title[0].text') == 'Updated'


def test_gauge_restore_fixed_size(page):
    gauge = Gauge(sizing_mode='stretch_width')
    fixed = pn.widgets.Button(label='Fixed')
    fixed.on_click(lambda event: gauge.param.update(sizing_mode='fixed'))
    serve_component(page, pn.Column(fixed, gauge, sizing_mode='stretch_width'))
    canvas = page.locator('canvas')
    expect(canvas).to_be_visible()
    assert canvas.bounding_box()['width'] > 300
    page.get_by_role('button', name='Fixed').click()
    expect(canvas).to_have_css('width', '300px')


def test_responsive_resize(page):
    pane = ECharts(BAR, height=300, sizing_mode='stretch_width')
    serve_component(page, pane)
    canvas = page.locator('canvas')
    expect(canvas).to_be_visible()
    initial = canvas.bounding_box()['width']
    page.set_viewport_size({'width': 600, 'height': 500})
    wait_until(lambda: 0 < canvas.bounding_box()['width'] < initial, page)
    assert canvas.bounding_box()['height'] == 300


def test_finished_event(page):
    pane = ECharts(BAR, width=400, height=300)
    events = []
    pane.on_event('finished', events.append)
    serve_component(page, pane)
    wait_until(lambda: bool(events), page)
    assert events[0].type == 'finished'
    assert events[0].data == {}
    assert events[0].query is None


def test_non_mouse_event(page):
    pane = ECharts(dict(BAR, legend={}, series=[dict(BAR['series'][0], name='Sales')]), width=400, height=300, renderer='svg')
    changes = []
    pane.on_event('legendselectchanged', changes.append)
    serve_component(page, pane)
    page.locator('svg text', has_text='Sales').click()
    wait_until(lambda: len(changes) == 1, page)
    assert changes[0].data['selected'] == {'Sales': False}


SURFACE = {
    'animation': False,
    'grid3D': {'viewControl': {'beta': 0, 'damping': 0}},
    'xAxis3D': {}, 'yAxis3D': {}, 'zAxis3D': {},
    'series': [{'type': 'surface', 'shading': 'color', 'data': [[0, 0, 0], [1, 0, 1], [0, 1, 1], [1, 1, 0]]}],
}
GL_CONTEXT = 'Object.values(window.chart.getZr().__egl._layers)[0].renderer.gl'


def surface():
    pane = ECharts(SURFACE, width=500, height=400)
    pane.js_on_event('rendered', 'window.chart = cb_obj')
    return pane


def test_drag_rotates_surface(page):
    """A drag must keep rotating after zrender captures the mouse (Panel #8048)."""
    pane = surface()
    remove = pn.widgets.Button(label='Remove')
    layout = pn.Column(remove, pane)
    remove.on_click(lambda event: layout.remove(pane))
    serve_component(page, layout)
    page.wait_for_function('window.chart?.getOption()?.grid3D', timeout=10000)
    page.evaluate(f'window.gl = {GL_CONTEXT}')
    box = page.locator('[_echarts_instance_]').bounding_box()
    x, y = box['x'] + 100, box['y'] + 90
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 10, y)
    angle = 'window.chart.getOption().grid3D[0].viewControl.beta'
    page.wait_for_function(f'{angle} !== 0')
    first = page.evaluate(angle)
    page.mouse.move(x + 100, y, steps=6)
    page.mouse.up()
    page.wait_for_function(f'Math.abs({angle}) > {abs(first) + 1}', timeout=3000)
    page.get_by_role('button', name='Remove').click()
    page.wait_for_function('window.chart.isDisposed() && window.gl.isContextLost()', timeout=3000)


def test_gl_partial_updates(page):
    """Merging title and data patches must keep the surface and its WebGL context."""
    pane = surface()
    update = pn.widgets.Button(label='Update')
    points = [[0, 0, 2], [1, 0, 1], [0, 1, 1], [1, 1, 0]]
    patches = iter([{'title': {'text': 'Merged'}}, {'series': [{'data': points}]}, {}])
    update.on_click(lambda event: pane.param.update(object=next(patches)))
    serve_component(page, pn.Column(update, pane))
    page.wait_for_function('window.chart?.getZr()?.__egl', timeout=10000)
    page.evaluate(f'window.gl = {GL_CONTEXT}')
    button = page.get_by_role('button', name='Update')
    button.click()
    page.wait_for_function('window.chart.getOption()?.title?.[0].text === "Merged"')
    assert page.evaluate('window.chart.getOption().series[0]?.type') == 'surface'
    button.click()
    page.wait_for_function('window.chart.getOption().series[0].data[0][2] === 2')
    assert page.evaluate('window.chart.getOption().grid3D.length') == 1
    assert page.evaluate(f'window.gl === {GL_CONTEXT} && !window.gl.isContextLost()')
    button.click()
    page.wait_for_function('window.gl.isContextLost()')


def test_gl_lazy_update(page):
    pane = surface()
    flat = {'title': {'text': '2D'}}
    pane.object = flat
    button = pn.widgets.Button(label='3D')
    button.on_click(lambda event: pane.param.update(object=SURFACE))
    reset = pn.widgets.Button(label='2D')
    reset.on_click(lambda event: pane.param.update(options={'notMerge': True}, object=flat))
    urls = []
    page.on('request', lambda request: urls.append(request.url) if 'echarts-gl.js' in request.url else None)
    serve_component(page, pn.Column(button, reset, pane))
    expect(page.locator('canvas')).to_be_visible()
    assert urls == []
    page.get_by_role('button', name='3D').click()
    page.wait_for_function('window.chart?.getZr()?.__egl', timeout=10000)
    assert page.evaluate('window.chart.getOption().title?.[0].text') == '2D'
    assert len(urls) == 1
    assert '/static/extensions/panel/echarts-gl.js' in urls[0]
    page.evaluate(f'window.gl = {GL_CONTEXT}')
    page.get_by_role('button', name='2D').click()
    page.wait_for_function('window.gl.isContextLost() && window.chart.getOption()?.title?.[0].text === "2D"')
    page.get_by_role('button', name='3D').click()
    page.wait_for_function(f'window.chart.getOption()?.grid3D && !{GL_CONTEXT}.isContextLost()')
    assert len(urls) == 1


def test_gl_unavailable(page):
    page.add_init_script("""
        const getContext = HTMLCanvasElement.prototype.getContext
        HTMLCanvasElement.prototype.getContext = function(type, ...args) {
            if (type.includes('webgl')) return null
            return getContext.call(this, type, ...args)
        }
    """)
    pane = surface()
    pane.options = {'notMerge': True}
    toggle = pn.widgets.Toggle(label='2D')
    toggle.param.watch(lambda event: pane.param.update(object=BAR if event.new else SURFACE), 'value')
    serve_component(page, pn.Column(toggle, pane))

    message = page.get_by_text("This browser can't draw this chart: WebGL is unavailable")
    expect(message).to_be_visible()
    button = page.get_by_role('button', name='2D')
    button.click()
    page.wait_for_function('window.chart?.getOption()?.series?.[0]?.type === "bar"')
    expect(message).to_have_count(0)
    button.click()
    expect(message).to_be_visible()
    expect(page.locator('canvas')).to_have_count(0)


def test_gl_offline(page, tmp_path):
    path = tmp_path / 'surface.html'
    surface().save(path, resources=INLINE)
    page.context.set_offline(True)
    page.goto(path.as_uri())
    page.wait_for_function('window.chart?.getZr().__egl', timeout=10000)
