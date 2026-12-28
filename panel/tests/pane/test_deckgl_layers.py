import asyncio
import os

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bokeh.embed.bundle import extension_dirs

from panel._extensions.deckgl.pane import (
    _from_wire_buffer, _layer_module_spec, _to_wire_buffer,
)
from panel.io.resources import CDN_DIST, set_resource_mode
from panel.models.esm import DataEvent, ESMEvent
from panel.pane.deckgl import DeckGL, DeckGLLayerMessage

MODULE_SOURCE = "export default function (imports) { return {classes: {}} }\n"

SPEC = {"layers": [{"@@type": "EchoLayer", "id": "echo", "data": [{"a": 1}]}]}


@pytest.fixture
def module_file(tmp_path):
    path = tmp_path / "echo_layer.js"
    path.write_text(MODULE_SOURCE, encoding="utf-8")
    yield path
    for name in list(DeckGL.layer_module_registry):
        if name.startswith("test-"):
            DeckGL.unregister_layer_module(name)


def _names(model):
    return [spec["name"] for spec in model.data._layer_modules]


def test_register_url_module(document, comm):
    DeckGL.register_layer_module("test-url", "https://example.com/layers.js")
    try:
        model = DeckGL({"layers": []}).get_root(document, comm=comm)
        assert model.data._layer_modules == [
            {"name": "test-url", "url": "https://example.com/layers.js", "key": "https://example.com/layers.js"}
        ]
    finally:
        DeckGL.unregister_layer_module("test-url")
    assert "test-url" not in DeckGL.layer_module_registry


def test_register_path_module_is_inlined(document, comm, module_file):
    DeckGL.register_layer_module("test-path", module_file)
    assert DeckGL.layer_module_registry["test-path"] == module_file.absolute()
    model = DeckGL({"layers": []}).get_root(document, comm=comm)
    (spec,) = model.data._layer_modules
    assert spec["name"] == "test-path"
    assert spec["source"] == MODULE_SOURCE
    assert "url" not in spec
    assert spec["key"].startswith("test-path:")


def test_register_string_path_module(module_file):
    DeckGL.register_layer_module("test-str", str(module_file))
    assert DeckGL.layer_module_registry["test-str"] == module_file.absolute()


def test_register_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        DeckGL.register_layer_module("test-missing", tmp_path / "missing.js")
    assert "test-missing" not in DeckGL.layer_module_registry


def test_module_key_changes_with_source(module_file):
    key = _layer_module_spec("test", module_file, None)["key"]
    module_file.write_text(MODULE_SOURCE + "// changed\n", encoding="utf-8")
    # Ensure a different mtime on filesystems with coarse timestamps.
    stat = module_file.stat()
    os.utime(module_file, (stat.st_atime, stat.st_mtime + 5))
    assert _layer_module_spec("test", module_file, None)["key"] != key


def test_layers_filter_only_loads_used_modules(document, comm, module_file):
    DeckGL.register_layer_module("test-echo", module_file, layers=["EchoLayer"])
    unused = DeckGL({"layers": [{"@@type": "ScatterplotLayer"}]})
    assert _names(unused.get_root(document, comm=comm)) == []

    used = DeckGL(SPEC)
    model = used.get_root(document, comm=comm)
    assert _names(model) == ["test-echo"]

    used.object = {"layers": []}
    assert _names(model) == []

    # Nested @@type values, e.g. extensions, are found too.
    used.object = {"layers": [{"@@type": "ScatterplotLayer", "extensions": [{"@@type": "EchoLayer"}]}]}
    assert _names(model) == ["test-echo"]


def test_layers_filter_ignores_data(document, comm, module_file):
    DeckGL.register_layer_module("test-echo", module_file, layers=["EchoLayer"])
    pane = DeckGL({"layers": [{"@@type": "GeoJsonLayer", "data": {"@@type": "EchoLayer"}}]})
    assert _names(pane.get_root(document, comm=comm)) == []


def test_instance_layer_modules(document, comm, module_file):
    DeckGL.register_layer_module("test-shared", "https://example.com/shared.js")
    pane = DeckGL({"layers": []}, layer_modules={"test-own": module_file})
    model = pane.get_root(document, comm=comm)
    assert _names(model) == ["test-shared", "test-own"]

    pane.layer_modules = {"test-shared": "https://example.com/override.js"}
    assert model.data._layer_modules == [
        {"name": "test-shared", "url": "https://example.com/override.js", "key": "https://example.com/override.js"}
    ]
    assert "layer_modules" not in model.data.properties()


def test_extension_dir_module_served_by_url(module_file):
    extension_dirs["panel-deckgl-test"] = module_file.parent
    try:
        server_doc = SimpleNamespace(session_context=SimpleNamespace(server_context=object()))
        spec = _layer_module_spec("test", module_file, server_doc)
        assert spec["url"].startswith("./static/extensions/panel-deckgl-test/echo_layer.js?v=")
        assert spec["key"] == spec["url"]
        assert "source" not in spec

        # Without a server the module is inlined.
        assert _layer_module_spec("test", module_file, None)["source"] == MODULE_SOURCE
    finally:
        del extension_dirs["panel-deckgl-test"]


@pytest.fixture
def jupyter_endpoint(monkeypatch):
    import panel.io.resources as resources

    monkeypatch.setenv("PANEL_INLINE", "false")
    monkeypatch.setattr(resources, "NOTEBOOK_RESOURCES", True)
    monkeypatch.setattr(resources, "jupyter_endpoint_available", lambda: True)
    monkeypatch.setattr(resources, "jupyter_endpoint_root", lambda: "http://localhost:8888/panel-preview/")


@pytest.fixture
def dist_package(tmp_path, monkeypatch):
    """A package laid out the way Panel's Jupyter server extension expects."""
    package = tmp_path / "site" / "pdg_test_layers"
    (package / "dist").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    module = package / "dist" / "echo_layer.js"
    module.write_text(MODULE_SOURCE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    extension_dirs["pdg-test-layers"] = package / "dist"
    yield module
    del extension_dirs["pdg-test-layers"]
    for name in list(DeckGL.layer_module_registry):
        if name.startswith("test-"):
            DeckGL.unregister_layer_module(name)


def test_jupyter_url_for_conventional_dist(jupyter_endpoint, dist_package):
    spec = _layer_module_spec("test", dist_package, None)
    assert spec["url"].startswith(
        "http://localhost:8888/panel-preview/static/extensions/pdg-test-layers/echo_layer.js?v="
    )
    assert "source" not in spec


def test_jupyter_inlines_unresolvable_extension_dir(jupyter_endpoint, module_file):
    # The Jupyter server can't see extension dirs that don't follow the
    # <package>/dist convention, so the module has to be inlined.
    extension_dirs["panel-deckgl-test"] = module_file.parent
    try:
        assert _layer_module_spec("test", module_file, None)["source"] == MODULE_SOURCE
    finally:
        del extension_dirs["panel-deckgl-test"]


def test_inline_save_inlines_extension_module(jupyter_endpoint, dist_package, tmp_path):
    DeckGL.register_layer_module("test-echo", dist_package)
    out = tmp_path / "out.html"
    DeckGL({"layers": []}).save(str(out), resources="inline")
    html = out.read_text(encoding="utf-8")
    assert "static/extensions/pdg-test-layers" not in html
    assert "return {classes: {}}" in html


def test_register_layers_string(document, comm, module_file):
    DeckGL.register_layer_module("test-echo", module_file, layers="EchoLayer")
    model = DeckGL(SPEC).get_root(document, comm=comm)
    assert _names(model) == ["test-echo"]


@pytest.mark.parametrize("buffer", [
    b"\x01\x02\x03\x04",
    bytearray(b"\x01\x02\x03\x04"),
    memoryview(b"\x01\x02\x03\x04"),
    np.array([1, 2, 3, 4], dtype=np.uint8),
])
def test_to_wire_buffer_bytes_like(buffer):
    wire = _to_wire_buffer(buffer)
    assert isinstance(wire, (bytes, np.ndarray))
    assert bytes(wire) == b"\x01\x02\x03\x04"


def test_to_wire_buffer_arrays():
    array = np.arange(12, dtype=np.float32).reshape(3, 4)
    wire = _to_wire_buffer(array)
    assert wire.dtype == np.uint8 and wire.ndim == 1
    assert np.shares_memory(wire, array)
    np.testing.assert_array_equal(np.frombuffer(wire, dtype=np.float32), array.ravel())

    strided = array[:, ::2]
    np.testing.assert_array_equal(
        np.frombuffer(_to_wire_buffer(strided), dtype=np.float32), strided.ravel()
    )

    with pytest.raises(TypeError, match="bytes-like"):
        _to_wire_buffer("text")


def test_from_wire_buffer():
    assert _from_wire_buffer(b"abc") == b"abc"
    view = _from_wire_buffer(np.array([1, 2], dtype=np.uint16))
    assert isinstance(view, memoryview) and view.nbytes == 4


def _layer_event(model, layer="echo", msg=None, buffers=()):
    return DataEvent(model=model, data={"type": "layer_msg", "layer": layer, "msg": msg, "buffers": list(buffers)})


def test_layer_msg_dispatch(document, comm):
    received, other, raw = [], [], []
    pane = DeckGL({"layers": []})
    pane.on_layer_msg("echo", received.append)
    pane.on_layer_msg("other", other.append)
    pane.on_msg(raw.append)
    model = pane.get_root(document, comm=comm)

    pane._process_event(_layer_event(model, msg={"kind": "ping"}, buffers=[b"\x00\x01", b"\x02"]))

    assert other == [] and raw == []
    (message,) = received
    assert isinstance(message, DeckGLLayerMessage)
    assert message.layer == "echo"
    assert message.msg == {"kind": "ping"}
    assert [bytes(b) for b in message.buffers] == [b"\x00\x01", b"\x02"]
    assert all(isinstance(b, memoryview) for b in message.buffers)
    assert "buffers=[2, 1]" in repr(message)

    pane._process_event(_layer_event(model, layer="unknown"))
    assert len(received) == 1


def test_layer_msg_does_not_affect_click_messages(document, comm):
    clicks = []
    pane = DeckGL({"layers": []}, on_click=clicks.append)
    model = pane.get_root(document, comm=comm)
    pane._process_event(DataEvent(model=model, data={"type": "click", "coordinate": [0, 0]}))
    assert len(clicks) == 1


def test_remove_layer_msg_callback(document, comm):
    first, second = [], []
    pane = DeckGL({"layers": []})
    pane.on_layer_msg("echo", first.append)
    pane.on_layer_msg("echo", second.append)
    model = pane.get_root(document, comm=comm)

    pane.remove_layer_msg_callback("echo", first.append)
    pane._process_event(_layer_event(model))
    assert (len(first), len(second)) == (0, 1)

    pane.remove_layer_msg_callback("echo")
    pane._process_event(_layer_event(model))
    assert (len(first), len(second)) == (0, 1)


def _capture_events(monkeypatch, doc):
    sent = []
    monkeypatch.setattr(doc.callbacks, "send_event", sent.append)
    return sent


def test_reply_goes_to_originating_view(document, comm, monkeypatch):
    pane = DeckGL({"layers": []})
    pane.on_layer_msg("echo", lambda message: message.reply({"ok": True}, [b"\x05\x06"]))
    first = pane.get_root(document, comm=comm)
    second = pane.get_root(document, comm=comm)
    sent = _capture_events(monkeypatch, document)

    pane._process_event(_layer_event(second, msg={"kind": "ping"}))

    (event,) = sent
    assert isinstance(event, ESMEvent)
    assert event.model is second
    assert event.data["type"] == "layer_msg"
    assert event.data["layer"] == "echo"
    assert event.data["msg"] == {"ok": True}
    assert [bytes(b) for b in event.data["buffers"]] == [b"\x05\x06"]

    sent.clear()
    pane.send_layer_msg("echo", {"broadcast": True}, [np.zeros(4, dtype=np.float32)])
    assert {id(e.model) for e in sent} == {id(first), id(second)}
    assert all(e.data["buffers"][0].nbytes == 16 for e in sent)


async def test_async_handler_replies(document, comm, monkeypatch):
    pane = DeckGL({"layers": []})
    done = asyncio.Event()

    async def handler(message):
        await asyncio.sleep(0.01)
        message.reply({"size": message.buffers[0].nbytes})
        done.set()

    pane.on_layer_msg("echo", handler)
    model = pane.get_root(document, comm=comm)
    sent = _capture_events(monkeypatch, document)

    pane._process_event(_layer_event(model, buffers=[bytes(1024)]))
    await asyncio.wait_for(done.wait(), 5)

    (event,) = sent
    assert event.data["msg"] == {"size": 1024}


def test_send_layer_msg_without_views_is_noop():
    DeckGL({"layers": []}).send_layer_msg("echo", {"a": 1}, [b"x"])


def test_layer_module_spec_url_string_not_a_file():
    spec = _layer_module_spec("test", "layers/echo.js", None)
    assert spec == {"name": "test", "url": "layers/echo.js", "key": "layers/echo.js"}
    assert not Path("layers/echo.js").exists()


def test_cdn_mode_inlines_layer_module_file(document, comm, module_file):
    DeckGL.register_layer_module("test-cdn-file", module_file)
    DeckGL.register_layer_module("test-cdn-url", "https://example.com/layers.js")
    try:
        with set_resource_mode('cdn'):
            model = DeckGL(SPEC).get_root(document, comm=comm)
    finally:
        DeckGL.unregister_layer_module("test-cdn-url")
    assert model.esm == f"{CDN_DIST}deckgl.bundle.js"
    specs = {spec["name"]: spec for spec in model.data._layer_modules}
    assert specs["test-cdn-file"]["source"] == MODULE_SOURCE
    assert specs["test-cdn-url"]["url"] == "https://example.com/layers.js"


def test_save_cdn_inlines_layer_module(tmp_path, module_file):
    DeckGL.register_layer_module("test-cdn-save", module_file)
    out = tmp_path / "cdn.html"
    DeckGL(SPEC).save(str(out), resources="cdn")
    html = out.read_text(encoding="utf-8")
    assert CDN_DIST in html
    assert "return {classes: {}}" in html


def test_server_serves_extension_layer_module(server_document, dist_package):
    DeckGL.register_layer_module("test-cdn-served", dist_package)
    model = DeckGL(SPEC).get_root(server_document)
    (spec,) = model.data._layer_modules
    assert spec["url"].startswith("./static/extensions/pdg-test-layers/echo_layer.js?v=")
