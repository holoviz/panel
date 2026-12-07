import pandas as pd
import pytest

from panel.config import config
from panel.layout import Column
from panel.pane import JSON, Perspective
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button, CodeEditor
from panel.widgets.indicators import Dial

pytest.importorskip("playwright")

pytestmark = pytest.mark.ui

MODEL_THEMES = """() => {
  const themes = {}
  for (const model of Bokeh.documents[0].all_models) {
    const tag = (model.css_classes || []).find(c => c.startsWith('themed-'))
    if (tag) {
      themes[tag] = model.theme
    }
  }
  return themes
}"""

DIAL_LABEL_COLORS = """() => [...Bokeh.documents[0].all_models]
  .filter(m => m.name === 'label_source')
  .map(m => m.data.color[0])
"""

DARK = {'json': 'dark', 'ace': 'github_dark', 'perspective': 'pro-dark'}
LIGHT = {'json': 'light', 'ace': 'github_light_default', 'perspective': 'pro'}


def themed_components(tag):
    return [
        JSON({'a': 1}, css_classes=[f'themed-json-{tag}']),
        CodeEditor(value='x = 1', css_classes=[f'themed-ace-{tag}'], height=50, width=200),
        Perspective(pd.DataFrame({'a': [1, 2]}), css_classes=[f'themed-perspective-{tag}'], height=200, width=300),
        Dial(value=30, height=150, width=150),
    ]


def expected(themes, tags=('before', 'after')):
    return {f'themed-{k}-{tag}': v for tag in tags for k, v in themes.items()}


def themes_match(page, themes, tags=('before', 'after')):
    return page.evaluate(MODEL_THEMES) == expected(themes, tags)


def json_background(page, tag):
    row = page.locator(f'.themed-json-{tag} .json-formatter-row').first
    return row.evaluate('el => getComputedStyle(el).backgroundColor')


def test_themes_follow_session_theme_change(page):
    def app():
        def toggle(event):
            config.theme = 'default' if config.theme == 'dark' else 'dark'
        button = Button(label='Toggle')
        button.on_click(toggle)
        return Column(button, *themed_components('before'))

    serve_component(page, app)

    wait_until(lambda: themes_match(page, LIGHT, ('before',)), page)
    assert page.evaluate(DIAL_LABEL_COLORS) == ['black']

    page.click('.bk-btn')
    wait_until(lambda: themes_match(page, DARK, ('before',)), page)
    wait_until(lambda: page.evaluate(DIAL_LABEL_COLORS) == ['white'], page)

    page.click('.bk-btn')
    wait_until(lambda: themes_match(page, LIGHT, ('before',)), page)
    wait_until(lambda: page.evaluate(DIAL_LABEL_COLORS) == ['black'], page)


def test_explicit_theme_ignores_session_theme_change(page):
    def app():
        def toggle(event):
            config.theme = 'dark'
        button = Button(label='Toggle')
        button.on_click(toggle)
        return Column(button, JSON({'a': 1}, theme='light', css_classes=['themed-json-explicit']))

    serve_component(page, app)

    page.click('.bk-btn')
    page.wait_for_timeout(500)
    assert page.evaluate(MODEL_THEMES) == {'themed-json-explicit': 'light'}


def test_themes_follow_material_page_dark_theme(page, panel_ui):
    def app():
        before = themed_components('before')
        ui_page = panel_ui.Page(dark_theme=True, main=[Column(*before)])
        ui_page.main.append(Column(*themed_components('after')))
        return ui_page

    serve_component(page, app)

    wait_until(lambda: themes_match(page, DARK), page)
    wait_until(lambda: json_background(page, 'before') == 'rgb(30, 30, 30)', page)

    toggle = page.locator('button[aria-label="Toggle theme"]').first
    toggle.click()
    wait_until(lambda: themes_match(page, LIGHT), page)
    wait_until(lambda: json_background(page, 'before') != 'rgb(30, 30, 30)', page)
    wait_until(lambda: page.evaluate(DIAL_LABEL_COLORS) == ['black', 'black'], page)

    toggle.click()
    wait_until(lambda: themes_match(page, DARK), page)
    wait_until(lambda: page.evaluate(DIAL_LABEL_COLORS) == ['white', 'white'], page)
