import pathlib
import re

import pytest

from panel.theme.code import (
    CODE_TOKENS, PANEL_DARK, PANEL_LIGHT, _code_theme_css, code_theme_css,
    code_theme_palettes, pygments_palette, resolve_palette, token_variable,
)

CSS = pathlib.Path(__file__).parents[2] / 'theme' / 'css'
MARKDOWN_CSS = pathlib.Path(__file__).parents[2] / 'dist' / 'css' / 'markdown.css'


def _declarations(css):
    return dict(re.findall(r'--code-([\w-]+): ([^;]+);', css))


def _token_rules():
    css = re.sub(r'\s+', ' ', MARKDOWN_CSS.read_text())
    return re.findall(
        r'\.codehilite \.(\w+) \{ (?:color: |border: 1px solid )(var\(.*?\));[^}]*\} /\* ([\w.]+) \*/', css
    )


@pytest.mark.parametrize('theme', ['default.css', 'dark.css'])
def test_theme_css_matches_panel_palette(theme):
    declared = _declarations((CSS / theme).read_text())
    assert declared.pop('bg-color') == '#263238'
    assert declared.pop('text-color') == '#82aaff'
    declared.pop('color-scheme', None)
    assert declared == PANEL_DARK


def test_only_dark_theme_sets_code_color_scheme():
    assert _declarations((CSS / 'dark.css').read_text())['color-scheme'] == 'dark'
    assert 'color-scheme' not in _declarations((CSS / 'default.css').read_text())
    assert not re.search(r'(?<!-)color-scheme:', (CSS / 'dark.css').read_text())


def test_markdown_css_falls_back_to_panel_palette():
    resolved = resolve_palette(PANEL_DARK)
    rules = _token_rules()
    assert {token for _, _, token in rules} == set(CODE_TOKENS) - {'Text'}
    for cls, value, token in rules:
        parents = token.split('.')
        chain = [f'--code-{token_variable(".".join(parents[:i]))}' for i in range(len(parents), 0, -1)]
        assert re.findall(r'var\(\s*(--code-[\w-]+)', value) == chain, cls
        literal = re.search(r'#\w+', value)
        expected = resolved[token_variable(token)]
        # Classes without a color of their own inherit the code text color
        assert (literal.group() if literal else 'var(--code-text-color)') == expected, cls


def test_code_tokens_are_pygments_tokens():
    token = pytest.importorskip('pygments.token')
    standard = {'.'.join(tokentype) for tokentype in token.STANDARD_TYPES}
    assert set(CODE_TOKENS) <= standard
    assert standard - set(CODE_TOKENS) == {''}


def test_resolve_palette_inherits_from_parent_tokens():
    resolved = resolve_palette(PANEL_LIGHT)
    assert resolved['keyword-namespace'] == PANEL_LIGHT['keyword']
    assert resolved['name-function-magic'] == PANEL_LIGHT['name-function']
    assert resolved['punctuation'] == PANEL_LIGHT['text']
    assert resolve_palette(PANEL_DARK)['text'] == 'var(--code-text-color)'
    assert resolve_palette(PANEL_DARK)['block-bg'] == 'var(--code-bg-color)'


def test_pygments_palettes_are_complete():
    pygments = pytest.importorskip('pygments.styles')
    tokens = set(resolve_palette(PANEL_DARK))
    for style in pygments.get_all_styles():
        assert set(pygments_palette(style)) == tokens, style


@pytest.mark.parametrize(('style', 'text'), [('friendly', '#000000'), ('monokai', '#f8f8f2')])
def test_pygments_palette_text_fallback(style, text):
    pytest.importorskip('pygments')
    assert pygments_palette(style)['text'] == text


def test_pygments_palette_follows_pygments_styles():
    pytest.importorskip('pygments')
    from pygments.styles import get_style_by_name
    from pygments.token import string_to_tokentype
    style = get_style_by_name('github-dark')
    palette = pygments_palette('github-dark')
    for token in CODE_TOKENS:
        color = style.style_for_token(string_to_tokentype(token))['color']
        if color and token != 'Error':
            assert palette[token_variable(token)] == f'#{color}', token


def test_pygments_palette_returns_a_copy():
    pytest.importorskip('pygments')
    palette = pygments_palette('monokai')
    keyword = palette['keyword']
    palette['keyword'] = '#123456'

    _code_theme_css.cache_clear()
    assert _declarations(code_theme_css('monokai'))['keyword'] == keyword
    assert pygments_palette('monokai')['keyword'] == keyword


def test_code_theme_css_default_is_empty():
    assert code_theme_css('default') == ''


def test_code_theme_css_pygments_style_in_both_schemes():
    pytest.importorskip('pygments')
    css = code_theme_css('monokai')
    declared = _declarations(css)
    assert declared['block-bg'] == '#272822'
    assert 'light-dark' not in ''.join(declared.values())
    assert '.codehilite {\n  color-scheme: var(--code-color-scheme);\n}' in css


def test_code_theme_css_carries_pygments_fonts():
    pytest.importorskip('pygments')
    rules = re.findall(r'\.codehilite :is\(([^)]*)\) \{\n  (font-[\w]+): (\w+);', code_theme_css('monokai'))
    fonts = {(prop, value): classes.split(', ') for classes, prop, value in rules}
    assert '.k' in fonts['font-weight', 'normal']
    assert '.gs' in fonts['font-weight', 'bold']
    assert '.ge' in fonts['font-style', 'italic']


def test_code_theme_css_keeps_panel_fonts_unless_both_schemes_agree():
    pytest.importorskip('pygments')
    assert 'font-' not in code_theme_css('github')
    assert 'font-' not in code_theme_css(('monokai', 'default'))
    css = code_theme_css('gruvbox')
    assert '.ges' not in css and '.gs' in css


def test_code_theme_css_tuple_resolves_presets_per_scheme():
    pytest.importorskip('pygments')
    declared = _declarations(code_theme_css(('github', 'solarized')))
    assert declared['block-bg'] == f"light-dark({PANEL_LIGHT['block-bg']}, #002b36)"


def test_code_theme_css_tuple_default_is_panel_palette():
    pytest.importorskip('pygments')
    declared = _declarations(code_theme_css(('monokai', 'default')))
    assert declared['keyword'] == f"light-dark(#66d9ef, {PANEL_DARK['keyword']})"
    assert declared['block-bg'] == 'light-dark(#272822, var(--code-bg-color))'
    declared = _declarations(code_theme_css(('default', 'default')))
    assert declared['keyword'] == PANEL_DARK['keyword']


@pytest.mark.parametrize('theme', [('monokai',), ('monokai', 'monokai', 'monokai'), ('monokai', 1)])
def test_code_theme_css_invalid_tuple(theme):
    with pytest.raises(ValueError, match='light and a dark'):
        code_theme_css(theme)


def test_code_theme_css_unknown_name():
    pytest.importorskip('pygments')
    with pytest.raises(ValueError, match="Unknown code theme 'nope'"):
        code_theme_css(('monokai', 'nope'))


def test_code_theme_palettes_default_is_panel_palette():
    light, dark = code_theme_palettes('default')
    assert light == dark == resolve_palette(PANEL_DARK)


def test_code_theme_palettes_preset_per_scheme():
    pytest.importorskip('pygments')
    light, dark = code_theme_palettes('github')
    assert light == resolve_palette(PANEL_LIGHT)
    assert dark == pygments_palette('github-dark')


def test_code_theme_palettes_pygments_style_in_both_schemes():
    pytest.importorskip('pygments')
    assert code_theme_palettes('monokai') == (pygments_palette('monokai'),) * 2


def test_code_theme_palettes_tuple_resolves_presets_per_scheme():
    pytest.importorskip('pygments')
    light, dark = code_theme_palettes(('solarized', 'default'))
    assert light == pygments_palette('solarized-light')
    assert dark == resolve_palette(PANEL_DARK)


def test_code_theme_palettes_match_code_theme_css():
    pytest.importorskip('pygments')
    light, dark = code_theme_palettes(('github', 'monokai'))
    declared = _declarations(code_theme_css(('github', 'monokai')))
    assert set(declared) == set(light) == set(dark)
    assert declared['keyword'] == f"light-dark({light['keyword']}, {dark['keyword']})"


def test_code_theme_palettes_returns_copies():
    pytest.importorskip('pygments')
    code_theme_palettes('monokai')[0]['keyword'] = '#000000'
    assert code_theme_palettes('monokai')[0]['keyword'] == pygments_palette('monokai')['keyword']


@pytest.mark.parametrize('theme', [('monokai',), ('monokai', 1), None, 1])
def test_code_theme_palettes_invalid(theme):
    with pytest.raises(ValueError, match='code theme'):
        code_theme_palettes(theme)


def test_code_theme_palettes_unknown_name():
    pytest.importorskip('pygments')
    with pytest.raises(ValueError, match="Unknown code theme 'nope'"):
        code_theme_palettes('nope')
