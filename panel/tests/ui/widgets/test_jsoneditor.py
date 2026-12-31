import sys

import pytest

pytest.importorskip("playwright")

from bokeh.resources import INLINE
from playwright.sync_api import expect

import panel as pn

from panel.models.jsoneditor import JSONEditEvent
from panel.tests.util import serve_component, wait_until
from panel.widgets import JSONEditor

pytestmark = pytest.mark.ui

def test_json_editor_no_console_errors(page):
    editor = JSONEditor(value={'str': 'string', 'int': 1})

    msgs, _ = serve_component(page, editor)

    expect(page.locator('.jsoneditor')).to_have_count(1)

    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []

def test_json_editor_edit(page):
    editor = JSONEditor(value={'str': 'string', 'int': 1})

    msgs, _ = serve_component(page, editor)

    expect(page.locator('.jsoneditor')).to_have_count(1)

    page.locator('.jsoneditor-string').fill('new')
    page.locator('.jsoneditor').click()

    wait_until(lambda: editor.value['str'] == 'new', page)

def test_json_editor_edit_in_text_mode(page):
    editor = JSONEditor(value={'str': 'string', 'int': 1}, mode='text')

    msgs, _ = serve_component(page, editor)

    expect(page.locator('.jsoneditor')).to_have_count(1)

    page.locator('.jsoneditor-text').click()
    ctrl_key = 'Meta' if sys.platform == 'darwin' else 'Control'
    page.keyboard.press(f'{ctrl_key}+A')
    page.keyboard.press('Backspace')
    page.keyboard.type('{"str": "new"}')
    page.locator('.jsoneditor').click()

    wait_until(lambda: editor.value['str'] == 'new', page)


def test_json_editor_selection(page):
    editor = JSONEditor(value={'a': 1, 'b': 2}, height=300)
    serve_component(page, editor)
    page.locator('.jsoneditor-number').first.press('Control+Shift+ArrowDown')
    expect(page.locator('tr.jsoneditor-selected')).to_have_count(2)
    wait_until(lambda: editor.selection == [{'path': ['b'], 'value': 2}, {'path': ['a'], 'value': 1}], page)
    page.locator('.jsoneditor-field').last.click()
    wait_until(lambda: editor.selection == [], page)


@pytest.mark.parametrize('option', ['menu', 'search'])
def test_json_editor_toggle_controls(page, option):
    editor = JSONEditor(value={'nested': {'key': 'original'}}, height=300)
    serve_component(page, editor)
    page.locator('button.jsoneditor-collapsed').click()
    value = page.locator('.jsoneditor-string')
    value.fill('edited')
    wait_until(lambda: editor.value['nested']['key'] == 'edited', page)
    control = page.locator(f'.jsoneditor-{option}')
    setattr(editor, option, False)
    expect(control).to_be_hidden()
    expect(value).to_be_focused()
    setattr(editor, option, True)
    expect(control).to_be_visible()
    page.locator('.jsoneditor-undo').click()
    expect(value).to_have_text('original')


def test_json_editor_schema_changes(page):
    editor = JSONEditor(value={'a': 1}, height=300)
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    serve_component(page, editor, prefix='/prefix', suffix='/prefix')
    expect(page.locator('.jsoneditor-number')).to_be_visible()
    assert not any('jsoneditor-ajv.js' in url for url in requests)
    editor.schema = {'properties': {'a': {'type': 'string'}}}
    errors = page.locator('button.jsoneditor-schema-error')
    expect(errors.first).to_be_visible()
    editor.schema = {'properties': {'a': {'type': 'number'}}}
    expect(errors).to_have_count(0)
    editor.schema = {'required': ['b']}
    expect(errors.first).to_be_visible()
    editor.schema = None
    expect(errors).to_have_count(0)
    assert sum('/prefix/static/extensions/panel/jsoneditor-ajv.js' in url for url in requests) == 1


def test_json_editor_templates(page):
    editor = JSONEditor(value={'a': 1}, height=480)
    serve_component(page, editor)
    buttons = page.locator('button.jsoneditor-contextmenu-button')
    expect(buttons.first).to_be_visible()
    editor.templates = [{'text': 'New entry', 'field': 'b', 'value': 2}]
    page.wait_for_function('Bokeh.documents[0].roots()[0].data.templates.length === 1')
    buttons.last.click()
    page.locator('button.jsoneditor-insert + button.jsoneditor-expand').click()
    page.get_by_role('button', name='New entry').click()
    wait_until(lambda: editor.value == {'b': 2, 'a': 1}, page)


def test_json_editor_text_not_echoed(page):
    editor = JSONEditor(mode='text', height=300)
    serve_component(page, pn.Column(editor, pn.bind(str, editor.param.value)))
    area = page.locator('textarea.jsoneditor-text')
    area.fill('{"a":1}')
    wait_until(lambda: editor.value == {'a': 1}, page)
    expect(page.get_by_text("{'a': 1}")).to_be_visible()
    expect(area).to_have_value('{"a":1}')
    expect(area).to_be_focused()


def test_json_editor_text_cursor(page):
    editor = JSONEditor(mode='text', height=300)
    serve_component(page, editor)
    area = page.locator('textarea.jsoneditor-text')
    area.fill('{"a":1}')
    area.press('ArrowLeft')
    wait_until(lambda: editor.value == {'a': 1}, page)
    editor.value = {'a': 12}
    expect(area).to_have_value('{\n  "a": 12\n}')
    expect(area).to_be_focused()
    expect(area).to_have_js_property('selectionStart', 6)


def test_json_editor_disable_incomplete_text(page):
    editor = JSONEditor(mode='text', value={'a': 1}, height=300)
    serve_component(page, editor)
    area = page.locator('textarea.jsoneditor-text')
    area.fill('{"a":')
    editor.disabled = True
    expect(page.locator('.jsoneditor-number')).to_have_text('1')
    editor.disabled = False
    expect(area).to_have_value('{"a":')
    assert editor.value == {'a': 1}


def test_json_editor_update_without_selection(page):
    editor = JSONEditor(value={'a': 'before'}, height=300)
    serve_component(page, editor)
    value = page.locator('.jsoneditor-string')
    value.click()
    value.evaluate('el => { el.getRootNode().getSelection = window.getSelection = () => null }')
    editor.value = {'a': 'after'}
    expect(value).to_have_text('after')


def test_json_editor_tree_cursor(page):
    editor = JSONEditor(value={'a': 'edit', 'b': 0}, height=300)
    serve_component(page, editor)
    value = page.locator('.jsoneditor-string')
    value.click()
    value.press('Home')
    value.press('ArrowRight')
    editor.value = {'a': 'edited', 'b': 1}
    expect(value).to_have_text('edited')
    expect(value).to_be_focused()
    page.keyboard.type('X')
    wait_until(lambda: editor.value['a'] == 'eXdited', page)


@pytest.mark.parametrize('mode', ['tree', 'view', 'form', 'text', 'preview'])
def test_json_editor_modes(page, mode):
    editor = JSONEditor(value={'a': 'before'}, mode=mode, height=300)
    serve_component(page, editor)
    if mode == 'text':
        expect(page.locator('.jsoneditor-text')).to_have_value('{\n  "a": "before"\n}')
    elif mode == 'preview':
        expect(page.locator('.jsoneditor-preview')).to_contain_text('before')
    else:
        expect(page.locator('.jsoneditor-string')).to_have_attribute('contenteditable', 'false' if mode == 'view' else 'true')
    editor.disabled = True
    editor.value = {'a': 'after'}
    expect(page.locator('.jsoneditor-string')).to_have_text('after')
    expect(page.locator('[contenteditable=true]')).to_have_count(0)
    editor.param.update(disabled=False, mode='tree')
    expect(page.locator('.jsoneditor-string')).to_have_attribute('contenteditable', 'true')


@pytest.mark.parametrize('action', ['sort', 'transform'])
def test_json_editor_dialog(page, action):
    editor = JSONEditor(value=[2, 1], width=600, height=500)
    serve_component(page, pn.Tabs(('Editor', editor)))
    page.locator(f'button.jsoneditor-{action}').click()
    dialog = page.locator('.jsoneditor-modal')
    expect(dialog).to_be_visible()
    assert dialog.evaluate('el => el.getRootNode() instanceof ShadowRoot')
    if action == 'transform':
        dialog.locator('#query').fill('reverse(@)')
    dialog.locator('#ok').click()
    wait_until(lambda: editor.value == [1, 2], page)
    expect(dialog).to_have_count(0)


@pytest.mark.parametrize('key', [None, 'Space', 'Enter', 'ArrowDown'])
def test_json_editor_transform_dropdowns(page, key):
    rows = [{'name': 'b', 'age': 2}, {'name': 'a', 'age': 1}]
    editor = JSONEditor(value=rows, width=600, height=500)
    serve_component(page, pn.Tabs(('Editor', editor)))
    page.locator('button.jsoneditor-transform').click()
    field = page.locator('.jsoneditor-jmespath-sort-field')
    selected = field.locator('.selectr-selected')
    if key:
        selected.press(key)
    else:
        selected.click()
    age = field.get_by_role('treeitem', name='age')
    expect(age).to_be_visible()
    age.click()
    order = page.locator('.jsoneditor-jmespath-sort-order')
    order.locator('.selectr-selected').press('Enter')
    expect(order.locator('.selectr-option.active')).to_have_text('Ascending')
    page.keyboard.press('Enter')
    page.locator('.jsoneditor-modal #ok').click()
    wait_until(lambda: editor.value == rows[::-1], page)


def test_json_editor_color_picker(page):
    editor = JSONEditor(value={'color': '#abcdef'}, height=480)
    serve_component(page, editor)
    color = page.locator('.jsoneditor-color')
    color.press('Enter')
    picker = page.locator('.picker_wrapper')
    expect(picker).to_have_css('display', 'flex')
    picker.locator('input').fill('#112233')
    picker.locator('.picker_done button').click()
    wait_until(lambda: editor.value['color'] == '#112233', page)


def test_json_editor_releases_closed_picker(page):
    editor = JSONEditor(value={'color': '#abcdef'}, height=480)
    serve_component(page, editor)
    page.locator('.jsoneditor-color').click()
    picker = page.locator('.picker_wrapper')
    picker.evaluate('el => { window.closedPicker = new WeakRef(el) }')
    picker.locator('input').press('Escape')
    expect(picker).to_have_count(0)

    def assert_collected():
        page.request_gc()
        assert page.evaluate('window.closedPicker.deref() === undefined')

    wait_until(assert_collected, page)


def test_json_editor_dark_picker(page):
    editor = JSONEditor(value={'color': '#abcdef'}, height=480)
    with pn.config.set(theme='dark'):
        serve_component(page, editor)
    page.locator('.jsoneditor-color').click()
    picker = page.locator('.picker_wrapper')
    expect(picker).to_have_css('background-color', 'rgb(43, 48, 53)')
    for control in (picker.locator('input'), picker.locator('.picker_done button')):
        expect(control).to_have_css('background-color', 'rgb(33, 37, 41)')
        expect(control).to_have_css('color', 'rgb(255, 255, 255)')


def test_json_editor_offline(page, tmp_path):
    path = tmp_path / 'editor.html'
    editor = JSONEditor(value={'a': 1}, schema={'required': ['b']}, height=300)
    editor.save(path, resources=INLINE)
    page.context.set_offline(True)
    page.add_init_script("window.define = () => {throw Error('anonymous AMD module')}; window.define.amd = {}")
    page.goto(path.as_uri())
    expect(page.locator('button.jsoneditor-schema-error').first).to_be_visible()
    expect(page.locator('button.jsoneditor-sort')).not_to_have_css('background-image', 'none')
    page.locator('.jsoneditor-field').fill('b')
    expect(page.locator('button.jsoneditor-schema-error')).to_have_count(0)
    assert page.evaluate('window.JSONEditor === undefined && window.ace === undefined')


def test_json_editor_schema_without_eval(page):
    editor = JSONEditor(value={'a': 1}, height=300)
    messages, _ = serve_component(page, editor)
    value = page.locator('.jsoneditor-number')
    expect(value).to_be_visible()
    page.evaluate("""() => {
      const policy = document.createElement('meta')
      policy.httpEquiv = 'Content-Security-Policy'
      policy.content = "script-src 'self' 'unsafe-inline' blob: data:"
      document.head.appendChild(policy)
    }""")
    editor.schema = {'required': ['b']}
    wait_until(lambda: any('schema validation unavailable' in msg.text for msg in messages), page)
    value.fill('2')
    wait_until(lambda: editor.value == {'a': 2}, page)


def test_json_editor_legacy_edit_event(page):
    events = []

    def subscribe(editor, root):
        model, _ = editor._models[root.id]
        model.on_event(JSONEditEvent, events.append)

    editor = JSONEditor(value={'a': 1}, height=300, hooks=[subscribe])
    editor.jscallback(**{'event:json_edit': 'window.edited = cb_obj.data'})
    serve_component(page, editor)
    page.locator('.jsoneditor-number').fill('2')
    wait_until(lambda: editor.value == {'a': 2}, page)
    assert page.evaluate('window.edited') == {'a': 2}
    wait_until(lambda: len(events) == 1, page)
    assert events[0].data == editor.value


@pytest.mark.parametrize('as_map', [False, True])
def test_json_editor_empty_edit_callbacks(page, as_map):
    editor = JSONEditor(value={'a': 1}, height=300)
    serve_component(page, editor)
    number = page.locator('.jsoneditor-number')
    expect(number).to_be_visible()
    page.evaluate("""asMap => {
      const model = Bokeh.documents[0].roots()[0]
      model.js_event_callbacks = asMap ? new Map([["json_edit", []]]) : {json_edit: []}
      const trigger = model.trigger_event.bind(model)
      window.edits = []
      model.trigger_event = event => {
        if (event.event_name === 'json_edit' || event.node === 'json_edit') window.edits.push(event.event_name)
        trigger(event)
      }
    }""", as_map)
    number.fill('2')
    wait_until(lambda: editor.value == {'a': 2}, page)
    assert page.evaluate('window.edits') == ['dom_event']


def test_json_editor_callbacks(page):
    editor = JSONEditor(value={'a': 1}, height=300)
    events = []
    editor.on_event('json_edit', events.append)
    change = pn.widgets.Button(label='Update')
    change.js_on_click(args={'target': editor}, code="target.mode = 'form'; target.data.value = {a: 2}")
    editor.jscallback(mode='window.mode = cb_obj.mode')
    serve_component(page, pn.Column(change, editor))
    page.get_by_role('button', name='Update').click()
    wait_until(lambda: editor.mode == 'form' and editor.value == {'a': 2}, page)
    assert page.evaluate('window.mode') == 'form'
    assert not events
    page.locator('.jsoneditor-number').fill('3')
    wait_until(lambda: editor.value == {'a': 3} and len(events) == 1, page)
    assert events[0].data['detail'] == editor.value


@pytest.mark.parametrize('host', ['tabs', 'modal', 'template'])
def test_json_editor_keyboard(page, host):
    editor = JSONEditor(value=[{'title': 'First'}, {'title': 'Second'}], sizing_mode='stretch_width', height=400)
    if host == 'tabs':
        app = pn.Tabs(('Other', 'Other'), ('Editor', editor), width=640)
    elif host == 'modal':
        app = pn.Modal(editor, open=True, width=640)
    else:
        app = pn.template.BootstrapTemplate(main=[editor])
    serve_component(page, app)
    if host == 'tabs':
        app.active = 1
    button = page.locator('button.jsoneditor-sort')
    expect(button).to_be_visible()
    button.press('Enter')
    dialog = page.locator('.jsoneditor-modal')
    expect(dialog.locator('select')).to_be_focused()
    page.evaluate("document.addEventListener('keydown', e => { if (e.key === 'Escape') window.escaped = true })")
    page.keyboard.press('Shift+Tab')
    expect(dialog.locator('.pico-close')).to_be_focused()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(button).to_be_focused()
    assert not page.evaluate('window.escaped')
    menu = page.locator('button.jsoneditor-contextmenu-button').first
    menu.press('Enter')
    expect(page.locator('.jsoneditor-contextmenu')).to_be_visible()
    expect(page.locator('.jsoneditor-contextmenu button').first).to_be_focused()
    page.keyboard.press('ArrowDown')
    expect(page.locator('.jsoneditor-contextmenu button:focus')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.jsoneditor-contextmenu')).to_have_count(0)
    expect(menu).to_be_focused()
    if host == 'modal':
        assert app.open


def test_json_editor_disable_with_menu_open(page):
    editor = JSONEditor(value={'color': '#abcdef'}, height=420)
    serve_component(page, editor)
    page.locator('button.jsoneditor-contextmenu-button').last.click()
    menu = page.locator('.jsoneditor-contextmenu')
    expect(menu).to_be_visible()
    editor.disabled = True
    expect(menu).to_have_count(0)
    editor.disabled = False
    page.locator('.jsoneditor-color:not(.jsoneditor-color-readonly)').click()
    picker = page.locator('.picker_wrapper')
    expect(picker).to_be_visible()
    editor.disabled = True
    expect(picker).to_have_count(0)


def test_json_editor_remove_popup(page):
    editor = JSONEditor(value=[2, 1], width=500, height=300)
    layout = pn.Column(editor)
    serve_component(page, layout)
    page.locator('button.jsoneditor-sort').click()
    expect(page.locator('.jsoneditor-modal')).to_be_visible()
    layout.clear()
    expect(page.locator('.jsoneditor-modal')).to_have_count(0)
    expect(page.locator('body')).not_to_have_css('overflow', 'hidden')


def test_json_editor_dark(page):
    editor = JSONEditor(value=[{'a': 1}], width=500, height=300)
    with pn.config.set(theme='dark'):
        serve_component(page, editor)
    tree = page.locator('div.jsoneditor-tree')
    expect(tree).to_have_css('background-color', 'rgb(33, 37, 41)')
    page.locator('button.jsoneditor-sort').click()
    dialog = page.locator('.jsoneditor-modal')
    expect(dialog).to_have_css('background-color', 'rgb(33, 37, 41)')
    dialog.locator('.pico-close').click()
    page.locator('button.jsoneditor-transform').click()
    field = dialog.locator('.jsoneditor-jmespath-sort-field')
    selected = field.locator('.selectr-selected')
    selected.click()
    expect(field.locator('.selectr-options-container')).to_have_css('background-color', 'rgb(33, 37, 41)')
    field.get_by_role('treeitem', name='a', exact=True).click()
    expect(selected).to_have_css('background-color', 'rgb(33, 37, 41)')
    expect(selected).to_have_css('color', 'rgb(255, 255, 255)')


def test_json_editor_material(page, panel_ui):
    editor = panel_ui.JSONEditor(value={'a': 'hello'}, width=500, height=300)
    with pn.config.set(design=panel_ui.MaterialUIDesign):
        serve_component(page, panel_ui.Column(panel_ui.ThemeToggle(variant='icon'), editor))
    field = page.locator('.jsoneditor-field')
    expect(field).to_be_visible()
    light = field.evaluate('el => getComputedStyle(el).color')
    page.get_by_role('button', name='Toggle theme').click()
    expect(field).not_to_have_css('color', light)
