from __future__ import annotations

import shutil
import subprocess

from base64 import b64encode
from pathlib import Path

from panel.io.compile import check_cli_tool

# PicoModal's document listeners retain closed dialogs and handle Escape in the outer modal too.
_DIALOG_KEYS = """
function onDialogKey(iface, key, handle) {
  iface.afterCreate(() => iface.modalElem().addEventListener('keydown', event => {
    if (event.key !== key) return
    event.stopPropagation()
    handle(event)
  }))
}
"""


def prepare_bundle(modules: Path, dist: Path) -> None:
    package = modules / 'jsoneditor'
    vendor = package / 'dist'
    dist.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(package / 'NOTICE', dist / 'jsoneditor.NOTICE.txt')

    # esbuild would otherwise inline the same sprite eleven times.
    icons = b64encode((vendor / 'img/jsoneditor-icons.svg').read_bytes()).decode('ascii')
    css = (vendor / 'jsoneditor.css').read_text(encoding='utf-8')
    theme = Path(__file__).with_name('jsoneditor.css').read_text(encoding='utf-8')
    (vendor / 'panel.css').write_text(
        f':host {{ --jsoneditor-icons: url(data:image/svg+xml;base64,{icons}); }}\n'
        + css.replace('url("./img/jsoneditor-icons.svg")', 'var(--jsoneditor-icons)') + theme,
        encoding='utf-8',
    )

    source = (vendor / 'jsoneditor-minimalist.js').read_text(encoding='utf-8')
    start = source.index('var escapeKey = observable();')
    end = source.index('function manageFocus', start)
    source = source[:start] + _DIALOG_KEYS + source[end:]
    for before, after in (
        ('tabKey.watch(', "onDialogKey(iface, 'Tab', "),
        ('escapeKey.watch(', "onDialogKey(iface, 'Escape', "),
        ('focused = document.activeElement', 'focused = iface.modalElem().getRootNode().activeElement'),
        ('from === document.activeElement', 'from === from.getRootNode().activeElement'),
        # Document listeners see the shadow host, not the Selectr control.
        ('var target = e.target;', 'var target = e.composedPath()[0];'),
        ('nativeKeyboard: false', 'nativeKeyboard: true'),
        ('that.selected === document.activeElement', 'that.selected === that.selected.getRootNode().activeElement'),
        ('that.selected !== document.activeElement', 'that.selected !== that.selected.getRootNode().activeElement'),
        # An open dropdown would keep handling window keydowns after the dialog closes.
        ('query.oninput = debouncedUpdatePreview;',
         'query.oninput = debouncedUpdatePreview; modal.beforeClose(() => { '
         'for (const field of [filterField, filterRelation, sortField, sortOrder, selectFields]) field.selectr.destroy(); });'),
        # The context menu defines its keyboard handler but never binds it.
        ('dom.focusButton = focusButton;', 'dom.focusButton = focusButton; menu.onkeydown = this._onKeyDown.bind(this);'),
        ("this.dom.color.className = 'jsoneditor-color';",
         "this.dom.color.className = 'jsoneditor-color'; this.dom.color.tabIndex = this.editable.value ? 0 : -1;"),
    ):
        if source.count(before) != 1:
            raise RuntimeError(f'Recheck JSONEditor shadow DOM support: {before}')
        source = source.replace(before, after)
    (vendor / 'panel.js').write_text(source, encoding='utf-8')

    esbuild = check_cli_tool('esbuild')
    if esbuild is None:
        raise RuntimeError('esbuild is required to build the JSONEditor bundle.')
    subprocess.run([
        esbuild, '--bundle', '--format=esm', '--minify',
        f'--outfile={dist / "jsoneditor-ajv.js"}',
    ], input=Path(__file__).with_name('ajv.js').read_bytes(), cwd=modules.parent, check=True)
