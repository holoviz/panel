from __future__ import annotations

import typing as t

from pathlib import Path

import param

from bokeh.events import ModelEvent

from panel.custom import _BundledJSComponent
from panel.io.resources import DIST_DIR
from panel.widgets.base import Widget

JSONEDITOR_VERSION = '10.4.3'


class JSONEditEvent(ModelEvent):

    event_name = 'json_edit'

    def __init__(self, model, data=None):
        self.data = data
        super().__init__(model=model)


class JSONEditor(_BundledJSComponent, Widget):
    """
    The `JSONEditor` widget edits JSON data such as dictionaries and lists.
    It supports templates for inserting objects and JSON Schema validation.

    Reference: https://panel.holoviz.org/reference/widgets/JSONEditor.html

    :Example:

    >>> JSONEditor(value={'items': [1, 2, 3]}, mode='tree')
    """

    menu = param.Boolean(default=True, doc="""
        Show the menu bar with actions such as sorting and transforming data.""")

    mode: t.Literal['tree', 'view', 'form', 'text', 'preview'] = param.Selector(
        default='tree', objects=['tree', 'view', 'form', 'text', 'preview'], doc="""
        Edit the tree, view it read-only, edit values in a form, edit plain
        JSON text or preview a large document.""")  # type: ignore[assignment, ty:invalid-assignment]

    name = param.String(default='', constant=False, doc="""
        Alias for label.""")

    schema = param.Dict(default=None, doc="""
        JSON schema to validate the data against.""")

    search = param.Boolean(default=True, doc="""
        Show the search box in the menu in tree, view and form modes.""")

    selection: list[dict[str, t.Any]] = param.List(default=[], item_type=dict, doc="""
        Start and end nodes of the selection, each with a path and value,
        or an empty list when no nodes are selected.""")  # type: ignore[assignment, ty:invalid-assignment]

    templates: list[dict[str, t.Any]] = param.List(item_type=dict, doc="""
        Templates for inserting objects from the context menu.""")  # type: ignore[assignment, ty:invalid-assignment]

    value = param.Parameter(default={}, instantiate=True, doc="""
        JSON data to edit.""")

    _bundle = DIST_DIR / 'jsoneditor.bundle.js'
    _bundle_files = {'jsoneditor-ajv.js': ('text/javascript', 'schema')}
    _esm = Path(__file__).with_name('jsoneditor.js')
    _esm_css = ('vanilla-picker/dist/vanilla-picker.csp.css', 'jsoneditor/dist/panel.css')
    _importmap = {'imports': {
        'jsoneditor': f'https://cdn.jsdelivr.net/npm/jsoneditor@{JSONEDITOR_VERSION}/dist/jsoneditor-minimalist.js',
        'vanilla-picker': 'https://cdn.jsdelivr.net/npm/vanilla-picker@2.12.3/dist/vanilla-picker.csp.mjs',
        'ajv': 'https://cdn.jsdelivr.net/npm/ajv@6.15.1/dist/ajv.min.js',
    }}
    _model_props = ('disabled',)
    _rename = {'label': None}

    @staticmethod
    def _prepare_bundle(modules, dist):
        from .build import prepare_bundle
        prepare_bundle(modules, dist)

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['_data_aliases'] = ['menu', 'mode', 'schema', 'search', 'selection', 'templates', 'value']
        return props
