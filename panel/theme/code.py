"""
Color palettes for highlighted code.

Code blocks are colored through a fixed set of role variables, e.g.
``--code-keyword``, which the theme defines for the light and the dark
color scheme. A code theme overrides these variables on a component,
using ``light-dark()`` where it has a value for each scheme, so that it
keeps following the color scheme of the page.
"""
from __future__ import annotations

import functools

#: Role variables and the Pygments token each one is taken from.
CODE_ROLES: dict[str, str] = {
    'block-bg': 'background',
    'highlight-bg': 'highlight',
    'name': 'Name',
    'generic': 'Generic',
    'comment': 'Comment',
    'keyword': 'Keyword',
    'constant': 'Keyword.Constant',
    'operator': 'Operator',
    'string': 'Literal.String',
    'number': 'Literal.Number',
    'function': 'Name.Function',
    'class': 'Name.Class',
    'error': 'Error',
}

#: Panel's own palettes, also declared in the default and dark theme CSS.
PANEL_LIGHT: dict[str, str] = {
    'block-bg': '#f6f8fa',
    'highlight-bg': '#fff8c5',
    'name': '#24292f',
    'generic': '#24292f',
    'comment': '#6e7781',
    'keyword': '#cf222e',
    'constant': '#0550ae',
    'operator': '#24292f',
    'string': '#0a3069',
    'number': '#0550ae',
    'function': '#8250df',
    'class': '#953800',
    'error': '#82071e',
}

PANEL_DARK: dict[str, str] = {
    'block-bg': '#263238',
    'highlight-bg': '#2c3b41',
    'name': '#eeffff',
    'generic': '#efffff',
    'comment': '#546e7a',
    'keyword': '#bb80b3',
    'constant': '#89ddff',
    'operator': '#89ddff',
    'string': '#c3e88d',
    'number': '#f78c6c',
    'function': '#82aaff',
    'class': '#ffcb6b',
    'error': '#ff5370',
}

Palette = dict[str, str]

#: Named code themes, each a light and a dark palette or Pygments style.
#: The Pygments styles they use need Pygments 2.13 or later.
CODE_THEMES: dict[str, tuple[str | Palette, str | Palette]] = {
    'default': (PANEL_LIGHT, PANEL_DARK),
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


@functools.cache
def pygments_palette(style_name: str) -> Palette:
    """
    Returns the role colors of a Pygments style.

    Roles the style leaves uncolored take the color of its text, or
    black or white, whichever suits its background, if the text has
    none either.
    """
    try:
        from pygments.styles import get_style_by_name
        from pygments.token import string_to_tokentype
        from pygments.util import ClassNotFound
    except ImportError as e:
        raise ImportError('Using a Pygments style as code_theme requires pygments.') from e
    try:
        style = get_style_by_name(style_name)
    except ClassNotFound:
        raise ValueError(
            f'Unknown code theme {style_name!r}, use one of {sorted(CODE_THEMES)}, '
            'the name of a Pygments style or a (light, dark) tuple of them.'
        ) from None
    background = style.background_color
    text = style.style_for_token(string_to_tokentype('Text'))['color']
    if not text:
        text = '000000' if _luminance(background) > 0.5 else 'ffffff'
    palette = {'block-bg': background, 'highlight-bg': style.highlight_color}
    for role, token in CODE_ROLES.items():
        if role not in palette:
            color = style.style_for_token(string_to_tokentype(token))['color'] or text
            palette[role] = f'#{color}'
    return palette


def _palette(name: str, scheme: int) -> Palette:
    source = CODE_THEMES[name][scheme] if name in CODE_THEMES else name
    return source if isinstance(source, dict) else pygments_palette(source)


def code_theme_css(theme: str | tuple[str, str]) -> str:
    """
    Returns a stylesheet that applies the code theme to a component.

    The theme is the name of one of the CODE_THEMES or of a Pygments
    style, or a (light, dark) tuple of them, where each name picks its
    palette for that color scheme. 'default' is Panel's own palette, in
    a tuple too, and on its own returns an empty stylesheet so that the
    theme keeps defining the colors.
    """
    if isinstance(theme, tuple):
        if len(theme) != 2 or not all(isinstance(name, str) for name in theme):
            raise ValueError(
                f'A code theme tuple must hold a light and a dark theme name, not {theme!r}.'
            )
        light, dark = theme
    elif isinstance(theme, str):
        if theme == 'default':
            return ''
        light = dark = theme
    else:
        raise ValueError(f'A code theme must be a name or a (light, dark) tuple, not {theme!r}.')
    light_palette, dark_palette = _palette(light, 0), _palette(dark, 1)
    declarations = []
    for role in CODE_ROLES:
        light_color, dark_color = light_palette[role], dark_palette[role]
        value = light_color if light_color == dark_color else f'light-dark({light_color}, {dark_color})'
        declarations.append(f'  --code-{role}: {value};')
    return ':host {\n' + '\n'.join(declarations) + '\n}'
