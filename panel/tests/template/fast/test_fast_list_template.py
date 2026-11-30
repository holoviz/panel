import pytest

from bokeh.document import Document

from panel.io.state import state
from panel.template.fast.list import FastListTemplate
from panel.theme.fast import FastDarkTheme, FastDefaultTheme
from panel.widgets import Button


def test_template_theme_parameter():
    template = FastListTemplate(title="Fast", theme="dark")
    # Not '#3f3f3f' which is for the Vanilla theme

    doc = template.server_doc(Document())
    assert doc.theme._json['attrs']['figure']['background_fill_color']=="#181818"

    assert isinstance(template._design.theme, FastDarkTheme)


@pytest.mark.parametrize('query, theme', [
    (b'dark', FastDarkTheme),
    (b'"dark"', FastDarkTheme),
    (b'<img src=x onerror=alert(1)>', FastDefaultTheme),
    (b'\xff', FastDefaultTheme),
])
def test_template_theme_query_arg(monkeypatch, query, theme):
    monkeypatch.setattr(type(state), 'session_args', property(lambda self: {'theme': [query]}))
    template = FastListTemplate(title="Fast")
    assert isinstance(template._design.theme, theme)


def test_template_unknown_theme_query_arg_keeps_theme_parameter(monkeypatch):
    monkeypatch.setattr(type(state), 'session_args', property(lambda self: {'theme': [b'unknown']}))
    template = FastListTemplate(title="Fast", theme="dark")
    assert isinstance(template._design.theme, FastDarkTheme)


def test_accepts_colors_by_name():
    template = FastListTemplate(
        accent_base_color="red",
        header_background="green",
        header_color="white",
        header_accent_base_color="blue",
    )
    template._update_vars()


def test_accent():
    accent = "yellow"
    template = FastListTemplate(accent=accent)
    assert template.accent_base_color==accent
    assert template.header_background==accent


def test_template_right_sidebar():
    tmpl = FastListTemplate()
    button = Button(label="Click me", color="primary")
    tmpl.right_sidebar.append(button)

    assert len(tmpl._render_items) == 5
    assert f"right_nav-{id(button)}" in tmpl._render_items
