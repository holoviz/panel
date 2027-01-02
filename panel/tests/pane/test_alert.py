"""In this module we test the functionality of the alerts"""
from html import escape

import pytest

import panel as pn

from panel.pane import Alert
from panel.pane.alert import ALERT_TYPES


@pytest.mark.parametrize(["alert_type"], [(alert_type,) for alert_type in ALERT_TYPES])
def test_alert_type_change(alert_type, document, comm):
    """Test that an alert can change alert_type"""
    alert = Alert("This is some text")

    model = alert.get_root(document, comm)

    alert.alert_type = alert_type
    assert set(model.css_classes) == {"alert", f"alert-{alert_type}", "markdown"}


TRACEBACK = """\
Traceback (most recent call last):
  File "app.py", line 3, in <module>
    x = a * b * c
# not a heading
    indented_code()
KeyError: '`<img src=x onerror=alert(1)>` _not emphasis_ **not bold**'
"""


def test_alert_escape_renders_text(document, comm):
    alert = Alert(TRACEBACK, escape=True)

    model = alert.get_root(document, comm)

    assert model.text == escape(f'<pre class="alert-text">{escape(TRACEBACK)}</pre>')


def test_alert_escape_toggle(document, comm):
    alert = Alert('<b>bold</b>')

    model = alert.get_root(document, comm)

    assert '<b>bold</b>' in alert._raw_html
    alert.escape = True
    assert model.text == escape('<pre class="alert-text">&lt;b&gt;bold&lt;/b&gt;</pre>')
    alert.escape = False
    assert '<b>bold</b>' in alert._raw_html


def test_alert_escape_none(document, comm):
    alert = Alert(None, escape=True)

    model = alert.get_root(document, comm)

    assert model.text == escape('<pre class="alert-text"></pre>')


def test_alert_escape_disables_math(document, comm):
    alert = Alert("$$\\href{javascript:alert(1)}{x}$$", escape=True)

    model = alert.get_root(document, comm)

    assert model.disable_math
    alert.disable_math = False
    assert model.disable_math
    alert.escape = False
    assert not model.disable_math
    alert.escape = True
    assert model.disable_math


def test_alert_rerender_markdown_params(document, comm):
    alert = Alert('# Heading\n\none\ntwo\n\n<b>x</b>')
    model = alert.get_root(document, comm)

    alert.hard_line_break = True
    assert '&lt;br /&gt;' in model.text

    alert.renderer_options = {'html': False}
    assert '&amp;lt;b&amp;gt;x&amp;lt;/b&amp;gt;' in model.text

    alert.renderer_options = {}
    assert '&lt;b&gt;x&lt;/b&gt;' in model.text

    alert.renderer = 'markdown'
    assert 'header-anchor' not in model.text


def manualtest_all_view():
    """Test that we can construct and view all Alerts"""
    alerts = []
    for alert_type in ALERT_TYPES:
        text = f"""\
            This is a **{alert_type}** alert with [an example link](https://panel.holoviz.org/).
            Give it a click if you like."""
        alert = Alert(text, alert_type=alert_type)
        alert_app = pn.Column(
            alert,
            pn.Param(
                alert,
                parameters=["object", "alert_type"],
                widgets={"object":
                pn.widgets.TextAreaInput},
            ),
        )
        alerts.append(alert_app)

        assert "alert" in alert.css_classes
        assert f"alert-{alert_type}" in alert.css_classes

    return pn.Column(*alerts, margin=50)


if pn.state.served:
    pn.extension(sizing_mode="stretch_width")
    manualtest_all_view().servable()
