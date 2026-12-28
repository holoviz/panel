import pathlib

import pytest

from panel.custom import ReactiveESM, _BundledJSComponent, _shared_importmap
from panel.io import compile as compile_module
from panel.io.compile import (
    compile_components, esbuild, find_module_bundles, generate_project,
    packages_from_code, packages_from_importmap, replace_imports,
)


class ESM1(ReactiveESM):
    pass


def test_find_module_bundles_as_dotted_module():
    assert find_module_bundles('panel.tests.io.test_compile') == {pathlib.Path(__file__).parent / 'ESM1.bundle.js': [ESM1]}

def test_find_module_bundles_as_path():
    path = pathlib.Path(__file__).parent / 'ESM1.bundle.js'
    bundles = find_module_bundles(__file__)
    assert path in bundles
    assert len(bundles[path]) == 1
    assert bundles[path][0].name == 'ESM1'

def test_packages_from_code_esm_sh():
    code, pkgs = packages_from_code('import * from "https://esm.sh/confetti-canvas@1.0.0"')
    assert code == 'import * from "confetti-canvas"'
    assert pkgs == {'confetti-canvas': '^1.0.0'}

def test_packages_from_code_unpkg():
    code, pkgs = packages_from_code('import * from "https://unpkg.com/esm@3.2.25/esm/loader.js"')
    assert code == 'import * from "esm"'
    assert pkgs == {'esm': '^3.2.25'}

def test_packages_from_code_jsdelivr():
    code, pkgs = packages_from_code('import * as vg from "https://cdn.jsdelivr.net/npm/@uwdata/vgplot@0.8.0/+esm"')
    assert code == 'import * as vg from "@uwdata/vgplot"'
    assert pkgs == {'@uwdata/vgplot': '^0.8.0'}

@pytest.mark.parametrize('dev', ['rc', 'a', 'b'])
def test_packages_from_code_dev(dev):
    code, pkgs = packages_from_code(f'import * from "https://esm.sh/confetti-canvas@1.0.0-{dev}.1"')
    assert code == 'import * from "confetti-canvas"'
    assert pkgs == {'confetti-canvas': f'^1.0.0-{dev}.1'}

@pytest.mark.parametrize('import_code', [
    'import * from "https://esm.sh/chart.js@1.0.0/auto"',
    'import * from "https://esm.sh/chart.js@1.0.0/auto?deps=react"',
    'import * from "https://esm.sh/chart.js@1.0.0&external=react/auto"',
])
def test_packages_from_code_path(import_code):
    code, pkgs = packages_from_code(import_code)
    assert code == 'import * from "chart.js/auto"'
    assert pkgs == {'chart.js': '^1.0.0'}

def test_replace_imports_single_quote():
    assert replace_imports("import {foo} from 'bar'", {'bar': 'pkg-bar'}) == "import {foo} from 'pkg-bar'"

def test_replace_imports_double_quote():
    assert replace_imports('import {foo} from "bar"', {'bar': 'pkg-bar'}) == 'import {foo} from "pkg-bar"'

def test_replace_imports_trailing_slash():
    assert replace_imports('import {foo} from "bar/baz"', {'bar': 'pkg-bar'}) == 'import {foo} from "pkg-bar/baz"'

def test_replace_imports_only_from():
    assert replace_imports('import {bar} from "bar"', {'bar': 'pkg-bar'}) == 'import {bar} from "pkg-bar"'

def test_packages_from_importmap_esm_sh():
    code, packages = packages_from_importmap(
        'import * from "confetti"',
        {'confetti': 'https://esm.sh/confetti-canvas@1.0.0'}
    )
    assert code == 'import * from "confetti-canvas"'
    assert packages == {'confetti-canvas': '^1.0.0'}

def test_packages_from_importmap_unpkg():
    code, pkgs = packages_from_importmap(
        'import * from "esm"',
        {'esm': 'https://unpkg.com/esm@3.2.25/esm/loader.js'}
    )
    assert code == 'import * from "esm"'
    assert pkgs == {'esm': '^3.2.25'}

def test_packages_from_importmap_jsdelivr():
    code, pkgs = packages_from_importmap(
        'import * as vg from "@uwdata/vgplot"',
        {"@uwdata/vgplot": "https://cdn.jsdelivr.net/npm/@uwdata/vgplot@0.8.0/+esm"}
    )
    assert code == 'import * as vg from "@uwdata/vgplot"'
    assert pkgs == {'@uwdata/vgplot': '^0.8.0'}

@pytest.mark.parametrize('dev', ['rc', 'a', 'b'])
def test_packages_from_importmap_dev(dev):
    code, pkgs = packages_from_importmap(
        'import * from "confetti"',
        {'confetti': f'https://esm.sh/confetti-canvas@1.0.0-{dev}.1'}
    )
    assert code == 'import * from "confetti-canvas"'
    assert pkgs == {'confetti-canvas': f'^1.0.0-{dev}.1'}

@pytest.mark.parametrize('url', [
    "https://esm.sh/chart.js@1.0.0/",
    "https://esm.sh/chart.js@1.0.0/?deps=react",
    "https://esm.sh/chart.js@1.0.0&external=react/",
])
def test_packages_from_importmap_path(url):
    code, pkgs = packages_from_importmap('import * from "chart-js/auto"', {'chart-js/': url})
    assert code == 'import * from "chart.js/auto"'
    assert pkgs == {'chart.js': '^1.0.0'}

def test_generate_project_writes_non_ascii_code_as_utf8(tmp_path):
    class NonAsciiESM(ReactiveESM):
        _esm = 'export function render() { return "안녕하세요 ✅" }'
        _esm_shared = {'greeting': 'export const greeting = "café ✅"'}

    generate_project([NonAsciiESM], tmp_path)

    assert '안녕하세요 ✅' in (tmp_path / 'NonAsciiESM.js').read_text(encoding='utf-8')
    assert 'café ✅' in (tmp_path / 'greeting.js').read_text(encoding='utf-8')


def test_packages_from_importmap_skips_externals():
    code, pkgs = packages_from_importmap(
        'import * as React from "react"\nimport confetti from "confetti"',
        {
            'react': 'https://cdn.example.org/shims/react-shim.js',
            'confetti': 'https://esm.sh/canvas-confetti@1.6.0',
        },
        externals=['react']
    )
    assert code == 'import * as React from "react"\nimport confetti from "canvas-confetti"'
    assert pkgs == {'canvas-confetti': '^1.6.0'}


@pytest.fixture
def external_esm():
    # Defined in a fixture, the module level components are compiled
    # by the find_module_bundles tests.
    class ExternalESM(ReactiveESM):
        _esm = """
        import * as React from "react"
        import {jsx} from "react/jsx-runtime"
        export function render() { return jsx("span", {children: React.version}) }
        """
        _esm_externals = ['react', 'icons/']
        _importmap = {'imports': {
            'react': 'https://cdn.example.org/shims/react-shim.js',
            'react/': 'https://cdn.example.org/react/',
            'react/jsx-runtime': 'https://esm.sh/react/jsx-runtime?deps=foo&external=react',
            'icons/': 'https://cdn.example.org/icons/',
            'icons/edit': 'https://cdn.example.org/edit.js',
        }}
    return ExternalESM


def test_generate_project_leaves_externals_to_the_import_map(tmp_path, external_esm):
    generate_project([external_esm], tmp_path)

    assert 'from "react"' in (tmp_path / 'ExternalESM.js').read_text(encoding='utf-8')
    assert '"dependencies": {}' in (tmp_path / 'package.json').read_text(encoding='utf-8')


def test_prepare_shared_bundle_once(tmp_path):
    calls = []

    class Chart(_BundledJSComponent):
        _esm = 'export function render() {}'
        _bundle_files = {'plugin.js': ('text/javascript', 'use_plugin')}

        @staticmethod
        def _prepare_bundle(modules, dist):
            calls.append((modules, dist))
            (dist / 'plugin.js').write_text('export default {}')

    class OtherChart(Chart):
        pass

    modules = tmp_path / 'node_modules'
    modules.mkdir()
    bundle = tmp_path / 'chart.bundle.js'
    compile_components([Chart, OtherChart], build_dir=tmp_path, outfile=bundle, skip_npm=True, verbose=False)
    assert calls == [(modules, tmp_path)]
    assert (tmp_path / 'plugin.js').read_text() == 'export default {}'
    assert 'Chart' in bundle.read_text()


@pytest.mark.parametrize('outfile', [True, False])
def test_minified_shared_bundle_importmap(tmp_path, external_esm, outfile):
    class First(ReactiveESM):
        _esm = 'export function render() {}'

    bundle = tmp_path / 'shared.bundle.js'
    (tmp_path / 'node_modules').mkdir()
    result = compile_components(
        [First, external_esm], build_dir=tmp_path, outfile=bundle if outfile else None,
        skip_npm=True, minify=True, verbose=False,
    )
    if not outfile:
        bundle.write_text(result, encoding='utf-8')
    assert _shared_importmap(bundle, bundle.stat().st_mtime_ns) == external_esm._importmap
    assert 'react/jsx-runtime' in bundle.read_text(encoding='utf-8').split('\n', 1)[1]


def test_compile_components_esbuild_warning(tmp_path, capsys):
    class DuplicateKey(ReactiveESM):
        _esm = 'const data = {a: 1, a: 2}\nexport function render() { return data }'

    (tmp_path / 'node_modules').mkdir()

    assert compile_components([DuplicateKey], build_dir=tmp_path, skip_npm=True, verbose=False) is None
    assert 'Duplicate key' in capsys.readouterr().out


@pytest.mark.parametrize('extra', [
    {'lazy.js': 'text/javascript'}, {'theme.css': 'text/css'}, {'LICENSE': 'text/plain'},
])
def test_esbuild_preserves_code_loaders(tmp_path, monkeypatch, extra):
    class Local(_BundledJSComponent):
        _bundle_files = {'chart.wasm': 'application/wasm', **extra}

    monkeypatch.chdir(tmp_path)
    (tmp_path / 'index.js').write_text(
        'import url from "./chart.wasm"; import "./theme.css"; export function render() { return url }'
    )
    (tmp_path / 'theme.css').write_text('body { color: red }')
    (tmp_path / 'chart.wasm').write_bytes(b'wasm')
    bundle = tmp_path / 'dist' / 'chart.js'
    esbuild([Local], None, False, False, bundle)

    assert 'function render' in bundle.read_text()
    assert 'color: red' in bundle.with_suffix('.css').read_text()
    assert (bundle.parent / 'chart.wasm').read_bytes() == b'wasm'


def test_esbuild_isolates_library_globals(tmp_path, monkeypatch):
    class Local(_BundledJSComponent):
        _bundle_globals = ('library',)

    monkeypatch.chdir(tmp_path)
    (tmp_path / 'index.js').write_text('globalThis.library = 1; globalThis.other = globalThis.library')
    bundle = tmp_path / 'bundle.js'
    esbuild([Local], None, True, False, bundle)
    source = bundle.read_text()
    assert 'globalThis.library' not in source
    assert 'globalThis.other' in source


def test_esbuild_marks_externals(monkeypatch, external_esm):
    commands = []

    class Result:
        stdout = ''
        stderr = ''

    monkeypatch.setattr(compile_module, 'check_cli_tool', lambda tool: tool)
    monkeypatch.setattr(compile_module.subprocess, 'run', lambda cmd, **kwargs: commands.append(cmd) or Result())

    esbuild([external_esm], None, False, False, None)

    assert '--external:react' in commands[0]
    assert '--external:icons/*' in commands[0]
