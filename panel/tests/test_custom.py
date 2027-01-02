import builtins
import gc
import os
import shutil
import subprocess
import sys
import threading
import weakref

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import param
import pytest

from bokeh.core.json_encoder import serialize_json
from bokeh.document import Document
from bokeh.models import ImportedStyleSheet
from bokeh.plotting import figure
from bokeh.protocol import Protocol

from panel.config import config
from panel.custom import (
    _ESM_SUBSCRIPTIONS, JSComponent, PyComponent, ReactComponent, ReactiveESM,
)
from panel.io.document import _cleanup_doc
from panel.io.state import set_curdoc, state
from panel.layout import Row
from panel.pane import Bokeh, Markdown
from panel.template import VanillaTemplate
from panel.util import edit_readonly
from panel.viewable import Child, Children


class SimplePyComponent(PyComponent):

    def __panel__(self):
        return Row(1, 2, 3, height=42)


def test_py_component_syncs(document, comm):
    spy = SimplePyComponent(width=42)

    spy.get_root(document, comm)

    assert isinstance(spy._view__, Row)
    assert spy._view__.width == 42
    assert spy.height == 42

    spy.width = 84

    assert spy._view__.width == 84

    spy._view__.width = 42

    assert spy._view__.width == 42


def test_py_component_cleanup(document, comm):
    spy = SimplePyComponent(width=42)

    model = spy.get_root(document, comm)

    assert model.ref['id'] in spy._models
    assert model.ref['id'] in spy._view__._models

    spy._cleanup(model)

    assert not spy._models
    assert not spy._view__._models


def test_component_host_types(tmp_path):
    """Consumers can type cleanup callbacks using only Panel's public entry point."""
    panel = Path(__file__).resolve().parents[1]
    tsc = panel / 'node_modules/typescript/bin/tsc'
    entry = panel / 'dist/lib/index'
    if not (shutil.which('node') and tsc.exists() and entry.with_suffix('.d.ts').exists()):
        pytest.skip('Requires a local Panel TypeScript build')
    consumer = tmp_path / 'consumer.ts'
    consumer.write_text(f"""
        import type {{ComponentHost, ComponentModel, Unsubscribe}} from '{entry.as_posix()}'
        declare const host: ComponentHost
        declare const model: ComponentModel
        const stops: Unsubscribe[] = [
          host.on('connection_lost', () => {{}}), host.on_children_change(() => {{}}),
          model.on('change', () => {{}}),
        ]
        stops.forEach(stop => stop())
    """)
    subprocess.run(['node', tsc, '--noEmit', '--strict', '--skipLibCheck', consumer], check=True)


def test_mounted_documents(document):
    """Nested components can be mounted in several roots of the same or different documents."""
    component = SimplePyComponent()
    assert not component.mounted_documents

    row = Row(component)
    other = Document()
    first = row.get_root(document)
    second = row.get_root(document)
    third = row.get_root(other)
    assert component.mounted_documents == {document, other}

    row._cleanup(first)
    assert component.mounted_documents == {document, other}
    row._cleanup(second)
    assert component.mounted_documents == {other}
    row._cleanup(third)
    assert not component.mounted_documents


@pytest.mark.parametrize('base', [JSComponent, ReactComponent])
def test_mounted_documents_server_and_template(base):
    class Probe(base):
        _esm = "export function render() {}"

    component = Probe()
    standalone, embedded = Document(), Document()
    component.server_doc(standalone)
    VanillaTemplate(main=[component]).server_doc(embedded)
    assert component.mounted_documents == {standalone, embedded}

    def session(event):
        pass

    standalone.on_change(session)
    standalone.destroy(session)
    assert component.mounted_documents == {embedded}
    embedded.on_change(session)
    embedded.destroy(session)
    assert not component.mounted_documents


class ESMDataFrame(ReactiveESM):

    df = param.DataFrame(doc="""A DataFrame to be displayed in the ESM.""")


def test_reactive_esm_renamed_model_list(document):
    class Sources(ReactiveESM):
        sources = param.List(item_type=ImportedStyleSheet)
        _rename = {"sources": "sheets"}
        _esm = "export function render() {}"

    source = ImportedStyleSheet(url="a.css")
    component = Sources(sources=[source])
    model = component.get_root(document)
    document.add_root(model)
    assert model.data.sheets == [source]
    assert source.document is document
    replacement = ImportedStyleSheet(url="b.css")
    component.sources = [replacement]
    assert model.data.sheets == [replacement]
    assert replacement.document is document


def test_reactive_esm_sync_dataframe(document, comm):
    esm_df = ESMDataFrame()

    model = esm_df.get_root(document, comm)

    esm_df.df = pd.DataFrame({"1": [2]})

    assert isinstance(model.data.df, dict)
    assert len(model.data.df) == 2
    expected = {"index": np.array([0]), "1": np.array([2])}
    for col, values in model.data.df.items():
        np.testing.assert_array_equal(values, expected.get(col))


def test_reactive_esm_dataframe_default_without_polars(monkeypatch):
    real_import = builtins.__import__

    def import_without_polars(name, *args, **kwargs):
        if name == 'polars':
            raise ModuleNotFoundError("No module named 'polars'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, 'polars', raising=False)
    monkeypatch.setattr(builtins, '__import__', import_without_polars)

    class ESMDataFrameDefault(ReactiveESM):

        df = param.DataFrame(default=pd.DataFrame({"1": [2]}))

    default = ESMDataFrameDefault._data_model.lookup('df').property._default
    assert isinstance(default, dict)
    expected = {"index": np.array([0]), "1": np.array([2])}
    assert set(default) == set(expected)
    for col, values in default.items():
        np.testing.assert_array_equal(values, expected[col])


def test_reactive_esm_stylesheet_updates_across_documents(document, comm):
    """A reused ESM component does not attach stylesheets to another document."""
    other_doc = Document()
    component = ReactiveESM(stylesheets=['https://example.com/first.css'])

    with set_curdoc(document):
        model1 = component.get_root(document, comm)
        document.add_root(model1)
        model2 = component.get_root(other_doc, comm)
        other_doc.add_root(model2)
        shared = ImportedStyleSheet(url='https://example.com/shared.css')
        process = component._process_param_change

        def add_shared(params):
            props = process(params)
            if 'stylesheets' in props:
                props['stylesheets'].append(shared)
            return props

        component._process_param_change = add_shared
        component.stylesheets = ['https://example.com/second.css']

    for model, doc in ((model1, document), (model2, other_doc)):
        assert all(sts.document is doc for sts in model.stylesheets if isinstance(sts, ImportedStyleSheet))
        assert any(
            isinstance(sts, ImportedStyleSheet) and sts.url == 'https://example.com/shared.css'
            for sts in model.stylesheets
        )
        doc.to_json()


class ESMBundle(ReactiveESM):

    _bundle_path = "esm.js"  # type: ignore[assignment]


def test_inline_bundle_serialized_once_per_document(tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    bundle = tmp_path / 'shared.bundle.js'
    source = 'export function render() { /* shared bundle */ }'
    bundle.write_text(source)
    # The temporary directory may be on a different drive from this module.
    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)

    class BundledComponent(ReactiveESM):
        _bundle = bundle

    with config.set(inline=True):
        for doc in (Document(), Document()):
            components = Row(BundledComponent(), BundledComponent())
            doc.add_root(components.get_root(doc))
            assert serialize_json(doc.to_json()).count(source) == 1
            events = []
            doc.on_change(events.append)
            with set_curdoc(doc):
                components.append(BundledComponent())
            assert source not in Protocol().create('PATCH-DOC', events).content_json


def test_esm_extension_can_select_bundle_url_after_model_creation(tmp_path, monkeypatch):
    from bokeh.embed.bundle import extension_dirs

    bundle = tmp_path / 'extension.bundle.js'
    bundle.write_text('export function render() {}')
    # The temporary directory may be on a different drive from this module.
    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)
    url = '/assets/extension.bundle.js'

    class ExtensionComponent(ReactiveESM):
        _bundle = bundle

        @classmethod
        def _render_esm(cls, compiled=True, server=False):
            return url

        def _get_model(self, *args, **kwargs):
            model = super()._get_model(*args, **kwargs)
            if model.esm is url:
                model.bundle = 'url'
            return model

    model = ExtensionComponent().get_root(Document())
    assert model.bundle == 'url'
    assert model.esm == url


def test_esm_bundle_resource_path():
    assert ESMBundle._render_esm(compiled=True, server=True) == "./components/panel.tests.test_custom/ESMBundle/_bundle_path/esm.js"


def test_esm_bundle_resource_rel_path():
    with edit_readonly(state):
        state.rel_path = ".."
    try:
        assert ESMBundle._render_esm(compiled=True, server=True) == "../components/panel.tests.test_custom/ESMBundle/_bundle_path/esm.js"
    finally:
        with edit_readonly(state):
            state.rel_path = None


def test_bundle_url_preserves_external_importmap(tmp_path, monkeypatch, server_document):
    from bokeh.embed.bundle import extension_dirs

    bundle = tmp_path / 'external.bundle.js'
    bundle.write_text('import "lib"; import "lib/sub"; import "icons/edit"')
    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)

    class ExternalBundle(ReactiveESM):
        _bundle = bundle
        _esm_externals = ['lib', 'icons/']
        _importmap = {
            'imports': {'lib': '/lib.js', 'lib/': '/lib/', 'icons/': '/icons/', 'library': '/unused.js'},
            'scopes': {'/': {'lib/sub': '/scoped.js', 'icons/edit': '/edit.js'}},
        }

    class OtherBundleComponent(ReactiveESM):
        _bundle = bundle

    assert OtherBundleComponent().get_root(server_document).importmap == {}
    model = ExternalBundle().get_root(server_document)

    assert model.bundle == 'url'
    assert model.importmap == {
        'imports': {'lib': '/lib.js', 'lib/': '/lib/', 'icons/': '/icons/'},
        'scopes': {'/': {'lib/sub': '/scoped.js', 'icons/edit': '/edit.js'}},
    }


def test_react_bundle_url_omits_importmap(tmp_path, monkeypatch, server_document):
    from bokeh.embed.bundle import extension_dirs

    bundle = tmp_path / 'mui.bundle.js'
    bundle.write_text('export default {}')
    # Served as an extension, since a url relative to the module cannot be
    # computed across drives, e.g. for tmp_path on Windows.
    monkeypatch.setitem(extension_dirs, 'panel-test-ext', tmp_path)

    class MuiBundle(ReactComponent):
        _bundle = bundle
        _importmap = {'imports': {'@mui/material': 'https://esm.sh/@mui/material@7.1.0'}}

    model = MuiBundle().get_root(server_document)

    assert model.bundle == 'url'
    assert model.importmap == {}


class ESMWithChildren(ReactiveESM):

    child = Child(doc="""A child Viewable to be displayed in the ESM.""")

    children = Children(doc="""Child Viewables to be displayed in the ESM.""")


class ReactWithChildren(ReactComponent):

    items = Children()

    _esm = "export function render({model}) { return null }"


def test_hosted_react_requires_both_opt_ins(document):
    class Adapted(ReactWithChildren):
        _constants = {'hostable': True}

    assert config.param.hosted.default is False
    with config.set(hosted=False):
        assert not Adapted().get_root(document).hosted
    with config.set(hosted=True):
        assert not ReactWithChildren().get_root(document).hosted
        component = Adapted(items=[Markdown('child')])
        root = component.get_root(document)
        assert root.hosted
        assert root.children == ['items']
        assert root.data.items[0] is component.items[0]._models[root.id][0]


def test_react_component_initial_data_serialization(document, comm):
    component = ReactWithChildren(items=[Markdown("foo")])

    model = component.get_root(document, comm)
    document.add_root(model)

    data = document.to_json(deferred=False)["roots"][0]["attributes"]["data"]
    assert [item["id"] for item in data["attributes"]["items"]] == [model.data.items[0].id]


def test_reactive_esm_select_calls_predicate_once_per_component():
    leaf = ReactiveESM()
    container = ESMWithChildren(child=leaf)
    visited = []

    def first(view):
        visited.append(view)
        return len(visited) == 1

    assert container.select(first) == [container]
    assert visited == [container, leaf]


def test_reactive_esm_select_includes_hidden_children_in_parameter_order():
    class Container(ReactiveESM):
        header = Child()
        items = Children()
        footer = Child()

        _rename = {'items': None}

    header, first, second, footer = Row(), Markdown('first'), Markdown('second'), Markdown('footer')
    container = Container(header=header, items=[first, second], footer=footer)

    assert container.select() == [container, header, first, second, footer]
    assert container.select(Markdown) == [first, second, footer]
    assert Container().select(Markdown) == []


def test_reactive_esm_select_finds_dynamically_added_child():
    class Container(ReactiveESM):
        pass

    container = Container()
    assert container.select() == [container]

    Container.param.add_parameter('extra', Child())
    child = Markdown('extra')
    container.extra = child

    assert container.select() == [container, child]


def test_reactive_esm_model_cleanup(document, comm):
    esm = ReactiveESM()

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in esm._models
    assert esm._models[ref] == (model, None)

    esm._cleanup(model)
    assert esm._models == {}

def test_reactive_esm_child_model_cleanup(document, comm):
    md = Markdown('foo')
    esm = ESMWithChildren(child=md)

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in md._models

    md._cleanup(model)
    assert md._models == {}

def test_reactive_esm_child_model_cleanup_on_replace(document, comm):
    md1 = Markdown('foo')
    esm = ESMWithChildren(child=md1)

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in md1._models
    md1_model, _ = md1._models[ref]
    assert model.data.child is md1_model

    esm.child = md2 = Markdown('bar')

    assert md1._models == {}
    assert ref in md2._models
    md2_model, _ = md2._models[ref]
    assert model.data.child is md2_model

def test_reactive_esm_child_pane_replace(document, comm):
    fig1 = figure()
    bk = Bokeh(fig1)
    esm = ESMWithChildren(child=bk)

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in bk._models
    bk_model1, _ = bk._models[ref]
    assert bk_model1 is fig1
    assert model.data.child is fig1

    fig2 = figure()
    bk.object = fig2

    ref = model.ref['id']
    assert ref in bk._models
    bk_model2, _ = bk._models[ref]
    assert bk_model2 is fig2
    assert model.data.child is fig2

def test_reactive_esm_children_models_cleanup(document, comm):
    md = Markdown('foo')
    esm = ESMWithChildren(children=[md])

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in md._models

    md._cleanup(model)
    assert md._models == {}

def test_reactive_esm_children_models_cleanup_on_replace(document, comm):
    md1 = Markdown('foo')
    esm = ESMWithChildren(children=[md1])

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in md1._models
    md1_model, _ = md1._models[ref]
    assert model.data.children == [md1_model]

    esm.children = [md2] = [Markdown('bar')]

    assert md1._models == {}
    assert ref in md2._models
    md2_model, _ = md2._models[ref]
    assert model.data.children == [md2_model]

def test_reactive_esm_children_pane_replace(document, comm):
    fig1 = figure()
    bk = Bokeh(fig1)
    esm = ESMWithChildren(children=[bk])

    model = esm.get_root(document, comm)

    ref = model.ref['id']
    assert ref in bk._models
    bk_model1, _ = bk._models[ref]
    assert bk_model1 is fig1
    assert model.data.children == [fig1]

    fig2 = figure()
    bk.object = fig2

    ref = model.ref['id']
    assert ref in bk._models
    bk_model2, _ = bk._models[ref]
    assert bk_model2 is fig2
    assert model.data.children == [fig2]

class ESMOverride(ReactiveESM):

    width = param.Integer(default=42, allow_None=True)

def test_esm_parameter_override(document, comm):
    esm = ESMOverride()

    model = esm.get_root(document, comm)

    assert model.width == 42

    esm.width = 84

    assert model.width == 84


class ESMWithValue(ReactiveESM):

    value = param.String(default='A', doc="Test value")


def test_esm_watcher_restores_frontend_value_across_documents(document):
    esm = ESMWithValue(value='initial')
    first = esm.get_root(document)
    second = esm.get_root(Document())

    def validate(event):
        if event.old == 'initial':
            esm.value = 'B'
            esm.value = event.new

    esm.param.watch(validate, 'value')
    first.data.value = 'A'

    assert esm.value == first.data.value == second.data.value == 'A'
    second.data.value = 'next'
    assert esm.value == first.data.value == second.data.value == 'next'


def test_esm_python_update_supersedes_pending_edit(document):
    esm = ESMWithValue(value='initial')
    model = esm.get_root(document)
    esm._events[document] = {'value': 'A'}

    esm.value = 'B'
    esm._change_event(document)

    assert esm.value == model.data.value == 'B'


def test_esm_matching_pending_edit_is_not_sent_back(document):
    esm = ESMWithValue(value='initial')
    model = esm.get_root(document)
    esm._events[document] = {'value': 'A'}

    esm.value = 'A'

    assert not esm._events.get(document)
    assert model.data.value == 'initial'


def test_esm_python_update_not_suppressed_by_stale_frontend_event(document, comm):
    esm = ESMWithValue(value='A')

    model = esm.get_root(document, comm)

    # Simulate a frontend event setting value to 'B'
    with set_curdoc(document):
        esm._process_events({'value': 'B'})

    assert esm.value == 'B'

    # Now a Python-side update sets a different value
    esm.value = 'C'

    # The model must reflect the Python update
    assert model.data.value == 'C'


def test_esm_model_only_update_does_not_read_data_model(document, comm):
    esm = ESMWithValue()
    model = esm.get_root(document, comm)
    model.destroy()

    esm.width = 300

    assert model.width == 300


def test_esm_boomerang_suppresses_model_update(document, comm):
    esm = ESMWithValue(value='A')

    model = esm.get_root(document, comm)

    with set_curdoc(document):
        esm._process_events({'value': 'B'})

    assert esm.value == 'B'
    assert model.data.value == 'A'


def test_esm_python_update_different_from_frontend_is_applied(document, comm):
    esm = ESMWithValue(value='A')

    model = esm.get_root(document, comm)

    # Frontend sends 'B'
    with set_curdoc(document):
        esm._process_events({'value': 'B'})

    assert esm.value == 'B'

    # Python sets a different value from what the frontend sent
    esm.value = 'C'

    # The model must reflect the Python update since 'C' != 'B'
    assert model.data.value == 'C'


class ESMWithEvent(ReactiveESM):

    clicks = param.Integer(default=0)

    value = param.Event()


def test_esm_event_reset_does_not_retrigger_watchers(document, comm):
    esm = ESMWithEvent()

    model = esm.get_root(document, comm)

    values = []
    esm.param.watch(lambda e: values.append(e.new), 'value')

    with set_curdoc(document):
        esm.param.update(clicks=1, value=True)

    assert values == [True]
    assert model.data.value is False

    model.data.value = True

    assert values == [True, True]
    assert esm.value is False


def test_reactive_esm_children_preprocess_jslink(document, comm):
    from panel.widgets import IntSlider

    container = ESMWithChildren()
    container.get_root(document, comm)

    w1 = IntSlider(value=1)
    w2 = IntSlider(value=2)
    w1.jslink(w2, value='value', bidirectional=True)
    with set_curdoc(document):
        container.children = [w1, w2]

    ref = list(container._models.keys())[0]
    m1 = w1._models[ref][0]
    m2 = w2._models[ref][0]
    assert 'change:value' in m1.js_property_callbacks
    assert 'change:value' in m2.js_property_callbacks


class Inner(param.Parameterized):

    text = param.String(default='a')


class ESMWithNested(ReactiveESM):

    child = param.ClassSelector(class_=Inner)

    children = param.List(item_type=Inner)


def test_esm_releases_nested_models_with_shared_owner(document):
    owner = Inner()
    live = ESMWithNested(child=owner).get_root(document)
    document.add_root(live)
    other = Document()
    esm = ESMWithNested(child=owner, children=[owner])
    root = esm.get_root(other)
    other.add_root(root)
    other.models.flush_synced()
    replaced = weakref.ref(root.data.child)
    removed = weakref.ref(root.data.children[0])
    assert len(owner.param.watchers['text']['value']) == 3

    esm.child = Inner()
    gc.collect()
    assert replaced() is None
    assert len(owner.param.watchers['text']['value']) == 2
    owner.text = 'b'
    assert root.data.children[0].text == live.data.child.text == 'b'

    _cleanup_doc(other)
    del other, root, esm
    gc.collect()
    assert removed() is None
    assert len(owner.param.watchers['text']['value']) == 1
    owner.text = 'c'
    assert live.data.child.text == 'c'
    live.data.child.text = 'd'
    assert owner.text == 'd'


def test_reactive_esm_tags_nested_datamodels(document, comm):
    esm = ESMWithNested(child=Inner(), children=[Inner()])

    model = esm.get_root(document, comm)

    ref = f"__ref:{model.ref['id']}"
    assert ref in model.data.tags
    assert ref in model.data.child.tags
    assert ref in model.data.children[0].tags

    esm.child = Inner(text='b')
    esm.children = [Inner(text='c')]

    assert model.data.child.text == 'b'
    assert ref in model.data.child.tags
    assert model.data.children[0].text == 'c'
    assert ref in model.data.children[0].tags


def test_reactive_esm_tags_nested_datamodels_without_query(document, comm, monkeypatch):
    from bokeh.model import DataModel

    def query(*args, **kwargs):
        raise AssertionError('DataModel properties should not be queried')

    monkeypatch.setattr(DataModel, 'properties_with_values', query)
    esm = ESMWithNested(child=Inner(), children=[Inner(), Inner()])

    model = esm.get_root(document, comm)

    ref = f"__ref:{model.ref['id']}"
    assert ref in model.data.tags
    assert ref in model.data.child.tags
    assert all(ref in child.tags for child in model.data.children)


def test_reactive_esm_ref_properties():
    from panel.reactive import _ref_properties

    class ESMWithScalars(ESMWithNested):

        value = param.Integer(default=1)

        label = param.String(default='a')

    ref_props = _ref_properties(ESMWithScalars._data_model)
    assert 'child' in ref_props
    assert 'children' in ref_props
    assert 'value' not in ref_props
    assert 'label' not in ref_props


class ESMWithDefaults(ReactiveESM):

    value = param.Integer(default=1)

    _esm = 'export function render() {}'


def test_reactive_esm_get_model_drops_default_properties(document, comm, monkeypatch):
    from panel.models import ReactiveESM as BkReactiveESM

    kwargs = {}
    init = BkReactiveESM.__init__

    def spy(self, *args, **kw):
        kwargs.update(kw)
        init(self, *args, **kw)

    monkeypatch.setattr(BkReactiveESM, '__init__', spy)
    esm = ESMWithDefaults(value=2)
    model = esm.get_root(document, comm)
    monkeypatch.undo()

    for prop in ('css_classes', 'dev', 'events', 'styles', 'tags', 'use_shadow_dom', 'visible'):
        assert prop not in kwargs
    # Even a None spec must be passed so the model does not resolve its own
    assert 'external_resources' in kwargs
    assert kwargs['subscribed_events'] == {'dom_event', 'data_event'}
    assert model._event_callbacks['dom_event'] == model._event_callbacks['data_event']
    assert len(model._event_callbacks['dom_event']) == 1
    assert model.data.value == 2
    assert model.class_name == 'ESMWithDefaults'
    assert model.esm == esm._render_esm(not config.autoreload)

    # Defaults are not filtered from updates, they must reach the frontend
    esm.visible = False
    assert model.visible is False
    esm.visible = True
    assert model.visible is True


def test_esm_constructor_omits_defaults_without_mutating_input():
    from panel.custom import _construct_esm_model

    model_type = ESMWithDefaults._bokeh_model
    props = dict(align='auto', esm='', class_name='', width=123, data=ESMWithDefaults._data_model())
    original = props.copy()
    expected = model_type(**props)
    model = _construct_esm_model(model_type, props)
    assert model.properties_with_values(include_defaults=False) == expected.properties_with_values(include_defaults=False)
    assert props == original


def test_esm_reuses_layout_validation_only_at_construction(document, monkeypatch):
    first = ESMWithDefaults(width=123, margin=(7, 9)).get_root(document)
    prop = first.lookup('margin').property
    prepare = prop.prepare_value
    calls = []

    def record(owner, name, value, **kwargs):
        calls.append(value)
        return prepare(owner, name, value, **kwargs)

    monkeypatch.setattr(prop, 'prepare_value', record)
    unused = first.lookup('max_height').property
    monkeypatch.setattr(unused, 'assertions', list(unused.assertions))
    unused.asserts(lambda owner, value: False, 'unexpected max_height')
    second = ESMWithDefaults(width=321, margin=(7, 9)).get_root(document)
    assert (7, 9) not in calls
    assert second.margin == first.margin == (7, 9)
    assert second.width == second.min_width == 321
    assert first.width == first.min_width == 123
    second.margin = (8, 10)
    assert (8, 10) in calls


def test_esm_owner_assertions_see_earlier_constructor_values(document, monkeypatch):
    model = ESMWithDefaults().get_root(document)
    prop = model.lookup('class_name').property
    monkeypatch.setattr(prop, 'assertions', list(prop.assertions))
    prop.asserts(lambda owner, value: owner.width == 123, 'missing initial width')
    assert ESMWithDefaults(width=123).get_root(document).width == 123


def test_esm_layout_plan_validates_transformed_values(document):
    class Transformed(ESMWithDefaults):
        def _process_param_change(self, params):
            props = super()._process_param_change(params)
            props['width'] = -1
            return props

    with pytest.raises(ValueError, match='width'):
        Transformed().get_root(document)


def test_esm_bulk_links_preserve_independent_callbacks(document, monkeypatch):
    from panel.models.esm import DataEvent

    left, right = ESMWithDataDefaults(), ESMWithDataDefaults()
    layout = ReactWithChildren(items=[left, right])
    messages = []
    left.on_msg(lambda event: messages.append(event.data))
    right.on_msg(lambda event: messages.append(event.data))
    model_type = left._data_model
    properties = model_type.properties
    lookups = []

    def record(*args, **kwargs):
        if not args and not kwargs:
            lookups.append(True)
        return properties(*args, **kwargs)

    assert 'count' in left._linked_properties
    with monkeypatch.context() as m:
        m.setattr(model_type, 'properties', staticmethod(record))
        root = layout.get_root(document)
    assert len(lookups) <= 1
    first, second = root.data.items
    assert first.data._callbacks['count'] is not first.data._callbacks['label']
    assert first.data._callbacks['count'] is not second.data._callbacks['count']
    first.data.count = 4
    assert (left.count, right.count) == (4, 1)
    document.add_root(root)
    document.callbacks.trigger_event(DataEvent(second, 'second'))
    assert messages == ['second']
    layout._cleanup(root)
    document.callbacks.trigger_event(DataEvent(second, 'after cleanup'))
    assert messages == ['second']


@pytest.mark.parametrize('method', ['_link_props', '_register_events'])
def test_esm_registration_honors_instance_override(document, method):
    child = ESMWithDefaults()
    override = Mock(wraps=getattr(child, method))
    setattr(child, method, override)
    ReactWithChildren(items=[child]).get_root(document)
    override.assert_called_once()


def test_esm_bulk_registration_uses_each_child_comm(document, comm):
    from pyviz_comms import Comm

    from panel.models.esm import DataEvent

    other = Comm()

    class SeparateComm(ESMWithDefaults):
        def _get_model(self, doc, root, parent, comm):
            return super()._get_model(doc, root, parent, other)

    children = [ESMWithDefaults(), SeparateComm()]
    root = ReactWithChildren(items=children).get_root(document, comm)
    messages = []
    for child, model, expected in zip(children, root.data.items, [comm, other], strict=True):
        change, = model.data._callbacks['value']
        assert change.func == child._comm_change
        assert change.args == (document, root.id, expected, None)
        model.data.value = 9
        assert child.value == 9
        event, = model._event_callbacks['data_event']
        assert event.func == child._comm_event
        child.on_msg(lambda event: messages.append(event.data))
        model._trigger_event(DataEvent(model, 'received'))
    assert messages == ['received', 'received']


def test_esm_bulk_registration_preserves_child_cleanup(document):
    leaf = ESMWithDefaults()

    class CleanupSibling(ESMWithDefaults):
        def _get_model(self, doc, root, parent, comm):
            leaf._cleanup(root)
            return super()._get_model(doc, root, parent, comm)

    root = ReactWithChildren(items=[leaf, CleanupSibling()]).get_root(document)
    cleaned, sibling = root.data.items
    assert not cleaned._event_callbacks
    assert sibling._event_callbacks['data_event']


def test_esm_bulk_registration_preserves_replaced_data_callbacks(document):
    changes = []

    class CustomLinks(ESMWithDefaults):
        def _get_model(self, *args, **kwargs):
            model = super()._get_model(*args, **kwargs)
            model.data._callbacks = {'value': [lambda attr, old, new: changes.append(new)]}
            return model

    child = CustomLinks()
    root = ReactWithChildren(items=[child]).get_root(document)
    model = root.data.items[0]
    model.data.value = 9
    assert changes == [9]
    assert child.value == 1
    assert model._event_callbacks['data_event']


def test_esm_child_callbacks_available_during_build(document):
    from panel.models.esm import DataEvent

    class ChildWithHook(ESMWithDefaults):
        def _get_model(self, *args, **kwargs):
            model = super()._get_model(*args, **kwargs)
            model.data.value = 9
            model._trigger_event(DataEvent(model, 'during build'))
            return model

    child = ChildWithHook()
    messages = []
    child.on_msg(lambda event: messages.append(event.data))
    ReactWithChildren(items=[child]).get_root(document)
    assert child.value == 9
    assert messages == ['during build']


def test_esm_bulk_registration_does_not_link_embedded_data(document):
    from panel.models.esm import DataEvent

    child = ESMWithDefaults()
    messages = []
    child.on_msg(lambda event: messages.append(event.data))
    with config.set(embed=True):
        root = ReactWithChildren(items=[child]).get_root(document)
    model = root.data.items[0]
    model.data.value = 9
    model._trigger_event(DataEvent(model, 'embedded'))
    assert child.value == 1
    assert messages == ['embedded']


def test_esm_failed_render_finishes_pending_child_links(document):
    class Broken(ESMWithDefaults):
        def _get_model(self, *args, **kwargs):
            raise RuntimeError('cannot render')

    child = ESMWithDefaults()
    with pytest.raises(RuntimeError, match='cannot render'):
        ReactWithChildren(items=[child, Broken()]).get_root(document)
    (model, root), = child._models.values()
    assert _ESM_SUBSCRIPTIONS.get() is None
    assert '_pending_subscriptions' not in vars(model.data)
    model.data.value = 9
    assert child.value == 9


def test_esm_bulk_registration_is_not_shared_between_threads(document):
    parent = ReactWithChildren()
    root = parent.get_root(document)
    barrier = threading.Barrier(2, timeout=5)
    batches = []

    class Waiting(ESMWithDefaults):
        def _get_properties(self, doc):
            batches.append(_ESM_SUBSCRIPTIONS.get())
            barrier.wait()
            return super()._get_properties(doc)

    children = [Waiting(), Waiting()]
    groups = [ReactWithChildren(items=[child]) for child in children]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda group: group._get_model(document, root, root, None), groups))
    assert None not in batches
    assert batches[0] is not batches[1]
    for child in children:
        model, _ = child._models[root.ref['id']]
        assert '_pending_subscriptions' not in vars(model.data)
        model.data.value = 9
        assert child.value == 9


def test_esm_rendered_later_in_a_copied_context_is_registered(document):
    contexts = []

    class Copying(ESMWithDefaults):
        def _get_properties(self, doc):
            contexts.append(copy_context())
            return super()._get_properties(doc)

    root = ReactWithChildren(items=[Copying()]).get_root(document)
    late = ESMWithDefaults()
    batch = contexts[0].run(_ESM_SUBSCRIPTIONS.get)
    assert batch.doc is batch.root is None
    model = contexts[0].run(late._get_model, document, root, root, None)
    assert '_pending_subscriptions' not in vars(model.data)
    model.data.value = 9
    assert late.value == 9


def test_esm_rendered_by_a_worker_in_a_copied_context_has_its_own_batch(document):
    batches = []

    class Recording(ESMWithDefaults):
        def _get_properties(self, doc):
            batches.append(_ESM_SUBSCRIPTIONS.get())
            return super()._get_properties(doc)

    class Offloading(ESMWithDefaults):
        def _get_model(self, doc, root=None, parent=None, comm=None):
            group = ReactWithChildren(items=[Recording()])
            with ThreadPoolExecutor(1) as pool:
                pool.submit(copy_context().run, group._get_model, doc, root, root, comm).result()
            return super()._get_model(doc, root, parent, comm)

    ReactWithChildren(items=[Recording(), Offloading()]).get_root(document)
    assert None not in batches
    assert batches[0] is not batches[1]


def test_esm_callbacks_are_never_visible_before_they_are_registered(document):
    seen = []

    class Watching(ESMWithDefaults):
        def __getattribute__(self, name):
            if name == '_server_change':
                models = [model.data for child in children for model, _ in child._models.values()]
                seen.extend('_callbacks' not in vars(data) or len(data._callbacks) > 0 for data in models)
            return super().__getattribute__(name)

    children = [Watching(), Watching()]
    ReactWithChildren(items=children).get_root(document)
    assert seen and all(seen)


def test_esm_pending_callbacks_wait_for_another_thread_to_register(document):
    child = ESMWithDefaults()
    registering, read = threading.Event(), threading.Event()
    results = []

    class Reader(ESMWithDefaults):
        def _get_model(self, *args, **kwargs):
            (model, _), = child._models.values()
            batch = vars(model.data)['_pending_subscriptions']
            groups = batch.groups

            class Slow(type(groups)):
                def items(self):
                    registering.set()
                    read.wait(0.2)
                    return super().items()

            batch.groups = Slow(list, groups)

            def lookup():
                registering.wait(5)
                try:
                    results.append(len(model.data._callbacks))
                except Exception as e:
                    results.append(e)
                read.set()

            thread = threading.Thread(target=lookup)
            thread.start()
            batch.register()
            thread.join()
            return super()._get_model(*args, **kwargs)

    ReactWithChildren(items=[child, Reader()]).get_root(document)
    assert results and isinstance(results[0], int) and results[0] > 0


def test_esm_register_events_override_controls_subscriptions(document):
    class Quiet(ESMWithDefaults):
        def _register_events(self, *events, model, doc, comm):
            super()._register_events('data_event', model=model, doc=doc, comm=comm)

    model = Quiet().get_root(document)
    assert set(model.subscribed_events) == {'data_event'}


def test_esm_leaf_keeps_default_children(document, monkeypatch):
    leaf = ESMWithDefaults()
    model_type = leaf._bokeh_model
    assign = model_type.__setattr__

    def check(self, name, value):
        assert name != 'children'
        assign(self, name, value)

    with monkeypatch.context() as m:
        m.setattr(model_type, '__setattr__', check)
        model = leaf.get_root(document)
    assert model.children == []
    assert ReactWithChildren(items=[]).get_root(document).children == ['items']


@pytest.mark.parametrize(('attr', 'default', 'themed'), [('visible', True, False), ('value', 1, 2)])
def test_esm_default_reads_avoid_missing_theme_lookups(document, monkeypatch, attr, default, themed):
    root = ESMWithDefaults().get_root(document)
    model = root.data if attr == 'value' else root
    missing = []
    lookup = type(model).__getattr__

    def record(self, name):
        missing.append(name)
        return lookup(self, name)

    monkeypatch.setattr(type(model), '__getattr__', record)
    assert getattr(model, attr) == default
    assert model.themed_values() is None
    assert '__themed_values__' not in missing

    model.apply_theme({attr: themed})
    assert getattr(model, attr) == themed
    model.unapply_theme()
    assert getattr(model, attr) == default


def test_reactive_esm_get_model_matches_unfiltered_model(document, comm):
    from panel.io.resource_spec import resource_spec

    esm = ESMWithDefaults(value=2, css_classes=['foo'])
    model = esm.get_root(document, comm)

    props = esm._get_properties(document)
    props['external_resources'] = resource_spec(ESMWithDefaults)
    full = type(model)(**props)
    values = {k: v for k, v in model._property_values.items() if k != 'subscribed_events'}
    assert set(values) == set(full._property_values)
    for name, value in values.items():
        if name == 'data':
            data = value.properties_with_values()
            full_data = full.data.properties_with_values()
            assert data.pop('tags') == [f"__ref:{model.ref['id']}"]
            assert full_data.pop('tags') == []
            assert data == full_data
        else:
            assert value == full._property_values[name]


class ESMWithDataDefaults(ReactiveESM):

    count = param.Integer(default=1)

    direction: param.Selector[str] = param.Selector(default='ltr', objects=['ltr', 'rtl'])

    disabled = param.Boolean(default=False)

    label = param.String(default=None, allow_None=True)

    items = param.List(default=[])

    number = param.Number(default=0.5)

    options = param.Dict(default={})

    _esm = 'export function render() {}'


class ESMWithDataDefaultsSubclass(ESMWithDataDefaults):

    count = param.Integer(default=5)


def _spy_data_model_kwargs(monkeypatch, cls):
    kwargs = {}
    init = cls._data_model.__init__

    def spy(self, *args, **kw):
        kwargs.update(kw)
        init(self, *args, **kw)

    monkeypatch.setattr(cls._data_model, '__init__', spy)
    return kwargs


def test_reactive_esm_data_model_drops_default_properties(document, comm, monkeypatch):
    from bokeh.core.serialization import Serializer

    kwargs = _spy_data_model_kwargs(monkeypatch, ESMWithDataDefaults)
    esm = ESMWithDataDefaults(count=2, direction='ltr', disabled=False, number=0.5)
    model = esm.get_root(document, comm)

    assert set(kwargs) == {'count', 'name'}
    assert model.data.esm_constants == {}
    assert model.data.count == 2

    # The frontend DataModel is generated from the serialized definition,
    # so omitted properties must resolve to the same defaults there.
    serializer = Serializer()
    modeldef = serializer.encode(ESMWithDataDefaults._data_model)
    defaults = {prop['name']: prop.get('default') for prop in modeldef['properties']}
    assert defaults['esm_constants'] == serializer.encode({})
    for name in ('direction', 'disabled', 'label', 'items', 'number', 'options'):
        assert defaults[name] == serializer.encode(getattr(esm, name))
        assert getattr(model.data, name) == getattr(esm, name)


def test_reactive_esm_data_model_keeps_nonempty_constants(document):
    class WithConstants(ESMWithDefaults):
        _constants = {'factor': 2}

    assert WithConstants().get_root(document).data.esm_constants == {'factor': 2}


def test_reactive_esm_data_model_respects_subclass_defaults(document, comm, monkeypatch):
    kwargs = _spy_data_model_kwargs(monkeypatch, ESMWithDataDefaultsSubclass)
    esm = ESMWithDataDefaultsSubclass(count=1)
    model = esm.get_root(document, comm)

    assert kwargs['count'] == 1
    assert model.data.count == 1

    kwargs.clear()
    model = ESMWithDataDefaultsSubclass().get_root(Document(), comm)

    assert 'count' not in kwargs
    assert model.data.count == 5


def test_reactive_esm_data_model_matches_unfiltered_model(document, comm, monkeypatch):
    from bokeh.model import DataModel

    import panel.custom

    esm = ESMWithDataDefaults(count=2, label='foo', items=[1], options={})
    data = esm.get_root(document, comm).data

    drop = panel.custom.drop_default_properties
    monkeypatch.setattr(
        panel.custom, 'drop_default_properties',
        lambda model_type, props: props if issubclass(model_type, DataModel) else drop(model_type, props)
    )
    kwargs = _spy_data_model_kwargs(monkeypatch, ESMWithDataDefaults)
    full = esm.get_root(Document(), comm).data

    assert {'direction', 'disabled', 'number'} <= set(kwargs)
    assert data.properties_with_values(include_defaults=False).keys() == full.properties_with_values(include_defaults=False).keys()
    values, full_values = data.properties_with_values(), full.properties_with_values()
    assert values.pop('tags') != full_values.pop('tags')
    assert values == full_values


def test_reactive_esm_data_model_syncs_reset_to_default(document, comm):
    esm = ESMWithDataDefaults(count=2, disabled=True, label='foo')
    model = esm.get_root(document, comm)

    esm.param.update(count=1, disabled=False, label=None)

    assert model.data.count == 1
    assert model.data.disabled is False
    assert model.data.label is None
    assert {'count', 'disabled', 'label'} <= set(model.data._property_values)


def test_reactive_esm_children_append_attaches_without_recompute(document, comm, monkeypatch):
    from bokeh.document.models import DocumentModelManager

    from panel.config import config

    # Inlining the stylesheets of new children in a notebook replaces
    # models, which does require a recompute.
    monkeypatch.setattr(config, 'inline', False)
    md1 = Markdown('foo')
    esm = ESMWithChildren(children=[md1])

    model = esm.get_root(document, comm)
    document.add_root(model)

    recomputes = []
    recompute = DocumentModelManager.recompute
    monkeypatch.setattr(
        DocumentModelManager, 'recompute', lambda self: recomputes.append(1) or recompute(self)
    )

    md2 = Markdown('bar')
    esm.children = [md1, md2]

    ref = model.ref['id']
    assert ref in md1._models and ref in md2._models
    md2_model, _ = md2._models[ref]
    assert model.data.children == [md1._models[ref][0], md2_model]
    assert md2_model.document is document
    assert md2_model.id in document.models._models
    assert not recomputes

    monkeypatch.undo()
    attached = set(document.models._models)
    document.models.recompute()
    assert set(document.models._models) == attached


def test_render_esm_reflects_file_changes(tmp_path):
    esm_file = tmp_path / 'component.js'
    esm_file.write_text('export function render() { return "a" }')

    class ESMFromFile(ReactiveESM):
        _esm = esm_file

    assert 'return "a"' in ESMFromFile._render_esm()

    esm_file.write_text('export function render() { return "b" }')
    stat = esm_file.stat()
    os.utime(esm_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))

    assert 'return "b"' in ESMFromFile._render_esm()
