import io

import pytest

pytest.importorskip("playwright")

from bokeh.models import Tooltip
from PIL import Image
from playwright.sync_api import expect

import panel as pn

from panel.tests.util import serve_component, wait_until
from panel.theme import Fast
from panel.widgets import TooltipIcon
from panel.widgets.indicators import Dial, Gauge, Progress

pytestmark = pytest.mark.ui


@pytest.mark.parametrize(
    "value", ["Test", Tooltip(content="Test", position="right")], ids=["str", "Tooltip"]
)
def test_plaintext_tooltip(page, value):
    tooltip_icon = TooltipIcon(value="Test")

    serve_component(page, tooltip_icon)

    icon = page.locator(".bk-icon")
    expect(icon).to_have_count(1)
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)

    # Hovering over the icon should show the tooltip
    page.hover(".bk-icon")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(1)
    expect(tooltip).to_have_text("Test")

    # Removing hover should hide the tooltip
    page.hover("body")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)

    # Clicking the icon should show the tooltip
    page.click(".bk-icon")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(1)

    # Removing the hover should keep the tooltip
    page.hover("body")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(1)

    # Clicking should remove the tooltip
    page.click("body")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)


def test_tooltip_text_updates(page):
    tooltip_icon = TooltipIcon(value="Test")

    serve_component(page, tooltip_icon)

    icon = page.locator(".bk-icon")
    expect(icon).to_have_count(1)
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(0)

    # Hovering over the icon should show the tooltip
    page.hover(".bk-icon")
    tooltip = page.locator(".bk-tooltip-content")
    expect(tooltip).to_have_count(1)
    expect(tooltip).to_have_text("Test")

    tooltip_icon.value = "Updated"

    expect(tooltip.filter(has_text="Test")).to_have_count(0)
    page.hover("body")
    icon.hover()
    expect(tooltip).to_have_text("Updated")


def test_gauge_renders(page):
    gauge = Gauge(label="Speed", value=75, bounds=(0, 200))

    serve_component(page, gauge)

    expect(page.locator("canvas")).to_have_count(1, timeout=10000)


def test_gauge_jscode_formatter(page):
    pytest.importorskip('pyecharts')
    from pyecharts.commons.utils import JsCode

    formatter = JsCode('value => echarts.format.addCommas(value * 100) + " rpm"')
    gauge = Gauge(value=25, custom_opts={'animation': False, 'detail': {'formatter': formatter}})
    reference = Gauge(value=25, format='2,500 rpm', custom_opts={'animation': False})
    serve_component(page, pn.Row(gauge, reference))
    canvases = page.locator('canvas')
    expect(canvases).to_have_count(2)
    assert canvases.evaluate_all('nodes => nodes[0].toDataURL() === nodes[1].toDataURL()')


def test_gauge_does_not_crash_other_widgets(page):
    """Regression test: Gauge should not crash other widgets on the page."""
    gauge = Gauge(label="G", value=50, bounds=(0, 100))
    slider = pn.widgets.IntSlider(label="Slider", value=25, start=0, end=100)
    col = pn.Column(gauge, slider)

    serve_component(page, col)

    # The slider must render even if Gauge is on the same page
    expect(page.locator(".noUi-target")).to_have_count(1, timeout=10000)
    # Gauge canvas should also eventually render
    expect(page.locator("canvas")).to_have_count(1, timeout=10000)


@pytest.mark.parametrize(('initial', 'reset'), [
    ({'colors': [(0.5, '#00ff00'), (1, '#ff0000')]}, {'colors': None}),
    ({'custom_opts': {'pointer': {'width': 30}}}, {'custom_opts': {}}),
])
def test_gauge_clear_options(page, initial, reset):
    """Removing color bands or pointer overrides restores the default drawing."""
    gauge = Gauge(**initial)
    clear = pn.widgets.Button(label='Clear')
    clear.on_click(lambda event: gauge.param.update(**reset))
    serve_component(page, pn.Column(clear, pn.Row(gauge, Gauge(custom_opts={'animation': False}))))
    canvases = page.locator('canvas')
    expect(canvases).to_have_count(2)
    same = 'nodes => nodes[0].toDataURL() === nodes[1].toDataURL()'
    assert not canvases.evaluate_all(same)
    page.get_by_role('button', name='Clear').click()
    wait_until(lambda: canvases.evaluate_all(same), page)


def test_gauge_value_update(page):
    gauge = Gauge(label="G", value=25, bounds=(0, 100), custom_opts={'animation': False})

    button = pn.widgets.Button(label='Update')
    button.on_click(lambda event: gauge.param.update(value=75))
    serve_component(page, pn.Column(gauge, button))

    expect(page.locator("canvas")).to_have_count(1, timeout=10000)
    canvas = page.locator('canvas')
    initial = canvas.evaluate('el => el.toDataURL()')
    page.get_by_role('button', name='Update').click()
    wait_until(lambda: gauge.value == 75, page)
    wait_until(lambda: canvas.evaluate('el => el.toDataURL()') != initial, page)

    # Canvas should still be present after update
    expect(page.locator("canvas")).to_have_count(1, timeout=5000)


def test_fast_progress_indicator_height(page):
    progress = Progress(value=20, design=Fast)

    serve_component(page, progress)

    progress_el = page.locator("progress")
    expect(progress_el).to_have_count(1)
    expect(progress_el).to_have_css("height", "20px")


def test_fast_progress_indicator_explicit_height(page):
    progress = Progress(value=20, height=32, design=Fast)

    serve_component(page, progress)

    progress_el = page.locator("progress")
    expect(progress_el).to_have_count(1)
    expect(progress_el).to_have_css("height", "32px")


@pytest.mark.parametrize("height", [10, 20, 30, 50, 80])
def test_progress_active_stripes_fill_bar(page, height):
    progress = Progress(active=True, height=height)

    serve_component(page, progress)

    progress_el = page.locator("progress")
    expect(progress_el).to_have_count(1)
    expect(progress_el).to_have_css("height", f"{height}px")
    stripes = progress_el.evaluate(
        "el => { const s = getComputedStyle(el, '::before'); return [s.height, s.backgroundSize] }"
    )
    assert stripes[0] == f"{height}px"
    assert stripes[1].endswith(" 100%")


def test_dial_frame_is_transparent_on_dark_background(page):
    dial = Dial(value=25, width=200, height=200)
    row = pn.Row(dial, styles={'background': 'rgb(0, 0, 0)'})

    serve_component(page, row)

    figure = page.locator('.bk-Figure')
    expect(figure).to_have_count(1)
    page.wait_for_timeout(500)
    image = Image.open(io.BytesIO(figure.screenshot())).convert('RGB')
    # The corners sit outside the arc, so anything but the page
    # background there means the figure border is painted.
    for xy in [(1, 1), (image.width-2, 1), (1, image.height-2), (image.width-2, image.height-2)]:
        assert image.getpixel(xy) == (0, 0, 0)


@pytest.mark.parametrize('kwargs', [{'max_width': 150}, {'max_height': 150}])
def test_dial_canvas_matches_max_dimensions(page, kwargs):
    dial = Dial(value=25, **kwargs)

    serve_component(page, dial)

    expected = (min(250, kwargs.get('max_width', 250)), min(250, kwargs.get('max_height', 250)))
    canvas = page.locator('.bk-Canvas canvas').first
    expect(canvas).to_have_count(1)
    box = canvas.bounding_box()
    assert (box['width'], box['height']) == pytest.approx(expected, abs=1)

    # The drawing is scaled to the figure's own size, which must match the canvas
    # or the glyphs are stretched.
    figure_size = page.evaluate("""() => {
        const fig = Bokeh.documents[0].roots().find(m => m.type === 'Figure')
        return [fig.width, fig.height]
    }""")
    assert tuple(figure_size) == expected


def test_dial_stretch_width_respects_max_width(page):
    dial = Dial(value=25, sizing_mode='stretch_width', max_width=150)

    serve_component(page, dial)

    canvas = page.locator('.bk-Canvas canvas').first
    expect(canvas).to_have_count(1)
    assert canvas.bounding_box()['width'] <= 151


def test_trend_plot_x_updates_glyph(page):
    trend = pn.indicators.Trend(
        data=dict(x=[0, 1, 2], elapsed=[0, 1, 9], y=[3, 5, 1]), plot_type="line",
    )
    serve_component(page, trend)

    def x_field():
        return page.evaluate("""() => {
            const view = Bokeh.index.query_one(view => view.model.type.endsWith("TrendIndicator"))
            return view?.plot?.renderers[0]?.glyph.x.field
        }""")

    wait_until(lambda: x_field() == "x", page)
    trend.plot_x = "elapsed"
    wait_until(lambda: x_field() == "elapsed", page)


TQDM_TEXT = ' 45%|####5     | 45/100 [00:04<00:05, 10.00it/s]'

# Composites each colour over the first opaque background up the tree,
# crossing shadow roots, and returns the WCAG contrast ratio.
TEXT_CONTRAST = """el => {
  const parse = c => c.match(/[\\d.]+/g).map(Number)
  const blend = (fg, bg) => {
    const a = fg.length > 3 ? fg[3] : 1
    return [0, 1, 2].map(i => fg[i] * a + bg[i] * (1 - a))
  }
  const layers = []
  let node = el
  while (node) {
    const bg = parse(getComputedStyle(node).backgroundColor)
    if (bg.length < 4 || bg[3] > 0) {
      layers.push(bg)
      if (bg.length < 4 || bg[3] === 1) { break }
    }
    const root = node.getRootNode()
    node = node.parentElement || (root instanceof ShadowRoot ? root.host : null)
  }
  const bg = layers.reverse().reduce((acc, layer) => blend(layer, acc), [255, 255, 255])
  const fg = blend(parse(getComputedStyle(el).color), bg)
  const lum = rgb => {
    const [r, g, b] = rgb.map(v => {
      v /= 255
      return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a)
  return (hi + 0.05) / (lo + 0.05)
}"""


def _tqdm_text_contrast(page):
    text = page.locator('pre', has_text='45/100')
    expect(text).to_have_count(1)
    return text.evaluate(TEXT_CONTRAST)


@pytest.mark.parametrize('theme', ['default', 'dark'])
def test_tqdm_text_contrast_classic(page, theme):
    def app():
        pn.config.theme = theme
        tqdm = pn.widgets.Tqdm(value=45, text=TQDM_TEXT)
        return pn.Column(tqdm, styles={'background': 'var(--panel-background-color)'})

    serve_component(page, app)

    assert _tqdm_text_contrast(page) >= 4.5


def _material_page(panel_ui, tqdm_type, **kwargs):
    # panel_ui reverts the global design, so the session selects it.
    pn.config.design = panel_ui.MaterialUIDesign
    tqdm_cls = pn.widgets.Tqdm if tqdm_type == 'classic' else panel_ui.Tqdm
    return panel_ui.Page(main=[tqdm_cls(value=45, text=TQDM_TEXT)], **kwargs)


@pytest.mark.parametrize('dark', [False, True], ids=['light', 'dark'])
@pytest.mark.parametrize('tqdm_type', ['classic', 'material'])
def test_tqdm_text_contrast_material_page(page, panel_ui, dark, tqdm_type):
    serve_component(page, lambda: _material_page(panel_ui, tqdm_type, dark_theme=dark))

    assert _tqdm_text_contrast(page) >= 4.5


def test_tqdm_text_contrast_material_page_toggled(page, panel_ui):
    serve_component(page, lambda: _material_page(panel_ui, 'material'))
    text = page.locator('pre', has_text='45/100')
    light_color = text.evaluate('el => getComputedStyle(el).color')
    assert _tqdm_text_contrast(page) >= 4.5

    page.get_by_label('Toggle theme').click()
    wait_until(lambda: text.evaluate('el => getComputedStyle(el).color') != light_color, page)
    assert _tqdm_text_contrast(page) >= 4.5


def test_boolean_status_css_classes_update(page):
    status = pn.indicators.BooleanStatus(value=True, color='danger')
    serve_component(page, status)

    host = page.locator('.dot-filled.danger')
    expect(host).to_have_count(1)

    status.css_classes = ['probe']
    expect(page.locator('.dot-filled.danger.probe')).to_have_count(1)
    expect(page.locator('.dot-filled.danger.probe div')).to_have_css('border-radius', '50%')


def test_loading_spinner_css_classes_and_size_update(page):
    spinner = pn.indicators.LoadingSpinner(value=True)
    serve_component(page, spinner)

    expect(page.locator('.loader.spin')).to_have_count(1)

    spinner.css_classes = ['probe']
    expect(page.locator('.loader.spin.probe')).to_have_count(1)

    spinner.size = 50
    inner = page.locator('.loader.spin.probe div')
    expect(inner).to_have_css('display', 'table')
    wait_until(
        lambda: inner.evaluate('el => getComputedStyle(el, "::after").width') == '50px',
        page,
    )


def test_trend_model_formatter_updates(page):
    from bokeh.models import ColumnDataSource, NumeralTickFormatter

    from panel.models import TrendIndicator

    model = TrendIndicator(
        title='Sales',
        value=8,
        value_change=1,
        source=ColumnDataSource(data={'x': [0, 1], 'y': [4, 8]}),
        width=260,
        height=160,
    )
    update_value = pn.widgets.Button(
        label='Format value',
        on_click=lambda _: setattr(model, 'formatter', NumeralTickFormatter(format='0.000')),
    )
    update_change = pn.widgets.Button(
        label='Format change',
        on_click=lambda _: setattr(model, 'change_formatter', NumeralTickFormatter(format='0.000')),
    )
    serve_component(page, pn.Column(pn.pane.Bokeh(model), update_value, update_change))

    expect(page.get_by_text('8', exact=True)).to_be_visible()
    expect(page.get_by_text('100.00%', exact=True)).to_be_visible()

    page.get_by_role('button', name='Format value').click()
    expect(page.get_by_text('8.000', exact=True)).to_be_visible()

    page.get_by_role('button', name='Format change').click()
    expect(page.get_by_text('1.000', exact=True)).to_be_visible()
