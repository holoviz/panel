"""Document transport shared by the compatibility and native APIs."""

import json
import re

from collections import deque
from functools import lru_cache, partial
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from weakref import WeakSet, WeakValueDictionary

import param

from panel.custom import _BundledJSComponent
from panel.io.document import unlocked
from panel.io.model import apply_changes_without_dispatch
from panel.io.notebook import push
from panel.io.resources import DIST_DIR
from panel.io.state import state
from panel.models.esm import DataEvent, ESMEvent
from panel.reactive import _EVENTS_LOCK
from panel.util import classproperty, param_reprs
from panel.util.parameters import CodeTheme
from panel.widgets.base import Widget

_PACKAGES = {
    '@codemirror/autocomplete': '6.20.4',
    '@codemirror/commands': '6.11.2',
    '@codemirror/lang-css': '6.3.1',
    '@codemirror/lang-html': '6.4.12',
    '@codemirror/lang-javascript': '6.2.5',
    '@codemirror/lang-json': '6.0.2',
    '@codemirror/lang-markdown': '6.5.3',
    '@codemirror/lang-python': '6.2.1',
    '@codemirror/lang-sql': '6.10.0',
    '@codemirror/lang-yaml': '6.1.4',
    '@codemirror/language': '6.13.1',
    '@codemirror/language-data': '6.5.2',
    '@codemirror/legacy-modes': '6.5.5',
    '@codemirror/lint': '6.9.8',
    '@codemirror/merge': '6.13.0',
    '@codemirror/search': '6.7.3',
    '@codemirror/state': '6.7.6',
    '@codemirror/view': '6.44.5',
    '@lezer/common': '1.5.7',
    '@lezer/highlight': '1.2.5',
    '@lezer/lr': '1.4.14',
    '@replit/codemirror-emacs': '6.1.0',
    '@replit/codemirror-vim': '6.4.0',
    'ace-builds': '1.40.1',
}


@lru_cache(maxsize=2)
def _catalog(path, mtime_ns):
    languages = json.loads(path.read_text(encoding='utf-8'))
    aliases = json.loads((Path(__file__).parent / 'models/aliases.json').read_text(encoding='utf-8'))
    languages.update({alias: languages[key] for alias, key in aliases.items()})
    return languages


def _languages(dist):
    path = dist / 'codemirror/languages.json'
    return _catalog(path, path.stat().st_mtime_ns) if path.is_file() else {}


def _validate_key(key, *, ace=False):
    # Match CodeMirror's multi-stroke syntax, including a literal trailing '-'.
    modifiers: tuple[str, ...] = ('cmd', 'meta', 'alt', 'ctrl', 'control', 'shift', 'mod')
    if ace:
        modifiers += ('command', 'option')
    for stroke in key.lower().split(' '):
        *prefix, name = re.split('-(?!$)', stroke)
        if not name.strip() or name in modifiers or (name.endswith('-') and name != '-'):
            raise ValueError(f'Expected a key name in {key!r}.')
        for modifier in prefix:
            if modifier not in (*modifiers, 'm', 'a', 'c', 's'):
                raise ValueError(f'Unrecognized key modifier {modifier!r} in {key!r}.')


def _document(text):
    # CodeMirror counts each line break as one unit, including CRLF input.
    return text.replace('\r\n', '\n').replace('\r', '\n') if '\r' in text else text


def _apply_changes(text, changes, length):
    # CodeMirror's UTF-16 offsets already index ASCII strings directly.
    width = 1 if text.isascii() else 2
    raw = text if width == 1 else text.encode('utf-16-le')
    if length != len(raw) // width:
        return None
    if not changes:
        return text
    parts = []
    end = 0
    for change in changes:
        start, stop = width * change['from'], width * change['to']
        if not end <= start <= stop <= len(raw):
            raise ValueError('Invalid document patch.')
        insert = change['insert']
        parts.extend((raw[end:start], insert if width == 1 else insert.encode('utf-16-le')))
        end = stop
    parts.append(raw[end:])
    return ''.join(parts) if width == 1 else b''.join(parts).decode('utf-16-le')


class _DocumentPatch(dict):
    def __repr__(self):
        # Debug logs otherwise format the entire document twice per keystroke.
        return f'<patch: {", ".join(self)}>'


class _EditorTheme(CodeTheme):
    def _validate(self, val):
        # Importing panel.theme while widgets are being defined creates a cycle.
        if val != 'github':
            super()._validate(val)


class EditorBase(_BundledJSComponent, Widget):
    """An editor backed by a single CodeMirror module graph."""

    code_theme = _EditorTheme(default=None, class_=(str, tuple), doc="""
        Panel code palette, Pygments style or pair of light and dark styles.
        Named palettes such as 'github' follow the page color scheme.""")

    filename = param.String(doc="""
        File path from which to infer the language.""")

    indent = param.Integer(default=4, doc="""
        Number of columns per indentation level.""")

    keyboard_accessible = param.Boolean(default=False, doc="""
        Let Tab move focus out instead of indenting. Enter starts editing
        from the keyboard focus stop and Escape returns to it.""")

    language = param.String(default='text', doc="""
        Language name for syntax highlighting. Unknown names render as text.""")

    name = param.String(default='', constant=False, allow_None=False, doc="""
        Alias for label, as on other Panel widgets.""")

    soft_tabs = param.Boolean(default=False, doc="""
        Indent with spaces rather than tabs.""")

    value = param.String(default='', doc="""
        Current document text.""")

    _revision = param.Integer(default=0)

    __abstract = True
    _bundle = DIST_DIR / 'codemirror.bundle.js'
    _esm = Path(__file__).parent / 'models' / 'editor.js'
    _importmap = {'imports': {
        name: f'https://cdn.jsdelivr.net/npm/{name}@{version}' for name, version in _PACKAGES.items()
    }}
    _rename = {'code_theme': None, 'label': 'label', 'name': None}
    _stylesheet_params = ('stylesheets', 'code_theme')
    _patch_lock = Lock()

    def __init__(self, **params):
        self._edit_queues = {}
        # The scheduled callbacks own the queue so closing a session releases its edits.
        self._deferred_edits = WeakValueDictionary()
        self._pending_patches: WeakSet[DataEvent] = WeakSet()
        self._transport_params = [name for name in type(self).param if name.startswith('_')]
        super().__init__(**params)
        self._infer_language = self.language == 'text'
        self._internal_callbacks.append(self.param.watch(self._language_source, ['filename', 'language']))
        # Negative precedence on the class would omit these from the ESM data model.
        for name in self._transport_params:
            self.param[name].precedence = -1

    @property
    def _linkable_params(self):
        return [name for name in super()._linkable_params if name not in self._transport_params]

    def __repr__(self, depth=0):
        params = param_reprs(self, skip=self._transport_params)
        return f"{type(self).__name__}({', '.join(params)})"

    @staticmethod
    def _prepare_bundle(modules, dist):
        from .build import prepare_bundle
        prepare_bundle(modules, dist)

    @classproperty
    def _bundle_files(cls):
        plugins = {*_languages(cls._bundle.parent).values(), 'vim', 'emacs'}
        return {f'codemirror/chunks/{name}.js': ('text/javascript', name) for name in sorted(plugins)}

    @classmethod
    def _include_optional_files(cls, bundle, enabled):
        language, filename, keymap = enabled('language'), enabled('filename'), enabled('keymap')
        if not (language or filename or keymap):
            return
        names = {keymap}
        languages = _languages(cls._bundle.parent)
        if filename:
            # Filename detection runs in the browser, including on later renames.
            names.update(languages.values())
        elif language:
            names.add(languages.get(language.lower().removeprefix('ace/mode/')))
        super()._include_optional_files(bundle, names.__contains__)

    def _language_source(self, *events):
        # A move can create a new model. Remember even an explicit switch to plain text.
        self._infer_language = events[-1].name == 'filename'

    def _get_model(self, doc, root=None, parent=None, comm=None):
        model = super()._get_model(doc, root, parent, comm)
        # Bokeh owns disabled, so it cannot be a data alias. Links work before render.
        model.js_link('disabled', model.data, 'disabled')
        model.data.js_link('disabled', model, 'disabled')
        return model

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['disabled'] = self.disabled
        if self.filename and self._infer_language:
            props['data'].esm_constants = dict(self._constants, detect_filename=True)
        if self.sizing_mode not in ('stretch_width', 'stretch_both', 'scale_width', 'scale_both'):
            props.setdefault('width', 300)
        if self.sizing_mode not in ('stretch_height', 'stretch_both', 'scale_height', 'scale_both'):
            props.setdefault('height', 300)
        return props

    def _process_param_change(self, params):
        if 'code_theme' in params:
            params.setdefault('stylesheets', list(self.stylesheets))
        props = super()._process_param_change(params)
        if self.code_theme is not None and 'stylesheets' in props:
            from panel.theme.code import code_theme_css
            if self.code_theme == 'github' and find_spec('pygments') is None:
                # Panel's GitHub dark palette normally comes from Pygments.
                css = """:host {
                  --code-block-bg: light-dark(#f6f8fa, #0d1117);
                  --code-text: light-dark(#24292f, #e6edf3);
                  --code-keyword: light-dark(#cf222e, #ff7b72);
                  --code-literal-string: light-dark(#0a3069, #a5d6ff);
                  --code-literal-number: light-dark(#0550ae, #a5d6ff);
                  --code-comment: light-dark(#6e7781, #8b949e);
                  --code-name-function: light-dark(#8250df, #d2a8ff);
                  --code-operator: light-dark(#24292f, #ff7b72);
                }"""
            else:
                css = code_theme_css(self.code_theme)
            if css:
                props['stylesheets'] = [*props['stylesheets'], css]
        return props

    def _update_model(self, events, msg, root, model, doc, comm):
        super()._update_model(events, msg, root, model, doc, comm)
        if 'disabled' in msg:
            model.disabled = model.data.disabled

    def _set_on_model(self, msg, root, model):
        # CodeEditor mirrors a Python replacement locally on both sides. Only
        # the value message needs to carry the text and advance the revision.
        if 'value_input' in msg and msg['value_input'] == self.value and model.value != self.value:
            msg = dict(msg)
            self._set_local(root.id, model, {'value_input': msg.pop('value_input')})
        # The ordered patch stream belongs to one generation of one model.
        # Only a Python replacement starts a new stream, never an echoed edit.
        if any(key in msg and msg[key] != getattr(model, key) for key in ('value', 'value_input')):
            msg = {**msg, '_revision': model._revision + 1}
        return super()._set_on_model(msg, root, model)

    def _resync_document(self, view, model, revision):
        # Unlike _send_msg, address only the session that sent the stale patch.
        _, root, doc, comm = view
        values = {'value': model.data.value}
        if 'value_input' in self.param:
            values.update(value_input=model.data.value_input, _has_input=model.data._has_input)
        event = ESMEvent(model=model, data=dict(command='resync', base=revision, revision=model.data._revision, values=values))
        if doc.session_context and not comm and not state._unblocked(doc):
            doc.add_next_tick_callback(partial(doc.callbacks.send_event, event))
            return
        with unlocked():
            doc.callbacks.send_event(event)
        if comm and 'embedded' not in root.tags:
            push(doc, comm)

    def _server_event(self, doc, event):
        patch = event.data.get('action') == 'patch'
        if not state._thread_pool and doc.session_context and (
            self._deferred_edits.get(id(doc)) or (patch and not state._unblocked(doc))
        ):
            # Locked callbacks can run out of order. Each takes the oldest edit.
            with _EVENTS_LOCK:
                changes = self._events.pop(doc, {})
            queue = self._deferred_edits.setdefault(id(doc), deque())
            queue.append((changes, event))
            doc.add_next_tick_callback(partial(self._process_next_edit, doc, queue))
            return
        if not patch:
            return super()._server_event(doc, event)
        # Flush earlier property changes before applying a relative edit.
        if self._events.get(doc):
            if state._thread_pool:
                self._submit_events(doc)
            else:
                self._change_event(doc)
        self._comm_event(doc, event)

    def _process_next_edit(self, doc, queue):
        changes, event = queue.popleft()
        if changes:
            self._change_event(doc, changes)
        self._comm_event(doc, event)

    def _event_queues(self, event):
        if event is not None:
            action = event.data.get('action')
            if action == 'complete':
                return None
            if action == 'patch':
                with self._patch_lock:
                    self._pending_patches.add(event)
            if action == 'request' and event.data['kind'] in ('completion_source', 'linter', 'hover'):
                # Full edits reach the Bokeh model before their Param watchers run.
                # Patches only reach it inside the queue, so wait for those first.
                with self._patch_lock:
                    if not self._pending_patches:
                        event._text = event.model.data.value if event.model is not None else self.value
                        return None
        return self._edit_queues

    def _process_event(self, event):
        if event.data.get('action') != 'patch':
            return super()._process_event(event)
        try:
            changes = self._apply_patch(event)
        finally:
            with self._patch_lock:
                self._pending_patches.discard(event)
        if changes:
            self._process_events(changes)

    def _apply_patch(self, event):
        data = event.data
        model = event.model
        ref = next((ref for ref, (m, _) in self._models.items() if m is model), None)
        if ref is None or (view := state._views.get(ref)) is None:
            return
        attr = 'value_input' if 'value_input' in self.param else 'value'
        draft = attr == 'value_input' and model.data._has_input
        value = None
        if data['revision'] == model.data._revision:
            text = _document(model.data.value_input if draft else model.data.value)
            value = _apply_changes(text, data['changes'], data['length'])
        if value is None:
            self._resync_document(view, model, data['revision'])
            return
        changes = _DocumentPatch({attr: value})
        if data['commit']:
            changes['value'] = value
        elif attr == 'value_input' and not draft:
            changes['_has_input'] = True
        # Keep future views and saves current, without echoing megabytes to
        # the originating session. Other sessions receive normal Param updates.
        self._set_local(ref, model.data, changes)
        return changes

    def _set_local(self, ref, model, changes):
        previous = self._changing.get(ref)
        self._changing[ref] = list(changes)
        try:
            if model.document is None:
                model.update(**changes)
            else:
                apply_changes_without_dispatch(model.document, model, changes)
        finally:
            if previous is None:
                self._changing.pop(ref, None)
            else:
                self._changing[ref] = previous

    def focus(self):
        """Give the rendered editor keyboard focus at the current selection."""
        self._send_msg({'command': 'focus'})
