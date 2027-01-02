"""Build the browser tests' import-map dependencies alongside the Playwright install."""
import shutil
import subprocess

from pathlib import Path

from panel.io.compile import check_cli_tool

ROOT = Path(__file__).parents[3] / 'node_modules' / '.cache' / 'panel-tests'
NPM_CACHE = ROOT / 'npm-cache'


def _require_tool(name):
    path = check_cli_tool(name)
    if path is None:
        raise RuntimeError(f'Cannot build UI test modules: {name} not found on PATH.')
    return path


def build(version, packages, entries, dev=False):
    node = _require_tool('node')
    esbuild = _require_tool('esbuild')
    directory = ROOT / version
    if not dev:
        npm = _require_tool('npm')
        directory.mkdir(parents=True, exist_ok=True)
        # Reusing node_modules can leave a newly created npm cache empty.
        if (directory / 'node_modules').exists():
            shutil.rmtree(directory / 'node_modules')
        subprocess.run([
            npm, 'install', '--cache', str(NPM_CACHE), '--prefix', '.',
            '--no-save', '--no-audit', '--no-fund', '--ignore-scripts',
            f'react@{version}', f'react-dom@{version}', *packages,
        ], cwd=directory, check=True)
    # esbuild cannot infer the named exports of React's CommonJS entry point.
    exports = subprocess.check_output([
        node, '-p', 'Object.keys(require("react")).join(",")',
    ], cwd=directory, text=True).strip()
    sources = {
        'react': f'import React from "react"; export default React; export const {{{exports}}} = React',
        'dom': 'export {createPortal, flushSync} from "react-dom"',
        'client': 'export {createRoot} from "react-dom/client"',
        **entries,
    }
    for name, source in sources.items():
        (directory / f'{name}.js').write_text(source)
    mode = 'development' if dev else 'production'
    subprocess.run([
        esbuild, *(f'{name}.js' for name in sources), '--bundle', '--splitting',
        '--format=esm', '--minify', f'--define:process.env.NODE_ENV="{mode}"',
        f'--outdir={mode}', f'--public-path=https://esm.sh/panel-tests/{version}/{mode}',
    ], cwd=directory, check=True)


if __name__ == '__main__':
    build('18.3.1', ['@mui/material@5.16.7', '@emotion/react@11.14.0', '@emotion/cache@11.14.0', '@emotion/styled@11.14.1'], {
        'cache': 'export {default} from "@emotion/cache"',
        'emotion': 'export {CacheProvider} from "@emotion/react"',
        'button': 'export {default} from "@mui/material/Button"',
    })
    build('18.3.1', [], {}, dev=True)
    build('19', ['@anywidget/react@0.2.2'], {'anywidget': 'export * from "@anywidget/react"'})
