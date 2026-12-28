"""Build language and keymap modules against the editor's CodeMirror imports."""

import json
import re
import shutil
import subprocess

from pathlib import Path

from panel.io.compile import check_cli_tool


def prepare_bundle(modules: Path, dist: Path) -> None:
    project = modules.parent
    models = Path(__file__).parent / 'models'
    for path in models.glob('*.js'):
        if path.name != 'editor.js':
            shutil.copyfile(path, project / path.name)
    for path in models.glob('*.json'):
        shutil.copyfile(path, project / path.name)
    controls = (models / 'controls.css').read_text(encoding='utf-8')
    (project / 'controls.js').write_text(f'export default {json.dumps(controls)}', encoding='utf-8')

    # Preserve Ace's precedence for ambiguous filenames without shipping Ace.
    script = """
    require('ace-builds/src-noconflict/ace')
    const {modes} = require('ace-builds/src-noconflict/ext-modelist')
    console.log(JSON.stringify(modes.map(m => [m.name, m.extRe.source])))
    """
    (project / 'filenames.json').write_bytes(subprocess.check_output(['node', '-e', script], cwd=project))

    plugins = {'vim': '@replit/codemirror-vim', 'emacs': '@replit/codemirror-emacs'}

    def plugin(match):
        package = match[1]
        name = package.removeprefix('@codemirror/').replace('legacy-modes/mode/', 'legacy-')
        plugins[name] = package
        return f"load('{name}')"

    # The catalog retains CodeMirror's filename, dialect and alias rules. Its
    # loader must resolve inline data URLs as well as neighboring JS files.
    catalog = (modules / '@codemirror/language-data/dist/index.js').read_text(encoding='utf-8')
    imports, body = catalog.split('\n', 1)
    body = re.sub(r"import\('([^']+)'\)", plugin, body)
    if 'lang-python' not in plugins or 'import(' in body:
        raise RuntimeError('Check dynamic imports in @codemirror/language-data')
    body = body.replace('export { languages };', 'return languages')
    (project / 'catalog.mjs').write_text(f'{imports}\nexport function createLanguages(load) {{\n{body}\n}}', encoding='utf-8')

    chunks = dist / 'codemirror' / 'chunks'
    chunks.mkdir(parents=True, exist_ok=True)
    for path in chunks.glob('*.js'):
        if path.stem not in plugins:
            path.unlink()
    # Use the same catalog for offline exports, including SQL dialects.
    manifest = """
    import {createLanguages} from './catalog.mjs'
    const languages = createLanguages(name => ({then: () => Promise.resolve(name)}))
    const files = {glsl: 'legacy-clike'}
    for (const language of languages) {
      const file = await language.load()
      for (const alias of language.alias) files[alias] ??= file
    }
    console.log(JSON.stringify(files))
    """
    (chunks.parent / 'languages.json').write_bytes(subprocess.check_output(
        ['node', '--input-type=module', '-e', manifest], cwd=project,
    ))
    for name, package in plugins.items():
        (project / f'{name}.js').write_text(f'export * from "{package}"', encoding='utf-8')
    shared = re.findall(r'import \* as \w+ from "([^"]+)"', (models / 'extensions.js').read_text(encoding='utf-8'))
    # A second copy of @codemirror/state would reject the plugins' extensions.
    esbuild = check_cli_tool('esbuild')
    if esbuild is None:
        raise RuntimeError('Building CodeMirror requires esbuild.')
    options = [
        '--bundle', '--minify', '--format=cjs',
        *(f'--external:{package}' for package in shared), f'--outdir={chunks}',
        '--banner:js=export default function(require){const module={exports:{}},exports=module.exports;',
        '--footer:js=return module.exports}',
    ]
    entries = [f'{name}.js' for name in plugins if name != 'emacs']
    subprocess.run([esbuild, *entries, *options], cwd=project, check=True)
    # codemirror-emacs marks its bindKey and addCommands calls as pure.
    subprocess.run([esbuild, 'emacs.js', '--ignore-annotations', *options], cwd=project, check=True)

    # Include transitive dependencies of both the main bundle and the plugins.
    packages = [*modules.glob('*/package.json'), *modules.glob('@*/*/package.json')]
    notices = []
    for path in sorted(packages):
        root = path.parent
        name = root.relative_to(modules).as_posix()
        license_file = next(p for p in root.iterdir() if p.stem.lower() in ('license', 'licence', 'copying'))
        version = json.loads(path.read_text(encoding='utf-8'))['version']
        notices.append(f'{name} {version}\n\n{license_file.read_text(encoding="utf-8")}')
    (dist / 'codemirror/LICENSES.txt').write_text('\n\n'.join(notices), encoding='utf-8')
