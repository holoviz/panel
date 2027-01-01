import re
import sys
import threading

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.config import config
from panel.custom import Child, JSComponent, ReactComponent
from panel.io.document import hold
from panel.io.state import state
from panel.layout import Column
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, CodeEditor, TextInput

pytestmark = pytest.mark.ui


def test_code_editor_on_keyup(page):

    editor = CodeEditor(value="print('Hello World!')", on_keyup=True)
    serve_component(page, editor)
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)
    ace_input.click()

    page.keyboard.press("Enter")
    page.keyboard.type('print("Hello Panel!")')

    expect(page.locator(".ace_content")).to_have_text("print('Hello World!')\nprint(\"Hello Panel!\")", use_inner_text=True)
    expected = "print('Hello World!')\nprint(\"Hello Panel!\")"
    wait_until(lambda: editor.value_input == expected and editor.value == expected, page)

    # clear the editor
    editor.value = ""
    expect(page.locator(".ace_content")).to_have_text("", use_inner_text=True)
    assert editor.value == ""
    assert editor.value_input == ""

    # enter Hello UI
    ace_input.click()
    page.keyboard.type('print("Hello UI!")')
    expect(page.locator(".ace_content")).to_have_text("print(\"Hello UI!\")", use_inner_text=True)

    wait_until(lambda: editor.value == "print(\"Hello UI!\")", page)


def test_code_editor_value_update_no_selection(page):
    """Test that updating editor value programmatically doesn't select all text."""
    editor = CodeEditor(value="foo", on_keyup=True)
    serve_component(page, editor)
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)

    # Click in the editor and position cursor after 'f' (position 1)
    ace_input.click()
    page.keyboard.press('End')  # Go to end
    page.keyboard.press('ArrowLeft')  # Move left twice to be after 'f'
    page.keyboard.press('ArrowLeft')

    # Type 'X' to verify cursor position (should result in "fXoo")
    page.keyboard.type('X')
    wait_until(lambda: editor.value == "fXoo", page)

    # Update the value programmatically (simulating periodic callback)
    # This should preserve cursor position at index 2 (after "fX")
    editor.value = "fXoo bar"
    wait_until(lambda: editor.value == "fXoo bar", page)
    expect(page.locator(".ace_content")).to_have_text("fXoo bar", use_inner_text=True)

    # Type some more text - cursor should still be at position 2
    # If cursor position was preserved, typing 'Y' should give "fXYoo bar"
    # If cursor moved to end, typing 'Y' would give "fXoo barY"
    page.keyboard.type('Y')

    # Check that cursor was preserved (Y inserted at original position)
    wait_until(lambda: editor.value == "fXYoo bar", page)


def test_code_editor_value_update_cursor_to_end_when_invalid(page):
    """Test that cursor moves to end when its position becomes invalid after update."""
    editor = CodeEditor(value="line1\nline2\nline3\nline4", on_keyup=True)
    serve_component(page, editor)
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)

    # Click in the editor and position cursor on line 3
    ace_input.click()
    page.keyboard.press('End')  # Go to end of document
    page.keyboard.press('ArrowUp')  # Move up to line 3
    page.keyboard.press('Home')  # Go to start of line 3

    # Type 'X' to verify cursor position (should be at start of line 3)
    page.keyboard.type('X')
    wait_until(lambda: "Xline3" in editor.value, page)

    # Update the value programmatically to something with fewer lines
    # The cursor was on line 3 (row 2), but now there's only 1 line
    editor.value = "short"
    wait_until(lambda: editor.value == "short", page)
    expect(page.locator(".ace_content")).to_have_text("short", use_inner_text=True)

    # Type some text - cursor should now be at the end since old position is invalid
    # Typing 'Y' should give "shortY"
    page.keyboard.type('Y')

    # Check that cursor moved to end (Y appended at end)
    wait_until(lambda: editor.value == "shortY", page)


def test_code_editor_not_on_keyup(page):

    editor = CodeEditor(value="print('Hello World!')", on_keyup=False)
    serve_component(page, editor)
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)
    ace_input.click()

    page.keyboard.press("Enter")
    page.keyboard.type('print("Hello Panel!")')

    expect(page.locator(".ace_content")).to_have_text("print('Hello World!')\nprint(\"Hello Panel!\")", use_inner_text=True)
    wait_until(lambda: editor.value_input == "print('Hello World!')\nprint(\"Hello Panel!\")")
    assert editor.value == "print('Hello World!')"

    # page click outside the editor; sync the value
    page.locator("body").click()
    assert editor.value_input == "print('Hello World!')\nprint(\"Hello Panel!\")"
    wait_until(lambda: editor.value == "print('Hello World!')\nprint(\"Hello Panel!\")")

    # clear the editor
    editor.value = ""
    expect(page.locator(".ace_content")).to_have_text("", use_inner_text=True)
    assert editor.value == ""
    assert editor.value_input == ""

    # enter Hello UI
    ace_input.click()
    page.keyboard.type('print("Hello UI!")')
    expect(page.locator(".ace_content")).to_have_text("print(\"Hello UI!\")", use_inner_text=True)
    assert editor.value == ""

    ctrl_key = 'Meta' if sys.platform == 'darwin' else 'Control'
    page.keyboard.down(ctrl_key)
    page.keyboard.press("Enter")
    page.keyboard.up(ctrl_key)

    wait_until(lambda: editor.value == "print(\"Hello UI!\")", page)


def _find_ace_editor_js():
    """Return JS snippet that locates the Ace editor through shadow DOM."""
    return """
        function findAceEditor(root) {
            const elements = root.querySelectorAll('*');
            for (const el of elements) {
                if (el.shadowRoot) {
                    const ed = el.shadowRoot.querySelector('.ace_editor');
                    if (ed && ed.env && ed.env.editor) return ed.env.editor;
                    const nested = findAceEditor(el.shadowRoot);
                    if (nested) return nested;
                }
            }
            return null;
        }
    """


def _get_ace_annotations(page):
    """Get annotations from the Ace editor session via JS evaluation."""
    return page.evaluate(f"""() => {{
        {_find_ace_editor_js()}
        const editor = findAceEditor(document);
        if (!editor) return [];
        return editor.session.getAnnotations();
    }}""")


def _get_ace_use_worker(page):
    """Get whether the Ace session worker is enabled."""
    return page.evaluate(f"""() => {{
        {_find_ace_editor_js()}
        const editor = findAceEditor(document);
        if (!editor) return null;
        return editor.session.getOption('useWorker');
    }}""")


def _assert_annotations_stable(page, expected_count, checks=5, interval=200):
    """Assert annotations stay at expected_count over multiple checkpoints.

    More robust than a single hardcoded sleep — verifies persistence across
    multiple intervals, catching any delayed worker overwrites.
    """
    for _ in range(checks):
        page.wait_for_timeout(interval)
        assert len(_get_ace_annotations(page)) == expected_count


def test_code_editor_annotations(page):
    """Test that user-set annotations are not overwritten by Ace's worker."""
    code = "test:\n- {a: 1, b: 2}\n- {c: 3, d: 4}\n"
    editor = CodeEditor(value=code, language="yaml", annotations=[])

    serve_component(page, editor)
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)

    # Worker should be enabled initially (no user annotations)
    wait_until(lambda: _get_ace_use_worker(page) is True, page)

    # Set user annotations
    editor.annotations = [
        {"row": 1, "column": 0, "text": "a warning", "type": "warning"},
        {"row": 2, "column": 0, "text": "an error", "type": "error"},
    ]

    # Wait for annotations to sync and worker to be disabled
    wait_until(lambda: len(_get_ace_annotations(page)) == 2, page)
    wait_until(lambda: _get_ace_use_worker(page) is False, page)

    # Verify annotations persist across multiple checkpoints
    # (worker would overwrite within ~200ms if still active)
    _assert_annotations_stable(page, expected_count=2)
    annotations = _get_ace_annotations(page)
    assert annotations[0]["type"] == "warning"
    assert annotations[1]["type"] == "error"

    # Clear annotations — worker should re-enable
    editor.annotations = []
    wait_until(lambda: len(_get_ace_annotations(page)) == 0, page)
    wait_until(lambda: _get_ace_use_worker(page) is True, page)


def test_code_editor_annotations_constructor(page):
    """Test that annotations provided at construction time are applied."""
    code = "test:\n- {a: 1}\n"
    annotations = [{"row": 1, "column": 0, "text": "note", "type": "info"}]
    editor = CodeEditor(value=code, language="yaml", annotations=annotations)

    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)

    # Worker should be disabled (user annotations set at construction)
    wait_until(lambda: _get_ace_use_worker(page) is False, page)

    # Annotations set at construction should survive across checkpoints
    _assert_annotations_stable(page, expected_count=1)
    result = _get_ace_annotations(page)
    assert result[0]["type"] == "info"
    assert result[0]["text"] == "note"


def test_code_editor_annotations_persist_on_language_change(page):
    """Test that annotations persist when the language/mode is changed."""
    code = "x = 1\ny = 2\n"
    editor = CodeEditor(value=code, language="python", annotations=[])

    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)

    # Set user annotations
    editor.annotations = [
        {"row": 0, "column": 0, "text": "check this", "type": "warning"},
    ]
    wait_until(lambda: len(_get_ace_annotations(page)) == 1, page)

    # Change the language — triggers setMode() which spawns a new worker
    editor.language = "yaml"

    # Annotations should survive the language change and worker respawn
    _assert_annotations_stable(page, expected_count=1)
    annotations = _get_ace_annotations(page)
    assert annotations[0]["type"] == "warning"
    assert annotations[0]["text"] == "check this"
    # Worker should still be disabled after language change
    assert _get_ace_use_worker(page) is False


def test_code_editor_annotations_replacement(page):
    """Test that replacing annotations (set A -> set B) works correctly."""
    code = "line1\nline2\nline3\n"
    editor = CodeEditor(value=code, language="text", annotations=[])

    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)

    # Set initial annotations (set A)
    editor.annotations = [
        {"row": 0, "column": 0, "text": "first warning", "type": "warning"},
    ]
    wait_until(lambda: len(_get_ace_annotations(page)) == 1, page)
    assert _get_ace_annotations(page)[0]["text"] == "first warning"

    # Replace with different annotations (set B)
    editor.annotations = [
        {"row": 1, "column": 0, "text": "error here", "type": "error"},
        {"row": 2, "column": 0, "text": "also here", "type": "error"},
    ]
    wait_until(lambda: len(_get_ace_annotations(page)) == 2, page)
    annotations = _get_ace_annotations(page)
    assert annotations[0]["text"] == "error here"
    assert annotations[1]["text"] == "also here"


def test_code_editor_annotations_persist_on_value_change(page):
    """Test that annotations persist when the editor value is changed."""
    code = "x = 1\n"
    editor = CodeEditor(value=code, language="python", annotations=[])

    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)

    # Set user annotations
    editor.annotations = [
        {"row": 0, "column": 0, "text": "flagged", "type": "error"},
    ]
    wait_until(lambda: len(_get_ace_annotations(page)) == 1, page)

    # Change the code programmatically
    editor.value = "y = 2\nz = 3\n"
    wait_until(lambda: "y = 2" in page.locator(".ace_content").inner_text(), page)

    # Annotations should still be present after value change
    _assert_annotations_stable(page, expected_count=1)
    assert _get_ace_annotations(page)[0]["text"] == "flagged"


def test_code_editor_worker_resumes_after_clear(page):
    """Test that Ace's syntax worker resumes producing annotations after clear.

    Full lifecycle: worker active -> user annotations (worker off) ->
    clear (worker back on) -> worker produces its own annotations.
    Uses intentionally invalid JavaScript to trigger Ace's JS worker.
    """
    # Invalid JS that Ace's worker will flag with syntax errors
    invalid_js = "function foo( {\n  return\n}\n"
    editor = CodeEditor(value=invalid_js, language="javascript", annotations=[])

    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)

    # Step 1: Worker should be active and produce annotations on invalid JS
    wait_until(lambda: len(_get_ace_annotations(page)) > 0, page)
    worker_annotations = _get_ace_annotations(page)
    assert any(a["type"] == "error" for a in worker_annotations)

    # Step 2: Set user annotations — worker should be disabled
    editor.annotations = [
        {"row": 0, "column": 0, "text": "user note", "type": "info"},
    ]
    wait_until(lambda: _get_ace_use_worker(page) is False, page)
    wait_until(lambda: len(_get_ace_annotations(page)) == 1, page)
    assert _get_ace_annotations(page)[0]["text"] == "user note"

    # Step 3: Clear user annotations — worker should re-enable and
    # produce its own annotations on the still-invalid JS code
    editor.annotations = []
    wait_until(lambda: _get_ace_use_worker(page) is True, page)
    wait_until(lambda: len(_get_ace_annotations(page)) > 0, page)
    resumed_annotations = _get_ace_annotations(page)
    assert any(a["type"] == "error" for a in resumed_annotations)
    # Verify these are worker-produced, not our cleared user annotations
    assert all(a["text"] != "user note" for a in resumed_annotations)


def _ace_screen_rows(page):
    """Get the number of screen rows the Ace session takes, wrapped lines counting once per row."""
    return page.evaluate(f"""() => {{
        {_find_ace_editor_js()}
        const editor = findAceEditor(document);
        return editor ? editor.session.getScreenLength() : null;
    }}""")


def test_code_editor_keyboard_accessible_escape_then_tab_leaves(page):
    editor = CodeEditor(value="print(1)", keyboard_accessible=True, soft_wrap=True)
    after = TextInput(label="After")
    serve_component(page, Column(editor, after))
    ace_input = page.locator(".ace_content")
    expect(ace_input).to_have_count(1)
    ace_input.click()
    expect(page.locator(".ace_editor.ace_focus")).to_have_count(1)
    # Ace refocuses the editor in a timeout queued on mousedown, which
    # would undo the Escape below; a later timeout runs after it.
    page.evaluate("() => new Promise((resolve) => setTimeout(resolve))")

    page.keyboard.press("Escape")
    page.keyboard.press("Tab")
    page.keyboard.type("x")

    wait_until(lambda: after.value_input == "x", page)
    expect(page.locator(".ace_content")).to_have_text("print(1)", use_inner_text=True)
    assert editor.value == "print(1)"


def test_code_editor_soft_wrap(page):
    editor = CodeEditor(value="x = " + "1 + " * 200 + "1", soft_wrap=True, width=300)
    serve_component(page, editor)
    expect(page.locator(".ace_content")).to_have_count(1)
    wait_until(lambda: (_ace_screen_rows(page) or 0) > 1, page)

    editor.soft_wrap = False
    wait_until(lambda: _ace_screen_rows(page) == 1, page)


def test_code_editor_markers(page):
    code = "a: 1\nb: 2\nc: 3\nd: 4\n"
    editor = CodeEditor(value=code, language="yaml", markers=[
        {"start_row": 0, "end_row": 1, "gutter_class": "pn-test-changed"},
    ], stylesheets=[".pn-test-changed { box-shadow: inset 3px 0 0 rgb(0, 128, 0); }"])
    serve_component(page, editor)

    marker = page.locator(".ace_marker-layer .pn-ace-marker")
    expect(marker).to_have_count(1)
    expect(marker).to_have_css("position", "absolute")
    expect(marker).to_have_css("background-color", "rgba(255, 213, 79, 0.3)")
    gutter = page.locator(".ace_gutter-cell.pn-test-changed")
    expect(gutter).to_have_count(2)
    expect(gutter.first).to_have_css("box-shadow", "rgb(0, 128, 0) 3px 0px 0px 0px inset")

    editor.markers = [
        {"start_row": 2, "class": "pn-test-only", "gutter_class": "pn-test-only-row"},
        {"start_row": 3, "class": None, "gutter_class": "pn-test-changed"},
    ]
    expect(page.locator(".ace_marker-layer .pn-ace-marker")).to_have_count(0)
    expect(page.locator(".ace_marker-layer .pn-test-only")).to_have_count(1)
    expect(page.locator(".ace_gutter-cell.pn-test-only-row")).to_have_text("3")
    expect(page.locator(".ace_gutter-cell.pn-test-changed")).to_have_text("4")

    editor.markers = []
    expect(page.locator(".ace_marker-layer .pn-test-only")).to_have_count(0)
    expect(page.locator(".ace_gutter-cell.pn-test-only-row")).to_have_count(0)
    expect(page.locator(".ace_gutter-cell.pn-test-changed")).to_have_count(0)


def test_code_editor_text_marker(page):
    editor = CodeEditor(value="hello world", markers=[
        {"start_row": 0, "start_column": 6, "end_column": 11, "type": "text", "class": "pn-test-word"},
    ], stylesheets=[".pn-test-word { position: absolute; background: red; }"])
    serve_component(page, editor)

    marker = page.locator(".ace_marker-layer .pn-test-word")
    expect(marker).to_have_count(1)
    line = page.locator(".ace_line").first.bounding_box()
    box = marker.bounding_box()
    assert box["width"] < line["width"] / 2


def _assert_readonly_tooltip(page):
    page.locator(".ace_content").click()
    page.keyboard.type("x")
    tooltip = page.locator(".ace_tooltip", has_text="Editing is disabled")
    expect(tooltip).to_be_visible()
    expect(tooltip).to_have_text("Editing is disabled")
    expect(tooltip).to_have_css("position", "fixed")
    expect(tooltip).not_to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(tooltip).to_have_css("z-index", "999999")
    assert tooltip.evaluate("el => el.getRootNode() !== document")


def test_code_editor_readonly_tooltip_styled(page):
    editor = CodeEditor(value="print('Hello')", readonly=True)
    serve_component(page, editor)

    _assert_readonly_tooltip(page)
    assert editor.value == "print('Hello')"

    text_input = page.locator(".ace_text-input")
    editor.readonly = False
    expect(text_input).to_have_js_property("readOnly", False)
    expect(page.locator(".ace_tooltip", has_text="Editing is disabled")).to_have_count(0)

    editor.readonly = True
    expect(text_input).to_have_js_property("readOnly", True)
    page.mouse.click(0, 0)
    _assert_readonly_tooltip(page)


def _rgb(color):
    color = color.lstrip('#')
    return f'rgb({int(color[0:2], 16)}, {int(color[2:4], 16)}, {int(color[4:6], 16)})'


CODE = "import numpy as np\nx = 'a'"


def test_code_editor_without_code_theme_keeps_ace_theme(page):
    serve_component(page, CodeEditor(value=CODE, language="python"))

    editor = page.locator(".ace_editor")
    expect(editor).to_have_class(re.compile("ace-github-light-default"))
    expect(editor).to_have_css("background-color", "rgb(255, 255, 255)")
    expect(page.locator(".ace_keyword").first).to_have_css("color", "rgb(215, 58, 73)")


def test_code_editor_without_code_theme_keeps_ace_theme_dark(page):
    with config.set(theme="dark"):
        serve_component(page, CodeEditor(value=CODE, language="python"))

        editor = page.locator(".ace_editor")
        expect(editor).to_have_class(re.compile("ace-github-dark"))
        expect(editor).to_have_css("background-color", "rgb(36, 41, 46)")
        expect(page.locator(".ace_keyword").first).to_have_css("color", "rgb(255, 123, 114)")


def test_code_editor_code_theme_light(page):
    pytest.importorskip("pygments")
    serve_component(page, CodeEditor(value=CODE, language="python", code_theme="github"))

    editor = page.locator(".ace_editor")
    expect(editor).to_have_class(re.compile("ace-panel"))
    expect(editor).not_to_have_class(re.compile("ace_dark"))
    expect(editor).to_have_css("background-color", "rgb(246, 248, 250)")
    expect(page.locator(".ace_gutter")).to_have_css("background-color", "rgb(246, 248, 250)")
    expect(page.locator(".ace_keyword").first).to_have_css("color", "rgb(207, 34, 46)")
    expect(page.locator(".ace_string")).to_have_css("color", "rgb(10, 48, 105)")


def test_code_editor_code_theme_dark(page):
    pytest.importorskip("pygments")
    from panel.theme.code import pygments_palette

    palette = pygments_palette("github-dark")
    with config.set(theme="dark"):
        serve_component(page, CodeEditor(value=CODE, language="python", code_theme="github"))

        editor = page.locator(".ace_editor")
        expect(editor).to_have_class(re.compile("ace_dark"))
        expect(editor).to_have_css("color-scheme", "dark")
        expect(editor).to_have_css("background-color", _rgb(palette["block-bg"]))
        expect(page.locator(".ace_keyword").first).to_have_css("color", _rgb(palette["keyword"]))


def test_code_editor_code_theme_follows_color_scheme(page):
    pytest.importorskip("pygments")
    editor = CodeEditor(value=CODE, language="python", code_theme="solarized")
    serve_component(page, editor)

    ace = page.locator(".ace_editor")
    expect(ace).to_have_css("background-color", "rgb(253, 246, 227)")
    expect(ace).not_to_have_class(re.compile("ace_dark"))
    editor.styles = {"color-scheme": "dark"}
    expect(ace).to_have_css("background-color", "rgb(0, 43, 54)")
    expect(ace).to_have_class(re.compile("ace_dark"))


def test_code_editor_code_theme_default_uses_panel_palette(page):
    serve_component(page, CodeEditor(value=CODE, language="python", code_theme="default"))

    expect(page.locator(".ace_editor")).to_have_css("background-color", "rgb(38, 50, 56)")
    expect(page.locator(".ace_keyword").first).to_have_css("color", "rgb(187, 128, 179)")
    expect(page.locator(".ace_string")).to_have_css("color", "rgb(195, 232, 141)")


def test_code_editor_code_theme_set_after_render(page):
    pytest.importorskip("pygments")
    editor = CodeEditor(value=CODE, language="python")
    serve_component(page, editor)

    ace = page.locator(".ace_editor")
    keyword = page.locator(".ace_keyword").first
    expect(ace).to_have_css("background-color", "rgb(255, 255, 255)")

    editor.code_theme = "monokai"
    expect(ace).to_have_css("background-color", "rgb(39, 40, 34)")
    expect(ace).to_have_class(re.compile("ace_dark"))

    editor.code_theme = "github"
    expect(ace).to_have_css("background-color", "rgb(246, 248, 250)")
    expect(ace).not_to_have_class(re.compile("ace_dark"))
    expect(keyword).to_have_css("color", "rgb(207, 34, 46)")

    editor.code_theme = None
    expect(ace).to_have_class(re.compile("ace-github-light-default"))
    expect(ace).to_have_css("background-color", "rgb(255, 255, 255)")
    expect(keyword).to_have_css("color", "rgb(215, 58, 73)")


def test_code_editor_focus_cursor_and_goto(page):
    editor = CodeEditor(value='first\nsecond\nthird', cursor=(1, 2))
    other = TextInput()
    serve_component(page, Column(editor, other))
    ace_input = page.locator('.ace_text-input')
    expect(ace_input).to_have_count(1)
    editor.focus()
    expect(ace_input).to_be_focused()
    page.keyboard.press('ArrowRight')
    wait_until(lambda: editor.cursor == (1, 3), page)
    page.locator('input').click()
    editor.cursor = (0, 1)
    editor.focus()
    expect(ace_input).to_be_focused()
    page.keyboard.type('X')
    wait_until(lambda: editor.value == 'fXirst\nsecond\nthird', page)
    page.locator('input').click()
    editor.goto(2, 1)
    expect(ace_input).to_be_focused()
    page.keyboard.type('Y')
    wait_until(lambda: editor.value.endswith('tYhird'), page)
    editor.goto(2, 100)
    wait_until(lambda: editor.cursor == (2, 6), page)


def test_code_editor_threaded_shortcut_commits_before_run(page, monkeypatch, threads):
    editor = CodeEditor(on_keyup=False, run_key='Ctrl-Enter|Command-Enter')
    seen = []
    editor.param.watch(lambda e: seen.append(editor.value), 'run')
    release = threading.Event()
    dispatched = threading.Event()
    process = editor._process_events
    dispatch = editor._event_coroutine

    def pause(events):
        if 'code' in events:
            assert release.wait(10)
        process(events)

    async def dispatch_shortcut(doc, event):
        await dispatch(doc, event)
        dispatched.set()

    # Keep the edit pending until the shortcut flushes it.
    monkeypatch.setattr(editor, '_debounce', 10000)
    monkeypatch.setattr(editor, '_process_events', pause)
    monkeypatch.setattr(editor, '_event_coroutine', dispatch_shortcut)
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('x')
    page.keyboard.press('ControlOrMeta+Enter')
    try:
        wait_until(dispatched.is_set, page)
        # All workers except the one committing the edit must reach the barrier.
        barrier = threading.Barrier(threads, timeout=5)
        for _ in range(threads - 1):
            state._thread_pool.submit(barrier.wait)
        barrier.wait()
    finally:
        release.set()
    wait_until(lambda: editor.value == 'x' and len(seen) == 1, page)
    assert seen == ['x']


def test_code_editor_shortcuts(page):
    editor = CodeEditor(on_keyup=False, run_key='Ctrl-Enter|Command-Enter', format_key='Shift-Alt-F')
    events = []
    editor.param.watch(lambda e: events.append((e.name, editor.value, editor.value_input)), ['run', 'format'])
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('a')
    page.keyboard.press('ControlOrMeta+Enter')
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: events == [('run', 'a', 'a')] * 2, page)
    page.keyboard.type('b')
    page.keyboard.press('Shift+Alt+f')
    wait_until(lambda: events[-1] == ('format', 'ab', 'ab'), page)
    editor.param.update(run_key='Ctrl-Shift-R', format_key=None, value='xy')
    expect(page.locator('.ace_content')).to_have_text('xy', use_inner_text=True)
    page.keyboard.press('Control+Shift+r')
    wait_until(lambda: len(events) == 4 and events[-1] == ('run', 'xy', 'xy'), page)
    page.keyboard.press('Shift+Alt+f')
    page.keyboard.type('c')
    page.keyboard.press('ControlOrMeta+Enter')
    wait_until(lambda: editor.value == 'xyc', page)
    assert len(events) == 4


@pytest.mark.parametrize('on_keyup', [True, False])
def test_code_editor_replace_is_one_undoable_edit(page, on_keyup):
    editor = CodeEditor(value='one\ntwo', on_keyup=on_keyup)
    changes = []
    editor.param.watch(lambda event: changes.append(event.new), 'value_input')
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.press('End')
    page.keyboard.type('!')
    wait_until(lambda: editor.value_input == 'one\ntwo!', page)
    editor.replace('X', start=(0, 1), end=(1, 2))
    wait_until(lambda: editor.value == editor.value_input == 'oXo!', page)
    editor.replace('formatted')
    wait_until(lambda: editor.value == editor.value_input == 'formatted', page)
    assert changes == ['one\ntwo!', 'oXo!', 'formatted']
    for expected in ('oXo!', 'one\ntwo!', 'one\ntwo'):
        page.keyboard.press('ControlOrMeta+z')
        wait_until(lambda expected=expected: editor.value_input == expected, page)


def test_code_editor_completions(page):
    editor = CodeEditor(completions=[{'value': 'revenue', 'meta': 'column'}, 'region'])
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('rev')
    popup = page.locator('.ace_autocomplete')
    expect(popup).to_be_visible()
    expect(popup.locator('.ace_line')).to_have_count(1)
    expect(popup).to_contain_text('revenue')
    expect(popup).to_contain_text('column')
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'revenue', page)
    prefixes = []

    def complete(prefix):
        prefixes.append(prefix)
        return ['growth']

    editor.param.update(completions=complete, value='profit:')
    expect(page.locator('.ace_editor:not(.ace_autocomplete) .ace_content')).to_have_text('profit:', use_inner_text=True)
    page.keyboard.type(' g')
    expect(popup).to_contain_text('growth')
    assert prefixes[-1] == 'g'
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'profit: growth', page)


@pytest.mark.parametrize('completions', [
    ['revenue'],
    lambda prefix: ['revenue'] if 'revenue'.startswith(prefix) else [],
], ids=['list', 'callable'])
def test_code_editor_completion_after_minus(page, completions):
    """SQL subtraction separates identifiers even without surrounding spaces."""
    editor = CodeEditor(language='sql', completions=completions)
    serve_component(page, editor)
    page.locator('.ace_content').click()
    # A slow completer can leave the SQL keyword REVOKE selected for 'rev'.
    page.keyboard.type('a-reven')
    popup = page.locator('.ace_autocomplete')
    expect(popup).to_be_visible()
    expect(popup).to_contain_text('revenue')
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'a-revenue', page)


def _blocking_completer(items):
    received = threading.Event()
    release = threading.Event()
    prefixes = []

    def complete(prefix):
        prefixes.append(prefix)
        received.set()
        release.wait(5)
        return [item for item in items if item.startswith(prefix)]

    return complete, received, release, prefixes


def _record_completion_replies(page):
    page.evaluate("""() => {
        const ace = [...Bokeh.documents[0].all_models].find((m) => 'completions' in m.properties)
        window.completion_requests = 0
        window.completion_replies = 0
        const trigger_event = ace.trigger_event.bind(ace)
        ace.trigger_event = (event) => {
            if (event.values?.data?.action === 'complete') window.completion_requests++
            trigger_event(event)
        }
        ace.command.connect((data) => {
            if (data.command === 'complete') window.completion_replies++
        })
    }""")


def _wait_for_completion_replies(page):
    page.wait_for_function('window.completion_replies >= window.completion_requests')


def _wait_for_mode(page, language):
    # Ace fetches the mode, and with it the keywords, from the CDN.
    ace_editor = page.locator('.ace_editor:not(.ace_autocomplete)').element_handle()
    page.wait_for_function(
        '([el, mode]) => el.env.editor.session.$modeId === mode', arg=[ace_editor, f'ace/mode/{language}']
    )


def test_code_editor_completion_refilters_before_next_key(page):
    editor = CodeEditor(language='sql', completions=['revenue'])
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('a-r')
    expect(page.locator('.ace_autocomplete')).to_contain_text('revenue')
    # Keys queued in one task run before Ace's refilter timer can fire.
    page.locator('.ace_editor:not(.ace_autocomplete)').evaluate("""el => {
        const editor = el.env.editor
        editor.execCommand('insertstring', 'e')
        editor.execCommand('insertstring', 'v')
        editor.completer.insertMatch()
    }""")
    wait_until(lambda: editor.value == 'a-revenue', page)


def test_code_editor_completion_typed_while_pending(page):
    complete, received, release, prefixes = _blocking_completer(['growth'])
    editor = CodeEditor(completions=complete)
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('g')
    assert received.wait(5)
    page.keyboard.type('ro')
    release.set()
    popup = page.locator('.ace_autocomplete')
    expect(popup).to_be_visible()
    expect(popup).to_contain_text('growth')
    assert prefixes[-1] == 'gro'
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'growth', page)


@pytest.mark.parametrize('language, text, completion', [
    ('python', 'gro', 'growth'),
    ('sql', 'reven', 'revenue'),
])
def test_code_editor_completion_after_keywords_run_out(page, language, text, completion):
    complete, received, release, prefixes = _blocking_completer([completion])
    editor = CodeEditor(language=language, completions=complete)
    serve_component(page, editor)
    _wait_for_mode(page, language)
    page.locator('.ace_content').click()
    page.keyboard.type(text[0])
    assert received.wait(5)
    popup = page.locator('.ace_autocomplete')
    # The language's keywords show before Python answers, then run out.
    expect(popup).to_be_visible()
    page.keyboard.type(text[1:])
    release.set()
    expect(popup).to_be_visible()
    expect(popup).to_contain_text(completion)
    assert prefixes[-1] == text
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == completion, page)


def test_code_editor_completion_pending_does_not_leak_listeners(page):
    complete, received, release, _ = _blocking_completer(['growth_rate_1'])
    editor = CodeEditor(completions=complete)
    serve_component(page, editor)
    ace_editor = page.locator('.ace_editor:not(.ace_autocomplete)')
    listeners = "el => el.env.editor.session.doc._eventRegistry.change.length"
    page.locator('.ace_content').click()
    baseline = ace_editor.evaluate(listeners)
    page.keyboard.type('g')
    assert received.wait(5)
    page.keyboard.type('rowth_rate_')
    expect(ace_editor.locator('.ace_content')).to_have_text('growth_rate_', use_inner_text=True)
    # Only the anchor of the open completion listens for changes.
    assert ace_editor.evaluate(listeners) == baseline + 1
    page.keyboard.press('Escape')
    assert ace_editor.evaluate(listeners) == baseline
    release.set()


@pytest.mark.parametrize('keyboard_accessible', [False, True])
def test_code_editor_completion_escape_while_pending(page, keyboard_accessible):
    complete, received, release, prefixes = _blocking_completer(['growth'])
    editor = CodeEditor(completions=complete, keyboard_accessible=keyboard_accessible)
    after = TextInput(label="After")
    serve_component(page, Column(editor, after))
    _record_completion_replies(page)
    page.locator('.ace_content').click()
    expect(page.locator(".ace_editor.ace_focus")).to_have_count(1)
    # See test_code_editor_keyboard_accessible_escape_then_tab_leaves.
    page.evaluate("() => new Promise((resolve) => setTimeout(resolve))")
    page.keyboard.type('gro')
    assert received.wait(5)
    page.keyboard.press('Escape')
    if keyboard_accessible:
        page.keyboard.press('Tab')
        page.keyboard.type('x')
        # The server is blocked on the completion, so check the browser.
        expect(page.locator('input.bk-input')).to_have_value('x')
    release.set()
    page.wait_for_function('window.completion_replies >= 1')
    expect(page.locator('.ace_autocomplete')).not_to_be_visible()
    assert prefixes == ['g']
    if keyboard_accessible:
        wait_until(lambda: after.value_input == 'x', page)
        assert editor.value == 'gro'
    else:
        page.keyboard.press('Enter')
        wait_until(lambda: editor.value == 'gro\n', page)


@pytest.mark.parametrize('key, expected', [
    ('End', 'result = g + rev\n'),
    ('Shift+End', 'result = g\n'),
])
def test_code_editor_completion_navigate_away_while_pending(page, key, expected):
    complete, received, release, prefixes = _blocking_completer(['growth', 'reversed'])
    editor = CodeEditor(value='result =  + rev', language='python', completions=complete)
    serve_component(page, editor)
    _wait_for_mode(page, 'python')
    _record_completion_replies(page)
    page.locator('.ace_content').click()
    page.keyboard.press('End')
    for _ in range(6):
        page.keyboard.press('ArrowLeft')
    page.keyboard.type('g')
    assert received.wait(5)
    page.keyboard.press(key)
    release.set()
    _wait_for_completion_replies(page)
    expect(page.locator('.ace_autocomplete')).not_to_be_visible()
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == expected, page)
    assert prefixes == ['g']


def test_code_editor_completion_exact_keyword_typed_while_pending(page):
    complete, received, release, _ = _blocking_completer(['passenger'])
    editor = CodeEditor(language='python', completions=complete)
    serve_component(page, editor)
    _wait_for_mode(page, 'python')
    _record_completion_replies(page)
    page.locator('.ace_content').click()
    page.keyboard.type('p')
    assert received.wait(5)
    page.keyboard.type('ass')
    page.keyboard.press('Enter')
    release.set()
    _wait_for_completion_replies(page)
    expect(page.locator('.ace_autocomplete')).not_to_be_visible()
    wait_until(lambda: editor.value == 'pass\n', page)


@pytest.mark.parametrize('key', ['Enter', 'Tab'])
def test_code_editor_completion_accept_exact_keyword_while_pending(page, key):
    complete, received, release, _ = _blocking_completer(['selection'])
    editor = CodeEditor(language='sql', completions=complete)
    serve_component(page, editor)
    _wait_for_mode(page, 'sql')
    _record_completion_replies(page)
    page.locator('.ace_content').click()
    page.keyboard.type('s')
    assert received.wait(5)
    page.keyboard.type('elec')
    popup = page.locator('.ace_autocomplete')
    expect(popup).to_contain_text('select')
    page.keyboard.press(key)
    release.set()
    _wait_for_completion_replies(page)
    expect(popup).not_to_be_visible()
    page.keyboard.press('Enter')
    wait_until(lambda: editor.value == 'select\n', page)


@pytest.mark.parametrize('edit', ['indent', 'paste'])
def test_code_editor_completion_new_word_while_pending(page, edit):
    complete, received, release, prefixes = _blocking_completer(['growth', 'revenue'])
    editor = CodeEditor(completions=complete)
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('g')
    assert received.wait(5)
    if edit == 'indent':
        page.keyboard.press('Tab')
        page.keyboard.type('rev')
    else:
        page.locator('.ace_editor:not(.ace_autocomplete)').evaluate(
            "el => el.env.editor.onPaste(' + rev')"
        )
    release.set()
    popup = page.locator('.ace_autocomplete')
    expect(popup).to_contain_text('revenue')
    assert prefixes[-1] == 'rev'
    page.keyboard.press('Enter')
    expected = r'g\s+revenue' if edit == 'indent' else r'g \+ revenue'
    wait_until(lambda: re.fullmatch(expected, editor.value) is not None, page)


def test_code_editor_format_with_completion_open(page):
    editor = CodeEditor(on_keyup=False, format_key='Shift-Alt-F', completions=['print'])
    editor.param.watch(lambda event: editor.replace(editor.value.upper()), 'format')
    serve_component(page, editor)
    page.locator('.ace_content').click()
    page.keyboard.type('pr')
    expect(page.locator('.ace_autocomplete')).to_be_visible()
    page.keyboard.press('Shift+Alt+f')
    wait_until(lambda: editor.value == 'PR', page)
    expect(page.locator('.ace_autocomplete')).not_to_be_visible()
    page.keyboard.press('ControlOrMeta+z')
    wait_until(lambda: editor.value_input == 'pr', page)


class JSHolder(JSComponent):

    child = Child()

    _esm = """
    export function render({ model }) {
      return model.get_child('child')
    }"""


class ReactHolder(ReactComponent):

    child = Child()

    _esm = """
    export function render({ model }) {
      return <div>{model.get_child('child')}</div>
    }"""


_RECORD_ACE_VIEWS = """
(editor_id) => {
  const views = (view) => [view, ...(view.child_views ?? []).flatMap(views)]
  const ace_view = Object.values(Bokeh.index).flatMap(views).find((view) => view.model.id === editor_id)
  const proto = ace_view.constructor.prototype
  const connect_signals = proto.connect_signals
  window.__ace_views = [ace_view]
  proto.connect_signals = function() {
    window.__ace_views.push(this)
    return connect_signals.call(this)
  }
}
"""


@pytest.mark.usefixtures('esm_modules')
@pytest.mark.parametrize('holder_type', [JSHolder, ReactHolder, Column])
def test_code_editor_undo_after_move_with_view_built_for_removed_parent(page, holder_type):
    editor = CodeEditor(value='one two', on_keyup=True)
    holder = holder_type()
    source = Column(editor, css_classes=['source'])
    dest = Column(css_classes=['dest'])
    button = Button(label='Race')

    def race(event):
        # One patch: the holder starts building a view for the editor and
        # is removed before that build finishes.
        with hold():
            if isinstance(holder, Column):
                holder.append(editor)
            else:
                holder.child = editor
            layout.remove(holder)

    button.on_click(race)
    layout = Column(button, holder, source, dest)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    msgs, _ = serve_component(page, layout)
    expect(page.locator('.source .ace_content')).to_have_count(1)

    source.clear()
    dest.append(editor)
    ace_input = page.locator('.dest .ace_content')
    expect(ace_input).to_have_count(1)
    expect(page.locator('.source .ace_content')).to_have_count(0)

    editor_id = editor._models[next(iter(editor._models))][0].ref['id']
    page.evaluate(_RECORD_ACE_VIEWS, editor_id)
    page.locator('button').click()
    wait_until(lambda: holder not in layout, page)
    expect(page.locator('.ace_content')).to_have_count(1)

    ace_input.click()
    page.keyboard.press('End')
    page.keyboard.type('!')
    wait_until(lambda: editor.value == editor.value_input == 'one two!', page)
    editor.replace('X', start=(0, 0), end=(0, 3))
    wait_until(lambda: editor.value_input == 'X two!', page)
    for expected in ('one two!', 'one two'):
        page.keyboard.press('ControlOrMeta+z')
        wait_until(lambda expected=expected: editor.value_input == expected, page)

    assert errors == []
    assert [str(msg) for msg in msgs if msg.type == 'error'] == []
    live = page.evaluate('window.__ace_views.filter((view) => !view.is_destroyed).length')
    assert live == 1
