import param
import pytest

pytest.importorskip("playwright")

from bokeh.models import Button as BkButton, CustomJS
from playwright.sync_api import expect

from panel.custom import AnyWidgetComponent, Child
from panel.layout import Column, Row, Tabs
from panel.pane import Bokeh, Markdown
from panel.tests.util import serve_component, wait_until

pytestmark = [pytest.mark.ui, pytest.mark.usefixtures('esm_modules')]


@pytest.fixture(scope="module", autouse=True)
def set_expect_timeout():
    timeout = expect._timeout
    expect.set_options(timeout=30_000)
    try:
        yield
    finally:
        expect.set_options(timeout=timeout)


def mark_command(fn):
    fn._anywidget_command = True
    return fn


def test_anywidget_binary_roundtrip_and_send_forms(page):
    class BinaryWidget(AnyWidgetComponent):
        _esm = """
        export default {
          initialize({ model }) {
            const initBuf = new Uint8Array([9, 8, 7]).buffer
            model.send({ from: "initialize" }, undefined, [initBuf])
          },
          render({ model, el }) {
            const out = document.createElement("pre")
            out.id = "received"
            const received = []
            model.on("msg:custom", (content, buffers) => {
              const ok = Array.isArray(buffers) && buffers.every((b) => b instanceof DataView)
              received.push({
                content,
                ok,
                bytes: buffers.map((dv) => Array.from(new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength))),
              })
              out.textContent = JSON.stringify(received)
            })

            const btn = document.createElement("button")
            btn.id = "send-btn"
            btn.onclick = () => {
              const backing = new Uint8Array([10, 11, 12, 13, 14, 15, 16, 17])
              const slicedTyped = new Uint8Array(backing.buffer, 3, 4)
              const slicedView = new DataView(backing.buffer, 1, 3)
              const rawBuf = new Uint8Array([99, 100]).buffer
              const frame = document.createElement("iframe")
              document.body.append(frame)
              const foreign = new frame.contentWindow.Uint8Array([1, 2, 3])
              model.send({ from: "render-plain" })
              model.send({ from: "render-3arg" }, undefined, [rawBuf, slicedTyped, slicedView])
              model.send({ from: "iframe" }, undefined, [foreign.buffer, foreign])
              model.send({ from: "render-2arg" }, { buffers: [slicedTyped] })
            }
            el.append(btn, out)
          },
        }
        """

    comp = BinaryWidget()
    received = []
    comp.on_msg(lambda event: received.append((event.data, event.buffers)))

    serve_component(page, comp)

    wait_until(lambda: received == [({"from": "initialize"}, [b"\x09\x08\x07"])], page)

    page.locator("#send-btn").click()

    wait_until(lambda: len(received) == 5, page)
    assert received[1:] == [
        ({"from": "render-plain"}, []),
        ({"from": "render-3arg"}, [bytes([99, 100]), bytes([13, 14, 15, 16]), bytes([11, 12, 13])]),
        ({"from": "iframe"}, [b"\x01\x02\x03", b"\x01\x02\x03"]),
        ({"from": "render-2arg"}, [bytes([13, 14, 15, 16])]),
    ]

    comp.send({"reply": "plain"})
    comp.send({"reply": "bin"}, buffers=[b"\x01\x02", memoryview(b"\x00\x0a\x0b\x0c\x00")[1:4]])

    expect(page.locator("#received")).to_have_text(
        '[{"content":{"reply":"plain"},"ok":true,"bytes":[]},'
        '{"content":{"reply":"bin"},"ok":true,"bytes":[[1,2],[10,11,12]]}]'
    )


def test_anywidget_initialize_msg_two_views_and_view_removal(page):
    class SharedMsgWidget(AnyWidgetComponent):
        _esm = """
        export default {
          initialize({ model }) {
            window.__init_msgs = []
            model.on("msg:custom", (content, buffers) => {
              window.__init_msgs.push([content, buffers.length])
            })
          },
          render({ model, el }) {
            window.__render_msgs = window.__render_msgs || []
            const idx = window.__view_seq = (window.__view_seq || 0) + 1
            const box = document.createElement("div")
            box.className = "aw-view"
            box.textContent = `view-${idx}`
            model.on("msg:custom", (content) => {
              window.__render_msgs.push([idx, content])
            })
            el.append(box)
          },
        }
        """

    comp = SharedMsgWidget()
    layout = Row(Column(comp), Column(comp))

    serve_component(page, layout)
    expect(page.locator(".aw-view")).to_have_count(2)

    comp.send({"seq": 1}, buffers=[b"ab"])

    wait_until(lambda: page.evaluate("window.__render_msgs.length") == 2, page)
    assert page.evaluate("window.__init_msgs") == [[{"seq": 1}, 1]]
    assert sorted(page.evaluate("window.__render_msgs")) == [[1, {"seq": 1}], [2, {"seq": 1}]]

    # Remove only one view on the browser side by replacing one Column while keeping the model alive.
    layout[1] = Markdown("gone")
    expect(page.locator(".aw-view")).to_have_count(1)

    comp.send({"seq": 2})
    wait_until(lambda: page.evaluate("window.__init_msgs") == [[{"seq": 1}, 1], [{"seq": 2}, 0]], page)
    assert len(page.evaluate("window.__render_msgs")) == 3


def test_anywidget_initialize_without_view_and_destroy_cleanup(page):
    class HeadlessWidget(AnyWidgetComponent):
        value = param.Integer(default=0)

        _esm = """
        export default {
          initialize({ model, signal }) {
            window.__headless_msgs = []
            window.__headless_changes = []
            window.__headless_aborted = false
            window.__headless_cleaned = false
            signal.addEventListener("abort", () => { window.__headless_aborted = true })
            model.on("msg:custom", (msg, bufs) => {
              window.__headless_msgs.push([msg, bufs.length])
            })
            model.on("change:value", () => {
              window.__headless_changes.push(model.get("value"))
            })
            return () => { window.__headless_cleaned = true }
          },
          render({ el }) {
            window.__headless_rendered = true
            el.textContent = "should not render"
          },
        }
        """

    comp = HeadlessWidget()

    from panel.io.state import state

    def served_app():
        doc = state.curdoc
        model = comp.get_root(doc)
        # Attach the Bokeh model via CustomJS args so it initializes in the
        # browser with no view at all.
        host = BkButton(label="host")
        host.js_on_click(CustomJS(args={"w": model}, code=""))
        return Bokeh(host)

    serve_component(page, served_app)
    expect(page.locator("button")).to_have_text("host")

    wait_until(lambda: page.evaluate("Array.isArray(window.__headless_msgs)"), page)
    assert page.evaluate("window.__headless_rendered === undefined")

    # Test change:<name> and msg:custom with zero views.
    comp.value = 5
    wait_until(lambda: page.evaluate("window.__headless_changes") == [5], page)

    model_id = next(iter(comp._models.values()))[0].ref['id']
    comp.send({"hello": True}, buffers=[b"*"])
    wait_until(lambda: page.evaluate("window.__headless_msgs") == [[{"hello": True}, 1]], page)

    # Destroying the model must abort signal, run cleanup, and disconnect watchers.
    page.evaluate(f"""() => {{
      window.__model = Bokeh.documents[0].get_model_by_id('{model_id}')
      window.__model.destroy()
    }}""")
    wait_until(lambda: page.evaluate("window.__headless_cleaned === true"), page)
    assert page.evaluate("window.__headless_aborted === true")

    comp.send("gone")
    comp.value = 9
    page.wait_for_function("window.__model.data.value === 9")
    assert page.evaluate("window.__headless_changes") == [5]
    assert page.evaluate("window.__headless_msgs") == [[{"hello": True}, 1]]


def test_anywidget_early_messages_queued_while_esm_held_back(page):
    class SlowEsmWidget(AnyWidgetComponent):
        _importmap = {
            "imports": {
                "slow-dep": "https://panel-test.invalid/slow-anywidget-dep.js",
            }
        }
        _esm = """
        import { READY } from "slow-dep"
        export default {
          initialize({ model }) {
            window.__early_init = []
            model.on("msg:custom", (content, buffers) => {
              window.__early_init.push({
                ready: READY,
                content,
                bytes: buffers.map((dv) => Array.from(new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength))),
              })
            })
          },
          render({ model, el }) {
            window.__early_renders = window.__early_renders || []
            const idx = window.__early_renders.length
            const log = []
            window.__early_renders.push(log)
            model.on("msg:custom", (content, buffers) => {
              log.push({
                content,
                bytes: buffers.map((dv) => Array.from(new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength))),
              })
            })
            const div = document.createElement("div")
            div.className = "slow-ready"
            div.textContent = `view-${idx}`
            el.append(div)
          },
        }
        """

    comp = SlowEsmWidget()
    layout = Column(comp)
    held = []

    def hold_dep(route):
        held.append(route)

    page.route("**/slow-anywidget-dep.js", hold_dep)
    serve_component(page, layout, wait=False)

    # Wait until the browser has created the model and started fetching the ESM dep.
    wait_until(lambda: len(held) == 1, page)
    model_id = next(iter(comp._models.values()))[0].ref['id']

    comp.send({"seq": 1}, buffers=[b"\x01\x02"])
    comp.send({"seq": 2})

    wait_until(
        lambda: page.evaluate(f"Bokeh.documents[0].get_model_by_id('{model_id}')._pending_msgs?.length") == 2,
        page,
    )

    held[0].fulfill(body="export const READY = true;", content_type="application/javascript")
    expect(page.locator(".slow-ready")).to_have_text("view-0")

    expected_init = [
        {"ready": True, "content": {"seq": 1}, "bytes": [[1, 2]]},
        {"ready": True, "content": {"seq": 2}, "bytes": []},
    ]
    expected_render = [
        {"content": {"seq": 1}, "bytes": [[1, 2]]},
        {"content": {"seq": 2}, "bytes": []},
    ]
    wait_until(lambda: page.evaluate("window.__early_renders[0].length") == 2, page)
    assert page.evaluate("window.__early_init") == expected_init
    assert page.evaluate("window.__early_renders[0]") == expected_render
    # Queue must be dropped after the first render.
    assert page.evaluate(f"Bokeh.documents[0].get_model_by_id('{model_id}')._pending_msgs === null")

    # A second view added later must not receive the old queued messages.
    layout.append(Column(comp))
    expect(page.locator(".slow-ready")).to_have_count(2)
    assert page.evaluate("window.__early_renders[1]") == []


def test_anywidget_early_queue_is_bounded(page):
    class BoundedWidget(AnyWidgetComponent):
        _importmap = {
            "imports": {
                "bounded-dep": "https://panel-test.invalid/bounded-dep.js",
            }
        }
        _esm = """
        import { OK } from "bounded-dep"
        export default {
          render({ model, el }) {
            window.__bounded = []
            model.on("msg:custom", (content) => window.__bounded.push(content.i))
            const d = document.createElement("div")
            d.className = "bounded-ready"
            d.textContent = String(OK)
            el.append(d)
          },
        }
        """

    comp = BoundedWidget()
    held = []
    page.route("**/bounded-dep.js", lambda route: held.append(route))
    serve_component(page, comp, wait=False)

    wait_until(lambda: len(held) == 1, page)
    model_id = next(iter(comp._models.values()))[0].ref['id']

    for i in range(70):
        comp.send({"i": i})

    wait_until(
        lambda: page.evaluate(f"Bokeh.documents[0].get_model_by_id('{model_id}')._pending_msgs?.at(-1)?.content.i") == 69,
        page,
    )
    assert page.evaluate(f"Bokeh.documents[0].get_model_by_id('{model_id}')._pending_msgs.length") == 64

    held[0].fulfill(body="export const OK = true;", content_type="application/javascript")
    expect(page.locator(".bounded-ready")).to_have_text("true")
    wait_until(lambda: page.evaluate("window.__bounded.length") == 64, page)
    assert page.evaluate("window.__bounded") == list(range(6, 70))


def test_anywidget_change_coalescing_and_backbone_on_off(page):
    class ChangeWidget(AnyWidgetComponent):
        a = param.Integer(default=0)
        b = param.Integer(default=0)

        _esm = """
        export default {
          render({ model, el }) {
            window.__state = { change: 0, multi: [], msg: 0 }
            const onChange = () => { window.__state.change += 1 }
            const onMulti = () => { window.__state.multi.push([model.get("a"), model.get("b")]) }
            const onMsg = () => { window.__state.msg += 1 }
            model.on("change", onChange)
            model.on("change:a change:b", onMulti)
            model.on("msg:custom", onMsg)

            const mkBtn = (id, fn) => {
              const b = document.createElement("button")
              b.id = id
              b.onclick = fn
              el.append(b)
            }
            mkBtn("save-two", () => {
              model.set("a", 1)
              model.set("b", 2)
              model.save_changes()
            })
            mkBtn("off-a", () => model.off("change:a"))
            mkBtn("off-msg", () => model.off("msg:custom"))
            mkBtn("off-all", () => model.off())
          },
        }
        """

    comp = ChangeWidget()
    serve_component(page, comp)
    expect(page.locator("#save-two")).to_have_count(1)

    # Single save_changes updating two properties -> generic "change" fires once.
    page.locator("#save-two").click()
    wait_until(lambda: comp.a == 1 and comp.b == 2, page)
    assert page.evaluate("window.__state.change") == 1
    assert len(page.evaluate("window.__state.multi")) == 2

    # Batched update from Python updating two properties -> generic "change" fires once.
    comp.param.update(a=3, b=4)
    wait_until(lambda: page.evaluate("window.__state.change") == 2, page)
    assert len(page.evaluate("window.__state.multi")) == 4

    # off("change:a") without callback removes only change:a; change:b still fires.
    page.locator("#off-a").click()
    comp.a = 5
    wait_until(lambda: page.evaluate("window.__state.change") == 3, page)
    assert len(page.evaluate("window.__state.multi")) == 4
    comp.b = 6
    wait_until(lambda: len(page.evaluate("window.__state.multi")) == 5, page)
    assert page.evaluate("window.__state.change") == 4

    # off("msg:custom") without callback removes msg:custom handlers.
    comp.send({"ping": 1})
    wait_until(lambda: page.evaluate("window.__state.msg") == 1, page)
    page.locator("#off-msg").click()
    comp.send({"ping": 2})
    comp.b = 7
    wait_until(lambda: page.evaluate("window.__state.change") == 5, page)
    assert page.evaluate("window.__state.msg") == 1

    # off() without args removes all remaining handlers.
    page.locator("#off-all").click()
    comp.param.update(a=8, b=9)
    wait_until(
        lambda: page.evaluate(
            f"Bokeh.documents[0].get_model_by_id('{next(iter(comp._models.values()))[0].ref['id']}').data.a"
        ) == 8,
        page,
    )
    assert page.evaluate("window.__state.change") == 5
    assert len(page.evaluate("window.__state.multi")) == 6


def test_anywidget_render_cleanup_async_signal_and_handler_removal(page):
    class CleanupWidget(AnyWidgetComponent):
        value = param.Integer(default=0)
        mode = param.String(default="sync")

        _esm = """
        export default {
          render({ model, el, signal }) {
            const mode = model.get("mode")
            window.__cleanup = { aborted: false, done: false, changes: 0, msgs: 0 }
            signal.addEventListener("abort", () => { window.__cleanup.aborted = true })
            model.on("change:value", () => { window.__cleanup.changes += 1 })
            model.on("change", () => { window.__cleanup.changes += 10 })
            model.on("msg:custom", () => { window.__cleanup.msgs += 1 })
            const h = document.createElement("h1")
            h.textContent = mode
            el.append(h)
            if (mode === "sync") {
              return () => { window.__cleanup.done = true }
            }
            if (mode === "async") {
              return async () => {
                await Promise.resolve()
                window.__cleanup.done = true
              }
            }
          },
        }
        """

    page_errors = []
    page.on("pageerror", lambda err: page_errors.append(err))
    for mode in ("sync", "async", "none"):
        comp = CleanupWidget(mode=mode)
        layout = Column(comp)
        serve_component(page, layout)
        expect(page.locator("h1")).to_have_text(mode)

        model_id = next(iter(comp._models.values()))[0].ref['id']
        layout[0] = Markdown("replaced")
        expect(page.locator(".markdown")).to_have_text("replaced")

        wait_until(lambda: page.evaluate("window.__cleanup.aborted === true"), page)
        if mode in ("sync", "async"):
            wait_until(lambda: page.evaluate("window.__cleanup.done === true"), page)
        else:
            assert page.evaluate("window.__cleanup.done === false")
        assert page.evaluate(f"""() => {{
          const m = Bokeh.documents[0].get_model_by_id('{model_id}')
          return !m || (m.handlers['msg:custom'].size === 0 && m.handlers.change.size === 0)
        }}""")
        assert page_errors == []


def test_anywidget_invoke_success_error_and_abort(page):
    class InvokeWidget(AnyWidgetComponent):
        @mark_command
        def echo(self, msg, buffers):
            return {"got": msg, "n": len(buffers)}, [b[::-1] for b in buffers]

        @mark_command
        def explode(self, msg, buffers):
            raise ValueError("command boom")

        _esm = """
        export default {
          async initialize({ experimental }) {
            const [res, bufs] = await experimental.invoke("echo", { init: true }, {
              buffers: [new Uint8Array([1, 2, 3])],
            })
            window.__init_invoke = {
              res,
              buf: Array.from(new Uint8Array(bufs[0].buffer, bufs[0].byteOffset, bufs[0].byteLength)),
            }
          },
          render({ el, experimental }) {
            const out = document.createElement("pre")
            out.id = "out"
            const btn = document.createElement("button")
            btn.id = "run"
            btn.onclick = async () => {
              const results = {}
              const backing = new Uint8Array([0, 10, 20, 30, 40])
              const slice = new Uint8Array(backing.buffer, 1, 3)
              const [res, bufs] = await experimental.invoke("echo", { render: 1 }, { buffers: [slice] })
              results.ok = {
                res,
                buf: Array.from(new Uint8Array(bufs[0].buffer, bufs[0].byteOffset, bufs[0].byteLength)),
              }
              try {
                await experimental.invoke("explode", {})
              } catch (e) {
                results.error = e.message
              }
              const preAborted = new AbortController()
              preAborted.abort(new Error("already aborted"))
              try {
                await experimental.invoke("echo", {}, { signal: preAborted.signal })
              } catch (e) {
                results.preAborted = e.message
              }
              const liveCtrl = new AbortController()
              const slowPromise = experimental.invoke("echo", {}, { signal: liveCtrl.signal })
              liveCtrl.abort(new Error("cancelled"))
              try {
                await slowPromise
              } catch (e) {
                results.aborted = e.message
              }
              out.textContent = JSON.stringify(results)
            }
            el.append(btn, out)
          },
        }
        """

    comp = InvokeWidget()
    serve_component(page, comp)

    wait_until(lambda: page.evaluate("window.__init_invoke != null"), page)
    assert page.evaluate("window.__init_invoke") == {
        "res": {"got": {"init": True}, "n": 1},
        "buf": [3, 2, 1],
    }

    page.locator("#run").click()
    expect(page.locator("#out")).not_to_be_empty()
    results = page.locator("#out").evaluate("(el) => JSON.parse(el.textContent)")
    assert results == {
        "ok": {"res": {"got": {"render": 1}, "n": 1}, "buf": [30, 20, 10]},
        "error": "Command 'explode' failed.",
        "preAborted": "already aborted",
        "aborted": "cancelled",
    }


def test_anywidget_invoke_answers_only_the_page_that_asked(page):
    class EchoWidget(AnyWidgetComponent):
        @mark_command
        def echo(self, msg, buffers):
            return msg, [b"abc"]

        _esm = """
        export default {
          render({ model, el, experimental }) {
            window.__msgs = []
            model.on("msg:custom", (msg) => window.__msgs.push(msg.kind))
            window.__ask = async () => (await experimental.invoke("echo", "hello"))[0]
          },
        }
        """

    comp = EchoWidget()
    _, port = serve_component(page, comp)
    page.wait_for_function("window.__ask !== undefined")
    other = page.context.new_page()
    other.goto(f"http://localhost:{port}")
    other.wait_for_function("window.__ask !== undefined")

    assert page.evaluate("window.__ask()") == "hello"
    comp.send({"kind": "broadcast"})
    for p, kinds in ((page, ["anywidget-command-response", "broadcast"]), (other, ["broadcast"])):
        p.wait_for_function("window.__msgs.includes('broadcast')")
        assert p.evaluate("window.__msgs") == kinds


def test_anywidget_async_render_receives_messages_in_order(page):
    class AsyncWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async initialize({ model }) {
            window.__order = { init: [], render: [] }
            model.on("msg:custom", ({ seq }) => window.__order.init.push(seq))
            await new Promise((resolve) => { window.__finish_init = resolve })
          },
          async render({ model, el }) {
            model.on("msg:custom", ({ seq }) => window.__order.render.push(seq))
            await new Promise((resolve) => { window.__finish_render = resolve })
            el.append(Object.assign(document.createElement("h1"), { textContent: "done" }))
          },
        }
        """

    comp = AsyncWidget()
    serve_component(page, Column(comp, Markdown("sibling")))

    # A pending initialize holds back its own render only.
    expect(page.locator(".markdown")).to_have_text("sibling")
    comp.send({"seq": 1})
    wait_until(lambda: page.evaluate("window.__order.init") == [1], page)
    assert page.evaluate("window.__finish_render === undefined")

    page.evaluate("window.__finish_init()")
    wait_until(lambda: page.evaluate("window.__order.render") == [1], page)
    comp.send({"seq": 2})
    wait_until(lambda: page.evaluate("window.__order.render") == [1, 2], page)

    page.evaluate("window.__finish_render()")
    expect(page.locator("h1")).to_have_text("done")
    comp.send({"seq": 3})
    wait_until(lambda: page.evaluate("window.__order.render") == [1, 2, 3], page)
    assert page.evaluate("window.__order.init") == [1, 2, 3]


def test_anywidget_send_drops_undefined(page):
    class UndefinedWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ model }) {
            model.send({ a: undefined, b: [undefined, { c: undefined, d: 1 }] })
          },
        }
        """

    comp = UndefinedWidget()
    received = []
    comp.on_msg(lambda event: received.append(event.data))
    serve_component(page, comp)

    wait_until(lambda: received == [{"b": [None, {"d": 1}]}], page)


def test_anywidget_esm_update_removes_initialize_handlers(page):
    class ReloadWidget(AnyWidgetComponent):
        _esm = """
        export default {
          initialize({ model, signal }) {
            window.__calls = 0
            window.__aborted = false
            signal.addEventListener("abort", () => { window.__aborted = true })
            model.on("msg:custom", () => { window.__calls += 1 })
            model.on("change", () => { window.__calls += 1 })
          },
          render({ el }) { el.append(Object.assign(document.createElement("h1"), { textContent: "old" })) },
        }
        """

    comp = ReloadWidget()
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_text("old")

    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("""(id) => {
      Bokeh.documents[0].get_model_by_id(id).esm = `export default {
        render({ model, el }) {
          const h = document.createElement("h1")
          h.textContent = "new"
          model.on("msg:custom", (msg) => { h.textContent = msg })
          el.append(h)
        }
      }`
    }""", model_id)
    expect(page.locator("h1")).to_have_text("new")
    assert page.evaluate("window.__aborted")

    calls = page.evaluate("window.__calls")
    comp.send("update")
    expect(page.locator("h1")).to_have_text("update")
    assert page.evaluate("window.__calls") == calls


def test_anywidget_invoke_times_out(page):
    class SilentWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ el, experimental }) {
            const h = document.createElement("h1")
            el.append(h)
            experimental.invoke("silent").catch((e) => { h.textContent = e.name })
          },
        }
        """

        def _handle_command(self, event):
            pass

    serve_component(page, SilentWidget())
    expect(page.locator("h1")).to_have_text("TimeoutError")


def test_anywidget_minified_class_fields(page):
    class MinifiedWidget(AnyWidgetComponent):
        _esm = """
        class B{}class A extends B{x=1;constructor(e){super(e),this.y=e?.z??2}}
        export default { render({ el }) {
          const a = new A(), h = document.createElement("h1"); h.textContent = `${a.x},${a.y}`; el.append(h)
        } }
        """

    serve_component(page, MinifiedWidget())
    expect(page.locator("h1")).to_have_text("1,2")


@pytest.mark.parametrize("hook", ["initialize", "render"])
def test_anywidget_request_reply_is_not_replayed(page, hook):
    class ReplyWidget(AnyWidgetComponent):
        _esm = """
        const ask = async (model) => {
          const next = () => new Promise((resolve) => {
            const handler = (msg) => { model.off("msg:custom", handler); resolve(msg) }
            model.on("msg:custom", handler)
          })
          window.__replies = []
          for (const key of ["a", "b", "c"]) {
            model.send(key)
            window.__replies.push(await next())
          }
        }
        export default {
          async initialize({ model }) {
            if ("HOOK" === "initialize") { await ask(model) }
          },
          async render({ model, el }) {
            if ("HOOK" === "render") { await ask(model) }
            el.append(Object.assign(document.createElement("h1"), { textContent: window.__replies.join() }))
          },
        }
        """.replace("HOOK", hook)

    comp = ReplyWidget()
    comp.on_msg(lambda event: comp.send(f"re:{event.data}"))
    serve_component(page, comp)

    expect(page.locator("h1")).to_have_text("re:a,re:b,re:c")


@pytest.mark.parametrize("failure", ["async", "sync"])
def test_anywidget_failed_render_drops_early_messages(page, failure):
    class FailingWidget(AnyWidgetComponent):
        _esm = """
        export default {
          initialize({ model }) {
            window.__init = []
            model.on("msg:custom", (msg) => window.__init.push(msg))
            return new Promise((resolve) => { window.__finish_init = resolve })
          },
          render({ model, el }) {
            window.__renders = (window.__renders ?? 0) + 1
            if (window.__renders === 1) {
              const error = new Error("render failed")
              if ("FAILURE" === "sync") { throw error }
              return Promise.reject(error)
            }
            const h = document.createElement("h1")
            model.on("msg:custom", (msg) => { h.textContent += msg })
            el.append(h)
          },
        }
        """.replace("FAILURE", failure)

    comp = FailingWidget()
    layout = Column(comp, Markdown("sibling"))
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    serve_component(page, layout)
    expect(page.locator(".markdown")).to_have_text("sibling")

    comp.send("early")
    wait_until(lambda: page.evaluate("window.__init") == ["early"], page)
    page.evaluate("window.__finish_init()")
    wait_until(lambda: any("render failed" in e for e in errors), page)

    layout.append(Column(comp))
    expect(page.locator("h1")).to_have_count(1)
    comp.send("late")
    expect(page.locator("h1")).to_have_text("late")


def test_anywidget_throwing_handler_does_not_stop_others(page):
    class ThrowingWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ model, el }) {
            const h = document.createElement("h1")
            model.on("msg:custom", () => { throw new Error("handler failed") })
            model.on("msg:custom", (msg) => { h.textContent += msg })
            el.append(h)
          },
        }
        """

    comp = ThrowingWidget()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_count(1)

    comp.send("a")
    comp.send("b")
    expect(page.locator("h1")).to_have_text("ab")
    assert sum("handler failed" in e for e in errors) == 2


def test_anywidget_view_proxy_receives_messages(page):
    class ViewWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ view, el }) {
            const h = document.createElement("h1")
            view.model_proxy.on("msg:custom", (msg) => { h.textContent += `proxy:${msg} ` })
            view.on_event((msg) => { h.textContent += `view:${msg}` })
            el.append(h)
          },
        }
        """

    comp = ViewWidget()
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_count(1)

    comp.send("hi")
    expect(page.locator("h1")).to_have_text("proxy:hi view:hi")


def test_anywidget_model_methods_can_be_destructured(page):
    class DestructuredWidget(AnyWidgetComponent):
        value = param.Integer(default=1)

        _esm = """
        export default {
          initialize({ model: { on, send } }) {
            on("msg:custom", (msg) => send(`init:${msg}`))
          },
          render({ model, el }) {
            const { get, set, save_changes, send, on, off } = model
            const h = document.createElement("h1")
            const unused = () => { h.textContent = "not removed" }
            on("change:value", unused)
            off("change:value", unused)
            on("msg:custom", (msg) => {
              set("value", get("value") + 1)
              save_changes()
              send(`render:${msg}`)
            })
            el.append(h)
          },
        }
        """

    comp = DestructuredWidget()
    received = []
    comp.on_msg(lambda event: received.append(event.data))
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_count(1)

    comp.send("hi")
    wait_until(lambda: received == ["init:hi", "render:hi"], page)
    wait_until(lambda: comp.value == 2, page)
    expect(page.locator("h1")).to_have_text("")


def test_anywidget_invoke_rejects_unserializable_response(page):
    class BadResponseWidget(AnyWidgetComponent):
        @mark_command
        def bad(self, msg, buffers):
            return {"x": object()}, []

        _esm = """
        export default {
          render({ el, experimental }) {
            const h = document.createElement("h1")
            el.append(h)
            experimental.invoke("bad").catch((e) => { h.textContent = e.message })
          },
        }
        """

    serve_component(page, BadResponseWidget())
    expect(page.locator("h1")).to_have_text("Command 'bad' failed.")


@pytest.mark.parametrize("teardown", ["remove", "rerender"])
def test_anywidget_async_render_registers_no_handlers_after_teardown(page, teardown):
    class LateWidget(AnyWidgetComponent):
        value = param.Integer(default=0)

        _esm = """
        export default {
          async render({ model, el }) {
            window.__finish ??= []
            window.__calls ??= []
            window.__registered ??= []
            const id = window.__finish.length
            await new Promise((resolve) => { window.__finish.push(resolve) })
            for (const event of ["msg:custom", "change", "change:value"]) {
              model.on(event, () => window.__calls.push(`${id} ${event}`))
            }
            window.__registered.push(id)
          },
        }
        """

    comp = LateWidget()
    layout = Row(Column(comp), Column(comp))
    serve_component(page, layout, wait=False)
    wait_until(lambda: page.evaluate("window.__finish?.length") == 2, page)

    if teardown == "remove":
        layout[1] = Markdown("replaced")
        expect(page.locator(".markdown")).to_have_text("replaced")
        live = 1
    else:
        model_id = next(iter(comp._models.values()))[0].ref['id']
        page.evaluate("""(id) => {
          const model = Bokeh.documents[0].get_model_by_id(id)
          for (const view of model._event_views) { view.render_esm() }
        }""", model_id)
        wait_until(lambda: page.evaluate("window.__finish.length") == 4, page)
        live = 2

    total = page.evaluate("window.__finish.length")
    page.evaluate("window.__finish.forEach((finish) => finish())")
    wait_until(lambda: page.evaluate("window.__registered.length") == total, page)

    comp.send("ping")
    comp.value = 1
    wait_until(lambda: page.evaluate("window.__calls.filter((c) => c.endsWith(' change')).length") >= live, page)
    calls = page.evaluate("window.__calls")
    for event in ("msg:custom", "change", "change:value"):
        assert len([c for c in calls if c.split(" ")[1] == event]) == live, calls


def test_anywidget_async_initialize_registers_no_handlers_after_esm_update(page):
    class LateInitWidget(AnyWidgetComponent):
        value = param.Integer(default=0)

        _esm = """
        export default {
          async initialize({ model }) {
            window.__calls = []
            await new Promise((resolve) => { window.__finish = resolve })
            for (const event of ["msg:custom", "change", "change:value"]) {
              model.on(event, () => window.__calls.push(event))
            }
            window.__registered = true
          },
        }
        """

    comp = LateInitWidget()
    serve_component(page, comp, wait=False)
    wait_until(lambda: page.evaluate("window.__finish !== undefined"), page)

    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("""(id) => {
      Bokeh.documents[0].get_model_by_id(id).esm = `export default {
        render({ model, el }) {
          const h = document.createElement("h1")
          h.textContent = "new"
          model.on("change", () => { h.textContent = "changed" })
          el.append(h)
        }
      }`
    }""", model_id)
    expect(page.locator("h1")).to_have_text("new")
    page.evaluate("window.__finish()")
    wait_until(lambda: page.evaluate("window.__registered === true"), page)

    comp.send("ping")
    comp.value = 1
    expect(page.locator("h1")).to_have_text("changed")
    assert page.evaluate("window.__calls") == []


def test_anywidget_late_cleanup_keeps_handlers_of_next_render(page):
    class LateCleanupWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async render({ model, el }) {
            window.__finish ??= []
            const h = document.createElement("h1")
            model.on("msg:custom", (msg) => { h.textContent = msg })
            el.append(h)
            await new Promise((resolve) => { window.__finish.push(resolve) })
            return () => {
              model.off("msg:custom")
              model.off()
              window.__cleaned = true
            }
          },
        }
        """

    comp = LateCleanupWidget()
    serve_component(page, comp, wait=False)
    wait_until(lambda: page.evaluate("window.__finish?.length") == 1, page)

    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("""(id) => {
      const [view] = Bokeh.documents[0].get_model_by_id(id)._event_views
      view.render_esm()
    }""", model_id)
    wait_until(lambda: page.evaluate("window.__finish.length") == 2, page)
    page.evaluate("window.__finish[0]()")
    wait_until(lambda: page.evaluate("window.__cleaned === true"), page)

    comp.send("still here")
    expect(page.locator("h1")).to_have_text("still here")


def test_anywidget_overlapping_renders_register_handlers_once(page):
    class OverlapWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ model, el }) {
            window.__renders = (window.__renders ?? 0) + 1
            window.__msgs = []
            model.on("msg:custom", (msg) => { window.__msgs.push(msg) })
          },
        }
        """

    comp = OverlapWidget()
    serve_component(page, comp, wait=False)
    wait_until(lambda: page.evaluate("window.__renders") == 1, page)

    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("""(id) => {
      const [view] = Bokeh.documents[0].get_model_by_id(id)._event_views
      view.render_esm()
      view.render_esm()
    }""", model_id)
    wait_until(lambda: page.evaluate("window.__renders") == 3, page)

    comp.send("a")
    comp.send("b")
    wait_until(lambda: "b" in page.evaluate("window.__msgs"), page)
    assert page.evaluate("window.__msgs") == ["a", "b"]


def test_anywidget_rejected_initialize_skips_render(page):
    class RejectingWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async initialize() {
            await Promise.resolve()
            throw new Error("no setup")
          },
          render({ el }) {
            window.__rendered = true
            el.append(document.createElement("h1"))
          },
        }
        """

    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    serve_component(page, Column(RejectingWidget(), Markdown("sibling")))

    expect(page.locator(".markdown")).to_have_text("sibling")
    wait_until(lambda: any("no setup" in e for e in errors), page)
    # Any render would follow in a microtask of the rejection.
    assert page.evaluate("new Promise((resolve) => setTimeout(() => resolve(window.__rendered === undefined)))")


def test_anywidget_nested_save_changes(page):
    class NestedSaveWidget(AnyWidgetComponent):
        a = param.Integer(default=0)
        b = param.Integer(default=0)
        c = param.Integer(default=0)

        _esm = """
        export default {
          render({ model, el }) {
            const h = document.createElement("h1")
            let changes = 0
            model.on("change", () => { changes += 1 })
            model.on("change:a", () => {
              model.set("b", 20)
              model.set("c", 3)
              model.save_changes()
            })
            const btn = document.createElement("button")
            btn.onclick = () => {
              model.set("a", 1)
              model.set("b", 2)
              model.save_changes()
              h.textContent = `saved, ${changes} change`
            }
            el.append(btn, h)
          },
        }
        """

    comp = NestedSaveWidget()
    serve_component(page, comp)

    page.locator("button").click()
    expect(page.locator("h1")).to_have_text("saved, 1 change")
    wait_until(lambda: (comp.a, comp.b, comp.c) == (1, 20, 3), page)


@pytest.mark.parametrize("derived", [False, True])
@pytest.mark.parametrize("name", ["a", "b", "c"])
def test_anywidget_nested_save_notifies_once_with_all_values(page, name, derived):
    class SnapshotWidget(AnyWidgetComponent):
        a = param.Integer(default=0)
        b = param.Integer(default=0)
        c = param.Integer(default=0)
        d = param.Integer(default=0)

        _esm = """
        const values = (model) => ["a", "b", "c", "d"].map((name) => model.get(name))
        export default {
          initialize({ model }) {
            window.__initialize = []
            model.on("change", () => window.__initialize.push(values(model)))
            model.on("change:NAME", () => {
              if (DERIVED) { model.set("d", model.get("NAME") * 10) }
              model.save_changes()
            })
          },
          render({ model }) {
            window.__render = []
            model.on("change", () => window.__render.push(values(model)))
            window.__save = () => {
              model.set("a", 1)
              model.set("b", 2)
              model.set("c", 3)
              model.save_changes()
              return [window.__initialize, window.__render]
            }
          },
        }
        """.replace("NAME", name).replace("DERIVED", str(derived).lower())

    comp = SnapshotWidget()
    serve_component(page, comp)
    page.wait_for_function("window.__save !== undefined")

    saved = {"a": 1, "b": 2, "c": 3}
    first = [*saved.values(), saved[name] * 10 * derived]
    assert page.evaluate("window.__save()") == [[first], [first]]
    wait_until(lambda: [comp.a, comp.b, comp.c, comp.d] == first, page)

    updated = {"a": 4, "b": 5, "c": 6}
    comp.param.update(**updated)
    second = [*updated.values(), updated[name] * 10 * derived]
    page.wait_for_function("window.__render.at(-1)[2] === 6")
    assert page.evaluate("[window.__initialize, window.__render]") == [[first, second]] * 2


@pytest.mark.parametrize("pending", [False, True])
def test_anywidget_set_in_change_handler_without_save(page, pending):
    class PendingSetWidget(AnyWidgetComponent):
        a = param.Integer(default=0)
        b = param.Integer(default=0)

        _esm = """
        export default {
          render({ model, el }) {
            model.on("change:a", () => model.set("b", 5))
            const btn = document.createElement("button")
            btn.onclick = () => {
              model.set("a", 1)
              if (PENDING) { model.set("b", 2) }
              model.save_changes()
              window.__saved = [model.get("b")]
              model.save_changes()
              window.__saved.push(model.get("b"))
            }
            el.append(btn)
          },
        }
        """.replace("PENDING", str(pending).lower())

    comp = PendingSetWidget()
    serve_component(page, comp)

    page.locator("button").click()
    wait_until(lambda: (comp.a, comp.b) == (1, 5), page)
    # A property the outer save has yet to apply gets the handler's value right away.
    assert page.evaluate("window.__saved") == [5 if pending else 0, 5]


def test_anywidget_early_messages_reach_every_initial_view(page):
    class TwoViewWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async initialize({ model }) {
            window.__logs = [[]]
            window.__resume = []
            model.on("msg:custom", (msg) => window.__logs[0].push(msg))
            await new Promise((resolve) => { window.__start = resolve })
          },
          async render({ model, el }) {
            const i = window.__logs.push([]) - 1
            if (i === 2 || i === 3) {
              await new Promise((resolve) => { window.__resume[i] = resolve })
            }
            model.on("msg:custom", (msg) => window.__logs[i].push(msg))
            el.append(document.createElement("h1"))
          },
        }
        """

    comp = TwoViewWidget()
    layout = Row(Column(comp), Column(comp), Column(comp))
    serve_component(page, layout, wait=False)
    page.wait_for_function("window.__start !== undefined")
    comp.send("early")
    page.wait_for_function("window.__logs[0].length === 1")
    page.evaluate("window.__start()")
    page.wait_for_function("window.__resume.length === 4 && window.__logs[1].length === 1")

    # Not there from the start, so it only gets what is sent from now on.
    layout.append(Column(comp))
    expect(page.locator("h1")).to_have_count(2)
    comp.send("middle")
    page.wait_for_function("window.__logs[4].length === 1")

    page.evaluate("window.__resume[2]()")
    page.wait_for_function("window.__logs[2].length === 2")
    model_id = next(iter(comp._models.values()))[0].ref['id']
    pending = f"Bokeh.documents[0].get_model_by_id('{model_id}')._pending_msgs"
    assert page.evaluate(f"{pending}.length") == 2

    # The last view that could still need them goes away.
    layout[2] = Markdown("gone")
    page.wait_for_function(f"{pending} === null")
    comp.send("late")
    page.wait_for_function("window.__logs[4].length === 2")
    assert page.evaluate("window.__logs") == [
        ["early", "middle", "late"], ["early", "middle", "late"], ["early", "middle", "late"], [], ["middle", "late"],
    ]


class PendingRenderWidget(AnyWidgetComponent):
    hold: param.Selector[str] = param.Selector(default="render", objects=["render", "initialize"])

    _esm = """
    export default {
      async initialize({ model }) {
        window.__log = []
        window.__resume = []
        model.on("msg:custom", (msg) => window.__log.push(`initialize ${msg}`))
        if (model.get("hold") === "initialize") {
          await new Promise((resolve) => { window.__start = resolve })
        }
      },
      async render({ view, model }) {
        const i = window.__resume.length
        window.__view = view
        model.on("msg:custom", (msg) => window.__log.push(`render ${i} ${msg}`))
        await new Promise((resolve) => window.__resume.push(resolve))
      },
    }
    """


def test_anywidget_view_removed_during_first_render_is_not_replayed(page):
    comp = PendingRenderWidget()
    tabs = Tabs(("widget", comp), ("other", Markdown("other")), dynamic=True)
    serve_component(page, tabs, wait=False)
    page.wait_for_function("window.__resume?.length === 1")
    comp.send("early")
    page.wait_for_function("window.__log.includes('render 0 early')")

    tabs.active = 1
    page.wait_for_function("window.__view.is_destroyed")
    page.evaluate("window.__resume[0]()")
    tabs.active = 0
    page.wait_for_function("window.__resume.length === 2")
    comp.send("late")
    page.wait_for_function("window.__log.includes('render 1 late')")
    assert page.evaluate("window.__log") == [
        "initialize early", "render 0 early", "initialize late", "render 1 late",
    ]


def test_anywidget_view_removed_before_first_render_keeps_early_messages(page):
    comp = PendingRenderWidget(hold="initialize")
    tabs = Tabs(("widget", comp), ("other", Markdown("other")), dynamic=True)
    serve_component(page, tabs, wait=False)
    page.wait_for_function("window.__start !== undefined")
    comp.send("early")
    page.wait_for_function("window.__log.includes('initialize early')")
    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("(id) => { window.__model = Bokeh.documents[0].get_model_by_id(id) }", model_id)

    tabs.active = 1
    page.wait_for_function("window.__model._event_views.size === 0")
    page.evaluate("window.__start()")
    tabs.active = 0
    page.wait_for_function("window.__log.includes('render 0 early')")


def test_anywidget_removed_pending_view_keeps_messages_for_other_view(page):
    class SlowViewsWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async render({ model }) {
            window.__resume ??= []
            window.__log ??= []
            const i = window.__resume.length
            await new Promise((resolve) => window.__resume.push(resolve))
            model.on("msg:custom", (msg) => window.__log.push(`${i} ${msg}`))
          },
        }
        """

    comp = SlowViewsWidget()
    layout = Row(Column(comp), Column(comp))
    serve_component(page, layout, wait=False)
    page.wait_for_function("window.__resume?.length === 2")
    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("(id) => { window.__model = Bokeh.documents[0].get_model_by_id(id) }", model_id)
    comp.send("early")
    page.wait_for_function("window.__model._pending_msgs.length === 1")

    layout[0] = Markdown("gone")
    page.wait_for_function("window.__model._event_views.size === 1")
    page.evaluate("window.__resume.forEach((resolve) => resolve())")
    page.wait_for_function("window.__model._pending_msgs === null")
    assert page.evaluate("window.__log.map((entry) => entry.slice(2))") == ["early"]


@pytest.mark.parametrize("failure", ["async", "sync"])
@pytest.mark.parametrize("hook", ["initialize", "render"])
def test_anywidget_failed_hook_is_disposed(page, hook, failure):
    class FailingWidget(AnyWidgetComponent):
        value = param.Integer(default=0)

        _esm = """
        window.__seen = []
        const other = ({ model }) => {
          model.on("change:value", () => window.__seen.push(model.get("value")))
        }
        const hook = ({ model, signal }) => {
          window.__log = []
          signal.addEventListener("abort", () => {
            window.__log.push("abort")
            model.off()
            model.set("value", 5)
            model.save_changes()
          })
          model.on("msg:custom change change:value", () => window.__log.push("called"))
          const error = new Error("hook failed")
          if ("FAILURE" === "sync") { throw error }
          return Promise.reject(error)
        }
        export default { HOOK: hook, OTHER: other }
        """.replace("HOOK", hook).replace("FAILURE", failure).replace(
            "OTHER", "render" if hook == "initialize" else "initialize"
        )

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    comp = FailingWidget()
    serve_component(page, Column(comp, Markdown("sibling")))
    wait_until(lambda: any("hook failed" in e for e in errors), page)
    page.wait_for_function("window.__log.length > 0")
    wait_until(lambda: comp.value == 5, page)

    comp.send("after")
    comp.value = 1
    model_id = next(iter(comp._models.values()))[0].ref['id']
    model = f"Bokeh.documents[0].get_model_by_id('{model_id}')"
    page.wait_for_function(f"{model}.data.value === 1")
    assert page.evaluate(f"{model}._pending_msgs") is None
    assert page.evaluate("window.__seen") == ([5, 1] if hook == "render" else [])
    # The change event follows in a microtask.
    assert page.evaluate("new Promise((resolve) => setTimeout(() => resolve(window.__log)))") == ["abort"]


@pytest.mark.parametrize("trigger", ["reload", "child", "remove"])
def test_anywidget_save_during_cleanup_skips_removed_handlers(page, trigger):
    class SavingCleanupWidget(AnyWidgetComponent):
        child = Child()
        x = param.Integer(default=0)

        _esm = """
        export default {
          initialize({ model }) {
            window.__log = []
            window.__renders = 0
            model.on("change:x", () => window.__log.push("initialize"))
          },
          render({ model, view, el }) {
            const i = window.__renders++
            window.__view = view
            const handler = () => window.__log.push(`change:x ${i}`)
            model.on("change:x", handler)
            model.on("change", () => window.__log.push(`change ${i}`))
            el.append(model.get_child("child"))
            return () => {
              window.__log.push(`cleanup ${i}`)
              model.off("change:x", handler)
              model.set("x", model.get("x") + 1)
              model.save_changes()
              window.__log.push(`done ${i}`)
            }
          },
        }
        """

    comp = SavingCleanupWidget(child="first")
    layout = Row(Column(comp), Column(comp))
    serve_component(page, layout)
    expect(page.locator(".markdown")).to_have_count(2)
    page.wait_for_function("window.__renders === 2")

    if trigger == "reload":
        page.evaluate("window.__view.model.esm = 'export default { render() {} }'")
    elif trigger == "child":
        comp.child = "second"
    else:
        layout[0] = Markdown("gone")
    cleanups = 1 if trigger == "remove" else 2
    page.wait_for_function(f"window.__log.filter((entry) => entry.startsWith('done')).length === {cleanups}")

    log = page.evaluate("window.__log")
    assert log.count("initialize") == cleanups
    for entry in log:
        if entry.startswith("cleanup"):
            i = entry.split()[1]
            after = log[log.index(entry):]
            assert f"change:x {i}" not in after
            assert f"change {i}" not in after
    if trigger != "child":
        first = log[0].split()[1]
        sibling = 1 - int(first)
        assert log[:log.index(f"done {first}")] == [
            f"cleanup {first}", "initialize", f"change:x {sibling}", f"change {sibling}"
        ]


def test_anywidget_invoke_removes_listener_if_sending_fails(page):
    class CircularWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ view, experimental }) {
            window.__invoke = async () => {
              const handlers = view.model.handlers["msg:custom"]
              const msg = {}
              msg.self = msg
              const before = handlers.size
              const {signal} = new AbortController()
              const error = await experimental.invoke("echo", msg, { signal }).catch((e) => e.name)
              return [error, handlers.size - before]
            }
          },
        }
        """

    serve_component(page, CircularWidget())
    page.wait_for_function("window.__invoke !== undefined")
    assert page.evaluate("window.__invoke()") == ["TypeError", 0]


def test_anywidget_late_failure_keeps_next_render(page):
    class LateFailureWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async render({ model, el, signal }) {
            window.__reject ??= []
            window.__signals ??= []
            window.__signals.push(signal)
            const h = document.createElement("h1")
            model.on("msg:custom", (msg) => { h.textContent = msg })
            el.append(h)
            await new Promise((_, reject) => { window.__reject.push(reject) })
          },
        }
        """

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    comp = LateFailureWidget()
    serve_component(page, comp, wait=False)
    page.wait_for_function("window.__reject?.length === 1")
    model_id = next(iter(comp._models.values()))[0].ref['id']
    page.evaluate("""(id) => {
      const [view] = Bokeh.documents[0].get_model_by_id(id)._event_views
      view.render_esm()
    }""", model_id)
    page.wait_for_function("window.__reject.length === 2")
    page.evaluate("window.__reject[0](new Error('too late'))")
    wait_until(lambda: any("too late" in e for e in errors), page)

    comp.send("still here")
    expect(page.locator("h1").last).to_have_text("still here")
    assert page.evaluate("window.__signals.map((signal) => signal.aborted)") == [True, False]


def test_anywidget_reload_replaces_view_handlers_and_keeps_cleanup_props(page):
    class ReloadWidget(AnyWidgetComponent):
        _esm = """
        export default {
          render({ view, model, el, data }) {
            window.__log ??= []
            window.__swap = (esm) => { view.model.esm = esm }
            view.model_proxy.on("msg:custom", () => window.__log.push("proxy 1"))
            view.on_event(() => window.__log.push("view 1"))
            model.on("msg:custom", () => window.__log.push("model 1"))
            el.append(Object.assign(document.createElement("h1"), { textContent: "render 1" }))
            return (props) => {
              window.__same = [props.view === view, props.model === model, props.data === data, props.el === el]
            }
          },
        }
        """

    comp = ReloadWidget()
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_text("render 1")
    page.evaluate("(esm) => window.__swap(esm)", ReloadWidget._esm.replace(' 1"', ' 2"'))
    expect(page.locator("h1")).to_have_text("render 2")

    comp.send("ok")
    page.wait_for_function("window.__log.includes('model 2')")
    assert sorted(page.evaluate("window.__log")) == ["model 2", "proxy 2", "view 2"]
    assert page.evaluate("window.__same") == [True, True, True, True]


def test_anywidget_reload_aborts_view_first_and_queues_messages_again(page):
    class OrderWidget(AnyWidgetComponent):
        _esm = """
        export default {
          initialize({ signal }) {
            window.__log = []
            signal.addEventListener("abort", () => window.__log.push("initialize aborted"))
          },
          render({ view, model, signal }) {
            window.__swap = (esm) => { view.model.esm = esm }
            signal.addEventListener("abort", () => window.__log.push("render aborted"))
            model.on("msg:custom", (msg) => window.__log.push(`old ${msg}`))
            return () => { window.__log.push("render cleanup") }
          },
        }
        """

    comp = OrderWidget()
    serve_component(page, comp)
    page.wait_for_function("window.__swap !== undefined")
    page.evaluate("(esm) => window.__swap(esm)", """
    export default {
      async initialize({ model }) {
        window.__log.push("new initialize")
        model.on("msg:custom", (msg) => window.__log.push(`initialize ${msg}`))
        await new Promise((resolve) => { window.__resume = resolve })
      },
      render({ model }) {
        model.on("msg:custom", (msg) => window.__log.push(`render ${msg}`))
      },
    }
    """)
    page.wait_for_function("window.__resume !== undefined")
    comp.send("during")
    page.wait_for_function("window.__log.includes('initialize during')")
    page.evaluate("window.__resume()")
    page.wait_for_function("window.__log.includes('render during')")
    assert page.evaluate("window.__log") == [
        "render aborted", "render cleanup", "initialize aborted", "new initialize",
        "initialize during", "render during",
    ]


def test_anywidget_off_keeps_same_function_of_other_owner(page):
    class SharedCallbackWidget(AnyWidgetComponent):
        value = param.Integer(default=0)

        _esm = """
        const callback = () => { window.__calls += 1 }
        export default {
          initialize({ model }) {
            window.__calls = 0
            model.on("change:value", callback)
          },
          render({ model, el }) {
            model.on("change:value", callback)
            window.__off = (...args) => model.off(...args)
            const h = document.createElement("h1")
            model.on("change", () => { h.textContent = `${model.get("value")}: ${window.__calls}` })
            el.append(h)
          },
        }
        """

    comp = SharedCallbackWidget()
    serve_component(page, comp)
    expect(page.locator("h1")).to_have_count(1)
    comp.value = 1
    expect(page.locator("h1")).to_have_text("1: 2")
    page.evaluate("window.__off('change:value')")
    comp.value = 2
    expect(page.locator("h1")).to_have_text("2: 3")


HELD_ESM = """
import { NAME } from "https://panel-test.invalid/held.js"
export default {
  initialize({ model }) {
    window.__log.push(`${NAME} initialize`)
    model.on("msg:custom", (msg) => window.__log.push(`${NAME} initialize ${msg}`))
  },
  render({ model, el }) {
    window.__log.push(`${NAME} render`)
    model.on("msg:custom", (msg) => window.__log.push(`${NAME} render ${msg}`))
    el.append(model.get_child("child"))
  },
}
"""


class HeldReloadWidget(AnyWidgetComponent):
    child = Child()

    _esm = """
    export default {
      render({ view, model, el, signal }) {
        window.__view = view
        window.__log ??= []
        window.__log.push("old render")
        signal.addEventListener("abort", () => window.__log.push("old abort"))
        model.on("msg:custom", (msg) => window.__log.push(`old ${msg}`))
        el.append(model.get_child("child"))
      },
    }
    """


@pytest.mark.parametrize("trigger", ["child", "queued render"])
def test_anywidget_old_module_stays_down_during_reload(page, trigger):
    held = []
    page.route("**/held.js", lambda route: held.append(route))
    comp = HeldReloadWidget(child="first")
    serve_component(page, comp)
    expect(page.locator(".markdown")).to_have_text("first")

    page.evaluate("""([esm, queue_render]) => {
      const view = window.__view
      if (queue_render) { view.render_esm() }
      view.model.esm = esm
    }""", [HELD_ESM, trigger == "queued render"])
    wait_until(lambda: len(held) == 1, page)
    if trigger == "child":
        comp.child = "second"
        page.wait_for_function("window.__view.child_views[0]?.model.text.includes('second')")
        page.evaluate("window.__view._update_children_chain")
    comp.send("early")
    page.wait_for_function("window.__log.includes('old early') || window.__view.model._pending_msgs?.length === 1")

    held[0].fulfill(body="export const NAME = 'new'", content_type="application/javascript")
    page.wait_for_function("window.__log.includes('new render')")
    comp.send("late")
    page.wait_for_function("window.__log.includes('new render late')")
    expect(page.locator(".markdown")).to_have_text("second" if trigger == "child" else "first")
    assert page.evaluate("window.__log") == [
        "old render", "old abort", "new initialize", "new initialize early", "new render", "new render early",
        "new initialize late", "new render late",
    ]


class ChildSwapWidget(AnyWidgetComponent):
    child = Child()

    _esm = """
    export default {
      async render({ view, model, el, signal, experimental }) {
        window.__view = view
        window.__signals ??= []
        window.__settle ??= []
        window.__signals.push(signal)
        el.append(model.get_child("child"))
        if (window.__signals.length === 1) {
          await new Promise((resolve, reject) => window.__settle.push(resolve, reject))
          if (signal.aborted) { return }
        }
        await experimental.invoke("start")
        el.append(document.createElement("h1"))
      },
    }
    """

    def __init__(self, **params):
        super().__init__(**params)
        self.calls = 0

    @mark_command
    def start(self, msg, buffers):
        self.calls += 1
        return msg, []


def swap_child_during_render(page, comp):
    serve_component(page, comp, wait=False)
    page.wait_for_function("window.__settle?.length === 2")
    comp.child = "second"
    page.wait_for_function("""() => {
      const view = window.__view
      return view.child_views[0]?.model.text.includes("second") && view._changed_children.length === 0
    }""")


@pytest.mark.parametrize("settle", ["resolve", "reject"])
def test_anywidget_old_child_update_keeps_reloaded_render(page, settle):
    comp = ChildSwapWidget(child="first")
    swap_child_during_render(page, comp)
    page.evaluate("""(esm) => {
      window.__update = window.__view._update_children_chain
      window.__view.model.esm = esm
    }""", ChildSwapWidget._esm + "// reloaded")
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator(".markdown")).to_have_text("second")

    page.evaluate("""async (i) => {
      window.__settle[i](new Error("too late"))
      await window.__update
    }""", ["resolve", "reject"].index(settle))
    # A further render would have started by now and been counted here.
    assert page.evaluate("""() => new Promise((resolve) => {
      setTimeout(() => resolve(window.__signals.map((signal) => signal.aborted)))
    })""") == [True, False]
    expect(page.locator(".markdown")).to_have_text("second")
    assert comp.calls == 1


def test_anywidget_child_update_recovers_from_failed_render(page):
    comp = ChildSwapWidget(child="first")
    swap_child_during_render(page, comp)
    page.evaluate("window.__settle[1](new Error('failed'))")
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator(".markdown")).to_have_text("second")
    assert page.evaluate("window.__signals.map((signal) => signal.aborted)") == [True, False]


def test_anywidget_slow_import_does_not_replace_a_newer_module(page):
    held = []
    page.route("**/held.js", lambda route: held.append(route))
    comp = HeldReloadWidget(child="first")
    serve_component(page, comp)
    expect(page.locator(".markdown")).to_have_text("first")

    page.evaluate("(esm) => { window.__view.model.esm = esm }", HELD_ESM)
    wait_until(lambda: len(held) == 1, page)
    page.evaluate("""(esm) => {
      const {model} = window.__view
      window.__slow = model.compiled_module
      model.esm = esm
    }""", HELD_ESM.replace('import { NAME } from "https://panel-test.invalid/held.js"', 'const NAME = "latest"'))
    page.wait_for_function("window.__log.includes('latest render')")

    held[0].fulfill(body="export const NAME = 'slow'", content_type="application/javascript")
    page.evaluate("window.__slow.then(() => new Promise((resolve) => setTimeout(resolve)))")
    comp.send("hi")
    page.wait_for_function("window.__log.some((entry) => entry.endsWith('render hi'))")
    assert page.evaluate("window.__log") == [
        "old render", "old abort", "latest initialize", "latest render", "latest initialize hi", "latest render hi",
    ]


def test_anywidget_throwing_render_gets_no_queued_message(page):
    class ThrowingRenderWidget(AnyWidgetComponent):
        _esm = """
        export default {
          async initialize({ model }) {
            window.__log = []
            model.on("msg:custom", (msg) => window.__log.push(`initialize ${msg}`))
            await new Promise((resolve) => { window.__resume = resolve })
          },
          render({ model, signal }) {
            signal.addEventListener("abort", () => window.__log.push("abort"))
            model.on("msg:custom", (msg) => window.__log.push(`render ${msg}`))
            window.__log.push("throw")
            throw new Error("render failed")
          },
        }
        """

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    comp = ThrowingRenderWidget()
    serve_component(page, comp, wait=False)
    page.wait_for_function("window.__resume !== undefined")
    comp.send("early")
    page.wait_for_function("window.__log.length === 1")
    page.evaluate("window.__resume()")
    wait_until(lambda: any("render failed" in e for e in errors), page)

    comp.send("late")
    page.wait_for_function("window.__log.includes('initialize late')")
    assert page.evaluate("window.__log") == ["initialize early", "throw", "abort", "initialize late"]


def test_anywidget_throwing_view_handler_does_not_block_invoke(page):
    class ThrowingViewWidget(AnyWidgetComponent):
        @mark_command
        def echo(self, msg, buffers):
            return msg, buffers

        _esm = """
        export default {
          async render({ view, el, experimental }) {
            view.model_proxy.on("msg:custom", () => { throw new Error("view handler failed") })
            const h = document.createElement("h1")
            el.append(h)
            h.textContent = await experimental.invoke("echo", "hi").then(([msg]) => msg, (e) => e.name)
          },
        }
        """

    serve_component(page, ThrowingViewWidget())
    expect(page.locator("h1")).to_have_text("hi")
