from __future__ import annotations

import typing as t

from pathlib import Path

import param

from bokeh.models import GlobalImportedStyleSheet, GlobalInlineStyleSheet

from ..config import config as pn_config
from ..custom import _BundledJSComponent
from ..io.resources import (
    CDN_DIST, DIST_DIR, JS_VERSION, LOCAL_DIST, imported_stylesheet,
)
from ..util import HTML_SANITIZER
from .base import ListLike

DOMPURIFY_VERSION = '3.5.2'
JSPANEL_VERSION = '4.16.1'

POSITIONS = [
    'center',
    'left-top',
    'center-top',
    'right-top',
    'right-center',
    'right-bottom',
    'center-bottom',
    'left-bottom',
    'left-center',
]

STATUS = [
    "normalized",
    "maximized",
    "minimized",
    "smallified",
    "smallifiedmax",
    "closed"
]


class FloatPanel(ListLike, _BundledJSComponent):
    """
    A draggable, resizable window containing a vertical list of Panel objects.

    By default the window is positioned relative to its parent. Set
    `contained=False` to float over the page instead. Change `status` to
    minimize, maximize or close the window, or set it to `'normalized'`
    to reopen it.

    Reference: https://panel.holoviz.org/reference/layouts/FloatPanel.html

    :Example:

    >>> import panel as pn
    >>> pn.extension()
    >>> pn.layout.FloatPanel("**I can float**!", position="center", width=300).servable()
    """

    config = param.Dict({}, doc="""
       Additional jsPanel configuration with precedence over
       parameter values.""")

    contained = param.Boolean(default=True, doc="""
       Whether the component is contained within parent container
       or completely free floating.""")

    position: t.Literal[
        'center',
        'left-top',
        'center-top',
        'right-top',
        'right-center',
        'right-bottom',
        'center-bottom',
        'left-bottom',
        'left-center',
    ] = param.Selector(default='right-top', objects=POSITIONS, doc="""
       The initial position in the parent or viewport.""")  # type: ignore[assignment, ty:invalid-assignment]

    offsetx = param.Integer(default=None, doc="""
       Horizontal offset in pixels.""")

    offsety = param.Integer(default=None, doc="""
       Vertical offset in pixels.""")

    theme = param.String(default="primary", doc="""
        The theme which can be one of:

        - Built-ins: 'default', 'primary', 'secondary', 'info',
          'success', 'warning', 'danger', 'light', 'dark' and 'none'
        - HEX, RGB and HSL color values like '#123456' Any
          standardized color name like 'forestgreen' and color names
          from the Material Design Color System like 'purple900'
        - Additionally a theme string may include one of the modifiers
          'filled', 'filledlight', 'filleddark' or 'fillcolor'
          separated from the theme color by a space like 'primary filled'.""")

    status: t.Literal[
        "normalized",
        "maximized",
        "minimized",
        "smallified",
        "smallifiedmax",
        "closed",
    ] = param.Selector(default="normalized", objects=STATUS, doc="""
        The current status of the panel.""")  # type: ignore[assignment, ty:invalid-assignment]

    # The ESM model reserves name for the component class.
    _title = param.String(default=None)

    _bundle = DIST_DIR / 'floatpanel.bundle.js'
    _esm = Path(__file__).with_suffix('.js')
    _esm_css = 'jspanel4/es6module/jspanel.min.css'
    _importmap = {'imports': {
        'jspanel4': f'https://esm.sh/jspanel4@{JSPANEL_VERSION}',
        'dompurify': f'https://esm.sh/dompurify@{DOMPURIFY_VERSION}',
    }}
    _rename = {'name': '_title'}
    _render_policy = 'manual'
    _source_transforms = {'objects': None, '_title': None}
    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/floatpanel.css']

    def __init__(self, *objects, name='', **params):
        super().__init__(*objects, name=name, **params)

    def _process_param_change(self, params):
        props = super()._process_param_change(params)
        if '_title' in props:
            props['_title'] = HTML_SANITIZER.clean(props['_title'])
        return props

    @classmethod
    def _server_css_url(cls, bundle_path):
        # Keep the global and shadow stylesheets on the same versioned URL.
        url = super()._server_css_url(bundle_path)
        return f'./{url}?v={JS_VERSION}' if url.startswith(LOCAL_DIST) else url

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        # Free windows and minimized replacements live outside the shadow root.
        if not self._bundle_path:
            # The view can wait for stylesheet links, but not inline @imports.
            url = f'{pn_config.npm_cdn}/jspanel4@{JSPANEL_VERSION}/es6module/jspanel.min.css'
            props['stylesheets'].append(imported_stylesheet(url))
            sheet = GlobalImportedStyleSheet(url=url)
        elif not (css := props['css_bundle']):
            return props
        elif props['bundle'] == 'url':
            sheet = GlobalImportedStyleSheet(url=css)
        else:
            sheet = GlobalInlineStyleSheet(css=css)
        props['stylesheets'].append(sheet)
        return props
