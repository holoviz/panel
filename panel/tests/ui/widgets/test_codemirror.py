import asyncio
import re
import threading

import pytest

import panel as pn

from panel.tests.util import serve_component, wait_until
from panel.widgets import CodeEditor, CodeMirror, CodeMirrorDiff

pytest.importorskip('playwright')
from playwright.sync_api import expect

pytestmark = pytest.mark.ui


@pytest.fixture(autouse=True)
def check_page(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
    yield errors
    assert not errors


def test_options_and_keyboard(page):
    editor = CodeMirror(label='Query', placeholder='Write a query', rulers=[12, 72], line_numbers=False, folding=False)
    toggle = pn.widgets.Button(label='Configure')
    toggle.on_click(lambda event: editor.param.update(line_numbers=True, folding=True, disabled=True))
    serve_component(page, pn.Column(editor, toggle))
    content = page.get_by_role('textbox', name='Query')
    expect(content).to_have_attribute('aria-label', 'Query')
    expect(page.locator('.cm-placeholder')).to_have_text('Write a query')
    expect(page.locator('.cm-lineNumbers')).to_have_count(0)
    expect(page.locator('.cm-foldGutter')).to_have_count(0)
    expect(content).to_have_css('background-image', re.compile('linear-gradient.*linear-gradient'))
    page.keyboard.press('Tab')
    group = page.get_by_role('group', name='Query')
    expect(group).to_be_focused()
    expect(group).to_have_accessible_description('Press Enter to edit.')
    page.evaluate("document.addEventListener('keydown', () => window.leaked = true)")
    page.keyboard.press('Enter')
    expect(content).to_be_focused()
    page.keyboard.type('x')
    page.keyboard.press('Enter')
    page.keyboard.type('(')
    wait_until(lambda: editor.value == 'x\n()', page)
    assert not page.evaluate('window.leaked')
    page.keyboard.press('Tab')
    expect(page.get_by_role('button', name='Configure')).to_be_focused()
    page.keyboard.press('Enter')
    expect(content).to_have_attribute('contenteditable', 'false')
    expect(page.locator('.cm-lineNumbers')).to_be_visible()
    expect(page.locator('.cm-foldGutter')).to_be_visible()
    content.click()
    page.keyboard.type('unwanted')
    assert editor.value == 'x\n()'


@pytest.mark.parametrize('cls', [CodeEditor, CodeMirror])
@pytest.mark.parametrize('soft_tabs, expected', [(True, 'x  '), (False, 'x\t')])
def test_tab_to_indent(page, cls, soft_tabs, expected):
    editor = cls(soft_tabs=soft_tabs, indent=3, keyboard_accessible=False)
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('x')
    page.keyboard.press('Tab')
    wait_until(lambda: editor.value == expected, page)


def test_search_readonly_document(page):
    serve_component(page, CodeMirror(disabled=True, value='hello world', width=600))
    page.locator('.cm-content').focus()
    page.keyboard.press('ControlOrMeta+f')
    search = page.locator('.cm-search input').first
    expect(search).to_be_focused()
    page.keyboard.type('world')
    expect(search).to_have_value('world')
    assert page.locator('.cm-readonly').count() == 0


@pytest.mark.parametrize('disabled', [False, True])
def test_original_pane_readonly_notice(page, disabled):
    editor = CodeMirrorDiff(original='original', value='modified', disabled=disabled, width=600)
    serve_component(page, pn.Column(editor, pn.widgets.Button(label='Next')))
    original = page.get_by_role('textbox', name='Original document')
    original.focus()
    page.keyboard.type('x')
    notice = page.locator('.cm-readonly')
    expect(notice).to_be_visible(timeout=1500)
    box = page.locator('.cm-editor').first.bounding_box()
    assert box['x'] <= notice.bounding_box()['x'] < box['x'] + box['width']
    page.keyboard.press('Tab')
    expect(page.get_by_role('button', name='Next')).to_be_focused()


def test_disable_search_closes_both_panels(page):
    editor = CodeMirrorDiff(original='base', value='edit', width=800)
    disable = pn.widgets.Button(label='Disable search')
    disable.on_click(lambda event: setattr(editor, 'search', False))
    serve_component(page, pn.Column(editor, disable))
    expect(page.locator('.cm-content')).to_have_count(2)
    for pane in page.locator('.cm-content').all():
        pane.press('ControlOrMeta+f')
    expect(page.locator('.cm-search')).to_have_count(2)
    page.get_by_role('button', name='Disable search').click()
    expect(page.locator('.cm-search')).to_have_count(0)


def test_readonly_tab(page):
    editor = CodeEditor(readonly=True, value='fixed')
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.focus()
    page.keyboard.press('Tab')
    assert page.evaluate('Object.values(Bokeh.index)[0].model.editor.state.doc.toString()') == 'fixed'


def test_scroll_without_focus(page):
    editor = CodeMirror(value='line\n' * 1000 + 'last', height=90)
    button = pn.widgets.Button(label='Last line')
    button.on_click(lambda event: editor.scroll_to(len(editor.value)))
    serve_component(page, pn.Column(editor, button))
    page.get_by_role('button', name='Last line').click()
    expect(page.get_by_text('last', exact=True)).to_be_in_viewport()
    expect(page.get_by_role('button', name='Last line')).to_be_focused()
    assert editor.selections == [{'anchor': 0, 'head': 0}]


def test_transaction_and_moving_marks(page):
    editor = CodeMirror(value='one\ntwo', selections=[{'anchor': 0}, {'anchor': 4}],
                        decorations=[{'from': 0, 'to': 3, 'class': 'term'}, {'from': 4, 'class': 'second'}])
    edit = pn.widgets.Button(label='Edit')

    def change(event):
        editor.apply_changes([{'from': 0, 'insert': '🌍'}, {'from': 7, 'insert': '!'}])
        editor.focus()

    edit.on_click(change)
    serve_component(page, pn.Column(editor, edit))
    expect(page.locator('.term')).to_have_text('one')
    expect(page.locator('.second')).to_have_text('two')
    expect(page.locator('.cm-cursor')).to_have_count(2)
    page.get_by_role('button', name='Edit').click()
    wait_until(lambda: editor.value == '🌍one\ntwo!', page)
    expect(page.locator('.term')).to_have_text('one')
    expect(page.locator('.second')).to_have_text('two!')
    wait_until(lambda: [m['from'] for m in editor.decorations] == [2, 6], page)
    page.keyboard.press('ControlOrMeta+z')
    wait_until(lambda: editor.value == 'one\ntwo', page)
    expect(page.locator('.term')).to_have_text('one')


def test_async_completion_and_stale_reply(page):
    requested, released, done = threading.Event(), threading.Event(), threading.Event()
    contexts = []

    async def complete(context):
        contexts.append(context)
        if context['prefix'] == 's':
            requested.set()
            await asyncio.to_thread(released.wait, 5)
            done.set()
            return [{'label': 'stale'}]
        return [{'label': 'sum', 'detail': 'built-in', 'info': 'Add numbers', 'type': 'function', 'apply': 'sum()'}]

    editor = CodeMirror(completion_source=complete, debounce=10, height=60)
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('s')
    wait_until(requested.is_set, page)
    page.keyboard.type('u')
    popup = page.locator('.cm-tooltip-autocomplete')
    try:
        expect(popup).to_contain_text('sum')
    finally:
        released.set()
    wait_until(done.is_set, page)
    expect(popup).to_contain_text('built-in')
    expect(popup).not_to_contain_text('stale')
    expect(page.locator('.cm-completionInfo')).to_contain_text('Add numbers')
    assert contexts[-1]['text'] == 'su' and contexts[-1]['pos'] == 2
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'sum()', page)


def test_lint_actions_and_hover(page):
    def lint(ctx):
        if ctx['text'] == 'bad':
            return [dict(severity='warning', message='Try another word', to=3, actions=[dict(name='Replace', insert='good')], **{'from': 0})]
        return []

    async def hover(ctx):
        return f"Word: {ctx['text']}"

    editor = CodeMirror(value='bad', linter=lint, hover=hover, debounce=30, height=65)
    serve_component(page, editor)
    warning = page.locator('.cm-lintRange-warning')
    expect(warning).to_be_visible()
    warning.hover()
    expect(page.get_by_text('Try another word')).to_be_visible()
    page.get_by_role('button', name='Replace').click()
    wait_until(lambda: editor.value == 'good', page)
    expect(warning).to_have_count(0)
    page.mouse.move(500, 300)
    page.locator('.cm-line').hover(position={'x': 10, 'y': 8})
    expect(page.get_by_text('Word: good')).to_be_visible()


def test_replace_linter_without_edit(page):
    diagnostic = {'from': 0, 'to': 3, 'message': 'bad'}
    editor = CodeMirror(value='bad', linter=lambda ctx: [dict(diagnostic, severity='warning')], debounce=10)
    replace = pn.widgets.Button(label='Strict')
    replace.on_click(lambda event: setattr(editor, 'linter', lambda ctx: [dict(diagnostic, severity='error')]))
    serve_component(page, pn.Column(editor, replace))
    expect(page.locator('.cm-lintRange-warning')).to_be_visible()
    page.get_by_role('button', name='Strict').click()
    expect(page.locator('.cm-lintRange-error')).to_be_visible()
    expect(page.locator('.cm-lintRange-warning')).to_have_count(0)


def test_lint_ignores_malformed_actions(page):
    def lint(ctx):
        actions = [None, {'name': 1}, {'name': 'Broken', 'insert': 1}, {'name': 'Remove'}]
        return [{'from': 0, 'to': 1, 'severity': 'error', 'message': 'one', 'actions': 'bad'},
                {'from': 2, 'to': 3, 'severity': 'warning', 'message': 'two', 'actions': actions}]

    editor = CodeMirror(value='a b', linter=lint, debounce=10)
    serve_component(page, editor)
    expect(page.locator('.cm-lintRange-error')).to_have_text('a')
    page.locator('.cm-lintRange-warning').hover()
    expect(page.locator('.cm-diagnostic button')).to_have_text(['Remove'])
    page.get_by_role('button', name='Remove').click()
    wait_until(lambda: editor.value == 'a ', page)


def test_invalid_completion_response(page):
    responses = iter(['invalid', [{'label': 'valid'}]])
    editor = CodeMirror(completion_source=lambda ctx: next(responses), debounce=10)
    messages, _ = serve_component(page, editor)
    page.locator('.cm-content').focus()
    page.keyboard.press('Control+Space')
    wait_until(lambda: any('Invalid completion' in m.text for m in messages), page)
    page.keyboard.press('Control+Space')
    expect(page.locator('.cm-tooltip-autocomplete')).to_have_text('valid')


@pytest.mark.parametrize('bad', [None, {'value': 'alpha'}, {'label': 42}])
def test_completion_ignores_invalid_items(page, bad):
    editor = CodeMirror(completion_source=lambda ctx: [bad, {'label': 'alpha'}])
    messages, _ = serve_component(page, editor)
    page.locator('.cm-content').press('Control+Space')
    expect(page.locator('.cm-tooltip-autocomplete')).to_have_text('alpha')
    assert any('Invalid completion' in m.text for m in messages)


@pytest.mark.parametrize('fields', [{'apply': 42}, {'info': 1, 'type': {}, 'detail': [], 'displayLabel': 2}])
def test_completion_ignores_invalid_fields(page, fields):
    editor = CodeMirror(completion_source=lambda ctx: [dict(label='alpha', **fields)])
    serve_component(page, editor)
    page.locator('.cm-content').press('Control+Space')
    expect(page.locator('.cm-tooltip-autocomplete')).to_have_text('alpha')
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'alpha', page)


@pytest.mark.parametrize('fields, expected', [
    ({'message': 42, 'severity': 'bogus'}, '42'),
    ({'message': {'text': 'wrong'}}, '{"text":"wrong"}'),
    ({'message': 'note', 'renderMessage': True, 'source': {}}, 'note'),
])
def test_lint_tooltip_uses_plain_text(page, fields, expected):
    diagnostic = {'from': 0, 'to': 3, 'severity': 'info', **fields}
    serve_component(page, CodeMirror(value='bad', linter=lambda ctx: [diagnostic], debounce=10))
    page.locator('.cm-lintRange-info').hover(timeout=5000)
    expect(page.locator('.cm-diagnostic')).to_have_text(expected)


@pytest.mark.parametrize('fields', [{'type': 'bogus'}, {'row': 'bad', 'column': 2.5}])
def test_annotation_tooltip_uses_plain_text(page, fields):
    editor = CodeEditor(value='abc', annotations=[{'text': 42, **fields}])
    serve_component(page, editor)
    page.locator('.cm-lintRange-info').hover(timeout=5000)
    expect(page.locator('.cm-diagnostic')).to_have_text('42')


def test_invalid_hover_response(page):
    responses = iter([{'text': 'not plain text'}, 'next'])
    editor = CodeMirror(value='hello', hover=lambda ctx: next(responses), debounce=10)
    messages, _ = serve_component(page, editor)
    line = page.locator('.cm-line')
    line.hover(position={'x': 10, 'y': 8})
    wait_until(lambda: any('Invalid hover' in m.text for m in messages), page)
    expect(page.locator('.cm-tooltip-hover')).to_have_count(0)
    page.mouse.move(500, 300)
    line.hover(position={'x': 20, 'y': 8})
    expect(page.locator('.cm-tooltip-hover')).to_have_text('next')


def test_lint_ignores_invalid_ranges(page):
    def lint(ctx):
        return [{'from': a, 'to': b, 'severity': 'error', 'message': 'bad range'}
                for a, b in [(-1, 0), (1, 0), (10, 15), (0, 1)]]

    serve_component(page, CodeMirror(value='xy', linter=lint, debounce=10))
    expect(page.locator('.cm-lintRange-error')).to_have_text('x')


def test_python_key_binding(page):
    received = []

    async def upper(ctx):
        received.append(ctx)
        return [{'from': 0, 'to': ctx['pos'], 'insert': ctx['prefix'].upper()}]

    editor = CodeMirror(key_bindings={'Mod-Enter': upper})
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('hello')
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: editor.value == 'HELLO', page)
    assert received == [dict(text='hello', prefix='hello', pos=5, selections=[{'anchor': 5, 'head': 5}])]


@pytest.mark.parametrize('code', ['target.code = source.value', 'target.setv({code: source.value})'])
def test_codeeditor_legacy_callback(page, code):
    editor = CodeEditor()
    source = pn.widgets.TextInput(label='Expression')
    source.jslink(editor, code={'value': code})
    editor.jscallback(value="source.editor.dom.setAttribute('data-code', source.code)")
    serve_component(page, pn.Column(source, editor))
    field = page.locator('input').first
    field.fill('x = 1')
    field.press('Enter')
    expect(page.locator('.cm-content')).to_have_text('x = 1')
    expect(page.locator('.cm-editor')).to_have_attribute('data-code', 'x = 1')
    wait_until(lambda: editor.value == 'x = 1', page)


def test_codeeditor_disabled_before_render(page):
    requests = []
    page.route('**/codemirror.bundle.js*', lambda route: requests.append(route))
    editor = CodeEditor()
    lock = pn.widgets.Checkbox(label='Lock')
    lock.jslink(editor, code={'value': 'target.disabled = source.active'})
    show = pn.widgets.Button(label='Show editor')
    layout = pn.Column(lock, show)
    show.on_click(lambda event: layout.append(editor))
    serve_component(page, layout)
    page.get_by_role('button', name='Show editor').click()
    wait_until(lambda: bool(requests), page)
    page.get_by_role('checkbox').check()
    wait_until(lambda: editor.disabled and editor.readonly, page)
    requests.pop().continue_()
    expect(page.locator('.cm-content')).to_have_attribute('contenteditable', 'false')


def test_codeeditor_legacy_disabled_callback(page):
    editor = CodeEditor(readonly=True)
    lock = pn.widgets.Checkbox(value=True, label='Lock')
    lock.jslink(editor, code={'value': 'target.disabled = source.active'})
    serve_component(page, pn.Column(lock, editor))
    content = page.locator('.cm-content')
    expect(content).to_have_attribute('contenteditable', 'false')
    page.get_by_role('checkbox').uncheck()
    expect(content).to_have_attribute('contenteditable', 'true')
    wait_until(lambda: not editor.disabled and not editor.readonly, page)
    page.get_by_role('checkbox').check()
    expect(content).to_have_attribute('contenteditable', 'false')
    wait_until(lambda: editor.disabled and editor.readonly, page)


def test_extension_and_jscallback(page, tmp_path):
    path = tmp_path / 'test.js'
    path.write_text('''export default modules => {
      const {EditorView} = modules['@codemirror/view']
      const {StateField} = modules['@codemirror/state']
      const {tags} = modules['@lezer/highlight']
      return [StateField.define({create: () => tags.keyword, update: v => v}),
        EditorView.contentAttributes.of({'data-custom': 'enabled'})]
    }''')
    CodeMirror.register_extension_module('test', path)
    try:
        editor = CodeMirror(extensions=['test'])
        editor.jscallback(value="source.editor.dom.setAttribute('data-size', source.editor.state.doc.length)")
        serve_component(page, editor)
        content = page.locator('.cm-content')
        expect(content).to_have_attribute('data-custom', 'enabled')
        content.click()
        page.keyboard.type('abc')
        expect(page.locator('.cm-editor')).to_have_attribute('data-size', '3')
    finally:
        CodeMirror.unregister_extension_module('test')


@pytest.mark.parametrize('mode', ['side-by-side', 'unified'])
def test_diff(page, mode):
    editor = CodeMirrorDiff(original='zero\ntwo', value='one\ntwo', mode=mode)
    serve_component(page, editor)
    expect(page.locator('.cm-editor')).to_have_count(2 if mode == 'side-by-side' else 1)
    expect(page.get_by_text('zero', exact=True).first).to_be_visible()
    page.locator('.cm-content').last.locator('.cm-line').last.click()
    page.keyboard.press('End')
    page.keyboard.type('!')
    wait_until(lambda: editor.value == 'one\ntwo!', page)
    assert editor.original == 'zero\ntwo'


def test_multiple_views_hidden_tab_and_cleanup(page):
    editor = CodeMirror(value='start')
    tabs = pn.Tabs(('First', 'Read first'), ('Second', editor))
    remove = pn.widgets.Button(label='Remove')
    layout = pn.Column(editor, tabs, remove)
    remove.on_click(lambda event: layout.remove(tabs))
    serve_component(page, layout)
    content = page.locator('.cm-content')
    expect(content.first).to_be_visible()
    content.first.click()
    page.keyboard.type('!')
    wait_until(lambda: editor.value == 'start!', page)
    page.get_by_text('Second', exact=True).click()
    expect(content.last).to_be_visible()
    expect(content).to_have_count(2)
    expect(content.last).to_have_text('start!')
    page.evaluate('window.removed = [...Bokeh.documents[0].all_models].find(m => m.editor).editor')
    page.get_by_role('button', name='Remove').click()
    expect(content).to_have_count(1)
    page.wait_for_function('window.removed.destroyed')
    content.click()
    page.keyboard.type('?')
    wait_until(lambda: editor.value == 'start!?', page)


@pytest.mark.parametrize('keymap', ['vim', 'emacs'])
def test_lazy_bindings_and_filename(page, keymap):
    urls = []
    page.on('request', lambda r: urls.append(r.url))
    editor = CodeMirror(filename='main.rs', value='fn main() {}')
    button = pn.widgets.Button(label='Switch')
    button.on_click(lambda event: setattr(editor, 'keymap', keymap))
    serve_component(page, pn.Column(editor, button))
    expect(page.locator('.cm-keyword').first).to_have_text('fn')
    wait_until(lambda: editor.language == 'rust', page)
    expect(page.locator(f'.cm-{keymap}Mode')).to_have_count(0)
    assert [url.split('/')[-1] for url in urls if '/chunks/' in url] == ['lang-rust.js']
    urls.clear()
    button = page.get_by_role('button', name='Switch')
    button.click()
    expect(page.locator(f'.cm-{keymap}Mode')).to_be_visible()
    assert [url.split('/')[-1] for url in urls if '/chunks/' in url] == [f'{keymap}.js']
    page.locator('.cm-content').focus()
    if keymap == 'vim':
        page.keyboard.press('i')
    else:
        page.keyboard.press('End')
        page.keyboard.press('Control+a')
    page.keyboard.type('X')
    wait_until(lambda: editor.value == 'Xfn main() {}' and editor.selections[0]['head'] == 1, page)
    if keymap == 'vim':
        page.keyboard.press('Escape')
        wait_until(lambda: editor.selections[0]['head'] == 0, page)
    else:
        # Ctrl+A and Ctrl+E alone also work in the default macOS keymap.
        page.keyboard.press('Control+Space')
        page.keyboard.press('Control+e')
        wait_until(lambda: editor.selections == [{'anchor': 1, 'head': len(editor.value)}], page)


def test_failed_lazy_imports(page, check_page):
    editor = CodeMirror(value=' fn main() {}')
    load = pn.widgets.Checkbox(label='Load')
    load.jslink(editor, code={'value': """
        target.data.language = source.active ? 'rust' : 'text'
        target.data.keymap = source.active ? 'vim' : 'default'
    """})
    serve_component(page, pn.Column(editor, load))
    page.locator('.cm-content').wait_for()
    page.route('**/chunks/*.js', lambda route: route.fulfill(content_type='application/javascript', body='throw Error("missing chunk")'))
    checkbox = page.get_by_role('checkbox')
    checkbox.check()
    wait_until(lambda: len(check_page) >= 2, page)
    assert any('language' in error and 'missing chunk' in error for error in check_page)
    assert any('keymap' in error and 'missing chunk' in error for error in check_page)
    check_page.clear()
    page.locator('.cm-content').focus()
    page.keyboard.type('x')
    wait_until(lambda: editor.value == 'x fn main() {}', page)

    page.unroute('**/chunks/*.js')
    checkbox.uncheck()
    checkbox.check()
    expect(page.locator('.cm-keyword').first).to_have_text('fn')
    expect(page.locator('.cm-vimMode')).to_be_visible()


def test_inline_offline(page, tmp_path):
    target = tmp_path / 'offline.html'
    CodeMirror(value='fn main() {}', language='rust', keymap='vim').save(str(target), resources='inline')
    page.context.set_offline(True)
    page.goto(target.as_uri())
    expect(page.locator('.cm-keyword').first).to_have_text('fn', timeout=15000)
    expect(page.locator('.cm-vimMode')).to_be_visible()


def move_button(editor):
    first = pn.Column(editor)
    second = pn.Column(css_classes=['destination'])
    move = pn.widgets.Button(label='Move')

    def relocate(event):
        first.clear()
        second.append(editor)

    move.on_click(relocate)
    return pn.Column(first, second, move)


@pytest.mark.parametrize('clear', [True, False])
def test_move_preserves_draft(page, clear):
    editor = CodeEditor(value='original', on_keyup=False)
    serve_component(page, move_button(editor))
    page.locator('.cm-content').focus()
    page.keyboard.press('End')
    page.keyboard.type('!')
    wait_until(lambda: editor.value_input == 'original!', page)
    if clear:
        page.keyboard.press('ControlOrMeta+a')
        page.keyboard.press('Backspace')
        wait_until(lambda: editor.value_input == '', page)
    # Trigger the move without blurring the editor, which would commit the draft.
    page.get_by_role('button', name='Move').evaluate('button => button.click()')
    content = page.locator('.destination .cm-content')
    expect(content).to_have_text('' if clear else 'original!')
    assert editor.value == 'original'
    content.focus()
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: editor.value == ('' if clear else 'original!'), page)


def test_live_views_share_draft_and_commands(page):
    editor = CodeEditor(value='a', on_keyup=False)
    edit = pn.widgets.Button(label='Append')
    edit.on_click(lambda event: editor.replace('c', start=(0, 2), end=(0, 2)))
    layout = pn.Column(editor, pn.Column(editor), edit)
    serve_component(page, layout)
    content = page.locator('.cm-content')
    expect(content).to_have_count(2)
    content.first.click()
    page.keyboard.type('b')
    expect(content.last).to_have_text('ab')
    wait_until(lambda: editor.value_input == 'ab', page)
    assert editor.value == 'a'
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: editor.value == 'ab', page)
    page.get_by_role('button', name='Append').click()
    wait_until(lambda: editor.value == 'abc', page)
    expect(content.first).to_have_text('abc')
    expect(content.last).to_have_text('abc')
    content.first.focus()
    page.keyboard.press('ControlOrMeta+z')
    wait_until(lambda: editor.value_input == 'ab', page)
    expect(content.last).to_have_text('ab')


def test_manual_completion_in_plain_text(page):
    editor = CodeEditor(value='revenue rev')
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.press('End')
    page.keyboard.press('Control+Space')
    expect(page.locator('.cm-tooltip-autocomplete')).to_contain_text('revenue')
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'revenue revenue', page)


@pytest.mark.parametrize('name', ['c_cpp', 'golang', 'glsl', 'objectivec', 'pgsql', 'sqlserver', 'sh'])
def test_ace_language_aliases(page, name):
    serve_component(page, CodeEditor(language=name, value='return 0'))
    page.locator('.cm-content').wait_for()
    page.wait_for_function("""async () => {
        const model = Object.values(Bokeh.index)[0].model
        const {activeLanguage} = await model.compiled_module
        return model.editor.state.facet(activeLanguage) != null
    }""", timeout=5000)


def test_unknown_language(page):
    messages, _ = serve_component(page, CodeEditor(value='plain text', language='nonexistent'))
    expect(page.locator('.cm-content')).to_have_text('plain text')
    assert any('nonexistent' in m.text and 'plain text' in m.text for m in messages if m.type == 'warning')


@pytest.mark.parametrize('language', ['py', 'Python', 'ace/mode/python'])
def test_python_keyword_aliases(page, language):
    serve_component(page, CodeEditor(language=language, completions=['custom']))
    page.locator('.cm-content').focus()
    page.keyboard.type('imp')
    expect(page.get_by_role('option')).to_have_text('importkeyword')


def test_empty_refresh_dismisses_suggestions(page):
    responses = iter([['alpha'], [], ['again']])
    serve_component(page, CodeEditor(completions=lambda prefix: next(responses)))
    page.locator('.cm-content').press('a')
    popup = page.locator('.cm-suggestions')
    expect(popup).to_have_text('alpha')
    page.keyboard.press('Control+Space')
    expect(popup).to_have_count(0)
    page.keyboard.press('Control+Space')
    expect(popup).to_have_text('again')


def test_keyword_deduplication(page):
    editor = CodeEditor(language='python', completions=[{'value': 'in', 'meta': 'custom'}, 'index'])
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('in')
    expect(page.get_by_role('option')).to_have_text(['incustom', 'index'])


def test_exact_keyword_allows_newline(page):
    editor = CodeEditor(language='python', completions=['in'])
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('in')
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'in\n', page)


def test_readonly_manual_completion(page):
    calls = []
    editor = CodeEditor(readonly=True, completions=lambda word: calls.append(word) or ['index'])
    check = pn.widgets.Button(label='Check')
    check.on_click(lambda event: setattr(check, 'label', 'Done'))
    serve_component(page, pn.Column(editor, check))
    page.locator('.cm-content').focus()
    page.keyboard.press('Control+Space')
    page.get_by_role('button', name='Check').click()
    expect(page.get_by_role('button', name='Done')).to_be_visible()
    assert calls == []
    expect(page.locator('.cm-suggestions')).to_have_count(0)


def test_escape_closes_suggestions_before_blur(page):
    editor = CodeEditor(completions=['index'], keyboard_accessible=True)
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.click()
    page.keyboard.type('i')
    expect(page.locator('.cm-suggestions')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.cm-suggestions')).to_have_count(0)
    expect(content).to_be_focused()
    page.keyboard.press('Escape')
    expect(content).not_to_be_focused()


def test_keyword_prefix_still_queries_python(page):
    calls = []

    def complete(word):
        calls.append(word)
        return ['index'] if word == 'in' else []

    serve_component(page, CodeEditor(language='python', completions=complete))
    page.locator('.cm-content').click()
    page.keyboard.type('in')
    expect(page.locator('.cm-suggestions')).to_contain_text('index')
    assert calls[-1] == 'in'
    page.keyboard.press('Enter')
    expect(page.locator('.cm-content')).to_have_text('index')


def test_failed_completion_retries_next_prefix(page, check_page):
    def complete(word):
        if word == 'g':
            raise RuntimeError('No suggestions yet')
        return ['growth']

    serve_component(page, CodeEditor(completions=complete))
    page.locator('.cm-content').click()
    page.keyboard.type('gro')
    expect(page.locator('.cm-suggestions')).to_contain_text('growth')
    check_page[:] = [error for error in check_page if "RuntimeError('No suggestions yet')" not in error]


def test_marker_updates_preserve_suggestions(page):
    editor = CodeEditor(completions=['revenue'])

    def update(event):
        editor.markers = [{'start_row': 0, 'class': 'row-' + event.new}]
        editor.annotations = [{'row': 0, 'text': event.new}]

    editor.param.watch(update, 'value')
    serve_component(page, editor)
    page.locator('.cm-content').click()
    page.keyboard.type('rev')
    expect(page.locator('.row-rev')).to_be_visible()
    expect(page.locator('.cm-suggestions')).to_be_visible()
    page.keyboard.press('Enter')
    expect(page.locator('.cm-content')).to_have_text('revenue')


def test_escape_dismisses_popup_before_leaving_editor(page):
    editor = CodeMirror(completion_source=lambda ctx: [{'label': 'index'}])
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.click()
    for key, selector in [('ControlOrMeta+f', '.cm-search'), ('Control+Space', '.cm-tooltip-autocomplete')]:
        page.keyboard.press(key)
        expect(page.locator(selector)).to_be_visible()
        page.keyboard.press('Escape')
        expect(page.locator(selector)).not_to_be_visible()
        expect(content).to_be_focused()
    page.keyboard.press('Escape')
    expect(content).not_to_be_focused()


@pytest.mark.parametrize('param', ['disabled', 'readonly'])
def test_static_readonly_alias(page, tmp_path, param):
    editor = CodeEditor(readonly=True)
    lock = pn.widgets.Checkbox(value=True, label='Lock')
    lock.jslink(editor, value=param)
    path = tmp_path / 'lock.html'
    pn.Column(lock, editor).save(str(path), resources='inline')
    page.context.set_offline(True)
    page.goto(path.as_uri())
    content = page.locator('.cm-content')
    expect(content).to_have_attribute('contenteditable', 'false')
    page.get_by_role('checkbox').uncheck()
    expect(content).to_have_attribute('contenteditable', 'true')
    page.get_by_role('checkbox').check()
    expect(content).to_have_attribute('contenteditable', 'false')


def test_ace_key_aliases(page):
    events = []
    editor = CodeEditor(run_key='Ctrl-Return|Ctrl-Down|ctrl-esc', format_key='ctrl-enter|Ctrl-Del')
    editor.param.watch(lambda e: events.append(e.name), ['run', 'format'])
    serve_component(page, editor)
    page.locator('.cm-content').focus()
    for key in ['Enter', 'ArrowDown', 'Escape', 'Delete']:
        page.keyboard.press('Control+' + key)
    wait_until(lambda: events == ['run', 'run', 'run', 'format'], page)


def test_clear_ace_shortcuts(page):
    editor = CodeEditor(run_key='r', format_key='f')
    clear = pn.widgets.Button(label='Clear shortcuts')
    clear.on_click(lambda event: editor.param.update(run_key='', format_key='', label='Cleared'))
    events = []
    editor.param.watch(lambda e: events.append(e.name), ['run', 'format'])
    serve_component(page, pn.Column(editor, clear))
    page.locator('.cm-content').focus()
    page.keyboard.type('rf')
    wait_until(lambda: events == ['run', 'format'], page)
    page.get_by_role('button', name='Clear shortcuts').click()
    page.get_by_role('textbox', name='Cleared').focus(timeout=3000)
    page.keyboard.type('rf')
    wait_until(lambda: editor.value == 'rf', page)
    assert events == ['run', 'format']


def test_spaced_shortcuts(page):
    events = []
    editor = CodeEditor(run_key='Ctrl-Enter | Command-Enter', format_key='Ctrl-Q Ctrl-F | Ctrl-F3')
    editor.param.watch(lambda e: events.append(e.name), ['run', 'format'])
    serve_component(page, editor)
    page.locator('.cm-content').press('Control+Enter')
    page.keyboard.press('Control+F3')
    page.keyboard.press('Control+q')
    page.keyboard.press('Control+f')
    wait_until(lambda: events == ['run', 'format', 'format'], page)


def test_stretch_height_default_width(page):
    editor = CodeEditor(sizing_mode='stretch_height')
    serve_component(page, pn.Row(editor, height=200, width=600))
    expect(page.locator('.cm-editor')).to_have_css('width', '300px')


@pytest.mark.parametrize('language', ['javascript', 'text'])
def test_language_override_survives_move(page, language):
    editor = CodeEditor(filename='example.py', value='const a = 1\ndef f(): pass')
    layout = move_button(editor)
    override = pn.widgets.Button(label='Override')
    override.on_click(lambda event: setattr(editor, 'language', language))
    rename = pn.widgets.Button(label='Rename')
    rename.on_click(lambda event: setattr(editor, 'filename', 'other.py'))
    layout.extend([override, rename])
    serve_component(page, layout)
    wait_until(lambda: editor.language == 'python', page)
    page.get_by_role('button', name='Override').click()
    keywords = ['const'] if language == 'javascript' else []
    expect(page.locator('.cm-keyword')).to_have_text(keywords)
    page.get_by_role('button', name='Move').click()
    expect(page.locator('.destination .cm-line')).to_have_text(['const a = 1', 'def f(): pass'])
    expect(page.locator('.destination .cm-keyword')).to_have_text(keywords)
    assert editor.language == language
    page.get_by_role('button', name='Rename').click()
    wait_until(lambda: editor.language == 'python', page)


def test_filename_updates_accessible_name(page):
    editor = CodeEditor(filename='old.py')
    rename = pn.widgets.Button(label='Rename')
    rename.on_click(lambda event: setattr(editor, 'filename', 'new.py'))
    serve_component(page, pn.Column(editor, rename))
    expect(page.locator('[aria-label="old.py"]')).to_have_count(2)
    page.get_by_role('button', name='Rename').click()
    expect(page.locator('[aria-label="new.py"]')).to_have_count(2)


def test_blur_preserves_untouched_crlf(page):
    changes = []
    editor = CodeEditor(value='a\r\nb', on_keyup=False)
    editor.param.watch(lambda e: changes.append(e.new), 'value')
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.click()
    expect(page.locator('.cm-editor')).to_have_class(re.compile('cm-focused'))
    content.blur()
    expect(page.locator('.cm-editor')).not_to_have_class(re.compile('cm-focused'))
    assert page.evaluate('Object.values(Bokeh.index)[0].model.data.value') == 'a\r\nb'
    assert editor.value == 'a\r\nb'
    assert changes == []


def test_negative_columns_and_filename(page):
    editor = CodeEditor(filename='example.py', value='def f(): pass', print_margin=True,
                        markers=[{'type': 'text', 'start_row': 0, 'start_column': -5, 'end_column': 3}],
                        annotations=[{'row': -1, 'column': 4, 'text': 'note'}])
    serve_component(page, editor)
    expect(page.locator('.cm-legacyMarker').first).to_have_text('def')
    expect(page.locator('.cm-keyword').first).to_have_text('def')
    guide = page.locator('.cm-content').evaluate(r'''el => {
        const style = getComputedStyle(el)
        const ctx = document.createElement('canvas').getContext('2d')
        ctx.font = style.font
        return parseFloat(style.backgroundImage.match(/[\d.]+px/)[0]) / ctx.measureText('0').width
    }''')
    assert guide == pytest.approx(80, abs=1)
    wait_until(lambda: editor.language == 'python', page)


def test_transaction_undo_in_first_view(page):
    editor = CodeMirror(value='abc')
    edit = pn.widgets.Button(label='Insert')
    edit.on_click(lambda e: editor.apply_changes(iter([{'from': 1, 'insert': '!'}])))
    serve_component(page, pn.Column(editor, pn.Column(editor), edit))
    content = page.locator('.cm-content')
    expect(content).to_have_count(2)
    page.get_by_role('button', name='Insert').click()
    expect(content).to_have_text(['a!bc', 'a!bc'])
    content.first.focus()
    page.keyboard.press('ControlOrMeta+z')
    wait_until(lambda: editor.value == 'abc', page)
    expect(content).to_have_text(['abc', 'abc'])


def test_invalid_transaction_is_ignored_as_a_whole(page):
    changes = iter([[{'from': 0, 'insert': 'x'}, {'from': 4}], [{'from': 2}, {'from': 0, 'insert': 'x'}], [42], [{'from': 0, 'insert': '!'}]])
    editor = CodeMirror(value='abc', key_bindings={'Mod-k': lambda ctx: next(changes)})
    edit = pn.widgets.Button(label='Edit')
    edit.on_click(lambda e: editor.apply_changes([{'from': 2, 'to': 4}]))
    messages, _ = serve_component(page, pn.Column(editor, edit))
    page.get_by_role('button', name='Edit').click()
    page.locator('.cm-content').focus()
    for count in range(1, 5):
        wait_until(lambda count=count: sum('Invalid change' in m.text for m in messages) == count, page)
        page.keyboard.press('ControlOrMeta+k')
    wait_until(lambda: editor.value == '!abc', page)


def test_value_keeps_offsets_and_clamps_selections(page):
    marks = [{'from': 1, 'to': 3, 'class': 'term'}]
    ranges = [{'anchor': 0, 'head': 2}, {'anchor': 5, 'head': 5}]
    editor = CodeMirror(value='abcdef', decorations=marks, selections=ranges)
    replace = pn.widgets.Button(label='Replace')
    replace.on_click(lambda e: setattr(editor, 'value', 'new text'))
    clamp = pn.widgets.Button(label='Clamp')
    clamp.on_click(lambda e: setattr(editor, 'selections', [{'anchor': 90}]))
    serve_component(page, pn.Column(editor, replace, clamp))
    page.get_by_role('button', name='Replace').click()
    expect(page.locator('.term')).to_have_text('ew')
    expect(page.locator('.cm-cursor')).to_have_count(2)
    assert editor.decorations == marks and editor.selections == ranges
    for _ in range(2):
        page.get_by_role('button', name='Clamp').click()
        wait_until(lambda: editor.selections == [{'anchor': 8, 'head': 8}], page)


def test_diff_options_and_rebuild(page):
    editor = CodeMirrorDiff(original='base', value='candidate')
    toggle = pn.widgets.Button(label='Configure')
    toggle.on_click(lambda e: editor.param.update(line_wrapping=True, line_numbers=False, folding=False, indent=2, highlight_active_line=False))
    switch = pn.widgets.Button(label='Switch')
    switch.on_click(lambda e: editor.param.update(original='updated', mode='unified'))
    serve_component(page, pn.Column(editor, toggle, switch))
    content = page.locator('.cm-content')
    expect(content).to_have_count(2)
    page.get_by_role('button', name='Configure').click()
    expect(page.locator('.cm-lineNumbers, .cm-foldGutter, .cm-activeLine')).to_have_count(0)
    for pane in content.all():
        expect(pane).to_have_class(re.compile('cm-lineWrapping'))
        expect(pane).to_have_attribute('tabindex', '-1')
        expect(pane).to_have_css('tab-size', '2')
    page.get_by_role('button', name='Switch').click()
    expect(content).to_have_count(1)
    expect(page.get_by_text('updated', exact=True).first).to_be_visible()
    content.locator('.cm-line').last.click()
    page.keyboard.press('End')
    page.keyboard.type('!')
    wait_until(lambda: editor.value == 'candidate!', page)


def test_diff_rebuild_reuses_styles(page):
    editor = CodeMirrorDiff(original='base', value='candidate')
    replace = pn.widgets.Button(label='Replace')
    replace.on_click(lambda e: editor.param.update(original='updated', rulers=[72]))
    serve_component(page, pn.Column(editor, replace))
    original = page.locator('.cm-content').first
    expect(original).to_have_text('base')

    def rules():
        return original.evaluate('''el => {
            const root = el.getRootNode()
            return [...root.styleSheets, ...root.adoptedStyleSheets].reduce((n, sheet) => n + sheet.cssRules.length, 0)
        }''')

    before = rules()
    page.get_by_role('button', name='Replace').click()
    expect(original).to_have_text('updated')
    expect(original).to_have_css('background-image', re.compile('linear-gradient'))
    assert rules() == before


def test_disabled_features(page):
    editor = CodeMirror(value='()', selections=[{'anchor': 1}, {'anchor': 2}], multiple_selections=False,
                        bracket_matching=False, close_brackets=False, search=False)
    serve_component(page, editor)
    content = page.locator('.cm-content')
    content.focus()
    expect(page.locator('.cm-cursor')).to_have_count(1)
    expect(page.locator('.cm-matchingBracket')).to_have_count(0)
    page.keyboard.press('ControlOrMeta+f')
    page.keyboard.type('(')
    expect(page.locator('.cm-search')).to_have_count(0)
    wait_until(lambda: editor.value == '(()', page)


def test_vim_navigation_when_disabled(page):
    editor = CodeMirror(value='first\nsecond', keymap='vim', disabled=True)
    serve_component(page, editor)
    expect(page.locator('.cm-vimMode')).to_be_visible()
    page.locator('.cm-content').focus()
    page.keyboard.press('j')
    wait_until(lambda: editor.selections[0]['head'] == 6, page)
    expect(page.locator('.cm-readonly')).to_have_count(0)


def test_extension_failure_does_not_reload_working_module(page, tmp_path, check_page):
    good = tmp_path / 'good.js'
    good.write_text('''window.imports = (window.imports ?? 0) + 1
    export default modules => modules['@codemirror/view'].EditorView.contentAttributes.of({'data-ok': 'yes'})''')
    bad = tmp_path / 'bad.js'
    bad.write_text('throw new Error("bad extension")')
    CodeMirror.register_extension_module('good', good)
    CodeMirror.register_extension_module('bad', bad)
    try:
        editor = CodeMirror(extensions=['good'])
        add = pn.widgets.Button(label='Add')
        add.on_click(lambda e: setattr(editor, 'extensions', ['bad', 'good']))
        serve_component(page, pn.Column(editor, add))
        content = page.locator('.cm-content')
        expect(content).to_have_attribute('data-ok', 'yes')
        page.get_by_role('button', name='Add').click()
        wait_until(lambda: bool(check_page), page)
        error, = check_page
        assert 'bad extension' in error
        check_page.clear()
        expect(content).to_have_attribute('data-ok', 'yes')
        assert page.evaluate('window.imports') == 1
    finally:
        CodeMirror.unregister_extension_module('good')
        CodeMirror.unregister_extension_module('bad')


def test_ace_token_colors_and_markdown(page):
    editor = CodeEditor(value='def scale(x): return x + 23', language='python')
    markdown = CodeEditor(value='**bold** and *italic*', language='markdown')
    serve_component(page, pn.Column(editor, markdown))
    expect(page.get_by_text('23', exact=True)).to_have_css('color', 'rgb(0, 92, 197)')
    expect(page.get_by_text('scale', exact=True)).to_have_css('color', 'rgb(111, 66, 193)')
    expect(page.get_by_text('**bold**', exact=True)).to_have_css('font-weight', '700')
    expect(page.get_by_text('*italic*', exact=True)).to_have_css('font-style', 'italic')


@pytest.mark.parametrize('cls', [CodeMirror, CodeMirrorDiff, CodeEditor])
def test_completions_follow_panel_dark_theme(page, cls):
    with pn.config.set(theme='dark'):
        if cls is CodeEditor:
            editor = cls(code_theme='github', completions=['alpha'])
        else:
            editor = cls(completion_source=lambda ctx: [{'label': 'alpha', 'info': 'First'}])
        serve_component(page, editor)
        expect(page.locator('.cm-editor').last).to_have_css('background-color', 'rgb(13, 17, 23)')
        page.locator('.cm-content').last.press('a')
        popup = page.locator('.cm-suggestions' if cls is CodeEditor else '.cm-tooltip-autocomplete')
        expect(popup).to_contain_text('alpha')
        # The overlay follows Panel's dark background, not the GitHub code palette.
        expect(popup).to_have_css('background-color', 'rgb(33, 37, 41)')
        if cls is not CodeEditor:
            expect(page.locator('.cm-completionInfo')).to_have_css('background-color', 'rgb(33, 37, 41)')


def test_dark_theme_allows_light_override(page):
    with pn.config.set(theme='dark'):
        editor = CodeMirror()
        light = pn.widgets.Button(label='Light')
        light.on_click(lambda event: setattr(editor, 'styles', {'color-scheme': 'light'}))
        serve_component(page, pn.Column(editor, light))
        pane = page.locator('.cm-editor')
        expect(pane).to_have_css('background-color', 'rgb(13, 17, 23)')
        page.get_by_role('button', name='Light').click()
        expect(pane).to_have_css('background-color', 'rgb(246, 248, 250)')
        expect(pane).not_to_have_class(re.compile('cm-dark'))


def test_editor_gallery(page, panel_ui):
    editor = panel_ui.CodeMirror(label='Orders query', value='SELECT id', language='sql')
    mode = panel_ui.RadioButtonGroup(options={'Side by side': 'side-by-side', 'Unified': 'unified'})
    diff = panel_ui.CodeMirrorDiff(original='SELECT region', value=editor.param.value, language='sql', mode=mode.param.value)
    code = panel_ui.CodeEditor(value='return 0', language='python', code_theme='github')
    serve_component(page, panel_ui.Page(main=[editor, code, mode, diff]))
    editors = page.locator('.cm-editor')
    expect(editors).to_have_count(4)
    for background in ['rgb(246, 248, 250)', 'rgb(13, 17, 23)']:
        if background == 'rgb(13, 17, 23)':
            page.get_by_role('button', name='Toggle theme').click()
        for pane in editors.all():
            expect(pane.locator('.cm-keyword').first).to_be_visible()
            expect(pane).to_have_css('background-color', background)
    page.get_by_text('Unified', exact=True).click()
    expect(editors).to_have_count(3)
    page.get_by_role('textbox', name='Orders query').press('ControlOrMeta+f')
    panel = page.locator('.cm-panels')
    expect(panel).to_have_css('background-color', 'rgb(18, 18, 18)')
    page.get_by_role('button', name='Toggle theme').click()
    expect(panel).to_have_css('background-color', 'rgb(255, 255, 255)')


def test_theme_follows_page_toggle(page, panel_ui):
    with pn.config.set(theme='dark'):
        serve_component(page, panel_ui.Page(dark_theme=True, main=[CodeMirror()]))
        pane = page.locator('.cm-editor')
        expect(pane).to_have_css('background-color', 'rgb(13, 17, 23)')
        page.get_by_role('button', name='Toggle theme').click()
        expect(pane).to_have_css('background-color', 'rgb(246, 248, 250)')


def test_dark_default_inherits_container_scheme(page):
    with pn.config.set(theme='dark'):
        container = pn.Column(CodeMirror(), styles={'color-scheme': 'light'})
        reset = pn.widgets.Button(label='Reset')
        reset.on_click(lambda event: setattr(container, 'styles', {'color-scheme': 'normal'}))
        serve_component(page, pn.Column(container, reset))
        pane = page.locator('.cm-editor')
        expect(pane).to_have_css('background-color', 'rgb(246, 248, 250)')
        page.get_by_role('button', name='Reset').click()
        expect(pane).to_have_css('background-color', 'rgb(13, 17, 23)')


@pytest.mark.parametrize('background', ['color(srgb 0.96 0.97 0.98)', 'oklch(95% 0.02 240)'])
def test_light_css_color_is_not_dark(page, background):
    editor = CodeMirror(stylesheets=[f'.cm-editor {{background-color: {background} !important}}'])
    serve_component(page, editor)
    pane = page.locator('.cm-editor')
    expect(pane).to_have_css('background-color', re.compile(r'^(color|oklch)\('))
    expect(pane).not_to_have_class(re.compile('cm-dark'))


@pytest.mark.parametrize('background', ['', 'unknown', 'rgb(0 0 0 invalid)'])
def test_unreadable_background_does_not_enable_dark_theme(page, background):
    serve_component(page, CodeMirror())
    dark = page.locator('.cm-editor').evaluate('''(pane, backgroundColor) => {
      const original = window.getComputedStyle
      try {
        window.getComputedStyle = el => el === pane ? {backgroundColor} : original(el)
        pane.dispatchEvent(new Event('transitionend', {bubbles: true}))
        return pane.classList.contains('cm-dark')
      } finally {
        window.getComputedStyle = original
      }
    }''', background)
    assert not dark


def test_transparent_background_clears_dark_theme(page):
    editor = CodeMirror(stylesheets=['.cm-editor {background-color: oklch(20% 0.01 240) !important}'])
    clear = pn.widgets.Button(label='Clear')
    clear.on_click(lambda event: setattr(editor, 'stylesheets', ['.cm-editor {background-color: transparent !important}']))
    serve_component(page, pn.Column(editor, clear))
    pane = page.locator('.cm-editor')
    expect(pane).to_have_class(re.compile('cm-dark'))
    page.get_by_role('button', name='Clear').click()
    expect(pane).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
    expect(pane).not_to_have_class(re.compile('cm-dark'))


def test_transparent_background_is_not_dark(page):
    editor = CodeMirror(stylesheets=['.cm-editor {background-color: transparent !important}'])
    serve_component(page, editor)
    expect(page.locator('.cm-editor')).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
    assert page.locator('.cm-dark').count() == 0
