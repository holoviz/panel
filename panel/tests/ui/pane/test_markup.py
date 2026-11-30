from html import escape

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.config import panel_extension
from panel.layout import Column, Row
from panel.models import HTML
from panel.models.markup import HTMLStreamEvent
from panel.pane import (
    HTML as HTMLPane, Alert, Markdown, Str,
)
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

pytestmark = pytest.mark.ui


def test_update_markdown_pane(page):
    md = Markdown('Initial')

    serve_component(page, md)

    expect(page.locator(".markdown").locator("div")).to_have_text('Initial\n')

    md.object = 'Updated'

    expect(page.locator(".markdown").locator("div")).to_have_text('Updated\n')

def test_update_markdown_pane_empty(page):
    md = Markdown('Initial')

    serve_component(page, md)

    expect(page.locator(".markdown").locator("div")).to_have_text('Initial\n')

    md.object = ''

    expect(page.locator(".markdown").locator("div")).to_have_text('')

def test_update_markdown_height(page):
    md = Markdown('Initial', height=50)

    serve_component(page, md)

    md_el = page.locator(".markdown")
    expect(md_el.locator("div")).to_have_text('Initial\n')
    wait_until(lambda: md_el.bounding_box()['height'] == 50, page)

    md.height = 300

    wait_until(lambda: md_el.bounding_box()['height'] == 300, page)

def test_update_markdown_width(page):
    md = Markdown('Initial', width=50)

    serve_component(page, md)

    md_el = page.locator(".markdown")
    expect(md_el.locator("div")).to_have_text('Initial\n')
    wait_until(lambda: md_el.bounding_box()['width'] == 50, page)

    md.width = 300

    wait_until(lambda: md_el.bounding_box()['width'] == 300, page)

def test_update_markdown_pane_resizes(page):
    md = Markdown('Initial')

    serve_component(page, md)

    height = page.locator(".markdown").bounding_box()['height']

    assert int(height) == 17

    md.object = """
    - Bullet
    - Points
    """
    wait_until(lambda: int(page.locator(".markdown").bounding_box()['height']) == 34, page)


def test_markdown_pane_visible_toggle(page):
    md = Markdown('Initial', visible=False)

    serve_component(page, md)

    expect(page.locator(".markdown").locator("div")).to_have_text('Initial\n')
    expect(page.locator(".markdown").locator("div")).not_to_be_visible()

    md.visible = True

    expect(page.locator(".markdown").locator("div")).to_be_visible()


def test_markdown_pane_stream(page):
    md = Markdown('Empty', enable_streaming=True)

    serve_component(page, md)

    expect(page.locator('.markdown')).to_have_text('Empty')

    md.object = ''
    for i in range(100):
        md.object += str(i)

    assert md.object == ''.join(map(str, range(100)))

    expect(page.locator('.markdown')).to_have_text(md.object)


def test_markdown_pane_stream_keeps_completed_blocks(page):
    md = Markdown('# Title', enable_streaming=True)

    serve_component(page, md)

    # The first streamed update re-renders the initial (non-streamed) DOM
    md.object += '\n\nFirst paragraph'
    expect(page.locator('.markdown p')).to_have_text('First paragraph')
    page.locator('.markdown h1').evaluate("el => { el.dataset.marker = 'kept' }")

    for i in range(20):
        md.object += f' word{i}'
    md.object += '\n\nSecond paragraph'

    expect(page.locator('.markdown p').nth(1)).to_have_text('Second paragraph')
    expect(page.locator('.markdown h1')).to_have_attribute('data-marker', 'kept')
    expect(page.locator('.markdown p').first).to_have_text(
        'First paragraph ' + ' '.join(f'word{i}' for i in range(20))
    )


def test_markdown_pane_stream_matches_full_render(page):
    src = (
        "## Heading\n\nSome *text* & <b>html</b> with `code`.\n\n"
        "- item\n  - nested\n\n```python\nx = {'a': [1, 2]}\n```\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n"
    )
    streamed = Markdown('', enable_streaming=True, css_classes=['streamed'])
    reference = Markdown(src, css_classes=['reference'])

    serve_component(page, Column(streamed, reference))

    for i in range(0, len(src), 3):
        streamed.object = src[:i+3]

    inner_html = "el => [...el.shadowRoot.children].filter(c => c.tagName === 'DIV').pop().innerHTML"
    expect(page.locator('.streamed table')).to_be_visible()
    wait_until(lambda: (
        page.locator('.streamed').evaluate(inner_html) ==
        page.locator('.reference').evaluate(inner_html)
    ), page)
    expect(page.locator('.streamed .copybtn')).to_have_count(1)


def test_markdown_pane_stream_emoji(page):
    md = Markdown('', enable_streaming=True, disable_anchors=True)

    serve_component(page, md)

    expected = ''
    for token in ['Hi 😀', ' there', ' 🎉🎉', ' **bold** 👍', ' end']:
        md.object += token
        expected += token
        page.wait_for_timeout(50)

    expect(page.locator('.markdown p')).to_have_text('Hi 😀 there 🎉🎉 bold 👍 end')
    expect(page.locator('.markdown strong')).to_have_text('bold')


def test_html_pane_stream_events_applied_in_order(page):
    pane = HTMLPane('<p>a</p>', enable_streaming=True)

    serve_component(page, pane)

    expect(page.locator('p')).to_have_text('a')

    # Event 2 arrives before event 1 and is only applied after it
    pane._send_event(HTMLStreamEvent, patch=escape('c'), start=5, end=5, version=2)
    pane._send_event(HTMLStreamEvent, patch=escape('b'), start=4, end=4, version=1)
    # Replayed events are ignored
    pane._send_event(HTMLStreamEvent, patch=escape('b'), start=4, end=4, version=1)

    expect(page.locator('p')).to_have_text('abc')


def test_html_model_no_stylesheet(page):
    # regression test for https://github.com/holoviz/holoviews/issues/5963
    text = "<h1>Header</h1>"
    html = HTML(text=escape(text), width=200, height=200)
    serve_component(page, html)

    header_element = page.locator('h1:has-text("Header")')
    expect(header_element).to_be_visible()
    assert header_element.text_content() == "Header"

def test_anchor_scroll(page):
    md = ''
    for tag in ['tag1', 'tag2', 'tag3']:
        md += f'# {tag}\n\n'
        md += f'{tag} content  \n' * 50

    content = Markdown(md)
    link = Markdown('<a id="link1" href="#tag1">Link1</a><a id="link3" href="#tag3">Link</a>')

    serve_component(page, Row(link, content))

    expect(page.locator('#tag1')).to_be_in_viewport()
    expect(page.locator('#tag3')).not_to_be_in_viewport()

    page.locator('#link3').click()

    expect(page.locator('#tag1')).not_to_be_in_viewport()
    expect(page.locator('#tag3')).to_be_in_viewport()

    page.locator('#link1').click()

    expect(page.locator('#tag1')).to_be_in_viewport()
    expect(page.locator('#tag3')).not_to_be_in_viewport()

def test_anchor_scroll_on_init(page):
    md = ''
    for tag in ['tag1', 'tag2', 'tag3']:
        md += f'# {tag}\n\n'
        md += f'{tag} content  \n' * 50

    content = Markdown(md)

    serve_component(page, content, suffix='#tag3')

    expect(page.locator('#tag1')).not_to_be_in_viewport()
    expect(page.locator('#tag3')).to_be_in_viewport()


def test_markdown_pane_visible_when_stylesheet_fails_to_load(page):
    # Markup panes hide themselves until their stylesheets have loaded, so a
    # stylesheet that never arrives must not hide them forever.
    md = Markdown('Initial', stylesheets=['missing.css'])

    serve_component(page, md)

    expect(page.locator(".markdown").locator("div")).to_be_visible()


def test_markdown_pane_visible_after_stylesheet_url_patched(page):
    # A pane rendered after page load is handed CDN stylesheet URLs, which
    # Panel patches to the locally served ones as soon as the model is
    # attached. The patch recreates the <link> elements, discarding the load
    # events the pane waits on before revealing itself (holoviz/panel#8696).
    # Never answered, so the pane is still waiting when the URL is patched
    page.route("**/pending.css", lambda route: None)

    md = Markdown('Added', stylesheets=['pending.css'])

    def app():
        column = Column()
        button = Button(label='Add')
        button.on_click(lambda event: column.append(md))
        return Column(column, button)

    serve_component(page, app)

    page.get_by_role("button", name="Add").click()

    expect(page.locator(".markdown")).to_have_count(1)
    expect(page.locator(".markdown").locator("div")).not_to_be_visible()

    page.evaluate("""() => {  // Mimic Panel patching the stylesheet URLs
      for (const model of Bokeh.documents[0].all_models) {
        if (String(model.url).includes("pending.css")) {
          model.url = "patched.css"
        }
      }
    }""")

    expect(page.locator(".markdown").locator("div")).to_be_visible()


@pytest.mark.parametrize('enable_streaming', [False, True])
def test_str_pane_renders_markup_as_text(page, enable_streaming):
    payload = '<img src=x onerror="document.title=\'XSS\'">'
    pane = Str('', css_classes=['str-pane'], enable_streaming=enable_streaming)

    serve_component(page, pane)
    title = page.title()

    pane.object = payload

    expect(page.locator('.str-pane pre')).to_have_text(payload)
    expect(page.locator('.str-pane img')).to_have_count(0)
    assert page.title() == title


@pytest.mark.parametrize('initial', [False, True])
@pytest.mark.parametrize('enable_streaming', [False, True])
def test_alert_escape_renders_text(page, enable_streaming, initial):
    text = (
        "Traceback (most recent call last):\n"
        "# not a heading\n"
        "    indented()\n"
        "KeyError: '`<img src=x onerror=\"document.title=\\'XSS\\'\">` *not em* __not bold__'\n"
        "re.error: $$\\href{javascript:document.title='XSS'}{x}$$ \\(a\\) \\[b\\]"
    )
    alert = Alert(text if initial else '', escape=True, enable_streaming=enable_streaming)

    serve_component(page, alert)
    title = page.title()

    alert.object = text

    pre = page.locator('.alert pre.alert-text')
    expect(pre).to_have_text(text)
    expect(page.locator('.alert img')).to_have_count(0)
    expect(page.locator('.alert h1, .alert em, .alert strong, .alert code')).to_have_count(0)
    expect(page.locator('.alert mjx-container, .alert a')).to_have_count(0)
    assert pre.evaluate("el => getComputedStyle(el).whiteSpace") == 'pre-wrap'
    assert page.title() == title


@pytest.mark.parametrize('initial', [False, True])
def test_str_pane_does_not_typeset_math(page, initial, monkeypatch):
    # Only root panes are checked for math when bundling resources, so load
    # MathJax explicitly for the nested panes, as pn.extension('mathjax') would
    monkeypatch.setattr(panel_extension, '_loaded_extensions', [*panel_extension._loaded_extensions, 'mathjax'])
    text = "$$\\href{javascript:void(document.title='XSS')}{x}$$ \\(a\\) \\[b\\]"
    pane = Str(text if initial else '', css_classes=['str-pane'])
    md = Markdown('$$x^2$$', css_classes=['md-pane'])

    serve_component(page, Column(pane, md))
    title = page.title()

    pane.object = text

    # MathJax has loaded and typeset the Markdown pane
    expect(page.locator('.md-pane mjx-container')).to_have_count(1)
    expect(page.locator('.str-pane pre')).to_have_text(text)
    expect(page.locator('.str-pane mjx-container, .str-pane a')).to_have_count(0)
    assert page.title() == title
