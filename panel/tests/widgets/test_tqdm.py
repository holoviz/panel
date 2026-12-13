"""Tests of the Tqdm indicator"""
import time

import numpy as np
import pandas as pd
import pytest

from tqdm.contrib.concurrent import process_map

import panel as pn

from panel.config import config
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
