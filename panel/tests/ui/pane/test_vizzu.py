"""UI tests rendering the Vizzu pane in a browser."""

import numpy as np
import param
import pytest

from bokeh.models import CustomJS
from bokeh.resources import INLINE

import panel as pn

from panel.io import resources
from panel.io.save import file_html
from panel.pane import Vizzu
from panel.tests.util import (
    CDN_DIST_PATTERN, serve_component, serve_local_dist, wait_until,
)

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui

DATA = {
    "Name": ["Alice", "Bob", "Ted", "Patrick", "Jason", "Teresa", "John"],
    "Weight": np.array([60, 80, 90, 110, 70, 100, 85]),
}

CONFIG = {
    "geometry": "rectangle",
    "x": "Name",
    "y": "Weight",
    "title": "Weight by person",
}


@pytest.fixture(autouse=True)
def check_errors(page):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def record_error(msg):
        if msg.type == "error" and "favicon" not in msg.location["url"]:
            errors.append((msg.location["url"], msg.text))

    page.on("console", record_error)
    yield
    assert not errors


def painted_canvas(page):
    canvas = page.locator("canvas")
    expect(canvas).to_be_visible()
    # Vizzu creates the canvas before WebAssembly has drawn the first marker.
    wait_until(lambda: canvas.evaluate("""canvas => {
        const {width, height} = canvas
        const pixels = canvas.getContext('2d').getImageData(0, 0, width, height).data
        for (let i = 0; i < pixels.length; i += 4) {
            if (pixels[i + 3] && Math.abs(pixels[i] - pixels[i + 2]) > 30) return true
        }
        return false
    }"""), page, timeout=10000)
    return canvas


def test_vizzu_no_console_errors(page):
    vizzu = Vizzu(DATA, config=CONFIG, duration=400, height=400, sizing_mode="stretch_width", tooltip=True)
    with page.expect_response("**/static/extensions/panel/cvizzu.wasm") as wasm:
        serve_component(page, vizzu)
    assert wasm.value.ok
    bbox = painted_canvas(page).bounding_box()
    assert bbox["width"] > 0
    assert bbox["height"] == 400


@pytest.mark.parametrize("expression", ["count()", "mean(Weight)"])
def test_vizzu_aggregator_channel(page, expression):
    serve_component(page, Vizzu(DATA, config={**CONFIG, "y": expression}, width=500, height=300))
    painted_canvas(page)


def test_vizzu_accessible_title(page):
    vizzu = Vizzu(DATA, config=CONFIG, duration=0, width=500, height=300)
    rename = pn.widgets.Button(label="Rename")
    clear = pn.widgets.Button(label="Clear")
    rename.on_click(lambda _: vizzu.animate({"title": "Weights"}))
    clear.on_click(lambda _: vizzu.animate({"title": None}))
    replaced = pn.widgets.Button(label="Replace")
    replaced.on_click(lambda _: vizzu.param.update(config={"geometry": "circle", "x": "Name", "y": "Weight"}))
    serve_component(page, pn.Column(vizzu, rename, replaced, clear))
    chart = page.get_by_role("img").filter(has=page.locator("canvas"))
    expect(chart).to_have_accessible_name(CONFIG["title"])
    page.get_by_role("button", name="Rename").click()
    expect(chart).to_have_accessible_name("Weights")
    canvas = painted_canvas(page)
    before = canvas.screenshot()
    page.get_by_role("button", name="Replace").click()
    wait_until(lambda: canvas.screenshot() != before, page)
    expect(chart).to_have_accessible_name("Weights")
    page.get_by_role("button", name="Clear").click()
    expect(chart).to_have_count(0)
    expect(page.locator("canvas")).to_have_count(1)


@pytest.mark.parametrize("y", ["Temp(C)", ["Temp(C)"], {"set": "Temp(C)"}, "mean(Temp(C))"])
def test_vizzu_column_name_with_parentheses(page, y):
    data = {"Name": ["A", "B"], "Temp(C)": [20, 30]}
    config = {"x": "Name", "y": y, "geometry": "rectangle"}
    serve_component(page, Vizzu(data, config=config, duration=0, width=500, height=400))
    painted_canvas(page)


def test_vizzu_inline_offline(page, tmp_path):
    """An inline export must render without a server or a sibling wasm file."""
    path = tmp_path / "chart.html"
    Vizzu(DATA, config=CONFIG, width=500, height=400).save(str(path), resources=INLINE)
    page.context.set_offline(True)
    page.goto(path.as_uri())
    painted_canvas(page)


def test_vizzu_release_bundle(page, document):
    """A CDN module resolves wasm against its own URL, not the notebook URL."""
    with resources.set_resource_mode("cdn"):
        model = Vizzu(DATA, config=CONFIG, width=500, height=400).get_root(document)

    page.route("**/*", lambda route: route.abort())
    page.route(CDN_DIST_PATTERN, serve_local_dist)
    with page.expect_response(f"{resources.CDN_DIST}cvizzu.wasm") as wasm:
        page.set_content(file_html(model, INLINE))
    assert wasm.value.ok
    painted_canvas(page)


def test_vizzu_click(page):
    vizzu = Vizzu(DATA, config=CONFIG, duration=400, height=400, sizing_mode="stretch_width", tooltip=True)
    clicks = []
    vizzu.on_click(clicks.append)
    serve_component(page, vizzu)

    canvas = painted_canvas(page)
    bbox = canvas.bounding_box()
    canvas.click(position={"x": bbox["width"] // 2, "y": bbox["height"] - 100})
    wait_until(lambda: len(clicks) == 1, page)
    assert clicks[0]["categories"] == {"Name": "Patrick"}
    assert vizzu.click["categories"] == {"Name": "Patrick"}


def test_vizzu_animate_and_stream_patch(page):
    vizzu = Vizzu(
        {"Name": ["Alice", "Bob", "Ted"], "Weight": [60, 80, 90]},
        config=CONFIG, duration=0, height=300, width=500,
    )
    circle, stream, patch, style = [pn.widgets.Button(label=label) for label in ("Circle", "Stream", "Patch", "Style")]
    circle.on_click(lambda _: vizzu.animate({"geometry": "circle"}))
    stream.on_click(lambda _: vizzu.stream({"Name": ["Patrick"], "Weight": [120]}))
    patch.on_click(lambda _: vizzu.patch({"Weight": [(0, 140)]}))
    style.on_click(lambda _: vizzu.param.update(tooltip=True, style={"plot": {"backgroundColor": "#f5f5f5"}}))
    serve_component(page, pn.Column(vizzu, pn.Row(circle, stream, patch, style)))

    canvas = painted_canvas(page)
    for button in (circle, stream, patch, style):
        before = canvas.screenshot()
        page.get_by_role("button", name=button.label).click()
        wait_until(lambda before=before: canvas.screenshot() != before, page)


@pytest.mark.parametrize("data", [None, {}], ids=["none", "empty"])
def test_vizzu_populate_placeholder(page, data):
    """The chart can receive its configured columns after initialization."""
    vizzu = Vizzu(data, config=CONFIG, width=500, height=300)
    populate = pn.widgets.Button(label="Populate")
    populate.on_click(lambda _: vizzu.param.update(object=DATA))
    serve_component(page, pn.Column(vizzu, populate))
    expect(page.locator("canvas")).to_be_visible()
    page.get_by_role("button", name="Populate").click()
    painted_canvas(page)


def test_vizzu_recovers_from_invalid_initial_geometry(page):
    vizzu = Vizzu(DATA, config={**CONFIG, "geometry": "invalid"}, width=500, height=300)
    circle = pn.widgets.Button(label="Circle")
    circle.on_click(lambda _: vizzu.animate({"geometry": "circle"}))
    messages, _ = serve_component(page, pn.Column(vizzu, circle))
    wait_until(lambda: any(msg.text.startswith("Vizzu animation failed") for msg in messages), page)
    page.get_by_role("button", name="Circle").click()
    painted_canvas(page)


def test_vizzu_recovers_after_invalid_geometry(page):
    """A rejected animation must not block subsequent changes."""
    vizzu = Vizzu(DATA, config=CONFIG, duration=0, width=500, height=300)
    invalid = pn.widgets.Button(label="Invalid geometry")
    circle = pn.widgets.Button(label="Circle")
    invalid.on_click(lambda _: vizzu.animate({"geometry": "invalid"}))
    circle.on_click(lambda _: vizzu.animate({"geometry": "circle"}))
    serve_component(page, pn.Column(vizzu, invalid, circle))
    canvas = painted_canvas(page)
    with page.expect_console_message(lambda msg: msg.text.startswith("Vizzu animation failed"), timeout=5000):
        page.get_by_role("button", name="Invalid geometry").click()
    before = canvas.screenshot()
    page.get_by_role("button", name="Circle").click()
    wait_until(lambda: canvas.screenshot() != before, page)


def test_vizzu_retries_failed_batch(page):
    """Correcting a preset should also apply data and style from the failed update."""
    vizzu = Vizzu(DATA, config=CONFIG, duration=0, width=500, height=300)
    invalid = pn.widgets.Button(label="Invalid preset")
    restore = pn.widgets.Button(label="Restore")
    invalid.on_click(lambda _: vizzu.animate({
        "config": {"preset": "invalid"},
        "data": {"Name": ["New"], "Weight": [120]},
        "style": {"backgroundColor": "#ff0000"},
    }))
    restore.on_click(lambda _: vizzu.animate({"preset": "column"}))
    serve_component(page, pn.Column(vizzu, invalid, restore))
    canvas = painted_canvas(page)
    with page.expect_console_message(lambda msg: msg.text.startswith("Vizzu animation failed"), timeout=5000):
        page.get_by_role("button", name="Invalid preset").click()
    page.get_by_role("button", name="Restore").click()
    wait_until(lambda: canvas.evaluate("""canvas => {
        const [r, g, b] = canvas.getContext('2d').getImageData(1, 1, 1, 1).data
        return r === 255 && g === 0 && b === 0
    }"""), page)
    canvas.click()
    wait_until(lambda: vizzu.click is not None, page)
    assert vizzu.click["categories"] == {"Name": "New"}


def test_vizzu_waits_for_matching_source(page):
    """Column metadata can arrive in a separate message before the data."""
    vizzu = Vizzu(DATA, config=CONFIG, duration=0, width=500, height=300)
    columns = pn.widgets.Button(label="Add column")
    data = pn.widgets.Button(label="Send data")

    def add_column(_):
        vizzu._columns = [*vizzu._columns, {"name": "Height", "type": "measure"}]
        vizzu.animate({"geometry": "circle"})

    columns.on_click(add_column)
    data.on_click(lambda _: vizzu.param.update(object={**DATA, "Height": [170] * len(DATA["Name"])}))
    messages, _ = serve_component(page, pn.Column(vizzu, columns, data))
    canvas = painted_canvas(page)
    before = canvas.screenshot()
    page.clock.install()
    page.get_by_role("button", name="Add column").click()
    page.wait_for_function("Bokeh.documents[0].roots()[0].children[0].data._columns.length === 3")
    page.clock.run_for(100)
    assert canvas.screenshot() == before
    page.get_by_role("button", name="Send data").click()
    wait_until(lambda: canvas.screenshot() != before, page)
    assert not any("Vizzu animation failed" in msg.text for msg in messages)


def test_vizzu_preset(page):
    data = {
        "Year": ["2020", "2020", "2021", "2021"],
        "Group": ["A", "B", "A", "B"],
        "Value": [10, 20, 15, 25],
    }
    vizzu = Vizzu(
        data,
        config={"preset": "stackedColumn", "x": "Year", "y": "Value", "stackedBy": "Group"},
        duration=150,
        height=300,
        width=500,
    )
    serve_component(page, vizzu)
    painted_canvas(page)


def test_vizzu_clear_preset(page):
    vizzu = Vizzu(DATA, config={"preset": "column", "x": "Name", "y": "Weight"}, duration=0, width=500, height=300)
    clear = pn.widgets.Button(label="Clear preset")
    clear.on_click(lambda _: vizzu.animate({"preset": None, "geometry": "circle"}))
    messages, _ = serve_component(page, pn.Column(vizzu, clear))
    canvas = painted_canvas(page)
    before = canvas.screenshot()
    page.get_by_role("button", name="Clear preset").click()
    wait_until(lambda: canvas.screenshot() != before, page)
    assert not any("Vizzu animation failed" in msg.text for msg in messages)


def test_vizzu_remove_and_restore(page):
    """Removing a view detaches the chart without breaking a later render."""
    vizzu = Vizzu(DATA, config=CONFIG, width=500, height=300)
    column = pn.Column(vizzu)
    toggle = pn.widgets.Toggle(label="Show chart", value=True)
    toggle.param.watch(lambda event: column.param.update(objects=[vizzu] if event.new else []), "value")
    serve_component(page, pn.Column(toggle, column))
    painted_canvas(page)
    page.get_by_text("Show chart").click()
    expect(page.locator("canvas")).to_have_count(0)
    page.get_by_text("Show chart").click()
    painted_canvas(page)


@pytest.mark.parametrize("code", [
    "target.tooltip = source.value",
    "target.data.tooltip = source.value",
    "target.setv({tooltip: source.value})",
    None,
])
def test_vizzu_jslink(page, code):
    class TooltipSwitch(pn.custom.JSComponent):
        value = param.Boolean()
        _esm = """
        export function render({model, el}) {
            const input = document.createElement('input')
            input.type = 'checkbox'
            input.onchange = () => { model.value = input.checked }
            el.append(input)
        }
        """

    vizzu = Vizzu(DATA, config=CONFIG, width=500, height=300)
    widget = TooltipSwitch()
    if code:
        widget.jslink(vizzu, code={"value": code})
    else:
        widget.jslink(vizzu, value="tooltip")
    vizzu.jscallback(tooltip="cb_obj.config = {...cb_obj.config, title: cb_obj.tooltip ? 'On' : 'Off'}")
    serve_component(page, pn.Column(widget, vizzu))
    painted_canvas(page)
    assert not page.evaluate("'value' in Bokeh.documents[0].roots()[0].children[0]")
    for title in ("On", "Off"):
        page.get_by_role("checkbox").click()
        expect(page.get_by_role("img", name=title, exact=True)).to_be_visible()
        wait_until(lambda title=title: vizzu.config["title"] == title, page)
        wait_until(lambda title=title: vizzu.tooltip == (title == "On"), page)


def test_vizzu_model_callback(page, document):
    vizzu = Vizzu(DATA, config=CONFIG, width=500, height=300)
    widget = pn.widgets.Checkbox(label="Show tooltips")
    widget.jslink(vizzu, code={"value": "target.setv({tooltip: source.active, name: 'Chart'})"})
    with resources.set_resource_mode("inline"):
        root = pn.Column(widget, vizzu).get_root(document)
    model = root.children[1]
    model._data_aliases.append("name")
    model.js_on_change("tooltip", CustomJS(code="""
        cb_obj.config = {...cb_obj.config, title: cb_obj.name + (cb_obj.data.tooltip ? ' enabled' : ' disabled')}
    """))
    page.set_content(file_html(root, INLINE))
    painted_canvas(page)
    page.get_by_role("checkbox").click()
    expect(page.get_by_role("img", name="Chart enabled")).to_be_visible()


def test_vizzu_controls(page):
    vizzu = Vizzu(DATA, config=CONFIG, width=500, height=300)
    serve_component(page, pn.Row(vizzu.controls(jslink=True), vizzu))
    painted_canvas(page)
    page.get_by_role("checkbox").click()
    wait_until(lambda: vizzu.tooltip, page)
