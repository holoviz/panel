import pathlib
import subprocess
import sys

import pytest

from panel.custom import JSComponent

CWD = pathlib.Path(__file__).parent


class JSTestComponent(JSComponent):

    _esm = "export function render() { console.log('foo') }"


class JSTestComponentWithShared(JSComponent):

    _esm = "import {log} from './utils'\n\nexport function render() { log('foo') }"
    _esm_shared = {
        'utils': "export function log(msg) { console.log(msg) }"
    }

def test_compile_component(py_file):
    cmd = [sys.executable, "-m", "panel", "compile", "panel.tests.command.test_compile:JSTestComponent", "--unminified"]
    p = subprocess.Popen(cmd, shell=False, cwd=CWD)
    returncode = p.wait()

    bundle = CWD / "JSTestComponent.bundle.js"
    try:
        assert returncode == 0
        assert bundle.is_file()
        assert 'function render() {\n  console.log("foo");\n}' in bundle.read_text()
    finally:
        bundle.unlink()
        p.kill()


@pytest.mark.parametrize('source', [
    'from panel.custom import JSComponent\nclass Invalid(JSComponent):\n    _esm = "export function render( {"',
    'x = 1',
], ids=['syntax_error', 'no_component'])
def test_compile_failure_exit_code(tmp_path, source):
    (tmp_path / 'module.py').write_text(source)

    p = subprocess.run([sys.executable, "-m", "panel", "compile", "module.py"], cwd=tmp_path)

    assert p.returncode == 1
    assert not list(tmp_path.glob('*.bundle.js'))


def test_compile_component_with_shared_file(py_file):
    cmd = [sys.executable, "-m", "panel", "compile", "panel.tests.command.test_compile:JSTestComponentWithShared", "--unminified"]
    p = subprocess.Popen(cmd, shell=False, cwd=CWD)
    p.wait()

    bundle = CWD / "JSTestComponentWithShared.bundle.js"
    try:
        assert bundle.is_file()
        assert 'function log(msg) {\n  console.log(msg);\n}' in bundle.read_text()
        assert 'function render() {\n  log("foo");\n}' in bundle.read_text()
    finally:
        bundle.unlink(missing_ok=True)
        p.kill()
