import datetime

from pathlib import Path

import numpy as np
import pytest

import panel as pn

pytest.importorskip("playwright")

from playwright.sync_api import Error, expect

from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    DatetimePicker, DatetimeRangePicker, TextAreaInput, TextInput,
)

pytestmark = pytest.mark.ui


@pytest.fixture
def weekdays_as_str():
    weekdays_str = '''
        Sun
        Mon
        Tue
        Wed
        Thu
        Fri
        Sat
    '''
    return weekdays_str


@pytest.fixture
def months_as_str():
    months_str = '''
        January
        February
        March
        April
        May
        June
        July
        August
        September
        October
        November
        December
    '''
    return months_str


@pytest.fixture
def march_2021():
    march_2021_days = [
        28, 1, 2, 3, 4, 5, 6,           # 1st week
        7, 8, 9, 10, 11, 12, 13,        # 2nd week
        14, 15, 16, 17, 18, 19, 20,     # 3rd week
        21, 22, 23, 24, 25, 26, 27,     # 4th week
        28, 29, 30, 31, 1, 2, 3,        # 5th week
        4, 5, 6, 7, 8, 9, 10            # 6th week
    ]
    march_2021_str = '\n'.join([str(i) for i in march_2021_days])
    num_days = 42
    num_prev_month_days = 1
    num_next_month_days = 10
    return march_2021_str, num_days, num_prev_month_days, num_next_month_days


@pytest.fixture
def datetime_value_data():
    year, month, day, hour, min, sec = 2021, 3, 2, 23, 55, 0
    month_str = 'March'
    date_str = 'March 2, 2021'
    datetime_str = '2021-03-02 23:55:00'
    return year, month, day, hour, min, sec, month_str, date_str, datetime_str


@pytest.fixture
def datetime_start_end():
    start = datetime.datetime(2021, 3, 2)
    end = datetime.datetime(2021, 3, 3)
    selectable_dates = ['March 2, 2021', 'March 3, 2021']
    return start, end, selectable_dates


@pytest.fixture
def disabled_dates():
    disabled_list = [
        datetime.date(2021, 3, 1),
        datetime.date(2021, 3, 3),
    ]
    disabled_str_list = ['March 1, 2021', 'March 3, 2021']
    active_date = datetime.datetime(2021, 3, 2)
    return active_date, disabled_list, disabled_str_list


@pytest.fixture
def enabled_dates():
    enabled_list = [
        datetime.date(2021, 3, 1),
        datetime.date(2021, 3, 3),
    ]
    enabled_str_list = ['March 1, 2021', 'March 3, 2021']
    active_date = datetime.datetime(2021, 3, 1)
    return active_date, enabled_list, enabled_str_list


def valid_prev_time(old_value, new_value, max_value, amount=1):
    current_value = int(old_value)
    prev_value = int(new_value)
    if current_value == 0:
        assert prev_value == max_value - amount
    else:
        assert prev_value == current_value - amount
    return True


def valid_next_time(old_value, new_value, max_value, amount=1):
    current_value = int(old_value)
    next_value = int(new_value)
    if current_value == max_value - amount:
        assert next_value == 0
    else:
        assert next_value == current_value + amount
    return True


def valid_prev_month(old_month, new_month, old_year, new_year):
    assert valid_prev_time(old_month, new_month, max_value=12, amount=1)
    if int(old_month) == 0:
        assert int(new_year) == int(old_year) - 1
    else:
        assert int(new_year) == int(old_year)
    return True


def valid_next_month(old_month, new_month, old_year, new_year):
    assert valid_next_time(old_month, new_month, max_value=12, amount=1)
    if int(old_month) == 11:
        assert int(new_year) == int(old_year) + 1
    else:
        assert int(new_year) == int(old_year)
    return True


def test_datetimepicker_default(page, weekdays_as_str, months_as_str):
    datetime_picker_widget = DatetimePicker()

    serve_component(page, datetime_picker_widget)

    datetime_picker = page.locator('.flatpickr-calendar')
    expect(datetime_picker).to_have_count(1)

    datetime_value = page.locator('.flatpickr-input')
    expect(datetime_value).to_have_count(1)
    # no value set at initialization, this locator has an empty string
    expect(datetime_value).to_have_text('', use_inner_text=True)

    # click to show the datetime picker
    datetime_value.dblclick()
    # ensure the datetime picker is shown
    datetime_value_active = page.locator('.flatpickr-input.active')
    expect(datetime_value_active).to_have_count(1)

    # month and year
    months_container = page.locator('.flatpickr-calendar .flatpickr-months')
    expect(months_container).to_have_count(1)
    expect(months_container).to_contain_text(months_as_str, use_inner_text=True)

    prev_month_button = page.locator('.flatpickr-prev-month')
    next_month_button = page.locator('.flatpickr-next-month')
    month_dropdown = page.locator('.flatpickr-current-month select.flatpickr-monthDropdown-months')
    all_months = page.locator('.flatpickr-calendar .flatpickr-monthDropdown-month')
    year_input = page.locator('.flatpickr-current-month .numInput.cur-year')
    year_up = page.locator('.flatpickr-current-month .arrowUp')
    year_down = page.locator('.flatpickr-current-month .arrowDown')
    expect(prev_month_button).to_have_count(1)
    expect(next_month_button).to_have_count(1)
    expect(month_dropdown).to_have_count(1)
    expect(all_months).to_have_count(12)
    expect(prev_month_button).to_have_count(1)
    expect(year_input).to_have_count(1)
    expect(year_up).to_have_count(1)
    expect(year_down).to_have_count(1)

    # change to previous month
    year_before_click = year_input.input_value()
    month_before_click = month_dropdown.input_value()
    # click to select prev month
    prev_month_button.click()
    month_after_click = month_dropdown.input_value()
    year_after_click = year_input.input_value()
    assert valid_prev_month(
        month_before_click, month_after_click, year_before_click, year_after_click
    )

    # change to next month
    year_before_click = year_input.input_value()
    month_before_click = month_dropdown.input_value()
    # click to select next month
    next_month_button.click()
    month_after_click = month_dropdown.input_value()
    year_after_click = year_input.input_value()
    assert valid_next_month(
        month_before_click, month_after_click, year_before_click, year_after_click
    )

    # TODO: check selected option for month dropdown
    # month_dropdown.click()
    # month_dropdown.select_option(index=0)

    # change to previous year
    year_before_click = year_input.input_value()
    # click to select prev year
    year_down.click()
    year_after_click = year_input.input_value()
    assert int(year_before_click) == int(year_after_click) + 1

    # change to next year
    year_before_click = year_input.input_value()
    # click to select prev year
    year_up.click()
    year_after_click = year_input.input_value()
    assert int(year_before_click) == int(year_after_click) - 1

    # weekdays
    weekdays_container = page.locator('.flatpickr-calendar .flatpickr-weekdays')
    expect(weekdays_container).to_have_count(1)
    expect(weekdays_container).to_contain_text(weekdays_as_str, use_inner_text=True)

    # days
    days_container = page.locator('.flatpickr-calendar .flatpickr-days')
    expect(days_container).to_have_count(1)
    # only 1 date circled as current date
    current_date = page.locator('.flatpickr-calendar .flatpickr-days .flatpickr-day.today')
    expect(current_date).to_have_count(1)

    # time value
    time_container = page.locator('.flatpickr-calendar .flatpickr-time')
    expect(time_container).to_have_count(1)

    time_inputs = page.locator('.flatpickr-calendar .flatpickr-time .numInputWrapper')
    time_up_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowUp')
    time_down_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowDown')
    # 3 inputs and up/down buttons for hour, min, and sec
    expect(time_inputs).to_have_count(3)
    expect(time_up_buttons).to_have_count(3)
    expect(time_down_buttons).to_have_count(3)
    # 2 separators `:` hour:min:sec
    time_separators = page.locator('.flatpickr-calendar .flatpickr-time .flatpickr-time-separator')
    expect(time_separators).to_have_count(2)

    hour_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-hour')
    expect(hour_input).to_have_count(1)
    hour_up = time_up_buttons.nth(0)
    hour_down = time_down_buttons.nth(0)

    # click down arrow button to decrease hour
    hour_before_click = hour_input.input_value()
    hour_down.click()
    hour_after_click = hour_input.input_value()
    assert valid_prev_time(hour_before_click, hour_after_click, max_value=24, amount=1)

    # click up arrow button to increase hour
    hour_before_click = hour_input.input_value()
    hour_up.click()
    hour_after_click = hour_input.input_value()
    assert valid_next_time(hour_before_click, hour_after_click, max_value=24, amount=1)

    min_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-minute')
    expect(min_input).to_have_count(1)
    min_up = time_up_buttons.nth(1)
    min_down = time_down_buttons.nth(1)

    # click down arrow button to decrease minute
    min_before_click = min_input.input_value()
    min_down.click()
    min_after_click = min_input.input_value()
    assert valid_prev_time(min_before_click, min_after_click, max_value=60, amount=5)

    # click up arrow button to increase minutes
    min_before_click = min_input.input_value()
    min_up.click()
    min_after_click = min_input.input_value()
    assert valid_next_time(min_before_click, min_after_click, max_value=60, amount=5)

    sec_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-second')
    expect(sec_input).to_have_count(1)
    sec_up = time_up_buttons.nth(2)
    sec_down = time_down_buttons.nth(2)

    # click down arrow button to decrease second
    sec_before_click = sec_input.input_value()
    sec_down.click()
    sec_after_click = sec_input.input_value()
    assert valid_prev_time(sec_before_click, sec_after_click, max_value=60, amount=5)

    # click up arrow button to increase second
    sec_before_click = sec_input.input_value()
    sec_up.click()
    sec_after_click = sec_input.input_value()
    assert valid_next_time(sec_before_click, sec_after_click, max_value=60, amount=5)


def test_datetimepicker_value(page, march_2021, datetime_value_data):

    year, month, day, hour, min, sec, month_str, date_str, datetime_str = datetime_value_data

    march_2021_str, num_days, num_prev_month_days, num_next_month_days = march_2021

    datetime_picker_widget = DatetimePicker(
        value=datetime.datetime(year, month, day, hour, min, sec)
    )

    serve_component(page, datetime_picker_widget)

    datetime_value = page.locator('.flatpickr-input')
    assert datetime_value.input_value() == datetime_str

    # click to show the datetime picker container
    datetime_value.dblclick()

    year_input = page.locator('.flatpickr-current-month .numInput.cur-year')
    assert int(year_input.input_value()) == year

    # days container contains all days of March and some days of previous month and next month
    days_container = page.locator('.flatpickr-calendar .flatpickr-days .dayContainer')
    expect(days_container).to_have_text(march_2021_str, use_inner_text=True)

    prev_month_days = page.locator('.flatpickr-calendar .flatpickr-day.prevMonthDay')
    expect(prev_month_days).to_have_count(num_prev_month_days)

    next_month_days = page.locator('.flatpickr-calendar .flatpickr-day.nextMonthDay')
    expect(next_month_days).to_have_count(num_next_month_days)

    all_days = page.locator('.flatpickr-calendar .flatpickr-day')
    expect(all_days).to_have_count(num_days)

    # value of selected date
    selected_day = page.locator('.flatpickr-calendar .flatpickr-day.selected')
    assert selected_day.get_attribute('aria-label') == date_str

    hour_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-hour')
    assert int(hour_input.input_value()) == hour
    min_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-minute')
    assert int(min_input.input_value()) == min
    sec_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-second')
    assert int(sec_input.input_value()) == sec

    time_up_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowUp')
    time_down_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowDown')
    hour_up = time_up_buttons.nth(0)
    min_up = time_up_buttons.nth(1)
    sec_down = time_down_buttons.nth(2)

    # click up arrow button to increase hour: 23h -> 0h
    hour_before_click = hour_input.input_value()
    hour_up.click()
    hour_after_click = hour_input.input_value()
    assert valid_next_time(hour_before_click, hour_after_click, max_value=24, amount=1)

    # click up arrow button to increase minutes: 55m -> 0m
    min_before_click = min_input.input_value()
    min_up.click()
    min_after_click = min_input.input_value()
    assert valid_next_time(min_before_click, min_after_click, max_value=60, amount=5)

    # click down arrow button to decrease second: 0s -> 55s
    sec_before_click = sec_input.input_value()
    sec_down.click()
    sec_after_click = sec_input.input_value()
    assert valid_prev_time(sec_before_click, sec_after_click, max_value=60, amount=5)


def test_datetimepicker_start_end(page, march_2021, datetime_start_end):
    start, end, selectable_dates = datetime_start_end

    march_2021_str, num_days, _, _ = march_2021

    datetime_picker_widget = DatetimePicker(start=start, end=end)

    serve_component(page, datetime_picker_widget)

    datetime_value = page.locator('.flatpickr-input')
    # click to show the datetime picker container
    datetime_value.dblclick()

    # days container contains all days of March and some days of previous month and next month
    days_container = page.locator('.flatpickr-calendar .flatpickr-days .dayContainer')
    expect(days_container).to_have_text(march_2021_str, use_inner_text=True)

    # disabled days
    disabled_days = page.locator('.flatpickr-calendar .flatpickr-day.flatpickr-disabled')
    expect(disabled_days).to_have_count(num_days - len(selectable_dates))


def test_datetimepicker_disabled_dates(page, disabled_dates):
    active_date, disabled_list, disabled_str_list = disabled_dates

    datetime_picker_widget = DatetimePicker(
        disabled_dates=disabled_list, value=active_date
    )

    serve_component(page, datetime_picker_widget)

    # click to show the datetime picker container
    datetime_value = page.locator('.flatpickr-input')
    datetime_value.dblclick()

    # disabled days
    disabled_days = page.locator('.flatpickr-calendar .flatpickr-day.flatpickr-disabled')
    expect(disabled_days).to_have_count(len(disabled_list))
    for i in range(len(disabled_list)):
        assert disabled_days.nth(i).get_attribute('aria-label') == disabled_str_list[i]


def test_datetimepicker_enabled_dates(page, march_2021, enabled_dates):
    active_date, enabled_list, enabled_str_list = enabled_dates
    datetime_picker_widget = DatetimePicker(
        enabled_dates=enabled_list, value=active_date
    )

    serve_component(page, datetime_picker_widget)

    # click to show the datetime picker container
    datetime_value = page.locator('.flatpickr-input')
    datetime_value.dblclick()

    _, num_days, _, _ = march_2021
    # num disabled days
    disabled_days = page.locator('.flatpickr-calendar .flatpickr-day.flatpickr-disabled')
    expect(disabled_days).to_have_count(num_days - len(enabled_list))

    # enable all days
    datetime_picker_widget.enabled_dates = None
    disabled_days = page.locator('.flatpickr-calendar .flatpickr-day.flatpickr-disabled')
    expect(disabled_days).to_have_count(0)


@pytest.mark.parametrize('widget', [DatetimePicker, DatetimeRangePicker])
def test_datetimepicker_updates_controls(page, widget):
    start = datetime.datetime(2024, 2, 1, 18, 30)
    value = start if widget is DatetimePicker else (start, start + datetime.timedelta(days=1))
    picker = widget(value=value)
    serve_component(page, picker)
    field = page.locator('.flatpickr-input')
    field.click()
    expect(page.locator('.flatpickr-second')).to_be_visible()
    initial = field.input_value()

    picker.enable_seconds = False
    expect(page.locator('.flatpickr-second')).to_have_count(0)
    picker.military_time = False
    expect(page.locator('.flatpickr-am-pm')).to_have_text('PM')
    picker.enable_time = False
    expect(page.locator('.flatpickr-time')).to_have_count(0)
    expect(page.locator('.flatpickr-calendar')).to_be_visible()
    expect(field).to_have_value(initial)
    assert picker.value == value


def test_datetimepicker_enable_time(page):
    datetime_picker_widget = DatetimePicker(enable_time=False)

    serve_component(page, datetime_picker_widget)

    # click to show the datetime picker container
    page.locator('.flatpickr-input').dblclick()

    # no time editor
    time_editor = page.locator('.flatpickr-calendar .flatpickr-time.time24hr.hasSeconds')
    expect(time_editor).to_have_count(0)


def test_datetimepicker_enable_seconds(page):
    datetime_picker_widget = DatetimePicker(enable_seconds=False)

    serve_component(page, datetime_picker_widget)

    # click to show the datetime picker container
    datetime_value = page.locator('.flatpickr-input')
    datetime_value.dblclick()

    # no seconds in time editor
    time_editor_with_sec = page.locator('.flatpickr-calendar .flatpickr-time.time24hr.hasSeconds')
    expect(time_editor_with_sec).to_have_count(0)

    # time editor
    time_editor_with_sec = page.locator('.flatpickr-calendar .flatpickr-time.time24hr')
    expect(time_editor_with_sec).to_have_count(1)

    time_inputs = page.locator('.flatpickr-calendar .flatpickr-time .numInputWrapper')
    time_up_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowUp')
    time_down_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowDown')
    # 2 inputs and up/down buttons for hour, min, no sec
    expect(time_inputs).to_have_count(2)
    expect(time_up_buttons).to_have_count(2)
    expect(time_down_buttons).to_have_count(2)
    # 1 separator `:` hour:min
    time_separators = page.locator('.flatpickr-calendar .flatpickr-time .flatpickr-time-separator')
    expect(time_separators).to_have_count(1)


def test_datetimepicker_military_time(page):
    datetime_picker_widget = DatetimePicker(military_time=False)

    serve_component(page, datetime_picker_widget)

    # click to show the datetime picker container
    datetime_value = page.locator('.flatpickr-input')
    datetime_value.dblclick()

    # no 24h format in time editor
    time_editor_with_sec = page.locator('.flatpickr-calendar .flatpickr-time.time24hr.hasSeconds')
    expect(time_editor_with_sec).to_have_count(0)

    # time editor
    time_editor_with_sec = page.locator('.flatpickr-calendar .flatpickr-time.hasSeconds')
    expect(time_editor_with_sec).to_have_count(1)

    time_inputs = page.locator('.flatpickr-calendar .flatpickr-time .numInputWrapper')
    time_am_pm = page.locator('.flatpickr-calendar .flatpickr-time .flatpickr-am-pm')
    time_up_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowUp')
    time_down_buttons = page.locator('.flatpickr-calendar .flatpickr-time .arrowDown')
    # 3 inputs and up/down buttons for hour, min, sec
    expect(time_inputs).to_have_count(3)
    expect(time_up_buttons).to_have_count(3)
    expect(time_down_buttons).to_have_count(3)
    # 1 am-pm toggle
    expect(time_am_pm).to_have_count(1)
    # 2 separators `:` hour:min:sec
    time_separators = page.locator('.flatpickr-calendar .flatpickr-time .flatpickr-time-separator')
    expect(time_separators).to_have_count(2)

    hour_input = page.locator('.flatpickr-calendar .flatpickr-time .numInput.flatpickr-hour')
    hour_up = time_up_buttons.nth(0)
    hour_down = time_down_buttons.nth(0)

    hour_before_click = hour_input.input_value()
    # click down arrow button to decrease hour
    hour_down.click()
    hour_after_click = hour_input.input_value()
    # check data are updated in 12h format
    assert valid_prev_time(hour_before_click, hour_after_click, max_value=13, amount=1)

    # click up arrow button to increase hour
    hour_before_click = hour_input.input_value()
    hour_up.click()
    hour_after_click = hour_input.input_value()
    # check data are updated in 12h format
    assert valid_next_time(hour_before_click, hour_after_click, max_value=13, amount=1)


def test_datetimepicker_disable_editing(page):
    datetime_picker_widget = DatetimePicker(disabled=True)

    serve_component(page, datetime_picker_widget)

    expect(page.locator('.flatpickr-input')).to_have_attribute('disabled', '')


def test_datetimepicker_visible(page):
    # add css class to search for name more easily
    datetime_picker_widget = DatetimePicker(
        visible=False, css_classes=['invisible-datetimepicker']
    )

    serve_component(page, datetime_picker_widget)

    expect(page.locator('.invisible-datetimepicker')).to_have_css('display', 'none')


def test_datetimepicker_name(page):
    name = 'Datetime Picker'
    # add css class to search for name more easily
    datetime_picker_widget = DatetimePicker(
        label=name, css_classes=['datetimepicker-with-name']
    )

    serve_component(page, datetime_picker_widget)

    expect(page.locator('.datetimepicker-with-name > .bk-input-group > label')).to_have_text(name)

def test_datetimepicker_no_value(page, datetime_start_end):
    datetime_picker_widget = DatetimePicker()

    serve_component(page, datetime_picker_widget)

    datetime_picker = page.locator('.flatpickr-input')
    assert datetime_picker.input_value() == ""

    datetime_picker_widget.value = datetime_start_end[0]
    wait_until(lambda: datetime_picker.input_value() == '2021-03-02 00:00:00', page)

    datetime_picker_widget.value = None
    wait_until(lambda: datetime_picker.input_value() == '', page)


def test_datetimerangepicker_no_value(page, datetime_start_end):
    datetime_picker_widget = DatetimeRangePicker()

    serve_component(page, datetime_picker_widget)

    datetime_picker = page.locator('.flatpickr-input')
    assert datetime_picker.input_value() == ""

    datetime_picker_widget.value = datetime_start_end[:2]
    expected = '2021-03-02 00:00:00 to 2021-03-03 00:00:00'
    wait_until(lambda: datetime_picker.input_value() == expected, page)

    datetime_picker_widget.value = None

    wait_until(lambda: datetime_picker.input_value() == '', page)


def test_datetimerangepicker_update_bounds_and_value(page):
    start, end = datetime.datetime(2024, 1, 1), datetime.datetime(2024, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))
    load = pn.widgets.Button(label='Load next year')

    def update(event):
        year = picker.start.year + 1
        start, end = datetime.datetime(year, 1, 1), datetime.datetime(year, 12, 31)
        picker.param.update(start=start, end=end, value=(start, end))

    load.on_click(update)
    serve_component(page, pn.Column(picker, load))
    input = page.locator('.flatpickr-input')
    expect(input).to_have_value('2024-01-01 00:00:00 to 2024-12-31 00:00:00')

    for year in (2025, 2026):
        page.get_by_role('button', name='Load next year').click()
        expect(input).to_have_value(f'{year}-01-01 00:00:00 to {year}-12-31 00:00:00')


def test_datetimepicker_remove_value(page, datetime_start_end):
    datetime_picker_widget = DatetimePicker(value=datetime_start_end[0])

    serve_component(page, datetime_picker_widget)

    datetime_picker = page.locator('.flatpickr-input')
    assert datetime_picker.input_value() == "2021-03-02 00:00:00"

    # Remove values from the browser
    datetime_picker.dblclick()
    datetime_picker.press("Backspace")
    datetime_picker.press("Escape")

    wait_until(lambda: datetime_picker_widget.value is None, page)


def test_datetime_picker_start_end_datetime64(page):
    datetime_picker_widget = DatetimePicker(
        value=datetime.datetime(2021, 3, 2),
        start=np.datetime64("2021-03-02"),
        end=np.datetime64("2021-03-03")
    )

    serve_component(page, datetime_picker_widget)

    datetime_picker = page.locator('.flatpickr-input')
    datetime_picker.dblclick()

    # locate by aria label March 1, 2021
    prev_month_day = page.locator('[aria-label="March 1, 2021"]')
    # assert class "flatpickr-day flatpickr-disabled"
    assert "flatpickr-disabled" in prev_month_day.get_attribute("class"), "The date should be disabled"

    # locate by aria label March 3, 2021
    next_month_day = page.locator('[aria-label="March 3, 2021"]')
    # assert not class "flatpickr-day flatpickr-disabled"
    assert "flatpickr-disabled" not in next_month_day.get_attribute("class"), "The date should be enabled"

    # locate by aria label March 4, 2021
    next_next_month_day = page.locator('[aria-label="March 4, 2021"]')
    # assert class "flatpickr-day flatpickr-disabled"
    assert "flatpickr-disabled" in next_next_month_day.get_attribute("class"), "The date should be disabled"


def test_text_area_auto_grow_init(page):
    text_area = TextAreaInput(auto_grow=True, value="1\n2\n3\n4\n")

    serve_component(page, text_area)

    expect(page.locator('.bk-input')).to_have_js_property('rows', 5)


def test_text_area_auto_grow(page):
    text_area = TextAreaInput(auto_grow=True, value="1\n2\n3\n4\n")

    serve_component(page, text_area)

    input_area = page.locator('.bk-input')
    input_area.click()
    input_area.press('Enter')
    input_area.press('Enter')
    input_area.press('Enter')

    expect(page.locator('.bk-input')).to_have_js_property('rows', 8)


def test_text_area_updates_auto_grow_and_rows(page):
    text_area = TextAreaInput(value="1\n2\n3\n4\n5", rows=2)
    serve_component(page, text_area)
    field = page.locator('textarea')
    expect(field).to_have_js_property('rows', 2)

    text_area.auto_grow = True
    expect(field).to_have_js_property('rows', 5)
    text_area.rows = 6
    expect(field).to_have_js_property('rows', 6)
    text_area.rows = 3
    expect(field).to_have_js_property('rows', 5)
    text_area.auto_grow = False
    expect(field).to_have_js_property('rows', 3)


def test_text_area_auto_grow_max_rows(page):
    text_area = TextAreaInput(auto_grow=True, value="1\n2\n3\n4\n", max_rows=7)

    serve_component(page, text_area)

    input_area = page.locator('.bk-input')
    input_area.click()
    input_area.press('Enter')
    input_area.press('Enter')
    input_area.press('Enter')

    expect(page.locator('.bk-input')).to_have_js_property('rows', 7)


def test_text_area_auto_grow_min_rows(page):
    text_area = TextAreaInput(auto_grow=True, value="1\n2\n3\n4\n", rows=3)

    serve_component(page, text_area)

    input_area = page.locator('.bk-input')
    input_area.click()
    for _ in range(5):
        input_area.press('ArrowDown')
    for _ in range(10):
        input_area.press('Backspace')

    expect(page.locator('.bk-input')).to_have_js_property('rows', 3)


def test_text_area_auto_grow_shrink_back_on_new_value(page):
    text_area = TextAreaInput(auto_grow=True, value="1\n2\n3\n4\n", max_rows=5)

    serve_component(page, text_area)

    input_area = page.locator('.bk-input')
    input_area.click()
    for _ in range(5):
        input_area.press('ArrowDown')
    for _ in range(10):
        input_area.press('Backspace')

    text_area.value = ""

    expect(page.locator('.bk-input')).to_have_js_property('rows', 2)

def test_textinput_enter(page):
    text_input = TextInput()
    clicks = [0]

    @pn.depends(text_input.param.enter_pressed, watch=True)
    def on_enter(event):
        clicks[0] += 1

    serve_component(page, text_input)
    input_area = page.locator('.bk-input').first
    input_area.click()
    input_area.press('Enter')
    wait_until(lambda: clicks[0] == 1)

    input_area.press("H")
    input_area.press("Enter")
    wait_until(lambda: clicks[0] == 2)
    assert text_input.value == "H"

def _text_payload(path):
    # Chromium takes the mime type of a local path from the OS, which may not know .py
    return {"name": path.name, "mimeType": "text/x-python", "buffer": path.read_bytes()}

def test_filedropper_text_file(page):
    widget = pn.widgets.FileDropper()
    serve_component(page, widget)

    file = Path(__file__)

    page.set_input_files('input[type="file"]', _text_payload(file))

    # FilePond queues processing until its animations settle.
    expect(page.locator('.filepond--file-status-main')).to_have_text('Upload complete', timeout=20000)
    assert widget.value == {file.name: file.read_bytes().decode()}
    assert widget.mime_type == {file.name: 'text/x-python'}

def test_filedropper_keyboard_upload_and_remove(page):
    widget = pn.widgets.FileDropper(chunk_size=2, accepted_filetypes=['.txt'])
    serve_component(page, widget)
    browse = page.get_by_role('button', name='Browse', exact=True)
    expect(browse).to_be_visible()
    # Playwright enables file chooser interception asynchronously.
    with page.expect_file_chooser(timeout=5000) as chooser:
        page.keyboard.press('Tab')
        expect(browse).to_be_focused()
        page.keyboard.press('Enter')
    chooser.value.set_files({'name': 'a.txt', 'mimeType': 'text/plain', 'buffer': b'abcd'})
    expect(page.locator('.filepond--file-status-main')).to_have_text('Upload complete', timeout=20000)
    assert widget.value == {'a.txt': 'abcd'}
    remove = page.get_by_role('button', name='Remove')
    expect(remove).to_be_enabled()
    expect(page.locator('.filepond--action-abort-item-processing')).to_be_disabled()
    page.keyboard.press('Tab')
    expect(remove).to_be_focused()
    page.keyboard.press('Space')
    wait_until(lambda: not widget.value and not widget.mime_type, page)


def test_filedropper_browse_label(page):
    widget = pn.widgets.FileDropper(label='Documents')
    rename = pn.widgets.Button(label='Rename')
    rename.on_click(lambda event: widget.param.update(name='Photos'))
    serve_component(page, pn.Column(widget, rename))
    browse = page.locator('.filepond--label-action')
    expect(browse).to_have_accessible_name('Browse Documents')
    page.get_by_role('button', name='Rename').click()
    expect(browse).to_have_accessible_name('Browse Photos')


def test_filedropper_enable_label(page):
    widget = pn.widgets.FileDropper(label='Documents', disabled=True)
    enable = pn.widgets.Button(label='Enable')
    enable.on_click(lambda event: widget.param.update(disabled=False))
    serve_component(page, pn.Column(widget, enable))
    browse = page.locator('.filepond--label-action')
    expect(browse).to_be_disabled()
    page.get_by_role('button', name='Enable').click()
    expect(browse).to_be_enabled()
    expect(page.locator('input[type=file]')).to_be_attached()
    with page.expect_file_chooser(timeout=5000):
        page.get_by_text('Documents', exact=True).click()


def test_filedropper_missing_browse_action(page):
    widget = pn.widgets.FileDropper(label='Documents')
    rename = pn.widgets.Button(label='Rename')
    rename.jscallback(clicks='target.title = "Photos"; target.title = "Images"', args={'target': widget})
    serve_component(page, pn.Column(widget, rename))
    page.locator('.filepond--label-action').evaluate('el => el.remove()')
    page.get_by_role('button', name='Rename').click()
    expect(page.get_by_text('Images', exact=True)).to_be_visible()


@pytest.mark.parametrize('limits', [{'max_file_size': ' 1KB '}, {'max_total_file_size': '1  KB'}])
def test_filedropper_size_limit_whitespace(page, limits):
    widget = pn.widgets.FileDropper(**limits)
    serve_component(page, widget)
    page.set_input_files('input[type=file]', {'name': 'a.txt', 'mimeType': 'text/plain', 'buffer': b'a' * 1000})
    expect(page.locator('.filepond--file-status-main')).to_have_text('Upload complete', timeout=20000)
    assert widget.value == {'a.txt': 'a' * 1000}


def test_filedropper_pdf_preview_is_per_widget(page):
    with_preview = pn.widgets.FileDropper()
    without_preview = pn.widgets.FileDropper(previews=[])
    serve_component(page, pn.Column(with_preview, without_preview))
    roots = page.locator('.filepond--root')
    for i in range(2):
        roots.nth(i).locator('input[type=file]').set_input_files({
            'name': 'a.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4',
        })
    expect(page.locator('.filepond--file-status-main')).to_have_text(['Upload complete'] * 2, timeout=20000)
    expect(roots.first.locator('object')).to_have_count(1)
    expect(roots.last.locator('object')).to_have_count(0)


@pytest.mark.parametrize('action', ['cancel', 'replace'])
def test_filedropper_cancel(page, monkeypatch, action):
    widget = pn.widgets.FileDropper(chunk_size=2)
    send = widget._send_msg
    monkeypatch.setattr(widget, '_send_msg', lambda msg: None)
    serve_component(page, widget)
    page.set_input_files('input[type=file]', {'name': 'a.txt', 'mimeType': 'text/plain', 'buffer': b'abcd'})
    wait_until(lambda: bool(widget._uploads), page, timeout=20000)
    if action == 'cancel':
        page.get_by_role('button', name='Cancel').click()
        wait_until(lambda: not widget._uploads, page)
        assert not widget.value and not widget.mime_type
    else:
        monkeypatch.setattr(widget, '_send_msg', send)
        page.set_input_files('input[type=file]', {'name': 'b.txt', 'mimeType': 'text/plain', 'buffer': b'ef'})
        expect(page.locator('.filepond--file-status-main')).to_have_text(['Upload complete'], timeout=20000)
        assert widget.value == {'b.txt': 'ef'}
        assert not widget._uploads


def test_filedropper_clear_and_replace(page):
    widget = pn.widgets.FileDropper(layout='compact')
    clear = pn.widgets.Button(label='Clear selected')
    clear.on_click(lambda event: widget.param.update(value={}))
    serve_component(page, pn.Column(widget, clear))
    field = page.locator('input[type=file]')
    for name in ['a.txt', 'b.txt']:
        field.set_input_files({'name': name, 'mimeType': 'text/plain', 'buffer': b'abcd'})
        expect(page.locator('.filepond--file-status-main')).to_have_text('Upload complete', timeout=20000)
        assert widget.value == {name: 'abcd'}
        page.get_by_role('button', name='Clear selected').click()
        expect(page.locator('.filepond--item')).to_have_count(0)
        assert widget.value == widget.mime_type == {}


def test_filedropper_server_limit_survives_js_callback(page):
    widget = pn.widgets.FileDropper(max_file_size='1KB')
    change = pn.widgets.Button(label='Change browser limit')
    change.jscallback(clicks='target.max_file_size = "2KB"', args={'target': widget})
    serve_component(page, pn.Column(widget, change))
    page.get_by_role('button', name='Change browser limit').click()
    page.set_input_files('input[type=file]', {'name': 'a.txt', 'mimeType': 'text/plain', 'buffer': b'a' * 1001})
    expect(page.locator('.filepond--file-status-main')).to_have_text('Error during upload', timeout=20000)
    assert widget.max_file_size == '1KB'
    assert not widget.value and not widget.mime_type


def test_filedropper_wrong_filetype_error(page):
    widget = pn.widgets.FileDropper(accepted_filetypes=["png"])
    serve_component(page, widget)

    page.set_input_files('input[type="file"]', __file__)

    get_element = lambda: page.query_selector('span.filepond--file-status-main')
    wait_until(lambda: get_element() is not None, page)
    element = get_element()
    wait_until(lambda: element.inner_text() == 'File is of invalid type', page)

def test_filedropper_multiple_file_error(page):
    widget = pn.widgets.FileDropper()
    serve_component(page, widget)

    msg = "Non-multiple file input can only accept single file"
    with pytest.raises(Error, match=msg):
        page.set_input_files('input[type="file"]', [__file__, __file__])

def test_filedropper_multiple_files(page):
    widget = pn.widgets.FileDropper(multiple=True)
    serve_component(page, widget)

    file1 = Path(__file__)
    file2 = file1.parent / '__init__.py'

    page.set_input_files('input[type="file"]', [_text_payload(file1), _text_payload(file2)])

    expect(page.locator('.filepond--file-status-main')).to_have_text(['Upload complete'] * 2, timeout=20000)
    assert widget.value == {
        file1.name: file1.read_bytes().decode(),
        file2.name: file2.read_bytes().decode(),
    }


@pytest.mark.parametrize('design', [pn.theme.Fast, pn.theme.Material])
@pytest.mark.parametrize('widget', [pn.widgets.TextInput, pn.widgets.IntInput])
def test_input_design_follows_explicit_height(page, design, widget):
    def app():
        pn.config.design = design
        return pn.Column(widget(height=100), widget())

    serve_component(page, app)

    tall, default = page.locator('input.bk-input').all()
    wait_until(lambda: tall.bounding_box()['height'] > 90, page)
    assert default.bounding_box()['height'] < 50


def test_static_text_label_update(page):
    widget = pn.widgets.StaticText(label='A', value='xyz')
    serve_component(page, widget)

    expect(page.locator('.bk-clearfix')).to_have_text('A: xyz')

    widget.label = 'B'
    expect(page.locator('.bk-clearfix')).to_have_text('B: xyz')

    widget.label = ''
    expect(page.locator('.bk-clearfix')).to_have_text('xyz')
