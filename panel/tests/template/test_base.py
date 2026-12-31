import importlib.util
import sys
import unittest

from bokeh.models import ImportedStyleSheet, InlineStyleSheet

from panel.config import config
from panel.io.notifications import NotificationArea
from panel.io.state import set_curdoc, state
from panel.layout import Column, Row
from panel.pane import Markdown
from panel.template import FastListTemplate, VanillaTemplate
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


def test_template_skips_local_component_stylesheets(document, tmp_path, monkeypatch):
    (tmp_path / 'counter_button.css').write_text('.counter-button { color: red; }', encoding='utf-8')
    (tmp_path / 'relative_style.css').write_text('.rel { color: blue; }', encoding='utf-8')
    mod_name = '_panel_test_local_css_8020'
    mod_file = tmp_path / f'{mod_name}.py'
    mod_file.write_text(
        "from pathlib import Path\n"
        "from panel.custom import JSComponent\n"
        "class CounterButton(JSComponent):\n"
        "    _esm = 'export function render() {}'\n"
        "    _stylesheets = [\n"
        "        Path('counter_button.css'),\n"
        "        Path('/nonexistent/local_only.css'),\n"
        "        'relative_style.css',\n"
        "        'static/custom.css',\n"
        "        '//cdn.example.com/proto_rel.css',\n"
        "        'https://cdn.example.com/external.css',\n"
        "    ]\n",
        encoding='utf-8',
    )
    spec = importlib.util.spec_from_file_location(mod_name, mod_file)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, mod_name, module)
    spec.loader.exec_module(module)

    comp = module.CounterButton()
    tmpl = FastListTemplate(main=[comp, Button(label='Click')])
    tmpl.server_doc(document)

    css_urls = list(document._template_variables['template_resources']['css'].values())
    assert not any('counter_button.css' in url for url in css_urls), css_urls
    assert not any('local_only.css' in url for url in css_urls), css_urls
    assert not any('relative_style.css' in url for url in css_urls), css_urls
    assert any(url.startswith('static/custom.css') for url in css_urls), css_urls
    assert any(url.startswith('//cdn.example.com/proto_rel.css') for url in css_urls), css_urls
    assert any(url.startswith('https://cdn.example.com/external.css') for url in css_urls), css_urls
    assert any(url.endswith('button.css') or 'button.css?' in url for url in css_urls), css_urls

    model = next(iter(comp._models.values()))[0]
    inline_css = [
        s if isinstance(s, str) else s.css
        for s in model.stylesheets
        if isinstance(s, (str, InlineStyleSheet))
    ]
    assert any('.counter-button' in css for css in inline_css), inline_css
    assert any('.rel' in css for css in inline_css), inline_css
