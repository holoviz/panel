import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.pane import Markdown
from panel.template import MaterialTemplate
from panel.tests.util import serve_component
from panel.widgets import Select

pytestmark = pytest.mark.ui


def test_material_template_no_console_errors(page):
    tmpl = MaterialTemplate()
    md = Markdown('Initial')

    tmpl.main.append(md)

    msgs, _ = serve_component(page, tmpl)

    expect(page.locator(".markdown").locator("div")).to_have_text('Initial\n')

    assert [msg for msg in msgs if msg.type == 'error'] == []


def test_material_template_updates(page):
    tmpl = MaterialTemplate()
    md = Markdown('Initial')

    tmpl.main.append(md)

    serve_component(page, tmpl)

    expect(page.locator(".markdown").locator("div")).to_have_text('Initial\n')
    md.object = 'Updated'
    expect(page.locator(".markdown").locator("div")).to_have_text('Updated\n')


def test_material_template_dark_select_options_are_readable(page):
    tmpl = MaterialTemplate(theme='dark')
    tmpl.main.append(Select(options=['A', 'B']))

    serve_component(page, tmpl)

    option = page.locator('select.bk-input option').first
    expect(option).to_have_css('background-color', 'rgb(33, 37, 41)')
    expect(option).to_have_css('color', 'rgb(255, 255, 255)')


def test_material_template_dark_select_groups_are_readable(page):
    tmpl = MaterialTemplate(theme='dark')
    tmpl.main.append(Select(groups={'G': ['A', 'B']}))

    serve_component(page, tmpl)

    group = page.locator('select.bk-input optgroup')
    expect(group).to_have_css('background-color', 'rgb(33, 37, 41)')
    expect(group).to_have_css('color', 'rgb(255, 255, 255)')


def test_material_template_select_list_box_shows_selected_and_disabled(page):
    tmpl = MaterialTemplate(theme='dark')
    tmpl.main.append(Select(options=['A', 'B', 'C'], value='A', disabled_options=['B'], size=3))

    serve_component(page, tmpl)

    options = page.locator('select.bk-input option')
    expect(options).to_have_count(3)
    styles = options.evaluate_all(
        "els => els.map(el => [getComputedStyle(el).backgroundColor, getComputedStyle(el).color])"
    )
    selected, disabled, normal = styles
    assert selected[0] != normal[0]
    assert disabled[1] != normal[1]


def test_material_template_stretch_both_plot_stays_in_viewport_after_stream(page):
    from bokeh.models import ColumnDataSource
    from bokeh.plotting import figure

    from panel.pane import Bokeh

    page.set_viewport_size({"width": 1280, "height": 720})
    source = ColumnDataSource(data={"x": [], "y": []})
    fig = figure(
        sizing_mode="stretch_both",
        x_axis_label="Frequency (kHz)",
        y_axis_label="Amplitude",
    )
    fig.line("x", "y", source=source)
    tmpl = MaterialTemplate(main=[Bokeh(fig)])

    serve_component(page, tmpl)
    page.evaluate("""() => {
      const models = [...Bokeh.documents[0]._all_models.values()]
      const source = models.find(model => model.type === "ColumnDataSource")
      source.stream({x: [0, 1, 2], y: [1, 0, -1]}, 100)
    }""")

    page.wait_for_function("""() => {
      const models = [...Bokeh.documents[0]._all_models.values()]
      const source = models.find(model => model.type === "ColumnDataSource")
      return source?.data.x.length === 3
    }""")
    geometry = page.evaluate("""() => {
      const canvases = []
      const collect = root => {
        for (const element of root.querySelectorAll("*")) {
          if (element.tagName === "CANVAS" && element.classList.contains("bk-layer")) {
            canvases.push(element.getBoundingClientRect().bottom)
          }
          if (element.shadowRoot) collect(element.shadowRoot)
        }
      }
      collect(document)
      const main = document.querySelector("#main").getBoundingClientRect()
      return {mainBottom: main.bottom, canvasBottoms: canvases, viewportHeight: window.innerHeight}
    }""")
    assert geometry["canvasBottoms"]
    assert geometry["mainBottom"] <= geometry["viewportHeight"]
    assert all(bottom <= geometry["viewportHeight"] for bottom in geometry["canvasBottoms"])
