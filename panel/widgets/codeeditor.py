"""
Defines the CodeEditor widget based on Ace.
"""
from __future__ import annotations

import typing as t

import param

from pyviz_comms import JupyterComm

from ..config import config
from ..models.enums import ace_themes
from ..util import lazy_load
from ..util.parameters import CodeTheme
from .base import Widget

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


if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

class CodeEditor(Widget):
    """
    The CodeEditor widget allows displaying and editing code in the
    powerful Ace editor.

    Reference: https://panel.holoviz.org/reference/widgets/CodeEditor.html

    :Example:

    >>> CodeEditor(value="print('Hello')", language='python', theme='monokai')
    """

    annotations: list[dict[str, t.Any]] = param.List(default=[], item_type=dict, doc="""
        List of annotations to add to the editor.""")  # type: ignore[assignment, ty:invalid-assignment]

    code_theme = CodeTheme(default=None, class_=(str, tuple), doc="""
        Colors the editor like the code blocks of a Markdown pane with
        the same code_theme, overriding the Ace theme. A named code
        theme, e.g. 'github' or 'solarized', has a palette for the light
        and the dark color scheme and follows the color scheme of the
        page. The name of a Pygments style, e.g. 'monokai', applies that
        style in both. A (light, dark) tuple of names uses each in one
        color scheme. 'default' colors the editor from the code palette
        of the theme, Panel's dark palette unless the design defines its
        own. When unset the editor uses the Ace theme.""")

    completions = _Completions(default=None, allow_refs=False, doc="""
        Live suggestions as a list or a synchronous function that takes the
        prefix at the cursor and returns a list. Each item is a string or a
        dict with 'value' and an optional 'meta' label. None keeps Ace's defaults.""")

    cursor = _Cursor(default=(0, 0), doc="""
        Zero-based (row, column) of the cursor. Setting it moves the cursor
        without taking keyboard focus. Columns count UTF-16 code units.""")

    filename = param.String(doc="Filename from which to deduce language")

    format = param.Event(doc="""
        Triggered after committing the editor text when format_key is pressed.""")

    format_key = param.String(default=None, doc="""
        Ace shortcut for the format event, e.g. 'Shift-Alt-F'. None disables it.""")

    language = param.String(default='text', doc="Language of the editor")

    indent = param.Integer(default=4, doc="The default indent size.")

    keyboard_accessible = param.Boolean(default=False, doc="""
        Whether Tab moves the focus out of the editor rather than indenting.
        The editor is entered with Enter and left with Escape, so a keyboard
        user is not trapped in it.""")

    markers: list[dict[str, t.Any]] = _Markers(default=[], item_type=dict, doc="""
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
        changes.""")  # type: ignore[assignment, ty:invalid-assignment]

    on_keyup = param.Boolean(default=True, doc="""
        Whether to update the value on every key press or only upon loss of focus / hotkeys.""")

    print_margin = param.Boolean(default=False, doc="""
        Whether to show the a print margin.""")

    readonly = param.Boolean(default=False, doc="""
        Define if editor content can be modified. Alias for disabled.""")

    run = param.Event(doc="""
        Triggered after committing the editor text when run_key is pressed.""")

    run_key = param.String(default=None, doc="""
        Ace shortcut for the run event, e.g. 'Ctrl-Enter|Command-Enter'.
        None disables the event.""")

    soft_tabs = param.Boolean(default=False, doc="Whether to use spaces instead of tabs.")

    soft_wrap = param.Boolean(default=False, doc="Whether to wrap long lines.")

    theme: str = param.Selector(
        default="github_light_default", objects=list(ace_themes), doc="""
        The Ace theme. If no value is provided, it defaults to the current
        theme set by pn.config.theme, as specified in the
        CodeEditor.THEME_CONFIGURATION dictionary. If not defined there, it
        falls back to the default parameter value. 'panel' colors the
        editor from the code palette of the theme, like code_theme='default'.
        Ignored while a code_theme is set.""")  # type: ignore[assignment, ty:invalid-assignment]

    value = param.String(default="", doc="""
        Current text. With `on_keyup=False`, changes are committed on blur,
        Ctrl+Enter (Cmd+Enter on macOS), or a run or format shortcut.""")

    value_input = param.String(default="", doc="""
        State of the current code updated on every key press. Identical to `value` if `on_keyup`.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        "code_theme": None, "value": "code", "value_input": "code_input",
        "name": None, "label": None, "run": None, "format": None,
    }

    _stylesheet_params: t.ClassVar[tuple[str, ...]] = ('stylesheets', 'code_theme')

    THEME_CONFIGURATION: t.ClassVar[dict[str,str]] = {"dark": "github_dark", "default": "github_light_default"}

    def __init__(self, **params):
        if 'readonly' in params:
            params['disabled'] = params['readonly']
        elif 'disabled' in params:
            params['readonly'] = params['disabled']
        if "theme" not in params:
            params["theme"]=self._get_theme(config.theme)
        super().__init__(**params)
        self._internal_callbacks.append(
            self.param.watch(self._update_disabled, ['disabled', 'readonly'])
        )
        self.jslink(self, readonly='disabled', bidirectional=True)
        self._edit_queues = {}

    @param.depends("value", watch=True)
    def _update_value_input(self):
        self.value_input = self.value

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        CodeEditor._widget_type = lazy_load(
            'panel.models.ace', 'AcePlot', isinstance(comm, JupyterComm),
            root, ext='codeeditor'
        )
        model = super()._get_model(doc, root, parent, comm)
        self._register_events('ace_event', model=model, doc=doc, comm=comm)
        return model

    def _send_command(self, command: str, **kwargs: t.Any) -> None:
        from ..models.ace import AceCommand
        self._send_event(AceCommand, data=dict(command=command, **kwargs))

    def _event_queues(self, event):
        # Completions use their own request IDs and must not hold up typing.
        if event is not None and event.data['action'] == 'complete':
            return None
        return self._edit_queues

    def _process_event(self, event) -> None:
        data = event.data
        action = data['action']
        if action == 'run' and self.run_key and not self.readonly:
            self.param.trigger('run')
        elif action == 'format' and self.format_key and not self.readonly:
            self.param.trigger('format')
        elif action == 'complete' and callable(self.completions):
            items = self.completions(data['prefix'])
            _validate_completions(items)
            self._send_command('complete', request=data['request'], items=_completion_items(items))

    def focus(self) -> None:
        """Give the rendered editor keyboard focus at the current cursor."""
        self._send_command('focus')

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
        self._send_command('replace', text=text, start=start, end=end)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        if (items := params.get('completions')) is not None:
            params['completions'] = 'python' if callable(items) else _completion_items(items)
        if 'code_theme' in params:
            params.setdefault('stylesheets', list(self.stylesheets))
            params.setdefault('theme', self.theme)
        if self.code_theme is not None and 'theme' in params:
            params['theme'] = 'panel'
        params = super()._process_param_change(params)
        if self.code_theme is not None and 'stylesheets' in params:
            from ..theme.code import code_theme_css
            if css := code_theme_css(self.code_theme):
                params['stylesheets'] = [*params['stylesheets'], css]
        return params

    def _update_disabled(self, *events: param.parameterized.Event):
        for event in events:
            if event.name == 'disabled':
                self.readonly = event.new
            elif event.name == 'readonly':
                self.disabled = event.new

    @classmethod
    def _get_theme(cls, config_theme: str)->str:
        return cls.THEME_CONFIGURATION.get(config_theme, cls.param.theme.default)
