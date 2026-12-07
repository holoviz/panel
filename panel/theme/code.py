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

_GITHUB_LIGHT: dict[str, str] = {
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

#: Named code themes, each a light and a dark palette or Pygments style.
CODE_THEMES: dict[str, tuple[str | dict[str, str] | None, str | dict[str, str] | None]] = {
    'default': (None, None),
    'github': (_GITHUB_LIGHT, 'github-dark'),
    'gruvbox': ('gruvbox-light', 'gruvbox-dark'),
    'paraiso': ('paraiso-light', 'paraiso-dark'),
    'solarized': ('solarized-light', 'solarized-dark'),
    'stata': ('stata-light', 'stata-dark'),
}


@functools.cache
def pygments_palette(style_name: str) -> dict[str, str]:
    """
    Returns the role colors of a Pygments style.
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
    default = style.style_for_token(string_to_tokentype('Text'))['color']
    palette = {
        'block-bg': style.background_color,
        'highlight-bg': style.highlight_color,
    }
    for role, token in CODE_ROLES.items():
        if role in palette:
            continue
        color = style.style_for_token(string_to_tokentype(token))['color'] or default
        if color:
            palette[role] = f'#{color}'
    if default:
        palette.setdefault('name', f'#{default}')
    return palette


def _palette(source: str | dict[str, str] | None) -> dict[str, str]:
    if source is None:
        return {}
    if isinstance(source, dict):
        return source
    return pygments_palette(source)


def code_theme_css(theme: str | tuple[str, str]) -> str:
    """
    Returns a stylesheet that applies the code theme to a component.

    The theme is the name of one of the CODE_THEMES, which provide a
    palette for each color scheme, the name of a Pygments style, used
    for both color schemes, or a tuple of a light and a dark Pygments
    style.
    """
    light: str | dict[str, str] | None
    dark: str | dict[str, str] | None
    if isinstance(theme, (tuple, list)):
        light, dark = theme
    elif theme in CODE_THEMES:
        light, dark = CODE_THEMES[theme]
    else:
        light = dark = theme
    light_palette, dark_palette = _palette(light), _palette(dark)
    declarations = []
    for role in CODE_ROLES:
        light_color, dark_color = light_palette.get(role), dark_palette.get(role)
        if light_color is None and dark_color is None:
            continue
        light_color = light_color or dark_color
        dark_color = dark_color or light_color
        value = light_color if light_color == dark_color else f'light-dark({light_color}, {dark_color})'
        declarations.append(f'  --code-{role}: {value};')
    if not declarations:
        return ''
    return ':host {\n' + '\n'.join(declarations) + '\n}'
