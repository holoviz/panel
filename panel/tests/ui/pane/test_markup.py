import re

from html import escape
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("playwright")

from bokeh.models import Div
from playwright.sync_api import expect

from panel.config import config
from panel.custom import Child, JSComponent
from panel.layout import Column, Row
from panel.models import HTML
from panel.models.markup import HTMLStreamEvent
from panel.pane import (
    HTML as HTMLPane, JSON, Alert, DataFrame, Markdown, Str,
)
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, IntSlider

pytestmark = pytest.mark.ui


@pytest.mark.parametrize(('justify', 'alignment'), [
    (None, 'right'), ('left', 'left'), ('center', 'center'), ('right', 'right'),
])
def test_dataframe_header_justify(page, justify, alignment):
    pane = DataFrame(
        pd.DataFrame({'A': [100000000000000000], 'B': [2]}), justify=justify, width=400
    )
    serve_component(page, pane)

    expect(page.locator('.panel-df thead th').nth(1)).to_have_css('text-align', alignment)
    expect(page.locator('.panel-df tbody td').first).to_have_css('text-align', 'right')

    pane.text_align = 'center'
    expect(page.locator('.panel-df tbody td').first).to_have_css('text-align', 'center')
    expect(page.locator('.panel-df thead th').nth(1)).to_have_css('text-align', alignment)


def test_numeric_jslink_to_html(page):
    slider = IntSlider(start=0, end=3, value=1)
    target = HTMLPane('Initial', css_classes=['target'])
    slider.jslink(target, value='object')
    serve_component(page, Column(slider, target))
    expect(page.locator('.target')).to_have_text('1')
    page.get_by_role('slider').press('ArrowLeft')
    expect(page.locator('.target')).to_have_text('0')


def test_json_links_open_in_new_tab(page):
    url = 'https://example.com/download'
    page.context.route(url, lambda route: route.fulfill(body='Download'))
    pane = JSON({'url': 'https://example.com/', 'nested': {'url': url}}, depth=1)
    button = Button(label='Check connection')
    serve_component(page, Column(pane, button))
    app_url = page.url

    links = page.get_by_role('link')
    expect(links).to_have_count(1)
    page.get_by_text('nested:', exact=True).click()
    expect(links).to_have_count(2)
    for link in links.all():
        expect(link).to_have_attribute('target', '_blank')
        expect(link).to_have_attribute('rel', 'noopener noreferrer')

    with page.expect_popup() as popup:
        page.locator(f'a[href="{url}"]').click()
    expect(popup.value).to_have_url(url)
    expect(page).to_have_url(app_url)
    page.get_by_role('button', name='Check connection').click()
    wait_until(lambda: button.clicks == 1, page)


@pytest.mark.parametrize('remove', [False, True], ids=['rerender', 'remove'])
def test_json_links_stop_updating_detached_rows(page, remove):
    url = 'https://example.com/updated'
    pane = JSON({'old': {'url': 'https://example.com/old'}}, depth=1)
    button = Button(label='Update')
    layout = Column(pane, button)

    def update(event):
        if remove:
            layout.remove(pane)
        else:
            pane.object = {'new': {'url': url}}

    button.on_click(update)
    serve_component(page, layout)
    old = page.get_by_text('old:', exact=True).element_handle()
    page.get_by_role('button', name='Update').click()
    expect(page.get_by_text('old:', exact=True)).to_have_count(0)

    old.evaluate('key => key.click()')
    link = page.wait_for_function('key => key.getRootNode().querySelector("a[href]")', arg=old)
    assert link.evaluate('a => a.target') == ''

    if not remove:
        page.get_by_text('new:', exact=True).click()
        updated = page.locator(f'a[href="{url}"]')
        expect(updated).to_have_attribute('target', '_blank')
        expect(updated).to_have_attribute('rel', 'noopener noreferrer')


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


class UnrenderedChild(JSComponent):

    child = Child()

    _esm = """
    export function render() {
      const div = document.createElement("div")
      div.className = "unrendered-parent"
      return div
    }
    """


def test_markdown_pane_visible_toggle_before_render(page):
    md = Markdown('Initial', visible=False)
    errors = []
    page.on("pageerror", lambda error: errors.append(error))

    serve_component(page, UnrenderedChild(child=md))

    expect(page.locator(".unrendered-parent")).to_be_attached()

    md.visible = True

    page.wait_for_timeout(500)
    assert errors == []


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


def test_html_stream_without_view(page):
    html = HTML(text='Start')
    # A model referenced only through tags has no view.
    serve_component(page, Div(text='Parent', tags=[html]))
    doc = html.document
    model = f"Bokeh.documents[0].get_model_by_id('{html.id}')"

    def append(suffix, start):
        doc.callbacks.send_event(HTMLStreamEvent(model=html, patch=suffix, start=start))

    doc.add_next_tick_callback(lambda: append(' continued', 5))
    wait_until(lambda: page.evaluate(f'{model}.stream_text') == 'Start continued', page)
    page.evaluate(f"{model}.text = 'New'")
    doc.add_next_tick_callback(lambda: append(' text', 3))
    wait_until(lambda: page.evaluate(f'{model}.stream_text') == 'New text', page)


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


@pytest.mark.parametrize('renderer', ['markdown-it', 'markdown'])
def test_markdown_pane_math_with_asterisks(page, renderer):
    md = Markdown(
        "$${(100+10)*2=220}$$ **NOT** $${100+10*2=120}$$ done", renderer=renderer
    )

    serve_component(page, md)

    expect(page.locator(".markdown mjx-container")).to_have_count(2)
    # 0x3C is the "<" of a stray <em> tag typeset as math
    expect(page.locator(".markdown mjx-container [data-c='3C']")).to_have_count(0)


def test_markdown_pane_stream_math_keeps_completed_blocks(page):
    md = Markdown('Intro $$a^2$$', enable_streaming=True)

    serve_component(page, md)

    expect(page.locator('.markdown mjx-container')).to_have_count(1)

    # The first streamed update re-renders the initial (non-streamed) DOM
    md.object += '\n\nSecond $$b^2$$'
    expect(page.locator('.markdown mjx-container')).to_have_count(2)
    page.locator('.markdown mjx-container').first.evaluate("el => { el.dataset.marker = 'kept' }")

    for i in range(10):
        md.object += f' word{i}'
    md.object += ' and $$c^2$$'

    expect(page.locator('.markdown mjx-container')).to_have_count(3)
    expect(page.locator('.markdown mjx-container').first).to_have_attribute('data-marker', 'kept')
    expect(page.locator('.markdown p').nth(1)).to_contain_text('word9 and')


def test_markdown_pane_stream_math_matches_full_render(page):
    src = (
        "## Heading\n\nInline $$x^2$$ math *and* text.\n\n$$\ny = mx + b\n$$\n\n"
        "- item $$a_1$$\n- item two\n\nAfter **bold** $$z$$ done.\n"
    )
    md = Markdown(src)

    serve_component(page, md)

    # MathJax numbers the ids of the glyphs it emits per typeset call
    inner_html = """el => [...el.shadowRoot.children].filter(c => c.tagName === 'DIV').pop()
      .innerHTML.replace(/ (id|xlink:href)="[^"]*"/g, '')"""
    expect(page.locator('.markdown mjx-container')).to_have_count(4)
    reference = page.locator('.markdown').evaluate(inner_html)

    md.object = ''
    expect(page.locator('.markdown mjx-container')).to_have_count(0)

    md.enable_streaming = True
    for i in range(0, len(src), 3):
        md.object = src[:i+3]

    expect(page.locator('.markdown mjx-container')).to_have_count(4)
    wait_until(lambda: page.locator('.markdown').evaluate(inner_html) == reference, page)


HAS_MATHJAX_SCRIPT = "[...document.scripts].some((s) => s.src.includes('bokeh-mathjax'))"

def test_markdown_pane_loads_mathjax_lazily(page):
    md = Markdown('No math yet')

    serve_component(page, md)

    expect(page.locator('.markdown')).to_have_text('No math yet')
    # Nothing contained math when the page was served
    assert not page.evaluate(HAS_MATHJAX_SCRIPT)

    md.object = 'Euler $$e^{i\\pi}+1=0$$'

    expect(page.locator('.markdown mjx-container')).to_have_count(1)
    assert page.evaluate(HAS_MATHJAX_SCRIPT)


def test_markdown_pane_stream_loads_mathjax_lazily(page):
    md = Markdown('Streaming', enable_streaming=True)

    serve_component(page, md)

    expect(page.locator('.markdown')).to_have_text('Streaming')
    assert not page.evaluate(HAS_MATHJAX_SCRIPT)

    md.object += ' $$e^{i\\pi}+1=0$$'

    expect(page.locator('.markdown mjx-container')).to_have_count(1)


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


def _rgb(color):
    color = color.lstrip('#')
    return f'rgb({int(color[0:2], 16)}, {int(color[2:4], 16)}, {int(color[4:6], 16)})'


def _code_block_colors(locator):
    return locator.evaluate("""block => Object.fromEntries(
        [...block.querySelectorAll('span[class]')].map(span => [span.className, getComputedStyle(span).color])
    )""")


@pytest.mark.parametrize('theme', ['default', 'dark'])
def test_markdown_code_block_default_palette(page, theme):
    pytest.importorskip('pygments')
    from pygments.token import STANDARD_TYPES

    css = Path(__file__).parents[3] / 'dist' / 'css' / 'markdown.css'
    literals = {
        cls: _rgb(color) for cls, color in re.findall(
            r'\.codehilite \.(\w+) \{\s*color: (?:var\([^#;]*)?(#\w{6})', css.read_text()
        )
    }
    classes = [cls for cls in STANDARD_TYPES.values() if cls in literals]
    code = '<div class="codehilite"><pre><code>' + ''.join(
        f'<span class="{cls}">{cls}</span>' for cls in classes
    ) + '</code></pre></div>'
    with config.set(theme=theme):
        serve_component(page, Markdown(code))

        block = page.locator('.codehilite')
        expect(block).to_have_css('background-color', 'rgb(38, 50, 56)')
        expect(block).to_have_css('color-scheme', 'normal')
        assert _code_block_colors(block) == {cls: literals[cls] for cls in classes}


def test_markdown_code_block_theme(page):
    pytest.importorskip('pygments')
    from panel.theme.code import pygments_palette

    code = '```python\nimport numpy as np\n```'
    default, themed = Markdown(code), Markdown(code, code_theme='monokai')
    serve_component(page, Column(default, themed))

    blocks = page.locator('.codehilite')
    expect(blocks).to_have_count(2)
    expect(blocks.nth(0)).to_have_css('background-color', 'rgb(38, 50, 56)')
    expect(blocks.nth(1)).to_have_css('background-color', 'rgb(39, 40, 34)')
    keyword = page.locator('.codehilite .kn')
    expect(keyword.nth(0)).to_have_css('color', 'rgb(137, 221, 255)')
    expect(keyword.nth(0)).to_have_css('font-weight', '700')
    expect(keyword.nth(1)).to_have_css('color', _rgb(pygments_palette('monokai')['keyword-namespace']))
    expect(keyword.nth(1)).to_have_css('font-weight', '400')

    themed.code_theme = None
    expect(blocks.nth(1)).to_have_css('background-color', 'rgb(38, 50, 56)')
    expect(keyword.nth(1)).to_have_css('font-weight', '700')


def test_markdown_code_theme_github_light_palette(page):
    pytest.importorskip('pygments')
    serve_component(page, Markdown('```python\nimport numpy as np\n```', code_theme='github'))

    expect(page.locator('.codehilite')).to_have_css('background-color', 'rgb(246, 248, 250)')
    expect(page.locator('.codehilite .kn')).to_have_css('color', 'rgb(207, 34, 46)')
    expect(page.locator('.codehilite code')).to_have_css('color', 'rgb(36, 41, 47)')


def test_markdown_code_theme_preset_follows_color_scheme(page):
    pytest.importorskip('pygments')
    code = '```python\nimport numpy as np\n```'
    pane = Markdown(code, code_theme='solarized')
    serve_component(page, pane)

    block = page.locator('.codehilite')
    expect(block).to_have_css('background-color', 'rgb(253, 246, 227)')
    pane.styles = {'color-scheme': 'dark'}
    expect(block).to_have_css('background-color', 'rgb(0, 43, 54)')


def test_markdown_code_theme_preset_follows_dark_theme(page):
    pytest.importorskip('pygments')
    code = '```python\nimport numpy as np\n```\n\n`inline`'
    with config.set(theme='dark'):
        plain, preset = Markdown(code), Markdown(code, code_theme='solarized')
        serve_component(page, Column(plain, preset))

        blocks = page.locator('.codehilite')
        expect(blocks.nth(0)).to_have_css('background-color', 'rgb(38, 50, 56)')
        expect(blocks.nth(0)).to_have_css('color-scheme', 'normal')
        expect(blocks.nth(1)).to_have_css('background-color', 'rgb(0, 43, 54)')
        expect(blocks.nth(1)).to_have_css('color-scheme', 'dark')
        inline = page.locator('p code')
        expect(inline.nth(0)).to_have_css('color', 'rgb(130, 170, 255)')
        expect(inline.nth(1)).to_have_css('color', 'rgb(130, 170, 255)')
        assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == 'normal'


def test_markdown_code_block_bg_follows_code_bg_color(page):
    code = '```python\nimport numpy as np\n```'
    pane = Markdown(code, stylesheets=[':host { --code-bg-color: rgb(255, 0, 0); }'])
    serve_component(page, pane)

    expect(page.locator('.codehilite')).to_have_css('background-color', 'rgb(255, 0, 0)')


def test_markdown_renderer_and_options_update(page):
    pane = Markdown('# Heading\n\none\ntwo\n\n<b>x</b>')
    serve_component(page, pane)

    expect(page.locator('.header-anchor')).to_have_count(1)
    expect(page.locator('br')).to_have_count(0)
    expect(page.locator('b')).to_have_text('x')

    pane.hard_line_break = True
    expect(page.locator('br')).to_have_count(1)

    pane.renderer_options = {'html': False}
    expect(page.locator('b')).to_have_count(0)
    expect(page.locator('p').last).to_have_text('<b>x</b>')

    pane.renderer = 'markdown'
    expect(page.locator('.header-anchor')).to_have_count(0)
