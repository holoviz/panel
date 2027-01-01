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


@pytest.mark.parametrize('status', ['minimized', 'maximized'])
def test_float_panel_config_initial_status(page, status):
    panel = FloatPanel('Content', width=300, height=200, config={'setStatus': status})
    serve_component(page, Column(panel, Spacer(height=20, css_classes=['below'])))
    wait_until(lambda: panel.status == status, page)
    sibling = page.locator('.below')
    if status == 'minimized':
        expect(page.locator('.jsPanel-replacement')).to_be_visible()
        assert sibling.bounding_box()['y'] < 40
    else:
        assert page.locator('.jsPanel').bounding_box()['height'] >= 200
    page.locator('.jsPanel-btn-normalize:visible').click()
    wait_until(lambda: panel.status == 'normalized', page)
    assert sibling.bounding_box()['y'] >= 200


@pytest.mark.parametrize('contained', [True, False])
@pytest.mark.parametrize('status', ['maximized', 'smallified', 'smallifiedmax'])
def test_float_panel_initial_geometry(page, contained, status):
    panel = FloatPanel('Content', width=300, height=200, contained=contained, status=status)
    serve_component(page, Column(panel, sizing_mode='stretch_both'))
    window = page.locator('.jsPanel')
    content = page.locator('.jsPanel-content')

    def check_geometry():
        width = 300 if status == 'smallified' else page.viewport_size['width']
        expect(window).to_have_css('width', f'{width}px')
        if status == 'maximized':
            expect(window).to_have_css('height', f"{page.viewport_size['height']}px")
        else:
            expect(content).to_have_css('height', '0px')
            assert window.bounding_box()['height'] == page.locator('.jsPanel-headerbar').bounding_box()['height']

    check_geometry()
    page.set_viewport_size({'width': 800, 'height': 500})
    check_geometry()

    if status != 'maximized':
        page.locator('.jsPanel-btn-smallify').click()
    if status != 'smallified':
        page.locator('.jsPanel-btn-normalize').click()
    wait_until(lambda: panel.status == 'normalized', page)
    expect(content).to_have_css('width', '300px')
    expect(content).to_have_css('height', '200px')


@pytest.mark.parametrize('status', ['minimized', 'maximized'])
def test_float_panel_restore_auto_width(page, status):
    panel = FloatPanel('Content', config={'setStatus': status, 'maximizedMargin': [10, 20, 30, 40]})
    serve_component(page, Column(panel, width=800, height=600))
    window = page.locator('.jsPanel')
    if status == 'maximized':
        expect(window).to_have_css('width', '740px')
        expect(window).to_have_css('height', '560px')
    page.locator('.jsPanel-btn-normalize:visible').click()
    wait_until(lambda: panel.status == 'normalized', page)
    controls = page.locator('.jsPanel-controlbar')
    assert window.bounding_box()['width'] >= controls.bounding_box()['width']


def test_float_panel_resize(page):
    float_panel = FloatPanel(
        Row(
            Spacer(styles=dict(background='red'), css_classes=['red'], height=200, sizing_mode='stretch_width'),
            Spacer(styles=dict(background='green'), css_classes=['green'], height=200, sizing_mode='stretch_width'),
            Spacer(styles=dict(background='blue'), css_classes=['blue'], height=200, sizing_mode='stretch_width'),
        ),
        position='center',
    )

    serve_component(page, float_panel)

    window = page.locator('.jsPanel')
    wait_until(lambda: window.bounding_box()['x'] > 0, page)
    initial = window.bounding_box()
    resize_handle = page.locator('.jsPanel-resizeit-se')

    resize_handle.drag_to(resize_handle, target_position={'x': 510, 'y': 300}, force=True)

    wait_until(lambda: int(page.locator('.red').bounding_box()['width']) == 200, page)
    wait_until(lambda: int(page.locator('.green').bounding_box()['width']) == 200, page)
    wait_until(lambda: int(page.locator('.blue').bounding_box()['width']) == 200, page)
    assert window.bounding_box()['x'] == initial['x']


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


@pytest.mark.parametrize('contained', [True, False])
def test_float_panel_auto_height_fits_stretch_child(page, contained):
    plot = figure(sizing_mode='stretch_both', min_height=200)
    plot.line([1, 2], [1, 2])
    serve_component(page, FloatPanel(TextInput(), plot, width=400, contained=contained))
    canvas = page.locator('.bk-Canvas')
    expect(canvas).to_be_in_viewport(ratio=1)
    assert canvas.bounding_box()['height'] >= 200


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
    expect(window).to_have_css('left', f"{page.viewport_size['width'] - 330}px")
    expect(window).to_have_css('top', '20px')
    box = window.bounding_box()
    handle = page.locator('.jsPanel-titlebar')
    handle.drag_to(handle, target_position={'x': -100, 'y': 80}, force=True)
    assert window.bounding_box()['x'] < box['x'] - 50
    assert window.bounding_box()['y'] > box['y'] + 40


@pytest.mark.parametrize('contained', [False, True])
def test_float_panel_plot_resize_and_restore(page, contained):
    """The plot follows both dimensions of the content area without replacing views (#6157)."""
    plot = figure(sizing_mode='stretch_both')
    plot.line([1, 2], [1, 2])
    panel = FloatPanel(TextInput(), plot, width=400, height=320, contained=contained, position='left-top')
    serve_component(page, Column(panel, sizing_mode='stretch_both') if contained else panel)
    field = page.get_by_role('textbox')
    field.fill('draft')
    element = field.element_handle()
    canvas = page.locator('.bk-Canvas')
    initial = canvas.bounding_box()
    assert initial['height'] > 150
    handle = page.locator('.jsPanel-resizeit-se')
    # The handle's center is on the outer edge of the window, which can be clipped.
    handle.hover(position={'x': 5, 'y': 5})
    corner = handle.bounding_box()
    page.mouse.down()
    page.mouse.move(corner['x'] + 150, corner['y'] + 100)
    page.mouse.up()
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
@pytest.mark.parametrize('nested', [False, True])
def test_float_panel_config_content(page, option, nested):
    page.route('**/fragment', lambda route: route.fulfill(
        content_type='text/html', body='<b>Loaded</b><img src=x onerror="window.ranHandler=true">',
    ))
    config = {option: '/fragment'}
    if nested:
        config = {'config': {'config': config}}
    serve_component(page, FloatPanel(config=config))
    expect(page.locator('.jsPanel-content b')).to_have_text('Loaded')
    expect(page.locator('.jsPanel [onerror]')).to_have_count(0)
    assert not page.evaluate('window.ranHandler')


def test_float_panel_ajax_selector(page):
    page.route('**/fragment', lambda route: route.fulfill(
        content_type='text/html', body='<b>Other</b><section><b>Selected</b></section>',
    ))
    serve_component(page, FloatPanel(config={'contentAjax': '/fragment section b'}))
    expect(page.locator('.jsPanel-content')).to_have_text('Selected')
    expect(page.locator('.jsPanel-content > b')).to_have_text('Selected')


def test_float_panel_missing_selector(page):
    page.route('**/fragment', lambda route: route.fulfill(content_type='text/html', body='<b>Loaded</b>'))
    config = {'contentFetch': {'resource': '/fragment', 'urlSelector': 'section'}}
    serve_component(page, FloatPanel('Loading', config=config))
    expect(page.locator('.jsPanel-content')).to_be_empty()


def test_float_panel_invalid_container(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    panel = FloatPanel('Content', config={'container': '#missing'})
    retry = Button(label='Retry', on_click=lambda _: panel.param.update(config={}))
    messages, _ = serve_component(page, Column(retry, panel, sizing_mode='stretch_both'))
    page.get_by_text('Retry').click()
    expect(page.get_by_text('Content', exact=True)).to_be_visible()
    assert not errors
    assert not any('TypeError' in msg.text for msg in messages)


@pytest.mark.parametrize('params', [{}, dict(width=300, height=200, position='center')])
def test_float_panel_contained_auto_parent(page, params):
    panel = FloatPanel('Hello', **params)
    serve_component(page, Column(panel, css_classes=['parent']))
    window = page.locator('.jsPanel')
    parent = page.locator('.parent')
    expect(window).to_be_in_viewport(ratio=1)
    box = window.bounding_box()
    for axis in ('width', 'height'):
        assert parent.bounding_box()[axis] >= box[axis] - 1
    page.locator('.jsPanel-btn-maximize').click()
    wait_until(lambda: panel.status == 'maximized', page)
    assert window.bounding_box()['height'] >= box['height'] - 1


def test_float_panel_contained_root(page, tmp_path):
    """An embedded root must size its positioned wrapper before maximizing."""
    filename = tmp_path / 'window.html'
    FloatPanel('Hello', width=300, height=200).save(filename, resources='inline')
    page.goto(filename.as_uri())
    wrapper = page.locator('[data-root-id]')
    wrapper.evaluate("el => el.style.cssText = 'position: relative; width: 500px'")
    window = page.locator('.jsPanel')
    expect(window).to_be_visible()
    box = window.bounding_box()
    assert wrapper.bounding_box()['height'] >= box['height'] - 1
    page.locator('.jsPanel-btn-maximize').click()
    wait_until(lambda: window.bounding_box()['width'] > box['width'], page)
    assert window.bounding_box()['height'] >= box['height'] - 1


def test_float_panel_contained_small_parent(page):
    panel = FloatPanel('Hello', width=300, height=200, position='center')
    serve_component(page, Column(panel, width=220, height=180))
    window = page.locator('.jsPanel')
    expect(window).to_have_css('left', '0px')
    expect(window).to_have_css('top', '0px')


@pytest.mark.parametrize(('params', 'sizing_mode'), [
    (dict(contained=False), None), (dict(status='closed'), None), ({}, 'stretch_both'),
])
def test_float_panel_overlay_does_not_move_siblings(page, params, sizing_mode):
    panel = FloatPanel('Content', width=400, height=300, **params)
    layout = Column(Spacer(height=20), panel, Spacer(height=20, css_classes=['below']), sizing_mode=sizing_mode)
    serve_component(page, layout)
    assert page.locator('.below').bounding_box()['y'] < 40


@pytest.mark.parametrize('restore', ['normalize', 'maximize'])
def test_float_panel_minimize_in_auto_parent(page, restore):
    panel = FloatPanel('Content', width=300, height=200, status='minimized')
    below = Spacer(height=20, css_classes=['below'])
    serve_component(page, Column(Spacer(height=20), panel, below))
    replacement = page.locator('.jsPanel-replacement')
    sibling = page.locator('.below')
    expect(replacement).to_be_visible()
    assert sibling.bounding_box()['y'] < 40
    replacement.locator(f'.jsPanel-btn-{restore}').click()
    wait_until(lambda: sibling.bounding_box()['y'] > 200, page)
    assert page.locator('.jsPanel').bounding_box()['height'] >= 200
    page.locator('.jsPanel-btn-minimize:visible').click()
    expect(replacement).to_be_visible()
    wait_until(lambda: sibling.bounding_box()['y'] < 40, page)


def test_float_panel_keyboard_controls(page):
    panel = FloatPanel(TextInput(), width=320, height=200, contained=False)
    serve_component(page, panel)
    field = page.get_by_role('textbox')
    field.fill('draft')
    for action, status in [
        ('smallify', 'smallified'), ('smallify', 'normalized'), ('maximize', 'maximized'),
        ('smallify', 'smallifiedmax'), ('smallify', 'maximized'), ('normalize', 'normalized'),
        ('minimize', 'minimized'), ('normalize', 'normalized'), ('close', 'closed'),
    ]:
        page.locator(f'.jsPanel-btn-{action}:visible').press('Space' if action == 'smallify' else 'Enter')
        wait_until(lambda status=status: panel.status == status, page)
        if status == 'normalized':
            expect(field).to_have_value('draft')
    expect(page.locator('.jsPanel')).to_have_count(0)


@pytest.mark.parametrize(('config', 'status'), [
    ({}, 'normalized'), ({}, 'maximized'), ({'config': {'contentSize': '420 260'}}, 'normalized'),
])
def test_float_panel_change_size(page, config, status):
    resize = Button(label='Resize')
    panel = FloatPanel(TextInput(), resize, width=320, height=200, contained=False, config=config, status=status)
    resize.on_click(lambda _: panel.param.update(width=500, height=350))
    serve_component(page, panel)
    field = page.get_by_role('textbox').element_handle()
    page.get_by_text('Resize').click()
    wait_until(lambda: panel.height == 350, page)
    if status == 'maximized':
        page.locator('.jsPanel-btn-normalize').click()
    content = page.locator('.jsPanel-content')
    width, height = (420, 260) if config else (500, 350)
    expect(content).to_have_css('width', f'{width}px')
    expect(content).to_have_css('height', f'{height}px')
    page.locator('.jsPanel-btn-maximize').click()
    page.locator('.jsPanel-btn-normalize').click()
    expect(content).to_have_css('height', f'{height}px')
    assert field.evaluate('el => el.isConnected')


@pytest.mark.parametrize('sizing_mode', ['scale_height', 'scale_both'])
def test_float_panel_scale_child(page, sizing_mode):
    child = Spacer(sizing_mode=sizing_mode, aspect_ratio=1, css_classes=['scaled'])
    serve_component(page, FloatPanel(child, width=400, height=300, contained=False))
    box = page.locator('.scaled').bounding_box()
    assert 0 < box['height'] <= page.locator('.jsPanel-content').bounding_box()['height']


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
