import logging

from datetime import date, datetime, time as dt_time
from io import StringIO
from pathlib import Path

import numpy as np
import param
import pytest

from bokeh.models.widgets import FileInput as BkFileInput

from panel import config
from panel.io.logging import panel_log_handler
from panel.models.widgets import EnterEvent
from panel.widgets import (
    ArrayInput, Checkbox, ColorPicker, DatePicker, DateRangePicker,
    DatetimeInput, DatetimePicker, DatetimeRangeInput, DatetimeRangePicker,
    DatetimeRangeSlider, FileDropper, FileInput, FloatInput, IntInput,
    LiteralInput, NumberInput, PasswordInput, StaticText, TextAreaInput,
    TextInput, TimePicker,
)


def test_checkbox(document, comm):

    checkbox = Checkbox(value=True, label='Checkbox')

    widget = checkbox.get_root(document, comm=comm)

    assert isinstance(widget, checkbox._widget_type)
    assert widget.label == 'Checkbox'
    assert widget.active == True

    widget.active = False
    checkbox._process_events({'active': False})
    assert checkbox.value == False

    checkbox.value = True
    assert widget.active == True


def test_date_picker(document, comm):
    date_picker = DatePicker(label='DatePicker', value=date(2018, 9, 2),
                             start=date(2018, 9, 1), end=date(2018, 9, 10))

    widget = date_picker.get_root(document, comm=comm)

    assert isinstance(widget, date_picker._widget_type)
    assert widget.title == 'DatePicker'
    assert widget.value == '2018-09-02'
    assert widget.min_date == '2018-09-01'
    assert widget.max_date == '2018-09-10'

    widget.value = '2018-09-03'
    date_picker._process_events({'value': '2018-09-03'})
    assert date_picker.value == date(2018, 9, 3)

    date_picker._process_events({'value': date(2018, 9, 5)})
    assert date_picker.value == date(2018, 9, 5)

    date_picker._process_events({'value': date(2018, 9, 6)})
    assert date_picker.value == date(2018, 9, 6)

    date_picker.value = date(2018, 9, 4)
    assert widget.value == '2018-09-04'


def test_date_picker_options(document, comm):
    options = [date(2018, 9, 1), date(2018, 9, 2), date(2018, 9, 3)]
    datetime_picker = DatePicker(
        label='DatetimePicker', value=date(2018, 9, 2),
        options=options
    )
    assert datetime_picker.value == date(2018, 9, 2)
    assert datetime_picker.enabled_dates == options


def test_daterange_picker(document, comm):
    date_range_picker = DateRangePicker(label='DateRangePicker',
                                        value=(date(2018, 9, 2), date(2018, 9, 3)),
                                        start=date(2018, 9, 1),
                                        end=date(2018, 9, 10))

    widget = date_range_picker.get_root(document, comm=comm)

    assert isinstance(widget, date_range_picker._widget_type)
    assert widget.title == 'DateRangePicker'
    assert widget.value == ('2018-09-02', '2018-09-03')
    assert widget.min_date == '2018-09-01'
    assert widget.max_date == '2018-09-10'

    date_range_picker._process_events({'value': ('2018-09-03', '2018-09-04')})
    assert date_range_picker.value == (date(2018, 9, 3), date(2018, 9, 4))

    date_range_picker._process_events({'value': ('2018-09-05', '2018-09-08')})
    assert date_range_picker.value == (date(2018, 9, 5), date(2018, 9, 8))

    value = date_range_picker._process_param_change({'value': (date(2018, 9, 4), date(2018, 9, 5))})
    assert value['value'] == ('2018-09-04', '2018-09-05')

    value = date(2018, 9, 4)
    assert date_range_picker._convert_date_to_string(value) == '2018-09-04'
    assert date_range_picker._convert_string_to_date(date_range_picker._convert_date_to_string(value)) == value

    # Check start value
    with pytest.raises(ValueError):
        date_range_picker._process_events({'value': ('2018-08-31', '2018-09-01')})

    # Check end value
    with pytest.raises(ValueError):
        date_range_picker._process_events({'value': ('2018-09-10', '2018-09-11')})


@pytest.mark.parametrize('bound,prop', [('start', 'min_date'), ('end', 'max_date')])
def test_daterange_picker_unset_bound(document, comm, bound, prop):
    date_range_picker = DateRangePicker(
        value=(date(2018, 9, 2), date(2018, 9, 3)),
        start=date(2018, 9, 1), end=date(2018, 9, 10)
    )
    widget = date_range_picker.get_root(document, comm=comm)

    date_range_picker.param.update(**{bound: None})
    assert getattr(widget, prop) is None
    assert widget.value == ('2018-09-02', '2018-09-03')

    limit = date(2018, 9, 1) if bound == 'start' else date(2018, 9, 10)
    date_range_picker.param.update(**{bound: limit})
    assert getattr(widget, prop) == limit.isoformat()


def test_datetime_picker(document, comm):
    datetime_picker = DatetimePicker(
        label='DatetimePicker', value=datetime(2018, 9, 2, 1, 5),
        start=date(2018, 9, 1), end=datetime(2018, 9, 10)
    )

    widget = datetime_picker.get_root(document, comm=comm)

    assert isinstance(widget, datetime_picker._widget_type)
    assert widget.title == 'DatetimePicker'
    assert widget.value == '2018-09-02 01:05:00'
    assert widget.min_date == '2018-09-01T00:00:00'
    assert widget.max_date == '2018-09-10T00:00:00'

    datetime_picker._process_events({'value': '2018-09-03 03:00:01'})
    assert datetime_picker.value == datetime(2018, 9, 3, 3, 0, 1)

    datetime_picker._process_events({'value': datetime(2018, 9, 5)})
    assert datetime_picker.value == datetime(2018, 9, 5)

    value = datetime_picker._process_param_change({'value': datetime(2018, 9, 4, 1, 0, 1)})
    assert value['value'] == '2018-09-04 01:00:01'

    value = datetime(2018, 9, 4, 12, 1)
    assert datetime_picker._deserialize_value(value) == '2018-09-04 12:01:00'
    assert datetime_picker._serialize_value(datetime_picker._deserialize_value(value)) == value

    # Check start value
    with pytest.raises(ValueError):
        datetime_picker._process_events({'value': '2018-08-31 23:59:59'})

    # Check end value
    with pytest.raises(ValueError):
        datetime_picker._process_events({'value': '2018-09-10 00:00:01'})


def test_datetime_picker_options(document, comm):
    options = [datetime(2018, 9, 1), datetime(2018, 9, 2), datetime(2018, 9, 3)]
    datetime_picker = DatetimePicker(
        label='DatetimePicker', value=datetime(2018, 9, 2, 1, 5),
        options=options
    )
    assert datetime_picker.value == datetime(2018, 9, 2, 1, 5)
    assert datetime_picker.enabled_dates == options


def test_datetime_range_picker(document, comm):
    datetime_range_picker = DatetimeRangePicker(
        label='DatetimeRangePicker', value=(datetime(2018, 9, 2, 1, 5), datetime(2018, 9, 2, 1, 6)),
        start=date(2018, 9, 1), end=datetime(2018, 9, 10)
    )

    widget = datetime_range_picker.get_root(document, comm=comm)

    assert isinstance(widget, datetime_range_picker._widget_type)
    assert widget.title == 'DatetimeRangePicker'
    assert widget.value == '2018-09-02 01:05:00 to 2018-09-02 01:06:00'
    assert widget.min_date == '2018-09-01T00:00:00'
    assert widget.max_date == '2018-09-10T00:00:00'

    datetime_range_picker._process_events({'value': '2018-09-03 03:00:01 to 2018-09-04 03:00:01'})
    assert datetime_range_picker.value == (datetime(2018, 9, 3, 3, 0, 1), datetime(2018, 9, 4, 3, 0, 1))

    value = datetime_range_picker._process_param_change(
        {'value': (datetime(2018, 9, 4, 1, 0, 1), datetime(2018, 9, 4, 4, 0, 1))}
    )
    assert value['value'] == '2018-09-04 01:00:01 to 2018-09-04 04:00:01'

    value = (datetime(2018, 9, 4, 12, 1), datetime(2018, 9, 4, 12, 1, 10))
    assert datetime_range_picker._deserialize_value(value) == '2018-09-04 12:01:00 to 2018-09-04 12:01:10'
    assert datetime_range_picker._serialize_value(datetime_range_picker._deserialize_value(value)) == value

    # Check start value
    with pytest.raises(ValueError):
        datetime_range_picker._process_events({'value': '2018-08-31 23:59:59'})

    # Check end value
    with pytest.raises(ValueError):
        datetime_range_picker._process_events({'value': '2018-09-10 00:00:01'})


@pytest.mark.parametrize('convert', [lambda v: v, lambda v: v.date(), np.datetime64], ids=['datetime', 'date', 'numpy'])
@pytest.mark.parametrize('old_bounds,new_bounds', [
    ((2024, 2024), (2024, 2025)),
    ((2024, 2024), (2023, 2024)),
    ((2024, 2024), (2025, 2025)),
    ((2024, 2024), (2023, 2023)),
    ((2023, 2025), (2024, 2024)),
], ids=['extend-end', 'extend-start', 'shift-forward', 'shift-backward', 'shrink'])
def test_datetime_range_picker_update_bounds_and_value(document, comm, convert, old_bounds, new_bounds):
    start = datetime(old_bounds[0], 1, 1)
    end = datetime(old_bounds[1], 12, 31)
    new_start = datetime(new_bounds[0], 1, 1)
    new_end = datetime(new_bounds[1], 12, 31)
    picker = DatetimeRangePicker(
        start=convert(start), end=convert(end), value=(convert(start), convert(end))
    )
    model = picker.get_root(document, comm=comm)

    picker.param.update(
        start=convert(new_start), end=convert(new_end), value=(convert(new_start), convert(new_end))
    )

    assert picker.value == (convert(new_start), convert(new_end))
    assert picker.param.value.bounds == (new_start, new_end)
    assert model.min_date == new_start.isoformat()
    assert model.max_date == new_end.isoformat()
    assert model.value == f'{new_start:%Y-%m-%d %H:%M:%S} to {new_end:%Y-%m-%d %H:%M:%S}'


@pytest.mark.parametrize('bound', ['start', 'end'])
def test_datetime_range_picker_invalid_batched_value(document, comm, bound):
    start = datetime(2024, 1, 1)
    end = datetime(2024, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))
    model = picker.get_root(document, comm=comm)
    new_bound = datetime(2023, 1, 1) if bound == 'start' else datetime(2025, 12, 31)
    outside = datetime(2022, 1, 1) if bound == 'start' else datetime(2026, 12, 31)
    value = (outside, end) if bound == 'start' else (start, outside)

    with pytest.raises(ValueError):
        picker.param.update(**{bound: new_bound, 'value': value})

    assert picker.value == (start, end)
    assert model.value == '2024-01-01 00:00:00 to 2024-12-31 00:00:00'


def test_datetime_range_picker_temporary_bounds_and_value():
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
    new_start, new_end = datetime(2025, 1, 1), datetime(2025, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))

    with picker.param.update(start=new_start, end=new_end, value=(new_start, new_end)):
        assert picker.value == (new_start, new_end)

    assert picker.value == (start, end)
    assert picker.param.value.bounds == (start, end)


@pytest.mark.parametrize('value', [
    (datetime(2023, 1, 1), datetime(2024, 12, 31)),
    (datetime(2024, 1, 1), datetime(2025, 12, 31)),
])
def test_datetime_range_picker_rejects_outside_value(value):
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
    with pytest.raises(ValueError):
        DatetimeRangePicker(start=start, end=end, value=value)

    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))
    with pytest.raises(ValueError):
        picker.value = value
    assert picker.value == (start, end)


def test_datetime_range_picker_controls_follow_bounds():
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
    new_start, new_end = datetime(2025, 1, 1), datetime(2025, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))
    controls = picker.controls(parameters=['value'], jslink=False)
    control = controls.select(DatetimeRangeSlider)[0]

    picker.param.update(start=new_start, end=new_end, value=(new_start, new_end))

    assert control.start == new_start
    assert control.end == new_end
    assert control.value == (new_start, new_end)


def test_datetime_range_picker_bounds_are_per_instance():
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))
    other = picker.clone()
    new_end = datetime(2025, 12, 31)

    picker.param.update(end=new_end, value=(start, new_end))

    assert other.value == (start, end)
    assert other.param.value.bounds == (start, end)
    assert picker.param.value.bounds == (start, new_end)


def test_datetime_range_picker_value_before_bounds_is_rejected():
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
    new_end = datetime(2025, 12, 31)
    picker = DatetimeRangePicker(start=start, end=end, value=(start, end))

    with pytest.raises(ValueError):
        picker.param.update(value=(start, new_end), end=new_end)

    assert picker.value == (start, end)
    assert picker.end == end
    assert picker.param.value.bounds == (start, end)


def test_time_picker(document, comm):
    time_picker = TimePicker(label='Time Picker', value=dt_time(hour=18), format='H:i K')
    assert time_picker.value == dt_time(hour=18)
    assert time_picker.format == 'H:i K'
    assert time_picker.start is None
    assert time_picker.end is None


def test_time_picker_str(document, comm):
    time_picker = TimePicker(label='Time Picker', value="08:28", start='00:00', end='12:00')
    assert time_picker.value == "08:28"
    assert time_picker.format == 'H:i'
    assert time_picker.start == "00:00"
    assert time_picker.end == "12:00"


def _chunk(widget, name, data, chunk=1, total=1, mime='text/plain'):
    widget._handle_msg(dict(
        id=name, name=name, type=mime, data=data, chunk=chunk, total_chunks=total,
    ))


def test_filedropper_name_updates_label(document, comm):
    widget = FileDropper()
    model = widget.get_root(document, comm=comm)
    widget.name = 'Upload'
    assert widget.label == model.data.title == 'Upload'


def test_filedropper_width(document, comm):
    widget = FileDropper(width=450)
    model = widget.get_root(document, comm=comm)
    assert 'width' not in model.data.properties()
    assert model.width == 450
    widget.width = 500
    assert model.width == 500


def test_filedropper_disabled(document, comm):
    widget = FileDropper(disabled=True)
    model = widget.get_root(document, comm=comm)
    assert model.disabled and 'disabled' not in model.data.properties()
    widget.disabled = False
    assert not model.disabled


def test_filedropper_disabled_remove():
    widget = FileDropper(multiple=True)
    _chunk(widget, 'complete', b'a')
    _chunk(widget, 'partial', b'b', total=2)
    widget.disabled = True
    for name in ('complete', 'partial'):
        widget._handle_msg(dict(id=name, name=name, remove=True))
    assert not widget._uploads
    assert widget.value == {'complete': 'a'}
    assert widget.mime_type == {'complete': 'text/plain'}
    widget.disabled = False
    widget._handle_msg(dict(id='complete', name='complete', remove=True))
    assert not widget.value and not widget.mime_type


def test_filedropper_interleaved_chunks():
    widget = FileDropper(multiple=True, chunk_size=2)
    changes = []
    widget.param.watch(lambda e: changes.append(dict(e.new)), 'value')
    _chunk(widget, 'one', b'a\xc3', total=2)
    _chunk(widget, 'two', b'\xff', total=2)
    assert not widget.value and not widget.mime_type
    _chunk(widget, 'one', b'\xa9', 2, 2)
    _chunk(widget, 'two', b'b', 2, 2)
    assert changes == [{'one': 'aé'}, {'one': 'aé', 'two': b'\xffb'}]
    assert widget.mime_type == {'one': 'text/plain', 'two': 'text/plain'}
    assert not widget._uploads


@pytest.mark.parametrize('limits', [
    {'max_files': 1}, {'max_file_size': '1 KB'}, {'max_total_file_size': '1kb'},
])
def test_filedropper_enforces_limits(document, limits):
    widget = FileDropper(multiple=True, **limits)
    model = widget.get_root(document)
    for key in limits:
        setattr(model.data, key, None)
    _chunk(widget, 'one', b'a' * 500, total=2)
    _chunk(widget, 'two', b'x' * 501, total=2)
    _chunk(widget, 'two', b'y' * 500, 2, 2)
    _chunk(widget, 'one', b'b' * 500, 2, 2)
    assert widget.value == {'one': 'a' * 500 + 'b' * 500}
    assert widget.mime_type == {'one': 'text/plain'}
    assert not widget._uploads


def test_filedropper_total_counts_utf8_bytes_and_releases_removed_files():
    widget = FileDropper(multiple=True, max_total_file_size='1KB')
    _chunk(widget, 'one', 'é'.encode() * 500)
    _chunk(widget, 'two', b'a')
    assert widget.value == {'one': 'é' * 500}
    widget._handle_msg(dict(id='one', name='one', remove=True))
    _chunk(widget, 'two', b'a')
    assert widget.value == {'two': 'a'}
    assert widget.mime_type == {'two': 'text/plain'}


@pytest.mark.parametrize('interrupt', ['cancel', 'cleanup', 'out-of-order', 'oversized'])
def test_filedropper_interrupted_upload(document, interrupt):
    widget = FileDropper(chunk_size=2)
    model = widget.get_root(document)
    _chunk(widget, 'one', b'ab', total=3)
    if interrupt == 'cancel':
        widget._handle_msg(dict(id='one', name='one', remove=True))
    elif interrupt == 'cleanup':
        widget._cleanup(model)
    elif interrupt == 'out-of-order':
        _chunk(widget, 'one', b'e', 3, 3)
    else:
        _chunk(widget, 'one', b'cde', 2, 3)
    _chunk(widget, 'one', b'cd', 2, 3)
    _chunk(widget, 'one', b'e', 3, 3)
    assert not widget.value and not widget.mime_type and not widget._uploads
    _chunk(widget, 'one', b'', mime='application/octet-stream')
    assert widget.value == {'one': b''}


def test_file_input(document, comm):
    file_input = FileInput(accept='.txt')

    widget = file_input.get_root(document, comm=comm)

    assert isinstance(widget, BkFileInput)

    file_input._process_events({'mime_type': 'text/plain', 'value': 'U29tZSB0ZXh0Cg==', 'filename': 'testfile'})
    assert file_input.value == b'Some text\n'
    assert file_input.mime_type == 'text/plain'
    assert file_input.accept == '.txt'
    assert file_input.filename == 'testfile'


def test_literal_input(document, comm):

    literal = LiteralInput(value={}, type=dict, label='Literal')

    widget = literal.get_root(document, comm=comm)

    assert isinstance(widget, literal._widget_type)
    assert widget.title == 'Literal'
    assert widget.value == '{}'

    literal._process_events({'value': "{'key': (0, 2)}"})
    assert literal.value == {'key': (0, 2)}
    assert widget.title == 'Literal'

    literal._process_events({'value': "(0, 2)"})
    assert literal.value == {'key': (0, 2)}
    assert widget.title == 'Literal (wrong type)'

    literal._process_events({'value': "invalid"})
    assert literal.value == {'key': (0, 2)}
    assert widget.title == 'Literal (invalid)'

    literal._process_events({'value': "{'key': (0, 3)}"})
    assert literal.value == {'key': (0, 3)}
    assert widget.title == 'Literal'

    with pytest.raises(ValueError):
        literal.value = []

def test_literal_input_json_string_round_trip(document, comm):
    literal = LiteralInput(value='abc', serializer='json', label='Literal')

    widget = literal.get_root(document, comm=comm)

    assert widget.value == '"abc"'

    literal._process_events({'value': widget.value})
    assert literal.value == 'abc'
    assert widget.title == 'Literal'

def test_literal_input_inheritance():
    """LiteralInput should be able to be subclassed as done in panel-material-ui."""
    class DictInput(LiteralInput):
        """
        The `DictInput` allows entering a dictionary value using a text input box.
        """

        type = param.ClassSelector(default=dict, class_=(type, tuple))

    with pytest.raises(ValueError) as ex:
        DictInput(value="not a dict")

    assert str(ex.value) == "DictInput expected dict type, but value 'not a dict' is of type str."

def test_static_text(document, comm):

    text = StaticText(value='ABC', label='Text:')

    widget = text.get_root(document, comm=comm)

    assert isinstance(widget, text._widget_type)
    assert widget.text == '<b>Text:</b>: ABC'

    text.value = 'CBA'
    assert widget.text == '<b>Text:</b>: CBA'

    text.value = '<b>Text:</b>: ABC'
    assert widget.text == '<b>Text:</b>: ABC'

def test_static_text_no_sync(document, comm):
    text = StaticText(value='ABC', label='Text:')

    widget = text.get_root(document, comm=comm)

    widget.text = 'CBA'
    assert text.value == 'ABC'

def test_static_text_empty(document, comm):

    text = StaticText(label='Text:')

    widget = text.get_root(document, comm=comm)

    assert widget.text == '<b>Text:</b>: '

def test_static_text_repr(document, comm):

    text = StaticText(value=StaticText, label='Text:')

    widget = text.get_root(document, comm=comm)

    assert widget.text == '<b>Text:</b>: &lt;class &#x27;panel.widgets.input.StaticText&#x27;&gt;'



def test_text_input(document, comm):

    text = TextInput(value='ABC', label='Text:')

    widget = text.get_root(document, comm=comm)

    assert isinstance(widget, text._widget_type)
    assert widget.value == 'ABC'
    assert widget.title == 'Text:'

    text._process_events({'value': 'CBA'})
    assert text.value == 'CBA'

    text.value = 'A'
    assert widget.value == 'A'

@pytest.mark.parametrize('widget_type', [TextInput, TextAreaInput, PasswordInput])
def test_text_input_clone_value(widget_type):
    text = widget_type(value='old', value_input='draft')
    assert text.clone(value='new').value_input == 'new'
    assert text.clone(value='').value_input == ''
    assert text.clone(value='new', value_input='editing').value_input == 'editing'
    assert text.clone().value_input == 'draft'
    text.value_input = ''
    assert text.clone().value_input == ''


@pytest.mark.parametrize('widget_type', [TextInput, TextAreaInput, PasswordInput])
def test_text_input_set_value_none(widget_type, document, comm):
    text = widget_type(value='ABC')

    widget = text.get_root(document, comm=comm)

    text.value = None
    assert text.value is None
    assert text.value_input is None
    assert widget.value == ''
    assert widget.value_input == ''

def test_text_input_value_syncs_value_input_in_one_update(document, comm):
    text = TextInput(value='ABC')
    text.get_root(document, comm=comm)

    # A Python-side value change carries value_input in the same update,
    # a frontend change leaves value_input to the frontend
    assert text._process_param_change({'value': 'X'}) == {'value': 'X', 'value_input': 'X'}
    with param.parameterized._syncing(text, ['value']):
        assert text._process_param_change({'value': 'X'}) == {'value': 'X'}

@pytest.fixture
def panel_log(monkeypatch):
    stream = StringIO()
    monkeypatch.setattr(panel_log_handler, 'stream', stream)
    return stream

@pytest.fixture
def panel_debug_log(panel_log, monkeypatch):
    monkeypatch.setattr(panel_log_handler, 'level', logging.DEBUG)
    return panel_log

@pytest.mark.parametrize('prop', ['value', 'value_input'])
def test_password_input_typed_value_not_logged(prop, document, comm, panel_debug_log):
    password, text = PasswordInput(), TextInput()
    for widget, typed in ((password, 'hunter2'), (text, 'visible')):
        model = widget.get_root(document, comm=comm)
        widget._comm_change(document, model.ref['id'], comm, None, prop, '', typed)

    assert getattr(password, prop) == 'hunter2'
    assert getattr(text, prop) == 'visible'
    output = panel_debug_log.getvalue()
    assert 'hunter2' not in output
    assert f"{{'{prop}': '<redacted>'}}" in output
    assert f"{{'{prop}': 'visible'}}" in output

def test_password_input_redacts_dotted_property(document, comm, panel_debug_log):
    password = PasswordInput()
    password.child = TextInput()
    model = password.get_root(document, comm=comm)
    password._comm_change(document, model.id, comm, 'child', 'value', '', 'hunter2')

    assert password.child.value == 'hunter2'
    assert 'hunter2' not in panel_debug_log.getvalue()
    assert "'child.value': '<redacted>'" in panel_debug_log.getvalue()

@pytest.mark.parametrize('events', [
    {'value': 'hunter2'},
    {'value': 'hunter2', 'value_input': 'hunter2', 'placeholder': 'PIN'},
], ids=['single', 'batch'])
def test_password_input_value_not_logged_when_callback_fails(events, document, comm, panel_log):
    password = PasswordInput()
    password.get_root(document, comm=comm)
    password.param.watch(lambda event: int(event.new), 'value')

    with pytest.raises(RuntimeError, match='ValueError'):
        password._process_events(events)

    output = panel_log.getvalue()
    assert output.count('Callback failed') == 1
    assert "'value': '<redacted>'" in output
    assert 'ValueError' in output
    assert 'Traceback' not in output
    assert 'hunter2' not in output

@pytest.mark.parametrize('failure', ['conversion', 'watcher'])
def test_password_input_failure_safe_to_log(document, comm, panel_log, caplog, monkeypatch, failure):
    """The default exception handler propagates failures to the caller's logger."""
    password = PasswordInput()
    model = password.get_root(document, comm=comm)
    if failure == 'conversion':
        def convert(events):
            return {'value': int(events.pop('value'))}

        monkeypatch.setattr(password, '_process_property_change', convert)
    else:
        password.param.watch(lambda event: int(event.new), 'value')

    value = 'hunter2'
    try:
        password._comm_change(document, model.id, comm, None, 'value', '', value)
    except RuntimeError:
        logging.exception('Failed to process update')

    assert 'Failed to process update' in caplog.text
    assert 'RuntimeError' in caplog.text
    assert 'ValueError' in caplog.text
    assert value not in caplog.text
    assert 'ValueError' in panel_log.getvalue()
    assert value not in panel_log.getvalue()

def test_text_input_callback_failure_keeps_traceback(document, comm, panel_log):
    text = TextInput()
    text.get_root(document, comm=comm)
    text.param.watch(lambda event: int(event.new), 'value')

    with pytest.raises(ValueError):
        text._process_events({'value': 'visible'})

    output = panel_log.getvalue()
    assert output.count('Callback failed') == 1
    assert 'Traceback' in output
    assert "invalid literal for int() with base 10: 'visible'" in output

def test_log_redacted_applies_to_renamed_properties(panel_debug_log):
    class Secret(PasswordInput):

        _rename = {'value_input': 'typed'}

    secret = Secret()
    secret._process_events({'value': 'hunter2', 'typed': 'hunter3', 'placeholder': 'shown'})

    assert secret.value == 'hunter2'
    assert secret.value_input == 'hunter3'
    output = panel_debug_log.getvalue()
    assert 'hunter2' not in output
    assert 'hunter3' not in output
    assert "'value': '<redacted>'" in output
    assert "'typed': '<redacted>'" in output
    assert "'placeholder': 'shown'" in output

def test_color_picker_set_value_none(document, comm):
    picker = ColorPicker(value='#ff0000')

    widget = picker.get_root(document, comm=comm)
    assert widget.color == '#ff0000'

    picker.value = None
    assert picker.value is None
    assert widget.color == '#000000'

def test_text_input_value_input_synced_with_value(document, comm):
    text = TextInput(value='ABC')

    widget = text.get_root(document, comm=comm)

    assert text.value_input == 'ABC'
    assert widget.value_input == 'ABC'

    text.value = 'CBA'
    assert text.value_input == 'CBA'
    assert widget.value_input == 'CBA'

    # Pressing Enter sends the model's value_input and must not revert value
    text._process_event(EnterEvent(model=widget, value_input=widget.value_input))
    assert text.value == 'CBA'

    # Frontend changes to value leave value_input to the frontend
    text._process_events({'value': 'XYZ'})
    assert text.value_input == 'CBA'

def test_datetime_input(document, comm):
    dt_input = DatetimeInput(value=datetime(2018, 1, 1),
                             start=datetime(2017, 12, 31),
                             end=datetime(2018, 1, 10),
                             label='Datetime')

    widget = dt_input.get_root(document, comm=comm)

    assert isinstance(widget, dt_input._widget_type)
    assert widget.title == 'Datetime'
    assert widget.value == '2018-01-01 00:00:00'

    dt_input._process_events({'value': '2018-01-01 00:00:01'})
    assert dt_input.value == datetime(2018, 1, 1, 0, 0, 1)
    assert widget.title == 'Datetime'

    dt_input._process_events({'value': '2018-01-01 00:00:01a'})
    assert dt_input.value == datetime(2018, 1, 1, 0, 0, 1)
    assert widget.title == 'Datetime (invalid)'

    dt_input._process_events({'value': '2018-01-11 00:00:00'})
    assert dt_input.value == datetime(2018, 1, 1, 0, 0, 1)
    assert widget.title == 'Datetime (out of bounds)'

    dt_input._process_events({'value': '2018-01-02 00:00:01'})
    assert dt_input.value == datetime(2018, 1, 2, 0, 0, 1)
    assert widget.title == 'Datetime'

    with pytest.raises(ValueError):
        dt_input.value = datetime(2017, 12, 30)


@pytest.mark.parametrize('bounds, value, message', [
    ({'start': datetime(2020, 1, 1)}, datetime(2019, 1, 1), 'on or after 2020-01-01 00:00:00'),
    ({'end': datetime(2022, 1, 1)}, datetime(2023, 1, 1), 'on or before 2022-01-01 00:00:00'),
])
def test_datetime_input_one_sided_bounds(bounds, value, message):
    dt_input = DatetimeInput(value=datetime(2021, 1, 1), **bounds)

    with pytest.raises(ValueError, match=message):
        dt_input.value = value
    assert dt_input.value == datetime(2021, 1, 1)

    with pytest.raises(ValueError, match=message):
        DatetimeInput(value=value, **bounds)


def test_datetime_input_format_updates_text(document, comm):
    dt_input = DatetimeInput(value=datetime(2018, 1, 2))
    widget = dt_input.get_root(document, comm=comm)

    dt_input.format = '%d/%m/%Y'

    assert widget.value == '02/01/2018'
    assert dt_input.value == datetime(2018, 1, 2)


def test_datetime_input_format_updates_text_without_value(document, comm):
    dt_input = DatetimeInput()
    widget = dt_input.get_root(document, comm=comm)

    dt_input.format = '%d/%m/%Y'

    assert widget.value == ''
    assert dt_input.value is None


def test_datetime_range_input(document, comm):
    dt_input = DatetimeRangeInput(
        value=(datetime(2018, 1, 1), datetime(2018, 1, 3)),
        start=datetime(2017, 12, 31), end=datetime(2018, 1, 10),
        label='Datetime')

    composite = dt_input.get_root(document, comm=comm)
    label, start, end = composite.children

    assert isinstance(composite, dt_input._composite_type._bokeh_model)
    assert label.text == '<b>Datetime</b>: '
    assert start.value == '2018-01-01 00:00:00'
    assert end.value == '2018-01-03 00:00:00'

    dt_input._start._process_events({'value': '2018-01-01 00:00:01'})
    assert dt_input.value == (datetime(2018, 1, 1, 0, 0, 1), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>: '

    dt_input._start._process_events({'value': '2018-01-01 00:00:01a'})
    assert dt_input.value == (datetime(2018, 1, 1, 0, 0, 1), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>:  (invalid)'

    dt_input._start._process_events({'value': '2018-01-11 00:00:00'})
    assert dt_input.value == (datetime(2018, 1, 1, 0, 0, 1), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>:  (out of bounds)'

    dt_input._end._process_events({'value': '2018-01-11 00:00:00a'})
    assert dt_input.value == (datetime(2018, 1, 1, 0, 0, 1), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>:  (out of bounds) (invalid)'

    dt_input._start._process_events({'value': '2018-01-02 00:00:00'})
    dt_input._end._process_events({'value': '2018-01-03 00:00:00'})
    assert dt_input.value == (datetime(2018, 1, 2), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>: '

    dt_input._start._process_events({'value': '2018-01-05 00:00:00'})
    assert dt_input.value == (datetime(2018, 1, 2), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>:  (start of range must be <= end)'

    dt_input._start._process_events({'value': '2018-01-01 00:00:00'})
    assert dt_input.value == (datetime(2018, 1, 1), datetime(2018, 1, 3))
    assert label.text == '<b>Datetime</b>: '


@pytest.mark.parametrize('bounds', [
    {},
    {'start': datetime(2018, 1, 1)},
    {'end': datetime(2018, 1, 10)},
], ids=['no_bounds', 'start_only', 'end_only'])
def test_datetime_range_input_without_value(bounds):
    dt_input = DatetimeRangeInput(**bounds)

    expected = (bounds.get('start'), bounds.get('end'))
    assert dt_input.value == expected
    assert (dt_input._start.value, dt_input._end.value) == expected


@pytest.mark.parametrize(('end', 'expected'), [(10, IntInput), (10.5, FloatInput)])
def test_number_input_end_type(end, expected):
    widget = NumberInput(value=1, start=0, end=end, step=1)

    assert isinstance(widget, expected)
    assert widget.end == end


def test_int_input(document, comm):
    int_input = IntInput(label='Int input')
    widget = int_input.get_root(document, comm=comm)

    assert isinstance(widget, int_input._widget_type)
    assert widget.title == 'Int input'
    assert widget.step == 1
    assert widget.value == 0

    int_input._process_events({'value': 2})
    assert int_input.value == 2
    int_input._process_events({'value_throttled': 2})
    assert int_input.value_throttled == 2

    int_input.value = 0
    assert widget.value == 0

    # Testing throttled mode
    with config.set(throttled=True):
        int_input._process_events({'value': 1})
        assert int_input.value == 0  # no change
        int_input._process_events({'value_throttled': 1})
        assert int_input.value == 1

        int_input.value = 2
        assert widget.value == 2


def test_float_input(document, comm):
    float_input = FloatInput(value=0.4, label="Float input")
    widget = float_input.get_root(document, comm=comm)

    assert isinstance(widget, float_input._widget_type)
    assert widget.title == 'Float input'
    assert widget.step == 0.1
    assert widget.value == 0.4

    float_input._process_events({'value': 0.2})
    assert float_input.value == 0.2
    float_input._process_events({'value_throttled': 0.2})
    assert float_input.value_throttled == 0.2

    float_input.value = 0.3
    assert widget.value == 0.3

    # Testing throttled mode
    with config.set(throttled=True):
        float_input._process_events({'value': 0.4})
        assert float_input.value == 0.3  # no change
        float_input._process_events({'value_throttled': 0.4})
        assert float_input.value == 0.4

        float_input.value = 0.5
        assert widget.value == 0.5


def test_array_input(document, comm):
    array_input = ArrayInput(value=np.array([1, 2, 3]),  label="Array input", max_array_size=3)
    widget = array_input.get_root(document, comm=comm)

    assert isinstance(widget, array_input._widget_type)
    assert widget.title == 'Array input'
    assert widget.value == '[1, 2, 3]'
    assert not widget.disabled

    array_input.value = np.array([1, 2, 3, 4])

    assert widget.value == "'[1,2,3,4]'"
    assert widget.disabled
    assert array_input._auto_disabled

    array_input.value = np.array([1, 2, 3])
    assert not widget.disabled
    assert not array_input._auto_disabled


def test_file_input_save_one_file(document, comm, tmpdir):
    file_input = FileInput(accept='.txt')

    widget = file_input.get_root(document, comm=comm)

    assert isinstance(widget, BkFileInput)

    file_input._process_events({'mime_type': 'text/plain', 'value': 'U29tZSB0ZXh0Cg==', 'filename': 'testfile'})

    fpath = Path(tmpdir) / 'out.txt'
    file_input.save(str(fpath))

    assert fpath.exists()
    content = fpath.read_text()
    assert content == 'Some text\n'

def test_int_input_placeholder(document, comm):

    int_input = IntInput(placeholder='Foo', label='IntInput')

    widget = int_input.get_root(document, comm=comm)

    assert widget.placeholder == "Foo"

    int_input.placeholder = "Bar"
    assert widget.placeholder == "Bar"


@pytest.mark.parametrize('new_year', [2023, 2025])
def test_date_range_picker_update_bounds_and_value(document, comm, new_year):
    start, end = date(2024, 1, 1), date(2024, 12, 31)
    new_start, new_end = date(new_year, 1, 1), date(new_year, 12, 31)
    picker = DateRangePicker(start=start, end=end, value=(start, end))
    model = picker.get_root(document, comm=comm)

    picker.param.update(start=new_start, end=new_end, value=(new_start, new_end))

    assert picker.value == (new_start, new_end)
    assert picker.param.value.bounds == (new_start, new_end)
    assert model.min_date == f'{new_year}-01-01'
    assert model.max_date == f'{new_year}-12-31'
    assert model.value == (f'{new_year}-01-01', f'{new_year}-12-31')


def test_date_range_picker_rejects_batched_value_outside_new_bounds():
    start, end = date(2024, 1, 1), date(2024, 12, 31)
    picker = DateRangePicker(start=start, end=end, value=(start, end))

    with pytest.raises(ValueError):
        picker.param.update(end=date(2025, 12, 31), value=(start, date(2026, 12, 31)))

    assert picker.value == (start, end)
