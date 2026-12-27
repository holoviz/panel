"""Tests of the Tqdm indicator"""
import time

import numpy as np
import pandas as pd
import param
import pytest

from tqdm.contrib.concurrent import process_map

import panel as pn

from panel.config import config
from panel.custom import PyComponent
from panel.tests.util import async_wait_until
from panel.theme import (
    Bootstrap, Design, Material, Native,
)
from panel.widgets import Progress, Tqdm


def test_tqdm():
    tqdm = Tqdm(layout="row", sizing_mode="stretch_width")

    for _ in tqdm(range(3)):
        pass

    assert tqdm.value == 3
    assert tqdm.max == 3
    assert tqdm.text.startswith('100% 3/3')

    assert isinstance(tqdm.progress, pn.widgets.indicators.Progress)
    assert isinstance(tqdm.text_pane, pn.pane.Str)
    assert isinstance(tqdm.layout, pn.Row)


def test_tqdm_layout_follows_configured_design():
    with config.set(design=Material):
        tqdm = Tqdm()
        assert isinstance(tqdm.layout._design, Material)
        assert isinstance(tqdm.text_pane._design, Material)


def test_tqdm_forwards_explicit_design_to_layout():
    tqdm = Tqdm(design=Bootstrap)
    assert isinstance(tqdm.layout._design, Bootstrap)

    with config.set(design=Material):
        tqdm = Tqdm(design=None)
        assert isinstance(tqdm.layout._design, Native)


def test_tqdm_progress_resolves_from_design():
    class AlternateProgress(Progress):
        pass

    design = type('AlternateDesign', (Design,), {'component_mapping': {Progress: AlternateProgress}})
    with config.set(design=design):
        tqdm = Tqdm()
    assert type(tqdm.progress) is AlternateProgress

    for _ in tqdm(range(2)):
        pass
    assert tqdm.progress.value == tqdm.max == 2


class RecordingProgress(PyComponent):

    active = param.Boolean(default=True)

    max = param.Number(default=100)

    value = param.Number(default=-1)

    def __init__(self, **params):
        self.init_kwargs = dict(params)
        super().__init__(**params)

    def __panel__(self):
        return pn.pane.Str(self.param.value)


RecordingDesign = type('RecordingDesign', (Design,), {'component_mapping': {Progress: RecordingProgress}})


@pytest.mark.parametrize('params', [{}, {'value': 5, 'max': 20}])
def test_tqdm_constructs_design_progress_with_value_and_max(params):
    with config.set(design=RecordingDesign):
        tqdm = Tqdm(**params)

    progress = tqdm.progress
    assert type(progress) is RecordingProgress
    assert progress.init_kwargs['value'] == tqdm.value
    assert progress.init_kwargs['max'] == tqdm.max
    assert progress.init_kwargs['active'] is False

    for _ in tqdm(range(4)):
        pass
    assert (progress.value, progress.max) == (4, 4)

    tqdm.reset()
    assert progress.value == 0


@pytest.mark.parametrize('layout', ['row', 'column'])
def test_tqdm_layout_order_with_design_progress(layout):
    with config.set(design=RecordingDesign):
        tqdm = Tqdm(layout=layout)
    expected = [tqdm.progress, tqdm.text_pane]
    assert list(tqdm.layout) == (expected if layout == 'row' else expected[::-1])


@pytest.mark.parametrize('name', ['value', 'max'])
def test_tqdm_evaluates_bound_reference_once(name):
    slider = pn.widgets.IntSlider(value=7, end=50)
    calls = []

    def compute(v):
        calls.append(v)
        return v * 2

    with config.set(design=RecordingDesign):
        tqdm = Tqdm(**{name: pn.bind(compute, slider)})

    assert calls == [7]
    assert tqdm.progress.init_kwargs[name] == 14
    slider.value = 9
    assert calls == [7, 9]
    assert getattr(tqdm.progress, name) == 18


def test_tqdm_skipped_reference_keeps_default():
    slider = pn.widgets.IntSlider(value=7)

    def compute(v):
        if v == 7:
            raise param.Skip
        return v

    with config.set(design=RecordingDesign):
        tqdm = Tqdm(value=pn.bind(compute, slider))

    assert tqdm.progress.init_kwargs['value'] == 0
    slider.value = 3
    assert tqdm.progress.value == 3


async def test_tqdm_async_reference_value():
    async def compute():
        return 10

    with config.set(design=RecordingDesign):
        tqdm = Tqdm(value=compute, max=compute)

    await async_wait_until(lambda: tqdm.value == 10 and tqdm.max == 10)
    assert (tqdm.progress.value, tqdm.progress.max) == (10, 10)


def test_process_map():
    pytest.skip('Skip due to issues pickling callers on Parameterized objects.')

    tqdm_obj = Tqdm()
    # make sure the bar starts at zero
    assert tqdm_obj.value == 0

    NUM_ITEMS = 10
    # run process map to sleep .3 seconds for each of ten items
    _ = process_map(time.sleep, [0.3] * NUM_ITEMS, max_workers=2, tqdm_class=tqdm_obj)
    # make sure the bar finishes where it should
    assert tqdm_obj.value == NUM_ITEMS


def test_tqdm_leave_false():
    tqdm = Tqdm(layout="row", sizing_mode="stretch_width")

    for _ in tqdm(range(3), leave=False):
        pass

    assert tqdm.value == 0
    assert tqdm.max == 3
    assert tqdm.text == ''


def test_tqdm_color():
    tqdm = Tqdm()

    for _ in tqdm(range(3), colour='red'):
        pass

    assert tqdm.text_pane.styles == {'color': 'red'}


def get_tqdm_app():
    tqdm = Tqdm(layout="row", sizing_mode="stretch_width")

    def run(*events):
        for _ in tqdm(range(10)):
            time.sleep(0.2)

    button = pn.widgets.Button(label="Run Loop", color="primary")
    button.on_click(run)

    # Register Pandas. This gives DataFrame.progress_apply method
    tqdm.tqdm.pandas(desc="my bar!")

    df = pd.DataFrame(np.random.randint(0, 100, (100000, 6)))

    def run_df(*events):
        df.progress_apply(lambda x: x ** 2)

    pandas_button = pn.widgets.Button(label="Pandas Apply", color="success")
    pandas_button.on_click(run_df)

    component = pn.Column(button, pandas_button, tqdm, sizing_mode="stretch_width")
    template = pn.template.FastListTemplate(
        title="Panel - Tqdm Indicator",
        main=[component],
        sidebar=[
            pn.Param(tqdm, sizing_mode="stretch_width"),
        ],
    )
    return template

def get_tqdm_app_simple():
    import time

    tqdm = Tqdm(layout="row", sizing_mode="stretch_width")

    def run(*events):
        for _ in tqdm(range(10)):
            time.sleep(0.2)

    button = pn.widgets.Button(label="Run Loop", color="primary")
    button.on_click(run)
    return pn.Column(
        tqdm, button
    )

if pn.state.served:
    # get_tqdm_app_simple().servable()
    get_tqdm_app().servable()
