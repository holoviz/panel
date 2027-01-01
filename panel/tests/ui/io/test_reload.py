import os
import pathlib
import subprocess
import sys

import pytest

try:
    from playwright.sync_api import expect

    pytestmark = [pytest.mark.ui, pytest.mark.flaky(reruns=3, reason="Writing files can sometimes be unpredictable")]
except ImportError:
    pytestmark = [pytest.mark.skip("playwright not available")]

from panel.io.state import state
from panel.tests.util import serve_component, unix_only, wait_until

CURPATH = pathlib.Path(__file__).parent

@pytest.mark.parametrize('app', [
    str(CURPATH / 'app.py'),
    str(CURPATH / 'app.md'),
    str(CURPATH / 'app.ipynb'),
], ids=['py', 'md', 'ipynb'])
def test_reload_app_on_touch(page, autoreload, app):
    path = pathlib.Path(app)

    autoreload(path)

    state.cache['num'] = 0
    serve_component(page, path)

    expect(page.locator('.counter')).to_have_text('0')

    state.cache['num'] = 1
    path.touch()

    expect(page.locator('.counter')).to_have_text('1')

def test_reload_app_with_error(page, autoreload, py_file):
    py_file.write("import panel as pn; pn.panel('foo').servable();")
    py_file.close()

    path = pathlib.Path(py_file.name)

    autoreload(path)
    serve_component(page, path)

    expect(page.locator('.markdown')).to_have_text('foo')

    with open(py_file.name, 'w') as f:
        f.write("foo+bar")
        os.fsync(f)

    expect(page.locator('.alert')).to_have_count(1)

def test_reload_app_with_syntax_error(page, autoreload, py_file):
    py_file.write("import panel as pn; pn.panel('foo').servable();")
    py_file.close()

    path = pathlib.Path(py_file.name)

    autoreload(path)
    serve_component(page, path)

    expect(page.locator('.markdown')).to_have_text('foo')

    with open(py_file.name, 'w') as f:
        f.write("foo?bar")
        os.fsync(f)

    expect(page.locator('.alert')).to_have_count(1)

def test_load_app_with_no_content(page, autoreload, py_file):
    py_file.write("import panel as pn; pn.panel('foo')")
    py_file.close()

    path = pathlib.Path(py_file.name)

    serve_component(page, path)

    expect(page.locator('.alert')).to_have_count(1)

@unix_only
def test_serve_autoreload_reuses_open_tab(page, port, tmp_path):
    opened = tmp_path / 'opened.log'
    browser = tmp_path / 'browser.sh'
    browser.write_text(f'#!/bin/sh\necho "$1" >> "{opened}"\n')
    browser.chmod(0o755)
    script = tmp_path / 'script.py'
    source = (
        "import panel as pn\n"
        "def app(): return pn.pane.Markdown('foo')\n"
        f"pn.serve(app, port={port}, autoreload=True, show=True)\n"
    )
    script.write_text(source)
    env = dict(os.environ, BROWSER=f'{browser} %s')
    proc = subprocess.Popen([sys.executable, str(script)], env=env)
    try:
        wait_until(opened.exists, timeout=30000)
        page.goto(f'http://localhost:{port}/')
        expect(page.locator('.markdown')).to_have_text('foo')

        # Tornado polls twice a second and has to see the original file first
        page.wait_for_timeout(1500)
        script.write_text(source.replace('foo', 'changed'))

        expect(page.locator('.markdown')).to_have_text('changed', timeout=30000)
        assert len(opened.read_text().splitlines()) == 1
    finally:
        proc.terminate()
        proc.wait(10)

def test_reload_app_on_local_module_change(page, autoreload, py_files):
    py_file, module = py_files
    import_name = pathlib.Path(module.name).stem

    # Write and close (on windows the file handle cannot be reopened for reading otherwise)
    module.write("var = 'foo';")
    module.close()
    py_file.write(f"import panel as pn; from {import_name} import var; print(var); pn.panel(var).servable();")
    py_file.close()

    path = pathlib.Path(py_file.name)

    autoreload(path)
    serve_component(page, path, warm=True)

    expect(page.locator('.markdown')).to_have_text('foo')

    # The cached bytecode is validated on mtime (in whole seconds) and size,
    # so a same-size rewrite within a second of the import would be ignored.
    with open(module.name, 'w') as f:
        f.write("var = 'changed';")

    expect(page.locator('.markdown')).to_have_text('changed')
