import gc
import pathlib
import weakref

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from bokeh.document import Document
from bokeh.models import ImportedStyleSheet, InlineStyleSheet

from panel.config import config
from panel.custom import ReactiveESM
from panel.io import resources
from panel.io.resources import CDN_DIST, stylesheet_url
from panel.io.state import set_curdoc, state
from panel.layout import Card, Column, Row
from panel.theme import Bootstrap, Material, Native
from panel.theme.base import (
    BOKEH_DARK, DefaultTheme, Design, Inherit,
)
from panel.viewable import Children, Viewable
from panel.widgets import FloatSlider, IntSlider, TextInput


def _is_loading_css(url):
    """Check if URL points to loading.css (either CDN or local path)."""
    base_url = url.split('?')[0]
    return base_url.endswith(('/dist/css/loading.css', 'panel/css/loading.css'))

def _custom_repr(self):
    try:
        return f"ImportedStyleSheet(url={self.url!r})"
    except Exception:
        return "ImportedStyleSheet(...)"

ImportedStyleSheet.__repr__ = _custom_repr  # type: ignore


class DesignTest(Design):

    modifiers = {
        IntSlider: {
            'stylesheets': [Inherit, 'http://example.com/baz.css']
        },
        FloatSlider: {
            'styles': {'color': 'red'},
            'stylesheets': [Inherit, pathlib.Path(__file__).parent / 'test.css']
        },
        TextInput: {
            'styles': {'color': 'green'},
            'stylesheets': [Inherit, '../theme/test.css']
        },
        Viewable: {
            'stylesheets': ['foo.css']
        }
    }


def test_design_params():
    widget = TextInput()

    params, _ = DesignTest().params(widget)
    assert 'stylesheets' in params
    assert len(params['stylesheets']) == 3
    s1, s2, s3 = params['stylesheets']
    assert isinstance(s1, ImportedStyleSheet)
    assert s1.url == f'{CDN_DIST}bundled/theme/default.css'
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url == 'foo.css'
    assert s3 == '.bk-input {\n  color: red;\n}\n'

    assert params.get('styles') == {'color': 'green'}

def test_design_params_server(server_document):
    widget = TextInput()

    params, _ = DesignTest().params(widget)
    assert 'stylesheets' in params
    assert len(params['stylesheets']) == 3
    s1, s2, s3 = params['stylesheets']
    assert isinstance(s1, ImportedStyleSheet)
    assert s1.url == f'{CDN_DIST}bundled/theme/default.css'
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url == 'foo.css'
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url == 'components/test_base/DesignTest/modifiers/test.css'

    assert params.get('styles') == {'color': 'green'}

def test_design_params_inherited():
    widget = FloatSlider()

    params, _ = DesignTest().params(widget)
    assert 'stylesheets' in params
    assert len(params['stylesheets']) == 3
    s1, s2, s3 = params['stylesheets']
    assert isinstance(s1, ImportedStyleSheet)
    assert s1.url == f'{CDN_DIST}bundled/theme/default.css'
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url == 'foo.css'
    assert s3 == '.bk-input {\n  color: red;\n}\n'

    assert params.get('styles') == {'color': 'red'}

def test_design_params_inherited_server(server_document):
    widget = FloatSlider()

    params, _ = DesignTest().params(widget)
    assert 'stylesheets' in params
    assert len(params['stylesheets']) == 3
    s1, s2, s3 = params['stylesheets']
    assert isinstance(s1, ImportedStyleSheet)
    assert s1.url == f'{CDN_DIST}bundled/theme/default.css'
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url == 'foo.css'
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url == 'components/test_base/DesignTest/modifiers/test.css'

    assert params.get('styles') == {'color': 'red'}

def test_design_params_url_inherited():
    widget = IntSlider()

    params, _ = DesignTest().params(widget)
    assert 'stylesheets' in params
    assert len(params['stylesheets']) == 3
    s1, s2, s3 = params['stylesheets']
    assert isinstance(s1, ImportedStyleSheet)
    assert s1.url == f'{CDN_DIST}bundled/theme/default.css'
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url == 'foo.css'
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url == 'http://example.com/baz.css'

def test_design_apply(document, comm):
    widget = TextInput()
    model = widget.get_root(document, comm=comm)

    DesignTest().apply(widget, model)

    assert len(model.stylesheets) == 5
    s1, s2, s3, s4, s5 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('/dist/bundled/theme/default.css')
    assert isinstance(s4, ImportedStyleSheet)
    assert s4.url.endswith('foo.css')
    assert s5 == '.bk-input {\n  color: red;\n}\n'
    assert model.styles == {'color': 'green'}

def test_design_apply_not_isolated(document, comm):
    widget = TextInput()
    model = widget.get_root(document, comm=comm)

    DesignTest().apply(widget, model, isolated=False)

    assert len(model.stylesheets) == 4
    s1, s2, s3, s4 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('foo.css')
    assert s4 == '.bk-input {\n  color: red;\n}\n'

    assert model.styles == {'color': 'green'}

def test_design_apply_inherited(document, comm):
    widget = FloatSlider()
    model = widget.get_root(document, comm=comm)

    DesignTest().apply(widget, model)

    assert len(model.stylesheets) == 5
    s1, s2, s3, s4, s5 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('/dist/bundled/theme/default.css')
    assert isinstance(s4, ImportedStyleSheet)
    assert s4.url.endswith('foo.css')
    assert s5 == '.bk-input {\n  color: red;\n}\n'

    assert model.styles == {'color': 'red'}

def test_design_apply_url_inherited(document, comm):
    widget = IntSlider()
    model = widget.get_root(document, comm=comm)

    DesignTest().apply(widget, model)

    assert len(model.stylesheets) == 5
    s1, s2, s3, s4, s5 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('/dist/bundled/theme/default.css')
    assert isinstance(s4, ImportedStyleSheet)
    assert s4.url.endswith('foo.css')
    assert isinstance(s5, ImportedStyleSheet)
    assert s5.url == 'http://example.com/baz.css'

def test_design_apply_with_dark_theme(document, comm):
    widget = TextInput()
    model = widget.get_root(document, comm=comm)
    model.document = document

    DesignTest(theme='dark').apply(widget, model)

    assert len(model.stylesheets) == 5
    s1, s2, s3, s4, s5 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('/dist/bundled/theme/dark.css')
    assert isinstance(s4, ImportedStyleSheet)
    assert s4.url.endswith('foo.css')
    assert s5 == '.bk-input {\n  color: red;\n}\n'

    assert document.theme._json == BOKEH_DARK

def test_design_apply_with_dark_theme_not_isolated(document, comm):
    widget = TextInput()
    model = widget.get_root(document, comm=comm)
    model.document = document

    DesignTest(theme='dark').apply(widget, model, isolated=False)

    assert len(model.stylesheets) == 4
    s1, s2, s3, s4 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert _is_loading_css(s2.url)
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.endswith('foo.css')
    assert s4 == '.bk-input {\n  color: red;\n}\n'

    assert document.theme._json == BOKEH_DARK

def test_design_apply_with_dist_url(document, comm):
    widget = TextInput()
    model = widget.get_root(document, comm=comm)
    model.document = document
    document._template_variables['dist_url'] = 'https://mock.holoviz.org/'

    DesignTest().apply(widget, model)

    assert len(model.stylesheets) == 5
    s1, s2, s3, s4, s5 = model.stylesheets
    assert isinstance(s1, InlineStyleSheet)
    assert 'pn-loading' in s1.css
    assert isinstance(s2, ImportedStyleSheet)
    assert s2.url.startswith('https://mock.holoviz.org/css/loading.css?v')
    assert isinstance(s3, ImportedStyleSheet)
    assert s3.url.startswith('https://mock.holoviz.org/bundled/theme/default.css?v')
    assert isinstance(s4, ImportedStyleSheet)
    assert s4.url == 'foo.css'
    assert s5 == '.bk-input {\n  color: red;\n}\n'

    assert model.styles == {'color': 'green'}

def test_design_apply_shared_stylesheet_models(document, comm):
    widget1 = TextInput()
    model1 = widget1.get_root(document, comm=comm)
    model1.document = document
    widget2 = TextInput()
    model2 = widget2.get_root(document, comm=comm)
    model2.document = document

    DesignTest().apply(widget1, model1)
    DesignTest().apply(widget2, model2)

    assert widget1.stylesheets == widget2.stylesheets


def test_design_apply_shared_component_across_documents(document, comm):
    """Design reapplication keeps a reused model's stylesheets in its document."""
    other_doc = Document()
    widget = TextInput(stylesheets=['https://example.com/custom.css'])
    model1 = widget.get_root(document, comm)
    document.add_root(model1)
    model2 = widget.get_root(other_doc, comm)
    other_doc.add_root(model2)

    shared = ImportedStyleSheet(url='https://example.com/shared.css')
    process = widget._process_param_change

    def add_shared(params):
        props = process(params)
        if 'stylesheets' in props:
            props['stylesheets'].append(shared)
        return props

    widget._process_param_change = add_shared
    design = DesignTest()
    design.apply(widget, model1)
    design.apply(widget, model2)

    for model, doc in ((model1, document), (model2, other_doc)):
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        doc.to_json()

def test_design_apply_unattached_roots_across_documents(document, comm):
    """Design application before attaching roots cannot share stylesheet models."""
    other_doc = Document()
    widget = TextInput()
    model1 = widget.get_root(document, comm)
    model2 = widget.get_root(other_doc, comm)

    design = DesignTest()
    design.apply(widget, model1)
    design.apply(widget, model2)

    document.add_root(model1)
    other_doc.add_root(model2)

    for model, doc in ((model1, document), (model2, other_doc)):
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        doc.to_json()

def test_design_apply_recreates_destroyed_stylesheets(document, comm):
    widget1 = TextInput()
    model1 = widget1.get_root(document, comm=comm)
    model1.document = document

    DesignTest().apply(widget1, model1)

    cache = state._stylesheets[document]
    assert cache
    stale = list(cache.values())

    # Bokeh clears the property values of every model on a Document
    # when the Document is destroyed at the end of a session
    for stylesheet in stale:
        stylesheet.destroy()

    widget2 = TextInput()
    model2 = widget2.get_root(document, comm=comm)
    model2.document = document

    DesignTest().apply(widget2, model2)

    stale_ids = {id(stylesheet) for stylesheet in stale}
    for stylesheet in model2.stylesheets:
        if isinstance(stylesheet, ImportedStyleSheet):
            assert stylesheet_url(stylesheet) is not None
            assert id(stylesheet) not in stale_ids
    assert all(stylesheet_url(sts) is not None for sts in cache.values())


def test_design_follows_config_after_creation():
    widget = TextInput()

    with config.set(design=Material):
        assert isinstance(widget._design, Material)
    assert isinstance(widget._design, Native)
    assert widget.design is None


def test_design_follows_session_config_after_creation(server_document):
    widget = TextInput()
    config.design = Material

    assert isinstance(widget._design, Material)
    with set_curdoc(Document()):
        assert isinstance(widget._design, Native)


def _imported_urls(model):
    return [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]


def test_design_update_resolves_config_of_model_document():
    doc1, doc2 = Document(), Document()
    widget = TextInput()
    with set_curdoc(doc1):
        config.design = Material
        model1 = widget.get_root(doc1)
    with set_curdoc(doc2):
        config.design = Bootstrap
        model2 = widget.get_root(doc2)

    with set_curdoc(doc2):
        widget.stylesheets = [':host { color: red; }']

    assert any(url.endswith('/bundled/theme/material.css') for url in _imported_urls(model1))
    assert not any(url.endswith('/bundled/theme/bootstrap.css') for url in _imported_urls(model1))
    assert any(url.endswith('/bundled/theme/bootstrap.css') for url in _imported_urls(model2))
    assert not any(url.endswith('/bundled/theme/material.css') for url in _imported_urls(model2))


def test_design_follows_config_theme():
    widget = TextInput()

    with config.set(design=Material, theme='dark'):
        assert widget._design.theme._name == 'dark'


def test_explicit_design_does_not_follow_config():
    widget = TextInput(design=Bootstrap)

    with config.set(design=Material):
        assert isinstance(widget._design, Bootstrap)


def test_explicit_none_design_does_not_follow_config():
    widget = TextInput(design=None)

    with config.set(design=Material):
        assert isinstance(widget._design, Native)


def test_design_set_to_none_does_not_follow_config():
    widget = TextInput(design=Bootstrap)
    widget.design = None

    with config.set(design=Material):
        assert isinstance(widget._design, Native)


def test_design_configured_after_creation_applies_at_render(document, comm):
    widget = TextInput()

    with config.set(design=Material):
        model = widget.get_root(document, comm=comm)

    urls = [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]
    assert any(url.endswith('/bundled/theme/material.css') for url in urls)


def test_theme_stylesheets_cached_per_theme():
    theme = DefaultTheme()

    stylesheets = Native._theme_stylesheets(theme)
    assert stylesheets == [f'{CDN_DIST}bundled/theme/default.css']
    assert Native._theme_stylesheets(theme) is stylesheets
    assert Material._theme_stylesheets(theme) is not stylesheets

    # Changing the theme CSS invalidates the cached stylesheets
    theme.css = pathlib.Path(__file__).parent / 'test.css'
    updated = Native._theme_stylesheets(theme)
    assert updated is not stylesheets
    assert len(updated) == 2
    assert updated[0] == stylesheets[0]


def test_theme_stylesheets_share_one_watcher():
    theme = DefaultTheme()
    start = Barrier(2)

    def load(theme):
        start.wait(timeout=5)
        return Native._theme_stylesheets(theme)

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(load, theme)
        assert load(theme) == first.result()

    for name in ('css', 'base_css', 'css'):
        previous = Native._theme_stylesheets(theme)
        theme.param.trigger(name)
        assert Native._theme_stylesheets(theme) is not previous
    for name in ('css', 'base_css'):
        assert len(theme.param.watchers[name]['value']) == 1

    ref = weakref.ref(theme)
    del theme
    gc.collect()
    assert ref() is None


def test_theme_stylesheets_invalidation_during_refill(monkeypatch):
    theme = DefaultTheme(css=pathlib.Path(__file__).with_name('test.css'))
    original = Native._theme_stylesheets(theme)
    resolve = resources.component_resource_path

    def change_css(*args):
        url = resolve(*args)
        theme.css = None
        return url

    monkeypatch.setattr(resources, 'component_resource_path', change_css)
    with set_curdoc(Document()):
        state.rel_path = '..'
        assert Native._theme_stylesheets(theme)[1] == f'../{original[1]}'
        assert Native._theme_stylesheets(theme) == original[:1]
    assert Native._theme_stylesheets(theme) == original[:1]
    assert len(theme.param.watchers['css']['value']) == 1


class ChildModifierDesign(Design):

    modifiers = {
        Column: {'children': {'margin': (7, 7)}},
        TextInput: {'styles': {'color': 'green'}},
    }


class ESMWithChildren(ReactiveESM):

    objects = Children()


def _render_with_hook(layout, design, document, comm):
    layout._hooks.append(design._apply_hooks)
    return layout.get_root(document, comm=comm)

def _count_modifiers(monkeypatch):
    styled = []
    apply_modifiers = Design._apply_modifiers.__func__

    def counting(cls, viewable, *args, **kwargs):
        styled.append(viewable)
        return apply_modifiers(cls, viewable, *args, **kwargs)

    monkeypatch.setattr(Design, '_apply_modifiers', classmethod(counting))
    return styled

def _stylesheet_urls(model):
    return [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]

def test_design_hooks_style_appended_children(document, comm):
    design = DesignTest()
    col = Column(TextInput())
    root = _render_with_hook(col, design, document, comm)
    ref = root.ref['id']

    new = TextInput()
    col.append(Row(new))

    model = new._models[ref][0]
    assert model.styles == {'color': 'green'}
    assert any(url.endswith('foo.css') for url in _stylesheet_urls(model))
    assert new._design is design
    assert col[1]._design is design

def test_design_hooks_skip_retained_children(document, comm, monkeypatch):
    design = DesignTest()
    rows = [Row(TextInput(), TextInput()) for _ in range(3)]
    col = Column(*rows)
    # Without a comm the stylesheets are not inlined on every update
    root = _render_with_hook(col, design, document, None)
    ref = root.ref['id']
    retained = {id(o): list(o._models[ref][0].stylesheets) for o in col.select()}

    styled = _count_modifiers(monkeypatch)
    new = Row(TextInput())
    col.append(new)
    assert styled == [new, new[0]]

    styled.clear()
    col.pop(0)
    assert styled == []

    for o in col.select():
        if id(o) in retained:
            assert o._models[ref][0].stylesheets == retained[id(o)]

def test_design_hooks_replace_child(document, comm, monkeypatch):
    design = DesignTest()
    col = Column(TextInput(), Row(TextInput()))
    root = _render_with_hook(col, design, document, comm)
    ref = root.ref['id']

    styled = _count_modifiers(monkeypatch)
    new = TextInput()
    col[1] = new

    assert styled == [new]
    assert new._models[ref][0].styles == {'color': 'green'}

def test_design_hooks_nested_layout(document, comm, monkeypatch):
    design = DesignTest()
    inner = Column(TextInput())
    col = Column(Row(inner, TextInput()), TextInput())
    root = _render_with_hook(col, design, document, comm)
    ref = root.ref['id']

    styled = _count_modifiers(monkeypatch)
    new = Row(TextInput())
    inner.append(new)

    assert styled == [new, new[0]]
    assert new[0]._models[ref][0].styles == {'color': 'green'}

def test_design_hooks_apply_child_modifiers_to_appended_children(document, comm):
    design = ChildModifierDesign()
    col = Column(TextInput())
    root = _render_with_hook(col, design, document, comm)
    ref = root.ref['id']

    new = TextInput()
    col.append(new)

    model = new._models[ref][0]
    assert model.margin == (7, 7)
    assert model.styles == {'color': 'green'}

def test_design_hooks_fall_back_for_custom_select(document, comm, monkeypatch):
    design = DesignTest()
    card = Card(TextInput())
    root = _render_with_hook(card, design, document, comm)
    ref = root.ref['id']

    styled = _count_modifiers(monkeypatch)
    new = TextInput()
    card.append(new)

    assert card in styled and new in styled
    assert new._models[ref][0].styles == {'color': 'green'}

def test_design_hooks_reactive_esm_children(document, comm, monkeypatch):
    design = DesignTest()
    esm = ESMWithChildren(objects=[TextInput()])
    root = _render_with_hook(esm, design, document, comm)
    ref = root.ref['id']

    styled = _count_modifiers(monkeypatch)
    new = TextInput()
    esm.objects = esm.objects + [new]

    assert styled == [new]
    assert new._models[ref][0].styles == {'color': 'green'}

def test_design_hooks_without_document(document, comm):
    design = DesignTest()
    col = Column(TextInput())
    root = col.get_root(document, comm=comm)
    ref = root.ref['id']
    new = TextInput()
    col.objects = col.objects + [new]
    document.remove_root(root)
    assert root.document is None

    design._apply_hooks(col, root, col, [col[0]._models[ref][0]])

    assert new._models[ref][0].styles == {'color': 'green'}
    assert col[0]._models[ref][0].styles == {}


def test_template_design_does_not_leak_into_other_documents(comm):
    from panel.layout import Column
    from panel.template import MaterialTemplate

    widget = TextInput()
    doc_a, doc_b = Document(), Document()
    # Session A renders the shared widget in a template with a design
    template = MaterialTemplate()
    template.main.append(Column(widget))
    template._init_doc(doc_a, comm, notebook=True)
    # Session B renders it without one
    Column(widget).get_root(doc_b, comm)

    with set_curdoc(doc_a):
        assert isinstance(widget._design, Material)
    with set_curdoc(doc_b):
        assert isinstance(widget._design, Native)
