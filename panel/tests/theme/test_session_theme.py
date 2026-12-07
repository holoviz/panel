import gc
import weakref

import pandas as pd
import pytest

from bokeh.document import Document

from panel.config import config
from panel.io.state import set_curdoc, state
from panel.pane import JSON, Perspective
from panel.widgets import CodeEditor
from panel.widgets.indicators import Dial, LinearGauge

THEMED = [
    (JSON, lambda: {'object': {'a': 1}}),
    (CodeEditor, lambda: {'value': 'x = 1'}),
    (Perspective, lambda: {'object': pd.DataFrame({'a': [1, 2]})}),
]

@pytest.fixture(autouse=True)
def reset_theme():
    yield
    config._theme_ = None


def set_session_theme(doc, theme):
    with set_curdoc(doc):
        config.theme = theme


@pytest.mark.parametrize('cls, kwargs', THEMED)
def test_implicit_theme_follows_session(cls, kwargs):
    component = cls(**kwargs())
    doc = Document()
    model = component.get_root(doc)
    light, dark = cls.THEME_CONFIGURATION['default'], cls.THEME_CONFIGURATION['dark']
    assert model.theme == light

    set_session_theme(doc, 'dark')
    assert component.theme == dark
    assert model.theme == dark

    set_session_theme(doc, 'default')
    assert component.theme == light
    assert model.theme == light


@pytest.mark.parametrize('cls, kwargs', THEMED)
def test_theme_resolved_when_rendered(cls, kwargs):
    component = cls(**kwargs())
    doc = Document()
    set_session_theme(doc, 'dark')
    model = component.get_root(doc)
    assert model.theme == cls.THEME_CONFIGURATION['dark']


@pytest.mark.parametrize('cls, kwargs', THEMED)
def test_explicit_theme_stays_fixed(cls, kwargs):
    light = cls.THEME_CONFIGURATION['default']
    component = cls(theme=light, **kwargs())
    doc = Document()
    set_session_theme(doc, 'dark')
    model = component.get_root(doc)
    assert model.theme == light
    set_session_theme(doc, 'default')
    set_session_theme(doc, 'dark')
    assert component.theme == light
    assert model.theme == light


@pytest.mark.parametrize('cls, kwargs', THEMED)
def test_theme_set_after_init_stays_fixed(cls, kwargs):
    component = cls(**kwargs())
    doc = Document()
    model = component.get_root(doc)
    dark = cls.THEME_CONFIGURATION['dark']
    component.theme = dark
    assert model.theme == dark
    set_session_theme(doc, 'dark')
    set_session_theme(doc, 'default')
    assert component.theme == dark
    assert model.theme == dark
    assert component not in state._session_themed.get(doc, ())


def test_theme_synced_from_frontend_does_not_pin():
    editor = CodeEditor()
    doc = Document()
    model = editor.get_root(doc)
    editor._process_events({'theme': 'github_dark'})
    set_session_theme(doc, 'dark')
    set_session_theme(doc, 'default')
    assert model.theme == 'github_light_default'


@pytest.mark.parametrize('cls, kwargs', THEMED)
def test_theme_isolated_between_sessions(cls, kwargs):
    component = cls(**kwargs())
    doc1, doc2 = Document(), Document()
    model1 = component.get_root(doc1)
    model2 = component.get_root(doc2)
    light, dark = cls.THEME_CONFIGURATION['default'], cls.THEME_CONFIGURATION['dark']

    set_session_theme(doc1, 'dark')
    assert model1.theme == dark
    assert model2.theme == light

    set_session_theme(doc2, 'dark')
    assert model1.theme == dark
    assert model2.theme == dark

    set_session_theme(doc1, 'default')
    assert model1.theme == light
    assert model2.theme == dark


def test_global_theme_applies_at_creation():
    config.theme = 'dark'
    assert JSON({}).theme == 'dark'
    assert CodeEditor().theme == 'github_dark'
    assert Perspective().theme == 'pro-dark'


def test_global_theme_change_skips_session_overrides():
    pane = JSON({})
    doc1, doc2 = Document(), Document()
    model1, model2 = pane.get_root(doc1), pane.get_root(doc2)
    set_session_theme(doc2, 'default')
    config.theme = 'dark'
    assert model1.theme == 'dark'
    assert model2.theme == 'light'


def test_session_themed_cleanup():
    pane = JSON({})
    doc = Document()
    model = pane.get_root(doc)
    assert pane in state._session_themed[doc]
    pane._cleanup(model)
    assert pane not in state._session_themed[doc]


def test_session_themed_released_with_document():
    pane = JSON({})
    doc = Document()
    model = pane.get_root(doc)
    pane._cleanup(model)
    del state._views[model.ref['id']]
    doc_ref = weakref.ref(doc)
    del doc, model
    gc.collect()
    assert doc_ref() is None


def test_dial_follows_session_theme():
    dial = Dial(value=30)
    doc = Document()
    model = dial.get_root(doc)
    labels = model.select_one({'name': 'label_source'})
    needle = model.select_one({'name': 'needle_renderer'})
    assert labels.data['color'][0] == 'black'
    set_session_theme(doc, 'dark')
    assert labels.data['color'][0] == 'white'
    assert needle.glyph.fill_color == 'white'


def test_dial_explicit_colors_unchanged():
    dial = Dial(value=30, label_color='red', needle_color='blue')
    doc = Document()
    model = dial.get_root(doc)
    set_session_theme(doc, 'dark')
    assert model.select_one({'name': 'label_source'}).data['color'][0] == 'red'
    assert model.select_one({'name': 'needle_renderer'}).glyph.fill_color == 'blue'


def test_linear_gauge_follows_session_theme():
    gauge = LinearGauge(value=30)
    doc = Document()
    model = gauge.get_root(doc)
    set_session_theme(doc, 'dark')
    needle = model.select_one({'name': 'needle_renderer'})
    assert needle.glyph.fill_color == 'white'
    set_session_theme(doc, 'default')
    needle = model.select_one({'name': 'needle_renderer'})
    assert needle.glyph.fill_color == 'black'
