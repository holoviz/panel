"""Component conformance probes. Override serve_host to exercise another renderer."""

import re

import param
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect

from panel.config import config
from panel.custom import (
    AnyWidgetComponent, Child, Children, JSComponent, ReactComponent,
)
from panel.layout import (
    Card, Column, FlexBox, Row,
)
from panel.pane import HTML, Markdown
from panel.tests.util import serve_component, wait_until

pytestmark = [pytest.mark.ui, pytest.mark.usefixtures('cache_remote_requests')]


@pytest.fixture
def serve_host(page):
    return lambda component: serve_component(page, component)


class Counter(JSComponent):

    value = param.Integer()

    _constants = {'step': 2}
    _esm = """
    export function render({model, host}) {
      const button = document.createElement('button')
      host.content_el.append(button)
      button.id = model.id
      button.onclick = event => {
        model.set({value: model.get('value') + model.constants.step})
        model.send_event('click', event)
      }
      const update = () => button.textContent = `${model.kind}: ${model.get('value')}`
      update()
      model.on('change:value', update)
      const stop = model.on(['change', 'msg'], () => {
        button.dataset.changed = Number(button.dataset.changed ?? 0) + 1
      })
      model.on('msg', msg => {
        if (msg === 'stop') stop()
        model.send_msg(msg)
      })
      model.on('remove', () => document.body.dataset.removed = model.id)
    }
    """

    def _handle_msg(self, msg):
        self.received = msg


class Box(ReactComponent):

    items = Children()

    _esm = """
    export function render({model, host}) {
      const items = model.render_children('items', {direction: 'row', style: {margin: '0px'}})
      React.useEffect(() => host.on_children_change(() => {
        host.host_el.dataset.ready = String(host.children_ready())
      }), [])
      const handles = model.children('items')
      return <section style={{display: 'flex'}} data-kinds={handles.map(h => h.kind).join(',')}
               data-width={handles[0]?.layout.width} data-first={handles[0]?.get('value')}>
        {items}
      </section>
    }
    """


class HostedBox(Box):
    _constants = {'hostable': True}


def test_hosted_placements_keep_independent_state(page):
    class Button(ReactComponent):
        value = param.Integer()
        _constants = {'hostable': True}
        _esm = """
        export function render({model, host, view}) {
          const [count, setCount] = React.useState(0)
          const [value, setValue] = model.useState('value')
          const inline = host.shares_style_root && !view && host.parent.has_child(host)
          return <button onClick={() => {setCount(count + 1); setValue(v => v + 1)}}>
            {String(inline)}:{count}:{value}
          </button>
        }
        """

    child = Button()
    first = HostedBox(items=[child, child])
    second = HostedBox(items=[child])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[first, second]))
    buttons = page.get_by_role('button')
    expect(buttons).to_have_text(['true:0:0'] * 3)
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 0
    assert buttons.evaluate_all('els => new Set(els.map(el => el.parentNode.id)).size') == 3
    buttons.last.click()
    expect(buttons).to_have_text(['true:0:1', 'true:0:1', 'true:1:1'])
    wait_until(lambda: child.value == 1, page)
    first.items = []
    expect(buttons).to_have_text(['true:1:1'])
    child.value = 2
    expect(buttons).to_have_text(['true:1:2'])


def test_hosted_mount_waits_for_child_elements(page):
    class Parent(HostedBox):
        _esm = """
        export function render({model, host}) {
          model.useMount(() => {
            host.host_el.dataset.mounted = host.child_elements('items').filter(el => el.isConnected).length
          })
          return host.render_children('items')
        }
        """

    counter = Counter()
    inner = Parent(items=[counter], css_classes=['inner'])
    with config.set(hosted=True):
        serve_component(page, Parent(items=[inner]))
    expect(page.get_by_role('button')).to_be_visible()
    expect(page.locator('.inner')).to_have_attribute('data-mounted', '1')
    assert page.evaluate('Bokeh.index.roots[0].el.dataset.mounted') == '1'
    inner.items = [counter, Counter()]
    expect(page.get_by_role('button')).to_have_count(2)
    expect(page.locator('.inner')).to_have_attribute('data-mounted', '1')


def test_hosted_transparent_root(page):
    class Wrapper(HostedBox):
        _esm = """
        export function render({host}) {
          return host.render_children('items', {root: true})
        }
        """

    class Meter(JSComponent):
        _constants = {'hostable': True}
        _esm = """
        export function render({el, host}) {
          el.textContent = [host.is_root, host.is_document_root, el.offsetWidth, el.offsetHeight].join(':')
        }
        """

    with config.set(hosted=True):
        serve_component(page, Wrapper(items=[Meter(width=200, height=50)]))
    expect(page.get_by_text('true:true:200:50')).to_be_visible()


def test_hosted_js_slots_and_unadapted_islands(page):
    class Slot(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({model, host, el}) {
          el.dataset.shared = host.shares_style_root
          el.append(...model.get_child('items'))
          model.on('msg', msg => el.dataset.message = msg)
        }
        """

    class Legacy(ReactComponent):
        _esm = """
        export function render({view, host}) {
          return <span>{view.model.class_name}:{host.parent.model.kind}</span>
        }
        """

    counter = Counter()
    slot = Slot(items=[counter, Legacy(), counter])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[slot]))
    content = page.locator('[data-shared=true]')
    expect(content.get_by_text('Legacy:Slot')).to_be_visible()
    buttons = content.get_by_role('button')
    expect(buttons).to_have_count(2)
    buttons.first.click()
    expect(buttons).to_have_text(['Counter: 2', 'Counter: 2'])
    slot.items = [counter]
    expect(buttons).to_have_count(1)
    slot._send_msg('updated')
    expect(content).to_have_attribute('data-message', 'updated')
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 1


@pytest.mark.parametrize('nesting', [False, True])
def test_hosted_native_layout_and_scoped_styles(page, nesting):
    if nesting:
        page.add_init_script('delete window.CSSScopeRule')
    sheet = ':host(.selected, .other) strong { color: rgb(1, 2, 3) }'
    text = Markdown('**Shared**', css_classes=['selected'], stylesheets=[sheet])
    html = HTML('<strong>Plain</strong>', width=100)
    layout = Column(Row(text), Row(text, html))
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[layout]))
    rows = page.locator('[data-pn-host].bk-Row')
    expect(rows).to_have_count(2)
    expect(rows.first.locator('strong')).to_have_text('Shared')
    expect(rows.last.locator('strong')).to_have_text(['Shared', 'Plain'])
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 0
    expect(rows.first.locator('strong')).to_have_css('color', 'rgb(1, 2, 3)')
    expect(rows.last.locator('strong').last).not_to_have_css('color', 'rgb(1, 2, 3)')
    expect(rows.last.locator('[data-pn-host]').last).to_have_css('flex', '0 0 100px')
    layout.pop(0)
    text.object = '**Updated**'
    expect(rows.locator('strong')).to_have_text(['Updated', 'Plain'])
    rows.locator('strong').first.evaluate("""el => {
      const model = Bokeh.index.roots[0].model.data.items[0].children[0].children[0]
      model.stylesheets = ['strong { color: rgb(4, 5, 6) }']
    }""")
    expect(rows.locator('strong').first).to_have_css('color', 'rgb(4, 5, 6)')


def test_hosted_flexbox_updates(page):
    layout = FlexBox(HTML('first'), gap='3px')
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[layout]))
    flex = page.locator('[data-pn-host] > [id^="flexbox-"]')
    expect(flex).to_have_css('flex-direction', 'row')
    expect(flex).to_have_css('gap', '3px')
    layout.param.update(flex_direction='column', gap='9px')
    layout.append(HTML('second'))
    expect(flex).to_have_css('flex-direction', 'column')
    expect(flex).to_have_css('gap', '9px')
    expect(flex.locator('[data-pn-host]')).to_have_text(['first', 'second'])
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 0


def test_hosted_layout_keeps_specialized_views(page):
    pane = Markdown('Start', enable_streaming=True)
    layout = Column(pane, Card('Details', title='Section', collapsed=True))
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[layout]))
    expect(page.get_by_text('Section')).to_be_visible()
    assert page.evaluate('Bokeh.index.roots[0].child_views.map(v => v.model.type.split(".").pop())') == ['Card']
    pane.object += ' and **end**'
    expect(page.locator('.markdown strong')).to_have_text('end')
    page.get_by_text('Section').click()
    expect(page.get_by_text('Details')).to_be_visible()


def test_hosted_child_css_bundle(page):
    class Bundled(HostedBox):
        def _get_properties(self, doc):
            props = super()._get_properties(doc)
            props['css_bundle'] = 'section { color: rgb(12, 34, 56) }'
            return props

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Bundled(), HostedBox()]))
    sections = page.locator('[data-pn-host] section')
    expect(sections.first).to_have_css('color', 'rgb(12, 34, 56)')
    expect(sections.last).not_to_have_css('color', 'rgb(12, 34, 56)')
    page.evaluate("Bokeh.index.roots[0].model.data.items[0].css_bundle = 'section { color: red }'")
    expect(sections.first).to_have_css('color', 'rgb(255, 0, 0)')


@pytest.mark.parametrize('imported', [False, True])
def test_hosted_global_stylesheet_lifetime(page, imported):
    box = HostedBox(items=[HTML('child')])
    with config.set(hosted=True):
        serve_component(page, box)
    css = '#global-target { color: rgb(11, 22, 33) }'
    page.route('**/global.css', lambda route: route.fulfill(content_type='text/css', body=css))
    page.evaluate("""([imported, css]) => {
      const target = document.createElement('span')
      target.id = 'global-target'
      document.body.append(target)
      const {GlobalInlineStyleSheet, GlobalImportedStyleSheet} = Bokeh.require('models/dom/stylesheets')
      const sheet = imported ? new GlobalImportedStyleSheet({url: '/global.css'}) : new GlobalInlineStyleSheet({css})
      Bokeh.index.roots[0].model.data.items[0].stylesheets = [sheet]
    }""", [imported, css])
    target = page.locator('#global-target')
    expect(target).to_have_css('color', 'rgb(11, 22, 33)')
    page.evaluate("""() => {
      const root = Bokeh.index.roots[0].model
      root.stylesheets = root.data.items[0].stylesheets
    }""")
    box.items = []
    expect(page.get_by_text('child')).to_have_count(0)
    expect(target).to_have_css('color', 'rgb(11, 22, 33)')
    page.evaluate('Bokeh.index.roots[0].model.stylesheets = []')
    expect(target).not_to_have_css('color', 'rgb(11, 22, 33)')


def test_hosted_imported_stylesheet_urls(page):
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[HTML('<span>clip</span>')]))
    page.route('**/cdn-test/theme.css', lambda route: route.fulfill(content_type='text/css', body='''
        span { clip-path: url(#clip); background-image: url(images/icon.png);
               --icon: url(data:image/png;base64,abc); --bad: url(http://[); }
    '''))
    page.evaluate("""() => {
      window.__panel_live_notebook__ = false
      window.__panel_cdn_map__ = [['static/extensions/panel-test/', location.origin + '/cdn-test/']]
      const {ImportedStyleSheet} = Bokeh.require('models/dom/stylesheets')
      const url = '/panel-preview/static/extensions/panel-test/theme.css'
      Bokeh.index.roots[0].model.data.items[0].stylesheets = [new ImportedStyleSheet({url})]
    }""")
    span = page.get_by_text('clip')
    expect(span).to_have_css('clip-path', 'url("#clip")')
    assert '/cdn-test/images/icon.png' in span.evaluate('el => getComputedStyle(el).backgroundImage')
    expect(span).to_have_css('--icon', 'url(data:image/png;base64,abc)')


def test_hosted_failed_initializer_reaches_idle(page):
    class Broken(HostedBox):
        _esm = """
        export function initialize() { throw new Error('initializer failed') }
        export function render() { return <span>unexpected</span> }
        """

    with config.set(hosted=True):
        msgs, _ = serve_component(page, HostedBox(items=[Broken(), HTML('sibling')]), wait=False)
    expect(page.get_by_text('sibling')).to_be_visible()
    wait_until(lambda: any('initializer failed' in msg.text for msg in msgs), page)
    page.wait_for_function('Bokeh.index.roots[0].has_finished() && Bokeh.documents[0].is_idle', timeout=5000)
    expect(page.get_by_text('unexpected')).to_have_count(0)


def test_hosted_lazy_resources(page):
    class Lazy(JSComponent):
        _constants = {'hostable': True}
        _esm = """
        export function render({el}) { el.textContent = 'lib=' + window.hostLibrary }
        """

        def _get_model(self, *args, **kwargs):
            model = super()._get_model(*args, **kwargs)
            model.external_resources = {'v': 1, 'libs': [{'name': 'host-library', 'js': ['/host-library.js']}]}
            return model

    requests = []
    page.route('**/host-library.js', lambda route: requests.append(route))
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Lazy(), HTML('sibling')]), wait=False)
    expect(page.get_by_text('sibling')).to_be_visible()
    wait_until(lambda: bool(requests), page)
    expect(page.get_by_text('lib=undefined')).to_have_count(0)
    assert not page.evaluate('Bokeh.index.roots[0].has_finished()')
    requests[0].fulfill(content_type='text/javascript', body='window.hostLibrary = "ready"')
    expect(page.locator('[data-pn-host]').get_by_text('lib=ready')).to_be_visible()
    page.wait_for_function('Bokeh.documents[0].is_idle')


def test_hosted_script_sees_added_children_after_render(page):
    class Slot(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({model, host, el}) {
          el.append(...host.render_children('items'))
          model.on('after_render', () => {
            el.dataset.children = `${host.children_ready()}:${host.child_elements('items').length}`
          })
        }
        """

    first = HTML('first')
    slot = Slot(items=[first])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[slot]))
    content = page.locator('[data-children]')
    expect(content).to_have_attribute('data-children', 'true:1')
    slot.items = [first, HTML('second')]
    expect(content.get_by_text('second')).to_be_visible()
    expect(content).to_have_attribute('data-children', 'true:2')


def test_hosted_async_script_waits_for_island(page):
    class Slot(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export async function render({el, host}) {
          await new Promise(resolve => window.finishSlot = resolve)
          el.append(...host.render_children('items'))
        }
        """

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Slot(items=[Counter()])]), wait=False)
    page.wait_for_function('window.finishSlot != null')
    assert not page.evaluate('Bokeh.index.roots[0].has_finished()')
    assert not page.evaluate('Bokeh.documents[0].is_idle')
    page.evaluate('window.finishSlot()')
    page.wait_for_function('Bokeh.documents[0].is_idle')
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 1
    expect(page.get_by_role('button')).to_have_text('Counter: 0')


def test_hosted_script_error_leaves_siblings_mounted(page):
    class Broken(JSComponent):
        _constants = {'hostable': True}
        _esm = "export function render() { throw new Error('script failed') }"

    with config.set(hosted=True):
        msgs, _ = serve_component(page, HostedBox(items=[Broken(), HTML('sibling')]), wait=False)
    wait_until(lambda: any('script failed' in msg.text for msg in msgs), page)
    page.wait_for_function('Bokeh.documents[0].is_idle', timeout=5000)
    expect(page.get_by_text('sibling')).to_be_visible()


def test_hosted_island_style_updates(page):
    class Layout(HostedBox):
        _esm = """
        export function render({host}) {
          const [width, setWidth] = React.useState(3)
          const options = width ? {direction: 'row', style: {border: width + 'px solid red'}} : {}
          return <><button onClick={() => setWidth(width === 3 ? 9 : 0)}>Resize</button>
            {host.render_children('items', options)}</>
        }
        """

    with config.set(hosted=True):
        serve_component(page, Layout(items=[Counter(css_classes=['island'])]))
    island = page.locator('.island')
    button = page.get_by_role('button', name='Resize')
    expect(island).to_have_css('border-top-width', '3px')
    button.click()
    expect(island).to_have_css('border-top-width', '9px')
    button.click()
    expect(island).to_have_css('border-top-width', '0px')


def test_hosted_style_priority(page):
    pane = HTML('important', styles={'color': 'rgb(7, 8, 9) !important'})
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[pane]))
    box = page.locator('[data-pn-host]')
    expect(box).to_have_css('color', 'rgb(7, 8, 9)')
    assert box.evaluate("el => el.style.getPropertyPriority('color')") == 'important'
    pane.styles = {'color': 'red'}
    expect(box).to_have_css('color', 'rgb(255, 0, 0)')
    assert box.evaluate("el => el.style.getPropertyPriority('color')") == ''


def test_hosted_preserves_component_styles(page):
    class Styled(HostedBox):
        _esm = """
        export function render({host}) {
          React.useLayoutEffect(() => { host.host_el.style.position = 'sticky' }, [])
          return <span>styled</span>
        }
        """

    styled = Styled()
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[styled]))
    box = page.locator('[data-pn-host]')
    expect(box).to_have_css('position', 'sticky')
    styled.width = 123
    expect(box).to_have_css('width', '123px')
    expect(box).to_have_css('position', 'sticky')
    box.evaluate('el => Bokeh.index.roots[0].model.data.items[0].stylesheets = []')
    expect(page.locator('[data-pn-host][data-pn-css]')).to_have_count(0)


@pytest.mark.parametrize('nesting', [False, True])
def test_hosted_stylesheet_selects_its_own_class(page, nesting):
    class OwnClass(HostedBox):
        _stylesheets = ["""
        .own-class { display: grid; }
        .own-class > b, .other { color: rgb(1, 2, 3); }
        """]
        _esm = """
        export function render() {
          return <><b>bold</b><i className="other">other</i></>
        }
        """

    if nesting:
        page.add_init_script('delete window.CSSScopeRule')
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[OwnClass(), HTML('<b>plain</b>')]))
    expect(page.locator('.own-class')).to_have_css('display', 'grid')
    expect(page.get_by_text('bold')).to_have_css('color', 'rgb(1, 2, 3)')
    expect(page.get_by_text('other', exact=True)).to_have_css('color', 'rgb(1, 2, 3)')
    expect(page.get_by_text('plain')).not_to_have_css('color', 'rgb(1, 2, 3)')


def test_hosted_host_selector_skips_the_components_own_class(page):
    class OwnClass(HostedBox):
        _stylesheets = [':host(.own-class) { outline: 4px solid red } :host(.mine) { opacity: 0.5 }']

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[
            OwnClass(css_classes=['mine']), OwnClass(css_classes=['own-class']),
        ]))
    boxes = page.locator('.own-class')
    expect(boxes.nth(0)).to_have_css('opacity', '0.5')
    expect(boxes.nth(0)).to_have_css('outline-style', 'none')
    expect(boxes.nth(1)).to_have_css('outline-width', '4px')


def test_hosted_children_only_change_when_the_model_does(page):
    class Effects(HostedBox):
        value = param.Integer()
        _esm = """
        export function render({model}) {
          const [value] = model.useState('value')
          const items = model.render_children('items', {direction: 'row'})
          const runs = React.useRef(0)
          React.useLayoutEffect(() => { model.set({runs: ++runs.current}) }, [items])
          return <><i>{value}</i>{items}</>
        }
        """
        runs = param.Integer()

    effects = Effects(items=[HTML('first')])
    with config.set(hosted=True):
        serve_component(page, effects)
    wait_until(lambda: effects.runs == 1, page)
    effects.value = 2
    expect(page.locator('i')).to_have_text('2')
    effects.items = [*effects.items, HTML('second')]
    expect(page.get_by_text('second')).to_be_visible()
    wait_until(lambda: effects.runs == 2, page)


def test_hosted_component_sizes_itself_after_layout(page):
    class SelfSized(HostedBox):
        _esm = """
        export function render({model, host}) {
          React.useLayoutEffect(() => {
            const apply = () => { host.host_el.style.height = '222px' }
            apply()
            return model.on('layout', apply)
          }, [])
          return <span>sized</span>
        }
        """

    sized = SelfSized(height=100)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[sized]))
    box = page.locator('[data-pn-host]')
    expect(box).to_have_css('height', '222px')
    sized.param.update(width=150, height=50)
    expect(box).to_have_css('width', '150px')
    expect(box).to_have_css('height', '222px')


def test_hosted_unscoped_styles_stay_local(page):
    imported = '@import url("data:text/css,b%7Boutline%3A6px%20solid%20red%7D");'
    embedded = HTML('<style>b { border: 8px solid red }</style><b>embedded</b>')
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[
            embedded, HTML('<b>importing</b>', stylesheets=[imported]), HTML('<b>neighbour</b>'),
        ]))
    expect(page.get_by_text('embedded')).to_have_css('border-top-width', '8px')
    expect(page.get_by_text('importing')).to_have_css('outline-width', '6px')
    neighbour = page.get_by_text('neighbour')
    expect(neighbour).to_have_css('border-top-width', '0px')
    expect(neighbour).to_have_css('outline-style', 'none')
    embedded.object = '<b>plain</b>'
    expect(page.get_by_text('plain')).to_have_css('border-top-width', '0px')


def _bundled(cls, css):
    class Bundled(cls):
        def _get_properties(self, doc):
            return super()._get_properties(doc) | {'css_bundle': css}
    return Bundled


def test_hosted_root_bundle_stays_out_of_children(page):
    Root = _bundled(HostedBox, 'b { border: 5px solid red } :host { outline: 3px solid red }')

    class Inner(HostedBox):
        _esm = "export function render() { return <b>inner</b> }"

    Root._esm = """
    export function render({model}) { return <><b>own</b>{model.render_children('items')}</> }
    """
    with config.set(hosted=True):
        serve_component(page, Root(items=[Inner(), HTML('<b>pane</b>')]))
    expect(page.get_by_text('own')).to_have_css('border-top-width', '5px')
    expect(page.get_by_text('inner')).to_have_css('border-top-width', '0px')
    expect(page.get_by_text('pane')).to_have_css('border-top-width', '0px')
    assert page.evaluate("getComputedStyle(Bokeh.index.roots[0].el).outlineWidth") == '3px'


@pytest.mark.parametrize('nesting', [False, True])
def test_hosted_stylesheet_syntax(page, nesting):
    styles = """
    /* @import "missing.css"; .mine { } */
    .mine::before { content: ":host(.a) .mine { }"; }
    [data-name=".mine"] { border-top: 4px solid red }
    :host([data-pn-host]:not([title="a.b"])) { outline: 2px solid red }
    :host-context(.dark) b { opacity: 0.5 }
    @media (min-width: 1px) {
      @keyframes hosted-fade { from { top: 1px } to { top: 7px } }
      b { position: relative; animation: hosted-fade 1ms forwards }
    }
    """

    class Mine(HostedBox):
        _esm = """
        export function render() { return <><b>bold</b><i data-name=".mine">named</i></> }
        """
        _stylesheets = [styles]

    if nesting:
        page.add_init_script('delete window.CSSScopeRule')
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Row(Mine(), css_classes=['dark']), Mine()]))
    boxes = page.locator('.mine')
    expect(boxes.first).to_have_css('outline-width', '2px')
    assert boxes.first.evaluate("el => getComputedStyle(el, '::before').content") == '":host(.a) .mine { }"'
    expect(page.locator('i').first).to_have_css('border-top-width', '4px')
    expect(page.locator('b').first).to_have_css('top', '7px')
    expect(page.locator('b').first).to_have_css('opacity', '0.5')
    expect(page.locator('b').last).to_have_css('opacity', '1')


def test_hosted_imports_are_scoped(page):
    nested = '@import "nested.css"; b { outline: 6px solid red }'
    page.route('**/theme/main.css', lambda route: route.fulfill(body=nested, content_type='text/css'))
    page.route('**/theme/nested.css', lambda route: route.fulfill(body='b { border: 8px solid red }', content_type='text/css'))
    root = HostedBox(items=[
        HTML('<b>importing</b>', stylesheets=['/theme/main.css']), HTML('<b>neighbour</b>'),
    ], stylesheets=['@import url("/theme/main.css") screen;'])
    with config.set(hosted=True):
        serve_component(page, root)
    expect(page.get_by_text('importing')).to_have_css('outline-width', '6px')
    expect(page.get_by_text('importing')).to_have_css('border-top-width', '8px')
    expect(page.get_by_text('neighbour')).to_have_css('outline-style', 'none')
    expect(page.get_by_text('neighbour')).to_have_css('border-top-width', '0px')


def test_hosted_stylesheets_keep_their_order(page):
    red, blue = 'b { color: rgb(255, 0, 0) }', 'b { color: rgb(0, 0, 255) }'
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[
            HTML('<b>one</b>', stylesheets=[blue]), HTML('<b>two</b>', stylesheets=[red, blue]),
        ]))
    expect(page.get_by_text('one')).to_have_css('color', 'rgb(0, 0, 255)')
    expect(page.get_by_text('two')).to_have_css('color', 'rgb(0, 0, 255)')


def test_hosted_stylesheet_model_updates(page):
    def fulfill(route):
        width = route.request.url[-5]
        route.fulfill(body=f'b {{ border: {width}px solid red }}', content_type='text/css')

    page.route('**/theme/*.css', fulfill)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[HTML('<b>styled</b>', stylesheets=['/theme/2.css'])]))
    expect(page.get_by_text('styled')).to_have_css('border-top-width', '2px')
    page.evaluate("""() => {
      const {stylesheets} = Bokeh.index.roots[0].model.data.items[0]
      stylesheets.find(sheet => sheet.url?.endsWith('2.css')).url = '/theme/9.css'
    }""")
    expect(page.get_by_text('styled')).to_have_css('border-top-width', '9px')


def test_hosted_subscriptions_end_with_the_component(page):
    class Subscriber(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({host}) {
          const count = name => () => { window[name] = (window[name] ?? 0) + 1 }
          host.on('connection_lost', count('lost'))
          host.parent.on_children_change(count('siblings'))
          host.on_children_change(count('own'))
          const el = document.createElement('p')
          el.append('subscribed', ...host.render_children('items'))
          return el
        }
        """

    subscriber = Subscriber(items=[HTML('first')])
    box = HostedBox(items=[subscriber])
    with config.set(hosted=True):
        serve_component(page, box)
    expect(page.locator('p')).to_contain_text('first')
    subscriber.items = [*subscriber.items, HTML('second')]
    expect(page.locator('p')).to_contain_text('second')
    subscriber.items = [*subscriber.items, HTML('third')]
    expect(page.locator('p')).to_contain_text('third')
    page.evaluate('() => { window.own = window.siblings = 0 }')
    box.items = [subscriber, HTML('sibling')]
    wait_until(lambda: page.evaluate('window.siblings') == 1, page)
    assert page.evaluate('window.own') == 0
    box.items = []
    expect(page.locator('p')).to_have_count(0)
    _lose_connection(page)
    page.wait_for_timeout(200)
    assert page.evaluate('window.lost ?? 0') == 0
    assert page.evaluate('window.siblings') == 1


def test_hosted_root_rendered_before_it_is_on_the_page(page):
    class Detached(JSComponent):
        child = Child()
        _esm = """
        export function render({model, host}) {
          const el = document.createElement('div')
          el.append(model.get_child('child'))
          setTimeout(() => host.content_el.append(el), 300)
        }
        """

    with config.set(hosted=True):
        serve_component(page, Detached(child=HostedBox(items=[Counter(), HTML('hosted')])), wait=False)
    expect(page.get_by_text('hosted')).to_be_visible()
    expect(page.get_by_role('button')).to_have_text('Counter: 0')


def test_hosted_island_keeps_injected_styles_when_moved(page):
    class Injected(ReactComponent):
        _esm = """
        export function render({model, view}) {
          const ref = React.useRef(null)
          React.useEffect(() => {
            const inject = () => {
              if (ref.current.sheet.cssRules.length === 0) ref.current.sheet.insertRule('b { border: 5px solid red }')
            }
            inject()
            view.on_force_update(inject)
          }, [])
          return <><style ref={ref}/><b>injected</b></>
        }
        """

    injected, other = Injected(), HTML('other')
    box = HostedBox(items=[injected, other])
    with config.set(hosted=True):
        serve_component(page, box)
    expect(page.get_by_text('injected')).to_have_css('border-top-width', '5px')
    box.items = [other, HTML('new'), injected]
    expect(page.get_by_text('new')).to_be_visible()
    expect(page.get_by_text('injected')).to_have_css('border-top-width', '5px')


def test_hosted_mount_ignores_children_it_does_not_render(page):
    class Collapsed(HostedBox):
        header = Child()
        _esm = """
        export function render({model, host}) {
          model.useMount(() => { host.host_el.dataset.mounted = host.child_elements().length })
          return <>{model.render_children('header')}{model.render_children('items')[1]}</>
        }
        """

    collapsed = Collapsed(header=HTML('header'), items=[HTML('hidden'), Counter()])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[collapsed]))
    expect(page.locator('.collapsed')).to_have_attribute('data-mounted', '2')
    expect(page.get_by_text('hidden')).to_have_count(0)


def test_hosted_stylesheet_escapes_and_layers(page):
    styles = r"""@layer low, high;
    @layer high { b { color: rgb(0, 0, 255) } } @layer low { b { color: rgb(255, 0, 0) } }
    .after\:content-\[\"\*\"\]::after{--content:"*";content:var(--content)}.font-\[\'A\'\]{font-family:'A'}
    :host{outline:2px solid red}@media all{@keyframes escaped{to{top:7px}}}i::after{content:"i"}
    b{position:relative;animation:escaped 1ms forwards}
    .a\{b\;c{opacity:0.5}b{border-top:4px solid red}"""
    styles = styles.replace('\n', ' ')
    html = """<b class="after:content-[&quot;*&quot;]">styled</b><i class="a{b;c">escaped</i>"""
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[HTML(html, stylesheets=[styles]), HTML('<b>neighbour</b>')]))
    styled = page.get_by_text('styled')
    expect(styled).to_have_css('color', 'rgb(0, 0, 255)')
    expect(styled).to_have_css('border-top-width', '4px')
    expect(styled).to_have_css('top', '7px')
    expect(page.locator('[data-pn-host]', has=styled).last).to_have_css('outline-width', '2px')
    assert styled.evaluate("el => getComputedStyle(el, '::after').content") == '"*"'
    expect(page.get_by_text('escaped')).to_have_css('opacity', '0.5')
    expect(page.get_by_text('neighbour')).to_have_css('border-top-width', '0px')


def test_hosted_import_conditions(page):
    sheets = {
        'main': """
          @import /* first */ "base.css" /* lowest */ layer(base);
          @import url("grid.css") supports(display: grid) screen;
          @import "unknown.css" supports(display: unknown);
          @import "blocked.css" screen;
          b { border-top-width: 2px }
          b::before { content: "url(x.png)" }
        """,
        'base': 'b { border: 8px solid red; outline: 3px solid red }',
        'grid': """b { position: relative; top: 5px;
          background-image: url('data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>') }""",
        'unknown': 'b { position: absolute }',
        'blocked': '@import "first.css"; @import "second.css";',
        'first': 'b { opacity: 0.1; z-index: 3 }',
        'second': 'b { opacity: 0.5 }',
    }

    def fulfill(route):
        name = route.request.url.rsplit('/', 1)[1][:-4]
        # Like a server that does not allow its sheets to be read
        if name in ('first', 'second') and route.request.resource_type != 'stylesheet':
            route.abort()
        else:
            route.fulfill(body=sheets[name], content_type='text/css')

    page.route('**/theme/*.css', fulfill)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[
            HTML('<b>styled</b>', stylesheets=['/theme/main.css']), HTML('<b>neighbour</b>'),
        ]))
    styled, neighbour = page.get_by_text('styled'), page.get_by_text('neighbour')
    expect(styled).to_have_css('top', '5px')
    expect(styled).to_have_css('position', 'relative')
    expect(styled).to_have_css('background-image', re.compile('^url'))
    expect(styled).to_have_css('border-top-width', '2px')
    expect(styled).to_have_css('outline-width', '3px')
    expect(styled).to_have_css('opacity', '0.5')
    expect(styled).to_have_css('z-index', '3')
    assert styled.evaluate("el => getComputedStyle(el, '::before').content") == '"url(x.png)"'
    expect(neighbour).to_have_css('outline-style', 'none')
    expect(neighbour).to_have_css('position', 'static')


def test_hosted_child_keeps_subscriptions_when_its_parent_renders_again(page):
    class Parent(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({host}) {
          const el = document.createElement('section')
          el.append(...host.render_children('items'))
          return el
        }
        """

    class Watcher(JSComponent):
        _constants = {'hostable': True}
        _esm = """
        export function render({host}) {
          const el = document.createElement('p')
          const {parent, root} = host
          el.textContent = [
            parent.has_child(host), parent.parent.has_child(parent), root.has_child(parent.parent), root.has_child(host),
          ].join()
          const count = name => () => { el.dataset[name] = Number(el.dataset[name] ?? 0) + 1 }
          parent.on_children_change(count('siblings'))
          root.on('connection_lost', count('lost'))
          return el
        }
        """

    parent = Parent(items=[Watcher()])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[HostedBox(items=[parent])]))
    watcher = page.locator('p')
    expect(watcher).to_have_text('true,true,true,false')
    parent.items = [*parent.items, HTML('sibling')]
    expect(page.get_by_text('sibling')).to_be_visible()
    expect(watcher).to_have_attribute('data-siblings', '1')
    _lose_connection(page)
    expect(watcher).to_have_attribute('data-lost', '1')


@pytest.mark.parametrize('owner', ['layout', 'state'])
def test_hosted_island_keeps_injected_styles_wherever_it_is_moved(page, owner):
    class Injected(ReactComponent):
        _esm = """
        export function render({view}) {
          const ref = React.useRef(null)
          React.useEffect(() => {
            const inject = () => {
              if (ref.current.sheet.cssRules.length === 0) ref.current.sheet.insertRule('b { border: 5px solid red }')
            }
            inject()
            view.on_force_update(inject)
          }, [])
          return <><style ref={ref}/><b>injected</b></>
        }
        """

    class Reversible(HostedBox):
        _esm = """
        export function render({model}) {
          const [reversed, setReversed] = React.useState(false)
          const items = model.render_children('items')
          return <><button onClick={() => setReversed(true)}>reverse</button>{reversed ? [...items].reverse() : items}</>
        }
        """

    items = [Injected(), HTML('other')]
    box = Row(*items) if owner == 'layout' else Reversible(items=items)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[box]))
    injected = page.get_by_text('injected')
    expect(injected).to_have_css('border-top-width', '5px')
    if owner == 'layout':
        box.objects = items[::-1]
    else:
        page.get_by_role('button').click()
    wait_until(lambda: injected.bounding_box()['x'] + injected.bounding_box()['y'] > 0 and page.evaluate("""() => {
      const text = [...Bokeh.index.roots[0].shadow_el.querySelectorAll('[data-pn-host], .child-wrapper')]
      const island = text.findIndex(el => el.classList.contains('child-wrapper'))
      return island > text.findIndex(el => el.textContent === 'other')
    }"""), page)
    expect(injected).to_have_css('border-top-width', '5px')


def test_hosted_root_has_its_islands_as_children(page):
    class Island(JSComponent):
        _esm = """
        export function render({host}) {
          const el = document.createElement('p')
          el.textContent = [host.parent.has_child(host), host.root.has_child(host)].join()
          return el
        }
        """

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Island()]))
    expect(page.locator('p')).to_have_text('true,true')


@pytest.mark.parametrize('omit', ['property', 'item'])
def test_hosted_script_is_ready_without_children_it_omits(page, omit):
    class First(JSComponent):
        items = Children()
        selected = Child()
        partly = param.Boolean()
        _constants = {'hostable': True}
        _esm = """
        export function render({model, host}) {
          const el = document.createElement('div')
          el.append(host.render_children('selected'))
          if (model.get('partly')) el.append(host.render_children('items')[0])
          model.on('mounted', () => { host.host_el.dataset.ready = host.children_ready() })
          return el
        }
        """

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[First(selected=HTML('shown'), items=[HTML('first'), Counter()], partly=omit == 'item')]))
    expect(page.get_by_text('shown')).to_be_visible()
    expect(page.locator('.first')).to_have_attribute('data-ready', 'true')


def test_hosted_script_waits_for_children_it_places_elsewhere(page):
    class Popup(JSComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({model, host}) {
          host.page_el.append(...host.render_children('items'))
          model.on('mounted', () => {
            window.states = [[host.children_ready(), host.child_elements().length]]
            host.on_children_change(() => window.states.push([host.children_ready(), host.child_elements().length]))
          })
        }
        """

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Popup(items=[Counter()])]))
    expect(page.get_by_role('button')).to_have_text('Counter: 0')
    wait_until(lambda: page.evaluate('window.states') == [[False, 0], [True, 1]], page)


class Label(JSComponent):
    text = param.String()
    _constants = {'hostable': True}
    _esm = """
    export function render({model}) {
      const el = document.createElement('b')
      el.textContent = model.get('text')
      return el
    }
    """


class Elsewhere(JSComponent):
    """Places its last child, or all of them, outside its own element."""
    items = Children()
    _constants = {'hostable': True, 'target': 'page', 'last': False}
    _esm = """
    export function render({model, host}) {
      const {target, last} = model.constants
      const children = host.render_children('items')
      const place = () => {
        let parent = target === 'page' ? host.page_el : document.body
        if (target === 'shadow') {
          const el = document.createElement('div')
          host.content_el.append(el)
          parent = el.attachShadow({mode: 'open'})
        }
        parent.append(...(last ? children.slice(-1) : children))
      }
      window.place = place
      window.states = [host.children_ready()]
      host.on_children_change(() => window.states.push(host.children_ready()))
      if (!model.constants.later) place()
      model.on('mounted', () => window.states.push(host.children_ready()))
    }
    """


@pytest.mark.parametrize('nested', [False, True])
@pytest.mark.parametrize('where', ['page', 'body', 'shadow'])
def test_hosted_script_places_children_elsewhere_later(page, where, nested):
    class Later(Elsewhere):
        _constants = {'hostable': True, 'target': where, 'later': True}

    root = HostedBox(items=[Later(items=[Counter()])])
    with config.set(hosted=True):
        serve_component(page, Box(items=[root]) if nested else root)
    wait_until(lambda: page.evaluate('window.place != null'), page)
    page.evaluate('window.place()')
    expect(page.get_by_role('button')).to_have_text('Counter: 0')
    wait_until(lambda: page.evaluate('window.states.at(-1)'), page)


def test_hosted_script_waits_for_children_in_a_detached_shadow_root(page):
    class Detached(JSComponent):
        items = Children()
        _esm = """
        export function render({model, view}) {
          const el = document.createElement('div')
          el.append(...model.get_child('items'))
          window.attach = () => view.container.append(el)
        }
        """

    class Nested(Elsewhere):
        _constants = {'hostable': True, 'target': 'shadow'}

    with config.set(hosted=True):
        serve_component(page, Detached(items=[HostedBox(items=[Nested(items=[Counter()])])]))
    wait_until(lambda: page.evaluate('(window.states ?? []).length > 1'), page)
    assert page.evaluate('window.states[1]') is False
    page.evaluate('window.attach()')
    expect(page.get_by_role('button')).to_have_text('Counter: 0')
    wait_until(lambda: page.evaluate('window.states.at(-1)'), page)


@pytest.mark.parametrize('remove', ['child', 'component'])
def test_hosted_script_removes_children_it_placed_elsewhere(page, remove):
    class Body(Elsewhere):
        _constants = {'hostable': True, 'target': 'body'}

    script = Body(items=[Label(text='a'), Label(text='b')])
    root = HostedBox(items=[script])
    with config.set(hosted=True):
        serve_component(page, root)
    labels = page.locator('b')
    expect(labels).to_have_text(['a', 'b'])
    wrappers = page.locator('body > div[style="display: contents;"]')
    count = wrappers.count()
    if remove == 'child':
        script.items = script.items[:1]
        expect(labels).to_have_text(['a'])
        expect(wrappers).to_have_count(count - 1)
    else:
        root.items = []
        expect(labels).to_have_count(0)
        expect(wrappers).to_have_count(count - 2)


def test_hosted_script_drops_a_child_it_no_longer_places_elsewhere(page):
    class Last(Elsewhere):
        _constants = {'hostable': True, 'target': 'page', 'last': True}

    first = Label(text='a')
    script = Last(items=[first])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[script]))
    expect(page.locator('b')).to_have_text(['a'])
    script.items = [first, Label(text='b')]
    expect(page.locator('b')).to_have_text(['b'])


def test_hosted_children_are_not_ready_before_they_render(page):
    class Eager(HostedBox):
        _esm = """
        export function render({model, host}) {
          window.ready = [...window.ready ?? [], [host.children_ready(), host.child_elements().length]]
          return <>{model.render_children('items')}</>
        }
        """

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Eager(items=[HTML('child')])]))
    expect(page.get_by_text('child')).to_be_visible()
    assert page.evaluate('window.ready[0]') == [False, 0]


def test_hosted_script_updates_child_options(page):
    class Manual(JSComponent):
        items = Children()
        wide = param.Boolean()
        _constants = {'hostable': True}
        _render_policy = 'manual'
        _esm = """
        export function render({model, host}) {
          const render = () => host.render_children('items', {style: {width: model.get('wide') ? '300px' : '100px'}})
          const el = document.createElement('div')
          el.append(...render())
          model.on('change:wide', render)
          return el
        }
        """

    manual = Manual(items=[HTML('sized')])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[manual]))
    child = page.locator('.manual [data-pn-host]')
    expect(child).to_have_css('width', '100px')
    manual.wide = True
    expect(child).to_have_css('width', '300px')


def test_hosted_markup_decorations(page):
    code = Markdown('''```python
x = 1
```''')
    link = HTML('<a href="#destination">Jump</a>')
    destination = HTML('<span id="destination">Target</span>')
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[code, link, destination]))
    expect(page.locator('.codehilite .copybtn')).to_have_css('position', 'sticky')
    target = page.locator('#destination')
    target.evaluate("el => el.scrollIntoView = () => el.dataset.scrolled = 'yes'")
    page.get_by_role('link', name='Jump').click()
    expect(target).to_have_attribute('data-scrolled', 'yes')


def test_hosted_stream_keeps_completed_blocks(page):
    script = '<script>window.runs = (window.runs || 0) + 1</script>'
    pane = HTML(script + '<p>First</p>', enable_streaming=True)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[pane]))
    expect(page.locator('p')).to_have_text('First')
    pane.object += '<p>Second</p>'
    expect(page.locator('p')).to_have_text(['First', 'Second'])
    page.locator('p').first.evaluate("el => el.dataset.marker = 'kept'")
    pane.object += '<p>Third</p>'
    expect(page.locator('p')).to_have_text(['First', 'Second', 'Third'])
    expect(page.locator('p').first).to_have_attribute('data-marker', 'kept')
    assert page.evaluate('window.runs') == 1


def test_hosted_bundle_needing_emotion_gets_own_cache(page):
    class Bundled(HostedBox):
        _esm = """
        import * as React from 'react'
        import {createRoot} from 'react-dom/client'
        import {flushSync, createPortal} from 'react-dom'
        const createCache = () => ({})
        const CacheProvider = ({children}) => children
        const Bundled = {render: ({host}) => React.createElement('span', null,
          host.emotion_cache ? 'cache available' : 'missing cache')}
        export default {React, createRoot, flushSync, createPortal, createCache, CacheProvider, Bundled}
        """

        def _get_properties(self, doc):
            props = super()._get_properties(doc)
            props['bundle'] = 'emotion-test'
            return props

    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[Bundled()]))
    expect(page.locator('span')).to_have_text('cache available')
    assert page.evaluate('Bokeh.index.roots[0].child_views.length') == 1


def test_hosted_shared_resize_observer(page):
    page.add_init_script("""
      window.hostObservers = new Set()
      const observe = ResizeObserver.prototype.observe
      ResizeObserver.prototype.observe = function(el, options) {
        if (el.hasAttribute('data-pn-host')) window.hostObservers.add(this)
        observe.call(this, el, options)
      }
    """)

    class Meter(HostedBox):
        _esm = """
        export function render({model, host}) {
          React.useLayoutEffect(() => model.on('resize', () => {
            host.host_el.dataset.measured = host.host_el.offsetWidth
          }), [])
          return <span>meter</span>
        }
        """

    first, second = Meter(width=100), Meter(width=150)
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[first, second]))
    boxes = page.locator('[data-pn-host]')
    expect(boxes.first).to_have_attribute('data-measured', '100')
    expect(boxes.last).to_have_attribute('data-measured', '150')
    first.width = 120
    expect(boxes.first).to_have_attribute('data-measured', '120')
    expect(boxes.last).to_have_attribute('data-measured', '150')
    assert page.evaluate('window.hostObservers.size') == 1


def test_hosted_style_boundaries(page):
    island = Counter(css_classes=['island'])
    layout = HostedBox(items=[HTML('<span>inside</span>', css_classes=['inner']), island],
                       css_classes=['outer'], stylesheets=['.inner, .island, span { border: 7px solid red }'])
    with config.set(hosted=True):
        serve_component(page, HostedBox(items=[layout], stylesheets=[
            ':host { padding-top: 3px } section { border: 5px solid red } span { border: 9px solid red }'
        ]))
    expect(page.locator('section').first).to_have_css('border-top-width', '5px')
    expect(page.locator('section').last).to_have_css('border-top-width', '0px')
    expect(page.locator('.inner')).to_have_css('border-top-width', '0px')
    expect(page.locator('.island')).to_have_css('border-top-width', '0px')
    expect(page.get_by_text('inside')).to_have_css('border-top-width', '0px')
    expect(page.locator('section').first).to_have_css('display', 'flex')
    assert page.evaluate('getComputedStyle(Bokeh.index.roots[0].el).paddingTop') == '3px'


@pytest.mark.parametrize('embed', [False, True])
def test_hosted_saved_root(page, tmp_path, embed):
    class Layout(ReactComponent):
        items = Children()
        _constants = {'hostable': True}
        _esm = """
        export function render({model}) {
          return <section>{model.get_child('items')}</section>
        }
        """

    path = tmp_path / 'hosted.html'
    with config.set(hosted=True, inline=True):
        Layout(items=[Markdown('**Saved**')]).save(path, resources='inline', embed=embed)
    page.goto(path.as_uri())
    expect(page.locator('section [data-pn-host] strong')).to_have_text('Saved')
    assert page.evaluate('Bokeh.index.roots[0].model.class_name') == 'Layout'


def test_model_messages_and_unsubscribe(page, serve_host):
    counter = Counter()
    clicks = []
    counter.on_event('click', clicks.append)
    serve_host(counter)
    button = page.get_by_role('button', name='Counter: 0')
    button.click()
    wait_until(lambda: counter.value == 2 and len(clicks) == 1, page)
    assert 'boundingClientRect' in clicks[0].data['target']
    assert clicks[0].data['button'] == 0
    counter._send_msg('stop')
    wait_until(lambda: getattr(counter, 'received', None) == 'stop', page)
    counter._send_msg('next')
    wait_until(lambda: counter.received == 'next', page)
    counter.value = 6
    expect(page.get_by_role('button', name='Counter: 6')).to_have_attribute('data-changed', '2')


def test_children_and_layout(page, serve_host):
    first = Counter(value=1, width=100, margin=12, css_classes=['fixed-item'])
    second = Counter(value=2, sizing_mode='stretch_width')
    box = Box(items=[first, second], width=400, css_classes=['box-host'])
    serve_host(box)
    section = page.locator('section[data-kinds]')
    expect(section).to_have_attribute('data-kinds', 'Counter,Counter')
    expect(section).to_have_attribute('data-first', '1')
    expect(section).to_have_attribute('data-width', '100')
    buttons = section.get_by_role('button')
    expect(buttons).to_have_text(['Counter: 1', 'Counter: 2'])
    removed = buttons.first.get_attribute('id')
    box.items = [second, first]
    expect(buttons).to_have_text(['Counter: 2', 'Counter: 1'])
    expect(page.locator('.box-host')).to_have_attribute('data-ready', 'true')
    expect(page.locator('.fixed-item')).to_have_css('flex', '0 0 100px')
    expect(page.locator('.fixed-item')).to_have_css('margin', '0px')
    box.items = [second]
    expect(buttons).to_have_text(['Counter: 2'])
    expect(page.locator('body')).to_have_attribute('data-removed', removed)


@pytest.mark.parametrize('hosted', [False, True])
def test_repeated_child_ready(page, serve_host, hosted):
    class Slot(JSComponent):
        items = Children()
        _esm = """
        export function render({host}) {
          const [first, second] = host.children('items')
          host.content_el.append(...host.render_children('items'))
          host.host_el.dataset.repeated = first.id === second.id
          host.host_el.dataset.ready = host.children_ready()
        }
        """

    child = Counter()
    component = Slot(items=[child, child])
    if hosted:
        component._constants = child._constants = {'hostable': True}
        with config.set(hosted=True):
            serve_component(page, HostedBox(items=[component]))
    else:
        serve_host(component)
    slot = page.locator('[data-repeated=true]')
    expect(slot).to_have_attribute('data-ready', 'true')
    expect(slot.get_by_role('button', name='Counter: 0').first).to_be_visible()


def test_host_tree_and_local_state(page, serve_host):
    class Probe(ReactComponent):
        value = param.Integer()
        _esm = """
        export function render({model, host}) {
          const [value] = model.useState('value')
          React.useEffect(() => {
            const parent = host.parent
            const box = host.host_el
            box.dataset.host = [host.model === model, parent.has_child(host),
              parent.child_elements('items').includes(box), host.root === parent.root,
              host.page_el === parent.page_el, !host.is_root, !host.dev, host.layout.height === 40,
              host.content_el.getRootNode() === host.style_root,
              host.content_el.querySelectorAll('button').length === 1].every(Boolean)
            box.style.setProperty('--probe-local', 'yes')
          }, [])
          return <button onClick={() => model.set({value: value + 1}, {sync: false})}>{value}</button>
        }
        """

    probe = Probe(height=40)
    serve_host(Box(items=[probe, Counter(css_classes=['sibling'])]))
    host = page.locator('[data-host]')
    expect(host).to_have_attribute('data-host', 'true')
    expect(host).to_have_css('--probe-local', 'yes')
    expect(page.locator('.sibling')).to_have_css('--probe-local', '')
    button = host.get_by_role('button')
    button.click()
    expect(button).to_have_text('1')
    assert probe.value == 0


def test_js_host_with_native_parent(page, serve_host):
    class Slot(JSComponent):
        items = Children()
        _esm = """
        export function render({host}) {
          const {content_el, parent} = host
          if (parent.children_ready() && parent.render_children('missing') === undefined) {
            content_el.dataset.parent = parent.model.kind
          }
          content_el.append(...host.render_children('items'))
        }
        """

    serve_host(Column(Slot(items=[Counter()])))
    expect(page.locator('[data-parent$="Column"]').get_by_role('button')).to_have_text('Counter: 0')


def test_page_element_without_page(page, serve_host):
    class Overlay(JSComponent):
        _esm = """
        export function render({host}) {
          const status = document.createElement('span')
          status.textContent = 'Saving'
          host.page_el.append(status)
        }
        """

    serve_host(Column(Overlay()))
    expect(page.get_by_text('Saving')).to_be_visible()


def test_anywidget_save_changes(page, serve_host):
    class Probe(AnyWidgetComponent):
        value = param.Integer()
        _esm = """
        export default {render({model, host}) {
          const button = document.createElement('button')
          host.content_el.append(button)
          if (host.model === model && model.tags[0] === 'prompt') button.textContent = model.kind
          const stop = model.on(['change', 'change:value'], () => button.dataset.changed = 'yes')
          button.onclick = () => {
            model.set('value', model.get('value') + 1)
            model.save_changes()
            stop()
          }
          return button
        }}
        """

    probe = Probe(tags=['prompt'])
    layout = Column(probe)
    errors = []
    page.on('pageerror', lambda error: errors.append(error))
    serve_host(layout)
    page.get_by_role('button', name='Probe').click(timeout=10000)
    wait_until(lambda: probe.value == 1, page)
    expect(page.get_by_role('button')).to_have_attribute('data-changed', 'yes')
    layout.clear()
    expect(page.get_by_role('button')).to_have_count(0)
    assert not errors


def test_anywidget_cleanup(page, serve_host):
    class Probe(AnyWidgetComponent):
        _esm = """
        export default {render({model, host, el}) {
          el.textContent = 'mounted'
          return props => {
            if (props.host === host && props.model === model && props.el === el) {
              document.body.dataset.cleanup = 'done'
            }
          }
        }}
        """

    layout = Column(Probe())
    serve_host(layout)
    expect(page.get_by_text('mounted')).to_be_visible()
    layout.clear()
    expect(page.locator('body')).to_have_attribute('data-cleanup', 'done')


def test_model_and_child_properties(page, serve_host):
    class Probe(JSComponent):
        items = Children()
        value = param.Integer()
        _esm = """
        export function render({model, host}) {
          const [child] = host.children('items')
          const stable = ['get', 'set', 'children', 'render_children'].every(k => model[k] === model[k])
          const button = document.createElement('button')
          button.textContent = [model.tags[0], model.get('tags')[0], model.get('visible'),
            child.get('width'), child.get('text'), stable].join(':')
          button.onclick = () => {
            model.set({width: 250, value: 3})
            button.textContent = model.get('width')
          }
          host.content_el.append(button, ...host.render_children('items'))
        }
        """

    probe = Probe(tags=['prompt'], items=[HTML('native', width=100)])
    serve_host(probe)
    button = page.get_by_role('button')
    expect(button).to_have_text('prompt:prompt:true:100:native:true')
    button.click()
    expect(button).to_have_text('250')
    wait_until(lambda: probe.value == 3, page)


def test_data_parameters_keep_their_names(page, serve_host):
    class Probe(JSComponent):
        children = param.String('kids')
        constants = param.String('constant')
        get = param.String('read')
        kind = param.String('type')
        render_children = param.String('render')
        set = param.String('write')
        _esm = """
        export function render({model, host}) {
          host.content_el.textContent = [model.children, model.constants, model.get,
            model.kind, model.render_children, model.set].join(':')
        }
        """

    serve_host(Probe())
    expect(page.get_by_text('kids:constant:read:type:render:write')).to_be_visible()


def test_react_tags_state(page, serve_host):
    class Probe(ReactComponent):
        _esm = """
        export function render({model}) {
          const [tags, setTags] = model.useState('tags')
          const update = () => tags[0] === 'initial' ? setTags(['hook']) : model.set({tags: ['model']})
          return <button onClick={update}>{tags[0]}:{model.get('tags')[0]}</button>
        }
        """

    serve_host(Probe(tags=['initial']))
    button = page.get_by_role('button')
    expect(button).to_have_text('initial:initial')
    button.click()
    expect(button).to_have_text('hook:hook')
    button.click()
    expect(button).to_have_text('model:model')


def test_dotted_state(page, serve_host):
    class State(param.Parameterized):
        count = param.Integer(default=3)

    class Probe(ReactComponent):
        state = param.ClassSelector(class_=State)
        _esm = """
        export function render({model}) {
          const [count, setCount] = model.useState('state.count')
          let error
          try { model.useState('state.missing') } catch (e) { error = e.name }
          const update = () => count === 3 ? setCount(v => v + 1) : model.set({'state.count': 5})
          return <button onClick={update}>
            {[count, model.get('state.count'), error].join(':')}
          </button>
        }
        """

    probe = Probe(state=State())
    serve_host(probe)
    button = page.get_by_role('button')
    expect(button).to_have_text('3:3:ReferenceError')
    button.click()
    expect(button).to_have_text('4:4:ReferenceError')
    wait_until(lambda: probe.state.count == 4, page)
    button.click()
    expect(button).to_have_text('5:5:ReferenceError')
    wait_until(lambda: probe.state.count == 5, page)


def test_event_names_and_unsubscribe(page, serve_host):
    class Probe(JSComponent):
        value = param.Integer()
        _esm = """
        export function render({model, host}) {
          const events = []
          const names = ['change:value', 'change:width']
          const stop = model.on(names, () => events.push('prop'))
          names.length = 0
          const all = model.on('change', () => events.push('all'))
          model.on('msg', () => host.content_el.textContent = events.concat('msg').join(','))
          model.set({value: 1, width: 10})
          stop()
          model.set({value: 2})
          all()
          model.set({value: 3})
          host.content_el.textContent = 'ready'
        }
        """

    probe = Probe()
    serve_host(probe)
    expect(page.get_by_text('ready')).to_be_visible()
    probe._send_msg('notify')
    expect(page.get_by_text('prop,all,prop,all,msg', exact=True)).to_be_visible()


@pytest.mark.parametrize('prefix', ['', 'change:'])
def test_parameters_named_like_events(page, serve_host, prefix):
    class Probe(JSComponent):
        change = param.Integer()
        layout = param.Integer()
        msg = param.Integer()
        remove = param.Integer()
        _esm = """
        export function render({model, host}) {
          const events = []
          for (const name of ['change', 'layout', 'msg', 'remove']) {
            model.on(PREFIX + name, () => events.push(name))
          }
          model.on('msg:custom', () => host.content_el.textContent = events.join(','))
          model.on('lifecycle:remove', () => document.body.dataset.removed = 'yes')
          for (const name of ['change', 'layout', 'msg', 'remove']) {
            model.set({[name]: 1})
          }
          host.content_el.textContent = 'ready'
        }
        """.replace('PREFIX', repr(prefix))

    probe = Probe()
    layout = Column(probe)
    serve_host(layout)
    expect(page.get_by_text('ready')).to_be_visible()
    probe._send_msg('notify')
    expect(page.get_by_text('change,layout,msg,remove', exact=True)).to_be_visible()
    layout.clear()
    expect(page.locator('body')).to_have_attribute('data-removed', 'yes')


def test_change_prefix_never_subscribes_to_events(page, serve_host):
    class Probe(JSComponent):
        _esm = """
        export function render({model, host}) {
          const events = []
          model.on(['change:layout', 'change:msg', 'change:mounted'], () => events.push('wrong'))
          model.on('msg', () => host.content_el.textContent = events.concat('message').join(','))
          host.content_el.textContent = 'ready'
        }
        """

    probe = Probe()
    serve_host(probe)
    expect(page.get_by_text('ready')).to_be_visible()
    probe._send_msg('notify')
    expect(page.get_by_text('message', exact=True)).to_be_visible()


def test_document_event_subscription(page, serve_host):
    class Probe(JSComponent):
        _esm = """
        export function render({host}) {
          const events = []
          const stop = host.on('connection_lost', event => events.push(event.event_name))
          const emit = () => host.document._trigger_on_event({event_name: 'connection_lost'})
          emit()
          stop()
          emit()
          host.content_el.textContent = events.join(',')
        }
        """

    serve_host(Probe())
    expect(page.get_by_text('connection_lost', exact=True)).to_be_visible()


def test_js_child_layout_survives_rerender(page, serve_host):
    class Slot(JSComponent):
        items = Children()
        _esm = """
        export function render({host}) {
          host.content_el.style.display = 'flex'
          const options = {direction: 'row', style: {margin: '7px'}}
          host.content_el.append(...host.render_children('items', options))
          host.invalidate_layout()
        }
        """

    first = Counter(width=100, css_classes=['fixed'])
    slot = Slot(items=[first])
    serve_host(slot)
    fixed = page.locator('.fixed')
    expect(fixed).to_have_css('flex', '0 0 100px')
    expect(fixed).to_have_css('margin', '7px')
    slot.items = [first, Counter(sizing_mode='stretch_width', css_classes=['elastic'])]
    expect(page.get_by_role('button')).to_have_count(2)
    expect(fixed).to_have_css('flex', '0 0 100px')
    expect(page.locator('.elastic')).to_have_css('flex', '1 0 0px')
    expect(page.locator('.elastic')).to_have_css('margin', '7px')


@pytest.mark.parametrize('react', [False, True])
@pytest.mark.parametrize('component', [HTML, Counter])
def test_child_sizing_follows_its_own_properties(page, serve_host, react, component):
    body = """
      const children = model.render_children("objects", {direction: "column"})
    """
    if react:
        bases = (ReactComponent,)
        esm = f"export function render({{model}}) {{{body}return <div>{{children}}</div>}}"
    else:
        bases = (JSComponent,)
        esm = f"export function render({{model}}) {{{body}const div = document.createElement('div'); div.append(...children); return div}}"
    Sized = type('Sized', bases, {'objects': Children(), '_esm': esm})
    child = component(css_classes=['sized-child'], width=100, height=40)
    serve_host(Sized(objects=[child], width=400, height=300))
    sized = page.locator('.sized-child')
    expect(sized).to_have_css('flex', '0 0 40px')

    child.height = 90
    expect(sized).to_have_css('flex', '0 0 90px')
    child.align = 'end'
    expect(sized).to_have_css('align-self', 'end')
    child.param.update(height=None, sizing_mode='stretch_both')
    expect(sized).to_have_css('flex', '1 0 0px')
    expect(sized).to_have_css('align-self', 'stretch')


@pytest.mark.parametrize('owner', ['host', 'host.parent'])
def test_subscriptions_end_when_a_component_renders_again(page, serve_host, owner):
    class Listening(JSComponent):
        items = Children()
        _esm = f"""
        export function render({{model, host}}) {{
          host.content_el.append(...host.render_children('items'))
          const count = name => () => {{
            document.body.dataset[name] = Number(document.body.dataset[name] ?? 0) + 1
          }}
          host.on('connection_lost', count('events'))
          {owner}.on_children_change(count('changes'))
        }}
        """

    listening = Listening(items=[HTML('First')])
    column = Column(listening)
    serve_host(column)
    for name in ('Second', 'Third'):
        listening.items = [HTML(name)]
        expect(page.get_by_text(name)).to_be_visible()
    page.evaluate("delete document.body.dataset.changes")

    _lose_connection(page)
    expect(page.locator('body')).to_have_attribute('data-events', '1')
    if owner == 'host':
        listening.items = [HTML('Fourth')]
    else:
        column.append(HTML('Fourth'))
    expect(page.get_by_text('Fourth')).to_be_visible()
    page.wait_for_timeout(200)
    expect(page.locator('body')).to_have_attribute('data-changes', '1')

    page.evaluate("delete document.body.dataset.events")
    column[:] = [HTML('Last')]
    expect(page.get_by_text('Last')).to_be_visible()
    _lose_connection(page)
    expect(page.locator('body')).not_to_have_attribute('data-events', '1')


def _lose_connection(page):
    page.evaluate("""() => {
      const doc = Bokeh.documents[0]
      for (const cb of doc._document_callbacks.get('connection_lost') ?? []) { cb(doc, {}) }
    }""")


def test_components_share_a_callback_but_not_its_subscription(page, serve_host):
    class Shared(JSComponent):
        _esm = """
        const count = name => () => {
          document.body.dataset[name] = Number(document.body.dataset[name] ?? 0) + 1
        }
        const on_event = count('events')
        const on_change = count('changes')
        export function render({host}) {
          host.on('connection_lost', on_event)
          host.parent.on_children_change(on_change)
        }
        """

    column = Column(Shared(), Shared())
    serve_host(column)
    _lose_connection(page)
    expect(page.locator('body')).to_have_attribute('data-events', '2')

    column.pop(0)
    column.append(HTML('Added'))
    expect(page.get_by_text('Added')).to_be_visible()
    page.evaluate("document.body.dataset.events = 0; document.body.dataset.changes = 0")
    _lose_connection(page)
    expect(page.locator('body')).to_have_attribute('data-events', '1')
    column.append(HTML('Second'))
    expect(page.get_by_text('Second')).to_be_visible()
    expect(page.locator('body')).to_have_attribute('data-changes', '1')


def test_late_subscription_of_a_removed_component(page, serve_host):
    class Late(JSComponent):
        _esm = """
        export function render({host}) {
          host.content_el.textContent = 'Waiting'
          window.subscribe = () => host.on('connection_lost', () => document.body.dataset.late = 'true')
        }
        """

    column = Column(Late())
    serve_host(column)
    expect(page.get_by_text('Waiting')).to_be_visible()
    column[:] = [HTML('Replaced')]
    expect(page.get_by_text('Replaced')).to_be_visible()
    page.evaluate("() => { window.subscribe() }")
    _lose_connection(page)
    expect(page.locator('body')).not_to_have_attribute('data-late', 'true')


def test_anywidget_sets_dotted_model_paths(page, serve_host):
    class Dotted(AnyWidgetComponent):
        value = param.Integer()
        _esm = """
        export default {
          render({model, el}) {
            const button = document.createElement('button')
            button.textContent = 'Set'
            button.onclick = () => { model.set('data.value', 2); model.save_changes() }
            el.append(button)
          }
        }
        """

    dotted = Dotted()
    serve_host(dotted)
    page.get_by_role('button', name='Set').click()
    wait_until(lambda: dotted.value == 2, page)


def test_replaced_single_child_keeps_its_layout(page, serve_host):
    class Single(ReactComponent):
        body = Child()
        _esm = """
        export function render({host}) {
          const body = host.render_children('body', {direction: 'row', style: {margin: '7px'}})
          return <div style={{display: 'flex'}}>{body}</div>
        }
        """

    single = Single(body=Counter(width=100, css_classes=['first']))
    serve_host(single)
    expect(page.locator('.first')).to_have_css('margin', '7px')
    single.body = Counter(width=200, css_classes=['second'])
    expect(page.locator('.second')).to_have_css('flex', '0 0 200px')
    expect(page.locator('.second')).to_have_css('margin', '7px')


def test_child_options_can_be_dropped(page, serve_host):
    class Toggled(ReactComponent):
        items = Children()
        compact = param.Boolean(default=True)
        _esm = """
        export function render({model, host}) {
          const [compact] = model.useState('compact')
          return <div>{host.render_children('items', compact ? {style: {margin: '7px'}} : undefined)}</div>
        }
        """

    toggled = Toggled(items=[Counter(margin=12, css_classes=['child'])])
    serve_host(toggled)
    expect(page.locator('.child')).to_have_css('margin', '7px')
    toggled.compact = False
    expect(page.locator('.child')).to_have_css('margin', '12px')


def test_root_follows_child_placement(page, serve_host):
    class Placed(JSComponent):
        _esm = """
        export function render({host}) {
          host.content_el.textContent = `placed ${host.parent === null} ${host.root.model.id === host.model.id}`
        }
        """

    class Wrapper(JSComponent):
        item = Child()
        _esm = """
        export function render({view, model, host}) {
          view.child_placement = () => ({parent: null, root: true})
          host.content_el.append(model.render_children('item'))
        }
        """

    serve_host(Wrapper(item=Placed()))
    expect(page.get_by_text('placed true true')).to_be_visible()


def test_dotted_model_properties(page, serve_host):
    class Dotted(JSComponent):
        value = param.Integer()
        _esm = """
        export function render({model, host}) {
          const update = () => { host.content_el.textContent = `value ${model.get('data.value')}` }
          update()
          model.on('change:data.value', update)
        }
        """

    dotted = Dotted(value=1)
    serve_host(dotted)
    expect(page.get_by_text('value 1')).to_be_visible()
    dotted.value = 2
    expect(page.get_by_text('value 2')).to_be_visible()


@pytest.mark.parametrize('subclass', [False, True])
def test_page_scope(page, serve_host, subclass):
    class Page(Box):
        pass

    class CustomPage(Page):
        _constants = {'session_theme_owner': True}

    class Overlay(JSComponent):
        _esm = """
        export function render({host}) {
          const page = host.page_el
          const badge = document.createElement('span')
          badge.className = 'badge'
          badge.textContent = 'navigating'
          page.append(badge)
          ;(page.host ?? page).toggleAttribute('data-busy', true)
        }
        """

    cls = CustomPage if subclass else Page
    owner = cls(items=[Column(Overlay())], css_classes=['owner'],
                stylesheets=[':host([data-busy]) .badge { color: rgb(1, 2, 3); }'])
    serve_host(Column(owner))
    expect(page.locator('.owner')).to_have_attribute('data-busy', '')
    expect(page.get_by_text('navigating')).to_have_css('color', 'rgb(1, 2, 3)')


def test_nested_style_owner(page, serve_host):
    class ThemedBox(Box):
        _importmap = {'imports': {'@mui/material/': 'https://esm.sh/@mui/material@5.16.7/'}}

    class Probe(ReactComponent):
        _esm = """
        export function render({host}) {
          const shared = host.emotion_cache != null && host.emotion_cache === host.parent.emotion_cache
          const local = host.style_root === host.parent.style_root
          return <span>{[shared, local, host.shares_style_root].join(':')}</span>
        }
        """

    serve_host(Box(items=[ThemedBox(items=[Probe(use_shadow_dom=False)])]))
    expect(page.get_by_text('true:true:true')).to_be_visible(timeout=15000)
