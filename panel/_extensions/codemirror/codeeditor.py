"""Panel CodeEditor compatibility API, based on Panel's BSD-licensed widget."""

from __future__ import annotations

import keyword
import typing as t

import param

from panel.config import config
from panel.models.enums import ace_themes

from ._base import EditorBase, _validate_key

_MARKER_TYPES = ('fullLine', 'screenLine', 'text')


def _is_row(value: t.Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_position(position: t.Any) -> None:
    if not isinstance(position, tuple) or len(position) != 2 or not all(map(_is_row, position)):
        raise ValueError(f'Expected a pair of non-negative integers (row, column), got {position!r}.')


def _validate_completions(items):
    if not isinstance(items, list):
        raise ValueError('Expected a list of completions.')
    for item in items:
        if isinstance(item, str):
            continue
        if isinstance(item, dict) and isinstance(item.get('value'), str) and isinstance(item.get('meta', ''), str):
            continue
        raise ValueError("Completions must be strings or dicts with a string 'value' and optional string 'meta'.")


def _completion_items(items):
    return [
        {'value': item} if isinstance(item, str) else {k: item[k] for k in ('value', 'meta') if k in item}
        for item in items
    ]


class _Cursor(param.Tuple):

    def _validate(self, val):
        super()._validate(val)
        _validate_position(val)


class _Completions(param.Parameter):

    def _validate(self, val):
        if val is not None and not callable(val):
            _validate_completions(val)


class _Shortcut(param.String):

    def _validate(self, val):
        super()._validate(val)
        if val:
            for key in val.split('|'):
                _validate_key(key.strip(), ace=True)


class _Markers(param.List):
    """A list of CodeEditor markers, validated before it is stored."""

    def _validate(self, val):
        super()._validate(val)
        for marker in val or []:
            start = marker.get('start_row')
            if not _is_row(start):
                raise ValueError(
                    f"CodeEditor markers require a non-negative integer 'start_row', got {marker!r}."
                )
            end = marker.get('end_row', start)
            if not _is_row(end) or end < start:
                raise ValueError(
                    f"CodeEditor marker 'end_row' must be an integer >= 'start_row', got {marker!r}."
                )
            if marker.get('type', 'fullLine') not in _MARKER_TYPES:
                raise ValueError(
                    f"CodeEditor marker 'type' must be one of {_MARKER_TYPES}, got {marker!r}."
                )


class CodeEditor(EditorBase):
    """Edit code with Panel's row-based API and Ace-compatible theme and key names."""

    annotations = param.List[list[dict[str, t.Any]]](default=[], item_type=dict, doc="""
        List of annotations to add to the editor.""")

    completions = _Completions(default=None, allow_refs=False, doc="""
        Live suggestions as a list or a synchronous function that takes the
        prefix at the cursor and returns a list. Each item is a string or a
        dict with 'value' and an optional 'meta' label. None uses manual completion.""")

    cursor = _Cursor(default=(0, 0), doc="""
        Zero-based (row, column) of the cursor. Setting it moves the cursor
        without taking keyboard focus. Columns count UTF-16 code units.""")

    format = param.Event(doc="""
        Triggered after committing the editor text when format_key is pressed.""")

    format_key = _Shortcut(default=None, doc="""
        Ace shortcut for the format event, e.g. 'Shift-Alt-F'.
        None or an empty string disables it.""")

    markers = _Markers(default=[], item_type=dict, doc="""
        List of markers highlighting ranges of rows. Each marker is a dict
        with a zero-based ``start_row``, an optional inclusive ``end_row``
        (defaults to ``start_row``), an optional CSS ``class`` for the
        highlight (defaults to ``pn-ace-marker``, set it to ``None`` to only
        mark the gutter), an optional ``gutter_class`` added to the gutter
        cell of every marked row, and an optional ``type``: ``'fullLine'``
        (default), ``'screenLine'`` or ``'text'``, where a text marker spans
        ``start_column`` to ``end_column``. Setting the parameter replaces
        all previous markers. Markers stay at the rows they were set on and
        do not follow edits, so recompute and set them when the text
        changes.""")

    on_keyup = param.Boolean(default=True, doc="""
        Whether to update the value on every key press or only upon loss of focus / hotkeys.""")

    print_margin = param.Boolean(default=False, doc="""
        Whether to show an 80-column print margin.""")

    readonly = param.Boolean(default=False, doc="""
        Define if editor content can be modified. Alias for disabled.""")

    run = param.Event(doc="""
        Triggered after committing the editor text when run_key is pressed.""")

    run_key = _Shortcut(default=None, doc="""
        Ace shortcut for the run event, e.g. 'Ctrl-Enter|Command-Enter'.
        None or an empty string disables it.""")

    soft_wrap = param.Boolean(default=False, doc="Whether to wrap long lines.")

    theme = param.Selector[str](
        default="github_light_default", objects=list(ace_themes), doc="""
        The Ace theme. If no value is provided, it defaults to the current
        theme set by pn.config.theme, as specified in the
        CodeEditor.THEME_CONFIGURATION dictionary. If not defined there, it
        falls back to the default parameter value. 'panel' colors the
        editor from the code palette of the theme, like code_theme='default'.
        Ignored while a code_theme is set.""")

    value = param.String(default="", doc="""
        Current text. With `on_keyup=False`, changes are committed on blur,
        Ctrl+Enter (Cmd+Enter on macOS), or a run or format shortcut.""")

    value_input = param.String(default="", doc="""
        State of the current code updated on every key press. Identical to `value` if `on_keyup`.""")

    # An empty draft and an untouched editor both have value_input == ''.
    _has_input = param.Boolean(default=False)

    _constants = {"python_keywords": keyword.kwlist}
    _rename = {'run': None, 'format': None}

    THEME_CONFIGURATION: t.ClassVar[dict[str, str]] = {"dark": "github_dark", "default": "github_light_default"}

    def __init__(self, **params):
        if 'readonly' in params:
            params['disabled'] = params['readonly']
        elif 'disabled' in params:
            params['readonly'] = params['disabled']
        if "theme" not in params:
            params["theme"] = self._get_theme(config.theme)
        super().__init__(**params)
        self.jslink(self, readonly='disabled', bidirectional=True)
        self._internal_callbacks.append(
            self.param.watch(self._update_disabled, ['disabled', 'readonly'])
        )

    @param.depends("value", watch=True)
    def _update_value_input(self):
        self.value_input = self.value

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['_data_aliases'] = [
            ('code', 'value'), ('code_input', 'value_input'),
            'annotations', 'completions', 'cursor', 'filename', 'format_key', 'indent',
            'keyboard_accessible', 'language', 'markers', 'on_keyup', 'print_margin',
            'readonly', 'run_key', 'soft_tabs', 'soft_wrap', 'theme', 'value', 'value_input',
        ]
        return props

    def _process_events(self, events):
        # Normalize before Panel records the incoming values for echo suppression.
        if 'cursor' in events:
            events['cursor'] = tuple(events['cursor'])
        super()._process_events(events)

    def _process_event(self, event) -> None:
        data = event.data
        action = data.get('action')
        if action == 'run' and self.run_key and not self.readonly:
            self.param.trigger('run')
        elif action == 'format' and self.format_key and not self.readonly:
            self.param.trigger('format')
        elif action == 'complete' and callable(self.completions):
            reply = {'command': 'complete', 'request': data['request'], 'items': []}
            try:
                items = self.completions(data['prefix'])
                _validate_completions(items)
                reply['items'] = _completion_items(items)
            finally:
                self._send_msg(reply)
        else:
            super()._process_event(event)

    def goto(self, row: int, column: int = 0) -> None:
        """Move to a zero-based position, scroll it into view and focus the editor."""
        self.cursor = (row, column)
        self.focus()

    def replace(
        self, text: str, start: tuple[int, int] | None = None, end: tuple[int, int] | None = None,
    ) -> None:
        """Replace text in the rendered editor as one undoable edit.

        Supply zero-based (row, column) positions for the start and
        exclusive end, or omit both to replace the entire document.
        The browser applies the edit to the current buffer and sends the
        result back to ``value`` and ``value_input``. Before display, set
        ``value`` directly, since there is no editor to apply the edit.
        """
        if not isinstance(text, str):
            raise TypeError('Replacement text must be a string.')
        if (start is None) != (end is None):
            raise ValueError('Specify both start and end or neither.')
        if start is not None and end is not None:
            _validate_position(start)
            _validate_position(end)
            if end < start:
                raise ValueError('The end of the range must not precede the start.')
        self._send_msg({'command': 'replace', 'text': text, 'start': start, 'end': end})

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        if (items := params.get('completions')) is not None:
            params['completions'] = 'python' if callable(items) else _completion_items(items)
        if 'code_theme' in params:
            params.setdefault('stylesheets', list(self.stylesheets))
            params.setdefault('theme', self.theme)
        if self.code_theme is not None and 'theme' in params:
            params['theme'] = 'panel'
        return super()._process_param_change(params)

    def _update_disabled(self, *events: param.parameterized.Event):
        for event in events:
            if event.name == 'disabled':
                self.readonly = event.new
            elif event.name == 'readonly':
                self.disabled = event.new

    @classmethod
    def _get_theme(cls, config_theme: str) -> str:
        return cls.THEME_CONFIGURATION.get(config_theme, cls.param.theme.default)
