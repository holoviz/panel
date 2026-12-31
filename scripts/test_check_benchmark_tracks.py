import math
import subprocess
import sys

from pathlib import Path

import pytest

from asv.machine import Machine
from asv.results import Results
from asv.runner import BenchmarkResult
from check_benchmark_tracks import changed_tracks, tracks

BASE = 'a' * 40
HEAD = 'b' * 40


def save_result(tmp_path, sha, value=1, *, machine='runner', env='virtualenv', key='example.track_models'):
    directory = tmp_path / '.asv' / 'results'
    host = Machine()
    host.machine = machine
    host.save(directory)
    result = Results({'machine': machine}, {}, sha, 0, '3.14', env, {})
    result.add_result(
        {'name': key, 'params': [], 'version': '1'},
        BenchmarkResult([value], [None], [None], 0, '', None),
    )
    result.save(directory)


def run_check(tmp_path, *args):
    script = Path(__file__).with_name('check_benchmark_tracks.py')
    return subprocess.run([sys.executable, script, *args], cwd=tmp_path, capture_output=True, text=True)


def test_tracks_keep_parameters_and_exclude_timings():
    result = Results.unnamed()
    for key in ('example.track_models', 'example.time_create', 'example.track_suite.time_create'):
        result.add_result(
            {'name': key, 'params': [['button', 'slider']], 'version': '1'},
            BenchmarkResult([1, 2], [None, None], [None, None], 0, '', None),
        )
    assert tracks(result) == {'example.track_models(button)': 1, 'example.track_models(slider)': 2}


@pytest.mark.parametrize('before, after', [(1000, 1001), (1001, 1000), (0, 1), (1, 0), (1, math.nan), (None, None)])
def test_any_track_change_is_reported(before, after):
    name = "components.Serialization.track_models('slider')"
    assert list(changed_tracks({name: before}, {name: after})) == [f'{name}: {before} -> {after}']


@pytest.mark.parametrize('before, after, change', [
    ({}, {'count': 1}, 'count: None -> 1'),
    ({'count': 1}, {}, 'count: 1 -> None'),
])
def test_added_or_removed_track(before, after, change):
    assert list(changed_tracks(before, after)) == [change]


def test_unchanged_and_unsupported_cases():
    values = {'track_count(1)': 0, 'track_count(2)': 42, 'track_count(3)': math.nan}
    assert not list(changed_tracks(values, values))


def test_check_unparameterized_tracks_ignores_timing_only_environment(tmp_path):
    for sha, value in [(BASE, 1), (HEAD, 2)]:
        save_result(tmp_path, sha, value)
        save_result(tmp_path, sha, env='existing', key='example.time_create')
    check = run_check(tmp_path, BASE, HEAD)
    assert check.returncode == 1
    assert 'example.track_models: 1 -> 2' in check.stdout


@pytest.mark.parametrize('field, value', [('machine', 'desktop'), ('env', 'existing')])
def test_check_requires_one_matching_pair(tmp_path, field, value):
    other = {field: value}
    save_result(tmp_path, BASE, 2)
    save_result(tmp_path, HEAD, **other)
    check = run_check(tmp_path, BASE, HEAD)
    assert check.returncode != 0
    assert 'No matching' in check.stderr

    save_result(tmp_path, HEAD)
    save_result(tmp_path, BASE, **other)
    check = run_check(tmp_path, BASE, HEAD)
    assert check.returncode != 0
    assert 'Multiple matching' in check.stderr

    check = run_check(tmp_path, BASE, HEAD, f'--{field}', value)
    assert check.returncode == 0, check.stderr


@pytest.mark.parametrize('timings_only', [False, True], ids=['missing-commit', 'no-tracks'])
def test_check_requires_tracks_for_both_commits(tmp_path, timings_only):
    save_result(tmp_path, BASE)
    if timings_only:
        save_result(tmp_path, HEAD, key='example.time_create')
    check = run_check(tmp_path, BASE, HEAD)
    assert check.returncode != 0
    assert f'No track benchmarks found for {HEAD}' in check.stderr


@pytest.mark.parametrize('args', [(BASE,), (BASE, HEAD, HEAD)])
def test_check_requires_two_commits(tmp_path, args):
    check = run_check(tmp_path, *args)
    assert check.returncode != 0
    assert 'usage:' in check.stderr
