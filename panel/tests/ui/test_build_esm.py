import subprocess

import pytest

from panel.io.compile import check_cli_tool
from panel.tests.ui import build_esm

pytestmark = pytest.mark.ui


@pytest.mark.parametrize('tool', ['npm', 'node', 'esbuild'])
def test_build_checks_tools_before_install(monkeypatch, tmp_path, tool):
    monkeypatch.setattr(build_esm, 'ROOT', tmp_path)
    monkeypatch.setattr(build_esm, 'check_cli_tool', lambda name: None if name == tool else name)
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: pytest.fail('Started install'))
    with pytest.raises(RuntimeError, match=tool):
        build_esm.build('19', [], {})


def test_missing_esm_bundle_fails_at_setup(esm_files, request, monkeypatch, tmp_path):
    monkeypatch.setitem(esm_files, 'react@19', tmp_path / 'react.js')
    with pytest.raises(FileNotFoundError, match='react.js.*panel.tests.ui.build_esm'):
        request.getfixturevalue('esm_modules')


def test_unmapped_module_reports_url(page, esm_modules):
    url = 'https://esm.sh/not-a-test-module'
    response = page.goto(url)
    assert response.status == 404
    assert url in response.text()


def test_install_react_without_user_cache(request, monkeypatch, tmp_path):
    monkeypatch.setenv('npm_config_cache', str(tmp_path / 'empty'))
    request.getfixturevalue('esm_modules')
    subprocess.run([
        check_cli_tool('npm'), 'install', '--offline', '--no-audit', '--no-fund',
        '--ignore-scripts', 'react@18.3.1', 'react-dom@18.3.1',
    ], cwd=tmp_path, check=True)
    assert (tmp_path / 'node_modules/react-dom/package.json').is_file()
