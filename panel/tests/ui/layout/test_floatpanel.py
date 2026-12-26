import pytest

pytest.importorskip('playwright')

from bokeh.plotting import figure
from playwright.sync_api import expect

from panel import (
    Column, FloatPanel, Row, Spacer,
)
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, TextInput

pytestmark = pytest.mark.ui

def test_float_panel_closed_status(page):
    float_panel = FloatPanel(
        Spacer(styles=dict(background='red'), width=200, height=200),
        Spacer(styles=dict(background='green'), width=200, height=200),
        Spacer(styles=dict(background='blue'), width=200, height=200),
    )

    serve_component(page, float_panel)

    page.locator('.jsPanel-btn-close').click()

    wait_until(lambda: float_panel.status == 'closed', page)

def test_float_panel_status_set_on_init(page):
    float_panel = FloatPanel(
        Spacer(styles=dict(background='red'), width=200, height=200),
        Spacer(styles=dict(background='green'), width=200, height=200),
        Spacer(styles=dict(background='blue'), width=200, height=200),
        status='minimized'
    )

    serve_component(page, float_panel)

    float_container = page.locator('#jsPanel-replacement-container')
    wait_until(lambda: (
        float_container.bounding_box()['y'] + float_container.bounding_box()['height']
    ) == page.viewport_size['height'], page)

def test_float_panel_resize(page):
    float_panel = FloatPanel(
        Row(
            Spacer(styles=dict(background='red'), css_classes=['red'], height=200, sizing_mode='stretch_width'),
            Spacer(styles=dict(background='green'), css_classes=['green'], height=200, sizing_mode='stretch_width'),
            Spacer(styles=dict(background='blue'), css_classes=['blue'], height=200, sizing_mode='stretch_width'),
        )
    )

    serve_component(page, float_panel)

    resize_handle = page.locator('.jsPanel-resizeit-se')

    resize_handle.drag_to(resize_handle, target_position={'x': 510, 'y': 300}, force=True)

    wait_until(lambda: int(page.locator('.red').bounding_box()['width']) == 200, page)
    wait_until(lambda: int(page.locator('.green').bounding_box()['width']) == 200, page)
    wait_until(lambda: int(page.locator('.blue').bounding_box()['width']) == 200, page)


@pytest.mark.parametrize('contained', [True, False])
def test_float_panel_auto_size_fits_content(page, contained):
    float_panel = FloatPanel(
        Spacer(styles=dict(background='red'), width=200, height=200),
        Spacer(styles=dict(background='green'), width=200, height=200),
        Spacer(styles=dict(background='blue'), width=200, height=200),
        contained=contained,
        )

    serve_component(page, float_panel)

    content = page.locator('.jsPanel-content')

    wait_until(lambda: content.bounding_box()['height'] >= 600, page)
    wait_until(lambda: content.bounding_box()['width'] >= 200, page)

    if not contained:
        normal = content.bounding_box()['height']
        page.locator('.jsPanel-btn-maximize').click()
        wait_until(lambda: content.bounding_box()['height'] != normal, page)
        page.locator('.jsPanel-btn-normalize').click()
        wait_until(lambda: content.bounding_box()['height'] == normal, page)


def test_float_panel_stretch_both_fills_content(page):
    float_panel = FloatPanel(
        Spacer(styles=dict(background='red'), css_classes=['stretch'], sizing_mode='stretch_both'),
        width=400, height=300, contained=False,
    )

    serve_component(page, float_panel)

    content = page.locator('.jsPanel-content')
    child = page.locator('.stretch')
    wait_until(lambda: content.bounding_box()['height'] > 200, page)
    wait_until(lambda: child.bounding_box()['height'] >= content.bounding_box()['height'] - 20, page)
    assert child.bounding_box()['width'] >= content.bounding_box()['width'] - 40


@pytest.mark.parametrize('panel_size', ['400 300', {'width': 400, 'height': 300}])
def test_float_panel_config_panel_size_respected(page, panel_size):
    float_panel = FloatPanel(
        'short', contained=False, config={'panelSize': panel_size},
    )

    serve_component(page, float_panel)

    panel = page.locator('.jsPanel')
    wait_until(lambda: int(panel.bounding_box()['height']) == 300, page)
    assert int(panel.bounding_box()['width']) == 400


def test_float_panel_plain_sizes_to_content(page):
    float_panel = FloatPanel('short', contained=False)

    serve_component(page, float_panel)

    panel = page.locator('.jsPanel')
    wait_until(lambda: panel.bounding_box()['height'] < 150, page)


@pytest.mark.parametrize('option', ['name', 'headerTitle', 'footerToolbar'])
def test_float_panel_formatted_text(page, option):
    text = '<b>Title</b><img src=x onerror="window.ranHandler=true">'
    kwargs = {'name': text} if option == 'name' else {'config': {option: text}}
    serve_component(page, FloatPanel('Content', **kwargs))

    expect(page.locator('.jsPanel b')).to_have_text('Title')
    expect(page.locator('.jsPanel [onerror]')).to_have_count(0)
    assert not page.evaluate('window.ranHandler')


def test_float_panel_close_and_reopen(page):
    """Closing a panel must not prevent a later status change from reopening it (#6364)."""
    panel = FloatPanel(TextInput(), contained=False, position='center')
    reopen = Button(label='Open', on_click=lambda _: panel.param.update(status='normalized'))
    serve_component(page, Column(reopen, panel))
    field = page.get_by_role('textbox')
    field.fill('draft')
    element = field.element_handle()
    page.locator('.jsPanel-btn-close').click()
    wait_until(lambda: panel.status == 'closed', page)
    expect(page.locator('.jsPanel')).to_have_count(0)
    page.get_by_text('Open').click()
    expect(field).to_have_value('draft')
    assert element.evaluate('el => el.isConnected')


def test_float_panel_remove_and_readd(page, caplog):
    """Tearing down a view must not send a close patch for a removed model (#7821)."""
    panel = FloatPanel('Content', contained=False, position='center')
    layout = Column(panel)
    toggle = Button(label='Toggle')
    toggle.on_click(lambda _: layout.clear() if layout else layout.append(panel))
    serve_component(page, Column(toggle, layout))
    expect(page.locator('.jsPanel')).to_have_count(1)
    page.locator('.jsPanel-btn-minimize').click()
    wait_until(lambda: panel.status == 'minimized', page)
    button = page.get_by_text('Toggle')
    button.click()
    expect(page.locator('.jsPanel, .jsPanel-replacement')).to_have_count(0)
    button.click()
    expect(page.locator('.jsPanel-replacement')).to_have_count(1)
    page.locator('.jsPanel-replacement .jsPanel-btn-normalize').click()
    expect(page.get_by_text('Content')).to_be_visible()
    assert 'Dropping a patch' not in caplog.text


def test_float_panel_contained_position(page):
    """A contained panel can start inside the right edge of a stretch Column (#5189)."""
    panel = FloatPanel('Content', offsetx=-10, offsety=20, width=320)
    serve_component(page, Column(panel, sizing_mode='stretch_both'))
    window = page.locator('.jsPanel')
    box = window.bounding_box()
    assert box['x'] + box['width'] == page.viewport_size['width'] - 10
    assert box['y'] == 20
    handle = page.locator('.jsPanel-titlebar')
    handle.drag_to(handle, target_position={'x': -100, 'y': 80}, force=True)
    assert window.bounding_box()['x'] < box['x'] - 50
    assert window.bounding_box()['y'] > box['y'] + 40


def test_float_panel_plot_resize_and_restore(page):
    """The plot follows both dimensions of the content area without replacing views (#6157)."""
    plot = figure(sizing_mode='stretch_both')
    plot.line([1, 2], [1, 2])
    panel = FloatPanel(TextInput(), plot, width=400, height=320, contained=False, position='left-top')
    serve_component(page, panel)
    field = page.get_by_role('textbox')
    field.fill('draft')
    element = field.element_handle()
    canvas = page.locator('.bk-Canvas')
    initial = canvas.bounding_box()
    assert initial['height'] > 150
    handle = page.locator('.jsPanel-resizeit-se')
    handle.drag_to(handle, target_position={'x': 150, 'y': 100}, force=True)
    wait_until(lambda: canvas.bounding_box()['width'] > initial['width'] + 100, page)
    wait_until(lambda: canvas.bounding_box()['height'] > initial['height'] + 50, page)
    resized = canvas.bounding_box()
    page.locator('.jsPanel-btn-maximize').click()
    wait_until(lambda: panel.status == 'maximized', page)
    wait_until(lambda: canvas.bounding_box()['width'] > resized['width'] + 100, page)
    page.locator('.jsPanel-btn-normalize').click()
    wait_until(lambda: canvas.bounding_box() == resized, page)
    expect(field).to_have_value('draft')
    assert element.evaluate('el => el.isConnected')


@pytest.mark.parametrize('option', ['contentFetch', 'contentAjax'])
def test_float_panel_config_content(page, option):
    page.route('**/fragment', lambda route: route.fulfill(
        content_type='text/html', body='<b>Loaded</b><img src=x onerror="window.ranHandler=true">',
    ))
    serve_component(page, FloatPanel(config={option: '/fragment'}))
    expect(page.locator('.jsPanel-content b')).to_have_text('Loaded')
    expect(page.locator('.jsPanel [onerror]')).to_have_count(0)
    assert not page.evaluate('window.ranHandler')


@pytest.mark.parametrize('contained', [True, False])
def test_float_panel_design_colors(page, contained):
    panel = FloatPanel('Content', contained=contained, styles={
        '--design-background-color': '#212529', '--design-background-text-color': '#ffffff',
    })
    serve_component(page, panel)
    content = page.locator('.jsPanel-content')
    expect(content).to_have_css('background-color', 'rgb(33, 37, 41)')
    expect(content).to_have_css('color', 'rgb(255, 255, 255)')


def test_float_panel_update_children_and_config(page):
    panel = FloatPanel(TextInput(), 'Old', status='closed', position='center', width=400)
    show = Button(label='Open', on_click=lambda _: panel.param.update(status='normalized'))
    update = Button(label='Update')

    def change(event):
        panel[1] = 'New'
        panel.param.update(contained=False, config={
            'headerTitle': '<b>Updated</b>', 'headerControls': {'close': 'remove'},
        })

    update.on_click(change)
    serve_component(page, Column(show, update, panel, sizing_mode='stretch_both'))
    expect(page.locator('.jsPanel')).to_have_count(0)
    page.get_by_text('Open').click()
    field = page.get_by_role('textbox')
    field.fill('draft')
    element = field.element_handle()
    expect(page.get_by_text('Old')).to_be_visible()
    page.get_by_text('Update', exact=True).click()
    expect(page.locator('.jsPanel-title b')).to_have_text('Updated')
    expect(page.locator('.jsPanel-btn-close')).to_have_count(0)
    expect(page.get_by_text('New')).to_be_visible()
    expect(page.get_by_text('Old')).to_have_count(0)
    expect(field).to_have_value('draft')
    assert element.evaluate('el => el.isConnected')
