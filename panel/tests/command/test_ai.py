import importlib
import subprocess
import sys

import pytest

import panel

from panel.command import ai


def test_ai_command():
    p = subprocess.run(
        [sys.executable, "-m", "panel", "ai"], capture_output=True, text=True, check=True
    )
    assert f"{ai._DOCS_BASE}/llms.txt" in p.stdout
    assert f"{ai._DOCS_BASE}/markdown/how_to/use_llms.md" in p.stdout
    assert "https://skills.holoviz.org/" in p.stdout


@pytest.mark.parametrize('version', ['1.13.0a1+g1234', '1.13.0.dev3+gabc', '1.13.0rc1'])
def test_ai_docs_version_falls_back_to_latest_for_prereleases(version, monkeypatch):
    monkeypatch.setattr(panel, '__version__', version)
    try:
        importlib.reload(ai)
        assert ai._DOCS_BASE.endswith('/latest')
    finally:
        monkeypatch.undo()
        importlib.reload(ai)
