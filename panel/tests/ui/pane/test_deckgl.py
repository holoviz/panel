import io
import json

import numpy as np
import pytest

import panel as pn

pytest.importorskip("playwright")

from bokeh.resources import INLINE
from PIL import Image
from playwright.sync_api import expect

from panel.io.resources import CDN_DIST, set_resource_mode
from panel.io.save import file_html
from panel.pane.deckgl import DeckGL
from panel.tests.util import (
    CDN_DIST_PATTERN, serve_component, serve_local_dist, wait_until,
)

pytestmark = pytest.mark.ui


# Under software rendering, loading the bundle can outlast the first screenshot's timeout.
_DECKGL_LOAD_TIMEOUT = 60_000

_CARTO_STYLE = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"

_WEBGL_UNAVAILABLE = "This browser can't draw this map: WebGL is unavailable"

_SCATTER_SPEC = {
    "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
    "mapStyle": _CARTO_STYLE,
    "layers": [
        {
            "@@type": "ScatterplotLayer",
            "data": [{"p": [6.2, 46.03]}],
            "getPosition": "@@=p",
            "getFillColor": [255, 0, 0],
            "getRadius": 500,
        }
    ],
}

# The pane's WebGL2 probe gets a context on its first call, every later
# request gets null, simulating a browser whose GPU process refuses contexts.
_BROKEN_WEBGL = """
let webglCalls = 0
const getContext = HTMLCanvasElement.prototype.getContext
HTMLCanvasElement.prototype.getContext = function (kind, ...args) {
  if (String(kind).startsWith('webgl')) {
    return webglCalls++ === 0 ? {getExtension: () => null} : null
  }
  return getContext.call(this, kind, ...args)
}
"""

_COUNT_CONTEXTS = """
window._webglContexts = []
const getContext = HTMLCanvasElement.prototype.getContext
HTMLCanvasElement.prototype.getContext = function (kind, ...args) {
  const context = getContext.call(this, kind, ...args)
  if (String(kind).startsWith('webgl') && context != null && !window._webglContexts.includes(context)) {
    window._webglContexts.push(context)
  }
  return context
}
"""

_LIVE_CONTEXTS = "() => window._webglContexts.filter((gl) => !gl.isContextLost()).length"


def _open_inline(page, path):
    page.goto(path.as_uri(), timeout=_DECKGL_LOAD_TIMEOUT)
    page.locator(".deckgl canvas").first.wait_for(timeout=_DECKGL_LOAD_TIMEOUT)


def _serve_deckgl(page, app):
    serve_component(page, app, wait=False)
    page.locator(".deckgl canvas, .deckgl-unavailable").first.wait_for(timeout=_DECKGL_LOAD_TIMEOUT)


def _serve_actions(page, pane, **actions):
    buttons = []
    for label, action in actions.items():
        button = pn.widgets.Button(label=label)
        button.on_click(lambda event, action=action: action())
        buttons.append(button)
    _serve_deckgl(page, pn.Column(pane, pn.Row(*buttons)))


def _red_pixels(page):
    png = page.locator(".deckgl").screenshot()
    img = np.array(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    return (img[..., 0] > 200) & (img[..., 1] < 60) & (img[..., 2] < 60)


def _blue_pixels(page):
    png = page.locator(".deckgl").screenshot()
    img = np.array(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    return (img[..., 0] < 60) & (img[..., 1] < 60) & (img[..., 2] > 200)


@pytest.mark.webgl
def test_deckgl_private_subclass(page):
    class _DeckGLPane(DeckGL):
        pass

    pane = _DeckGLPane(dict(_SCATTER_SPEC, mapStyle=None), width=300, height=300)
    _serve_deckgl(page, pane)
    wait_until(lambda: _red_pixels(page).any(), page)


@pytest.mark.webgl
def test_deckgl_path_layer_equal_length_paths_issue_3953(page):
    records = [
        {"coordinates": [[6.0 + 0.1 * i, 46.0], [6.0 + 0.1 * i, 46.05], [6.05 + 0.1 * i, 46.05]]}
        for i in range(4)
    ]
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "PathLayer",
                "data": records,
                "getPath": "@@=coordinates",
                "getColor": [255, 0, 0],
                "getWidth": 20,
                "widthMinPixels": 4,
            }
        ],
    }
    pane = DeckGL(spec, height=500, width=800)

    _serve_deckgl(page, pane)

    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    red = _red_pixels(page)
    # Each path turns a right angle; flattened coordinates draw only diagonals.
    assert red.sum(axis=1).max() > 100
    assert red.sum(axis=0).max() > 150


@pytest.mark.parametrize("layer", ["PathLayer", "PolygonLayer"])
@pytest.mark.webgl
def test_deckgl_numpy_geometry_update(page, layer):
    """NumPy paths and rings must retain their corners on the wire (#9522)."""
    def square(offset):
        corners = np.array([[-2., -2.], [2., -2.], [2., 2.], [-2., 2.], [-2., -2.]])
        return corners + [offset, 0]

    def spec(offset):
        geometry = square(offset)
        if layer == "PathLayer":
            props = {"getPath": "@@=points", "getColor": [255, 0, 0], "widthMinPixels": 5}
        else:
            props = {"getPolygon": "@@=points || []", "getFillColor": [255, 0, 0], "stroked": False}
        return {
            "initialViewState": {"latitude": 0, "longitude": 0, "zoom": 4},
            "layers": [{"@@type": layer, "data": [{"points": geometry}], **props}],
        }

    errors = _watch_errors(page)
    pane = DeckGL(spec(-5), width=600, height=300)
    _serve_actions(
        page, pane,
        Move=lambda: pane.param.update(object=spec(5)),
        Stream=lambda: pane.stream([{"points": square(-5)}, {"points": square(-5)}], rollover=2),
        Patch=lambda: pane.patch({"points": [(0, square(5)), (1, square(5))]}),
        Slice=lambda: pane.patch({"points": [(slice(0, 2), [None, square(-5)])]}),
    )

    def square_on(side):
        red = _red_pixels(page)
        assert not errors
        left, right = np.hsplit(red, 2)
        square, empty = (left, right) if side == "left" else (right, left)
        assert not empty.any()
        assert square.sum(axis=0).max() > 80
        assert square.sum(axis=1).max() > 80
        assert bool(square[150, 185 if side == "left" else 115]) == (layer == "PolygonLayer")

    wait_until(lambda: square_on("left"), page, timeout=15000)
    for action, side in [("Move", "right"), ("Stream", "left"), ("Patch", "right"), ("Slice", "left")]:
        page.get_by_role("button", name=action).click()
        wait_until(lambda side=side: square_on(side), page, timeout=15000)


def _basemap_center(page):
    return page.evaluate("""() => {
      const find = (views) => {
        for (const view of views) {
          if (view.deckGL) { return view }
          const child = find(view.child_views ?? [])
          if (child) { return child }
        }
      }
      const map = find(Object.values(Bokeh.index))?._map
      if (map == null) { return null }
      const {lng, lat} = map.getCenter()
      return [lng, lat, map.getZoom()]
    }""")


def _stub_basemap_style(page):
    page.route(
        _CARTO_STYLE,
        lambda route: route.fulfill(
            content_type="application/json",
            body=json.dumps({"version": 8, "sources": {}, "layers": []}),
        ),
    )


def _basemap_spec(longitude, latitude, zoom):
    return {
        "initialViewState": {"longitude": longitude, "latitude": latitude, "zoom": zoom},
        "mapStyle": _CARTO_STYLE,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "data": [{"p": [longitude, latitude]}],
                "getPosition": "@@=p",
                "getRadius": 1000,
            }
        ],
    }


@pytest.mark.webgl
def test_deckgl_basemap_starts_at_initial_view_state(page):
    _stub_basemap_style(page)
    pane = DeckGL(_basemap_spec(-100, 40, 3), height=400, width=600)

    _serve_deckgl(page, pane)

    wait_until(lambda: _basemap_center(page) == pytest.approx([-100, 40, 3]), page)


@pytest.mark.webgl
def test_deckgl_saved_camera_keeps_finite_bounds(page):
    _stub_basemap_style(page)
    bounds = [[5, 45], [7, 47]]
    saved = {**_SCATTER_SPEC["initialViewState"], "maxBounds": bounds}
    pane = DeckGL(_basemap_spec(-100, 40, 3), view_state=saved)
    _serve_deckgl(page, pane)

    wait_until(lambda: _basemap_center(page) == pytest.approx([6.2, 46.03, 11]), page)
    wait_until(lambda: "nw" in pane.view_state, page)
    assert pane.view_state["maxBounds"] == bounds


@pytest.mark.webgl
def test_deckgl_saved_camera_survives_layer_update(page):
    _stub_basemap_style(page)
    spec = _basemap_spec(-100, 40, 11)
    layer = dict(_SCATTER_SPEC["layers"][0])
    spec["layers"] = [layer]
    pane = DeckGL(spec, view_state={"longitude": 6.2, "latitude": 46.03})

    def recolor():
        layer["getFillColor"] = [0, 0, 255]
        pane.param.trigger("object")

    _serve_actions(page, pane, Recolor=recolor)
    wait_until(lambda: _red_pixels(page).any(), page)
    page.get_by_role("button", name="Recolor").click()
    wait_until(lambda: _blue_pixels(page).any(), page)
    assert _basemap_center(page) == pytest.approx([6.2, 46.03, 11])


@pytest.mark.webgl
def test_deckgl_current_camera_survives_rebuild(page):
    _stub_basemap_style(page)
    spec = dict(_SCATTER_SPEC, initialViewState={"longitude": -100, "latitude": 40, "zoom": 3})
    pane = DeckGL(spec)
    _serve_actions(
        page, pane,
        Move=lambda: pane.param.update(view_state=_SCATTER_SPEC["initialViewState"]),
        Style=lambda: pane.param.update(map_style="blank"),
        Tooltips=lambda: pane.param.update(tooltips=False),
        Interleave=lambda: pane.param.update(interleaved=True),
    )
    wait_until(lambda: _basemap_center(page) == pytest.approx([-100, 40, 3]), page)
    page.get_by_role("button", name="Move").click()
    wait_until(lambda: _red_pixels(page).any(), page)
    for action in ("Style", "Tooltips", "Interleave"):
        previous = page.locator(".deckgl").element_handle()
        page.get_by_role("button", name=action).click()
        previous.wait_for_element_state("hidden")
        assert _basemap_center(page) == pytest.approx([6.2, 46.03, 11])
        wait_until(lambda: _red_pixels(page).any(), page)


@pytest.mark.webgl
def test_deckgl_controls_keep_camera_on_layer(page):
    _stub_basemap_style(page)
    pane = DeckGL(_SCATTER_SPEC)
    _serve_deckgl(page, pn.Row(pane.controls(), pane))

    wait_until(lambda: "nw" in pane.view_state, page)
    json.dumps(pane.view_state, allow_nan=False)
    wait_until(lambda: _red_pixels(page).any(), page)
    assert _basemap_center(page) == pytest.approx([6.2, 46.03, 11])


@pytest.mark.webgl
def test_deckgl_restore_json_view_state(page):
    _stub_basemap_style(page)
    pane = DeckGL(_SCATTER_SPEC)
    save = pn.widgets.Button(label="Save and move")
    restore = pn.widgets.Button(label="Restore")
    save.jscallback(args={"map": pane}, clicks="""
        const state = {...map.view_state, maxBounds: [[-Infinity, -90], [Infinity, 90]]}
        window.saved = JSON.stringify(state)
        map.view_state = {longitude: -100, latitude: 40, zoom: 3}
    """)
    restore.jscallback(args={"map": pane}, clicks="map.view_state = JSON.parse(window.saved)")
    _serve_deckgl(page, pn.Column(pane, save, restore))

    wait_until(lambda: "nw" in pane.view_state, page)
    json.dumps(pane.view_state, allow_nan=False)
    page.get_by_role("button", name="Save and move").click()
    wait_until(lambda: _basemap_center(page) == pytest.approx([-100, 40, 3]), page)
    page.get_by_role("button", name="Restore").click()
    wait_until(lambda: _red_pixels(page).any(), page)
    assert _basemap_center(page) == pytest.approx([6.2, 46.03, 11])


@pytest.mark.webgl
def test_deckgl_basemap_follows_initial_view_state_update(page):
    _stub_basemap_style(page)
    pane = DeckGL(_basemap_spec(-100, 40, 3), height=400, width=600)

    _serve_actions(page, pane, Move=lambda: pane.param.update(object=_basemap_spec(-120, 37, 6)))

    wait_until(lambda: _basemap_center(page) == pytest.approx([-100, 40, 3]), page)

    page.get_by_role("button", name="Move", exact=True).click()

    wait_until(lambda: _basemap_center(page) == pytest.approx([-120, 37, 6]), page)


def _watch_errors(page):
    errors = []
    page.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


def _assert_unavailable_message(page, errors):
    message = page.locator(".deckgl-unavailable")
    expect(message).to_have_text(_WEBGL_UNAVAILABLE)
    expect(message).to_have_attribute("role", "status")
    assert page.locator(".deckgl canvas").count() == 0
    assert not errors


def test_deckgl_without_webgl_shows_message(browser_type, browser_type_launch_args):
    if browser_type.name != "chromium":
        pytest.skip("Only Chromium can be launched with WebGL disabled")
    args = [*browser_type_launch_args.get("args", []), "--disable-webgl", "--disable-gpu"]
    browser = browser_type.launch(**{**browser_type_launch_args, "args": args})
    try:
        page = browser.new_page()
        _stub_basemap_style(page)
        errors = _watch_errors(page)
        pane = DeckGL(_SCATTER_SPEC, height=400, width=600)
        _serve_actions(
            page, pane,
            Move=lambda: pane.param.update(object=dict(_SCATTER_SPEC, initialViewState={"latitude": 47, "longitude": 7, "zoom": 9})),
        )
        assert not page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')")
        _assert_unavailable_message(page, errors)

        page.get_by_role("button", name="Move", exact=True).click()
        page.wait_for_function("Bokeh.documents[0].roots()[0].children[0].data.initialViewState.zoom === 9")
        _assert_unavailable_message(page, errors)
        assert page.locator(".deckgl-unavailable").count() == 1
    finally:
        browser.close()


@pytest.mark.parametrize("map_style", [None, _CARTO_STYLE], ids=["no-basemap", "carto"])
def test_deckgl_device_failure_shows_message(page, map_style):
    page.add_init_script(_BROKEN_WEBGL)
    _stub_basemap_style(page)
    errors = _watch_errors(page)
    pane = DeckGL(dict(_SCATTER_SPEC, mapStyle=map_style), height=400, width=600)
    _serve_actions(
        page, pane,
        Move=lambda: pane.param.update(object=dict(pane.object, initialViewState={"latitude": 47, "longitude": 7, "zoom": 9})),
    )
    _assert_unavailable_message(page, errors)

    page.get_by_role("button", name="Move", exact=True).click()
    page.wait_for_function("Bokeh.documents[0].roots()[0].children[0].data.initialViewState.zoom === 9")
    _assert_unavailable_message(page, errors)


@pytest.mark.webgl
def test_deckgl_rerender_releases_webgl_contexts(page):
    page.add_init_script(_COUNT_CONTEXTS)
    _stub_basemap_style(page)
    pane = DeckGL(_SCATTER_SPEC, height=400, width=600)
    updates = iter(range(20))
    _serve_actions(page, pane, Change=lambda: pane.param.update(tooltips={"text": str(next(updates))}))
    expect(page.locator(".deckgl canvas")).to_have_count(2)
    page.wait_for_timeout(500)
    live = page.evaluate(_LIVE_CONTEXTS)

    for _ in range(20):
        with page.expect_request_finished(lambda request: request.url == _CARTO_STYLE):
            page.get_by_role("button", name="Change", exact=True).click()
    page.wait_for_timeout(500)
    expect(page.locator(".deckgl canvas")).to_have_count(2)
    assert page.evaluate("() => window._webglContexts.length") >= live + 40
    assert page.evaluate(_LIVE_CONTEXTS) <= live


@pytest.mark.webgl
def test_deckgl_offline_renders_without_cdn(page):
    external_requests = []

    def block_external(route):
        url = route.request.url
        if not url.startswith(("http://localhost", "http://127.0.0.1", "data:", "blob:")):
            external_requests.append(url)
            route.abort()
        else:
            route.continue_()

    page.route("**/*", block_external)
    errors = _watch_errors(page)

    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "data": [{"p": [6.2, 46.03]}],
                "getPosition": "@@=p",
                "getFillColor": [255, 0, 0],
                "getRadius": 1000,
                "radiusMinPixels": 15,
            }
        ],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_deckgl(page, pane)

    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    assert external_requests == []
    assert not errors


@pytest.mark.webgl
def test_deckgl_on_click_picks_object(page):
    events = []
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "id": "points",
                "data": [{"p": [6.2, 46.03], "name": "Geneva Target"}],
                "getPosition": "@@=p",
                "getFillColor": [255, 0, 0],
                "getRadius": 5000,
                "radiusMinPixels": 40,
                "pickable": True,
            }
        ],
    }
    pane = DeckGL(spec, height=400, width=600, on_click=events.append)
    errors = _watch_errors(page)

    _serve_deckgl(page, pane)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)

    box = page.locator(".deckgl").bounding_box()
    assert box is not None

    # deck.gl ignores a click if a stalled page handles the press and release too far apart
    def click():
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_timeout(500)
        return len(events) > 0

    wait_until(click, page, timeout=10000)
    event = events[-1]
    assert event.layer == "points"
    assert event.index == 0
    assert event.object["name"] == "Geneva Target"
    assert pane.click_state == {
        "layer": "points", "index": 0, "coordinate": event.coordinate, "lngLat": event.coordinate,
    }
    assert not errors


@pytest.mark.parametrize(
    ("tooltips", "expected"),
    [
        ({"points": {"text": "{properties.label}: {name}, {name}"}}, "{name}: A$&B, A$&B"),
        ({0: {"text": "City: {name}"}}, "City: A$&B"),
        ({0: False}, None),
        ({"points": {"text": "By id"}, 0: False}, "By id"),
        ({"removed": {"text": "{name}"}}, None),
        ({"points": {"style": {"color": "red"}}}, None),
    ],
    ids=["layer-id", "layer-index", "disabled-index", "id-before-index", "unmatched", "style-only"],
)
@pytest.mark.webgl
def test_deckgl_per_layer_tooltip_and_hover_state(page, tooltips, expected):
    errors = _watch_errors(page)
    point = {"p": [6.2, 46.03], "name": "A$&B", "properties": {"label": "{name}"}}
    layer = dict(_SCATTER_SPEC["layers"][0], id="points", pickable=True, data=[point])
    pane = DeckGL(dict(_SCATTER_SPEC, layers=[layer], mapStyle=None), tooltips=tooltips)
    _serve_deckgl(page, pane)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    page.locator(".deckgl").hover()
    wait_until(lambda: pane.hover_state.get("layer") == "points", page)
    assert pane.hover_state["index"] == 0
    assert pane.hover_state["coordinate"] == pane.hover_state["lngLat"]
    tooltip = page.locator(".deck-tooltip")
    if expected is None:
        expect(tooltip).to_be_hidden()
    else:
        expect(tooltip).to_have_text(expected)
    assert not errors


@pytest.mark.parametrize(("key", "hovered"), [(0, "0"), ("0", "points")], ids=["index", "layer-id"])
@pytest.mark.webgl
def test_deckgl_tooltip_index_and_numeric_layer_id_are_distinct(page, key, hovered):
    """Index 0 is the first layer, while '0' is the layer with that id."""
    layer = _SCATTER_SPEC["layers"][0]
    layers = [dict(layer, id=id, pickable=id == hovered) for id in ("points", "0")]
    pane = DeckGL(dict(_SCATTER_SPEC, layers=layers, mapStyle=None), tooltips={key: {"text": "Tooltip"}})
    _serve_deckgl(page, pane)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    page.locator(".deckgl").hover()
    wait_until(lambda: pane.hover_state.get("layer") == hovered, page)
    expect(page.locator(".deck-tooltip")).to_be_hidden()


@pytest.mark.parametrize("interleaved", [False, True])
@pytest.mark.webgl
def test_deckgl_remove_releases_contexts_and_pending_hover(page, interleaved):
    errors = _watch_errors(page)
    page.add_init_script(_COUNT_CONTEXTS)
    page.add_init_script("""
      const schedule = window.setTimeout
      const cancel = window.clearTimeout
      window.hoverTimers = new Set()
      window.setTimeout = (fn, delay, ...args) => {
        const timer = schedule(fn, delay, ...args)
        if (delay === 60013) window.hoverTimers.add(timer)
        return timer
      }
      window.clearTimeout = (timer) => {
        window.hoverTimers.delete(timer)
        cancel(timer)
      }
    """)
    pane = DeckGL(_SCATTER_SPEC, map_style="blank", throttle={"hover": 60013}, interleaved=interleaved)
    remove = pn.widgets.Button(label="Remove")
    layout = pn.Column(remove, pane)
    remove.on_click(lambda _: layout.remove(pane))
    _serve_deckgl(page, layout)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    page.locator(".deckgl").evaluate("""el => {
      window._webglContexts = window._webglContexts.filter(gl => el.contains(gl.canvas))
    }""")
    assert page.evaluate(_LIVE_CONTEXTS) == (1 if interleaved else 2)
    page.locator(".deckgl").hover()
    page.wait_for_function("() => window.hoverTimers.size > 0")
    page.get_by_role("button", name="Remove").click()
    expect(page.locator(".deckgl")).to_have_count(0)
    assert page.evaluate(_LIVE_CONTEXTS) == 0
    assert page.evaluate("() => window.hoverTimers.size") == 0
    assert not errors


@pytest.mark.webgl
def test_deckgl_camera_fly_to_fit_bounds_and_writable_view_state(page):
    errors = _watch_errors(page)
    spec = {
        "initialViewState": {"longitude": -100, "latitude": 40, "zoom": 3},
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "data": [{"p": [-100, 40]}],
                "getPosition": "@@=p",
                "getRadius": 1000,
            }
        ],
    }
    pane = DeckGL(spec, map_style="blank", height=400, width=600)
    _serve_actions(
        page, pane,
        Move=lambda: pane.param.update(view_state={"longitude": -122.4, "latitude": 37.77, "zoom": 10}),
        Fly=lambda: pane.fly_to(2.35, 48.85, zoom=8, duration=150),
        Fit=lambda: pane.fit_bounds([6.0, 46.0, 6.4, 46.2], padding=20, duration=0),
    )

    wait_until(lambda: _basemap_center(page) == pytest.approx([-100, 40, 3], abs=1e-2), page)

    # Writable view_state moves the camera and basemap directly.
    page.get_by_role("button", name="Move", exact=True).click()
    wait_until(lambda: _basemap_center(page) == pytest.approx([-122.4, 37.77, 10], abs=1e-2), page)

    # fly_to animates the camera and updates view_state.
    page.get_by_role("button", name="Fly", exact=True).click()
    wait_until(lambda: _basemap_center(page) == pytest.approx([2.35, 48.85, 8], abs=0.1), page, timeout=10000)
    wait_until(
        lambda: pane.view_state.get("longitude") is not None
        and abs(pane.view_state["longitude"] - 2.35) < 0.2,
        page,
        timeout=10000,
    )

    # fit_bounds frames the requested geographic box.
    page.get_by_role("button", name="Fit", exact=True).click()
    wait_until(
        lambda: _basemap_center(page) is not None
        and abs(_basemap_center(page)[0] - 6.2) < 0.1
        and abs(_basemap_center(page)[1] - 46.1) < 0.1,
        page,
        timeout=10000,
    )
    assert not errors


@pytest.mark.webgl
def test_deckgl_interleaved_maplibre_overlay(page):
    errors = _watch_errors(page)
    spec = {
        "initialViewState": {"longitude": 6.2, "latitude": 46.03, "zoom": 11},
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "id": "interleaved-pts",
                "data": [{"p": [6.2, 46.03]}],
                "getPosition": "@@=p",
                "getFillColor": [255, 0, 0],
                "getRadius": 2000,
                "radiusMinPixels": 20,
            }
        ],
    }
    pane = DeckGL(spec, map_style="blank", interleaved=True, height=400, width=600)
    _serve_actions(page, pane, Fly=lambda: pane.fly_to(7.0, 47.0, zoom=9, duration=0))

    # Interleaved mode shares MapLibre's single WebGL canvas.
    expect(page.locator(".deckgl canvas")).to_have_count(1)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)

    page.get_by_role("button", name="Fly", exact=True).click()
    wait_until(lambda: _basemap_center(page) == pytest.approx([7.0, 47.0, 9], abs=1e-2), page)
    wait_until(
        lambda: pane.view_state.get("longitude") is not None
        and abs(pane.view_state["longitude"] - 7.0) < 0.1,
        page,
        timeout=10000,
    )
    assert not errors


@pytest.mark.webgl
def test_deckgl_stream_and_patch_updates_canvas(page):
    errors = _watch_errors(page)
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "id": "live-pts",
                "data": [{"p": [0.0, 0.0], "color": [0, 255, 0]}],
                "getPosition": "@@=p",
                "getFillColor": "@@=color",
                "getRadius": 2000,
                "radiusMinPixels": 25,
            }
        ],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_actions(
        page, pane,
        Stream=lambda: pane.stream({"p": [[6.2, 46.03]], "color": [[255, 0, 0]]}, layer="live-pts"),
        Patch=lambda: pane.patch({"color": [(1, [0, 0, 255])]}, layer="live-pts"),
    )
    expect(page.locator(".deckgl canvas")).to_have_count(1)
    page.wait_for_timeout(500)
    assert not _red_pixels(page).any()

    # Stream a red point into view.
    page.get_by_role("button", name="Stream", exact=True).click()
    wait_until(lambda: _red_pixels(page).any(), page, timeout=10000)

    # Patch the streamed point's color from red to blue.
    page.get_by_role("button", name="Patch", exact=True).click()
    wait_until(lambda: _blue_pixels(page).any() and not _red_pixels(page).any(), page, timeout=10000)
    assert not errors


@pytest.mark.webgl
def test_deckgl_binary_attributes_render(page):
    errors = _watch_errors(page)
    positions = np.array([[6.2, 46.03]], dtype=np.float32)
    colors = np.array([[255, 0, 0, 255]], dtype=np.uint8)
    radii = np.array([2000.0], dtype=np.float32)

    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "data": {
                    "length": 1,
                    "attributes": {
                        "getPosition": {"value": positions, "size": 2},
                        "getFillColor": {"value": colors, "size": 4},
                        "getRadius": {"value": radii, "size": 1},
                    },
                },
                "radiusMinPixels": 25,
            }
        ],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_actions(page, pane, Stream=lambda: pane.stream([{
        "getPosition": [6.25, 46.03], "getFillColor": [0, 0, 255, 255], "getRadius": 500,
    }]))

    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    page.get_by_role("button", name="Stream").click()
    wait_until(lambda: _blue_pixels(page).any(), page)
    assert _red_pixels(page).any()
    assert not errors


@pytest.mark.webgl
def test_deckgl_numpy_image_render(page):
    errors = _watch_errors(page)
    image = np.zeros((2, 3, 3), dtype=np.uint8)
    image[0] = [255, 0, 0]
    image[1] = [0, 0, 255]

    layer = {"@@type": "BitmapLayer", "bounds": [6.1, 46, 6.3, 46.06], "image": image}
    pane = DeckGL({
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [layer],
    }, height=400, width=600)

    def flip():
        layer["image"] = np.repeat(image[::-1], 2, axis=1)
        pane.param.trigger("object")

    _serve_actions(page, pane, Flip=flip)

    def red_above_blue():
        red, blue = _red_pixels(page), _blue_pixels(page)
        if not (red.any() and blue.any()):
            return None
        return bool(np.nonzero(red)[0].mean() < np.nonzero(blue)[0].mean())

    wait_until(lambda: red_above_blue() is True, page, timeout=15000)
    page.get_by_role("button", name="Flip").click()
    wait_until(lambda: red_above_blue() is False, page)
    assert not errors


@pytest.mark.webgl
def test_deckgl_geodataframe_and_polars_render(page):
    gpd = pytest.importorskip("geopandas")
    pl = pytest.importorskip("polars")
    from shapely.geometry import Polygon

    errors = _watch_errors(page)
    poly = Polygon([(6.15, 46.01), (6.19, 46.01), (6.19, 46.05), (6.15, 46.05)])
    gdf = gpd.GeoDataFrame({"name": ["Zone"]}, geometry=[poly], crs="EPSG:4326")
    pl_df = pl.DataFrame({"lng": [6.23], "lat": [46.03]})

    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "GeoJsonLayer",
                "data": gdf,
                "filled": True,
                "getFillColor": [255, 0, 0, 255],
            },
            {
                "@@type": "ScatterplotLayer",
                "data": pl_df,
                "getPosition": "@@=[lng, lat]",
                "getFillColor": [0, 0, 255],
                "getRadius": 1500,
                "radiusMinPixels": 20,
            },
        ],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_deckgl(page, pane)

    wait_until(lambda: _red_pixels(page).any() and _blue_pixels(page).any(), page, timeout=15000)
    assert not errors


@pytest.mark.webgl
def test_deckgl_js_callbacks(page):
    """The JSON editor and callbacks can still address the old model properties."""
    layer = dict(_SCATTER_SPEC["layers"][0], id="points", pickable=True)
    pane = DeckGL(dict(_SCATTER_SPEC, layers=[layer], mapStyle=None, controller=True))
    pane.jscallback(click_state="window.pick = [cb_obj.click_state.layer, cb_obj.clickState.index]")
    pane.jscallback(hover_state="window.hovered = [cb_obj.hover_state.layer, cb_obj.hoverState.index]")
    pane.jscallback(view_state="window.camera = [cb_obj.view_state.zoom, cb_obj.viewState.zoom]")
    toggle = pn.widgets.Toggle(label="Edit")
    toggle.jslink(pane, code={"value": """
        window.spec = [target.data.spec.controller, target.data_sources.length, target.tooltip]
        target.setv({tooltip: false})
        target.initialViewState = {...target.initialViewState, zoom: 10}
        target.layers = [{...target.layers[0], getFillColor: [0, 0, 255]}]
    """})
    errors = _watch_errors(page)
    _serve_deckgl(page, pn.Column(pane, toggle))
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    canvas = page.locator(".deckgl")
    canvas.hover()
    page.wait_for_function("window.hovered?.[0] === 'points'")
    canvas.click()
    page.wait_for_function("window.pick?.[0] === 'points'")
    assert page.evaluate("window.pick") == page.evaluate("window.hovered") == ["points", 0]
    page.mouse.wheel(0, -200)
    page.wait_for_function("window.camera?.[0] > 11 && window.camera[0] === window.camera[1]")
    page.get_by_text("Edit", exact=True).click()
    wait_until(lambda: _blue_pixels(page).any(), page, timeout=15000)
    assert page.evaluate("window.spec") == [True, 1, True]
    assert page.evaluate("Bokeh.documents[0].roots()[0].children[0].tooltip") is False
    assert not errors


@pytest.mark.webgl
def test_deckgl_both_packages(page):
    external = pytest.importorskip("panel_deckgl")
    spec = dict(_SCATTER_SPEC, mapStyle=None)
    builtin = DeckGL(spec, width=320, height=250)
    other = external.DeckGL(spec, width=320, height=250)
    errors = _watch_errors(page)
    _serve_deckgl(page, pn.Row(builtin, other))
    maps = page.locator(".deckgl")
    expect(maps).to_have_count(2)
    for i in range(2):
        maps.nth(i).click()
    wait_until(lambda: bool(builtin.click_state and other.click_state), page)
    assert not errors


@pytest.mark.parametrize("mode", ["inline", "cdn"])
@pytest.mark.webgl
def test_deckgl_maplibre_workers_and_css(page, document, tmp_path, mode):
    """An inline style can render local GeoJSON through a MapLibre worker offline."""
    point = {"type": "Point", "coordinates": [0, 0]}
    style = {
        "version": 8,
        "sources": {"local": {"type": "geojson", "data": {"type": "Feature", "geometry": point, "properties": {}}}},
        "layers": [{"id": "dot", "type": "circle", "source": "local",
                    "paint": {"circle-radius": 40, "circle-color": "red"}}],
    }
    pane = DeckGL(
        {"layers": []}, view_state={"latitude": 0, "longitude": 0, "zoom": 3},
        map_style=style, width=160, height=128,
    )
    errors = _watch_errors(page)
    if mode == "cdn":
        with set_resource_mode("cdn"):
            model = pane.get_root(document)
        page.route("**/*", lambda route: route.abort())
        page.route(CDN_DIST_PATTERN, serve_local_dist)
        with page.expect_response(f"{CDN_DIST}deckgl.bundle.css", timeout=_DECKGL_LOAD_TIMEOUT) as css:
            page.set_content(file_html(model, INLINE), timeout=_DECKGL_LOAD_TIMEOUT)
        assert css.value.ok
    else:
        out = tmp_path / "map.html"
        pane.save(str(out), resources="inline")
        page.context.set_offline(True)
        _open_inline(page, out)
    expect(page.locator(".maplibregl-canvas")).to_have_css("position", "absolute", timeout=_DECKGL_LOAD_TIMEOUT)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    assert not errors


@pytest.mark.webgl
def test_deckgl_save_inline_offline(page, tmp_path):
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [
            {
                "@@type": "ScatterplotLayer",
                "data": [{"p": [6.2, 46.03]}],
                "getPosition": "@@=p",
                "getFillColor": [255, 0, 0],
                "getRadius": 2000,
                "radiusMinPixels": 25,
            }
        ],
    }
    pane = DeckGL(spec, height=400, width=600)
    out = tmp_path / "deckgl_inline.html"
    pane.save(str(out), resources="inline")

    external_requests = []

    def block_external(route):
        url = route.request.url
        if not url.startswith(("file://", "data:", "blob:")):
            external_requests.append(url)
            route.abort()
        else:
            route.continue_()

    page.route("**/*", block_external)
    errors = _watch_errors(page)
    _open_inline(page, out)

    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    assert external_requests == []
    assert not errors
