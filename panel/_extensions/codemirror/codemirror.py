"""Native CodeMirror 6 widgets."""

import inspect

from functools import partial
from pathlib import Path

import param

from panel.io.state import state

from ._base import (
    EditorBase, _document, _EditorTheme, _validate_key,
)

_MODULES: dict[str, Path | str] = {}


def _position(value):
    if type(value) is not int or value < 0:
        raise ValueError(f'Expected a non-negative UTF-16 offset, got {value!r}.')
    return value


def _module(name):
    module = _MODULES[name]
    if isinstance(module, Path):
        return {'source': module.read_text(encoding='utf-8')}
    return {'url': module}


class _Extensions(param.List):
    def _validate(self, val):
        super()._validate(val)
        for name in val:
            if name not in _MODULES:
                raise ValueError(f'Unknown extension module {name!r}. Register it first.')


class _Rulers(param.List):
    def _validate(self, val):
        super()._validate(val)
        if any(type(column) is not int or column < 1 for column in val):
            raise ValueError('Rulers must be positive integers.')


class _KeyBindings(param.Dict):
    def _validate(self, val):
        super()._validate(val)
        if any(not isinstance(key, str) or not callable(callback) for key, callback in val.items()):
            raise ValueError('Key bindings must map key names to callables.')
        for key in val:
            _validate_key(key)


class _Selections(param.List):
    def _validate(self, val):
        super()._validate(val)
        for item in val:
            _position(item.get('anchor'))
            _position(item.get('head', item['anchor']))


class _Decorations(param.List):
    def _validate(self, val):
        super()._validate(val)
        for item in val:
            start = _position(item.get('from'))
            if 'to' in item and _position(item['to']) <= start:
                raise ValueError('A range decoration needs a non-empty range.')
            if not isinstance(item.get('class'), str):
                raise ValueError('A decoration needs a CSS class.')


class CodeMirror(EditorBase):
    """Edit a document using CodeMirror offsets, extensions and Python callbacks."""

    bracket_matching = param.Boolean(True, doc="""
        Highlight the bracket paired with the one at the cursor.""")

    close_brackets = param.Boolean(True, doc="""
        Insert matching closing brackets and quotes while typing.""")

    code_theme = _EditorTheme(default='github', class_=(str, tuple), allow_None=True, doc="""
        Panel code palette, Pygments style or pair of light and dark styles.""")

    completion_source = param.Callable(default=None, allow_refs=False, doc="""
        Sync or async function of a context dict returning completion options.""")

    debounce = param.Integer(150, bounds=(0, None), doc="""
        Milliseconds to wait before requesting completions, diagnostics or hover text.""")

    decorations = _Decorations(default=[], item_type=dict, doc="""
        Moving highlights with from, optional to and class. Omit to for a whole line.""")

    extensions = _Extensions(default=[], item_type=str, doc="""
        Names of registered JavaScript extension modules to load, in order.""")

    folding = param.Boolean(True, doc="""
        Enable code folding and show fold controls in the gutter.""")

    highlight_active_line = param.Boolean(True, doc="""
        Highlight the line containing the cursor.""")

    hover = param.Callable(default=None, allow_refs=False, doc="""
        Sync or async function of a context dict returning plain tooltip text or None.""")

    indent = param.Integer(default=4, bounds=(1, None), doc="""
        Number of columns per indentation level, at least one.""")

    key_bindings = _KeyBindings(default={}, allow_refs=False, doc="""
        Map CodeMirror key names to sync or async functions taking a context dict.
        Return a list of changes to edit the document, or None.""")

    keyboard_accessible = param.Boolean(True, doc="""
        Use Tab to move focus rather than indent.""")

    keymap = param.Selector[str](default='default', objects=['default', 'vim', 'emacs'], doc="""
        Keyboard mode. Additional bindings load on demand.""")

    line_numbers = param.Boolean(True, doc="""
        Display line numbers in the gutter.""")

    line_wrapping = param.Boolean(False, doc="""
        Wrap long lines to the width of the editor.""")

    linter = param.Callable(default=None, allow_refs=False, doc="""
        Sync or async function of a context dict returning diagnostics with
        from, to, severity, message and optional replacement actions.""")

    multiple_selections = param.Boolean(True, doc="""
        Allow more than one selection or cursor.""")

    placeholder = param.String('', doc="""
        Hint shown when the document is empty.""")

    rulers = _Rulers(default=[], item_type=int, doc="""
        Column numbers at which to draw vertical rules.""")

    search = param.Boolean(True, doc="""
        Enable CodeMirror's search panel and search key bindings.""")

    selections = _Selections(bounds=(1, None), default=[{'anchor': 0, 'head': 0}], item_type=dict, doc="""
        List of anchor and optional head offsets in UTF-16 units, primary first.""")

    soft_tabs = param.Boolean(True, doc="""
        Indent with spaces rather than tabs.""")

    _modules = param.List(default=[])
    _providers = param.Dict(default=dict(completion_source=False, hover=False, linter=0, keys=[]))
    _rename = {'completion_source': None, 'hover': None, 'linter': None, 'key_bindings': None, 'extensions': None}

    @param.depends('extensions', watch=True, on_init=True)
    def _load_modules(self):
        self._modules = [_module(name) for name in self.extensions]

    @param.depends('completion_source', 'hover', 'linter', 'key_bindings', watch=True, on_init=True)
    def _configure_callbacks(self):
        self._providers = {
            'completion_source': self.completion_source is not None,
            'hover': self.hover is not None,
            # A new source needs a lint pass even when the document hasn't changed.
            'linter': self._providers['linter'] + 1 if self.linter is not None else 0,
            'keys': list(self.key_bindings),
        }

    @classmethod
    def register_extension_module(cls, name, module):
        """Register a trusted ES module by local path or HTTP(S) URL."""
        if isinstance(module, str) and module.startswith(('https://', 'http://')):
            _MODULES[name] = module
        else:
            path = Path(module).resolve(strict=True)
            if not path.is_file():
                raise ValueError(f'Expected an extension module file, got {path}.')
            _MODULES[name] = path

    @classmethod
    def unregister_extension_module(cls, name):
        """Remove a registration without modifying already loaded editors."""
        _MODULES.pop(name, None)

    def apply_changes(self, changes):
        """Apply sorted, non-overlapping changes to the rendered buffer in one undo step."""
        changes = list(changes)
        end = 0
        for change in changes:
            if not isinstance(change, dict):
                raise TypeError('Changes must be dictionaries.')
            start = _position(change.get('from'))
            stop = _position(change.get('to', start))
            if start < end or stop < start:
                raise ValueError('Changes must be ordered and cannot overlap.')
            if not isinstance(change.get('insert', ''), str):
                raise TypeError('Inserted text must be a string.')
            end = stop
        self._send_msg({'command': 'changes', 'changes': changes})

    def scroll_to(self, position):
        """Scroll a UTF-16 offset into view without changing focus or selection."""
        self._send_msg({'command': 'scroll', 'pos': _position(position)})

    def _process_event(self, event):
        data = event.data
        if data.get('action') != 'request':
            return super()._process_event(event)
        kind = data['kind']
        if kind == 'key':
            callback = None if self.disabled else self.key_bindings.get(data['key'])
        elif kind in ('completion_source', 'linter', 'hover'):
            callback = getattr(self, kind)
        else:
            return
        text = _document(getattr(event, '_text', self.value))
        context = dict(text=text, pos=data['pos'], prefix=data['prefix'], selections=data['selections'])

        def reply(result):
            self._send_msg({'command': 'reply', 'request': data['request'], 'result': result})

        async def respond(awaitable):
            result = None
            try:
                result = await awaitable
            finally:
                reply(result)

        response = None
        try:
            if callback is not None and (event.model is None or data['revision'] == event.model.data._revision):
                response = callback(context)
        finally:
            if inspect.isawaitable(response):
                state.execute(partial(respond, response), schedule=False)
            else:
                reply(response)


class CodeMirrorDiff(CodeMirror):
    """Compare a fixed original with the editable document in value."""

    mode = param.Selector[str](default='side-by-side', objects=['side-by-side', 'unified'], doc="""
        Show the original alongside the edited document or show deletions inline.""")

    original = param.String(default='', doc="""
        Read-only base text for the comparison.""")

    # Panel attaches the diff-specific parameter signature to the constructor.
    def __init__(self, **params):
        super().__init__(**params)
