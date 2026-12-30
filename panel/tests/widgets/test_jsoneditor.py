from bokeh.document import Document

import panel as pn

from panel.io.resources import set_resource_mode
from panel.widgets import JSONEditor
from panel.widgets.misc import JSONEditor as MiscJSONEditor


def test_jsoneditor_widget(document, panel_ui):
    assert JSONEditor is MiscJSONEditor is panel_ui.JSONEditor
    editor = JSONEditor(value=[{'title': 'First'}], height=400, sizing_mode='stretch_width')
    model = editor.get_root(document)
    assert model.data.value == editor.value
    assert model.data.selection == []
    assert model.sizing_mode == 'stretch_width'
    assert model.height == 400
    editor.param.update(disabled=True, mode='form', value=[{'title': 'Second'}])
    assert model.disabled
    assert model.data.mode == 'form'
    assert model.data.value == [{'title': 'Second'}]


def test_jsoneditor_name_alias():
    editor = JSONEditor(label='Original')
    editor.name = 'Renamed'
    assert editor.label == 'Renamed'
    editor.label = 'Updated'
    assert editor.name == 'Updated'


def test_jsoneditor_inline_schema(document):
    with set_resource_mode('inline'):
        editor = JSONEditor()
        model = editor.get_root(document)
        document.add_root(model)
        assert model.esm.files == {}
        assert model.css_bundle.count('data:image/svg+xml') == 1
        editor.schema = {'type': 'object'}
        assert model.esm.files['jsoneditor-ajv.js'].startswith('data:text/javascript;base64,')
        assert JSONEditor(schema=editor.schema).get_root(document).esm is model.esm
        assert JSONEditor().get_root(Document()).esm.files == {}


def test_jsoneditor_preload(server_document):
    with pn.config.set(_bundle_preloads=[]), set_resource_mode('server'):
        pn.extension('jsoneditor')
        assert 'jsoneditor' in pn.config._bundle_preloads
        model = JSONEditor().get_root(server_document)
        assert list(JSONEditor._preload_urls()) == [(model.esm, 'fetch'), (model.css_bundle, 'style')]
