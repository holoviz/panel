"""
Bootstrap inspired Alerts

See https://getbootstrap.com/docs/4.0/components/alerts/
"""
from __future__ import annotations

import html
import typing as t

import param

from ..io.resources import CDN_DIST
from .markup import Markdown

if t.TYPE_CHECKING:
    from collections.abc import Mapping

ALERT_TYPES = [
    "primary", "secondary", "success", "danger",
    "warning", "info", "light", "dark"
]


class Alert(Markdown):
    """
    The `Alert` pane allows providing contextual feedback messages for typical
    user actions. The Alert supports markdown strings, or plain text if
    `escape=True`.

    Reference: https://panel.holoviz.org/reference/panes/Alert.html

    :Example:

    >>> Alert('Some important message', alert_type='warning')
    """

    alert_type: t.Literal[
        "primary", "secondary", "success", "danger",
        "warning", "info", "light", "dark"
    ] = param.Selector(default="primary", objects=ALERT_TYPES, doc="""
        The type of Alert and one of 'primary', 'secondary', 'success', 'danger',
        'warning', 'info', 'light', 'dark'.""")  # type: ignore[assignment, ty:invalid-assignment]

    escape = param.Boolean(default=False, doc="""
        Whether to render the object as preformatted plain text, escaping
        any HTML and skipping Markdown and math rendering, e.g. to display
        untrusted text such as error messages.""")

    priority: t.ClassVar[float | bool | None] = 0

    _rename: t.ClassVar[Mapping[str, str | None]] = {'alert_type': None, 'escape': None}

    _rerender_params: t.ClassVar[list[str]] = [*Markdown._rerender_params, 'escape']

    _stylesheets: t.ClassVar[list[str]] = [
        f'{CDN_DIST}css/alerts.css'
    ]

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        priority = Markdown.applies(object)
        return 0 if priority else False

    def __init__(self, object=None, **params):
        if "sizing_mode" not in params and "width" not in params:
            params["sizing_mode"] = "stretch_width"
        super().__init__(object, **params)

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        if not self.escape:
            return super()._transform_object(obj)
        text = '' if obj is None else str(obj)
        return dict(object=html.escape(f'<pre class="alert-text">{html.escape(text)}</pre>'))

    def _process_param_change(self, params):
        if 'css_classes' in params or 'alert_type' in params:
            params['css_classes'] = self.css_classes + [
                'alert', f'alert-{self.alert_type}'
            ]
        props = super()._process_param_change(params)
        if 'text' in props or 'disable_math' in props:
            # MathJax would otherwise typeset TeX in the escaped text
            props['disable_math'] = self.escape or self.disable_math
        return props
