"""
Color palettes for highlighted code.

Every Pygments token class in markdown.css takes its color from a variable
named after the token, e.g. ``--code-keyword-namespace`` for
``Keyword.Namespace``, which falls back to the variable of its parent token,
e.g. ``--code-keyword``, and finally to Panel's own color for that class.
The theme CSS defines Panel's palette, the same in the default and the dark
theme. A code theme sets the variable of every token on a component, using
``light-dark()`` where it has a different color for the light and the dark
color scheme.
"""
from __future__ import annotations

import functools
import typing as t

#: The Pygments tokens that markdown.css colors, 'Text' is the color of
#: code that is not inside a token.
CODE_TOKENS: tuple[str, ...] = (
    'Text', 'Text.Whitespace', 'Escape', 'Error', 'Other',
    'Keyword', 'Keyword.Constant', 'Keyword.Declaration', 'Keyword.Namespace',
    'Keyword.Pseudo', 'Keyword.Reserved', 'Keyword.Type',
    'Name', 'Name.Attribute', 'Name.Builtin', 'Name.Builtin.Pseudo', 'Name.Class',
    'Name.Constant', 'Name.Decorator', 'Name.Entity', 'Name.Exception',
    'Name.Function', 'Name.Function.Magic', 'Name.Property', 'Name.Label',
    'Name.Namespace', 'Name.Other', 'Name.Tag', 'Name.Variable',
    'Name.Variable.Class', 'Name.Variable.Global', 'Name.Variable.Instance',
    'Name.Variable.Magic',
    'Literal', 'Literal.Date', 'Literal.String', 'Literal.String.Affix',
    'Literal.String.Backtick', 'Literal.String.Char', 'Literal.String.Delimiter',
    'Literal.String.Doc', 'Literal.String.Double', 'Literal.String.Escape',
    'Literal.String.Heredoc', 'Literal.String.Interpol', 'Literal.String.Other',
    'Literal.String.Regex', 'Literal.String.Single', 'Literal.String.Symbol',
    'Literal.Number', 'Literal.Number.Bin', 'Literal.Number.Float',
    'Literal.Number.Hex', 'Literal.Number.Integer', 'Literal.Number.Integer.Long',
    'Literal.Number.Oct',
    'Operator', 'Operator.Word', 'Punctuation', 'Punctuation.Marker',
    'Comment', 'Comment.Hashbang', 'Comment.Multiline', 'Comment.Preproc',
    'Comment.PreprocFile', 'Comment.Single', 'Comment.Special',
    'Generic', 'Generic.Deleted', 'Generic.Emph', 'Generic.Error',
    'Generic.Heading', 'Generic.Inserted', 'Generic.Output', 'Generic.Prompt',
    'Generic.Strong', 'Generic.Subheading', 'Generic.EmphStrong',
    'Generic.Traceback',
)

Palette = dict[str, str]


def token_variable(token: str) -> str:
    """
    Returns the name of the variable of a Pygments token without its
    ``--code-`` prefix, e.g. 'keyword-namespace' for 'Keyword.Namespace'.
    """
    return token.lower().replace('.', '-')


def _lineage(token: str) -> list[str]:
    parts = token.split('.')
    return ['.'.join(parts[:i]) for i in range(len(parts), 0, -1)]


#: Panel's palette, which the default and dark theme CSS define. It only
#: lists the tokens whose color differs from the color of their parent,
#: Generic.EmphStrong keeps the color of the code text.
PANEL_DARK: Palette = {
    'highlight-bg': '#2c3b41',
    'text-whitespace': '#eeffff',
    'escape': '#89ddff',
    'error': '#ff5370',
    'keyword': '#bb80b3',
    'keyword-constant': '#89ddff',
    'keyword-namespace': '#89ddff',
    'keyword-pseudo': '#89ddff',
    'name': '#eeffff',
    'name-attribute': '#bb80b3',
    'name-builtin': '#82aaff',
    'name-builtin-pseudo': '#89ddff',
    'name-class': '#ffcb6b',
    'name-decorator': '#82aaff',
    'name-entity': '#89ddff',
    'name-exception': '#ffcb6b',
    'name-function': '#82aaff',
    'name-property': '#ffcb6b',
    'name-label': '#82aaff',
    'name-namespace': '#ffcb6b',
    'name-other': '#efffff',
    'name-tag': '#ff5370',
    'name-variable': '#89ddff',
    'name-variable-magic': '#82aaff',
    'literal': '#c3e88d',
    'literal-string-affix': '#bb80b3',
    'literal-string-delimiter': '#eeffff',
    'literal-string-doc': '#546e7a',
    'literal-string-escape': '#eeffff',
    'literal-string-interpol': '#89ddff',
    'literal-string-regex': '#89ddff',
    'literal-string-symbol': '#89ddff',
    'literal-number': '#f78c6c',
    'operator': '#89ddff',
    'punctuation': '#89ddff',
    'comment': '#546e7a',
    'generic': '#efffff',
    'generic-deleted': '#ff5370',
    'generic-emph': '#89ddff',
    'generic-error': '#ff5370',
    'generic-heading': '#c3e88d',
    'generic-inserted': '#c3e88d',
    'generic-output': '#546e7a',
    'generic-prompt': '#ffcb6b',
    'generic-strong': '#ff5370',
    'generic-subheading': '#89ddff',
    'generic-emphstrong': 'var(--code-text-color)',
    'generic-traceback': '#ff5370',
}

#: A GitHub style light palette, the light half of the 'github' code theme.
PANEL_LIGHT: Palette = {
    'block-bg': '#f6f8fa',
    'highlight-bg': '#fff8c5',
    'text': '#24292f',
    'error': '#82071e',
    'keyword': '#cf222e',
    'keyword-constant': '#0550ae',
    'name': '#24292f',
    'name-class': '#953800',
    'name-decorator': '#8250df',
    'name-exception': '#953800',
    'name-function': '#8250df',
    'literal-string': '#0a3069',
    'literal-number': '#0550ae',
    'operator': '#24292f',
    'comment': '#6e7781',
    'generic': '#24292f',
    'generic-deleted': '#82071e',
    'generic-error': '#82071e',
    'generic-inserted': '#0a3069',
    'generic-traceback': '#82071e',
}

#: Named code themes, each a light and a dark palette or Pygments style.
#: The Pygments styles they use need Pygments 2.13 or later.
CODE_THEMES: dict[str, tuple[str | Palette, str | Palette]] = {
    'default': (PANEL_DARK, PANEL_DARK),
    'github': (PANEL_LIGHT, 'github-dark'),
    'gruvbox': ('gruvbox-light', 'gruvbox-dark'),
    'paraiso': ('paraiso-light', 'paraiso-dark'),
    'solarized': ('solarized-light', 'solarized-dark'),
    'stata': ('stata-light', 'stata-dark'),
}


def _luminance(color: str) -> float:
    color = color.lstrip('#')
    if len(color) == 3:
        color = ''.join(c * 2 for c in color)
    r, g, b = (int(color[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255


def resolve_palette(palette: Palette) -> Palette:
    """
    Returns the color of every token of a palette that only lists some,
    the way markdown.css resolves them: a token without a color takes the
    color of its closest parent that has one, or else the text color.
    """
    text = palette.get('text', 'var(--code-text-color)')
    resolved = {
        'block-bg': palette.get('block-bg', 'var(--code-bg-color)'),
        'highlight-bg': palette['highlight-bg'],
    }
    for token in CODE_TOKENS:
        resolved[token_variable(token)] = next(
            (palette[var] for var in map(token_variable, _lineage(token)) if var in palette), text
        )
    return resolved


@functools.cache
def _pygments_style(style_name: str) -> t.Any:
    try:
        from pygments.styles import get_style_by_name
        from pygments.util import ClassNotFound
    except ImportError as e:
        raise ImportError('Using a Pygments style as code_theme requires pygments.') from e
    try:
        return get_style_by_name(style_name)
    except ClassNotFound:
        raise ValueError(
            f'Unknown code theme {style_name!r}, use one of {sorted(CODE_THEMES)}, '
            'the name of a Pygments style or a (light, dark) tuple of them.'
        ) from None


@functools.cache
def _token_styles(style_name: str) -> dict[str, tuple[str, dict[str, t.Any]]]:
    """
    Returns the CSS class and the Pygments style of every token.
    """
    from pygments.token import STANDARD_TYPES, string_to_tokentype
    style = _pygments_style(style_name)
    styles = {}
    for token in CODE_TOKENS:
        # Older Pygments versions lack some tokens, e.g. Generic.EmphStrong,
        # which then take the style of their parent.
        for name in _lineage(token):
            try:
                token_style = style.style_for_token(string_to_tokentype(name))
            except KeyError:
                continue
            styles[token] = (STANDARD_TYPES.get(string_to_tokentype(token), ''), token_style)
            break
    return styles


def pygments_palette(style_name: str) -> Palette:
    """
    Returns the color of every token in a Pygments style.

    Tokens the style leaves uncolored take the color of its text, or
    black or white, whichever suits its background, if the text has
    none either.
    """
    return _pygments_palette(style_name).copy()


@functools.cache
def _pygments_palette(style_name: str) -> Palette:
    style = _pygments_style(style_name)
    styles = _token_styles(style_name)
    background = style.background_color
    text = styles['Text'][1]['color']
    if not text:
        text = '000000' if _luminance(background) > 0.5 else 'ffffff'
    palette = {'block-bg': background, 'highlight-bg': style.highlight_color}
    for token, (_, token_style) in styles.items():
        color = token_style['color']
        if token == 'Error':
            color = token_style['border'] or color
        palette[token_variable(token)] = f'#{color or text}'
    return palette


def _pygments_fonts(style_name: str) -> dict[tuple[str, str], str]:
    fonts = {}
    for cls, token_style in _token_styles(style_name).values():
        if cls:
            fonts[(cls, 'font-weight')] = 'bold' if token_style['bold'] else 'normal'
            fonts[(cls, 'font-style')] = 'italic' if token_style['italic'] else 'normal'
    return fonts


def _source(name: str, scheme: int) -> str | Palette:
    return CODE_THEMES[name][scheme] if name in CODE_THEMES else name


@functools.cache
def _palette(name: str, scheme: int) -> Palette:
    source = _source(name, scheme)
    return resolve_palette(source) if isinstance(source, dict) else _pygments_palette(source)


def _theme_names(theme: str | tuple[str, str]) -> tuple[str, str]:
    if isinstance(theme, tuple):
        if len(theme) != 2 or not all(isinstance(name, str) for name in theme):
            raise ValueError(
                f'A code theme tuple must hold a light and a dark theme name, not {theme!r}.'
            )
        return theme
    elif isinstance(theme, str):
        return theme, theme
    raise ValueError(f'A code theme must be a name or a (light, dark) tuple, not {theme!r}.')


def code_theme_palettes(theme: str | tuple[str, str]) -> tuple[Palette, Palette]:
    """
    Returns the light and the dark palette of a code theme, which map
    the variable of every token, without its ``--code-`` prefix, to its
    color.

    The theme takes the same values as ``code_theme_css``. Panel's own
    palette refers to ``var(--code-bg-color)`` and
    ``var(--code-text-color)`` for its block background and text color.
    """
    light, dark = _theme_names(theme)
    return dict(_palette(light, 0)), dict(_palette(dark, 1))


@functools.cache
def _code_theme_css(light: str, dark: str) -> str:
    light_source, dark_source = _source(light, 0), _source(dark, 1)
    light_palette, dark_palette = _palette(light, 0), _palette(dark, 1)
    declarations = []
    for var, light_color in light_palette.items():
        dark_color = dark_palette[var]
        value = light_color if light_color == dark_color else f'light-dark({light_color}, {dark_color})'
        declarations.append(f'  --code-{var}: {value};')
    # light-dark() resolves where a color is used, so the code blocks
    # pick the color scheme, which the dark theme sets for them.
    css = (
        ':host {\n' + '\n'.join(declarations) + '\n}\n'
        '.codehilite {\n  color-scheme: var(--code-color-scheme);\n}\n'
    )
    # Bold and italic cannot follow the color scheme, so the styles only
    # replace Panel's where both use the same.
    if isinstance(light_source, dict) or isinstance(dark_source, dict):
        return css
    light_fonts, dark_fonts = _pygments_fonts(light_source), _pygments_fonts(dark_source)
    rules: dict[tuple[str, str], list[str]] = {}
    for (cls, prop), value in light_fonts.items():
        if dark_fonts.get((cls, prop)) == value:
            rules.setdefault((prop, value), []).append(f'.{cls}')
    for (prop, value), classes in rules.items():
        css += f'.codehilite :is({", ".join(classes)}) {{\n  {prop}: {value};\n}}\n'
    return css


def code_theme_css(theme: str | tuple[str, str]) -> str:
    """
    Returns a stylesheet that applies the code theme to a component.

    The theme is the name of one of the CODE_THEMES or of a Pygments
    style, or a (light, dark) tuple of them, where each name picks its
    palette for that color scheme. 'default' is Panel's own palette, in
    a tuple too, and on its own returns an empty stylesheet so that the
    theme keeps defining the colors.
    """
    if theme == 'default':
        return ''
    return _code_theme_css(*_theme_names(theme))
