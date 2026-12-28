"""Code editors and diff views."""

from .._extensions.codemirror import CodeEditor, CodeMirror, CodeMirrorDiff
from ..config import config, panel_extension
from ..models.enums import ace_themes

if panel_extension._loaded and config.apply_signatures:
    panel_extension._apply_signatures((CodeEditor, CodeMirror, CodeMirrorDiff))

__all__ = ['CodeEditor', 'CodeMirror', 'CodeMirrorDiff', 'ace_themes']
