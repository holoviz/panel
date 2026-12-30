from __future__ import annotations

import shutil
import subprocess

from base64 import b64encode
from pathlib import Path

from panel.io.compile import check_cli_tool


def prepare_bundle(modules: Path, dist: Path) -> None:
    package = modules / 'jsoneditor'
    dist.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(package / 'NOTICE', dist / 'jsoneditor.NOTICE.txt')

    # esbuild would otherwise inline the same sprite eleven times.
    css = package / 'dist/jsoneditor.css'
    source = css.read_text(encoding='utf-8')
    if '--jsoneditor-icons' not in source:
        icons = b64encode((package / 'dist/img/jsoneditor-icons.svg').read_bytes()).decode('ascii')
        source = source.replace('url("./img/jsoneditor-icons.svg")', 'var(--jsoneditor-icons)')
        css.write_text(f':host {{ --jsoneditor-icons: url(data:image/svg+xml;base64,{icons}); }}\n' + source, encoding='utf-8')
    shutil.copyfile(Path(__file__).with_name('jsoneditor.css'), package / 'dist/panel.css')

    # PicoModal needs the focused control, not the outer shadow host.
    script = package / 'dist/jsoneditor-minimalist.js'
    source = script.read_text(encoding='utf-8')
    for before, after in (
        ('focused = document.activeElement', 'focused = iface.modalElem().getRootNode().activeElement'),
        ('from === document.activeElement', 'from === from.getRootNode().activeElement'),
    ):
        if before not in source and after not in source:
            raise RuntimeError('Recheck PicoModal focus handling before updating JSONEditor')
        source = source.replace(before, after)
    script.write_text(source, encoding='utf-8')

    subprocess.run([
        check_cli_tool('esbuild'), '--bundle', '--format=esm', '--minify',
        f'--outfile={dist / "jsoneditor-ajv.js"}',
    ], input=Path(__file__).with_name('ajv.js').read_bytes(), cwd=modules.parent, check=True)
