import asyncio

import numpy as np
import pytest

pytest.importorskip("playwright")

from bokeh.embed.bundle import extension_dirs
from playwright.sync_api import Error as PlaywrightError

from panel.io.resources import get_resource_mode
from panel.pane.deckgl import DeckGL, DeckGLLayerMessage
from panel.tests.util import serve_component, wait_until

from .test_deckgl import (
    _blue_pixels, _red_pixels, _require_webgl2, _serve_actions, _watch_errors,
)

pytestmark = pytest.mark.ui

PAYLOAD_SIZE = 4 * 1024 * 1024

# Records every message it receives, for messages Python sends unprompted.
LISTEN_LAYER_MODULE = """
export default function (imports) {
  const {CompositeLayer} = imports["@deck.gl/core"]
  const {ScatterplotLayer} = imports["@deck.gl/layers"]

  class ListenLayer extends CompositeLayer {
    initializeState() {
      const channel = this.context.userData.panelChannel(this.id)
      window.__channels = {...window.__channels, [this.id]: channel}
      const unsubscribe = channel.onMessage((msg, buffers) => {
        window.__received = [...(window.__received ?? []), {
          msg,
          count: buffers.length,
          isArrayBuffer: buffers[0] instanceof ArrayBuffer,
          length: buffers[0]?.byteLength,
          head: Array.from(new Float32Array(buffers[0]).slice(0, 3)),
        }]
      })
      this.setState({unsubscribe})
    }

    finalizeState(context) {
      this.state.unsubscribe?.()
      super.finalizeState(context)
    }

    renderLayers() {
      return new ScatterplotLayer(this.getSubLayerProps({
        id: "points",
        data: this.props.data,
        getPosition: (d) => d.p,
        getFillColor: [0, 0, 255],
        getRadius: 2000,
        radiusMinPixels: 25,
      }))
    }
  }
  ListenLayer.layerName = "ListenLayer"

  return {classes: {ListenLayer}}
}
"""

# Draws a blue disc, sends a patterned payload to Python on initialization
# and turns red once Python replies, recording what the reply carried.
ECHO_LAYER_MODULE = """
export default function (imports) {
  const {CompositeLayer, Layer} = imports["@deck.gl/core"]
  const {ScatterplotLayer} = imports["@deck.gl/layers"]

  class EchoLayer extends CompositeLayer {
    initializeState() {
      const channel = this.context.userData.panelChannel(this.id)
      const unsubscribe = channel.onMessage((msg, buffers) => {
        const bytes = new Uint8Array(buffers[0])
        let sum = 0
        for (let i = 0; i < bytes.length; i += 4096) {
          sum += bytes[i]
        }
        window.__echo = {
          msg,
          isArrayBuffer: buffers[0] instanceof ArrayBuffer,
          length: bytes.length,
          first: bytes[0],
          last: bytes[bytes.length - 1],
          sum,
        }
        this.setState({color: msg.color})
      })
      this.setState({unsubscribe, color: null})
      const payload = new Uint8Array(this.props.payloadSize)
      for (let i = 0; i < payload.length; i++) {
        payload[i] = i % 251
      }
      window.__isLayer = this instanceof Layer
      channel.send({kind: "ping", size: payload.length}, [payload])
    }

    finalizeState(context) {
      this.state.unsubscribe?.()
      super.finalizeState(context)
    }

    renderLayers() {
      const color = this.state.color ?? [0, 0, 255]
      return new ScatterplotLayer(this.getSubLayerProps({
        id: "points",
        data: this.props.data,
        getPosition: (d) => d.p,
        getFillColor: color,
        getRadius: 2000,
        radiusMinPixels: 25,
        updateTriggers: {getFillColor: color},
      }))
    }
  }
  EchoLayer.layerName = "EchoLayer"
  EchoLayer.defaultProps = {payloadSize: 1024}

  return {classes: {EchoLayer}}
}
"""

SPEC = {
    "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
    "mapStyle": None,
    "layers": [
        {
            "@@type": "EchoLayer",
            "id": "echo",
            "data": [{"p": [6.2, 46.03]}],
            "payloadSize": PAYLOAD_SIZE,
        }
    ],
}


LISTEN_SPEC = {
    "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
    "mapStyle": None,
    "layers": [{"@@type": "ListenLayer", "id": "selection", "data": [{"p": [6.2, 46.03]}]}],
}


@pytest.fixture
def echo_module(tmp_path):
    path = tmp_path / "echo_layer.js"
    path.write_text(ECHO_LAYER_MODULE, encoding="utf-8")
    yield path
    DeckGL.unregister_layer_module("echo")


def _shows_blue(page):
    # The container is replaced while the deck is rebuilt.
    try:
        return bool(_blue_pixels(page).any())
    except PlaywrightError:
        return False


def _expected_payload():
    return (np.arange(PAYLOAD_SIZE) % 251).astype(np.uint8)


def _echo_handler(received):
    async def handler(message: DeckGLLayerMessage):
        received.append(message)
        payload = np.frombuffer(message.buffers[0], dtype=np.uint8)
        # Replying after an await exercises a reply outside the handler call.
        await asyncio.sleep(0.05)
        message.reply({"color": [255, 0, 0], "size": int(payload.size)}, [payload[::-1]])
    return handler


def test_custom_layer_module_renders_and_round_trips_buffers(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module, layers=["EchoLayer"])
    received = []
    pane = DeckGL(SPEC, height=400, width=600)
    pane.on_layer_msg("echo", _echo_handler(received))
    errors = _watch_errors(page)

    serve_component(page, pane)
    _require_webgl2(page)

    wait_until(lambda: len(received) == 1, page, timeout=15000)
    message = received[0]
    assert message.layer == "echo"
    assert message.msg == {"kind": "ping", "size": PAYLOAD_SIZE}
    assert len(message.buffers) == 1
    np.testing.assert_array_equal(np.frombuffer(message.buffers[0], dtype=np.uint8), _expected_payload())

    wait_until(lambda: page.evaluate("() => window.__echo") is not None, page, timeout=15000)
    echo = page.evaluate("() => window.__echo")
    reversed_payload = _expected_payload()[::-1]
    assert echo["msg"] == {"color": [255, 0, 0], "size": PAYLOAD_SIZE}
    assert echo["isArrayBuffer"]
    assert echo["length"] == PAYLOAD_SIZE
    assert echo["first"] == reversed_payload[0]
    assert echo["last"] == reversed_payload[-1]
    assert echo["sum"] == int(reversed_payload[::4096].astype(int).sum())
    assert page.evaluate("() => window.__isLayer")

    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    assert not errors


def test_custom_layer_module_sent_as_binary_frames(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module)
    received = []
    pane = DeckGL(SPEC, height=400, width=600)
    pane.on_layer_msg("echo", _echo_handler(received))
    frames = []

    def on_ws(ws):
        ws.on("framesent", lambda payload: frames.append(("sent", type(payload).__name__, len(payload))))
        ws.on("framereceived", lambda payload: frames.append(("received", type(payload).__name__, len(payload))))

    page.on("websocket", on_ws)
    serve_component(page, pane)
    _require_webgl2(page)

    wait_until(lambda: page.evaluate("() => window.__echo") is not None, page, timeout=15000)
    large = [frame for frame in frames if frame[2] >= PAYLOAD_SIZE]
    # One raw binary frame each way, i.e. no base64 or JSON encoding of the bytes.
    assert ("sent", "bytes", PAYLOAD_SIZE) in large
    assert ("received", "bytes", PAYLOAD_SIZE) in large
    assert all(frame[2] < PAYLOAD_SIZE * 1.1 for frame in large)


def test_custom_layer_channel_in_interleaved_overlay(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module)
    received = []
    spec = {k: v for k, v in SPEC.items() if k != "mapStyle"}
    pane = DeckGL(spec, map_style="blank", interleaved=True, height=400, width=600)
    pane.on_layer_msg("echo", _echo_handler(received))
    errors = _watch_errors(page)
    serve_component(page, pane)
    _require_webgl2(page)

    wait_until(lambda: page.evaluate("() => window.__echo") is not None, page, timeout=15000)
    assert received[0].msg == {"kind": "ping", "size": PAYLOAD_SIZE}
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)
    assert not errors


def test_layer_module_instance_param_and_unknown_layer_ids(page, echo_module):
    received = []
    pane = DeckGL(SPEC, height=400, width=600, layer_modules={"echo": echo_module})
    pane.on_layer_msg("other", received.append)
    serve_component(page, pane)
    _require_webgl2(page)

    wait_until(lambda: _blue_pixels(page).any(), page, timeout=15000)
    page.wait_for_timeout(300)
    assert received == []


def test_layer_module_added_after_render_reconverts(page, echo_module):
    pane = DeckGL(SPEC, height=400, width=600)
    errors = _watch_errors(page)
    _serve_actions(page, pane, Add=lambda: pane.param.update(layer_modules={"echo": echo_module}))
    _require_webgl2(page)

    page.wait_for_timeout(500)
    assert not _shows_blue(page)

    page.get_by_role("button", name="Add", exact=True).click()
    wait_until(lambda: _shows_blue(page), page, timeout=15000)
    assert not [e for e in errors if "EchoLayer" not in e]


def test_layer_module_served_from_extension_dir(page, echo_module):
    extension_dirs["panel-deckgl-test-layers"] = echo_module.parent
    try:
        DeckGL.register_layer_module("echo", echo_module)
        pane = DeckGL(SPEC, height=400, width=600)
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        serve_component(page, pane)
        _require_webgl2(page)

        wait_until(lambda: _blue_pixels(page).any(), page, timeout=15000)
        assert any("static/extensions/panel-deckgl-test-layers/echo_layer.js" in url for url in requests), (requests, get_resource_mode())
    finally:
        del extension_dirs["panel-deckgl-test-layers"]


def test_layer_module_save_inline_offline(page, echo_module, tmp_path):
    DeckGL.register_layer_module("echo", echo_module)
    pane = DeckGL(SPEC, height=400, width=600)
    out = tmp_path / "custom_layer_inline.html"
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
    page.goto(out.as_uri())
    _require_webgl2(page)

    wait_until(lambda: _blue_pixels(page).any(), page, timeout=15000)
    assert external_requests == []
    assert not errors


def _deck_js(body):
    return f"""() => {{
      const find = (views) => {{
        for (const view of views) {{
          if (view.deckGL) {{ return view }}
          const child = find(view.child_views ?? [])
          if (child) {{ return child }}
        }}
      }}
      const view = find(Object.values(Bokeh.index))
      {body}
    }}"""


def test_layer_module_set_change_keeps_deck_and_camera(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module, layers=["EchoLayer"])
    red = {
        "@@type": "ScatterplotLayer",
        "id": "red",
        "data": [{"p": [6.2, 46.03]}],
        "getPosition": "@@=p",
        "getFillColor": [255, 0, 0],
        "getRadius": 2000,
        "radiusMinPixels": 25,
    }
    # Placed where the camera is moved to, away from initialViewState.
    echo = {"@@type": "EchoLayer", "id": "echo", "data": [{"p": [60.0, 10.0]}], "payloadSize": 16}
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [red],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_actions(
        page, pane,
        Move=lambda: pane.param.update(view_state={"latitude": 10.0, "longitude": 60.0, "zoom": 11}),
        Add=lambda: pane.param.update(object=dict(spec, layers=[red, echo])),
        Remove=lambda: pane.param.update(object=spec),
    )
    _require_webgl2(page)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)

    page.get_by_role("button", name="Move", exact=True).click()
    wait_until(lambda: not _red_pixels(page).any(), page, timeout=15000)
    page.evaluate(_deck_js("window.__deck = view.deckGL"))

    page.get_by_role("button", name="Add", exact=True).click()
    wait_until(lambda: _shows_blue(page), page, timeout=15000)
    assert not _red_pixels(page).any(), "camera reset after the module set changed"
    assert page.evaluate(_deck_js("return view.deckGL === window.__deck"))

    page.get_by_role("button", name="Remove", exact=True).click()
    wait_until(lambda: not _shows_blue(page), page, timeout=15000)
    assert not _red_pixels(page).any()
    assert page.evaluate(_deck_js("return view.deckGL === window.__deck"))



def test_new_initial_view_state_with_module_change_jumps_camera(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module, layers=["EchoLayer"])
    red = {
        "@@type": "ScatterplotLayer",
        "id": "red",
        "data": [{"p": [6.2, 46.03]}],
        "getPosition": "@@=p",
        "getFillColor": [255, 0, 0],
        "getRadius": 2000,
        "radiusMinPixels": 25,
    }
    echo = {"@@type": "EchoLayer", "id": "echo", "data": [{"p": [60.0, 10.0]}], "payloadSize": 16}
    spec = {
        "initialViewState": {"latitude": 46.03, "longitude": 6.2, "zoom": 11},
        "mapStyle": None,
        "layers": [red],
    }
    pane = DeckGL(spec, height=400, width=600)
    _serve_actions(page, pane, Move=lambda: pane.param.update(object={
        "initialViewState": {"latitude": 10.0, "longitude": 60.0, "zoom": 11},
        "mapStyle": None,
        "layers": [red, echo],
    }))
    _require_webgl2(page)
    wait_until(lambda: _red_pixels(page).any(), page, timeout=15000)

    # The new initialViewState arrives in the same update that loads a module.
    page.get_by_role("button", name="Move", exact=True).click()
    wait_until(lambda: _shows_blue(page), page, timeout=15000)
    page.wait_for_timeout(300)
    assert not _red_pixels(page).any(), "camera did not jump to the new initialViewState"


def test_rebuild_requested_while_module_loads_is_kept(page, echo_module):
    DeckGL.register_layer_module("echo", echo_module, layers=["EchoLayer"])
    spec = {k: v for k, v in SPEC.items() if k != "mapStyle"}
    pane = DeckGL(dict(spec, layers=[]), map_style="blank", height=400, width=600)
    _serve_actions(
        page, pane,
        Update=lambda: pane.param.update(object=dict(spec, layers=[dict(SPEC["layers"][0], payloadSize=16)]), interleaved=True),
    )
    _require_webgl2(page)
    wait_until(lambda: page.evaluate(_deck_js("return view.deckGL != null")), page, timeout=15000)
    assert not page.evaluate(_deck_js("return typeof view.deckGL.onAdd === 'function'"))

    page.get_by_role("button", name="Update", exact=True).click()
    wait_until(lambda: _shows_blue(page), page, timeout=15000)
    wait_until(
        lambda: page.evaluate(_deck_js("return typeof view.deckGL.onAdd === 'function'")),
        page,
        timeout=5000,
    )

@pytest.fixture
def listen_module(tmp_path):
    path = tmp_path / "listen_layer.js"
    path.write_text(LISTEN_LAYER_MODULE, encoding="utf-8")
    DeckGL.register_layer_module("listen", path, layers=["ListenLayer"])
    yield path
    DeckGL.unregister_layer_module("listen")


def test_python_pushes_binary_message_unprompted(page, listen_module):
    pane = DeckGL(LISTEN_SPEC, height=400, width=600)
    frames = []
    page.on("websocket", lambda ws: ws.on("framereceived", lambda payload: frames.append(payload)))
    _serve_actions(
        page, pane,
        Send=lambda: pane.send_layer_msg("selection", {"kind": "select"}, [np.arange(1_000_000, dtype=np.float32)]),
    )
    _require_webgl2(page)
    wait_until(lambda: page.evaluate("() => Boolean(window.__channels?.selection)"), page, timeout=15000)

    page.get_by_role("button", name="Send", exact=True).click()
    wait_until(lambda: page.evaluate("() => (window.__received ?? []).length") == 1, page, timeout=15000)
    assert page.evaluate("() => window.__received[0]") == {
        "msg": {"kind": "select"},
        "count": 1,
        "isArrayBuffer": True,
        "length": 4_000_000,
        "head": [0, 1, 2],
    }
    assert any(isinstance(frame, bytes) and len(frame) == 4_000_000 for frame in frames)


def test_browser_sends_typed_array_view_unprompted(page, listen_module):
    pane = DeckGL(LISTEN_SPEC, height=400, width=600)
    received = []
    pane.on_layer_msg("selection", received.append)
    serve_component(page, pane)
    _require_webgl2(page)
    wait_until(lambda: page.evaluate("() => Boolean(window.__channels?.selection)"), page, timeout=15000)

    # A subarray with a non-zero offset only sends the bytes it covers.
    page.evaluate(
        "() => window.__channels.selection.send({box: [1, 2, 3, 4]}, [new Float64Array([1.5, 2.5, 3.5]).subarray(1, 2)])"
    )
    wait_until(lambda: len(received) == 1, page, timeout=15000)
    assert received[0].msg == {"box": [1, 2, 3, 4]}
    assert np.frombuffer(received[0].buffers[0], dtype=np.float64).tolist() == [2.5]
