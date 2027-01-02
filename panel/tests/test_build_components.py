import subprocess
import sys

from unittest.mock import Mock

import pytest

from panel.layout import GridStack, Swipe

build_components = pytest.importorskip(
    'scripts.build_components', reason='scripts are not part of the installed package'
)


def test_find_bundles():
    assert build_components.find_bundles(['swipe']) == {Swipe._bundle: [Swipe]}
    bundles = build_components.find_bundles([])
    assert {component for group in bundles.values() for component in group} == set(build_components.ESM_COMPONENTS)


def test_unknown_bundle():
    result = subprocess.run(
        [sys.executable, build_components.__file__, 'unknown'], capture_output=True, text=True
    )
    assert result.returncode == 1
    assert 'Unknown component unknown' in result.stderr
    assert 'swipe' in result.stderr


def test_watch_rebuilds_without_node_modules(monkeypatch, tmp_path):
    watchfiles = pytest.importorskip('watchfiles')
    source = Swipe._esm_path(compiled='compiling')
    change = {(watchfiles.Change.modified, str(source))}
    monkeypatch.setattr(watchfiles, 'watch', lambda *args, **kwargs: [change])
    bundle = tmp_path / 'swipe.bundle.js'

    build_components.watch_bundles({bundle: [Swipe]}, tmp_path)

    assert bundle.is_file()


def test_watch_recovers_after_failed_rebuild(monkeypatch, tmp_path, capsys):
    watchfiles = pytest.importorskip('watchfiles')
    source = GridStack._esm_path(compiled='compiling')
    change = {(watchfiles.Change.modified, str(source))}
    monkeypatch.setattr(watchfiles, 'watch', lambda *args, **kwargs: [change, change])
    (tmp_path / 'gridstack' / 'node_modules').mkdir(parents=True)
    compile_bundle = Mock(side_effect=[RuntimeError('missing esbuild'), 0])
    monkeypatch.setattr(build_components, 'run_compile', compile_bundle)

    build_components.watch_bundles(build_components.find_bundles(['gridstack', 'swipe']), tmp_path)

    output = capsys.readouterr()
    assert 'missing esbuild' in output.err
    assert 'Failed to rebuild gridstack.bundle.js' in output.out
    assert 'Rebuilt gridstack.bundle.js' in output.out
    for call in compile_bundle.call_args_list:
        assert call.args == ({GridStack._bundle: [GridStack]},)
        assert call.kwargs['skip_npm']


def test_interrupt_initial_watch_build(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['build_components.py', 'swipe', '--watch'])
    monkeypatch.setattr(build_components, 'run_compile', Mock(side_effect=KeyboardInterrupt))

    try:
        assert build_components.main() == 0
    except KeyboardInterrupt:
        pytest.fail('Ctrl+C escaped the initial watch build')
