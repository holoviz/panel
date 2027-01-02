from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from bokeh.models import (
    Column as BkColumn, Div as BkDiv, Row as BkRow, Slider as BkSlider,
)

from panel import config
from panel.widgets import (
    DateRangeSlider, DateSlider, DatetimeRangeSlider, DatetimeSlider,
    DiscretePlayer, DiscreteSlider, EditableFloatSlider, EditableIntSlider,
    EditableRangeSlider, FloatInput, FloatSlider, IntInput, IntRangeSlider,
    IntSlider, Player, RangeSlider, StaticText,
)


@pytest.mark.parametrize('widget', [
    FloatSlider, IntSlider, RangeSlider, IntRangeSlider, DateRangeSlider,
    DatetimeRangeSlider, EditableFloatSlider, EditableIntSlider,
    EditableRangeSlider, FloatInput, IntInput, Player,
])
@pytest.mark.parametrize('step', [0, -1])
def test_widget_step_must_be_positive(widget, step):
    with pytest.raises(ValueError, match='step'):
        widget(step=step)


def test_float_slider_from_list():
    slider = FloatSlider.from_values([1.1, 2.2])

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == 1.1

def test_float_slider_from_array():
    slider = FloatSlider.from_values(np.array([1.1, 2.2]))

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == 1.1

def test_float_slider_from_series():
    slider = FloatSlider.from_values(pd.Series([1.1, 2.2], name='Series'))

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == 1.1
    assert slider.label == 'Series'

def test_float_slider(document, comm):

    slider = FloatSlider(start=0.1, end=0.5, value=0.4, label='Slider')

    widget = slider.get_root(document, comm=comm)

    assert isinstance(widget, slider._widget_type)
    assert widget.title == 'Slider'
    assert widget.step == 0.1
    assert widget.start == 0.1
    assert widget.end == 0.5
    assert widget.value == 0.4

    slider._process_events({'value': 0.2})
    assert slider.value == 0.2
    slider._process_events({'value_throttled': 0.2})
    assert slider.value_throttled == 0.2

    slider.value = 0.3
    assert widget.value == 0.3

    # Testing throttled mode
    with config.set(throttled=True):
        slider._process_events({'value': 0.4})
        assert slider.value == 0.3  # no change
        slider._process_events({'value_throttled': 0.4})
        assert slider.value == 0.4

        slider.value = 0.5
        assert widget.value == 0.5


def test_int_slider(document, comm):

    slider = IntSlider(start=0, end=3, value=1, label='Slider')

    widget = slider.get_root(document, comm=comm)

    assert isinstance(widget, slider._widget_type)
    assert widget.title == 'Slider'
    assert widget.step == 1
    assert widget.start == 0
    assert widget.end == 3
    assert widget.value == 1

    slider._process_events({'value': 2})
    assert slider.value == 2
    slider._process_events({'value_throttled': 2})
    assert slider.value_throttled == 2

    slider.value = 0
    assert widget.value == 0

    # Testing that value matches start value if value not set.
    slider_2 = IntSlider(start=1, end=3, label='Slider_2')
    widget_2 = slider_2.get_root(document, comm=comm)
    assert widget_2.value == widget_2.start

    # Testing throttled mode
    with config.set(throttled=True):
        slider._process_events({'value': 1})
        assert slider.value == 0  # no change
        slider._process_events({'value_throttled': 1})
        assert slider.value == 1

        slider.value = 2
        assert widget.value == 2



def test_range_slider_from_list():
    slider = RangeSlider.from_values([1.1, 2.2])

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == (1.1, 2.2)

def test_range_slider_from_array():
    slider = RangeSlider.from_values(np.array([1.1, 2.2]))

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == (1.1, 2.2)

def test_range_slider_from_series():
    slider = RangeSlider.from_values(pd.Series([1.1, 2.2], name='Series'))

    assert slider.start == 1.1
    assert slider.end == 2.2
    assert slider.value == (1.1, 2.2)
    assert slider.label == 'Series'

def test_range_slider(document, comm):

    slider = RangeSlider(start=0., end=3, value=(0, 3), label='Slider')

    widget = slider.get_root(document, comm=comm)

    assert isinstance(widget, slider._widget_type)
    assert widget.title == 'Slider'
    assert widget.step == 0.1
    assert widget.start == 0
    assert widget.end == 3
    assert widget.value == (0, 3)

    slider._process_events({'value': (0, 2)})
    assert slider.value == (0, 2)
    slider._process_events({'value_throttled': (0, 2)})
    assert slider.value_throttled == (0, 2)

    slider.value = (0, 1)
    assert widget.value == (0, 1)

    # Testing throttled mode
    with config.set(throttled=True):
        slider._process_events({'value': (1, 2)})
        assert slider.value == (0, 1)  # no change
        slider._process_events({'value_throttled': (1, 2)})
        assert slider.value == (1, 2)

        slider.value = (2, 3)
        assert widget.value == (2, 3)


def test_date_slider(document, comm):
    date_slider = DateSlider(label='DateSlider',
                             value=date(2018, 9, 4),
                             start=date(2018, 9, 1), end=date(2018, 9, 10))

    widget = date_slider.get_root(document, comm=comm)

    assert isinstance(widget, date_slider._widget_type)
    assert widget.title == 'DateSlider'
    assert widget.value == 1536019200000
    assert widget.start == 1535760000000.0
    assert widget.end == 1536537600000.0

    epoch = datetime(1970, 1, 1)
    widget.value = (datetime(2018, 9, 3)-epoch).total_seconds()*1000
    date_slider._process_events({'value': widget.value})
    assert date_slider.value == date(2018, 9, 3)
    date_slider._process_events({'value_throttled': (datetime(2018, 9, 3)-epoch).total_seconds()*1000})
    assert date_slider.value_throttled == date(2018, 9, 3)

    # Test raw timestamp value:
    date_slider._process_events({'value': (datetime(2018, 9, 4)-epoch).total_seconds()*1000.0})
    assert date_slider.value == date(2018, 9, 4)
    date_slider._process_events({'value_throttled': (datetime(2018, 9, 4)-epoch).total_seconds()*1000.0})
    assert date_slider.value_throttled == date(2018, 9, 4)

    date_slider.value = date(2018, 9, 6)
    assert widget.value == 1536192000000

    # Testing throttled mode
    epoch_time = lambda dt: (dt - epoch).total_seconds() * 1000
    with config.set(throttled=True):
        date_slider._process_events({'value': epoch_time(datetime(2021, 5, 15))})
        assert date_slider.value == date(2018, 9, 6)  # no change
        date_slider._process_events({'value_throttled': epoch_time(datetime(2021, 5, 15))})
        assert date_slider.value == date(2021, 5, 15)

        date_slider.value = date(2021, 5, 12)
        assert widget.value == 1620777600000


@pytest.mark.parametrize("start", [date(2018, 9, 1), datetime(2018, 9, 1)])
@pytest.mark.parametrize("end", [date(2018, 9, 10), datetime(2018, 9, 10)])
@pytest.mark.parametrize("value", [date(2018, 9, 4), datetime(2018, 9, 4)])
def test_datetime_slider(document, comm, value, start, end):
    datetime_slider = DatetimeSlider(
        label='DatetimeSlider',
        value=value,
        start=start,
        end=end,
    )
    assert datetime_slider.start == start
    assert datetime_slider.end == end
    assert datetime_slider.value == value

    widget = datetime_slider.get_root(document, comm=comm)

    assert isinstance(widget, datetime_slider._widget_type)
    assert widget.title == 'DatetimeSlider'
    assert widget.value == 1536019200000
    assert widget.start == 1535760000000.0
    assert widget.end == 1536537600000.0

    epoch = datetime(1970, 1, 1)
    epoch_time = lambda dt: (dt - epoch).total_seconds() * 1000
    widget.value = epoch_time(datetime(2018, 9, 3))
    datetime_slider._process_events({'value': widget.value})
    assert datetime_slider.value == datetime(2018, 9, 3)
    datetime_slider._process_events({'value_throttled': epoch_time(datetime(2018, 9, 3))})
    assert datetime_slider.value_throttled == datetime(2018, 9, 3)

    # Test raw timestamp value:
    datetime_slider._process_events({'value': epoch_time(datetime(2018, 9, 4))})
    assert datetime_slider.value == datetime(2018, 9, 4)
    datetime_slider._process_events({'value_throttled': epoch_time(datetime(2018, 9, 4))})
    assert datetime_slider.value_throttled == datetime(2018, 9, 4)

    datetime_slider.value = datetime(2018, 9, 6)
    assert widget.value == 1536192000000

    # Testing throttled mode
    with config.set(throttled=True):
        datetime_slider._process_events({'value': epoch_time(datetime(2021, 5, 15))})
        assert datetime_slider.value == datetime(2018, 9, 6)  # no change
        datetime_slider._process_events({'value_throttled': epoch_time(datetime(2021, 5, 15))})
        assert datetime_slider.value == datetime(2021, 5, 15)

        datetime_slider.value = datetime(2021, 5, 12)
        assert widget.value == 1620777600000


def test_datetime_slider_preserves_time_in_bounds(document, comm):
    start = datetime(2026, 8, 21, 8, 45)
    end = datetime(2026, 8, 21, 13, 30)
    datetime_slider = DatetimeSlider(value=start, start=start, end=end)

    widget = datetime_slider.get_root(document, comm=comm)

    epoch = datetime(1970, 1, 1)
    assert widget.start == (start - epoch).total_seconds() * 1000
    assert widget.end == (end - epoch).total_seconds() * 1000


def test_datetime_slider_np_datetime64(document, comm):
    start = np.datetime64('2018-09-01')
    end = np.datetime64('2018-09-10')
    value = np.datetime64('2018-09-04')

    datetime_slider = DatetimeSlider(
        label='DatetimeSlider',
        value=value,
        start=start,
        end=end,
    )
    assert datetime_slider.start == start
    assert datetime_slider.end == end
    assert datetime_slider.value == value

    widget = datetime_slider.get_root(document, comm=comm)

    assert isinstance(widget, datetime_slider._widget_type)
    assert widget.title == 'DatetimeSlider'
    assert widget.value == value
    assert widget.start == start
    assert widget.end == end

    widget.value = np.datetime64('2018-09-03')
    datetime_slider._process_events({'value': widget.value})
    assert datetime_slider.value == np.datetime64('2018-09-03')
    datetime_slider._process_events({'value_throttled': np.datetime64('2018-09-03')})
    assert datetime_slider.value_throttled == np.datetime64('2018-09-03')

    # Test raw timestamp value:
    datetime_slider._process_events({'value': np.datetime64('2018-09-04')})
    assert datetime_slider.value == np.datetime64('2018-09-04')
    datetime_slider._process_events({'value_throttled': np.datetime64('2018-09-04')})
    assert datetime_slider.value_throttled == np.datetime64('2018-09-04')

    datetime_slider.value = np.datetime64('2018-09-06')
    assert widget.value == np.datetime64('2018-09-06')

    # Testing throttled mode
    with config.set(throttled=True):
        datetime_slider._process_events({'value': np.datetime64('2021-05-15')})
        assert datetime_slider.value == np.datetime64('2018-09-06')  # no change
        datetime_slider._process_events({'value_throttled': np.datetime64('2021-05-15')})
        assert datetime_slider.value == np.datetime64('2021-05-15')

        datetime_slider.value = np.datetime64('2021-05-12')
        assert widget.value == np.datetime64('2021-05-12')


def test_datetime_slider_param_as_datetime_is_readonly():
    assert DatetimeSlider.param.as_datetime.readonly
    assert DatetimeSlider().param.as_datetime.readonly
    datetime_slider = DatetimeSlider(
        label='DatetimeSlider',
        value=datetime(2018, 9, 4),
        start=datetime(2018, 9, 1),
        end=datetime(2018, 9, 10),
    )
    assert datetime_slider.param.as_datetime.readonly


def test_date_range_slider(document, comm):
    date_slider = DateRangeSlider(label='DateRangeSlider',
                                  value=(datetime(2018, 9, 2), datetime(2018, 9, 4)),
                                  start=datetime(2018, 9, 1), end=datetime(2018, 9, 10))

    widget = date_slider.get_root(document, comm=comm)

    assert isinstance(widget, date_slider._widget_type)
    assert widget.title == 'DateRangeSlider'
    assert widget.value == (1535846400000, 1536019200000)
    assert widget.start == 1535760000000
    assert widget.end == 1536537600000

    epoch = datetime(1970, 1, 1)
    widget.value = ((datetime(2018, 9, 3)-epoch).total_seconds()*1000,
                    (datetime(2018, 9, 6)-epoch).total_seconds()*1000)
    date_slider._process_events({'value': widget.value})
    assert date_slider.value == (date(2018, 9, 3), date(2018, 9, 6))
    value_throttled = ((datetime(2018, 9, 3)-epoch).total_seconds()*1000,
                    (datetime(2018, 9, 6)-epoch).total_seconds()*1000)
    date_slider._process_events({'value_throttled': value_throttled})
    assert date_slider.value == (date(2018, 9, 3), date(2018, 9, 6))

    date_slider.value = (datetime(2018, 9, 4), datetime(2018, 9, 6))
    assert widget.value == (1536019200000, 1536192000000)

    # Testing throttled mode
    epoch_time = lambda dt: (dt - epoch).total_seconds() * 1000
    epoch_times = lambda *dts: tuple(map(epoch_time, dts))
    with config.set(throttled=True):
        date_slider._process_events(
            {'value': epoch_times(datetime(2021, 2, 15), datetime(2021, 5, 15))}
        )
        assert date_slider.value == (datetime(2018, 9, 4), datetime(2018, 9, 6))  # no change
        date_slider._process_events(
            {'value_throttled': epoch_times(datetime(2021, 2, 15), datetime(2021, 5, 15))}
        )
        assert date_slider.value == (date(2021, 2, 15), date(2021, 5, 15))

        date_slider.value = (datetime(2021, 2, 12), datetime(2021, 5, 12))
        assert widget.value == (1613088000000, 1620777600000)


def test_datetime_range_slider(document, comm):
    datetime_slider = DatetimeRangeSlider(label='DatetimeRangeSlider',
                                  value=(datetime(2018, 9, 2), datetime(2018, 9, 4)),
                                  start=datetime(2018, 9, 1), end=datetime(2018, 9, 10))
    widget = datetime_slider.get_root(document, comm=comm)
    assert isinstance(widget, datetime_slider._widget_type)
    assert widget.title == 'DatetimeRangeSlider'
    assert widget.value == (1535846400000, 1536019200000)
    assert widget.start == 1535760000000
    assert widget.end == 1536537600000
    epoch = datetime(1970, 1, 1)
    widget.value = ((datetime(2018, 9, 3)-epoch).total_seconds()*1000,
                    (datetime(2018, 9, 6)-epoch).total_seconds()*1000)
    datetime_slider._process_events({'value': widget.value})
    assert datetime_slider.value == (datetime(2018, 9, 3), datetime(2018, 9, 6))
    value_throttled = ((datetime(2018, 9, 3)-epoch).total_seconds()*1000,
                    (datetime(2018, 9, 6)-epoch).total_seconds()*1000)
    datetime_slider._process_events({'value_throttled': value_throttled})
    assert datetime_slider.value == (datetime(2018, 9, 3), datetime(2018, 9, 6))

    datetime_slider.value = (datetime(2018, 9, 4), datetime(2018, 9, 6))
    assert widget.value == (1536019200000, 1536192000000)
    # Testing throttled mode
    epoch_time = lambda dt: (dt - epoch).total_seconds() * 1000
    epoch_times = lambda *dts: tuple(map(epoch_time, dts))
    with config.set(throttled=True):
        datetime_slider._process_events(
            {'value': epoch_times(datetime(2021, 2, 15), datetime(2021, 5, 15))}
        )
        assert datetime_slider.value == (datetime(2018, 9, 4), datetime(2018, 9, 6))  # no change
        datetime_slider._process_events(
            {'value_throttled': epoch_times(datetime(2021, 2, 15), datetime(2021, 5, 15))}
        )
        assert datetime_slider.value == (datetime(2021, 2, 15), datetime(2021, 5, 15))

        datetime_slider.value = (datetime(2021, 2, 12), datetime(2021, 5, 12))
        assert widget.value == (1613088000000, 1620777600000)


def test_date_range_slider_value_none():
    date_slider = DateRangeSlider(
        start=date(2020, 1, 1),
        end=date(2020, 1, 5),
    )
    assert date_slider.value == (date(2020, 1, 1), date(2020, 1, 5))
    assert date_slider.value_start == date(2020, 1, 1)
    assert date_slider.value_end == date(2020, 1, 5)

    date_slider.value = None
    assert date_slider.value is None
    assert date_slider.value_start is None
    assert date_slider.value_end is None

    date_slider.value = (date(2020, 1, 2), date(2020, 1, 4))
    assert date_slider.value == (date(2020, 1, 2), date(2020, 1, 4))
    assert date_slider.value_start == date(2020, 1, 2)
    assert date_slider.value_end == date(2020, 1, 4)


def test_datetime_range_slider_value_none():
    dt_slider = DatetimeRangeSlider(
        start=datetime(2020, 1, 1),
        end=datetime(2020, 1, 5),
    )
    assert dt_slider.value == (datetime(2020, 1, 1), datetime(2020, 1, 5))
    assert dt_slider.value_start == datetime(2020, 1, 1)
    assert dt_slider.value_end == datetime(2020, 1, 5)

    dt_slider.value = None
    assert dt_slider.value is None
    assert dt_slider.value_start is None
    assert dt_slider.value_end is None


@pytest.mark.parametrize('widget_cls', [DateRangeSlider, DatetimeRangeSlider])
@pytest.mark.parametrize(
    'start,end',
    [
        (np.datetime64('1970-01-01'), np.datetime64('1970-01-02')),
        (np.datetime64('1969-12-31'), np.datetime64('1970-01-01')),
    ],
)
def test_date_range_slider_numpy_epoch_bounds(widget_cls, start, end, document):
    slider = widget_cls(start=start, end=end)
    assert slider.value == (start, end)
    assert slider.value_start == start
    assert slider.value_end == end

    model = slider.get_root(document)
    assert model.value is not None


@pytest.mark.parametrize('widget_cls', [DateRangeSlider, DatetimeRangeSlider])
def test_date_range_slider_missing_bound_sets_value_none(widget_cls, caplog):
    with caplog.at_level('WARNING'):
        slider = widget_cls(end=np.datetime64('1970-01-02'))
    assert slider.value is None
    assert "Parameter 'start' must be set" in caplog.text


def test_discrete_slider(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider', value=1,
                                     options=[0.1, 1, 10, 100])

    box = discrete_slider.get_root(document, comm=comm)

    label = box.children[0]
    widget = box.children[1]
    assert isinstance(label, BkDiv)
    assert isinstance(widget, BkSlider)
    assert widget.value == 1
    assert widget.start == 0
    assert widget.end == 3
    assert widget.step == 1
    assert label.text == 'DiscreteSlider: <b>1</b>'

    # widget.value = 2
    discrete_slider._slider._process_events({'value': 2})
    assert discrete_slider.value == 10
    discrete_slider._slider._process_events({'value_throttled': 2})
    assert discrete_slider.value_throttled == 10

    discrete_slider.value = 100
    assert widget.value == 3

    # Testing throttled mode
    with config.set(throttled=True):
        discrete_slider._slider._process_events({'value': 0.1})
        assert discrete_slider.value == 100  # no change
        discrete_slider._slider._process_events({'value_throttled': 0.1})
        assert discrete_slider.value == 0.1

        discrete_slider.value = 1
        assert widget.value == 1


def test_discrete_slider_options_do_not_accumulate_watchers():
    slider = DiscreteSlider(options=[1, 2])
    initial_count = len(slider.param.watchers['disabled']['value'])

    slider.options = [1, 2, 3]
    slider.options = [1, 3]

    assert len(slider.param.watchers['disabled']['value']) == initial_count
    slider.disabled = True
    assert slider._slider.disabled


def test_discrete_slider_label_update(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider', value=1,
                                     options=[0.1, 1, 10, 100])

    box = discrete_slider.get_root(document, comm=comm)

    discrete_slider.value = 100

    assert box.children[0].text == 'DiscreteSlider: <b>100</b>'


def test_discrete_slider_name_update(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider', value=1,
                                     options=[0.1, 1, 10, 100])


    box = discrete_slider.get_root(document, comm=comm)

    discrete_slider.label = 'Blah'

    assert box.children[0].text == 'Blah: <b>1</b>'


def test_discrete_slider_no_options(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider')


    box = discrete_slider.get_root(document, comm=comm)

    assert box.children[0].text == 'DiscreteSlider: <b>-</b>'
    assert box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1


    discrete_slider.options = [0, 1]

    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert not box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1


def test_discrete_slider_clear_options(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider', options=[0, 1, 2], value=1)

    box = discrete_slider.get_root(document, comm=comm)

    discrete_slider.options = []

    assert discrete_slider.value is None
    assert box.children[0].text == 'DiscreteSlider: <b>-</b>'
    assert box.children[1].disabled

    discrete_slider.options = [0, 1]

    assert discrete_slider.value == 0
    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert not box.children[1].disabled


def test_discrete_slider_single_option(document, comm):
    discrete_slider = DiscreteSlider(label='DiscreteSlider', options=[0])


    box = discrete_slider.get_root(document, comm=comm)

    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1


    discrete_slider.options = [0, 1]

    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert not box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1


def test_discrete_slider_disabled_range(document, comm):
    slider = DiscreteSlider(options=[10, 20, 30, 40], value=20, disabled=True)
    model = slider.get_root(document, comm=comm).children[1]

    assert model.disabled
    assert model.value == 1
    assert model.end == 3


def test_discrete_slider_throttled_on_options_change():
    slider = DiscreteSlider(options=[10, 20], value=10)

    seen = []
    slider.param.watch(lambda event: seen.append(event.new), 'value_throttled')

    slider.options = [30, 40]
    assert slider.value == slider.value_throttled == 30
    assert seen == [30]

    slider.options = []
    assert slider.value is slider.value_throttled is None
    assert seen == [30, None]


def test_discrete_slider_disabled(document, comm):
    # Check that the widget can be disabled on instantiation
    discrete_slider = DiscreteSlider(label='DiscreteSlider', options=[0, 1], disabled=True)

    box = discrete_slider.get_root(document, comm=comm)

    # Check that the widget
    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1

    # Check that the widget can be enabled after instantiation
    discrete_slider.disabled = False

    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert not box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1

    # Widget can't be disabled if it has 0 or 1 option only.
    discrete_slider.options = [0]
    discrete_slider.disabled = True

    assert box.children[0].text == 'DiscreteSlider: <b>0</b>'
    assert box.children[1].disabled
    assert box.children[1].start == 0
    assert box.children[1].end == 1


def test_discrete_date_slider(document, comm):
    dates = {f'2016-01-0{i}': datetime(2016, 1, i) for i in range(1, 4)}
    discrete_slider = DiscreteSlider(label='DiscreteSlider', value=dates['2016-01-02'],
                                     options=dates)

    box = discrete_slider.get_root(document, comm=comm)

    assert isinstance(box, BkColumn)

    label = box.children[0]
    widget = box.children[1]
    assert isinstance(label, BkDiv)
    assert isinstance(widget, BkSlider)
    assert widget.value == 1
    assert widget.start == 0
    assert widget.end == 2
    assert widget.step == 1
    assert label.text == 'DiscreteSlider: <b>2016-01-02</b>'

    # widget.value = 2
    discrete_slider._slider._process_events({'value': 2})
    assert discrete_slider.value == dates['2016-01-03']
    discrete_slider._slider._process_events({'value_throttled': 2})
    assert discrete_slider.value_throttled == dates['2016-01-03']

    discrete_slider.value = dates['2016-01-01']
    assert widget.value == 0

    # Testing throttled mode
    with config.set(throttled=True):
        discrete_slider._slider._process_events({'value': 2})
        assert discrete_slider.value == dates['2016-01-01']  # no change
        discrete_slider._slider._process_events({'value_throttled': 2})
        assert discrete_slider.value == dates['2016-01-03']

        discrete_slider.value = dates['2016-01-02']
        assert widget.value == 1


@pytest.mark.parametrize('options', [
    {'2024': pd.DataFrame({'a': [1, 2]}), '2025': pd.DataFrame({'a': [3, 4]})},
    {'2024': np.array([1, 2]), '2025': np.array([3, 4])},
], ids=['DataFrame', 'array'])
def test_discrete_slider_ambiguous_options(options, document, comm):
    first, second = options.values()
    discrete_slider = DiscreteSlider(options=options)

    label, widget = discrete_slider.get_root(document, comm=comm).children

    assert discrete_slider.value is first
    assert label.text == '<b>2024</b>'
    assert widget.value == 0

    discrete_slider.value = second
    assert label.text == '<b>2025</b>'
    assert widget.value == 1

    discrete_slider._slider._process_events({'value': 0})
    assert discrete_slider.value is first
    discrete_slider._slider._process_events({'value_throttled': 1})
    assert discrete_slider.value_throttled is second


@pytest.mark.parametrize('make', [
    lambda: {'2024': pd.DataFrame({'a': [1, 2]}), '2025': pd.DataFrame({'a': [3, 4]})},
    lambda: {'2024': np.array([1, 2]), '2025': np.array([3, 4])},
], ids=['DataFrame', 'array'])
def test_discrete_slider_replace_ambiguous_options(make):
    discrete_slider = DiscreteSlider(options=make())

    new = make()
    discrete_slider.options = new

    assert discrete_slider.value is new['2024']
    assert discrete_slider.value_throttled is new['2024']


@pytest.mark.parametrize('options', [
    [date(2024, 1, 1), date(2024, 2, 1)],
    [datetime(2024, 1, 1, 12), datetime(2024, 2, 1)],
    list(pd.date_range('2024-01-01', periods=2)),
    list(np.array(['2024-01-01', '2024-02-01'], dtype='datetime64[D]')),
    [(1, 2), (3, 4)],
    [0.5, None],
], ids=['date', 'datetime', 'timestamp', 'datetime64', 'tuple', 'none'])
def test_discrete_slider_options_without_number_format(options, document, comm):
    discrete_slider = DiscreteSlider(label='Day', options=options, value=options[0])

    label, widget = discrete_slider.get_root(document, comm=comm).children
    assert label.text == f'Day: <b>{options[0]}</b>'

    discrete_slider._slider._process_events({'value': 1})
    assert discrete_slider.value == options[1]
    assert label.text == f'Day: <b>{options[1]}</b>'


def test_discrete_slider_formatter_applies_to_dates():
    discrete_slider = DiscreteSlider(
        options=[date(2024, 1, 1), date(2024, 2, 1)], formatter='on %s'
    )
    assert discrete_slider.labels == ['<b>on 2024-01-01</b>', '<b>on 2024-02-01</b>']


def test_discrete_slider_formatter_unpacks_tuples():
    discrete_slider = DiscreteSlider(options=[(1, 2), (3, 4)], formatter='%d to %d')
    assert discrete_slider.labels == ['<b>1 to 2</b>', '<b>3 to 4</b>']


def test_discrete_slider_invalid_number_format_raises():
    with pytest.raises(TypeError, match='not enough arguments'):
        DiscreteSlider(options=[0.5, 1], formatter='%.2f to %.2f')


def test_discrete_slider_options_dict(document, comm):
    options = {'0.1': 0.1, '1': 1, '10': 10, '100': 100}
    discrete_slider = DiscreteSlider(label='DiscreteSlider', value=1,
                                     options=options)

    box = discrete_slider.get_root(document, comm=comm)

    label = box.children[0]
    widget = box.children[1]
    assert isinstance(label, BkDiv)
    assert isinstance(widget, BkSlider)
    assert widget.value == 1
    assert widget.start == 0
    assert widget.end == 3
    assert widget.step == 1
    assert label.text == 'DiscreteSlider: <b>1</b>'

    # widget.value = 2
    discrete_slider._slider._process_events({'value': 2})
    assert discrete_slider.value == 10
    discrete_slider._slider._process_events({'value_throttled': 2})
    assert discrete_slider.value_throttled == 10

    discrete_slider.value = 100
    assert widget.value == 3

    # Testing throttled mode
    with config.set(throttled=True):
        discrete_slider._slider._process_events({'value': 2})
        assert discrete_slider.value == options['100']  # no change
        discrete_slider._slider._process_events({'value_throttled': 2})
        assert discrete_slider.value == options['10']

        discrete_slider.value = options['1']
        assert widget.value == 1

@pytest.mark.parametrize(
    'editableslider,start,end,step,val1,val2,val3,diff1',
    [
        (EditableFloatSlider, 0.1, 0.5, 0.1, 0.4, 0.2, 0.5, 0.1),
        (EditableIntSlider, 1, 5, 1, 4, 2, 5, 1),
    ],
    ids=["EditableFloatSlider", "EditableIntSlider"]
)
def test_editable_slider(document, comm,
    editableslider, start, end, step, val1, val2, val3, diff1):

    slider = editableslider(start=start, end=end, value=val1, label='Slider')

    widget = slider.get_root(document, comm=comm)

    assert isinstance(widget, BkColumn)

    col_items = widget.children

    assert len(col_items) == 2

    row, slider_widget = col_items

    assert isinstance(slider_widget, editableslider._slider_widget._widget_type)
    assert slider_widget.title == ''
    assert slider_widget.step == step
    assert slider_widget.start == start
    assert slider_widget.end == end
    assert slider_widget.value == val1

    assert isinstance(row, BkRow)

    static_widget, input_widget = row.children

    assert isinstance(static_widget, StaticText._widget_type)
    assert static_widget.text == 'Slider:'

    assert isinstance(input_widget, editableslider._input_widget._widget_type)
    assert input_widget.title == ''
    assert input_widget.step == step
    assert input_widget.value == val1

    slider._process_events({'value': val2})
    assert slider.value == input_widget.value == slider_widget.value == val2
    slider._process_events({'value_throttled': val2})
    assert slider.value_throttled == val2

    # Testing throttled mode
    with config.set(throttled=True):
        slider._process_events({'value': val1})
        assert slider.value == val2 # no change
        slider._process_events({'value_throttled': val1})
        assert slider.value == val1

        slider.value = val3
        assert input_widget.value == slider_widget.value == val3

    slider.label = 'New Slider'

    assert static_widget.text == 'New Slider:'

    # Testing update to fixed start
    slider.fixed_start = slider.value + diff1
    assert slider._slider.start == slider.fixed_start == slider_widget.start
    slider.fixed_start = None

    # Testing update to fixed end
    slider.fixed_end = slider.value - diff1
    assert slider._slider.end == slider.fixed_end == slider_widget.end
    slider.fixed_end = None

def test_editable_slider_disabled():
    slider = EditableFloatSlider(disabled=True)

    assert slider._slider.disabled
    assert slider._value_edit.disabled

    slider.disabled = False

    assert not slider._slider.disabled
    assert not slider._value_edit.disabled

@pytest.mark.parametrize(
    'editableslider',
    [EditableFloatSlider, EditableIntSlider],
    ids=["EditableFloatSlider", "EditableIntSlider"]
)
def test_editable_slider_none_value_no_error(editableslider):
    slider = editableslider(value=5, start=0, end=10)
    previous_slider_value = slider._slider.value

    slider._value_edit.value = None  # simulate clearing the input field

    assert slider._slider.value == previous_slider_value
    assert slider._value_edit.value is None

@pytest.mark.parametrize(
    'editableslider,start,end,step,val1,val2,val3,diff1',
    [
        (EditableRangeSlider, 0.1, 0.5, 0.1, (0.2, 0.4), (0.2, 0.3), (0.1, 0.5), 0.1),
    ],
    ids=["EditableRangeSlider"]
)
def test_editable_rangeslider(document, comm,
    editableslider, start, end, step, val1, val2, val3, diff1):

    slider = editableslider(start=start, end=end, value=val1, label='Slider')

    widget = slider.get_root(document, comm=comm)

    assert isinstance(widget, BkColumn)

    col_items = widget.children

    assert len(col_items) == 2

    row, slider_widget = col_items

    assert slider_widget.title == ''
    assert slider_widget.step == step
    assert slider_widget.start == start
    assert slider_widget.end == end
    assert slider_widget.value == val1

    assert isinstance(row, BkRow)

    static_widget, input_widget_start, _, input_widget_end = row.children

    assert input_widget_start.title == ''
    assert input_widget_start.step == step
    assert input_widget_start.value == val1[0]
    assert input_widget_end.title == ''
    assert input_widget_end.step == step
    assert input_widget_end.value == val1[1]

    slider._process_events({'value': val2})
    assert slider.value == (input_widget_start.value, input_widget_end.value) == slider_widget.value == val2
    slider._process_events({'value_throttled': val2})
    assert slider.value_throttled == val2

    # Testing throttled mode
    with config.set(throttled=True):
        slider._process_events({'value': val1})
        assert slider.value == val2 # no change
        slider._process_events({'value_throttled': val1})
        assert slider.value == val1

        slider.value = val3
        assert (input_widget_start.value, input_widget_end.value) == slider_widget.value == val3

    slider.label = 'New Slider'

    assert static_widget.text == 'New Slider:'

    # Testing update to fixed start
    slider.fixed_start = slider.value[0] + diff1
    assert slider._slider.start == slider.fixed_start == slider_widget.start
    slider.fixed_start = None

    # Testing update to fixed end
    slider.fixed_end = slider.value[1] - diff1
    assert slider._slider.end == slider.fixed_end == slider_widget.end
    slider.fixed_end = None

def test_editable_range_slider_disabled():
    slider = EditableRangeSlider(disabled=True)

    assert slider._slider.disabled
    assert slider._start_edit.disabled
    assert slider._end_edit.disabled

    slider.disabled = False

    assert not slider._slider.disabled
    assert not slider._start_edit.disabled
    assert not slider._end_edit.disabled

@pytest.mark.parametrize(
    "editableslider",
    [EditableFloatSlider, EditableIntSlider],
)
@pytest.mark.parametrize(
    'start,end,fixed_start,fixed_end,val_init,val_update,fail_init,fail_update',
    [
        (1, 5, 0, None, 2, 3, False, False),
        (1, 5, 0, None, 2, -1, False, True),
        (1, 5, 0, None, -1, -1, True, True),
        (1, 5, 0, None, 0, 100, False, False),
    ],
)
def test_editable_slider_bounds(
    editableslider,start,end,fixed_start,fixed_end,val_init,val_update,fail_init,fail_update):

    try:
        slider = editableslider(
            start=start, end=end,
            fixed_start=fixed_start, fixed_end=fixed_end,
            value=val_init, label='Slider'
        )
    except Exception:
        assert fail_init

    try:
        slider.value = val_update
    except Exception:
        assert fail_update


@pytest.mark.parametrize(
    'editableslider,start,end,fixed_start,fixed_end,val_init,val_update,fail_init,fail_update',
    [
        (EditableRangeSlider, 1, 5, 0, None, (2, 5), (3, 5), False, False),
        (EditableRangeSlider, 1, 5, 0, None, (2, 5), (-1, 4), False, True),
        (EditableRangeSlider, 1, 5, 0, None, (-1, 100), (-1, 200), True, True),
        (EditableRangeSlider, 1, 5, 0, None, (1, 5), (0, 100), False, False),
    ],
)
def test_editable_rangeslider_bounds(
    editableslider,start,end,fixed_start,fixed_end,val_init,val_update,fail_init,fail_update):

    try:
        slider = editableslider(
            start=start, end=end,
            fixed_start=fixed_start, fixed_end=fixed_end,
            value=val_init, label='Slider'
        )
    except Exception:
        assert fail_init

    try:
        slider.value = val_update
    except Exception:
        assert fail_update


@pytest.mark.parametrize(
    "editableslider,fixed_start,fixed_end",
    [
        (EditableFloatSlider, 5, 10),
        (EditableIntSlider, 5, 10),
    ],
)
def test_editable_slider_fixed_novalue(editableslider, fixed_start, fixed_end):
    slider = editableslider(
        fixed_start=fixed_start, fixed_end=fixed_end,
    )
    assert slider.value == fixed_start

    slider = editableslider(fixed_start=fixed_start)
    assert slider.value == fixed_start

    slider = editableslider(fixed_end=fixed_end)
    assert slider.value == fixed_end - 1


@pytest.mark.parametrize(
    "editableslider", [EditableFloatSlider, EditableIntSlider, EditableRangeSlider]
)
@pytest.mark.parametrize("bound", ["fixed_start", "fixed_end"])
def test_editable_slider_fixed_bound_none(editableslider, bound):
    slider = editableslider(**{bound: None})
    default = editableslider()
    assert getattr(slider, bound) is None
    assert (slider.start, slider.end, slider.value) == (default.start, default.end, default.value)


def test_editable_rangeslider_fixed_novalue():
    fixed_start, fixed_end, step = 5, 10, 0.01
    slider = EditableRangeSlider(
        fixed_start=fixed_start, fixed_end=fixed_end,
    )
    assert slider.value == (fixed_start, fixed_end)

    slider = EditableRangeSlider(fixed_start=fixed_start)
    assert slider.value == (fixed_start, fixed_start + 1)

    slider = EditableRangeSlider(fixed_start=fixed_start, step=step)
    assert slider.value == (fixed_start, fixed_start + step)

    slider = EditableRangeSlider(fixed_end=fixed_end)
    assert slider.value == (fixed_end - 1, fixed_end)

    slider = EditableRangeSlider(fixed_end=fixed_end, step=step)
    assert slider.value == (fixed_end - step, fixed_end)


@pytest.mark.parametrize(
    "editableslider,value",
    [(EditableFloatSlider, 15.0), (EditableIntSlider, 15), (EditableRangeSlider, (2.0, 15.0))],
)
def test_editable_slider_inner_bounds_contain_value(editableslider, value):
    slider = editableslider(start=0, end=10, value=value)
    assert (slider._slider.start, slider._slider.end) == (0, 15)
    assert slider._slider.value == value
    assert slider.end == 10

    slider.end = 12
    assert slider._slider.end == 15
    assert slider._slider.value == value


@pytest.mark.parametrize(
    "editableslider,value,new_value,inner_bounds",
    [
        (EditableFloatSlider, 5.0, 15.0, (0, 15)),
        (EditableIntSlider, 5, -3, (-3, 10)),
        (EditableRangeSlider, (2.0, 5.0), (-3.0, 15.0), (-3, 15)),
    ],
)
def test_editable_slider_inner_bounds_widen_on_value_update(
    editableslider, value, new_value, inner_bounds
):
    slider = editableslider(start=0, end=10, value=value)
    slider.value = new_value
    assert (slider._slider.start, slider._slider.end) == inner_bounds
    assert slider._slider.value == new_value


@pytest.mark.parametrize(
    "editableslider,value,fixed_start,fixed_end,expected",
    [
        (EditableFloatSlider, 15.0, None, 8, 8.0),
        (EditableFloatSlider, -5.0, 2, None, 2.0),
        (EditableIntSlider, 15, None, 8, 8),
        (EditableRangeSlider, (-5.0, 15.0), 2, 8, (2.0, 8.0)),
        (EditableRangeSlider, (3.0, 15.0), None, 8, (3.0, 8.0)),
    ],
)
def test_editable_slider_fixed_bounds_clamp_value(
    editableslider, value, fixed_start, fixed_end, expected
):
    slider = editableslider(start=0, end=10, value=value)
    slider.param.update(fixed_start=fixed_start, fixed_end=fixed_end)
    assert slider.value == expected
    assert slider._slider.value == expected
    if isinstance(expected, tuple):
        assert all(isinstance(v, float) for v in slider.value)
    else:
        assert type(slider.value) is type(expected)

@pytest.mark.parametrize(
    "editableslider",
    [EditableFloatSlider, EditableIntSlider, EditableRangeSlider],
)
def test_editable_fixed_nosoftbounds_fixed_start_end(editableslider):
    start, end = 8, 9
    fixed_start, fixed_end = 5, 10

    slider = editableslider(
        fixed_start=fixed_start, fixed_end=fixed_end,
    )
    assert slider.start == fixed_start
    assert slider.end == fixed_end

    slider = editableslider(
        fixed_start=fixed_start, fixed_end=fixed_end,
        start=start, end=end,
    )
    assert slider.start == start
    assert slider.end == end


@pytest.mark.parametrize(
    "editableslider",
    [EditableFloatSlider, EditableIntSlider, EditableRangeSlider],
)
def test_editable_fixed_nosoftbounds_fixed_start(editableslider):
    start, _ = 8, 9
    fixed_start, _ = 5, 10
    step = 2

    slider = editableslider(fixed_start=fixed_start)
    assert slider.start == fixed_start
    assert slider.end == fixed_start + 1

    slider = editableslider(fixed_start=fixed_start, step=step)
    assert slider.start == fixed_start
    assert slider.end == fixed_start + step

    slider = editableslider(fixed_start=fixed_start, start=start)
    assert slider.start == start
    assert slider.end == start + 1

    slider = editableslider(fixed_start=fixed_start, start=start, step=step)
    assert slider.start == start
    assert slider.end == start + step



@pytest.mark.parametrize(
    "editableslider",
    [EditableFloatSlider, EditableIntSlider, EditableRangeSlider],
)
def test_editable_fixed_nosoftbounds_fixed_end(editableslider):
    _, end = 8, 9
    _, fixed_end = 5, 10
    step = 2
    slider = editableslider(fixed_end=fixed_end)
    assert slider.start == fixed_end - 1
    assert slider.end == fixed_end

    slider = editableslider(fixed_end=fixed_end, step=step)
    assert slider.start == fixed_end - step
    assert slider.end == fixed_end

    slider = editableslider(fixed_end=fixed_end, end=end)
    assert slider.start == end - 1
    assert slider.end == end

    slider = editableslider(fixed_end=fixed_end, end=end, step=step)
    assert slider.start == end - step
    assert slider.end == end


def test_date_range_slider_start_end_explicit_conversion(document, comm):
    min_val = pd.Timestamp('2024-04-03 12:43:00+0200')
    max_val = pd.Timestamp('2024-04-29 15:30:00+0200')

    date_slider = DateRangeSlider(
        label='Dates',
        start=min_val,
        end=max_val,
        value=(min_val, max_val),
    )
    widget = date_slider.get_root(document, comm=comm)

    import datetime as dt

    expected_start_ms = min_val.replace(tzinfo=dt.timezone.utc).timestamp() * 1000
    expected_end_ms = max_val.replace(tzinfo=dt.timezone.utc).timestamp() * 1000

    assert widget.start == expected_start_ms
    assert widget.end == expected_end_ms
    assert widget.start == widget.value[0]
    assert widget.end == widget.value[1]


@pytest.mark.parametrize('widget, initial, new', [
    (FloatSlider, 0.1, 0.4),
    (IntSlider, 1, 4),
    (RangeSlider, (0, 1), (2, 3)),
])
def test_slider_value_throttled_follows_programmatic_value(widget, initial, new):
    # Assigning value from Python is not a drag, so there is nothing to
    # throttle and value_throttled must follow, the way __init__ already
    # seeds it. See https://github.com/holoviz/panel/issues/2675.
    slider = widget(start=0, end=10, value=initial)
    assert slider.value_throttled == initial

    slider.value = new
    assert slider.value_throttled == new


def test_slider_value_throttled_notifies_watchers():
    # A callback bound to value_throttled never fired on a programmatic set.
    seen = []
    slider = IntSlider(start=0, end=10, value=0)
    slider.param.watch(lambda event: seen.append(event.new), 'value_throttled')

    slider.value = 7

    assert seen == [7]


def test_slider_value_throttled_not_updated_while_dragging(document, comm):
    # The frontend sends `value` during a drag and `value_throttled` on
    # release. Only the release may move value_throttled, otherwise the
    # parameter would lose its purpose.
    slider = FloatSlider(start=0, end=10, value=0)
    slider.get_root(document, comm=comm)

    slider._process_events({'value': 4.0})
    assert slider.value == 4.0
    assert slider.value_throttled == 0

    slider._process_events({'value_throttled': 4.0})
    assert slider.value_throttled == 4.0


@pytest.mark.parametrize('widget, kwargs, new', [
    (Player, dict(start=0, end=10, value=1), 4),
    (DiscretePlayer, dict(options=[1, 2, 3], value=1), 3),
    (IntInput, dict(value=1), 7),
    (FloatInput, dict(value=1.0), 7.0),
])
def test_non_slider_value_throttled_follows_programmatic_value(widget, kwargs, new):
    # PlayerBase and _SpinnerBase seed value_throttled from value in __init__ the
    # same way _SliderBase does, so they had the same stale-forever bug. The sync
    # lives on Widget so every family that declares value_throttled gets it.
    w = widget(**kwargs)
    w.value = new
    assert w.value_throttled == new


@pytest.mark.parametrize('widget, kwargs, new', [
    (DiscreteSlider, dict(options=[1, 2, 3, 4, 5], value=1), 4),
    (EditableFloatSlider, dict(start=0, end=10, value=1.0), 7.0),
    (EditableIntSlider, dict(start=0, end=10, value=1), 7),
    (EditableRangeSlider, dict(start=0, end=10, value=(1.0, 2.0)), (3.0, 4.0)),
])
def test_composite_slider_value_throttled_follows_programmatic_value(widget, kwargs, new):
    # CompositeWidget subclasses relay value_throttled from their sub-widgets
    # rather than deriving it generically, but a programmatic set of `value`
    # must still be reflected in `value_throttled` immediately.
    w = widget(**kwargs)
    w.value = new
    assert w.value_throttled == new


@pytest.mark.parametrize('widget, kwargs, drag_value, released_value', [
    (DiscreteSlider, dict(options=[1, 2, 3, 4, 5], value=1), 3, 4),
    (EditableFloatSlider, dict(start=0, end=10, value=1.0), 5.0, 5.0),
    (EditableIntSlider, dict(start=0, end=10, value=1), 5, 5),
])
def test_composite_slider_value_throttled_not_updated_while_dragging(
    widget, kwargs, drag_value, released_value
):
    # Dragging the inner slider must not leak into the composite's own
    # `value_throttled` until the drag is released, otherwise composite
    # widgets like DiscreteSlider lose the point of the parameter for
    # exactly the callbacks (e.g. DynamicMap redraws) it exists to protect.
    w = widget(**kwargs)
    initial_throttled = w.value_throttled

    w._slider._process_events({'value': drag_value})
    assert w.value_throttled == initial_throttled

    w._slider._process_events({'value_throttled': drag_value})
    assert w.value_throttled == released_value


def test_editable_range_slider_value_throttled_not_updated_while_dragging():
    w = EditableRangeSlider(start=0, end=10, value=(1.0, 2.0))

    w._slider._process_events({'value': (1.0, 5.0)})
    assert w.value == (1.0, 5.0)
    assert w.value_throttled == (1.0, 2.0)

    w._slider._process_events({'value_throttled': (1.0, 5.0)})
    assert w.value_throttled == (1.0, 5.0)


@pytest.mark.parametrize('widget, kwargs, sub_widget, drag_value, released_value, updated_value', [
    (EditableFloatSlider, dict(start=0, end=10, value=1.0), '_value_edit', 3.0, 3.0, 3.0),
    (EditableRangeSlider, dict(start=0, end=10, value=(1.0, 5.0)), '_start_edit', 2.0, 2.0, (2.0, 5.0)),
])
def test_editable_slider_value_throttled_not_updated_while_dragging_edit(
    widget, kwargs, sub_widget, drag_value, released_value, updated_value
):
    # Dragging the numeric slider reflects `value` down into the text-input
    # sub-widget for display, and vice versa; that reflection must not be
    # mistaken by the *other* sub-widget for a fresh user-driven set of its
    # own value, which would corrupt the composite's `value_throttled`.
    w = widget(**kwargs)
    initial_throttled = w.value_throttled
    edit = getattr(w, sub_widget)

    edit._process_events({'value': drag_value})
    assert w.value_throttled == initial_throttled

    edit._process_events({'value_throttled': released_value})
    assert w.value_throttled == updated_value


def test_editable_float_slider_default_input_format(document, comm):
    slider = EditableFloatSlider(start=0, end=1, value=0.10000000001)

    assert slider._value_edit.format == '0.0[0000]'
    assert slider.format is None
    assert slider.value == 0.10000000001

    slider.step = 0.0000001
    assert slider._value_edit.format == '0.0[000000]'

    slider.format = '0.00'
    assert slider._value_edit.format == '0.00'


def test_editable_float_slider_explicit_input_format():
    slider = EditableFloatSlider(start=0, end=1, format='1[.]000')

    assert slider._value_edit.format == '1[.]000'
