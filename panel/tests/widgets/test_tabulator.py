"""Tests for Param widget DataFrame synchronization"""
import datetime as dt

import pandas as pd
import param
import pytest

from panel.widgets import DatePicker, DateRangePicker, Tabulator


def test_tabulator_from_param_dataframe_update():
    class MyObject(param.Parameterized):
        data = param.DataFrame()

    obj = MyObject(data=pd.DataFrame({"a": [1, 2, 3]}))
    widget = Tabulator.from_param(obj.param.data)
    widget.value = pd.DataFrame({"a": [1, 2, 5]})
    assert obj.data.equals(pd.DataFrame({"a": [1, 2, 5]}))
    assert widget.value.equals(pd.DataFrame({"a": [1, 2, 5]}))


def test_tabulator_from_param_no_spurious_updates():
    class MyObject(param.Parameterized):
        data = param.DataFrame()

    obj = MyObject(data=pd.DataFrame({"a": [1, 2, 3]}))
    widget = Tabulator.from_param(obj.param.data)
    update_count = [0]
    def on_change(event):
        update_count[0] += 1
    obj.param.watch(on_change, "data")
    widget.value = pd.DataFrame({"a": [1, 2, 5]})
    assert update_count[0] == 1, f"Expected 1 update, got {update_count[0]}"


def test_tabulator_from_param_param_update_reflects_in_widget():
    class MyObject(param.Parameterized):
        data = param.DataFrame()

    obj = MyObject(data=pd.DataFrame({"a": [1, 2, 3]}))
    widget = Tabulator.from_param(obj.param.data)
    obj.data = pd.DataFrame({"a": [4, 5, 6]})
    assert widget.value.equals(pd.DataFrame({"a": [4, 5, 6]}))


def _dated_frame():
    return pd.DataFrame({
        "A": [0, 1, 2, 3, 4],
        "D": pd.to_datetime(["2009-01-01", "2009-01-02", "2009-01-05", "2009-01-06", "2009-01-07"]),
    })


@pytest.mark.parametrize("value, expected", [
    ((dt.date(2009, 1, 5), dt.date(2009, 1, 6)), [2, 3]),
    ((dt.date(2009, 1, 6), None), [3, 4]),
    (dt.date(2009, 1, 5), [2]),
    (pd.Timestamp("2009-01-05"), [2]),
    (dt.datetime(2009, 1, 5), [2]),
    ([dt.date(2009, 1, 2), dt.date(2009, 1, 7)], [1, 4]),
])
def test_tabulator_constant_date_filter(value, expected):
    table = Tabulator(_dated_frame())

    table.add_filter(value, "D")

    assert list(table.current_view["A"]) == expected


def test_tabulator_date_filter_on_tz_aware_column():
    df = _dated_frame()
    df["D"] = df["D"].dt.tz_localize("Asia/Karachi")
    table = Tabulator(df)

    table.add_filter((dt.date(2009, 1, 5), dt.date(2009, 1, 6)), "D")

    assert list(table.current_view["A"]) == [2, 3]


def test_tabulator_widget_date_filter():
    table = Tabulator(_dated_frame())
    picker = DatePicker(value=dt.date(2009, 1, 5))

    table.add_filter(picker, "D")
    assert list(table.current_view["A"]) == [2]

    picker.value = dt.date(2009, 1, 7)
    assert list(table.current_view["A"]) == [4]


def test_tabulator_date_range_picker_includes_only_start_of_end_date():
    table = Tabulator(pd.DataFrame({
        "D": pd.date_range("2024-01-01", periods=4, freq="12h"),
    }))
    picker = DateRangePicker(value=(dt.date(2024, 1, 1), dt.date(2024, 1, 2)))

    table.add_filter(picker, "D")

    assert list(table.current_view.index) == [0, 1, 2]


def test_tabulator_remove_constant_date_filter():
    table = Tabulator(_dated_frame())
    date = dt.date(2009, 1, 5)

    table.add_filter(date, "D")
    table.remove_filter(date)

    assert len(table.current_view) == 5


@pytest.mark.parametrize("tz, day", [
    # Midnight is skipped when DST starts
    ("America/Santiago", dt.date(2024, 9, 8)),
    # Midnight occurs twice when DST ends
    ("America/Havana", dt.date(2025, 11, 2)),
])
def test_tabulator_date_filter_on_dst_transition_day(tz, day):
    days = [day - dt.timedelta(days=1), day, day + dt.timedelta(days=1)]
    df = pd.DataFrame({
        "A": [0, 1, 2],
        "D": pd.to_datetime([f"{d} 12:00" for d in days]).tz_localize(tz),
    })
    starts_on_day = Tabulator(df)
    ends_on_day = Tabulator(df)

    starts_on_day.add_filter((day, None), "D")
    ends_on_day.add_filter((None, day), "D")

    assert list(starts_on_day.current_view["A"]) == [1, 2]
    assert list(ends_on_day.current_view["A"]) == [0]
