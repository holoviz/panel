import gc
import json
import threading
import weakref

import param
import pytest

pytest.importorskip('playwright')
if not hasattr(getattr(param, 'Model', None), 'from_traitlets'):
    pytest.skip('requires param.Model.from_traitlets', allow_module_level=True)
anywidget = pytest.importorskip('anywidget')
traitlets = pytest.importorskip('traitlets')

from playwright.sync_api import expect

from panel.io import hold
from panel.io.state import state
from panel.layout import Column, Row, Tabs
from panel.pane import AnyWidget
from panel.tests.util import serve_component, wait_until
from panel.widgets import TextInput

pytestmark = pytest.mark.ui

COUNTER = """
function render({ model, el }) {
  const btn = document.createElement("button")
  const update = () => { btn.textContent = `count is ${model.get("value")}` }
  btn.className = "counter"
  btn.onclick = () => {
    model.set("value", model.get("value") + 1)
    model.save_changes()
  }
  model.on("change:value", update)
  update()
  el.append(btn)
}
export default { render }
"""


class Counter(anywidget.AnyWidget):

    _esm = COUNTER
    _css = ".counter { color: rgb(1, 2, 3); }"

    value = traitlets.Int(0, max=3).tag(sync=True)


# Shows every trait as JSON and sets those in window.edit when it is clicked.
SHOW = """
const show = (key, value) => value instanceof DataView
  ? `DataView(${new Uint8Array(value.buffer, value.byteOffset, value.byteLength)})` : value
export default {
  render({ model, el }) {
    const pre = document.createElement("pre")
    const names = model.get("_names")
    const update = () => {
      pre.textContent = JSON.stringify(Object.fromEntries(names.map((n) => [n, model.get(n)])), show)
    }
    names.forEach((n) => model.on(`change:${n}`, update))
    pre.onclick = () => {
      Object.entries(window.edit()).forEach(([k, v]) => model.set(k, v))
      model.save_changes()
    }
    window.model = model
    update()
    el.append(pre)
  }
}
"""


class Clashes(anywidget.AnyWidget):

    _esm = SHOW

    _names = traitlets.List([
        'name', 'tags', 'width', 'height', 'styles', 'visible', 'disabled', 'id', 'data', 'children', '_private'
    ]).tag(sync=True)

    name = traitlets.Unicode('n').tag(sync=True)
    tags = traitlets.List(['t']).tag(sync=True)
    width = traitlets.Int(3).tag(sync=True)
    height = traitlets.Unicode('tall').tag(sync=True)
    styles = traitlets.Dict({'s': 1}).tag(sync=True)
    visible = traitlets.Bool(False).tag(sync=True)
    disabled = traitlets.Unicode('no').tag(sync=True)
    id = traitlets.Int(4).tag(sync=True)
    data = traitlets.List([5]).tag(sync=True)
    children = traitlets.Dict().tag(sync=True)
    _private = traitlets.Int(6).tag(sync=True)


class Binary(anywidget.AnyWidget):

    _esm = SHOW

    _names = traitlets.List(['plain', 'nested', 'custom']).tag(sync=True)

    plain = traitlets.Bytes(b'\x01').tag(sync=True)
    nested = traitlets.Dict({'a': [b'\x02', {'b': b'\x03'}], 1: None}).tag(sync=True)
    custom = traitlets.List([4]).tag(
        sync=True, to_json=lambda v, _: {'raw': bytes(v)}, from_json=lambda v, _: list(v['raw'].tobytes())
    )


class Messages(anywidget.AnyWidget):

    _esm = """
    const text = (bs) => bs.map((b) => new TextDecoder().decode(b)).join()
    export default {
      initialize({ model }) { model.send("ready") },
      render({ model, el, experimental }) {
        const pre = document.createElement("pre")
        model.on("msg:custom", (msg, buffers) => {
          if (msg.kind !== "anywidget-command-response") {
            pre.textContent += `${JSON.stringify(msg)} ${text(buffers)};`
          }
        })
        pre.onclick = async () => {
          model.send({ a: 1 }, undefined, [new TextEncoder().encode("up")])
          const [response, buffers] = await experimental.invoke("double", 2, { buffers: [new TextEncoder().encode("x")] })
          pre.textContent += `${response} ${text(buffers)};`
        }
        pre.textContent = ">"
        el.append(pre)
      }
    }
    """

    @anywidget.experimental.command
    def double(self, msg, buffers):
        return msg * 2, [bytes(b) * 2 for b in buffers]


def test_anywidget_syncs_both_ways(page):
    widget = Counter()
    pane = AnyWidget(widget)
    pane.component.value = 1

    serve_component(page, pane)

    button = page.locator('.counter')
    expect(button).to_have_text('count is 1')
    expect(button).to_have_css('color', 'rgb(1, 2, 3)')
    button.click()
    expect(button).to_have_text('count is 2')
    wait_until(lambda: widget.value == pane.component.value == 2, page)
    widget.value = 0
    expect(button).to_have_text('count is 0')
    pane.component.value = 3
    expect(button).to_have_text('count is 3')


def test_anywidget_rejected_edit_is_reverted(page):
    widget = Counter(value=3)

    serve_component(page, AnyWidget(widget))

    button = page.locator('.counter')
    texts = button.evaluate_handle("""(el) => {
      const texts = []
      new MutationObserver(() => texts.push(el.textContent)).observe(el, {childList: true})
      return texts
    }""")
    button.click()
    wait_until(lambda: texts.json_value() == ['count is 4', 'count is 3'], page)
    assert widget.value == 3


def test_anywidget_traits_that_clash_with_bokeh_properties(page):
    widget = Clashes()
    pane = AnyWidget(widget, width=321)

    serve_component(page, pane)

    pre = page.locator('pre')
    expect(pre).to_have_text(
        '{"name":"n","tags":["t"],"width":3,"height":"tall","styles":{"s":1},"visible":false,'
        '"disabled":"no","id":4,"data":[5],"children":{},"_private":6}'
    )
    assert pre.locator('xpath=..').bounding_box()['width'] == 321
    page.evaluate("""() => { window.edit = () => ({
      name: "b", tags: [], width: 4, height: "low", styles: {t: [2]}, visible: true, disabled: "yes",
      id: 5, data: [6], children: {c: 1}, _private: 7, unknown: 1
    }) }""")
    pre.click()
    expect(pre).to_have_text(
        '{"name":"b","tags":[],"width":4,"height":"low","styles":{"t":[2]},"visible":true,'
        '"disabled":"yes","id":5,"data":[6],"children":{"c":1},"_private":7}'
    )
    wait_until(lambda: widget._private == 7, page)
    assert (widget.name, widget.tags, widget.width, widget.height) == ('b', [], 4, 'low')
    assert (widget.styles, widget.visible, widget.disabled) == ({'t': [2]}, True, 'yes')
    assert (widget.id, widget.data, widget.children) == (5, [6], {'c': 1})
    assert (pane.width, pane.visible) == (321, True)
    pane.width = 200
    wait_until(lambda: pre.locator('xpath=..').bounding_box()['width'] == 200, page)
    assert page.evaluate('[model.get("width"), model.get("min_width") === undefined]') == [4, True]


def test_anywidget_binary_traits(page):
    widget = Binary()

    serve_component(page, AnyWidget(widget))

    pre = page.locator('pre')
    expect(pre).to_have_text(
        '{"plain":"DataView(1)","nested":{"1":null,"a":["DataView(2)",{"b":"DataView(3)"}]},'
        '"custom":{"raw":"DataView(4)"}}'
    )
    assert page.evaluate('model.get("nested") === model.get("nested")')
    page.evaluate("""() => { window.edit = () => ({
      plain: new Uint8Array([0, 7, 8, 0]).subarray(1, 3),
      nested: {c: [new DataView(new Uint8Array([9, 10]).buffer, 1)], d: undefined},
      custom: {raw: new Uint8Array([11, 12]).buffer}
    }) }""")
    pre.click()
    wait_until(lambda: widget.custom == [11, 12], page)
    assert widget.plain == b'\x07\x08'
    assert widget.nested == {'c': [b'\x0a']}
    expect(pre).to_have_text(
        '{"plain":"DataView(7,8)","nested":{"c":["DataView(10)"]},"custom":{"raw":"DataView(11,12)"}}'
    )


def test_anywidget_get_returns_unsaved_value(page):
    widget = Clashes()

    serve_component(page, AnyWidget(widget))

    expect(page.locator('pre')).to_be_visible()
    assert page.evaluate('model.set("width", 8), model.get("width")') == 8
    assert widget.width == 3


def test_anywidget_messages_and_commands(page):
    widget, msgs = Messages(), []
    widget.on_msg(lambda _, msg, buffers: msgs.append((msg, [bytes(b) for b in buffers])))

    serve_component(page, AnyWidget(widget))

    pre = page.locator('pre')
    expect(pre).to_have_text('>')
    wait_until(lambda: msgs == [('ready', [])], page)
    widget.send({'b': 2}, buffers=[b'down'])
    expect(pre).to_have_text('>{"b":2} down;')
    pre.click()
    expect(pre).to_have_text('>{"b":2} down;4 xx;')
    assert msgs[1] == ({'a': 1}, [b'up'])


def test_anywidget_in_two_panes(page):
    widget = Counter()

    serve_component(page, Row(AnyWidget(widget), AnyWidget(widget)))

    buttons = page.locator('.counter')
    expect(buttons).to_have_text(['count is 0'] * 2)
    buttons.nth(0).click()
    expect(buttons).to_have_text(['count is 1'] * 2)
    buttons.nth(1).click()
    expect(buttons).to_have_text(['count is 2'] * 2)


def test_anywidget_in_two_sessions(page, context):
    widget = Counter()
    _, port = serve_component(page, lambda: AnyWidget(widget))
    expect(page.locator('.counter')).to_have_text('count is 0')
    other = context.new_page()
    other.goto(f'http://localhost:{port}')
    expect(other.locator('.counter')).to_have_text('count is 0')

    page.locator('.counter').click()
    expect(other.locator('.counter')).to_have_text('count is 1')
    other.locator('.counter').click()
    expect(page.locator('.counter')).to_have_text('count is 2')
    widget.value = 0
    for p in (page, other):
        expect(p.locator('.counter')).to_have_text('count is 0')


def test_anywidget_closed_session_is_collected(page, context):
    widget, refs = Counter(), []

    def app():
        pane = AnyWidget(widget)
        refs.extend([weakref.ref(pane), weakref.ref(pane._component)])
        return pane

    _, port = serve_component(
        page, app, unused_session_lifetime_milliseconds=100, check_unused_sessions_milliseconds=100
    )
    expect(page.locator('.counter')).to_have_text('count is 0')
    page.close()

    def collected():
        gc.collect()
        return [ref() for ref in refs] == [None] * len(refs)

    other = context.new_page()
    wait_until(collected, other)
    widget.value = 1
    other.goto(f'http://localhost:{port}')
    expect(other.locator('.counter')).to_have_text('count is 1')


def test_anywidget_replace_object(page):
    widget, other = Counter(), Counter(value=3)
    pane = AnyWidget(widget)

    serve_component(page, Column(pane))

    button = page.locator('.counter')
    expect(button).to_have_text('count is 0')
    pane.object = Clashes()
    expect(page.locator('pre')).to_contain_text('"name":"n"')
    expect(button).to_have_count(0)
    pane.object = None
    expect(page.locator('pre')).to_have_count(0)
    pane.object = other
    expect(button).to_have_text('count is 3')
    widget.value = 1
    other.value = 1
    expect(button).to_have_text('count is 1')
    button.click()
    wait_until(lambda: other.value == 2, page)
    assert widget.value == 1


def test_anywidget_class_newer_than_the_page(page):
    layout = Column(AnyWidget(Counter()))

    serve_component(page, layout)

    expect(page.locator('.counter')).to_have_text('count is 0')

    class New(anywidget.AnyWidget):
        _esm = SHOW
        _names = traitlets.List(['value']).tag(sync=True)
        value = traitlets.Int(1).tag(sync=True)

    layout[0].object = New()
    expect(page.locator('pre')).to_have_text(['{"value":1}'])
    layout.append(AnyWidget(New(value=2)))
    expect(page.locator('pre')).to_have_text(['{"value":1}', '{"value":2}'])
    page.reload()
    expect(page.locator('pre')).to_have_text(['{"value":1}', '{"value":2}'])


def test_anywidget_hot_reload(page):
    widget = Counter()

    serve_component(page, AnyWidget(widget))

    button = page.locator('.counter')
    expect(button).to_have_text('count is 0')
    widget._css = '.counter { color: rgb(4, 5, 6); }'
    expect(button).to_have_css('color', 'rgb(4, 5, 6)')
    widget._esm = COUNTER.replace('count is', 'now at')
    expect(button).to_have_text('now at 0')
    button.click()
    expect(button).to_have_text('now at 1')
    wait_until(lambda: widget.value == 1, page)


@pytest.mark.parametrize('export', ['export default { render }', 'export { render }'])
def test_anywidget_esm_from_url(page, export):
    page.route('https://example.com/counter.js', lambda route: route.fulfill(
        body=COUNTER.replace('export default { render }', export), content_type='text/javascript', headers={'Access-Control-Allow-Origin': '*'}
    ))

    class Remote(anywidget.AnyWidget):
        _esm = 'https://example.com/counter.js'
        value = traitlets.Int(1).tag(sync=True)

    serve_component(page, AnyWidget(Remote()))

    expect(page.locator('.counter')).to_have_text('count is 1')


def test_anywidget_change_callback_arguments(page):
    class Arguments(anywidget.AnyWidget):
        _esm = """
        export default {
          render({ model, el }) {
            const pre = document.createElement("pre")
            const show = (m, value) => { pre.textContent = JSON.stringify([value, m.changed, m.get("other")]) }
            model.on("change:name", show)
            pre.onclick = () => model.off("change:name", show)
            pre.textContent = ">"
            const last = document.createElement("p")
            model.on("change:name", (_, value) => { last.textContent = value })
            el.append(pre, last)
          }
        }
        """
        name = traitlets.Unicode().tag(sync=True)
        other = traitlets.Int(1).tag(sync=True)

    widget = Arguments()
    serve_component(page, AnyWidget(widget))

    pre = page.locator('pre')
    expect(pre).to_have_text('>')
    widget.name = 'a'
    expect(pre).to_have_text('["a",{"name":"a"},1]')
    pre.click()
    widget.name = 'b'
    widget.name = 'c'
    # This handler was added later, so the removed one would have run before it.
    expect(page.locator('p')).to_have_text('c')
    expect(pre).to_have_text('["a",{"name":"a"},1]')


def test_anywidget_send_state_shows_changes_made_in_place(page):
    class Items(anywidget.AnyWidget):
        _esm = """
        export default {
          render({ model, el }) {
            const pre = document.createElement("pre")
            const update = () => { pre.textContent = JSON.stringify(model.get("items")) }
            model.on("change:items", update)
            update()
            el.append(pre)
          }
        }
        """
        items = traitlets.List([1]).tag(sync=True)

    widget = Items()
    serve_component(page, AnyWidget(widget))

    expect(page.locator('pre')).to_have_text('[1]')
    widget.items.append(2)
    widget.send_state('items')
    expect(page.locator('pre')).to_have_text('[1,2]')


def test_anywidget_send_state_shows_binary_changes_made_in_place(page):
    class Array(anywidget.AnyWidget):
        _esm = """
        export default {
          render({ model, el }) {
            const pre = document.createElement("pre")
            const update = () => {
              const { buffer, byteOffset, byteLength } = model.get("data")
              pre.textContent = new Uint8Array(buffer, byteOffset, byteLength).join()
            }
            model.on("change:data", update)
            update()
            el.append(pre)
          }
        }
        """
        data = traitlets.Any().tag(sync=True, to_json=lambda value, _: memoryview(bytes(value)))

    widget = Array(data=bytearray([1, 2]))
    serve_component(page, AnyWidget(widget))

    expect(page.locator('pre')).to_have_text('1,2')
    widget.data[0] = 7
    widget.send_state('data')
    expect(page.locator('pre')).to_have_text('7,2')


class Exposed(anywidget.AnyWidget):
    """Has its model in window.m and nothing to see."""

    _esm = """
    export default {
      render({ model, el }) {
        window.m = model
        el.textContent = "ready"
      }
    }
    """

    value = traitlets.Int(0).tag(sync=True)
    other = traitlets.Int(0).tag(sync=True)


def serve_exposed(page, widget, *siblings):
    pane = AnyWidget(widget)
    serve_component(page, Row(pane, *siblings))
    expect(page.get_by_text('ready')).to_be_visible()
    return pane


SAVE_AND_SEND = """() => {
  for (let i = 1; i <= 12; i++) {
    m.set("value", i)
    m.set("other", -i)
    m.save_changes()
    m.send(i)
  }
}"""


def test_anywidget_saves_and_messages_arrive_in_order(page):
    widget, log = Exposed(), []
    widget.on_msg(lambda _, msg, buffers: log.append((msg, widget.value, widget.other)))
    serve_exposed(page, widget)
    page.evaluate(SAVE_AND_SEND)
    wait_until(lambda: len(log) == 12, page)
    assert log == [(i, i, -i) for i in range(1, 13)]


class Sender(anywidget.AnyWidget):
    """Has its model in window.sender, to send from another widget than Exposed."""

    _esm = "export default { render({ model }) { window.sender = model } }"


@pytest.mark.parametrize('sender', ['m', 'sender'])
def test_anywidget_saves_and_messages_stay_in_order_behind_other_edits(page, sender):
    widget, other, log = Exposed(), Sender(), []
    for w in (widget, other):
        w.on_msg(lambda _, msg, buffers: log.append((msg, widget.value, text.value_input)))
    text = TextInput()
    serve_exposed(page, widget, text, AnyWidget(other))
    page.wait_for_function('window.sender != null')
    # The edit of the text is still waiting when the first events arrive.
    page.evaluate("""async (sender) => {
      const input = Bokeh.documents[0].roots().flatMap((r) => [...r.references()])
        .find((model) => "value_input" in model.attributes)
      input.value_input = "typed"
      for (let i = 1; i <= 60; i++) {
        m.set("value", i)
        m.save_changes()
        window[sender].send(i)
        await new Promise((resolve) => setTimeout(resolve, 3))
      }
    }""", sender)
    wait_until(lambda: len(log) == 60, page)
    assert log == [(i, i, 'typed') for i in range(1, 61)]


def test_anywidget_saves_and_messages_stay_in_order_with_threads(page, threads):
    started, release = threading.Event(), threading.Event()

    class Slow(Exposed):
        @traitlets.validate('value')
        def _clamp(self, proposal):
            if proposal.value == 12:
                started.set()
                release.wait(10)
            return min(proposal.value, 11)

    widget, log = Slow(), []
    widget.on_msg(lambda _, msg, buffers: log.append((msg, widget.value)))
    serve_exposed(page, widget)
    page.evaluate(SAVE_AND_SEND)
    try:
        assert started.wait(5)
        # Time for a message that doesn't wait for the save before it.
        page.wait_for_timeout(200)
        assert log == [(i, i) for i in range(1, 12)]
    finally:
        release.set()
    wait_until(lambda: len(log) == 12, page)
    assert log[-1] == (12, 11)
    page.wait_for_function('m.get("value") === 11')


def test_anywidget_message_waits_for_the_save_of_another_widget(page, threads):
    started, release = threading.Event(), threading.Event()

    class Slow(Exposed):
        @traitlets.validate('value')
        def _clamp(self, proposal):
            started.set()
            release.wait(10)
            return min(proposal.value, 5)

    widget, sender, log = Slow(), Sender(), []
    sender.on_msg(lambda _, msg, buffers: log.append((msg, widget.value)))
    serve_exposed(page, widget, AnyWidget(sender))
    page.wait_for_function('window.sender != null')
    page.evaluate('m.set("value", 8); m.save_changes(); sender.send("commit")')
    try:
        assert started.wait(5)
        # Time for a message that doesn't wait for the save before it.
        page.wait_for_timeout(200)
        assert log == []
    finally:
        release.set()
    wait_until(lambda: log == [('commit', 5)], page)


def test_anywidget_sessions_do_not_skip_validators_of_each_other(page, context, threads):
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    class Slow(Exposed):
        @traitlets.validate('value', 'other')
        def _clamp(self, proposal):
            if proposal.trait.name == 'value':
                started.set()
                release.wait(10)
            return min(proposal.value, 5)

    widget, log = Slow(), []

    def on_msg(*_):
        log.append((widget.value, widget.other))
        done.set()

    widget.on_msg(on_msg)
    _, port = serve_component(page, lambda: AnyWidget(widget))
    other = context.new_page()
    other.goto(f'http://localhost:{port}')
    for p in (page, other):
        p.wait_for_function('window.m != null')
    page.evaluate('m.set("value", 8); m.save_changes()')
    try:
        assert started.wait(5)
        other.evaluate('m.set("other", 9); m.save_changes(); m.send("commit")')
        # Time for a save that doesn't wait for the one of the other session.
        assert not done.wait(0.5)
    finally:
        release.set()
    wait_until(lambda: log == [(5, 5)], page)
    for p in (page, other):
        p.wait_for_function('m.get("value") === 5 && m.get("other") === 5')


def test_anywidget_command_is_answered_to_the_page_that_sent_it(page, context):
    class Echo(Exposed):
        _esm = """
        export default {
          render({ model, experimental }) {
            window.msgs = []
            model.on("msg:custom", (msg, buffers) => msgs.push([msg.kind, buffers.length]))
            window.ask = async () => {
              const [response, buffers] = await experimental.invoke("echo", "hello")
              return [response, buffers[0].getUint8(0)]
            }
          }
        }
        """

        @anywidget.experimental.command
        def echo(self, msg, buffers):
            self.send({'kind': 'called'})
            return msg, [b'A']

    widget = Echo()
    _, port = serve_component(page, lambda: Row(AnyWidget(widget)))
    other = context.new_page()
    other.goto(f'http://localhost:{port}')
    for p in (page, other):
        p.wait_for_function('window.ask != null')
    assert page.evaluate('ask()') == ['hello', 65]
    widget.send({'kind': 'last'})
    for p in (page, other):
        p.wait_for_function('msgs.at(-1)?.[0] === "last"')
    assert page.evaluate('msgs') == [['called', 0], ['anywidget-command-response', 1], ['last', 0]]
    assert other.evaluate('msgs') == [['called', 0], ['last', 0]]


def test_anywidget_command_without_a_payload(page):
    class Ping(Exposed):
        _esm = "export default { render({ experimental }) { window.invoke = experimental.invoke } }"

        @anywidget.experimental.command
        def ping(self, msg, buffers):
            return [msg], buffers

    serve_component(page, AnyWidget(Ping()))
    page.wait_for_function('window.invoke != null')
    for args, received in [('', None), (', undefined', None), (', null', None), (', 0', 0), (', {a: 1}', {'a': 1})]:
        assert page.evaluate(f'invoke("ping"{args}).then(([response]) => response)') == [received]


@pytest.mark.parametrize('names', [('category', 'selected'), ('selected', 'category')])
def test_anywidget_observer_corrects_a_trait_of_the_same_save(page, names):
    class Selection(Exposed):
        category = traitlets.Int(0).tag(sync=True)
        selected = traitlets.Int(10).tag(sync=True)

        @traitlets.observe('category')
        def _clear(self, _):
            self.selected = 0

    widget = Selection()
    widget.on_msg(lambda *_: widget.send(widget.selected))
    pane = serve_exposed(page, widget)
    page.evaluate("""(names) => {
      m.on("msg:custom", (msg) => { window.result = [msg, m.get("selected")] })
      names.forEach((name) => m.set(name, 20))
      m.save_changes()
      m.send("commit")
    }""", names)
    page.wait_for_function('window.result != null')
    assert page.evaluate('result') == [0, 0]
    assert (widget.category, widget.selected, pane.component.selected) == (20, 0, 0)


@pytest.mark.parametrize('saves, expected', [
    ([{'value': 8}, {'value': 2}], (2, 0)),
    ([{'value': 'invalid'}, {'value': 2}], (2, 0)),
    ([{'value': 2}, {'value': 8}], (5, 0)),
    ([{'value': 8}, {'other': 3}], (5, 3)),
    ([{'value': 1, 'other': 1}, {'other': 20}], (1, 20)),
    ([{'value': 1}, {'value': 2}], (2, 20)),
], ids=['coerced', 'rejected', 'last-coerced', 'other-trait', 'observer', 'observer-only'])
def test_anywidget_correction_does_not_undo_a_later_save(page, saves, expected):
    class Clamped(Exposed):
        @traitlets.validate('value')
        def _clamp(self, proposal):
            return min(proposal.value, 5)

    widget = Clamped()
    if expected[1] == 20:
        widget.observe(lambda e: setattr(widget, 'other', e.new * 10), 'value')
    widget.on_msg(lambda *_: widget.send('done'))
    pane = serve_exposed(page, widget)
    page.evaluate("""(saves) => {
      m.on("msg:custom", () => { window.state = [m.get("value"), m.get("other")] })
      for (const save of saves) {
        Object.entries(save).forEach(([name, value]) => m.set(name, value))
        m.save_changes()
      }
      m.send("last")
    }""", saves)
    page.wait_for_function('window.state != null')
    assert tuple(page.evaluate('state')) == expected
    assert (widget.value, widget.other) == (pane.component.value, pane.component.other) == expected
    widget.value = 4
    page.wait_for_function('m.get("value") === 4')


def test_anywidget_python_change_after_a_save_in_initialize(page):
    class Early(Exposed):
        _esm = Exposed._esm.replace('render(', """initialize({ model }) {
            model.set("value", 1)
            model.save_changes()
          },
          render(""", 1)

    widget = Early()
    serve_exposed(page, widget)
    wait_until(lambda: widget.value == 1, page)
    widget.value = 7
    page.wait_for_function('m.get("value") === 7')


def test_anywidget_buffers_from_an_iframe(page):
    class Buffers(Exposed):
        data = traitlets.Any().tag(sync=True)

    widget = Buffers()
    serve_exposed(page, widget)
    page.evaluate("""() => {
      const frame = document.createElement("iframe")
      document.body.append(frame)
      const view = new frame.contentWindow.Uint8Array([9, 8, 7]).subarray(1)
      m.set("data", {raw: view.buffer, nested: [view.buffer, view]})
      m.save_changes()
    }""")
    wait_until(lambda: widget.data == {'raw': b'\x09\x08\x07', 'nested': [b'\x09\x08\x07', b'\x08\x07']}, page)
    page.evaluate('m.set("data", new (document.querySelector("iframe").contentWindow.ArrayBuffer)(2)); m.save_changes()')
    wait_until(lambda: widget.data == bytes(2), page)
    assert page.evaluate('m.get("data") instanceof DataView')


def test_anywidget_traits_are_sent_as_one_message(page):
    sent, received = [], []

    def record(events, data):
        if isinstance(data, str) and '"events"' in data:
            events.extend(json.loads(data)['events'])

    def observe(ws):
        ws.on('framesent', lambda data: record(sent, data))
        ws.on('framereceived', lambda data: record(received, data))

    page.on('websocket', observe)
    widget = Exposed()
    text = TextInput()
    serve_exposed(page, widget, text)
    sent.clear()
    received.clear()
    page.evaluate('m.set("value", 1); m.set("other", 2); m.save_changes(); m.save_changes()')
    wait_until(lambda: widget.other == 2, page)
    with widget.hold_sync():
        widget.value = 10
        widget.other = 11
    page.wait_for_function('m.get("other") === 11')
    # A property that is patched, to see that those are recorded.
    page.locator('input').fill('typed')
    wait_until(lambda: text.value_input == 'typed', page)
    text.placeholder = 'changed'
    expect(page.locator('input')).to_have_attribute('placeholder', 'changed')
    for events, patched in [(sent, 'value_input'), (received, 'placeholder')]:
        attrs = {event['attr'] for event in events if event['kind'] == 'ModelChanged'}
        assert patched in attrs
        assert 'traits' not in attrs
        assert len([event for event in events if event['kind'] == 'MessageSent' and '"save"' in json.dumps(event)]) == 1


def test_anywidget_held_traits_change_together(page):
    widget = Exposed()
    pane = serve_exposed(page, widget)
    page.evaluate("""() => {
      window.seen = []
      for (const name of ["value", "other"]) {
        m.on(`change:${name}`, () => seen.push([m.get("value"), m.get("other")]))
      }
    }""")
    with widget.hold_sync():
        widget.value = 10
        widget.other = 11
    page.wait_for_function('seen.length === 2')
    pane.component.param.update(value=20, other=21)
    page.wait_for_function('seen.length === 4')
    assert page.evaluate('seen') == [[10, 11]] * 2 + [[20, 21]] * 2


def test_anywidget_held_traits_are_not_sent_when_a_page_opens(page, context):
    widget = Exposed()
    _, port = serve_component(page, AnyWidget(widget))
    page.wait_for_function('window.m != null')
    page.evaluate("""() => {
      window.seen = []
      m.on("change:value change:other", () => seen.push([m.get("value"), m.get("other")]))
      m.on("msg:custom", (msg) => seen.push(msg))
    }""")
    with widget.hold_sync():
        widget.value = 10
        other = context.new_page()
        other.goto(f'http://localhost:{port}')
        other.wait_for_function('window.m != null')
        widget.send('held')
        page.wait_for_function('seen.includes("held")')
        widget.other = 11
    page.wait_for_function('seen.length >= 3')
    assert page.evaluate('seen') == ['held', [10, 11], [10, 11]]
    other.wait_for_function('m.get("value") === 10 && m.get("other") === 11')


class Reporter(Exposed):
    """Sends a message from an observer, which runs before the pane's own."""

    _esm = """
    export default {
      render({ model }) {
        const seen = []
        model.on("msg:custom", (msg) => seen.push([msg, model.get("value"), model.get("other")]));
        (window.views ??= []).push({ model, seen })
      }
    }
    """

    @traitlets.observe('value')
    def report(self, _):
        self.send('changed')


@pytest.mark.parametrize('sessions', [False, True])
def test_anywidget_message_of_an_observer_follows_the_save(page, context, sessions):
    widget = Reporter()
    widget.on_msg(lambda *_: widget.send('done'))
    pages = [page]
    if sessions:
        _, port = serve_component(page, lambda: AnyWidget(widget))
        pages.append(context.new_page())
        pages[1].goto(f'http://localhost:{port}')
    else:
        serve_component(page, Row(AnyWidget(widget), AnyWidget(widget)))
    views = 1 if sessions else 2
    for p in pages:
        p.wait_for_function(f'window.views?.length === {views}')
    page.evaluate("""() => {
      const { model } = views[0]
      model.set("value", 2)
      model.set("other", 3)
      model.save_changes()
      model.send("commit")
    }""")
    for p in pages:
        p.wait_for_function('views.every(({ seen }) => seen.length === 2)')
        assert p.evaluate('views.map(({ seen }) => seen)') == [[['changed', 2, 3], ['done', 2, 3]]] * views


@pytest.mark.parametrize('name', ['value', 'other'])
def test_anywidget_nested_save_notifies_once(page, name):
    class Derived(anywidget.AnyWidget):
        _esm = """
        export default {
          initialize({ model }) {
            model.on("change:NAME", () => {
              model.set("derived", model.get("NAME") * 10)
              model.save_changes()
              model.save_changes()
            })
          },
          render({ model }) {
            window.m = model
            window.seen = []
            model.on("change", () => seen.push(["value", "other", "derived"].map((name) => model.get(name))))
          }
        }
        """.replace('NAME', name)

        value = traitlets.Int(0).tag(sync=True)
        other = traitlets.Int(0).tag(sync=True)
        derived = traitlets.Int(0).tag(sync=True)

    widget = Derived()
    serve_component(page, AnyWidget(widget))
    page.wait_for_function('window.m != null')
    page.evaluate('m.set("value", 1); m.set("other", 2); m.save_changes()')
    first = [1, 2, 10 if name == 'value' else 20]
    assert page.evaluate('seen') == [first]
    wait_until(lambda: [widget.value, widget.other, widget.derived] == first, page)
    with widget.hold_sync():
        widget.value = 4
        widget.other = 5
    second = [4, 5, 40 if name == 'value' else 50]
    wait_until(lambda: widget.derived == second[2], page)
    assert page.evaluate('seen') == [first, second]


@pytest.mark.parametrize('source', ['browser', 'python'])
@pytest.mark.parametrize('name', ['other', 'value'])
def test_anywidget_nested_save_notifies_each_trait_once(page, source, name):
    widget, msgs = Exposed(), []
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    serve_exposed(page, widget)
    page.evaluate("""(name) => {
      m.on(`change:${name}`, () => { m.set("value", 20); m.save_changes() })
      m.on("change:value", () => m.send(m.get("value")))
      m.on("change", () => m.send("done"))
    }""", name)
    if source == 'browser':
        page.evaluate('m.set("other", 1); m.set("value", 2); m.save_changes()')
    else:
        with widget.hold_sync():
            widget.other = 1
            widget.value = 2
    wait_until(lambda: 'done' in msgs, page)
    assert msgs == [20, 'done']
    assert (widget.other, widget.value) == (1, 20)


@pytest.mark.parametrize('source', ['browser', 'python'])
@pytest.mark.parametrize('selected', [2, 3])
def test_anywidget_nested_saves_back_to_the_same_value_notify_once(page, source, selected):
    class Select(Exposed):
        category = traitlets.Int(0).tag(sync=True)
        selected = traitlets.Int(1).tag(sync=True)

    widget, msgs = Select(), []
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    serve_exposed(page, widget)
    # A new category clears the selection, and an empty selection becomes the category's default.
    page.evaluate("""() => {
      const select = (value) => { m.set("selected", value); m.save_changes() }
      m.on("change:category", () => select(0))
      m.on("change:selected", (_, value) => value === 0 ? select(m.get("category") * 2) : m.send(value))
      m.on("change", () => m.send("done"))
    }""")
    if source == 'browser':
        page.evaluate('(value) => { m.set("category", 1); m.set("selected", value); m.save_changes() }', selected)
    else:
        with widget.hold_sync():
            widget.category = 1
            widget.selected = selected
    wait_until(lambda: 'done' in msgs, page)
    assert msgs == [2, 'done']
    assert (widget.category, widget.selected) == (1, 2)


@pytest.mark.parametrize('source', ['browser', 'python'])
def test_anywidget_replaced_buffer_is_released(page, source):
    class Payload(Exposed):
        payload = traitlets.Bytes().tag(sync=True)

    widget = Payload()
    serve_exposed(page, widget)
    if source == 'browser':
        page.evaluate('m.set("value", 1); m.set("payload", new Uint8Array(1000)); m.save_changes()')
        wait_until(lambda: len(widget.payload) == 1000, page)
    else:
        with widget.hold_sync():
            widget.value = 1
            widget.payload = bytes(1000)
        page.wait_for_function('m.get("payload").byteLength === 1000')
    page.evaluate('window.replaced = new WeakRef(m.model.traits.payload), null')
    widget.payload = b'y'
    page.wait_for_function('m.get("payload").byteLength === 1')
    session = page.context.new_cdp_session(page)

    def released():
        session.send('HeapProfiler.collectGarbage')
        return page.evaluate('replaced.deref() === undefined')

    wait_until(released, page)


def test_anywidget_change_event_is_only_for_traits(page):
    widget = Exposed()
    pane = serve_exposed(page, widget)
    page.evaluate("""() => {
      window.seen = []
      m.on("change", () => seen.push(m.get("value")))
      m.on("msg:custom", (msg) => seen.push(msg))
    }""")
    pane.width = 280
    page.wait_for_function('m.model.width === 280')
    widget.send('resized')
    page.wait_for_function('seen.includes("resized")')
    assert page.evaluate('seen') == ['resized']


@pytest.mark.parametrize('raises', [False, True])
def test_anywidget_change_event_runs_once_after_held_updates(page, raises):
    widget = Exposed()

    def on_msg(*_):
        with hold():
            for i in (1, 2):
                widget.value = i
                widget.send(f'sent {i}')

    widget.on_msg(on_msg)
    serve_exposed(page, widget)
    page.evaluate("""(raises) => {
      window.seen = []
      m.on("change:value", () => seen.push(["value", m.get("value")]))
      m.on("change", () => {
        seen.push(["change", m.get("value")])
        if (raises) { throw new Error("must not stop the messages") }
      })
      m.on("msg:custom", (msg) => seen.push(msg))
      m.send("start")
    }""", raises)
    page.wait_for_function('seen.length === 5')
    assert page.evaluate('seen') == [['value', 1], 'sent 1', ['value', 2], 'sent 2', ['change', 2]]


def test_anywidget_arrays_are_not_converted_to_entries(page):
    class Items(Exposed):
        data = traitlets.List([1, 2]).tag(sync=True)

    widget = Items()
    serve_exposed(page, widget)
    assert page.evaluate("""() => {
      const { entries } = Object
      let arrays = 0
      Object.entries = (value) => { arrays += Array.isArray(value); return entries(value) }
      try {
        m.set("data", [3, [4]])
        m.save_changes()
      } finally {
        Object.entries = entries
      }
      return [arrays, m.get("data")]
    }""") == [0, [3, [4]]]
    wait_until(lambda: widget.data == [3, [4]], page)


def test_anywidget_values_equal_only_in_python(page):
    np = pytest.importorskip('numpy')

    class Typed(Exposed):
        flag = traitlets.Dict({'v': 1}).tag(sync=True)
        data = traitlets.Any().tag(sync=True)

    widget = Typed(data=np.arange(3, dtype='int32'))
    serve_exposed(page, widget)
    assert page.evaluate('[m.get("flag").v, m.get("data").dtype]') == [1, 'int32']
    widget.flag['v'] = True
    widget.send_state('flag')
    page.wait_for_function('m.get("flag").v === true')
    widget.data = np.arange(3, dtype='float32')
    page.wait_for_function('m.get("data").dtype === "float32"')
    page.evaluate('m.set("flag", {v: false}); m.save_changes(); m.set("flag", {v: 0}); m.save_changes()')
    wait_until(lambda: type(widget.flag['v']) is int and widget.flag['v'] == 0, page)
    assert page.evaluate('m.get("flag").v') == 0


def test_anywidget_edited_buffer_is_saved(page):
    class Buffer(Exposed):
        data = traitlets.Bytes(b'xy').tag(sync=True)
        nested = traitlets.Dict({'a': [b'xy']}).tag(sync=True)

    widget = Buffer()
    serve_exposed(page, widget)
    assert page.evaluate("""() => {
      let changes = 0
      m.on("change:data", () => { changes += 1 })
      const data = m.get("data")
      const nested = m.get("nested")
      data.setUint8(0, 65)
      nested.a[0].setUint8(0, 66)
      m.set("data", data)
      m.set("nested", nested)
      m.save_changes()
      return [changes, m.get("data").getUint8(0), m.get("data") === m.get("data")]
    }""") == [1, 65, True]
    wait_until(lambda: (widget.data, widget.nested) == (b'Ay', {'a': [b'By']}), page)


@pytest.mark.parametrize('nested', [False, True])
def test_anywidget_reused_buffer_is_saved_again(page, nested):
    class Buffer(Exposed):
        data = traitlets.Any(b'xy').tag(sync=True)

    widget = Buffer()
    widget.on_msg(lambda *_: widget.send('done'))
    serve_exposed(page, widget)
    page.evaluate("""(nested) => {
      const first = () => (nested ? m.get("data")[0] : m.get("data")).getUint8(0)
      window.seen = []
      m.on("change:data", () => seen.push(first()))
      m.on("msg:custom", () => { window.state = [...seen, first()] })
      const a = new Uint8Array([3, 4])
      for (const value of [3, 6]) {
        a[0] = value
        m.set("data", nested ? [a.buffer] : a.buffer)
        m.save_changes()
      }
      a[0] = 9
      m.send("last")
    }""", nested)
    page.wait_for_function('window.state != null')
    assert page.evaluate('state') == [3, 6, 6]
    assert widget.data == ([b'\x06\x04'] if nested else b'\x06\x04')


def test_anywidget_edit_of_an_unsaved_value_is_saved(page):
    class Items(Exposed):
        data = traitlets.List([1, 2]).tag(sync=True)

    widget = Items()
    serve_exposed(page, widget)
    assert page.evaluate("""() => {
      m.set("data", [3, 4])
      m.get("data")[0] = 6
      const same = m.get("data") === m.get("data")
      m.save_changes()
      return [same, m.get("data"), m.get("data") === m.get("data")]
    }""") == [True, [6, 4], True]
    wait_until(lambda: widget.data == [6, 4], page)
    # An edit that is dropped by setting the saved value again.
    assert page.evaluate('m.get("data")[0] = 7, m.set("data", [6, 4]), m.save_changes(), m.get("data")') == [6, 4]


@pytest.mark.parametrize('rerendered', [False, True])
def test_anywidget_value_set_without_a_change_does_not_undo_an_update(page, rerendered):
    widget = Exposed()
    widget.on_msg(lambda *_: widget.send('done'))
    pane = serve_exposed(page, widget)
    page.evaluate('m.set("other", m.get("other"))')
    if rerendered:
        widget._esm = widget._esm.replace('ready', 'again')
        expect(page.get_by_text('again')).to_be_visible()
    page.evaluate("""() => {
      window.seen = []
      m.on("change:other", (model, value) => seen.push([value, m.get("other")]))
      m.on("msg:custom", (msg) => seen.push(msg))
    }""")
    widget.other = 2
    widget.send('updated')
    page.wait_for_function('seen.includes("updated")')
    page.evaluate('m.set("value", 1); m.save_changes(); m.send("commit")')
    page.wait_for_function('seen.includes("done")')
    assert page.evaluate('seen') == [[2, 2], 'updated', 'done']
    assert (widget.value, widget.other, pane.component.other) == (1, 2, 2)


@pytest.mark.parametrize('source', ['browser', 'python'])
def test_anywidget_change_to_nan(page, source):
    class Number(Exposed):
        number = traitlets.Float(1).tag(sync=True)

    widget = Number()
    serve_exposed(page, widget)
    page.evaluate('window.seen = []; void m.on("change:number", () => seen.push(String(m.get("number"))))')
    if source == 'browser':
        page.evaluate('m.set("number", NaN); m.save_changes()')
        wait_until(lambda: widget.number != widget.number, page)
    else:
        widget.number = float('nan')
    page.wait_for_function('seen.length > 0')
    assert page.evaluate('seen') == ['NaN']


def test_anywidget_edit_survives_an_update_until_it_is_saved(page):
    widget = Exposed()
    serve_exposed(page, widget)
    page.evaluate('m.on("msg:custom", (msg) => { window.reply = msg }); m.set("other", 5)')
    with widget.hold_sync():
        widget.value = 1
        widget.other = 2
    widget.send('updated')
    page.wait_for_function('window.reply === "updated"')
    assert page.evaluate('[m.get("value"), m.get("other")]') == [1, 5]
    page.evaluate('m.save_changes()')
    wait_until(lambda: widget.other == 5, page)


@pytest.mark.parametrize('edit', [None, 2, 5])
def test_anywidget_update_does_not_notify_of_an_unsaved_edit(page, edit):
    widget, requests = Exposed(), []
    pane = serve_exposed(page, widget)
    widget.on_msg(lambda _, msg, buffers: requests.append((msg, widget.value, pane.component.value)))
    page.evaluate("""(edit) => {
      m.on("change:value", (_, value) => m.send(value))
      m.on("change:other", (_, value) => m.send(`other ${value}`))
      m.on("change", () => m.send("change"))
      m.on("msg:custom", (msg) => { window.reply = msg })
      if (edit !== null) { m.set("value", edit) }
    }""", edit)
    widget.value = 2
    widget.other = 1
    widget.send('updated')
    page.wait_for_function('window.reply === "updated"')
    page.evaluate('m.save_changes(); m.send("done")')
    wait_until(lambda: bool(requests) and requests[-1][0] == 'done', page)
    update = [('other 1', 2, 2), ('change', 2, 2)]
    if edit == 5:
        expected = [*update, (5, 5, 5), ('change', 5, 5), ('done', 5, 5)]
    else:
        expected = [(2, 2, 2), ('change', 2, 2), *update, ('done', 2, 2)]
    assert requests == expected


@pytest.mark.parametrize('first', [True, False], ids=['earlier-trait', 'same-trait'])
def test_anywidget_handler_that_sets_a_trait_without_saving(page, first):
    widget, requests = Exposed(), []
    pane = serve_exposed(page, widget)
    page.evaluate("""() => {
      window.order = []
      for (const name of ["value", "other"]) { m.on(`change:${name}`, () => order.push(name)) }
    }""")
    with widget.hold_sync():
        widget.value = widget.other = 1
    page.wait_for_function('order.length === 2')
    # Traits of one update are notified in the order in which it has them.
    earlier, later = page.evaluate('order')
    widget.on_msg(lambda _, msg, buffers: requests.append((msg, getattr(widget, later), getattr(pane.component, later))))
    page.evaluate("""([name, later]) => {
      m.on(`change:${name}`, () => {
        if (m.get(later) !== 9) {
          m.set(later, 9)
          requestAnimationFrame(() => m.save_changes())
        }
      })
      m.on(`change:${later}`, (_, value) => m.send(value))
    }""", [earlier if first else later, later])
    with widget.hold_sync():
        widget.value = widget.other = 2
    wait_until(lambda: bool(requests), page)
    page.evaluate('m.send("done")')
    wait_until(lambda: requests[-1][0] == 'done', page)
    assert requests == [(9, 9, 9), ('done', 9, 9)]


def test_anywidget_saves_only_what_changed(page):
    widget, msgs, states = Exposed(), [], []
    set_state = widget.set_state
    widget.set_state = lambda state: (states.append(state), set_state(state))
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    serve_exposed(page, widget)
    # Python may have changed the other trait without the page knowing yet.
    page.evaluate("""() => {
      m.set("other", 0)
      m.save_changes()
      m.set("value", 1)
      m.set("other", 0)
      m.save_changes()
      m.send("done")
    }""")
    wait_until(lambda: msgs == ['done'], page)
    assert states == [{'value': 1}]


@pytest.mark.parametrize('value', [2, 0])
def test_anywidget_changed_while_its_dynamic_tab_is_hidden(page, value):
    class Tracked(Counter):
        _esm = COUNTER.replace('export default { render }', """
        export default {
          initialize({ model }) {
            window.seen = []
            model.on("change:value", () => seen.push(model.get("value")))
          },
          render
        }""")

    widget = Tracked()
    tabs = Tabs(('Counter', AnyWidget(widget)), ('Other', 'elsewhere'), dynamic=True)
    serve_component(page, tabs)
    counter = page.locator('.counter')
    counter.click()
    expect(counter).to_have_text('count is 1')
    wait_until(lambda: widget.value == 1, page)
    page.get_by_text('Other', exact=True).click()
    expect(page.get_by_text('elsewhere')).to_be_visible()
    expect(counter).to_have_count(0)
    widget.value = value
    page.get_by_text('Counter', exact=True).click()
    expect(counter).to_have_text(f'count is {value}')
    assert page.evaluate('seen') == [1, value]
    counter.click()
    wait_until(lambda: widget.value == value + 1, page)
    expect(counter).to_have_text(f'count is {value + 1}')


def test_anywidget_equal_python_assignment_needs_send_state(page):
    np = pytest.importorskip('numpy')

    class Typed(Exposed):
        flag = traitlets.Dict({'v': False}).tag(sync=True)
        data = traitlets.Any().tag(sync=True)

    widget = Typed(data=np.array([1], dtype='int32'))
    serve_exposed(page, widget)
    page.evaluate("""() => {
      window.seen = []
      m.on("msg:custom", () => seen.push([typeof m.get("flag").v, m.get("data").dtype]))
    }""")
    widget.flag = {'v': 0}
    widget.data = np.array([1], dtype='float32')
    widget.send('assigned')
    widget.send_state(['flag', 'data'])
    widget.send('sent')
    page.wait_for_function('seen.length === 2')
    # traitlets doesn't notify about the assignments.
    assert page.evaluate('seen') == [['boolean', 'int32'], ['number', 'float32']]


@pytest.mark.parametrize('first', ['save', 'send'])
def test_anywidget_first_event_of_a_replaced_widget(page, first):
    msgs = []
    pane = AnyWidget(Counter())
    serve_component(page, pane)
    expect(page.locator('.counter')).to_be_visible()
    widget = Exposed()
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    pane.object = widget
    expect(page.get_by_text('ready')).to_be_visible()
    if first == 'save':
        page.evaluate('m.set("value", 2); m.save_changes()')
        wait_until(lambda: widget.value == 2, page)
    else:
        page.evaluate('m.send("hi")')
        wait_until(lambda: msgs == ['hi'], page)


def test_anywidget_replacement_gets_messages_once_it_is_ready(page, context):
    class Loader(anywidget.AnyWidget):
        _esm = """
        export default {
          render({ model }) {
            window.seen = []
            model.on("msg:custom", (msg) => seen.push([msg, model.get("value")]))
            model.send("ready")
          }
        }
        """
        value = traitlets.Int(0).tag(sync=True)

    old, new, ready = Exposed(), Loader(), []
    pane = AnyWidget(old)

    def replace(*_):
        pane.object = new
        # The other page doesn't show the new widget yet.
        new.value = 1

    def on_ready(*_):
        ready.append(1)
        if len(ready) == 2:
            new.send('load')

    old.on_msg(replace)
    new.on_msg(on_ready)
    _, port = serve_component(page, pane)
    other = context.new_page()
    other.goto(f'http://localhost:{port}')
    for p in (page, other):
        p.wait_for_function('window.m != null')
    page.evaluate('m.send("replace")')
    for p in (page, other):
        p.wait_for_function('window.seen?.length > 0')
        assert p.evaluate('seen') == [['load', 1]]


def test_anywidget_traits_and_keys_named_constructor(page):
    class Names(Exposed):
        constructor = traitlets.Unicode('var').tag(sync=True)
        plain = traitlets.Bytes(b'ab').tag(sync=True)
        data = traitlets.Dict({'constructor': 'abc', 'blob': b'xy'}).tag(sync=True)

    widget, msgs = Names(), []
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    serve_exposed(page, widget)
    assert page.evaluate("""() => {
      const data = m.get("data")
      return [m.get("constructor"), m.get("plain") instanceof DataView, data.constructor, data.blob instanceof DataView]
    }""") == ['var', True, 'abc', True]
    assert page.evaluate("""() => {
      let changes = 0
      m.on("change:data", () => { changes += 1 })
      // Equal to the saved value.
      m.set("data", m.get("data"))
      m.save_changes()
      const data = m.get("data")
      data.blob.setUint8(0, 65)
      m.set("constructor", "new")
      m.set("data", {...data, nested: [{constructor: 1}]})
      m.save_changes()
      m.send({constructor: "message"})
      return changes
    }""") == 1
    wait_until(lambda: msgs == [{'constructor': 'message'}], page)
    assert widget.constructor == 'new'
    assert widget.data == {'constructor': 'abc', 'blob': b'Ay', 'nested': [{'constructor': 1}]}


@pytest.mark.parametrize('bad', ['1n', '(() => { const a = []; a.push(a); return a })()'], ids=['send', 'copy'])
def test_anywidget_python_change_after_a_failed_save(page, bad):
    class Data(Exposed):
        data = traitlets.Any().tag(sync=True)

    widget = Data()
    serve_exposed(page, widget)
    page.evaluate('void m.on("msg:custom", () => { window.state = [m.get("value"), m.get("other")] })')
    assert page.evaluate(f"""() => {{
      m.set("value", 1)
      m.set("data", {bad})
      try {{ m.save_changes() }} catch (e) {{ return true }}
    }}""")
    widget.value = 5
    widget.send('done')
    page.wait_for_function('window.state != null')
    assert page.evaluate('state') == [5, 0]
    page.evaluate('m.set("other", 3); m.save_changes()')
    wait_until(lambda: widget.other == 3, page)
    assert widget.value == 5


@pytest.mark.parametrize('threaded, direct', [
    (['other', 'ready'], []),
    (['other', 'ready', 'last'], []),
    (['other'], ['last']),
], ids=['reverted', 'changed-again', 'changed-directly'])
def test_anywidget_esm_changed_while_the_document_is_busy(page, threaded, direct):
    widget = Exposed()
    original = widget._esm
    expected, done = [*threaded, *direct][-1], threading.Event()

    def set_sources(texts):
        for text in texts:
            widget._esm = original.replace('ready', text)

    def on_msg(*_):
        # Changes made in the thread wait until the callback is done.
        thread = threading.Thread(target=set_sources, args=(threaded,))
        thread.start()
        thread.join(5)
        set_sources(direct)
        done.set()

    widget.on_msg(on_msg)
    pane = serve_exposed(page, widget)
    model = next(iter(pane._component._models.values()))[0]
    page.evaluate('m.send("start")')
    wait_until(done.is_set, page)
    # Arrives after the changes that waited.
    widget.value = 42
    page.wait_for_function('m.get("value") === 42')
    expect(page.locator('.any-widget')).to_have_text(expected)
    assert model.esm == widget._esm


def test_anywidget_scheduled_change_follows_those_of_a_thread(page):
    class Styled(Exposed):
        _css = '.any-widget { color: red; }'

    widget = Styled()

    def set_value(value):
        widget._css = f'.any-widget {{ color: rgb({value}, 0, 0); }}'
        widget.value = value
        widget.send(value)

    def on_msg(*_):
        thread = threading.Thread(target=set_value, args=(1,))
        thread.start()
        thread.join(5)
        # Set directly, the browser would get it before the 1.
        state.curdoc.add_next_tick_callback(lambda: set_value(2))

    widget.on_msg(on_msg)
    serve_exposed(page, widget)
    page.evaluate("""() => {
      window.seen = []
      m.on("msg:custom", (msg) => seen.push([msg, m.get("value")]))
      m.send("start")
    }""")
    page.wait_for_function('seen.length === 2')
    assert page.evaluate('seen') == [[1, 1], [2, 2]]
    expect(page.get_by_text('ready')).to_have_css('color', 'rgb(2, 0, 0)')


def test_anywidget_messages_that_look_like_saves(page):
    widget, msgs = Exposed(), []
    widget.on_msg(lambda _, msg, buffers: msgs.append(msg))
    serve_exposed(page, widget)
    looks = [
        {'kind': 'panel-traits', 'state': {'value': 12}, 'save': 1},
        {'state': {'value': 12}, 'save': 1},
        {'content': 'nested'},
        'state',
        None,
    ]
    page.evaluate("""(msgs) => {
      window.seen = []
      m.on("msg:custom", (msg) => seen.push(msg))
      msgs.forEach((msg) => m.send(msg))
    }""", looks)
    wait_until(lambda: msgs == looks, page)
    for msg in looks:
        widget.send(msg)
    page.wait_for_function('seen.length === 5')
    assert page.evaluate('seen') == looks
    assert widget.value == page.evaluate('m.get("value")') == 0
