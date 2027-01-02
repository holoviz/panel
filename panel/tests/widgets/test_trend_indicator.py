import random

import numpy as np
import pandas as pd
import pytest

from panel import (
    Column, Param, Row, WidgetBox, state,
)
from panel.pane import HTML
from panel.widgets import IntSlider, Trend


def test_constructor():
    Trend(label="Test")


def manualtest_constructor():
    return Trend(label="Test")


def test_trend_initial_selection(document, comm):
    trend = Trend(data={'x': [0, 1], 'y': [1, 2]}, selection=[1])
    model = trend.get_root(document, comm)

    assert model.source.selected.indices == [1]
    trend.selection = [0]
    assert model.source.selected.indices == [0]


def test_trend_auto_value(document, comm):
    data = {"x": [1, 2, 3, 4, 5], "y": [3800, 3700, 3800, 3900, 4000]}

    trend = Trend(data=data)

    model = trend.get_root(document, comm)

    assert model.value == 4000
    assert model.value_change == ((4000/3900) - 1)


def test_trend_date_range_x_axis(document, comm):
    data = pd.DataFrame({
        "Date": pd.date_range(start="2020-01-01", periods=5, freq="ME"),
        "Sales": [100, 120, 150, 130, 110],
    })

    trend = Trend(data=data, plot_x="Date", plot_y="Sales")
    model = trend.get_root(document, comm)

    x_data = model.source.data["Date"]
    assert len(x_data) == 5
    assert x_data.dtype == np.float64
    assert x_data[0] == 0.0
    assert model.value == 110


@pytest.mark.parametrize('tz', ['UTC', 'US/Eastern'])
def test_trend_timezone_aware_datetime(document, comm, tz):
    data = pd.DataFrame({
        "Date": pd.date_range(start="2020-01-01", periods=5, freq="D", tz=tz),
        "Sales": [100, 120, 150, 130, 110],
    })

    trend = Trend(data=data, plot_x="Date", plot_y="Sales")
    model = trend.get_root(document, comm)

    x_data = model.source.data["Date"]
    np.testing.assert_array_equal(x_data, [0.0, 1.0, 2.0, 3.0, 4.0])
    assert model.value == 110


def test_trend_datetime_with_non_default_index(document, comm):
    data = pd.DataFrame(
        {
            "Date": pd.to_datetime(["2020-01-01", "2020-01-03"]),
            "Sales": [100, 120],
        },
        index=[10, 20],
    )

    trend = Trend(data=data, plot_x="Date", plot_y="Sales")
    model = trend.get_root(document, comm)

    np.testing.assert_array_equal(model.source.data["Date"], [0.0, 1.0])
    assert model.value == 120


def test_trend_datetime_duplicate_and_empty(document, comm):
    duplicate = pd.DataFrame({
        "Date": pd.to_datetime(["2020-01-01"] * 3),
        "Sales": [100, 120, 150],
    })
    trend = Trend(data=duplicate, plot_x="Date", plot_y="Sales")
    model = trend.get_root(document, comm)
    np.testing.assert_array_equal(model.source.data["Date"], [0.0, 0.0, 0.0])

    empty = pd.DataFrame({
        "Date": pd.Series([], dtype="datetime64[ns]"),
        "Sales": pd.Series([], dtype=float),
    })
    trend = Trend(data=empty, plot_x="Date", plot_y="Sales")
    model = trend.get_root(document, comm)
    assert len(model.source.data["Date"]) == 0


@pytest.mark.parametrize("tz", [None, "UTC"])
def test_trend_switch_plot_x_to_datetime(document, comm, tz):
    data = pd.DataFrame({
        "x": [0, 1, 2],
        "Date": pd.date_range("2020-01-01", periods=3, freq="D", tz=tz),
        "y": [100, 120, 150],
    })
    trend = Trend(data=data)
    model = trend.get_root(document, comm)

    trend.plot_x = "Date"

    assert model.plot_x == "Date"
    np.testing.assert_array_equal(model.source.data["Date"], [0.0, 1.0, 2.0])


def test_trend_auto_value_stream(document, comm):
    data = {"x": [1, 2, 3, 4, 5], "y": [3800, 3700, 3800, 3900, 4000]}

    trend = Trend(data=data)

    model = trend.get_root(document, comm)

    trend.stream({'x': [6], 'y': [4100]}, rollover=5)

    assert model.value == 4100
    assert model.value_change == ((4100/4000) - 1)
    assert len(model.source.data['x']) == 5
    assert model.source.data['x'][-1] == 6


def manualtest_app():
    data = {"x": [1, 2, 3, 4, 5], "y": [3800, 3700, 3800, 3900, 4000]}

    trend = Trend(
        label="Panel Users",
        value=4000,
        value_change=0.51,
        data=data,
        height=200,
        width=200,
    )

    def update_datasource():
        new_x = max(data["x"]) + 1
        old_y = data["y"][-1]
        new_y = random.uniform(-old_y * 0.05, old_y * 0.05) + old_y * 1.01
        trend.stream({"x": [new_x], "y": [new_y]}, rollover=50)

        y_series = data["y"]
        trend.value = y_series[-1]
        change = y_series[-1] / y_series[-2] - 1
        trend.value_change = change

    settings_panel = Param(
        trend,
        parameters=[
            "height",
            "width",
            "sizing_mode",
            "layout",
            "title",
            "plot_color",
            "plot_type",
            "value_change_pos_color",
            "value_change_neg_color",
        ],
        widgets={
            "height": {"widget_type": IntSlider, "start": 0, "end": 800, "step": 1},
            "width": {"widget_type": IntSlider, "start": 0, "end": 800, "step": 1},
        },
        sizing_mode="fixed",
        width=400,
    )
    app = Column(
        HTML(
            "<h1>Panel - Streaming to TrendIndicator<h1>",
            sizing_mode="stretch_width",
            styles={"color": "white", "padding": "15px", "background": "black"},
        ),
        Row(WidgetBox(settings_panel), trend, sizing_mode="stretch_both"),
        sizing_mode="stretch_both",
    )
    state.add_periodic_callback(update_datasource, period=50)
    return app


if state.served:
    manualtest_app().servable()
