import sys

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

import panel as pn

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
    serve_component(page, editor)
    expect(page.locator('.jsoneditor-number')).to_be_visible()
    editor.schema = {'properties': {'a': {'type': 'string'}}}
    errors = page.locator('button.jsoneditor-schema-error')
    expect(errors.first).to_be_visible()
    editor.schema = {'properties': {'a': {'type': 'number'}}}
    expect(errors).to_have_count(0)
    editor.schema = {'required': ['b']}
    expect(errors.first).to_be_visible()
    editor.schema = None
    expect(errors).to_have_count(0)


def test_json_editor_templates(page):
    editor = JSONEditor(value={'a': 1}, height=480)
    serve_component(page, editor)
    buttons = page.locator('button.jsoneditor-contextmenu-button')
    expect(buttons.first).to_be_visible()
    editor.templates = [{'text': 'New entry', 'field': 'b', 'value': 2}]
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


def test_json_editor_color_picker(page):
    editor = JSONEditor(value={'color': '#abcdef'}, height=480)
    serve_component(page, editor)
    page.locator('.jsoneditor-color').click()
    picker = page.locator('.picker_wrapper')
    expect(picker).to_have_css('display', 'flex')
    picker.locator('input').fill('#112233')
    picker.locator('.picker_done button').click()
    wait_until(lambda: editor.value['color'] == '#112233', page)
