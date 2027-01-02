import os
import pathlib
import typing as t

import param
import pytest

pytest.importorskip("playwright")

from bokeh.models import SizeBar
from bokeh.plotting import figure
from playwright.sync_api import expect

from panel.config import config
from panel.custom import (
    AnyWidgetComponent, Child, Children, JSComponent, ReactComponent,
)
from panel.io.compile import compile_components
from panel.io.document import hold
from panel.layout import Column, Row
from panel.layout.base import ListLike
from panel.pane import Bokeh, Markdown
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

pytestmark = [pytest.mark.ui, pytest.mark.usefixtures('esm_modules')]

INIT = "A Markdown pane!"
ALT = "A different Markdown pane!"


@pytest.fixture(scope="module", autouse=True)
def set_expect_timeout():
    timeout = expect._timeout
    expect.set_options(timeout=30_000)
    try:
        yield
    finally:
        expect.set_options(timeout=timeout)


class JSUpdate(JSComponent):

    text = param.String()

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = model.text
      model.on('text', () => {
        h1.textContent = model.text;
      })
      return h1
    }
    """

class ReactUpdate(ReactComponent):

    text = param.String()

    _esm = """
    export function render({ model }) {
      const [text, setText ] = model.useState("text")
      return <h1>{text}</h1>
    }
    """

class AnyWidgetUpdate(AnyWidgetComponent):

    text = param.String()

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = model.get("text")
      model.on("change:text", () => {
        h1.textContent = model.get("text");
      })
      el.append(h1)
    }
    """

class AnyWidgetReactUpdate(AnyWidgetComponent):

    text = param.String()

    _importmap = {
        "imports": {
            "@anywidget/react": "https://esm.sh/@anywidget/react@0.2.2",
        }
    }

    _esm = """
    import * as React from "react"
    import { createRender, useModelState } from "@anywidget/react"

    function H1() {
      let [text] = useModelState("text")
      return <h1>{text}</h1>
    }

    const render = createRender(H1)

    export default { render }
    """

@pytest.mark.parametrize('component', [JSUpdate, ReactUpdate, AnyWidgetUpdate, AnyWidgetReactUpdate])
def test_update(page, component):
    example = component(text='Hello World!')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello World!')

    example.text = "Foo!"

    expect(page.locator('h1')).to_have_text('Foo!')


@pytest.mark.parametrize('prefix', [{}, {'./': 'https://cdn.example.org/app/'}], ids=['plain', 'remapped'])
def test_import_map_skips_equivalent_targets_and_keeps_new_entries(page, prefix):
    class First(JSUpdate):
        _importmap = {
            'imports': {
                **prefix, './a.js': '/a.js', 'root': '/lib.js', 'relative': './lib.js',
                'version': '/v1.js', 'same': 'https://example.org/lib.js',
            },
            'scopes': {'./app/': {'scoped': '../lib.js'}},
        }

    class Second(JSUpdate):
        _importmap = {
            'imports': {
                './a.js': '/a.js', 'root': '/lib.js', 'relative': './lib.js', 'version': '/v2.js',
                'same': 'https://example.org/lib.js', 'added': '/added.js',
            },
            'scopes': {'./app/': {'scoped': '../lib.js', 'extra': './extra.js'}},
            'integrity': {'/added.js': 'sha256-test'},
        }

    def app():
        col = Column(First(text='First'))
        col.append(Button(label='Add', on_click=lambda event: col.append(Second(text='Second'))))
        return col

    messages, _ = serve_component(page, app)
    expect(page.locator('h1')).to_have_text('First')
    page.evaluate("""() => {
      history.pushState(null, '', '/another/page')
      const add = importShim.addImportMap
      window.maps = []
      importShim.addImportMap = map => { window.maps.push(map); add(map) }
    }""")
    page.get_by_role('button', name='Add').click()
    expect(page.locator('h1')).to_have_text(['First', 'Second'])
    warnings = [m.text for m in messages if 'keeping the existing import map' in m.text]
    assert len(warnings) == 1
    assert '"version"' in warnings[0]
    assert '"root"' not in warnings[0] and '"relative"' not in warnings[0] and '"scoped"' not in warnings[0]
    assert page.evaluate('window.maps') == [{
        'imports': {'added': '/added.js'},
        'scopes': {'./app/': {'extra': './extra.js'}},
        'integrity': {'/added.js': 'sha256-test'},
    }]
    imports = page.evaluate('importShim.getImportMap().imports')
    origin = page.evaluate('location.origin')
    assert imports['version'] == origin + '/v1.js'
    assert imports['added'] == prefix.get('./', origin + '/') + 'added.js'


class AnyWidgetConflictingImportMap(AnyWidgetComponent):

    _importmap = {
        "imports": {
            "react": "https://esm.sh/react@18.2.0",
            "greeting": "data:text/javascript,export default 'Conflict'",
        }
    }

    _esm = """
    import greeting from "greeting"

    function render({ el }) {
      const h1 = document.createElement("h1")
      h1.textContent = greeting
      el.append(h1)
    }

    export default { render }
    """

def test_anywidget_import_map_conflict_keeps_other_entries(page):
    # Every AnyWidgetComponent maps react, so a later component mapping
    # it to another version conflicts; its other entries must still be
    # added and components sharing the page's React keep working.
    col = Column(AnyWidgetUpdate(text='Plain'))
    serve_component(page, col)

    expect(page.locator('h1')).to_have_text('Plain')

    col.append(AnyWidgetConflictingImportMap())

    expect(page.locator('h1').nth(1)).to_have_text('Conflict')

    col.append(AnyWidgetReactUpdate(text='React'))

    expect(page.locator('h1').nth(2)).to_have_text('React')


# The sizes of the element a component renders into and of its host.
SIZES = """
(el) => {
  while (!(el.parentNode instanceof ShadowRoot)) {
    el = el.parentElement
  }
  const container = el.getBoundingClientRect()
  const host = el.getRootNode().host.getBoundingClientRect()
  return {width: container.width, height: container.height, host_width: host.width}
}
"""


def _sizes(page):
    return page.locator('h1').evaluate(SIZES)


@pytest.mark.parametrize('component', [JSUpdate, ReactUpdate, AnyWidgetUpdate])
def test_resize_updates_container(page, component):
    example = component(text='Hello World!', width=100)

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello World!')
    wait_until(lambda: _sizes(page)['width'] == 100, page)

    example.width = 300

    wait_until(lambda: _sizes(page)['width'] == 300, page)


@pytest.mark.parametrize('component', [JSUpdate, ReactUpdate, AnyWidgetUpdate])
def test_resize_updates_container_height(page, component):
    example = component(text='Hello World!', width=200, height=50)

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello World!')
    wait_until(lambda: _sizes(page)['height'] == 50, page)

    example.height = 150

    wait_until(lambda: _sizes(page)['height'] == 150, page)


@pytest.mark.parametrize('component', [JSUpdate, ReactUpdate, AnyWidgetUpdate])
def test_resize_clears_unset_max_width(page, component):
    example = component(text='Hello World!', sizing_mode='stretch_width')

    serve_component(page, Column(example, width=600))

    expect(page.locator('h1')).to_have_text('Hello World!')
    wait_until(lambda: _sizes(page)['width'] == 600, page)

    example.max_width = 250

    wait_until(lambda: _sizes(page)['width'] == 250, page)

    example.max_width = None

    wait_until(lambda: _sizes(page)['width'] == 600, page)


@pytest.mark.parametrize('component', [JSUpdate, ReactUpdate, AnyWidgetUpdate])
def test_resize_min_width_resizes_host_and_container(page, component):
    example = component(text='Hello World!', sizing_mode='stretch_width')

    serve_component(page, Column(example, width=600))

    expect(page.locator('h1')).to_have_text('Hello World!')
    wait_until(lambda: _sizes(page)['width'] == 600, page)

    example.min_width = 700

    wait_until(lambda: (sizes := _sizes(page))['width'] == sizes['host_width'] == 700, page)

    example.min_width = None

    wait_until(lambda: (sizes := _sizes(page))['width'] == sizes['host_width'] == 600, page)


class ReactToggle(ReactComponent):

    child = Child()

    mounted = param.Boolean(default=False)

    text = param.String()

    _esm = """
    export function render({ model }) {
      const [mounted] = model.useState("mounted")
      const [text] = model.useState("text")
      const child = model.get_child("child")
      return <div><h2>{text}</h2>{mounted ? child : null}</div>
    }
    """


def test_resize_unmounted_child_does_not_abort_patch(page):
    child = ReactUpdate(text='Child', width=100)
    parent = ReactToggle(child=child, text='Before')

    serve_component(page, parent)

    expect(page.locator('h2')).to_have_text('Before')
    expect(page.locator('h1')).to_have_count(0)

    # One patch, in which the size change reaches the child's view before it rendered
    doc = next(iter(parent._documents))

    def update():
        with hold(doc):
            child.width = 200
            parent.text = 'After'

    doc.add_next_tick_callback(update)

    expect(page.locator('h2')).to_have_text('After')

    parent.mounted = True

    expect(page.locator('h1')).to_have_text('Child')
    wait_until(lambda: _sizes(page)['width'] == 200, page)


def test_resize_unmounted_no_shadow_dom_child_does_not_abort_patch(page):
    child = ReactUpdate(text='Child', width=100, use_shadow_dom=False)
    parent = ReactToggle(child=child, text='Before')

    serve_component(page, parent)

    expect(page.locator('h2')).to_have_text('Before')

    doc = next(iter(parent._documents))

    def update():
        with hold(doc):
            child.width = 200
            parent.text = 'After'

    doc.add_next_tick_callback(update)

    expect(page.locator('h2')).to_have_text('After')

    parent.mounted = True

    expect(page.locator('h1')).to_have_text('Child')
    wait_until(lambda: page.locator('h1').evaluate(
        "(el) => el.parentElement.getBoundingClientRect().width"
    ) == 200, page)


def test_resize_unmounted_markdown_child_does_not_abort_patch(page):
    child = Markdown('Child', width=100)
    parent = ReactToggle(child=child, text='Before')

    serve_component(page, parent)

    expect(page.locator('h2')).to_have_text('Before')

    doc = next(iter(parent._documents))

    def update():
        with hold(doc):
            child.width = 200
            parent.text = 'After'

    doc.add_next_tick_callback(update)

    expect(page.locator('h2')).to_have_text('After')

    parent.mounted = True

    expect(page.locator('.markdown')).to_have_text('Child')
    wait_until(lambda: page.locator('.markdown').evaluate(
        "(el) => el.getBoundingClientRect().width"
    ) == 200, page)


def test_restyle_unmounted_plotly_child_does_not_abort_patch(page):
    go = pytest.importorskip('plotly.graph_objs')
    from panel.pane import Plotly

    fig = go.Figure([go.Scatter(x=[0, 1, 2], y=[1, 2, 3])])
    parent = ReactToggle(child=Plotly(fig), text='Before')

    serve_component(page, parent)

    expect(page.locator('h2')).to_have_text('Before')

    doc = next(iter(parent._documents))

    def update():
        with hold(doc):
            fig.data[0].marker.color = 'red'
            fig.layout.title = 'Relayout'
            parent.text = 'After'

    doc.add_next_tick_callback(update)

    expect(page.locator('h2')).to_have_text('After')

    parent.mounted = True

    expect(page.locator('.js-plotly-plot')).to_have_count(1)
    expect(page.locator('.js-plotly-plot .gtitle')).to_have_text('Relayout')


def test_react_use_state_update_before_effect_not_reverted(page):
    class ReactSlowUpdate(ReactComponent):
        text = param.String()

        # A render over React's 5ms time slice makes the scheduler yield
        # between the commit and the passive effects.
        _esm = """
        export function render({ model }) {
          const [text, setText ] = model.useState("text")
          if (text === "first") {
            const end = performance.now() + 20
            while (performance.now() < end) {}
          }
          return <h1>{text}</h1>
        }
        """


    example = ReactSlowUpdate(text='initial')
    values = []
    example.param.watch(lambda e: values.append(e.new), 'text')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('initial')

    # The MutationObserver fires after React commits the DOM but before its
    # passive effects run.
    update_between_render_and_effect_js = """() => {
        const data = [...Bokeh.documents[0]._all_models.values()].find(
            (m) => m.data && 'text' in m.data.properties
        ).data
        function find(root) {
            const h1 = root.querySelector('h1')
            if (h1) return h1
            for (const el of root.querySelectorAll('*')) {
                const found = el.shadowRoot && find(el.shadowRoot)
                if (found) return found
            }
            return null
        }
        const h1 = find(document)
        return new Promise((resolve) => {
            const observer = new MutationObserver(() => {
                observer.disconnect()
                data.setv({text: 'second'})
                resolve()
            })
            observer.observe(h1, {childList: true, subtree: true, characterData: true})
            data.setv({text: 'first'})
        })
    }"""
    page.evaluate(update_between_render_and_effect_js)

    expect(page.locator('h1')).to_have_text('second')
    wait_until(lambda: example.text == 'second', page)
    page.wait_for_timeout(200)
    # Client changes may be coalesced, but none may follow the newest value.
    assert values[values.index('second'):] == ['second']


def test_react_use_state_model_change_before_subscription(page):
    class ReactMountUpdate(ReactComponent):
        text = param.String()

        # A layout effect runs after the first commit but before the passive
        # effects in which subscriptions are registered.
        _esm = """
        export function render({ model }) {
          const [text] = model.useState("text")
          React.useLayoutEffect(() => {
            model.text = "changed"
          }, [])
          return <h1>{text}</h1>
        }
        """

    example = ReactMountUpdate(text='initial')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('changed')
    wait_until(lambda: example.text == 'changed', page)


def test_react_off_without_callback_keeps_use_state(page):
    class ReactOff(ReactComponent):
        value = param.Integer(default=0)

        _esm = """
        export function render({ model }) {
          const [value] = model.useState("value")
          React.useEffect(() => {
            model.off("value")
            window.__off_called = true
          }, [])
          return <h1>{value}</h1>
        }
        """

    example = ReactOff()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('0')
    page.wait_for_function('window.__off_called')

    example.value = 1
    expect(page.locator('h1')).to_have_text('1')


def test_js_component_off_without_callback_keeps_handlers(page):
    class JSOff(JSComponent):
        value = param.Integer(default=0)

        _esm = """
        export function render({ model }) {
          const h1 = document.createElement("h1")
          h1.textContent = model.value
          model.on("value", () => { h1.textContent = model.value })
          model.off("value")
          return h1
        }
        """

    example = JSOff()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('0')

    example.value = 1
    expect(page.locator('h1')).to_have_text('1')


def test_react_use_state_set_value(page):
    class ReactSetValue(ReactComponent):
        count = param.Integer(default=0)

        _esm = """
        export function render({ model }) {
          const [count, setCount] = model.useState("count")
          return (
            <div>
              <h1>{count}</h1>
              <button id="set" onClick={() => setCount(10)}>set</button>
              <button id="increment" onClick={() => { setCount(c => c + 1); setCount(c => c + 1) }}>+2</button>
            </div>
          )
        }
        """

    example = ReactSetValue()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('0')

    page.locator('#set').click()
    expect(page.locator('h1')).to_have_text('10')
    wait_until(lambda: example.count == 10, page)

    page.locator('#increment').click()
    expect(page.locator('h1')).to_have_text('12')
    wait_until(lambda: example.count == 12, page)


def test_react_use_state_shared_property(page):
    class ReactSharedState(ReactComponent):
        count = param.Integer(default=0)

        _esm = """
        function Counter({ model, id }) {
          const [count, setCount] = model.useState("count")
          return <button id={id} onClick={() => setCount(c => c + 1)}>{count}</button>
        }

        export function render({ model }) {
          return <div><Counter model={model} id="a"/><Counter model={model} id="b"/></div>
        }
        """

    example = ReactSharedState()

    serve_component(page, example)

    page.locator('#a').click()
    expect(page.locator('#a')).to_have_text('1')
    expect(page.locator('#b')).to_have_text('1')

    page.locator('#b').click()
    expect(page.locator('#a')).to_have_text('2')
    expect(page.locator('#b')).to_have_text('2')
    wait_until(lambda: example.count == 2, page)


def test_react_use_state_unchanged_value_does_not_rerender(page):
    class ReactRenderCount(ReactComponent):
        text = param.String()

        _esm = """
        export function render({ model }) {
          const [text, setText] = model.useState("text")
          const commits = React.useRef(0)
          const ref = React.useRef(null)
          React.useLayoutEffect(() => {
            commits.current += 1
            ref.current.dataset.commits = String(commits.current)
          })
          return (
            <div>
              <h1 ref={ref}>{text}</h1>
              <button id="set" onClick={() => setText("user")}>set</button>
            </div>
          )
        }
        """

    example = ReactRenderCount(text='initial')

    serve_component(page, example)

    h1 = page.locator('h1')
    expect(h1).to_have_text('initial')
    expect(h1).to_have_attribute('data-commits', '1')

    page.locator('#set').click()
    expect(h1).to_have_text('user')
    wait_until(lambda: example.text == 'user', page)
    expect(h1).to_have_attribute('data-commits', '2')

    page.locator('#set').click()
    example.text = 'user'
    page.wait_for_timeout(200)
    expect(h1).to_have_attribute('data-commits', '2')

    example.text = 'server'
    expect(h1).to_have_text('server')
    expect(h1).to_have_attribute('data-commits', '3')


def test_react_use_state_model_change_after_set_value_not_reverted(page):
    class ReactSlowSetValue(ReactComponent):
        text = param.String()

        # React flushes the effects of updates from discrete events like
        # clicks synchronously, so the update is made from a timer. A render
        # over React's 5ms time slice makes the scheduler yield between the
        # commit and the passive effects.
        _esm = """
        export function render({ model }) {
          const [text, setText] = model.useState("text")
          if (text === "user") {
            const end = performance.now() + 20
            while (performance.now() < end) {}
          }
          return (
            <div>
              <h1>{text}</h1>
              <button id="set" onClick={() => setTimeout(() => setText("user"))}>set</button>
            </div>
          )
        }
        """

    example = ReactSlowSetValue(text='initial')
    values = []
    example.param.watch(lambda e: values.append(e.new), 'text')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('initial')

    # The MutationObserver fires after React commits the user value but
    # before its passive effects run.
    page.evaluate("""() => {
        const data = [...Bokeh.documents[0]._all_models.values()].find(
            (m) => m.data && 'text' in m.data.properties
        ).data
        function find(root) {
            const h1 = root.querySelector('h1')
            if (h1) return h1
            for (const el of root.querySelectorAll('*')) {
                const found = el.shadowRoot && find(el.shadowRoot)
                if (found) return found
            }
            return null
        }
        const h1 = find(document)
        const observer = new MutationObserver(() => {
            observer.disconnect()
            data.setv({text: 'model'})
        })
        observer.observe(h1, {childList: true, subtree: true, characterData: true})
    }""")
    page.locator('#set').click()

    expect(page.locator('h1')).to_have_text('model')
    wait_until(lambda: example.text == 'model', page)
    page.wait_for_timeout(200)
    assert values[values.index('model'):] == ['model']


class JSEventUpdate(JSComponent):

    event = param.Event()

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = "0"
      model.on('event', () => {
        h1.textContent = (parseInt(h1.textContent) + 1).toString();
      })
      return h1
    }
    """

class ReactEventUpdate(ReactComponent):

    event = param.Event()

    _esm = """
    export function render({ model }) {
      const [event] = model.useState("event")
      const [count, setCount ] = React.useState(-1)
      React.useEffect(() => {
        setCount(count + 1)
      }, [event])
      return <h1>{count}</h1>
    }
    """

class AnyWidgetEventUpdate(AnyWidgetComponent):

    event = param.Event()

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = "0"
      model.on("change:event", () => {
        h1.textContent = (parseInt(h1.textContent) + 1).toString();
      })
      el.append(h1)
    }
    """


@pytest.mark.parametrize('component', [JSEventUpdate, ReactEventUpdate, AnyWidgetEventUpdate])
def test_event_update(page, component):
    example = component()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('0')

    example.param.trigger('event')

    expect(page.locator('h1')).to_have_text('1')

    example.param.trigger('event')

    expect(page.locator('h1')).to_have_text('2')


class AnyWidgetInitialize(AnyWidgetComponent):

    count = param.Integer(default=0)

    _esm = """
    export function initialize({ model }) {
      model.set('count', 1)
      model.save_changes()
    }

    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = `${model.get('count')}`
      el.append(h1)
    }
    """

class JSInitialize(JSComponent):

    count = param.Integer(default=0)

    _esm = """
    export function initialize({ model }) {
      model.count = 1
    }

    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = `${model.count}`
      return h1
    }
    """

class ReactInitialize(ReactComponent):

    count = param.Integer(default=0)

    _esm = """
    export function initialize({ model }) {
      model.count = 1
    }

    export function render({ model }) {
      const [count] = model.useState('count')
      return <h1>{count}</h1>
    }
    """

@pytest.mark.parametrize('component', [AnyWidgetInitialize, JSInitialize, ReactInitialize])
def test_initialize(page, component):
    example = Row(component())

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('1')

    example[0] = component()

    expect(page.locator('h1')).to_have_text('1')


class AnyWidgetModuleCached(AnyWidgetComponent):

    count = param.Integer(default=0)

    _esm = """
    let count = 0

    export function initialize({ model }) {
      count += 1
      model.set('count', count)
      model.save_changes()
    }

    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = `${model.get('count')}`
      el.append(h1)
    }
    """

class JSModuleCached(JSComponent):

    count = param.Integer(default=0)

    _esm = """
    let count = 0

    export function initialize({ model }) {
      count += 1
      model.count = count
    }

    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = `${model.count}`
      return h1
    }
    """

class ReactModuleCached(ReactComponent):

    count = param.Integer(default=0)

    _esm = """
    let count = 0

    export function initialize({ model }) {
      count += 1
      model.count = count
    }

    export function render({ model }) {
      const [count] = model.useState('count')
      return <h1>{count}</h1>
    }
    """

@pytest.mark.parametrize('component', [AnyWidgetModuleCached, JSModuleCached, ReactModuleCached])
def test_module_cached(page, component):
    example = Row(component())

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('1')

    example[0] = component()

    expect(page.locator('h1')).to_have_text('2')


class JSUnwatch(JSComponent):

    text = param.String()

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      const h2 = document.createElement('h2')
      h1.textContent = model.text
      h2.textContent = model.text
      const cb = () => {
        h1.textContent = model.text;
      }
      const cb2 = () => {
        h2.textContent = model.text;
        model.off('text', cb2)
      }
      model.on('text', cb)
      model.on('text', cb2)
      el.append(h1, h2)
    }
    """

class AnyWidgetUnwatch(AnyWidgetComponent):

    text = param.String()

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      const h2 = document.createElement('h2')
      h1.textContent = model.get("text")
      h2.textContent = model.get("text")
      const cb = () => {
        h1.textContent = model.get("text");
      }
      const cb2 = () => {
        h2.textContent = model.get("text");
        model.off("change:text", cb2)
      }
      model.on("change:text", cb)
      model.on("change:text", cb2)
      el.append(h1, h2)
    }
    """

@pytest.mark.parametrize('component', [JSUnwatch, AnyWidgetUnwatch])
def test_unwatch(page, component):
    example = component(text='Hello World!')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello World!')
    expect(page.locator('h1')).to_have_text('Hello World!')

    example.text = "Foo!"

    expect(page.locator('h1')).to_have_text('Foo!')
    expect(page.locator('h2')).to_have_text('Foo!')

    example.text = "Baz!"

    expect(page.locator('h1')).to_have_text('Baz!')
    expect(page.locator('h2')).to_have_text('Foo!')


class Nested(param.Parameterized):

    text = param.String()


class JSParent(JSComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = model.child.text
      const cb = () => {
        h1.textContent = model.child.text
      }
      model.on("change:child.text", cb)
      el.append(h1)
    }
    """


class ReactParent(ReactComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model, el }) {
      const [text] = model.useState("child.text")
      return <h1>{text}</h1>
    }
    """


class AnyWidgetParent(AnyWidgetComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = model.get("child.text")
      const cb = () => {
        h1.textContent = model.get("child.text")
      }
      model.on("change:child.text", cb)
      el.append(h1)
    }
    """


@pytest.mark.parametrize('component', [JSParent, ReactParent, AnyWidgetParent])
def test_nested_update(page, component):
    example = component(child=Nested(text='Hello World!'))

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello World!')

    example.child.text = "Foo!"

    expect(page.locator('h1')).to_have_text('Foo!')


class JSInput(JSComponent):

    text = param.String()

    _esm = """
    export function render({ model }) {
      const inp = document.createElement('input')
      inp.id = 'input'
      inp.value = model.text
      model.on('text', () => { inp.value = model.text })
      inp.addEventListener('change', (event) => {
        model.text = event.target.value;
      })
      return inp
    }
    """


class AnyWidgetInput(AnyWidgetComponent):

    text = param.String()

    _esm = """
    export function render({ model, el }) {
      const inp = document.createElement('input')
      inp.id = 'input'
      inp.value = model.get("text")
      inp.addEventListener('change', (event) => {
        model.set("text", event.target.value)
        model.save_changes()
      })
      el.append(inp)
    }
    """

class ReactInput(ReactComponent):

    text = param.String()

    _esm = """
    export function render({ model }) {
      const [text, setText ] = model.useState("text")
      return (
        <input
          id="input"
          value={text}
          onChange={e => setText(e.target.value)}
        />
      )
    }
    """

@pytest.mark.parametrize('component', [JSInput, ReactInput, AnyWidgetInput])
def test_gather_input(page, component):
    example = component(text='Hello World!')

    serve_component(page, example)

    inp = page.locator('#input')

    inp.click()
    for _ in example.text:
        inp.press('Backspace')
    inp.press_sequentially('Foo!')
    inp.press('Enter')

    wait_until(lambda: example.text == 'Foo!', page)


def test_js_input_restores_validated_value(page):
    component = JSInput()
    status = JSUpdate()

    def validate(event):
        if not event.old:
            component.text = 'checking'
            component.text = event.new
            status.text = 'validated'

    component.param.watch(validate, 'text')
    serve_component(page, Column(component, status))
    inp = page.locator('#input')
    inp.fill('accepted')
    inp.press('Enter')

    expect(page.locator('h1')).to_have_text('validated')
    expect(inp).to_have_value('accepted', timeout=5000)
    assert component.text == 'accepted'


def test_react_use_state_controlled_input_keeps_caret(page):
    example = ReactInput(text='Hello')

    serve_component(page, example)

    inp = page.locator('#input')
    inp.click()
    inp.press('End')
    for _ in range(2):
        inp.press('ArrowLeft')
    inp.press_sequentially('XY')

    expect(inp).to_have_value('HelXYlo')
    assert inp.evaluate('(el) => el.selectionStart') == 5
    wait_until(lambda: example.text == 'HelXYlo', page)


class JSNestedInput(JSComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model }) {
      const inp = document.createElement('input')
      inp.id = 'input'
      inp.value = model.child.text
      inp.addEventListener('change', (event) => {
        model.child.text = event.target.value;
      })
      return inp
    }
    """

class AnyWidgetNestedInput(AnyWidgetComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model, el }) {
      const inp = document.createElement('input')
      inp.id = 'input'
      inp.value = model.get("child.text")
      inp.addEventListener('change', (event) => {
        model.set("child.text", event.target.value)
        model.save_changes()
      })
      el.append(inp)
    }
    """

class ReactNestedInput(ReactComponent):

    child = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model }) {
      const [text, setText ] = model.useState("child.text")
      return (
        <input
          id="input"
          value={text}
          onChange={e => setText(e.target.value)}
        />
      )
    }
    """

@pytest.mark.parametrize('component', [JSNestedInput, ReactNestedInput, AnyWidgetNestedInput])
def test_gather_nested_input(page, component):
    example = component(child=Nested(text='Hello World!'))

    serve_component(page, example)

    inp = page.locator('#input')

    inp.click()
    for _ in example.child.text:
        inp.press('Backspace')
    inp.press_sequentially('Foo!')
    inp.press('Enter')

    wait_until(lambda: example.child.text == 'Foo!', page)


class JSSendEvent(JSComponent):

    clicks = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      const button = document.createElement('button')
      button.id = 'button'
      button.onclick = (event) => model.send_event('click', event)
      return button
    }
    """

    def _handle_click(self, event):
        self.clicks += 1

class ReactSendEvent(ReactComponent):

    clicks = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      return <button id="button" onClick={(event) => model.send_event('click', event)}/>
    }
    """

    def _handle_click(self, event):
        self.clicks += 1

@pytest.mark.parametrize('component', [JSSendEvent, ReactSendEvent])
def test_send_event(page, component):
    button = component()

    serve_component(page, button)

    page.locator('#button').click()

    wait_until(lambda: button.clicks > 0, page)


class JSSendMsg(JSComponent):

    clicks = param.Integer(default=0)

    msg = param.String()

    _esm = """
    export function render({ model }) {
      const button = document.createElement('button')
      button.id = 'button'
      button.onclick = (event) => model.send_msg('click')
      return button
    }
    """

    def _handle_msg(self, data: t.Any) -> None:
        self.msg = data
        self.clicks += 1


class ReactSendMsg(ReactComponent):

    clicks = param.Integer(default=0)

    msg = param.String()

    _esm = """
    export function render({ model }) {
      return <button id="button" onClick={(event) => model.send_msg('click')}/>
    }
    """

    def _handle_msg(self, data: t.Any) -> None:
        self.msg = data
        self.clicks += 1


@pytest.mark.parametrize('component', [JSSendMsg, ReactSendMsg])
def test_send_msg(page, component):
    button = component()

    serve_component(page, button)

    page.locator('#button').click()

    wait_until(lambda: button.clicks > 0, page)
    assert button.msg == 'click'


class JSChild(JSComponent):

    child = Child()

    count = param.Integer(default=0)

    render_count = param.Integer(default=0)

    _render_policy: t.Literal["manual", "children"] = param.Selector(
        default="children",
        objects=["manual", "children"]
    )  # type: ignore[assignment]

    _esm = """
    export function render({ model }) {
      // Build the root. DO NOT clear/replace the container here; Panel does that.
      const button = document.createElement('button');
      const childEl = model.get_child('child');
      if (childEl) button.appendChild(childEl);

      model.render_count += 1;

      function patchChild() {
        const nextChild = model.get_child('child');
        if (nextChild) button.replaceChildren(nextChild);
        else button.replaceChildren();
      }

      model.on("child", () => {
        const policy = model._render_policy;
        if (policy === "manual" || policy === "properties") {
          patchChild();
        }
      });
      return button;
    }
    """


class ReactChild(ReactComponent):

    child = Child()

    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      model.render_count += 1
      return <button>{model.get_child('child')}</button>
    }"""


class AnyWidgetChild(AnyWidgetComponent):

    child = Child()

    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model, el }) {
      const button = document.createElement('button')
      button.append(model.get_child('child'))
      el.append(button)
      model.set('render_count', model.get('render_count') + 1)
      model.save_changes()
    }"""


class AnyWidgetPatchedChild(AnyWidgetChild):

    _esm = """
    export function render({ model, el }) {
      const button = document.createElement('button')
      const update = () => button.replaceChildren(model.get_child('child'))
      update()
      model.on('change:child', update)
      el.append(button)
      model.set('render_count', model.get('render_count') + 1)
      model.save_changes()
    }"""


class AnyWidgetAsyncChild(AnyWidgetChild):

    _esm = """
    export async function render({ model, el }) {
      await new Promise((resolve) => setTimeout(resolve, 50))
      const button = document.createElement('button')
      button.append(model.get_child('child'))
      el.append(button)
      model.set('render_count', model.get('render_count') + 1)
      model.save_changes()
    }"""


@pytest.mark.parametrize('component', [
    JSChild, ReactChild, AnyWidgetChild, AnyWidgetPatchedChild, AnyWidgetAsyncChild
])
def test_child(page, component):
    example = component(child='A Markdown pane!')

    serve_component(page, example)
    button = page.locator('button')
    expect(button).to_be_attached()

    expect(button).to_have_text('A Markdown pane!')

    example.child = 'A different Markdown pane!'

    expect(button).to_have_text('A different Markdown pane!')

    wait_until(lambda: example.render_count == (1 if component is ReactChild else 2), page)


def test_render_policy_manual(page):
    example = JSChild(child=INIT, _render_policy="manual")

    serve_component(page, example)
    button = page.locator("button")
    expect(button).to_have_text(INIT)
    wait_until(lambda: example.render_count == 1, page)

    # Children change updates text but does not re-render
    example.child = ALT
    expect(button).to_have_text(ALT)
    assert example.render_count == 1

    # Property change does not re-render either
    example.count += 1
    model = next(iter(example._models.values()))[0]
    page.wait_for_function("id => Bokeh.documents[0].get_model_by_id(id).data.count === 1", arg=model.id)
    assert page.evaluate("id => Bokeh.documents[0].get_model_by_id(id).data.render_count", model.id) == 1
    assert example.render_count == 1


def test_react_child_no_shadow_dom(page):
    example = ReactChild(
        child=ReactChild(
            child='A Markdown pane!', css_classes=['child'], use_shadow_dom=False
        ),
        css_classes=['parent']
    )

    serve_component(page, example)
    parent = page.locator('button').nth(0)
    expect(parent).to_be_attached()
    child = page.locator('.child > button')
    expect(child).to_be_attached()

    expect(child).to_have_text('A Markdown pane!')

    example.child.child = 'A different Markdown pane!'

    expect(child).to_have_text('A different Markdown pane!')

    wait_until(lambda: example.render_count == 1, page)


class JSChildren(ListLike, JSComponent):  # type: ignore[misc]

    objects = Children()

    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      const div = document.createElement('div')
      div.id = "container"
      div.append(...model.get_child('objects'))
      model.render_count += 1
      return div
    }"""

class JSChildrenNoReturn(JSChildren):

    _esm = """
    export function render({ model, view }) {
      const div = document.createElement('div')
      div.id = "container"
      div.append(...model.get_child('objects'))
      view.container.replaceChildren(div)
      model.render_count += 1
    }"""

class ReactChildren(ListLike, ReactComponent):  # type: ignore[misc]

    objects = Children()

    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      model.render_count += 1
      return <div id="container">{model.get_child("objects")}</div>
    }"""

class AnyWidgetChildren(ListLike, AnyWidgetComponent):  # type: ignore[misc]

    objects = Children()

    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model, el }) {
      const div = document.createElement('div')
      div.id = "container"
      div.append(...model.get_child('objects'))
      el.append(div)
      model.set('render_count', model.get('render_count') + 1)
      model.save_changes()
    }"""

class AnyWidgetAsyncChildren(AnyWidgetChildren):

    _esm = """
    export async function render({ model, el }) {
      await new Promise((resolve) => setTimeout(resolve, 50))
      const div = document.createElement('div')
      div.id = "container"
      div.append(...model.get_child('objects'))
      el.append(div)
      model.set('render_count', model.get('render_count') + 1)
      model.save_changes()
    }"""

CHILDREN_COMPONENTS = [
    JSChildren, JSChildrenNoReturn, ReactChildren, AnyWidgetChildren, AnyWidgetAsyncChildren
]

@pytest.mark.parametrize('component', CHILDREN_COMPONENTS)
def test_children(page, component):
    example = component(objects=['A Markdown pane!'])

    serve_component(page, example)
    container = page.locator('#container')
    expect(container).to_be_attached()

    expect(container).to_have_text('A Markdown pane!')

    example.objects = ['A different Markdown pane!']

    expect(container).to_have_text('A different Markdown pane!')

    example.objects = ['<div class="foo">1</div>', '<div class="foo">2</div>']

    expect(page.locator('.foo').nth(0)).to_have_text('1')
    expect(page.locator('.foo').nth(1)).to_have_text('2')

    page.wait_for_timeout(400)

    assert example.render_count == 3

@pytest.mark.parametrize('component', CHILDREN_COMPONENTS)
def test_children_add_and_remove_without_error(page, component):
    example = component(objects=['A Markdown pane!'])

    msgs, _ = serve_component(page, example)
    container = page.locator('#container')
    expect(container).to_be_attached()

    expect(container).to_have_text('A Markdown pane!')

    example.append('A different Markdown pane!')
    example.pop(-1)

    expect(container).to_have_text('A Markdown pane!')

    expect(page.locator('.markdown')).to_have_count(1)

    page.wait_for_timeout(500)

    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []

@pytest.mark.parametrize('component', CHILDREN_COMPONENTS)
def test_children_append_without_rerender(page, component):
    child = JSChild(child=Markdown(
        'A Markdown pane!', css_classes=['first']
    ))
    example = component(objects=[child])

    serve_component(page, example)

    expect(page.locator('.first')).to_have_text('A Markdown pane!')

    wait_until(lambda: child.render_count == 1, page)

    example.objects = example.objects+[Markdown(
        'A different Markdown pane!', css_classes=['second']
    )]

    expect(page.locator('.second')).to_have_text('A different Markdown pane!')

    page.wait_for_timeout(400)

    assert child.render_count == 1
    assert example.render_count == 2


# Counts layout passes of layout roots, i.e. ESM views laying out their own
# tree, from the moment the Bokeh bundles have loaded.
COUNT_ROOT_LAYOUTS = """
window.__root_layouts = 0
document.addEventListener('DOMContentLoaded', () => {
  const view_cls = Bokeh.Models.get('panel.models.esm.ReactiveESM').prototype.default_view
  const compute_layout = view_cls.prototype.compute_layout
  view_cls.prototype.compute_layout = function() {
    if (!this.is_managed) { window.__root_layouts++ }
    return compute_layout.call(this)
  }
})
"""

class ReactTall(ReactComponent):

    label = param.String()

    _esm = """
    export function render({ model }) {
      const [label] = model.useState("label")
      return <div style={{height: "300px"}}>{label}</div>
    }"""

# Records the height of the element every frame, overridden by the last size
# the ResizeObserver reported before the next frame, i.e. the painted layout.
_SAMPLE_PAINTED_HEIGHTS = """
(el) => {
  const s = window._heights = {frames: [], sampling: true}
  const sample = () => {
    s.frames.push(el.getBoundingClientRect().height)
    if (s.sampling) { requestAnimationFrame(sample) }
  }
  requestAnimationFrame(sample)
  new ResizeObserver((entries) => {
    const frame = s.frames.length - 1
    if (frame >= 0) { s.frames[frame] = entries.at(-1).borderBoxSize[0].blockSize }
  }).observe(el)
}
"""

# Deferring a mount to the next task takes longer than a frame.
_DELAY_REACT_TASKS = """
  const Channel = window.MessageChannel
  window.MessageChannel = function() {
    const channel = new Channel()
    const post = channel.port2.postMessage.bind(channel.port2)
    channel.port2.postMessage = (message) => { setTimeout(() => post(message), 25) }
    return channel
  }
"""


@pytest.mark.parametrize('delay_tasks', [False, True])
def test_react_children_replaced_child_mounts_before_paint(page, delay_tasks):
    if delay_tasks:
        page.add_init_script(_DELAY_REACT_TASKS)
    example = ReactChildren(objects=[ReactTall(label='A')])

    serve_component(page, example)
    container = page.locator('#container')
    expect(container).to_have_text('A')
    container.evaluate(_SAMPLE_PAINTED_HEIGHTS)

    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": 6})
    example.objects = [ReactTall(label='B')]
    expect(container).to_have_text('B')
    page.wait_for_timeout(500)
    heights = page.evaluate("() => { window._heights.sampling = false; return window._heights.frames }")
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})

    # The replacement is a React root of its own; its container must not be
    # painted before the root has mounted into it.
    assert min(heights) == 300

def test_react_children_swap_after_busy_mount_mounts_before_paint(page):
    example = ReactChildren(objects=[ReactTall(label='A', name='a')], name='parent')
    spare = Column(ReactTall(label='B', name='b'), styles={'display': 'none'})
    other = ReactChildren(objects=[], name='other')

    page.add_init_script(_DELAY_REACT_TASKS)
    serve_component(page, Column(example, other, spare))
    container = page.locator('#container').first
    expect(container).to_have_text('A')
    page.wait_for_function('Bokeh.index.roots[0].is_idle')
    container.evaluate(_SAMPLE_PAINTED_HEIGHTS)

    # A swap scheduled from a frame callback right after a task that spent the
    # whole mount budget must not inherit that spent budget. The models are
    # swapped in the page so the swap lands in the frame, not in a websocket
    # task, and the timer that resets the budget is held back so a frame runs
    # before it.
    page.evaluate("""() => {
      const set_timeout = window.setTimeout
      window.setTimeout = (fn, delay, ...args) => {
        const reset = String(fn).replace(/[\\s;{}()]|=>/g, '').match(/^[\\w$]+=null$/) != null
        return set_timeout(fn, reset && !delay ? 2000 : delay, ...args)
      }
      const doc = Bokeh.documents[0]
      const [parent, b] = ['parent', 'b'].map((n) => doc.get_model_by_name(n))
      const component = (data) => [...doc.all_models].find((m) => m.data === data)
      window.__on_busy_mount = () => {
        window.__on_busy_mount = null
        requestAnimationFrame(() => { parent.objects = [component(b)] })
      }
    }""")
    other.objects = [ReactBusyMount(delay=60)]
    expect(container).to_have_text('B')
    page.wait_for_timeout(500)
    heights = page.evaluate("() => { window._heights.sampling = false; return window._heights.frames }")

    assert min(heights) >= 300, sorted(set(heights))

@pytest.mark.parametrize('component', [JSChildren, ReactChildren, AnyWidgetChildren])
def test_children_initial_render_layout_passes_independent_of_count(page, component):
    page.add_init_script(COUNT_ROOT_LAYOUTS)
    example = component(objects=[f'<div class="item">{i}</div>' for i in range(50)])

    serve_component(page, example)

    expect(page.locator('.item')).to_have_count(50)
    page.wait_for_function('Bokeh.index.roots[0].is_idle')
    page.wait_for_timeout(200)

    # Each mounted child used to lay out the whole root, one pass per child.
    assert page.evaluate('window.__root_layouts') < 10

@pytest.mark.parametrize('component', [JSChildren, ReactChildren, AnyWidgetChildren])
def test_children_bokeh_plot_laid_out_after_mount(page, component):
    plot = figure(width=300, height=200)
    plot.line([0, 1], [0, 1])
    example = component(objects=['<div class="item">A</div>', Bokeh(plot)])

    serve_component(page, example)

    canvas = page.locator('.bk-Canvas').first
    expect(canvas).to_be_visible()
    wait_until(lambda: (canvas.bounding_box() or {}).get('width') == 300, page)
    assert canvas.bounding_box()['height'] == 200


# Lays out the whole page right after an ESM component builds new children,
# before it mounts them, as a resize landing in that window does.
LAYOUT_BEFORE_MOUNT = """
const timer = setInterval(() => {
  let view_classes
  try {
    view_classes = ['panel.models.esm.ReactiveESM', 'panel.models.esm.ReactComponent'].map(
      (name) => Bokeh.Models.get(name).prototype.default_view
    )
  } catch {
    return
  }
  clearInterval(timer)
  for (const view_cls of view_classes) {
    const build_child_views = view_cls.prototype.build_child_views
    view_cls.prototype.build_child_views = async function(...args) {
      const created = await build_child_views.apply(this, args)
      if (created.length) {
        queueMicrotask(() => this.root.compute_layout())
      }
      return created
    }
  }
}, 1)
"""

@pytest.mark.parametrize('component', [JSChildren, ReactChildren, AnyWidgetChildren])
def test_children_bokeh_plot_added_with_layout_before_mount(page, component):
    page.add_init_script(LAYOUT_BEFORE_MOUNT)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = component(objects=['<div class="item">A</div>'])

    serve_component(page, example)
    expect(page.locator('.item')).to_have_count(1)

    plot = figure(width=300, height=200)
    plot.line([0, 1], [0, 1])
    example.append(Bokeh(plot))

    canvas = page.locator('.bk-Canvas').first
    expect(canvas).to_be_visible()
    wait_until(lambda: (canvas.bounding_box() or {}).get('width') == 300, page)
    assert errors == []


@pytest.mark.parametrize('component', [JSChildren, ReactChildren, AnyWidgetChildren])
def test_children_bokeh_plot_with_size_bar(page, component):
    errors, msgs = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda msg: msgs.append(msg))
    plot = figure(height=300, sizing_mode='stretch_width')
    renderer = plot.circle([1, 2, 3], [1, 2, 3], radius=[0.1, 0.2, 0.3])
    plot.add_layout(SizeBar(renderer=renderer), 'right')
    example = component(objects=[Bokeh(plot, sizing_mode='stretch_width')], sizing_mode='stretch_width')

    page.set_viewport_size({'width': 900, 'height': 500})
    serve_component(page, example)

    size_bar = page.locator('.bk-SizeBar .bk-Canvas')
    expect(size_bar).to_be_visible()
    wait_until(lambda: (box := size_bar.bounding_box()) is not None and box['width'] > 0 and box['height'] > 0, page)
    x = size_bar.bounding_box()['x']

    page.set_viewport_size({'width': 600, 'height': 500})

    wait_until(lambda: size_bar.bounding_box()['x'] <= x - 250, page)
    box = size_bar.bounding_box()
    assert box['width'] > 0 and box['height'] > 0
    assert errors == []
    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []


JS_CODE_BEFORE = """
export function render() {
  const h1 = document.createElement('h1')
  h1.innerText = "foo"
  return h1
}"""

JS_CODE_AFTER = """
export function render() {
  const h1 = document.createElement('h1')
  h1.innerText = "bar"
  return h1
}"""

REACT_CODE_BEFORE = """
export function render() {
  return <h1>foo</h1>
}"""

REACT_CODE_AFTER = """
export function render() {
  return <h1>bar</h1>
}"""

@pytest.mark.parametrize(['component', 'before', 'after'], [
    (JSComponent, JS_CODE_BEFORE, JS_CODE_AFTER),
    (ReactChildren, REACT_CODE_BEFORE, REACT_CODE_AFTER),
], ids=["JSComponent", "ReactChildren"])
def test_reload(page, js_file, component, before, after):
    js_file.file.write(before)
    js_file.file.flush()
    os.fsync(js_file.file.fileno())
    js_file.file.seek(0)

    class CustomReload(component):
        _esm = pathlib.Path(js_file.name)

    example = CustomReload()

    with config.set(autoreload=True):
        serve_component(page, example)
        h1 = page.locator("h1")
        expect(h1).to_be_attached()

        expect(h1).to_have_text('foo')

        js_file.file.write(after)
        js_file.file.flush()
        os.fsync(js_file.file.fileno())
        js_file.file.seek(0)
        example._update_esm()

        expect(h1).to_have_text('bar')


def test_anywidget_custom_event(page):

    class SendEvent(AnyWidgetComponent):

        _esm = """
        export function render({model, el}) {
          const h1 = document.createElement('h1')
          model.on("msg:custom", (msg) => { h1.innerText = msg.text })
          el.append(h1)
        }
        """

    example = SendEvent()
    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    example.send({"type": "foo", "text": "bar"})

    expect(page.locator('h1')).to_have_text("bar")


class JSLifecycleAfterRender(JSComponent):

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      model.on('after_render', () => { h1.textContent = 'rendered' })
      return h1
    }"""

class ReactLifecycleAfterRender(ReactComponent):

    _esm = """
    import {useState} from "react"

    export function render({ model }) {
      const [text, setText] = useState("")
      model.on('after_render', () => { setText('rendered') })
      return <h1>{text}</h1>
    }"""

@pytest.mark.parametrize('component', [JSLifecycleAfterRender, ReactLifecycleAfterRender])
def test_after_render_lifecycle_hooks(page, component):
    example = component()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("rendered")

def test_react_child_no_shadow_dom_after_render_lifecycle_hook(page):
    example = ReactChild(
        child=ReactLifecycleAfterRender(use_shadow_dom=False),
    )

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("rendered")


class JSLifecycleAfterLayout(JSComponent):

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      model.on('after_layout', () => { h1.textContent = 'layouted' })
      return h1
    }"""

class ReactLifecycleAfterLayout(ReactComponent):

    _esm = """
    import {useState} from "react"

    export function render({ model }) {
      const [text, setText] = useState("")
      model.on('after_layout', () => { setText('layouted') })
      return <h1>{text}</h1>
    }"""

@pytest.mark.parametrize('component', [JSLifecycleAfterLayout, ReactLifecycleAfterLayout])
def test_after_layout_lifecycle_hooks(page, component):
    example = component()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("layouted")

def test_react_child_no_shadow_dom_after_layout_lifecycle_hook(page):
    example = ReactChild(
        child=ReactLifecycleAfterLayout(use_shadow_dom=False),
    )

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("layouted")


class JSLifecycleAfterResize(JSComponent):

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = "0"
      let count = 0
      model.on('resize', () => { count += 1; h1.textContent = `${count}`; })
      return h1
    }"""

class ReactLifecycleAfterResize(ReactComponent):

    _esm = """
    import {useState} from "react"

    export function render({ model }) {
      const [count, setCount] = useState(0)
      model.on('resize', () => { setCount(count+1); })
      return <h1>{count}</h1>
    }"""

@pytest.mark.parametrize('component', [JSLifecycleAfterResize, ReactLifecycleAfterResize])
def test_after_resize_lifecycle_hooks(page, component):
    example = component(sizing_mode='stretch_width')

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("1")

    page.set_viewport_size({ "width": 50, "height": 300})

    expect(page.locator('h1')).to_have_text("2")


class JSLifecycleRemove(JSComponent):

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = 'Hello'
      model.on('remove', () => { console.warn('Removed') })
      return h1
    }"""

class ReactLifecycleRemove(ReactComponent):

    _esm = """
    import {useState} from "react"

    export function render({ model }) {
      const [count, setCount] = useState(0)
      model.on('remove', () => { console.warn('Removed') })
      return <h1>Hello</h1>
    }"""


@pytest.mark.parametrize('component', [JSLifecycleRemove, ReactLifecycleRemove])
def test_remove_lifecycle_hooks(page, component):
    example = Row(component(sizing_mode='stretch_width'))

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("Hello")

    with page.expect_console_message() as msg_info:
        example.clear()

    wait_until(lambda: msg_info.value.args[0].json_value() == "Removed", page)

def test_react_child_no_shadow_dom_remove_lifecycle_hook(page):
    example = ReactChild(
        child=ReactLifecycleRemove(use_shadow_dom=False),
    )

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("Hello")

    with page.expect_console_message() as msg_info:
        example.child = "# New"

    wait_until(lambda: msg_info.value.args[0].json_value() == "Removed", page)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("New ¶")


def test_react_child_no_shadow_dom_remove_disconnects_view(page):
    child = ReactUpdate(text='Hello', use_shadow_dom=False)
    example = ReactChild(child=child)

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('Hello')

    model_id = next(iter(child._models.values()))[0].ref['id']
    page.evaluate(f"window.__child = Bokeh.documents[0].get_model_by_id('{model_id}')")
    assert page.evaluate('window.__child._event_views.size') == 1

    example.child = '# New'

    expect(page.locator('h1')).to_have_text('New ¶')
    wait_until(lambda: page.evaluate(
        '[window.__child._event_views.size, window.__child._esm_watchers.size]'
    ) == [0, 0], page)


class JSDefaultExport(JSComponent):

    _esm = """
    function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = 'Hello'
      return h1
    }

    export default {render}
    """

class AnyWidgetDefaultExport(AnyWidgetComponent):

    _esm = """
    function render({ model, el }) {
      const h1 = document.createElement('h1')
      h1.textContent = 'Hello'
      el.append(h1)
    }

    export default {render}
    """

class ReactDefaultExport(ReactComponent):

    _esm = """
    function render({ model }) {
      return <h1>Hello</h1>
    }

    export default { render }
    """

@pytest.mark.parametrize('component', [AnyWidgetDefaultExport, JSDefaultExport, ReactDefaultExport])
def test_esm_component_default_export(page, component):
    example = Row(component(sizing_mode='stretch_width'))

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("Hello")


class JSDefaultFunctionExport(JSComponent):

    _esm = """
    export default () => {
      function render({ model }) {
        const h1 = document.createElement('h1')
        h1.textContent = 'Hello'
        return h1
      }

      return {render}
    }
    """

class AnyWidgetDefaultFunctionExport(AnyWidgetComponent):

    _esm = """
    export default () => {
      function render({ model, el }) {
        const h1 = document.createElement('h1')
        h1.textContent = 'Hello'
        el.append(h1)
      }

      return {render}
    }
    """

class ReactDefaultFunctionExport(ReactComponent):

    _esm = """
    export default () => {
      function render({ model }) {
        return <h1>Hello</h1>
      }
      return {render}
    }
    """

@pytest.mark.parametrize('component', [AnyWidgetDefaultFunctionExport, JSDefaultExport, ReactDefaultExport])
def test_esm_component_default_function_export(page, component):
    example = Row(component(sizing_mode='stretch_width'))

    serve_component(page, example)

    expect(page.locator('h1')).to_have_count(1)

    expect(page.locator('h1')).to_have_text("Hello")


@pytest.fixture
def bundle_dir(tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)
    yield tmp_path
    for bundle in tmp_path.glob('*.bundle.js'):
        bundle.unlink()


@pytest.mark.parametrize('component', [AnyWidgetInitialize, JSInitialize, ReactInitialize])
def test_esm_compile_simple(page, component, bundle_dir, monkeypatch):
    monkeypatch.setattr(component, '__path__', bundle_dir, raising=False)
    outfile = bundle_dir / f'{component.__name__}.bundle.js'
    ret = compile_components([component], outfile=outfile)
    if ret or not outfile.is_file():
        raise RuntimeError('Could not compile ESM component')

    assert component._bundle_path == outfile

    example = Row(component())

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('1')

    example[0] = component()

    expect(page.locator('h1')).to_have_text('1')


def test_shared_bundle_resolves_externals_on_first_load(page, bundle_dir):
    bundle = bundle_dir / 'shared.bundle.js'

    class First(JSComponent):
        _bundle = bundle
        _esm = """
        export function render({el}) {
          el.textContent = 'Loaded shared bundle'
        }
        """

    class Second(JSComponent):
        _bundle = bundle
        _esm_externals = ['external']
        _importmap = {'imports': {'external/sub': 'data:text/javascript,export default 42'}}
        _esm = 'import value from "external/sub"; export function render({el}) { el.textContent = value }'

    compile_components([First, Second], outfile=bundle)
    button = Button(label='Load second')
    layout = Column(First(), button)
    button.on_click(lambda event: layout.append(Second()))
    serve_component(page, layout)
    expect(page.get_by_text('Loaded shared bundle')).to_be_visible()
    page.get_by_role('button', name='Load second').click()
    expect(page.get_by_text('42', exact=True)).to_be_visible()


class JSBase(JSComponent):

    _bundle = 'js.bundle.js'

    _esm = """
    export function render({model}) {
      const h1 = document.createElement('h1')
      h1.id = model.name
      h1.textContent = "Rendered"
      return h1
    }
    """

class JS1(JSBase):
    pass

class JS2(JSBase):
    pass


def test_saved_inline_bundle_resolves_each_export_offline(page, tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    bundle = tmp_path / 'shared.bundle.js'
    bundle.write_text("""
    function component(label) {
      return {render: () => Object.assign(document.createElement('span'), {textContent: label})}
    }
    export default {First: component('First export'), Second: component('Second export')}
    """)
    # The temporary directory may be on a different drive from this module.
    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)

    class First(JSComponent):
        _bundle = bundle

    class Second(First):
        pass

    path = tmp_path / 'components.html'
    with config.set(inline=True):
        Row(First(), Second()).save(path, resources='inline')
    page.context.set_offline(True)
    page.goto(path.as_uri())
    expect(page.get_by_text('First export', exact=True)).to_be_visible()
    expect(page.get_by_text('Second export', exact=True)).to_be_visible()


class AnyWidgetBase(AnyWidgetComponent):

    _bundle = 'anywidget.bundle.js'

    _esm = """
    export function render({model, el}) {
      const h1 = document.createElement('h1')
      h1.id = model.get("name")
      h1.textContent = "Rendered"
      el.append(h1)
    }
    """

class AnyWidget1(AnyWidgetBase):
    pass

class AnyWidget2(AnyWidgetBase):
    pass


class ReactBase(ReactComponent):

    _bundle = 'react.bundle.js'

    _esm = """
    export function render({model, el}) {
      return <h1 id={model.name}>Rendered</h1>
    }
    """

class React1(ReactBase):
    pass

class React2(ReactBase):
    pass

@pytest.mark.parametrize('components', [[JS1, JS2], [AnyWidget1, AnyWidget2], [React1, React2]])
def test_esm_compile_shared(page, components, bundle_dir, monkeypatch):
    component1, component2 = components
    monkeypatch.setattr(component1.__base__, '__path__', bundle_dir, raising=False)
    outfile = bundle_dir / component1._bundle
    ret = compile_components([component1, component2], outfile=outfile)
    if ret or not outfile.is_file():
        raise RuntimeError('Could not compile ESM component')

    assert component1._bundle_path == outfile
    assert component2._bundle_path == outfile

    example = Row(component1(), component2())

    serve_component(page, example)

    expect(page.locator(f'#{example[0].name}')).to_have_text('Rendered')
    expect(page.locator(f'#{example[1].name}')).to_have_text('Rendered')


class JSReady(JSComponent):

    _esm = """
    export function render({ model, view }) {
      const div = document.createElement('div')
      div.id = 'ready-status'
      div.textContent = 'waiting'
      view.ready.then(() => { div.textContent = 'ready' })
      return div
    }
    """

class JSRootReady(JSComponent):

    child = Child()

    _esm = """
    export function render({ model, view }) {
      const div = document.createElement('div')
      const status = document.createElement('div')
      status.id = 'root-ready-status'
      status.textContent = 'waiting'
      view.root.ready.then(() => { status.textContent = 'ready' })
      const child = model.get_child('child')
      div.append(status, child)
      return div
    }
    """


class ReactReady(ReactComponent):

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model, view }) {
      const [status, setStatus] = useState("waiting")
      useEffect(() => { view.ready.then(() => setStatus("ready")) }, [])
      return <div id="ready-status">{status}</div>
    }
    """

class ReactRootReady(ReactComponent):

    child = Child()

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model, view }) {
      const [status, setStatus] = useState("waiting")
      useEffect(() => { view.root.ready.then(() => setStatus("ready")) }, [])
      return <div><div id="root-ready-status">{status}</div>{model.get_child('child')}</div>
    }
    """


@pytest.mark.parametrize('component', [JSReady, ReactReady])
def test_view_ready(page, component):
    example = component()

    serve_component(page, example)

    expect(page.locator('#ready-status')).to_have_text('ready')


@pytest.mark.parametrize('component', [JSRootReady, ReactRootReady])
def test_view_root_ready_with_child(page, component):
    example = component(child=Markdown('Hello'))

    serve_component(page, example)

    expect(page.locator('#root-ready-status')).to_have_text('ready')
    expect(page.locator('.markdown')).to_have_count(1)


class ReactReadyPartialChildren(ReactComponent):

    items = Children()
    active = param.Integer(default=0)

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model, view }) {
      const [status, setStatus] = useState("waiting")
      const [active] = model.useState("active")
      const children = model.get_child("items")
      useEffect(() => { view.ready.then(() => setStatus("ready")) }, [])
      return (
        <div>
          <div id="ready-status">{status}</div>
          <div id="container">{children[active]}</div>
        </div>
      )
    }
    """


class JSReadyPartialChildren(JSComponent):

    items = Children()
    active = param.Integer(default=0)

    _esm = """
    export function render({ model, view }) {
      const div = document.createElement('div')
      const status = document.createElement('div')
      status.id = 'ready-status'
      status.textContent = 'waiting'
      view.ready.then(() => { status.textContent = 'ready' })
      const container = document.createElement('div')
      container.id = 'container'
      const children = model.get_child('items')
      if (children[model.active]) container.appendChild(children[model.active])
      div.append(status, container)
      return div
    }
    """


@pytest.mark.parametrize('component', [JSReadyPartialChildren, ReactReadyPartialChildren])
def test_view_ready_partial_children(page, component):
    example = component(items=[Markdown('Tab 0'), Markdown('Tab 1'), Markdown('Tab 2')])

    serve_component(page, example)

    expect(page.locator('#ready-status')).to_have_text('ready')
    expect(page.locator('#container')).to_have_text('Tab 0\n')


class ReactReadyChildUpdate(ReactComponent):

    child = Child()

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model, view }) {
      const [count, setCount] = useState(0)
      useEffect(() => {
        view.root.ready.then(() => setCount(c => c + 1))
      }, [])
      return (
        <div>
          <div id="ready-count">{count}</div>
          {model.get_child('child')}
        </div>
      )
    }
    """


class ReactChildInner(ReactComponent):

    text = param.String(default="")

    _esm = """
    export function render({ model }) {
      const [text] = model.useState("text")
      return <div className="inner">{text}</div>
    }
    """


def test_react_root_ready_after_child_update(page):
    inner = ReactChildInner(text="first")
    example = ReactReadyChildUpdate(child=inner)

    serve_component(page, example)

    expect(page.locator('#ready-count')).to_have_text('1')
    expect(page.locator('.inner')).to_have_text('first')

    example.child = ReactChildInner(text="second")

    expect(page.locator('.inner')).to_have_text('second')

    # After the child swap, re-check root.ready resolves
    page.wait_for_function("""
        () => {
            const views = Object.values(Bokeh.index)
            if (views.length === 0) return false
            const root = views[0].root
            let resolved = false
            root.ready.then(() => { resolved = true })
            return new Promise(r => setTimeout(() => r(resolved), 100))
        }
    """, timeout=10000)


class ReactReadyChildrenAppend(ListLike, ReactComponent):

    objects = Children()

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model, view }) {
      const [count, setCount] = useState(0)
      useEffect(() => {
        view.root.ready.then(() => setCount(c => c + 1))
      }, [])
      return (
        <div>
          <div id="ready-count">{count}</div>
          <div id="container">{model.get_child("objects")}</div>
        </div>
      )
    }
    """


def test_react_root_ready_after_children_append(page):
    example = ReactReadyChildrenAppend(
        objects=[ReactChildInner(text="child-0")]
    )

    serve_component(page, example)

    expect(page.locator('#ready-count')).to_have_text('1')
    expect(page.locator('.inner')).to_have_count(1)
    expect(page.locator('.inner').first).to_have_text('child-0')

    example.append(ReactChildInner(text="child-1"))

    expect(page.locator('.inner')).to_have_count(2)
    expect(page.locator('.inner').nth(1)).to_have_text('child-1')

    # After appending, root.ready should resolve once the new child is mounted
    page.wait_for_function("""
        () => {
            const views = Object.values(Bokeh.index)
            if (views.length === 0) return false
            const root = views[0].root
            let resolved = false
            root.ready.then(() => { resolved = true })
            return new Promise(r => setTimeout(() => r(resolved), 100))
        }
    """, timeout=10000)


# Re-renders the React child of a JS parent and has it removed before it can
# mount, in either order, the way a component re-rendering its children from
# an async callback can race a change to its children.
RERENDER_REMOVED_CHILD = """
async (order) => {
    const root = Object.values(Bokeh.index)[0]
    const child_view = root.get_child_view(root.model.data.objects[0])
    if (order === 'remove_first') {
        root.model.data.objects = []
        await new Promise((resolve) => setTimeout(resolve, 100))
        child_view.rerender_()
    } else {
        child_view.rerender_()
        root.model.data.objects = []
        await new Promise((resolve) => setTimeout(resolve, 100))
    }
    const timeout = new Promise((resolve) => setTimeout(() => resolve('timeout'), 2000))
    const ready = root.ready.then(() => 'ready')
    return [child_view.is_destroyed, await Promise.race([ready, timeout])]
}
"""

@pytest.mark.parametrize('order', ['remove_first', 'rerender_first'])
def test_react_child_rerendered_and_removed_before_mount_settles_root_ready(page, order):
    example = JSChildren(objects=[ReactChildInner(text='child')])

    serve_component(page, example)
    expect(page.locator('.inner')).to_have_text('child')

    assert page.evaluate(RERENDER_REMOVED_CHILD, order) == [True, 'ready']


class ReactChildrenRace(ReactComponent):

    views = Children()
    editors = Children()

    _esm = """
    export function render({model}) {
      return (
        <div>
          <div id="views">{model.get_child("views")}</div>
          <div id="editors">{model.get_child("editors")}</div>
        </div>
      )
    }"""


# Wraps the host view instance (not the prototype) so only the host's own update
# passes are counted and not the nested builds of its child views.
COUNT_OVERLAPPING_BUILDS = """
() => {
    const find = (view) => {
        if (view.model.type.startsWith('panel.models.esm.')) return view
        for (const child of (view.child_views || [])) {
            const found = find(child)
            if (found) return found
        }
        return null
    }
    let host = null
    for (const root of Object.values(Bokeh.index)) {
        host = find(root)
        if (host) break
    }
    if (host == null) throw new Error('no ESM view found')
    window._overlaps = 0
    window._completed = 0
    let active = 0
    const build = host.build_child_views.bind(host)
    host.build_child_views = async () => {
        active += 1
        if (active > 1) window._overlaps += 1
        try {
            return await build()
        } finally {
            active -= 1
            window._completed += 1
        }
    }
}
"""


def test_children_updates_do_not_overlap(page):
    example = ReactChildrenRace(
        views=[Row(ReactChildInner(text="view-0"))],
        editors=[ReactChildInner(text="editor-0")],
    )

    serve_component(page, example)

    expect(page.locator('.inner')).to_have_count(2)

    page.evaluate(COUNT_OVERLAPPING_BUILDS)

    # Updating two children props in one event triggers one update pass each.
    # Overlapping passes both build a view for the same model and only the last
    # is kept, so the other is orphaned without `remove()` and never settles the
    # promise it handed to `root._await_ready`.
    example.param.update(
        views=[*example.views, Row(ReactChildInner(text="view-1"))],
        editors=[*example.editors, ReactChildInner(text="editor-1")],
    )

    expect(page.locator('.inner')).to_have_count(4)
    expect(page.locator('#views .inner')).to_have_count(2)
    expect(page.locator('#editors .inner')).to_have_count(2)

    wait_until(lambda: page.evaluate('() => window._completed') >= 2, page)
    assert page.evaluate('() => window._overlaps') == 0

    page.wait_for_function("""
        () => {
            const views = Object.values(Bokeh.index)
            if (views.length === 0) return false
            const root = views[0].root
            let resolved = false
            root.ready.then(() => { resolved = true })
            return new Promise(r => setTimeout(() => r(resolved), 100))
        }
    """, timeout=10000)


class ReactChildrenList(ListLike, ReactComponent):

    objects = Children()

    _esm = """
    export function render({ model }) {
      return <div id="container">{model.get_child("objects")}</div>
    }
    """


def test_react_children_shrink_from_end(page):
    example = ReactChildrenList(objects=[
        ReactChildInner(text="child-0"), ReactChildInner(text="child-1")
    ])

    serve_component(page, example)

    expect(page.locator('.inner')).to_have_count(2)
    expect(page.locator('#container > .child-wrapper')).to_have_count(2)

    example.pop(-1)

    # A list that only shrank has to drop the trailing wrapper too.
    expect(page.locator('#container > .child-wrapper')).to_have_count(1)
    expect(page.locator('.inner')).to_have_text('child-0')


@pytest.mark.parametrize('component', [ReactChildrenList, *CHILDREN_COMPONENTS])
def test_children_swap(page, component):
    example = component(objects=[Markdown('A'), Markdown('B')])

    serve_component(page, example)

    expect(page.locator('.markdown')).to_have_text(['A', 'B'])

    # Swapping item by item sends an intermediate list holding one child twice.
    a, b = example
    example[0] = b
    expect(page.locator('.markdown')).to_have_text(['B'])
    example[1] = a

    expect(page.locator('.markdown')).to_have_text(['B', 'A'])


class ReactChildrenWatcher(ListLike, ReactComponent):

    objects = Children()

    _esm = """
    import {useEffect, useState} from "react"

    export function render({ model }) {
      const [changes, setChanges] = useState(0)
      useEffect(() => {
        const cb = () => setChanges((c) => c + 1)
        model.on("objects", cb)
        return () => model.off("objects", cb)
      }, [])
      return (
        <div>
          <div id="changes">{changes}</div>
          {model.get_child("objects")}
        </div>
      )
    }
    """


def test_react_children_watcher_fires(page):
    example = ReactChildrenWatcher(objects=[ReactChildInner(text="child-0")])

    serve_component(page, example)

    expect(page.locator('#changes')).to_have_text('0')

    example.append(ReactChildInner(text="child-1"))

    expect(page.locator('.inner')).to_have_count(2)
    expect(page.locator('#changes')).to_have_text('1')


class JSDuplicateDisplay(JSComponent):

    _esm = """
    export function render({ el }) {
      const div = document.createElement("div")
      div.className = "duplicate"
      return div
    }
    """


def test_esm_component_displayed_twice_renders_both_views(page):
    component = JSDuplicateDisplay()

    serve_component(page, Row(Column(component), Column(component)))

    # Both views of the one model render, not just the first one found.
    expect(page.locator('.duplicate')).to_have_count(2)


class ReactDuplicateDisplay(ReactComponent):

    _esm = """
    export function render() {
      return <div className="duplicate"/>
    }
    """


class AnyWidgetDuplicateDisplay(AnyWidgetComponent):

    _esm = """
    export function render({ el }) {
      const div = document.createElement("div")
      div.className = "duplicate"
      el.append(div)
    }
    """


@pytest.mark.parametrize('component', [ReactDuplicateDisplay, AnyWidgetDuplicateDisplay])
def test_react_component_displayed_twice_renders_both_views(page, component):
    example = component()

    serve_component(page, Row(Column(example), Column(example)))

    expect(page.locator('.duplicate')).to_have_count(2)


class JSEventUnwatch(JSComponent):

    event = param.Event()

    _esm = """
    export function render({ model }) {
      const h1 = document.createElement('h1')
      h1.textContent = "0"
      const cb = () => {
        h1.textContent = `${parseInt(h1.textContent) + 1}`
        model.off('event', cb)
      }
      model.on('event', cb)
      return h1
    }
    """


def test_unwatch_event(page):
    example = JSEventUnwatch()

    serve_component(page, example)

    expect(page.locator('h1')).to_have_text('0')

    example.param.trigger('event')

    expect(page.locator('h1')).to_have_text('1')

    example.param.trigger('event')
    page.wait_for_timeout(300)

    expect(page.locator('h1')).to_have_text('1')


class JSRerenderWatchers(JSComponent):

    child = Child()

    nested = param.ClassSelector(class_=Nested)

    _esm = """
    export function render({ model }) {
      window.__renders = (window.__renders || 0) + 1
      window.__nested_calls = window.__nested_calls || 0
      window.__width_calls = window.__width_calls || 0
      model.on('nested.text', () => { window.__nested_calls++ })
      model.on('width', () => { window.__width_calls++ })
      const div = document.createElement('div')
      div.append(model.get_child('child'))
      return div
    }
    """


def test_rerender_disconnects_nested_and_model_property_watchers(page):
    nested = Nested(text='a')
    example = JSRerenderWatchers(child=INIT, nested=nested, width=200)

    serve_component(page, example)

    expect(page.locator('.markdown')).to_have_text(INIT)

    example.child = ALT

    expect(page.locator('.markdown')).to_have_text(ALT)
    wait_until(lambda: page.evaluate('window.__renders') == 2, page)

    nested.text = 'b'
    example.width = 300

    wait_until(lambda: page.evaluate('window.__nested_calls') >= 1, page)
    wait_until(lambda: page.evaluate('window.__width_calls') >= 1, page)
    page.wait_for_timeout(200)

    # The first render's watchers must not survive the re-render.
    assert page.evaluate('window.__nested_calls') == 1
    assert page.evaluate('window.__width_calls') == 1


class JSCustomMsg(JSComponent):

    _esm = """
    export function render({ model }) {
      window.__msgs = window.__msgs || 0
      model.on('msg:custom', () => { window.__msgs++ })
      const div = document.createElement('div')
      div.className = 'msg-target'
      return div
    }
    """


class AnyWidgetRerender(AnyWidgetComponent):

    child = Child()

    _esm = """
    window.__log = []
    export async function render({ model, el }) {
      const div = document.createElement('div')
      div.className = 'target'
      el.append(div)
      model.on('msg:custom', (msg) => window.__log.push(msg))
      if (window.__gated) {
        await new Promise((resolve) => { window.openRender = resolve })
      }
      div.append(model.get_child('child'))
      return () => {
        window.__log.push('cleanup')
        el.removeChild(div)
      }
    }
    """


@pytest.mark.parametrize('component', [JSChildren, AnyWidgetChildren, AnyWidgetAsyncChildren])
def test_children_rapid_changes_render_once(page, component):
    a, b, c = Markdown('A'), Markdown('B'), Markdown('C')
    example = component(objects=[a])

    serve_component(page, example)
    expect(page.locator('.markdown')).to_have_text(['A'])

    for objects in ([a, b], [b], [c, a, b], [b, c], [c, b, a], [a, c]) * 3:
        example.objects = objects

    expect(page.locator('#container .markdown')).to_have_text(['A', 'C'])
    page.wait_for_timeout(300)
    expect(page.locator('#container')).to_have_count(1)


def test_anywidget_child_change_cleans_up_previous_render(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = AnyWidgetRerender(child=INIT)
    layout = Column(example)

    serve_component(page, layout)
    expect(page.locator('.target')).to_have_text(INIT)

    example.child = ALT
    expect(page.locator('.target')).to_have_text(ALT)

    example._send_msg('msg')
    wait_until(lambda: page.evaluate('window.__log') == ['cleanup', 'msg'], page)

    layout.clear()
    expect(page.locator('.target')).to_have_count(0)
    wait_until(lambda: page.evaluate('window.__log') == ['cleanup', 'msg', 'cleanup'], page)
    assert errors == []


class AnyWidgetHandler(AnyWidgetComponent):

    child = Child()

    _esm = """
    window.__log = []
    export function render({ model, el }) {
      let div = document.createElement('div')
      div.className = 'target'
      div.append(model.get_child('child'))
      el.append(div)
      const update = () => {
        window.__log.push('handler')
        div.replaceChildren(model.get_child('child'))
      }
      model.on('change:child', update)
      return () => {
        window.__log.push('cleanup')
        model.off('change:child', update)
        div.remove()
        div = null
      }
    }"""


def test_anywidget_child_handler_does_not_run_after_cleanup(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = AnyWidgetHandler(child=INIT)

    serve_component(page, example)
    expect(page.locator('.target')).to_have_text(INIT)

    example.child = ALT
    expect(page.locator('.target')).to_have_text(ALT)
    page.wait_for_timeout(300)
    assert page.evaluate('window.__log') == ['handler', 'cleanup']
    assert errors == []


class JSScrollToEnd(JSComponent):

    objects = Children()

    _esm = """
    export function render({ model, el }) {
      el.style.height = '100px'
      el.style.overflow = 'auto'
      const div = document.createElement('div')
      div.id = 'container'
      div.append(...model.get_child('objects'))
      el.append(div)
      model.on('objects', () => { el.scrollTop = el.scrollHeight })
    }"""


def test_js_child_handler_runs_on_drawn_children(page):
    example = JSScrollToEnd(objects=[Markdown(f'{i}') for i in range(12)])

    serve_component(page, example)
    expect(page.locator('#container .markdown')).to_have_count(12)

    for i in range(3):
        example.objects = [*example.objects, Markdown(f'new {i}')]
        expect(page.locator('#container .markdown')).to_have_count(13 + i)
        wait_until(lambda: page.locator('#container').evaluate("""(div) => {
          const el = div.parentElement
          return el.scrollTop > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 1
        }"""), page)


class AnyWidgetCountedHandler(AnyWidgetComponent):

    child = Child()

    _esm = """
    window.__log = []
    export function render({ model, el }) {
      const div = document.createElement('div')
      div.className = 'target'
      div.append(model.get_child('child'))
      el.append(div)
      model.on('change:child', () => {
        window.__log.push([div.isConnected, model.get_child('child') instanceof Element])
        if (window.__fail) {
          throw new Error('handler failed')
        }
      })
    }"""


@pytest.mark.parametrize('fail', [False, True])
def test_anywidget_child_handler_runs_once_per_change(page, fail):
    page.add_init_script(f'window.__fail = {str(fail).lower()}')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = AnyWidgetCountedHandler(child=INIT)

    serve_component(page, example, wait=not fail)
    expect(page.locator('.target')).to_have_text(INIT)

    for text in (ALT, INIT, ALT):
        example.child = text
        expect(page.locator('.target')).to_have_text(text)

    page.wait_for_timeout(300)
    assert page.evaluate('window.__log') == [[True, True]] * 3
    assert len(errors) == (3 if fail else 0)


class AnyWidgetUnusedOther(AnyWidgetChild):

    other = Child()


def test_anywidget_unused_child_change_keeps_shown_child(page):
    example = AnyWidgetUnusedOther(child=INIT)

    serve_component(page, example)
    expect(page.locator('button')).to_have_text(INIT)

    for text in ('first', 'second'):
        example.other = text
        page.wait_for_function("""(text) => [...Bokeh.documents[0].all_models].some(
          (m) => typeof m.text === 'string' && m.text.includes(text)
        )""", arg=text)
        page.wait_for_timeout(300)
        expect(page.locator('button')).to_have_text(INIT)
    assert example.render_count == 1

    example.child = ALT
    expect(page.locator('button')).to_have_text(ALT)
    example.other = 'third'
    page.wait_for_timeout(300)
    expect(page.locator('button')).to_have_text(ALT)


class AnyWidgetAwaitsChange(AnyWidgetComponent):

    child = Child()

    _esm = """
    export async function render({ model, el }) {
      const div = document.createElement('div')
      div.className = 'target'
      el.append(div)
      if (!window.__waited) {
        window.__waited = true
        await new Promise((resolve) => model.on('change:child', resolve))
      }
      div.append(model.get_child('child'))
    }"""


def test_anywidget_async_render_waits_for_child_change(page):
    example = AnyWidgetAwaitsChange(child=INIT)

    serve_component(page, example, wait=False)
    page.wait_for_function('window.__waited')
    example.child = ALT

    expect(page.locator('.target')).to_have_text(ALT)
    expect(page.locator('.target')).to_have_count(1)


class AnyWidgetReturnsElement(AnyWidgetComponent):

    child = Child()

    _esm = """
    export function render({ model, el }) {
      const div = document.createElement('div')
      div.className = 'target'
      div.append(model.get_child('child'))
      el.append(div)
      return div
    }"""


def test_anywidget_render_returning_element_is_not_called(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = AnyWidgetReturnsElement(child=INIT)
    layout = Column(example)

    serve_component(page, layout)
    expect(page.locator('.target')).to_have_text(INIT)

    example.child = ALT
    expect(page.locator('.target')).to_have_text(ALT)
    layout.clear()
    expect(page.locator('.target')).to_have_count(0)
    page.wait_for_timeout(300)
    assert errors == []


class AnyWidgetGated(AnyWidgetComponent):

    child = Child()

    _esm = """
    window.__renders = 0
    export async function render({ model, el }) {
      const first = ++window.__renders === 1
      if (first) {
        await new Promise((resolve) => { window.openRender = resolve })
      }
      const div = document.createElement('div')
      div.className = 'target'
      div.append(model.get_child('child'))
      el.append(div)
      if (first && window.__fail) {
        throw new Error('render failed')
      }
    }"""


class AnyWidgetUnusedChild(AnyWidgetGated):

    _esm = AnyWidgetGated._esm.replace("model.get_child('child')", "'ready'")


class AnyWidgetSyncFailure(AnyWidgetComponent):

    child = Child()

    _esm = """
    window.__renders = 0
    export function render({ model, el }) {
      const div = document.createElement('div')
      div.className = 'target'
      div.append(model.get_child('child'))
      el.append(div)
      if (++window.__renders === 1) {
        throw new Error('render failed')
      }
    }"""


def change_child_during_render(page, example):
    serve_component(page, example, wait=False)
    page.wait_for_function("typeof window.openRender === 'function'")
    doc = next(iter(example._documents))
    doc.add_next_tick_callback(lambda: setattr(example, 'child', ALT))
    page.wait_for_function("""(text) => [...Bokeh.documents[0].all_models].some(
      (m) => typeof m.text === 'string' && m.text.includes(text)
    )""", arg=ALT)
    page.evaluate('() => window.openRender()')


def test_anywidget_unused_child_change_during_async_render_renders_once(page):
    example = AnyWidgetUnusedChild(child=INIT)

    change_child_during_render(page, example)

    expect(page.locator('.target')).to_have_text('ready')
    page.wait_for_timeout(300)
    assert page.evaluate('window.__renders') == 1


def test_anywidget_child_change_renders_again_after_failed_render(page):
    page.add_init_script('window.__fail = true')
    example = AnyWidgetGated(child=INIT)

    serve_component(page, example, wait=False)
    page.wait_for_function("typeof window.openRender === 'function'")
    with page.expect_event('pageerror'):
        page.evaluate('() => window.openRender()')
    example.child = ALT

    expect(page.locator('.target')).to_have_text(ALT)
    expect(page.locator('.target')).to_have_count(1)


def test_anywidget_child_change_renders_again_after_failed_sync_render(page):
    example = AnyWidgetSyncFailure(child=INIT)

    with page.expect_event('pageerror'):
        serve_component(page, example, wait=False)
    for text in (ALT, INIT):
        example.child = text
        expect(page.locator('.target')).to_have_text(text)
        expect(page.locator('.target')).to_have_count(1)


@pytest.mark.parametrize('remove', [False, True])
def test_anywidget_child_change_during_async_render(page, remove):
    page.add_init_script('window.__gated = true')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    example = AnyWidgetRerender(child=INIT)
    layout = Column(example)

    serve_component(page, layout, wait=False)
    page.wait_for_function("typeof window.openRender === 'function'")

    doc = next(iter(layout._documents))
    doc.add_next_tick_callback(lambda: setattr(example, 'child', ALT))
    page.wait_for_function("""(text) => [...Bokeh.documents[0].all_models].some(
      (m) => typeof m.text === 'string' && m.text.includes(text)
    )""", arg=ALT)
    if remove:
        doc.add_next_tick_callback(layout.clear)
        expect(page.locator('.target')).to_have_count(0)
    page.evaluate('() => { window.__gated = false; window.openRender() }')

    if remove:
        wait_until(lambda: page.evaluate('window.__log') == ['cleanup'], page)
    else:
        expect(page.locator('.target')).to_have_text(ALT)
        expect(page.locator('.target')).to_have_count(1)
        assert page.evaluate('window.__log') == ['cleanup']
    assert errors == []


def test_custom_msg_reaches_live_views_only(page):
    example = JSCustomMsg()
    layout = Row(Column(example), Column(example))

    serve_component(page, layout)

    expect(page.locator('.msg-target')).to_have_count(2)

    example._send_msg({'text': 'a'})

    wait_until(lambda: page.evaluate('window.__msgs') == 2, page)

    model_id = next(iter(example._models.values()))[0].ref['id']
    event_views = f"Bokeh.documents[0].get_model_by_id('{model_id}')._event_views.size"
    assert page.evaluate(event_views) == 2

    layout[1] = Markdown('removed')

    expect(page.locator('.msg-target')).to_have_count(1)
    # Removing a Column cleans up the shared component's Python models, so
    # the dispatch set is checked in the browser instead of sending again.
    wait_until(lambda: page.evaluate(event_views) == 1, page)


def _same_name_components():
    # Two classes sharing a name and an ESM length used to share a cache key.
    def make(text):
        class Collide(JSComponent):
            _esm = f"""
            export function render() {{
              const h1 = document.createElement('h1')
              h1.textContent = "{text}"
              return h1
            }}
            """
        return Collide
    return make('AAA'), make('BBB')


def test_same_name_and_length_components_do_not_share_module(page):
    first, second = _same_name_components()

    serve_component(page, Row(first(), second()))

    expect(page.locator('h1')).to_have_count(2)
    expect(page.locator('h1').nth(0)).to_have_text('AAA')
    expect(page.locator('h1').nth(1)).to_have_text('BBB')


MUI_BLUE = 'rgb(25, 118, 210)'


class MuiButton(ReactComponent):

    _importmap = {
        "imports": {
            "@mui/material/": "https://esm.sh/@mui/material@5.16.7/",
        }
    }

    _esm = """
    import Button from "@mui/material/Button"

    export function render() {
      return <Button variant="contained">MUI</Button>
    }
    """


class ReactRenderCounter(ReactComponent):

    _esm = """
    export function render({ model }) {
      window.__renders = (window.__renders || 0) + 1
      return <h1 className="counter">counter</h1>
    }
    """


def test_mui_component_styled_after_plain_react_component(page):
    layout = Row(ReactRenderCounter())

    serve_component(page, layout)

    expect(page.locator('.counter')).to_have_count(1)

    # The plain component defines the React wrappers first, which must not
    # strip emotion from a later MUI component sharing the same React.
    layout.append(MuiButton())

    expect(page.locator('.MuiButton-root')).to_have_css('background-color', MUI_BLUE)


def test_mui_component_keeps_styles_when_moved(page):
    layout = Column(ReactRenderCounter(), MuiButton())

    serve_component(page, layout)

    button = page.locator('.MuiButton-root')
    expect(button).to_have_css('background-color', MUI_BLUE)

    layout.objects = layout.objects[::-1]

    expect(page.locator('.counter')).to_have_count(1)
    expect(button).to_have_css('background-color', MUI_BLUE)


def test_append_does_not_rerender_unmoved_siblings(page):
    layout = Column(*(ReactRenderCounter() for _ in range(3)))

    serve_component(page, layout)

    expect(page.locator('.counter')).to_have_count(3)
    page.wait_for_function('Bokeh.index.roots[0].is_idle')
    page.wait_for_timeout(200)
    renders = page.evaluate('window.__renders')

    layout.append(ReactRenderCounter())

    expect(page.locator('.counter')).to_have_count(4)
    page.wait_for_timeout(300)

    assert page.evaluate('window.__renders') == renders + 1


class ReactSlowMount(ReactComponent):

    _esm = """
    export function render() {
      React.useEffect(() => { (window.__mount_frames ??= []).push(window.__frame) }, [])
      const start = performance.now()
      while (performance.now() - start < 2) {}
      return <div className="slow-mount">mounted</div>
    }
    """


def test_many_react_roots_mount_in_few_frames(page):
    layout = Column(ReactSlowMount())

    serve_component(page, layout)

    expect(page.locator('.slow-mount')).to_have_count(1)
    page.evaluate("""() => {
      window.__frame = 0
      window.__mount_frames = []
      const tick = () => { window.__frame++; requestAnimationFrame(tick) }
      requestAnimationFrame(tick)
    }""")

    layout.objects = [ReactSlowMount() for _ in range(100)]

    expect(page.locator('.slow-mount')).to_have_count(100)
    frames = page.evaluate('window.__mount_frames')
    assert len(frames) == 100
    # Unbatched, React yields to the browser every 5ms, so the 200ms of
    # rendering would be spread over about 40 frames.
    assert max(frames) - min(frames) < 15


class ReactThrows(ReactComponent):

    _esm = """
    export function render() {
      throw new Error("render failed")
    }
    """


def test_react_root_failing_to_render_does_not_block_other_roots(page):
    layout = Column(ReactUpdate(text='before'))

    serve_component(page, layout)

    expect(page.locator('h1')).to_have_text('before')

    layout.objects = [ReactThrows(), ReactUpdate(text='after'), ReactThrows(), ReactUpdate(text='last')]

    expect(page.locator('h1')).to_have_text(['after', 'last'])


class ReactBusyMount(ReactComponent):

    delay = param.Integer(default=1)

    _esm = """
    export function render({ model }) {
      window.__on_busy_mount?.()
      const start = performance.now()
      while (performance.now() - start < model.delay) {}
      return <div className="busy-mount">mounted</div>
    }
    """


def test_nested_react_roots_mount_without_long_tasks(page):
    layout = Column(ReactBusyMount())

    serve_component(page, layout)

    expect(page.locator('.busy-mount')).to_have_count(1)
    page.wait_for_function('Bokeh.index.roots[0].is_idle')
    if not page.evaluate("PerformanceObserver.supportedEntryTypes.includes('longtask')"):
        pytest.skip('longtask entries are not supported')
    page.evaluate("""() => {
      window.__long_tasks = []
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) { window.__long_tasks.push(entry.duration) }
      }).observe({type: 'longtask'})
    }""")

    # Each level's roots are queued from the mount of the level above it.
    tree = ReactChildren(objects=[ReactBusyMount(delay=5) for _ in range(4)])
    for _ in range(12):
        tree = ReactChildren(objects=[*(ReactBusyMount(delay=5) for _ in range(4)), tree])
    layout.objects = [tree]

    expect(page.locator('.busy-mount')).to_have_count(52)
    page.wait_for_timeout(200)
    long_tasks = page.evaluate('window.__long_tasks')

    # The ~260ms of mounting must yield to the browser every MOUNT_BUDGET
    # (50ms), not only between the batches of a single nesting level.
    assert max(long_tasks, default=0) < 150, long_tasks


class GatedModule(JSComponent):

    # Its module resolves only once the page calls openGate(), so the view
    # building it, and the parent waiting for it, stay initializing until then.
    _esm = """
    await new Promise((resolve) => { window.openGate = resolve })
    export function render({ el }) { el.textContent = "Gated" }
    """


class ReactObjects(ReactComponent):

    objects = Children()

    _esm = """
    export function render({ model }) {
      return <div>{model.get_child("objects")}</div>
    }
    """


def _change_while_gated(page, root, obj, objects):
    page.wait_for_function("typeof window.openGate === 'function'")
    doc = next(iter(root._documents))
    doc.add_next_tick_callback(lambda: setattr(obj, 'objects', objects))
    page.wait_for_function("""() => [...Bokeh.documents[0].all_models].some(
      (m) => typeof m.text === 'string' && m.text.includes('After')
    )""")
    page.evaluate("window.openGate()")


def test_detached_component_host_subscription(page):
    class Probe(JSComponent):
        _esm = """
        export function render({view, el}) {
          const detached = new view.constructor({model: view.model.clone(), parent: null})
          const {host} = detached
          const stop = host.on('connection_lost', () => {})
          stop()
          if (host.document == null) el.textContent = 'detached'
        }
        """

    serve_component(page, Probe())
    expect(page.get_by_text('detached')).to_be_visible()


def test_child_view_placement(page):
    class Wrapper(JSComponent):
        items = Children()
        _esm = """
        export function render({view, host}) {
          const logical = {model: {kind: 'group'}}
          const [root, nested] = host.children('items')
          view.child_placement = id => {
            if (id === root.id) return {parent: null, root: true}
            if (id === nested.id) return {parent: logical, root: false}
          }
          host.content_el.append(...host.render_children('items'))
        }
        """

    class Island(JSComponent):
        _esm = """
        export function render({host}) {
          const parent = host.parent === null ? 'none' : host.parent.model.kind
          host.content_el.textContent = [parent, host.is_root, host.is_document_root].join(':')
        }
        """

    serve_component(page, Wrapper(items=[Island(), Island(), Island()]))
    expect(page.get_by_text('none:true:true')).to_be_visible()
    expect(page.get_by_text('group:false:false')).to_be_visible()
    expect(page.get_by_text('Wrapper:false:false')).to_be_visible()


def test_react_child_style_replaced_on_rerender(page):
    class Badge(ReactComponent):
        child = Child()
        _esm = """
        export function render({host, view}) {
          const [margin, setMargin] = React.useState(0)
          const child = host.render_children('child', {style: {margin: margin + 'px'}})
          const rules = view.child_views[0].parent_style.css.match(/:host/g)
          return <div>
            <button onClick={() => setMargin(margin + 1)}>{margin}:{rules.length}</button>
            {child}
          </div>
        }
        """

    serve_component(page, Badge(child=JSUpdate(text='item', css_classes=['badge-item'])))
    button = page.get_by_role('button')
    for margin in range(1, 4):
        button.click()
        expect(button).to_have_text(f'{margin}:1')
        expect(page.locator('.badge-item')).to_have_css('margin', f'{margin}px')


@pytest.mark.parametrize('shadow', [True, False])
def test_react_host_style_and_layout(page, shadow):
    class ThemedBox(ReactObjects):
        _importmap = {'imports': {'@mui/material/': 'https://esm.sh/@mui/material@5.16.7/'}}

    class Probe(ReactComponent):
        _esm = """
        export function render({model, host}) {
          React.useEffect(() => {
            const stop = model.on('layout', () => host.host_el.dataset.layout = 'yes')
            host.invalidate_layout()
            return stop
          }, [])
          const {parent, root} = host
          const local = parent.style_root !== root.style_root && parent.parent === root
          return <span>{[local, host.shares_style_root, host.style_root === parent.style_root,
            host.overlay_root === host.content_el, host.page_el === root.content_el].join(':')}</span>
        }
        """

    box = ThemedBox(objects=[Probe(use_shadow_dom=shadow)])
    serve_component(page, ReactObjects(objects=[box]))
    shared = str(not shadow).lower()
    expect(page.get_by_text(f'true:{shared}:{shared}:true:true')).to_be_visible(timeout=15000)
    expect(page.locator('[data-layout=yes]')).to_have_count(1)


def test_react_external_style_root(page):
    class External(ReactComponent):
        _esm = """
        export function render({host}) {
          const style = document.createElement('style')
          style.textContent = '#external { color: rgb(1, 2, 3) }'
          host.style_root.append(style)
          return <span>{host.content_el.id}</span>
        }
        """

        def _get_properties(self, doc):
            return dict(super()._get_properties(doc), root_node='#external')

    serve_component(page, External())
    expect(page.locator('#external')).to_have_text('external')
    expect(page.locator('#external')).to_have_css('color', 'rgb(1, 2, 3)')


def test_native_parent_repeated_child_ready(page):
    """A Bokeh layout can reuse one child view for two positions."""
    class Probe(JSComponent):
        _esm = """
        export function render({host}) {
          const children = host.parent.child_elements()
          host.content_el.textContent = [children.length, children[0] === children[1],
            host.parent.children_ready()].join(':')
        }
        """

    child = Probe()
    serve_component(page, Row(child, child))
    expect(page.get_by_text('2:true:true')).to_be_visible()


def test_native_parent_readiness_and_css_basis(page):
    class Slot(JSComponent):
        items = Children()
        _esm = """
        export function render({view, host}) {
          const [child] = view.child_views
          const sizing = child.box_sizing.bind(child)
          child.box_sizing = () => ({...sizing(), width_policy: 'fixed', width: '50%'})
          host.content_el.append(...host.render_children('items', {direction: 'row'}))
          const stop = host.parent.on_children_change(() => {
            host.content_el.dataset.ready = String(host.parent.children_ready())
            stop()
          })
        }
        """

    layout = Column(Slot(items=[JSUpdate(text='item', css_classes=['item-host'])]))
    serve_component(page, layout)
    expect(page.locator('.item-host')).to_have_css('flex-basis', '50%')
    layout.append(JSUpdate(text='new'))
    expect(page.get_by_text('new')).to_be_visible()
    expect(page.locator('[data-ready=false]')).to_have_count(1)


def test_children_change_while_a_later_sibling_initializes(page):
    column = Column(Markdown('Before'))
    parent = ReactObjects(objects=[column, GatedModule()])

    serve_component(page, parent, wait=False)
    _change_while_gated(page, parent, column, [Markdown('After')])

    expect(page.get_by_text('Gated')).to_be_visible()
    expect(page.get_by_text('After')).to_be_visible()
    expect(page.get_by_text('Before')).to_have_count(0)


def test_children_change_while_the_view_initializes(page):
    gated = GatedModule()
    inner = ReactObjects(objects=[Markdown('Before'), gated])
    parent = ReactObjects(objects=[inner])

    serve_component(page, parent, wait=False)
    _change_while_gated(page, parent, inner, [Markdown('After'), gated])

    expect(page.get_by_text('Gated')).to_be_visible()
    expect(page.get_by_text('After')).to_be_visible()
    expect(page.get_by_text('Before')).to_have_count(0)


def test_react_child_replaced_while_parent_removed_releases_views(page):
    old, new = JSUpdate(text='Old'), JSUpdate(text='New')
    holder = ReactChild(child=old)
    layout = Column(holder, new, old)

    serve_component(page, layout)
    expect(page.locator('h1')).to_have_count(3)

    ids = {
        name: next(iter(obj._models.values()))[0].ref['id']
        for name, obj in [('holder', holder), ('old', old), ('new', new), ('root', layout)]
    }
    page.evaluate(f"""async () => {{
      const get = (id) => Bokeh.documents[0].get_model_by_id(id)
      window.__old = get('{ids['old']}')
      window.__new = get('{ids['new']}')
      window.__old_views = [...window.__old._event_views]
      get('{ids['holder']}').data.child = window.__new
      // Removes the holder while it is still building the new child's view.
      await Promise.resolve()
      const root = get('{ids['root']}')
      root.children = root.children.slice(1)
    }}""")

    wait_until(lambda: page.evaluate(
        '[window.__old._event_views.size, window.__new._event_views.size]'
    ) == [1, 1], page)
    assert page.evaluate('window.__old_views.map((view) => view.is_destroyed).sort()') == [False, True]


def test_slow_import_does_not_replace_a_newer_module(page):
    class ReloadComponent(JSComponent):
        _esm = """
        export function render({ view }) {
          window.__view = view
          return Object.assign(document.createElement("h1"), { textContent: "old" })
        }
        """

    held = []
    page.route("**/held.js", lambda route: held.append(route))
    serve_component(page, ReloadComponent())
    expect(page.locator("h1")).to_have_text("old")

    esm = """
    import { NAME } from "https://panel-test.invalid/held.js"
    export function render() {
      return Object.assign(document.createElement("h1"), { textContent: NAME })
    }
    """
    page.evaluate("(esm) => { window.__view.model.esm = esm }", esm)
    wait_until(lambda: len(held) == 1, page)
    page.evaluate("""(esm) => {
      const {model} = window.__view
      window.__slow = model.compiled_module
      model.esm = esm
    }""", esm.replace('import { NAME } from "https://panel-test.invalid/held.js"', 'const NAME = "latest"'))
    expect(page.locator("h1")).to_have_text("latest")

    held[0].fulfill(body="export const NAME = 'slow'", content_type="application/javascript")
    page.evaluate("window.__slow.then(() => new Promise((resolve) => setTimeout(resolve)))")
    expect(page.locator("h1")).to_have_text("latest")
