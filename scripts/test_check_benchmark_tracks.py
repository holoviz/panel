import math

import pytest

from asv.results import Results
from asv.runner import BenchmarkResult
from check_benchmark_tracks import changed_tracks, tracks


def test_tracks_keep_parameters_and_exclude_timings():
    result = Results.unnamed()
    for key in ('example.track_models', 'example.time_create'):
        result.add_result(
            {'name': key, 'params': [['button', 'slider']], 'version': '1'},
            BenchmarkResult([1, 2], [None, None], [None, None], 0, '', None),
        )
    assert tracks(result) == {'example.track_models(button)': 1, 'example.track_models(slider)': 2}


@pytest.mark.parametrize('before, after', [(1000, 1001), (1001, 1000), (0, 1), (1, 0), (1, math.nan)])
def test_any_track_change_is_reported(before, after):
    name = "components.Serialization.track_models('slider')"
    assert list(changed_tracks({name: before}, {name: after})) == [f'{name}: {before} -> {after}']


def test_unchanged_and_unsupported_cases():
    values = {'track_count(1)': 0, 'track_count(2)': 42, 'track_count(3)': math.nan}
    assert not list(changed_tracks(values, values))
