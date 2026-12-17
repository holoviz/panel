import param
import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

import panel as pn

from panel.layout import Row
from panel.reactive import ReactiveHTML
from panel.tests.util import serve_component, wait_until
from panel.widgets import IntSlider

pytestmark = pytest.mark.ui


def test_align_controls_select_and_slider_sync(page):
    slider = IntSlider(align='start')
    controls = slider.controls(['align'])
    align_select = controls[1]

    serve_component(page, Row(slider, controls))

    select = page.locator('select')
    expect(select).to_have_value('start')

    select.select_option(label='(center, end)')
    wait_until(lambda: slider.align == ('center', 'end'), page)

    slider.align = ('end', 'center')
    wait_until(lambda: align_select.value == ('end', 'center'), page)
    expect(page.locator('select option:checked')).to_have_text('(end, center)')


def test_align_controls_material_select_and_slider_sync(page, panel_ui):
    holder = {}

    def app():
        # The design is session-scoped inside the served app, so it does not
        # leak into the classic test suite.
        pn.config.design = panel_ui.MaterialUIDesign
        slider = IntSlider(align='start')
        controls = slider.controls(['align'])
        holder['slider'], holder['select'] = slider, controls[1]
        return Row(slider, controls)

    serve_component(page, app)
    slider, align_select = holder['slider'], holder['select']

    combo = page.get_by_role('combobox').first
    expect(combo).to_have_text('start')

    combo.click()
    page.get_by_role('option', name='(center, end)', exact=True).click()
    wait_until(lambda: slider.align == ('center', 'end'), page)

    slider.align = ('end', 'center')
    wait_until(lambda: align_select.value == ('end', 'center'), page)
    expect(combo).to_have_text('(end, center)')


class ReactiveComponent(ReactiveHTML):

    count = param.Integer(default=0)

    event = param.Event()

    _template = """
    <div id="reactive" class="reactive" onclick="${script('click')}"></div>
    """

    _scripts = {
        'render': 'data.count += 1; reactive.innerText = `${data.count}`;',
        'click': 'data.count += 1; reactive.innerText = `${data.count}`;',
        'event': 'data.count += 1; reactive.innerText = `${data.count}`;',
    }

class ReactiveLiteral(ReactiveHTML):

    value = param.String()

    _template = """
    <div class="reactive">{{value}}</div>
    """


class ReactiveLiteralChild(ReactiveHTML):

    _icon_html = param.String(default='<span>icon</span>')

    _child_config = {'_icon_html': 'literal'}

    _template = """
    <div id="icon" class="reactive">${_icon_html}</div>
    """


def test_reactive_html_literal_child_config_renders(page):
    serve_component(page, ReactiveLiteralChild())

    expect(page.locator(".reactive span")).to_have_text('icon')


def test_reactive_html_click_js_event(page):
    component = ReactiveComponent()

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('1')

    page.locator(".reactive").click()

    expect(page.locator(".reactive")).to_have_text('2')

    wait_until(lambda: component.count == 2, page)

def test_reactive_html_param_event(page):
    component = ReactiveComponent()

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('1')

    component.param.trigger('event')

    expect(page.locator(".reactive")).to_have_text('2')

    component.param.trigger('event')

    expect(page.locator(".reactive")).to_have_text('3')

    component.param.trigger('event')
    component.param.trigger('event')

    expect(page.locator(".reactive")).to_have_text('5')

    wait_until(lambda: component.count == 5, page)

def test_reactive_html_set_loading_no_rerender(page):
    component = ReactiveComponent()

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('1')

    component.loading = True
    expect(page.locator(".reactive")).to_have_text('1')

    component.loading = False
    expect(page.locator(".reactive")).to_have_text('1')

def test_reactive_html_changing_css_classes_rerenders(page):
    component = ReactiveComponent()

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('1')

    component.css_classes = ['custom']

    expect(page.locator(".reactive")).to_have_text('1')

    component.loading = True

    expect(page.locator(".reactive")).to_have_text('1')

    component.css_classes = []

    expect(page.locator(".reactive")).to_have_text('1')

def test_reactive_html_set_background_no_rerender(page):
    component = ReactiveComponent()

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('1')

    component.styles = dict(background='red')

    expect(page.locator(".reactive")).to_have_text('1')

    component.styles = dict(background='green')

    expect(page.locator(".reactive")).to_have_text('1')

def test_reactive_literal_backtick(page):
    component = ReactiveLiteral(value="Backtick: `")

    serve_component(page, component)

    expect(page.locator(".reactive")).to_have_text('Backtick: `')


class SharedCallback(ReactiveHTML):

    _template = """
    <button id="btn1" onclick=${_click}>One</button>
    <button id="btn2" onclick=${_click}>Two</button>
    <button id="solo" onclick=${_solo}>Solo</button>
    """

    def __init__(self, **params):
        super().__init__(**params)
        self.nodes = []

    def _click(self, event):
        self.nodes.append(event.node)

    def _solo(self, event):
        self.nodes.append(event.node)


def test_reactive_html_shared_callback_reports_clicked_node(page):
    component = SharedCallback()

    serve_component(page, component)

    page.get_by_text("One").click()
    page.get_by_text("Two").click()
    page.get_by_text("Solo").click()

    wait_until(lambda: component.nodes == ['btn1', 'btn2', 'solo'], page)


class Recorder(ReactiveHTML):

    def __init__(self, **params):
        super().__init__(**params)
        self.events = []

    def _record(self, event):
        self.events.append((event.node, event.data['type']))


class MultiEvent(Recorder):

    _template = """
    <input id="i1" onclick=${_record} onchange=${_record}></input>
    <input id="i2" onclick=${_record} onchange=${_record}></input>
    """


class Nested(Recorder):

    _template = """
    <div id="outer" onclick=${_record}><span id="inner" onclick=${_record}>Inner</span><b id="pad">Pad</b></div>
    """


class Looped(Recorder):

    items = param.List(default=['a', 'b', 'c'])

    _template = """
    <div id="wrap">
    {% for item in items %}
    <button id="btn{{ loop.index0 }}" onclick=${_record}>{{ item }}</button>
    {% endfor %}
    </div>
    """


def test_reactive_html_shared_callback_reports_event_name(page):
    component = MultiEvent()

    serve_component(page, component)

    page.locator("[id^=i2-]").click()
    page.locator("[id^=i2-]").fill("x")
    page.locator("[id^=i1-]").click()
    page.locator("[id^=i1-]").fill("y")
    page.locator("[id^=i2-]").click()

    expected = {('i2', 'onclick'), ('i2', 'onchange'), ('i1', 'onclick'), ('i1', 'onchange')}
    wait_until(lambda: expected <= set(component.events), page)


def test_reactive_html_shared_callback_nested_nodes(page):
    component = Nested()

    serve_component(page, component)

    page.get_by_text("Inner").click()
    wait_until(lambda: len(component.events) == 2, page)
    assert sorted(n for n, _ in component.events) == ['inner', 'outer']
    component.events.clear()

    page.get_by_text("Pad").click()
    wait_until(lambda: component.events == [('outer', 'onclick')], page)


def test_reactive_html_shared_callback_in_for_loop(page):
    component = Looped()

    serve_component(page, component)

    page.get_by_text("b", exact=True).click()
    page.get_by_text("c", exact=True).click()

    wait_until(lambda: [n for n, _ in component.events] == ['btn1-1', 'btn2-2'], page)
