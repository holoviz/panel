import unittest

from bokeh.models import ImportedStyleSheet

from panel.config import config
from panel.io.notifications import NotificationArea
from panel.io.state import set_curdoc, state
from panel.layout import Column, Row
from panel.pane import Markdown
from panel.template import VanillaTemplate
from panel.theme import Material
from panel.theme.base import Design
from panel.widgets import Button


def test_notification_instantiate_on_config(document):
    with config.set(notifications=True):
        tmpl = VanillaTemplate()

    assert isinstance(tmpl.notifications, NotificationArea)

    tmpl.server_doc(document)
    session_context = unittest.mock.Mock()
    document._session_context = lambda: session_context

    with set_curdoc(document):
        assert state.notifications is tmpl.notifications


def test_notification_js_events_from_config_outside_session():
    with config.set(
        notifications=True, ready_notification='Ready', disconnect_notification='Lost'
    ):
        tmpl = VanillaTemplate()

    assert tmpl.notifications.js_events == {
        'document_ready': {'type': 'success', 'message': 'Ready', 'duration': 3000},
        'connection_lost': {'type': 'error', 'message': 'Lost'},
    }


def test_notification_explicit(document):
    tmpl = VanillaTemplate(notifications=NotificationArea())

    assert isinstance(tmpl.notifications, NotificationArea)

    tmpl.server_doc(document)
    session_context = unittest.mock.Mock()
    document._session_context = lambda: session_context

    with set_curdoc(document):
        assert state.notifications is tmpl.notifications


def test_template_inherits_configured_design():
    with config.set(design=Material):
        tmpl = VanillaTemplate()

    assert tmpl.design is Material


def test_template_pass_config_params_constructor(document):
    custom_config = {
        'raw_css': ['html { background-color: purple; }'],
        'css_files': ['stylesheet.css'],
        'js_files': {'foo': 'foo.js'},
        'js_modules': {'bar': 'bar.js'},
    }
    tmpl = VanillaTemplate(**custom_config)
    config = tmpl.config.param.values()
    del config['name']
    assert config == custom_config


def test_template_multi_refs():
    tmpl = VanillaTemplate()
    button = Button(label="Click me", color="primary")
    tmpl.sidebar.append(button)
    tmpl.main.append(button)

    assert len(tmpl._render_items) == 6
    assert f'nav-{id(button)}' in tmpl._render_items
    assert f'main-{id(button)}' in tmpl._render_items


def test_template_design_restyles_only_added_children(document, monkeypatch):
    rows = [Row(Markdown(f'{i}'), Button()) for i in range(3)]
    feed = Column(*rows)
    tmpl = VanillaTemplate(main=[feed], design=Material)
    tmpl.server_doc(document)

    styled = []
    apply_modifiers = Design._apply_modifiers.__func__

    def counting(cls, viewable, *args, **kwargs):
        styled.append(viewable)
        return apply_modifiers(cls, viewable, *args, **kwargs)

    monkeypatch.setattr(Design, '_apply_modifiers', classmethod(counting))

    new = Row(Markdown('new'), Button())
    feed.append(new)
    assert styled == [new, new[0], new[1]]

    def urls(button):
        model = next(iter(button._models.values()))[0]
        return [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]

    assert any(url.endswith('theme/material.css') for url in urls(new[1]))
    assert urls(new[1]) == urls(rows[0][1])

    styled.clear()
    feed.pop(0)
    assert styled == []
