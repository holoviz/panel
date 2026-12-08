import pathlib
import re

import pytest

from panel.theme.code import (
    CODE_ROLES, PANEL_DARK, PANEL_LIGHT, code_theme_css, pygments_palette,
)

CSS = pathlib.Path(__file__).parents[2] / 'theme' / 'css'


def _declarations(css):
    return dict(re.findall(r'--code-([\w-]+): ([^;]+);', css))


def test_default_theme_css_matches_panel_palettes():
    declared = _declarations((CSS / 'default.css').read_text())
    for role in CODE_ROLES:
        if role != 'block-bg':
            assert declared[role] == f'light-dark({PANEL_LIGHT[role]}, {PANEL_DARK[role]})'
    assert declared['bg-color'] == f"light-dark({PANEL_LIGHT['block-bg']}, {PANEL_DARK['block-bg']})"
    assert declared['block-bg'] == 'var(--code-bg-color)'


def test_dark_theme_css_matches_panel_palette():
    declared = _declarations((CSS / 'dark.css').read_text())
    for role in CODE_ROLES:
        if role != 'block-bg':
            assert declared[role] == PANEL_DARK[role]
    assert declared['bg-color'] == PANEL_DARK['block-bg']
    assert declared['block-bg'] == 'var(--code-bg-color)'


def test_pygments_palettes_are_complete():
    pygments = pytest.importorskip('pygments.styles')
    for style in pygments.get_all_styles():
        assert set(pygments_palette(style)) == set(CODE_ROLES), style


@pytest.mark.parametrize(('style', 'text'), [('friendly', '#000000'), ('monokai', '#f8f8f2')])
def test_pygments_palette_text_fallback(style, text):
    pytest.importorskip('pygments')
    assert pygments_palette(style)['name'] == text


def test_code_theme_css_default_is_empty():
    assert code_theme_css('default') == ''


def test_code_theme_css_pygments_style_in_both_schemes():
    pytest.importorskip('pygments')
    declared = _declarations(code_theme_css('monokai'))
    assert declared['block-bg'] == '#272822'
    assert 'light-dark' not in ''.join(declared.values())


def test_code_theme_css_tuple_resolves_presets_per_scheme():
    pytest.importorskip('pygments')
    declared = _declarations(code_theme_css(('github', 'solarized')))
    assert declared['block-bg'] == f"light-dark({PANEL_LIGHT['block-bg']}, #002b36)"


def test_code_theme_css_tuple_default_is_panel_palette():
    pytest.importorskip('pygments')
    declared = _declarations(code_theme_css(('monokai', 'default')))
    assert declared['keyword'] == f"light-dark(#66d9ef, {PANEL_DARK['keyword']})"
    declared = _declarations(code_theme_css(('default', 'default')))
    assert declared['keyword'] == f"light-dark({PANEL_LIGHT['keyword']}, {PANEL_DARK['keyword']})"


@pytest.mark.parametrize('theme', [('monokai',), ('monokai', 'monokai', 'monokai'), ('monokai', 1)])
def test_code_theme_css_invalid_tuple(theme):
    with pytest.raises(ValueError, match='light and a dark'):
        code_theme_css(theme)


def test_code_theme_css_unknown_name():
    pytest.importorskip('pygments')
    with pytest.raises(ValueError, match="Unknown code theme 'nope'"):
        code_theme_css(('monokai', 'nope'))
