import pytest

import panel as pn

from panel.tests.util import serve_component, wait_until
from panel.widgets import CodeEditor, CodeMirror, CodeMirrorDiff

pytest.importorskip('playwright')
from playwright.sync_api import expect

pytestmark = pytest.mark.ui


def _metrics(editor, selector):
    return editor.evaluate('''(editor, selector) => {
      const box = editor.getBoundingClientRect()
      const lines = [...editor.querySelectorAll(selector)].map(line => line.getBoundingClientRect())
      const first = editor.querySelector(selector)
      const text = document.createRange()
      text.selectNodeContents(first)
      const style = getComputedStyle(first)
      return {
        font: style.fontFamily, size: style.fontSize, height: lines[0].height,
        top: lines[0].top - box.top, x: text.getBoundingClientRect().left - box.left,
        visible: lines.filter(line => line.top >= box.top && line.bottom <= box.bottom).length,
      }
    }''', selector)


@pytest.mark.parametrize('marked', [False, True])
@pytest.mark.parametrize('count', [9, 99, 1000])
def test_codeeditor_matches_ace(page, count, marked):
    """Fixed-height apps should show the same rows and start code at the same column."""
    options = dict(value='\n'.join(['value = 1'] * count), width=400, height=168, language='python',
                   markers=[{'start_row': 2, 'gutter_class': 'changed'}] if marked else [])
    with pn.config.set():
        pn.extension('codeeditor')
        serve_component(page, CodeEditor(**options))
    cm = page.locator('.cm-editor')
    expect(cm.locator('.cm-line').first).to_be_visible()
    metrics = _metrics(cm, '.cm-line')
    assert metrics['font'] == 'monospace'
    assert metrics['size'] == '12px'
    assert metrics['top'] == 0
    assert metrics['visible'] == min(count, int(168 / metrics['height']))
    assert metrics['x'] == pytest.approx(45 if count == 9 else 52, abs=2)
    if count == 1000:
        cm.locator('.cm-content').press('ControlOrMeta+End')
        expect(cm.locator('.cm-lineNumbers')).to_contain_text('1000')
        wait_until(lambda: abs(cm.locator('.cm-gutters').bounding_box()['width'] - 62) <= 2, page)


@pytest.mark.parametrize('cls, theme', [(CodeEditor, None), (CodeMirror, 'default')])
def test_dark_editor_controls(page, cls, theme):
    page.emulate_media(color_scheme='light')
    with pn.config.set(theme='dark'):
        serve_component(page, cls(code_theme=theme))
        page.locator('.cm-content').press('ControlOrMeta+f')
        expect(page.locator('.cm-search input[type=checkbox]').first).to_have_css('color-scheme', 'dark')
        expect(page.locator('.cm-overlay')).to_have_css('color-scheme', 'dark')


def test_diagnostic_spacing(page):
    annotations = [dict(row=0, column=0, text=kind, type=kind) for kind in ('error', 'warning')]
    serve_component(page, CodeEditor(value='bad', annotations=annotations, styles={'--cm-font-size': '24px'}))
    marker = page.locator('.cm-gutter-lint .cm-lint-marker').first
    expect(marker).to_be_visible()
    assert marker.bounding_box()['width'] < 19
    marker.hover()
    items = page.locator('.cm-tooltip-lint .cm-diagnostic')
    expect(items).to_have_count(2)
    first, second = [item.bounding_box() for item in items.all()]
    assert second['y'] > first['y'] + first['height']


def test_editor_font_overrides(page):
    serve_component(page, pn.Column(
        CodeEditor(styles={'--cm-font-size': '16px', '--cm-font-family': 'Courier, monospace'}),
        CodeEditor(stylesheets=['.cm-editor { --cm-font-size: 15px; }']),
        CodeMirror(), CodeMirrorDiff(),
    ))
    lines = page.locator('.cm-line')
    expect(lines.first).to_have_css('font-family', 'Courier, monospace')
    for i, size in enumerate(['16px', '15px', '14px', '14px', '14px']):
        expect(lines.nth(i)).to_have_css('font-size', size)


def test_search_layout_on_narrow_editor(page):
    editor = CodeEditor(width=300, theme='monokai', styles={'--panel-primary-color': '#8040aa'})
    serve_component(page, editor)
    page.locator('.cm-content').press('ControlOrMeta+f')
    search = page.locator('.cm-search')
    field = search.get_by_label('Find')
    expect(field).to_be_focused()
    expect(field).to_have_css('outline-color', 'rgb(128, 64, 170)')
    expect(page.locator('.cm-panels')).to_have_css('background-color', 'rgb(255, 255, 255)')
    assert search.evaluate('''el => {
      const box = el.getBoundingClientRect()
      const controls = [...el.querySelectorAll('input, button, label')].map(c => c.getBoundingClientRect())
      return controls.every(c => c.left >= box.left && c.right <= box.right && c.bottom <= box.bottom)
    }''')
    assert field.bounding_box()['width'] == search.get_by_label('Replace').bounding_box()['width']
    assert field.bounding_box()['y'] == search.get_by_role('button', name='next').bounding_box()['y']


def test_completion_uses_panel_colors_and_icons(page):
    options = [{'label': 'region', 'type': 'property', 'info': 'Sales territory'}]
    editor = CodeMirror(completion_source=lambda ctx: options, styles={
        '--panel-background-color': '#fcf5ff', '--panel-on-background-color': '#281732',
    })
    serve_component(page, editor)
    page.locator('.cm-content').press('r')
    for selector in ('.cm-tooltip-autocomplete', '.cm-completionInfo'):
        popup = page.locator(selector)
        expect(popup).to_have_css('background-color', 'rgb(252, 245, 255)')
        expect(popup).to_have_css('color', 'rgb(40, 23, 50)')
    expect(page.locator('.cm-completionIcon svg')).to_be_visible()
