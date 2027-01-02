import asyncio
import copy
import datetime as dt
import gc
import random
import string
import threading
import time
import warnings
import weakref

from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import param
import pytest

from bokeh.document import Document
from bokeh.models import LinearColorMapper
from bokeh.models.widgets.tables import (
    AvgAggregator, BooleanFormatter, CellEditor, DataCube, DateFormatter,
    HTMLTemplateFormatter, IntEditor, MinAggregator, NumberEditor,
    NumberFormatter, SelectEditor, StringFormatter, SumAggregator,
)
from bokeh.transform import transform
from packaging.version import Version

from panel.depends import bind
from panel.io.state import set_curdoc, state
from panel.models.tabulator import (
    CellClickEvent, SelectionEvent, TableEditEvent,
)
from panel.pane import Str
from panel.tests.util import (
    async_wait_until, mpl_available, serve_and_request, wait_until,
)
from panel.widgets import (
    Button, IntSlider, MultiChoice, Select, TextInput,
)
from panel.widgets.tables import DataFrame, Tabulator, _values_equal

pd_old = pytest.mark.skipif(Version(pd.__version__) < Version('1.3'),
                            reason="Requires latest pandas")

pytestmark = pytest.mark.filterwarnings(
    "ignore:'DataFrame' is deprecated:panel.util.warnings.PanelDeprecationWarning"
)


def makeMixedDataFrame():
    data = {
        "A": [0.0, 1.0, 2.0, 3.0, 4.0],
        "B": [0.0, 1.0, 0.0, 1.0, 0.0],
        "C": ["foo1", "foo2", "foo3", "foo4", "foo5"],
        "D": pd.bdate_range("1/1/2009", periods=5).astype("datetime64[ns]"),
    }
    return pd.DataFrame(data)


# pytest.warns re-emits unmatched warnings without their module, so the
# module-scoped filter for Bokeh's reset_index(inplace=True) does not apply.
@pytest.mark.filterwarnings("ignore:The inplace keyword in DataFrame.reset_index is deprecated")
def test_dataframe_widget_is_deprecated(dataframe):
    from panel.util.warnings import PanelDeprecationWarning

    with pytest.warns(PanelDeprecationWarning, match="use 'Tabulator' instead"):
        DataFrame(dataframe)


def test_dataframe_widget(dataframe, document, comm):

    table = DataFrame(dataframe)

    model = table.get_root(document, comm)

    index_col, int_col, float_col, str_col = model.columns

    assert index_col.title == 'index'
    assert isinstance(index_col.formatter, NumberFormatter)
    assert isinstance(index_col.editor, CellEditor)

    assert int_col.title == 'int'
    assert isinstance(int_col.formatter, NumberFormatter)
    assert isinstance(int_col.editor, IntEditor)

    assert float_col.title == 'float'
    assert isinstance(float_col.formatter, NumberFormatter)
    assert isinstance(float_col.editor, NumberEditor)

    assert str_col.title == 'str'
    assert isinstance(float_col.formatter, StringFormatter)
    assert isinstance(float_col.editor, NumberEditor)


def test_dataframe_widget_no_show_index(dataframe, document, comm):
    table = DataFrame(dataframe, show_index=False)

    model = table.get_root(document, comm)

    assert len(model.columns) == 3
    int_col, float_col, str_col = model.columns
    assert int_col.title == 'int'
    assert float_col.title == 'float'
    assert str_col.title == 'str'

    table.show_index = True

    assert len(model.columns) == 4
    index_col, int_col, float_col, str_col = model.columns
    assert index_col.title == 'index'
    assert int_col.title == 'int'
    assert float_col.title == 'float'
    assert str_col.title == 'str'


def test_dataframe_widget_datetimes(document, comm):
    df = pd.DataFrame({'int': [1, 2, 3]}, index=pd.date_range('2000-01-01', periods=3))
    table = DataFrame(df)

    model = table.get_root(document, comm)

    dt_col, _ = model.columns

    assert dt_col.title == 'index'
    assert isinstance(dt_col.formatter, DateFormatter)
    assert isinstance(dt_col.editor, CellEditor)


def test_dataframe_editors(dataframe, document, comm):
    editor = SelectEditor(options=['A', 'B', 'C'])
    table = DataFrame(dataframe, editors={'str': editor})
    model = table.get_root(document, comm)

    model_editor = model.columns[-1].editor
    assert isinstance(model_editor, SelectEditor) is not editor
    assert isinstance(model_editor, SelectEditor)
    assert model_editor.options == ['A', 'B', 'C']


def test_dataframe_formatter(dataframe, document, comm):
    formatter = NumberFormatter(format='0.0000')
    table = DataFrame(dataframe, formatters={'float': formatter})
    model = table.get_root(document, comm)
    model_formatter = model.columns[2].formatter
    assert model_formatter is not formatter
    assert isinstance(model_formatter, NumberFormatter)
    assert model_formatter.format == formatter.format


def test_dataframe_triggers(dataframe):
    events = []

    def increment(event, events=events):
        events.append(event)

    table = DataFrame(dataframe)
    table.param.watch(increment, 'value')
    table._process_events({'data': {'str': ['C', 'B', 'A']}})
    assert len(events) == 1


def test_dataframe_does_not_trigger(dataframe):
    events = []

    def increment(event, events=events):
        events.append(event)

    table = DataFrame(dataframe)
    table.param.watch(increment, 'value')
    table._process_events({'data': {'str': ['A', 'B', 'C']}})
    assert len(events) == 0


def test_dataframe_selected_dataframe(dataframe):
    table = DataFrame(dataframe, selection=[0, 2])
    pd.testing.assert_frame_equal(table.selected_dataframe, dataframe.iloc[[0, 2]])


def test_dataframe_process_selection_event(dataframe):
    table = DataFrame(dataframe, selection=[0, 2])
    table._process_events({'indices': [0, 2]})
    pd.testing.assert_frame_equal(table.selected_dataframe, dataframe.iloc[[0, 2]])


def test_dataframe_process_data_event(dataframe):
    df = dataframe.copy()

    table = DataFrame(dataframe, selection=[0, 2])
    table._process_events({'data': {'int': [5, 7, 9]}})
    df['int'] = [5, 7, 9]
    pd.testing.assert_frame_equal(table.value, df)

    table._process_events({'data': {'int': {1: 3, 2: 4, 0: 1}}})
    df['int'] = [1, 3, 4]
    pd.testing.assert_frame_equal(table.value, df)


@pytest.mark.parametrize('pagination', [None, 'local', 'remote'])
def test_tabulator_process_data_ignores_stale_length(dataframe, pagination):
    table = Tabulator(dataframe.copy(), pagination=pagination)
    table._process_events({'data': {'int': [5, 7, 9, 11]}})
    pd.testing.assert_frame_equal(table.value, dataframe)


@pytest.mark.parametrize('method, arg', [
    ('stream', {'int': [4], 'float': [4.0], 'str': ['D']}),
    ('patch', {'int': [(1, 5)]}),
])
def test_tabulator_stream_patch_does_not_echo_as_edit(document, comm, dataframe, method, arg):
    table = Tabulator(dataframe.copy())
    table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    calls = []
    process_data = table._process_data

    def traced(data):
        calls.append(data)
        process_data(data)

    table._process_data = traced  # type: ignore[method-assign]

    getattr(table, method)(arg)

    assert calls == []
    assert edits == []


@pytest.mark.parametrize('widget', [DataFrame, Tabulator])
def test_dataframe_process_data_no_unsync(dataframe, widget):
    df = dataframe.copy()

    table1 = widget(dataframe.copy())
    table2 = widget(table1.param.value.rx().copy())
    table1._process_events({'data': {'int': [5, 7, 9]}})
    df['int'] = [5, 7, 9]
    pd.testing.assert_frame_equal(table1.value, df)
    pd.testing.assert_frame_equal(table2.value, df)

    # Simulate edit to unsync
    table2._process_events({'data': {'int': [3, 2, 4]}})

    table1.value = dataframe.copy()
    pd.testing.assert_frame_equal(table2.value, dataframe)


@pytest.mark.parametrize('widget', [DataFrame, Tabulator])
@pytest.mark.parametrize('value', [{'A': [1, 2]}, [1, 2], pd.Series([1, 2]), 'hello', 42])
def test_table_rejects_non_dataframes(widget, value):
    with pytest.raises(ValueError, match=f"eager dataframe-like object .* not '{type(value).__name__}'"):
        widget(value)


@pytest.mark.parametrize('widget', [DataFrame, Tabulator])
def test_table_rejected_update_keeps_value(widget):
    df = pd.DataFrame({'A': [1, 2]})
    table = widget(df)
    with pytest.raises(ValueError, match="not 'Series'"):
        table.value = pd.Series([1, 2])
    assert table.value is df


def test_dataframe_duplicate_column_name(document, comm):
    df = pd.DataFrame([[1, 1], [2, 2]], columns=['col', 'col'])
    with pytest.raises(ValueError):
        table = DataFrame(df)

    df = pd.DataFrame([[1, 1], [2, 2]], columns=['a', 'b'])
    table = DataFrame(df)
    with pytest.raises(ValueError):
        table.value = table.value.rename(columns={'a': 'b'})

    df = pd.DataFrame([[1, 1], [2, 2]], columns=['a', 'b'])
    table = DataFrame(df)
    table.get_root(document, comm)
    with pytest.raises(ValueError):
        table.value = table.value.rename(columns={'a': 'b'})


@pytest.fixture
def df_agg():
    df = pd.DataFrame([
        ('Germany', 2020, 9, 2.4, 'A'),
        ('Germany', 2021, 3, 7.3, 'C'),
        ('Germany', 2022, 6, 3.1, 'B'),
        ('UK', 2020, 5, 8.0, 'A'),
        ('UK', 2021, 1, 3.9, 'B'),
        ('UK', 2022, 9, 2.2, 'A')
    ], columns=['Country', 'Year', 'Int', 'Float', 'Str']).set_index(['Country', 'Year'])
    return df


@pytest.mark.filterwarnings("ignore:DataCube is deprecated")
def test_hierarchical_index(document, comm, df_agg):
    table = DataFrame(value=df_agg, hierarchical=True,
                      aggregators={'Year': {'Int': 'sum', 'Float': 'mean'}})

    model = table.get_root(document, comm)
    assert isinstance(model, DataCube)
    assert len(model.grouping) == 1
    grouping = model.grouping[0]
    assert len(grouping.aggregators) == 2
    agg1, agg2 = grouping.aggregators
    assert agg1.field_ == 'Int'
    assert isinstance(agg1, SumAggregator)
    assert agg2.field_ == 'Float'
    assert isinstance(agg2, AvgAggregator)

    table.aggregators = {'Year': 'min'}

    agg1, agg2 = grouping.aggregators
    assert agg1.field_ == 'Int'
    assert isinstance(agg1, MinAggregator)
    assert agg2.field_ == 'Float'
    assert isinstance(agg2, MinAggregator)


def test_table_index_column(document, comm):
    df = pd.DataFrame({
        'int': [1, 2, 3],
        'float': [3.14, 6.28, 9.42],
        'index': ['A', 'B', 'C'],
    }, index=[1, 2, 3])
    table = DataFrame(value=df)

    model = table.get_root(document, comm=comm)

    assert np.array_equal(model.source.data['level_0'], np.array([1, 2, 3]))
    assert model.columns[0].field == 'level_0'
    assert model.columns[0].title == ''


def test_none_table(document, comm):
    table = DataFrame(value=None)
    assert table.indexes == []

    model = table.get_root(document, comm)

    assert model.source.data == {}


def test_tabulator_none_value(document, comm):
    table = Tabulator(value=None)
    assert table.indexes == []

    model = table.get_root(document, comm)

    assert model.source.data == {}
    assert model.columns == []


def test_tabulator_mixed_nat_datetime_serializes():
    from bokeh.core.json_encoder import serialize_json
    from bokeh.core.serialization import Serializer

    df = pd.DataFrame({"date": [pd.NaT, 12]})
    df["date"] = pd.to_datetime(df["date"]).dt.date

    table = Tabulator(df)
    _, data = table._get_data()

    ser = Serializer()
    payload = ser.encode(data)

    serialize_json(payload)


def test_tabulator_update_none_value(document, comm, df_mixed):
    table = Tabulator(value=df_mixed)

    model = table.get_root(document, comm)

    table.value = None

    assert model.source.data == {}
    assert model.columns == []


def test_tabulator_selection_resets():
    df = makeMixedDataFrame()
    table = Tabulator(df, selection=list(range(len(df))))

    for i in reversed(range(len(df))):
        table.value = df.iloc[:i]
        assert table.selection == list(range(i))


def test_tabulator_selectable_limit_keeps_selection(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(
        df, pagination="remote", page_size=4, selectable=3,
    )
    model = table.get_root(document, comm)

    def select(indices, selected=True, flush=False):
        table._process_event(SelectionEvent(model, indices, selected, flush))

    select([0], flush=True)
    assert table.selection == [0]
    select([1])
    assert table.selection == [0, 1]
    select([2])
    assert table.selection == [0, 1, 2]
    select([3])
    assert table.selection == [1, 2, 3]
    select([1], selected=False)
    assert table.selection == [2, 3]


def test_tabulator_selected_dataframe():
    df = makeMixedDataFrame()
    table = Tabulator(df, selection=[0, 2])

    pd.testing.assert_frame_equal(table.selected_dataframe, df.iloc[[0, 2]])


def test_tabulator_multi_index(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df.set_index(['A', 'C']))

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'A', 'sorter': 'number'},
        {'field': 'C'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]

    assert np.array_equal(model.source.data['A'], np.array([0., 1., 2., 3., 4.]))
    assert np.array_equal(model.source.data['C'], np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5']))


def test_tabulator_multi_index_hide_index(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df.set_index(['A', 'C']), show_index=False)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]


def test_tabulator_multi_index_remote_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df.set_index(['A', 'C']), pagination='remote', page_size=3)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'A', 'sorter': 'number'},
        {'field': 'C'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]

    assert np.array_equal(model.source.data['A'], np.array([0., 1., 2.]))
    assert np.array_equal(model.source.data['C'], np.array(['foo1', 'foo2', 'foo3']))


@pytest.mark.parametrize('pagination', [None, 'local', 'remote'])
@pytest.mark.parametrize('labels', [
    [('value', 'A'), ('value', 'B')],
    [('a_b', 'c'), ('a', 'b_c')],
    [(1, 2), (1, 3)],
])
def test_tabulator_flattened_multi_index_columns(document, comm, pagination, labels):
    columns = pd.MultiIndex.from_tuples(labels).to_flat_index()
    df = pd.DataFrame([[0, 1], [50, 51]], columns=columns)
    table = Tabulator(df, pagination=pagination)

    model = table.get_root(document, comm)

    first, second = model.columns[1:]
    assert model.configuration['columns'][1]['title'] == str(labels[0][0])
    assert first.title == str(labels[0][-1])
    assert list(model.source.data[first.field]) == [0, 50]
    assert list(model.source.data[second.field]) == [1, 51]


@pytest.mark.parametrize(('label', 'reserved'), [(('value', 'A'), 'value_A'), (('level', '0'), 'index')])
def test_tabulator_flattened_column_name_collision(document, comm, label, reserved):
    field = '_'.join(label)
    df = pd.DataFrame([[1, 2, 3, 4]], columns=[label, reserved, str(label), field + '_'])
    table = Tabulator(df, show_index=False)
    model = table.get_root(document, comm)

    assert [model.source.data[c.field][0] for c in model.columns] == [1, 2, 3, 4]
    assert [c.field for c in model.columns[1:]] == list(df.columns[1:])
    assert list(model.source.data['level_0' if reserved == 'index' else 'index']) == [0]

    table.value = df.iloc[:, :1]
    assert model.columns[0].field == field
    assert list(model.source.data[field]) == [1]


@pytest.mark.parametrize('page_size', [1, 2])
@pytest.mark.parametrize(('field', 'position'), [('normal', 1), ('value_A', 0)])
def test_tabulator_flattened_remote_patch(document, comm, page_size, field, position):
    df = pd.DataFrame([[1, 2], [3, 4], [5, 6]], columns=[('value', 'A'), 'normal'], index=[7, 9, 12])
    expected = df.copy()
    expected.iloc[0, position] = 99
    table = Tabulator(df, pagination='remote', page_size=page_size)
    model = table.get_root(document, comm)

    model.source.patch({field: [(0, 99)]})

    pd.testing.assert_frame_equal(df, expected)
    pd.testing.assert_frame_equal(table._processed, expected)


@pytest.mark.parametrize('timestamps', [False, True])
def test_tabulator_flattened_remote_patch_precision(document, comm, timestamps):
    values = (
        pd.date_range('2024-01-01', periods=3, tz='America/New_York') if timestamps
        else pd.array([2**60 + 1, 2, 3], dtype='Int64')
    )
    df = pd.DataFrame({'value': values, 'normal': [4, 5, 6]})
    df.columns = [('value', 'A'), 'normal']
    expected = df.copy()
    table = Tabulator(df, pagination='remote', page_size=2)
    model = table.get_root(document, comm)

    model.source.patch({'normal': [(0, 99)]})
    expected.iloc[0, 1] = 99
    pd.testing.assert_frame_equal(df, expected, check_exact=True)

    replacement = values[2].timestamp() * 1000 if timestamps else 42
    model.source.patch({'value_A': [(1, replacement)]})
    expected.iloc[1, 0] = values[2] if timestamps else 42
    pd.testing.assert_frame_equal(df, expected, check_exact=True)
    pd.testing.assert_frame_equal(table._processed, expected, check_exact=True)


@pytest.mark.filterwarnings("ignore:DataCube is deprecated")
def test_dataframe_widget_flattened_aggregator_fields(document, comm):
    df = pd.DataFrame(
        [[1, 2], [3, 4]], columns=[('value', 'A'), 'normal'],
        index=pd.MultiIndex.from_tuples([('a', 'x'), ('a', 'y')], names=['i', 'j'])
    )
    table = DataFrame(df, hierarchical=True, aggregators={'j': 'sum'})
    model = table.get_root(document, comm)

    fields = {agg.field_ for agg in model.grouping[0].aggregators}
    assert fields == {'value_A', 'normal'} <= set(model.source.data)


def test_tabulator_flattened_copy_keeps_field_names():
    df = pd.DataFrame([[1, 2]], columns=[('value', 'A'), 'value_A'])
    table = Tabulator(df)
    fields = dict(table._renamed_cols)

    copied = copy.copy(table)
    copied.value = pd.DataFrame({'x': [1]})

    assert table._field_name(('value', 'A')) == 'value_A_'
    assert table._renamed_cols == fields


def test_tabulator_flattened_remote_header_filter_patch(document, comm):
    df = pd.DataFrame([[1, 2], [3, 4], [5, 6]], columns=[('value', 'A'), 'normal'])
    expected = df.copy()
    table = Tabulator(df, pagination='remote', page_size=2, header_filters=True)
    model = table.get_root(document, comm)
    table.filters = [{'field': 'value_A', 'type': '=', 'value': 3}]
    assert len(table._processed) == 1
    assert list(model.source.data['normal']) == [4]

    model.source.patch({'normal': [(0, 99)]})
    expected.iloc[1, 1] = 99
    pd.testing.assert_frame_equal(df, expected)
    pd.testing.assert_frame_equal(table._processed, expected.iloc[[1]])


@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
def test_tabulator_flattened_remote_filtered_edit(document, comm, order):
    df = pd.DataFrame([[0, 1], [2, 3], [2, 4]], columns=[('value', 'A'), 'value_A'], index=[7, 9, 12])
    table = Tabulator(df, pagination='remote', page_size=2, header_filters=True)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    table.filters = [{'field': 'value_A_', 'type': '=', 'value': 2}]
    event = TableEditEvent(model, 'value_A_', 0, value=5, old=2)

    if order == 'event_first':
        table._process_event(event)
    model.source.patch({'value_A_': [(0, 5)]})
    assert list(table._filter_dataframe(df).index) == [9, 12]
    if order == 'patch_first':
        table._process_event(event)

    assert df[('value', 'A')].tolist() == [0, 5, 2]
    assert df['value_A'].tolist() == [1, 3, 4]
    assert list(table.current_view.index) == [9, 12]
    assert [(e.column, e.row, e.old, e.value) for e in edits] == [('value_A_', 1, 2, 5)]
    assert not table._pending_edits


@pytest.mark.parametrize('sort_column', ['sort_key', ('sort', 'key')])
@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
def test_tabulator_remote_edit_after_sort_key_change(document, comm, sort_column, order):
    df = pd.DataFrame([[0, 40], [1, 10], [2, 20]], columns=[sort_column, 'other'], index=[6, 7, 9])
    df['precise'] = pd.array([2**60 + i for i in range(3)], dtype='Int64')
    table = Tabulator(
        df, pagination='remote', page_size=1, page=2, sorters=[{'field': 'sort_key', 'dir': 'asc'}]
    )
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)

    # Editing the sort key does not reorder the client's current page.
    for field, old, new in [('sort_key', 1, 3), ('other', 10, 20)]:
        event = TableEditEvent(model, field, 0, value=new, old=old)
        if order == 'event_first':
            table._process_event(event)
        model.source.patch({field: [(0, new)]})
        if order == 'patch_first':
            table._process_event(event)

    assert list(model.source.data['index']) == [7]
    assert df[sort_column].tolist() == [0, 3, 2]
    assert df['other'].tolist() == [40, 20, 20]
    assert df['precise'].tolist() == [2**60, 2**60 + 1, 2**60 + 2]
    assert [(e.column, e.row, e.old, e.value) for e in edits] == [
        ('sort_key', 1, 1, 3), ('other', 1, 10, 20)
    ]
    assert not table._pending_edits


def test_tabulator_remote_edit_after_sort_key_change_keeps_precision(document, comm):
    df = pd.DataFrame({'key': [1, 2], 'n': pd.array([2**60 + 1, 2**60 + 2], dtype='Int64')})
    table = Tabulator(df, pagination='remote', page_size=2, sorters=[{'field': 'key', 'dir': 'asc'}])
    model = table.get_root(document, comm)

    model.source.patch({'key': [(0, 3)]})
    model.source.patch({'n': [(0, 56)]})

    assert df['n'].tolist() == [56, 2**60 + 2]


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
@pytest.mark.parametrize('row', [0, 1])
@pytest.mark.parametrize('kind', [dt.date, dt.datetime])
def test_tabulator_fill_missing_object_date(document, comm, pagination, order, row, kind):
    values = [kind(2024, 1, 1)] * 2
    values[row] = None
    df = pd.DataFrame({'date': pd.Series(values, dtype=object)})
    table = Tabulator(df, pagination=pagination, page_size=1, page=row + 1 if pagination else 1)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    position = 0 if pagination else row
    timestamp = 1704196800000  # 2024-01-02 12:00 UTC
    event = TableEditEvent(model, 'date', position, value=timestamp, old=None)

    if order == 'event_first':
        table._process_event(event)
    model.source.patch({'date': [(position, timestamp)]})
    if order == 'patch_first':
        table._process_event(event)

    expected = dt.datetime(2024, 1, 2, 12) if kind is dt.datetime else dt.date(2024, 1, 2)
    assert df['date'].iloc[row] == expected
    assert df['date'].iloc[1-row] == kind(2024, 1, 1)
    assert [(e.row, e.value) for e in edits] == [(row, expected)]
    assert type(edits[0].value) is type(df['date'].iloc[row]) is kind
    assert not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('hidden', [dt.date(2024, 1, 2), 'TBD'])
@pytest.mark.parametrize('column', ['other', 'when'])
@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
def test_tabulator_hidden_value_preserves_object_datetime(document, comm, pagination, hidden, column, order):
    original = dt.datetime(2024, 1, 1, 12, 34, 56, 123456)
    df = pd.DataFrame({'when': pd.Series([original, hidden], dtype=object), 'other': [30, 40], 'key': [1, 2]})
    table = Tabulator(df, pagination=pagination, page_size=1)
    if pagination is None:
        table.add_filter(1, 'key')
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    assert list(model.source.data['index']) == [0]
    old = model.source.data[column][0]
    new = 1704196800000 if column == 'when' else 33
    event = TableEditEvent(model, column, 0, value=new, old=old)

    if order == 'event_first':
        table._process_event(event)
    model.source.patch({column: [(0, new)]})
    if order == 'patch_first':
        table._process_event(event)

    expected = dt.datetime(2024, 1, 2, 12) if column == 'when' else original
    assert df['when'].tolist() == [expected, hidden]
    assert type(df['when'].iloc[0]) is dt.datetime
    assert table._processed['when'].dtype == object
    assert df['other'].tolist() == [30 if column == 'when' else 33, 40]
    assert [(e.column, e.row, e.old, e.value) for e in edits] == [
        (column, 0, original if column == 'when' else 30, expected if column == 'when' else 33)
    ]
    if column == 'when':
        assert type(edits[0].old) is type(edits[0].value) is dt.datetime
    assert not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('patch_first', [False, True])
@pytest.mark.parametrize('kind', ['number', 'date', 'datetime'])
def test_tabulator_clear_object_cell(document, comm, pagination, patch_first, kind):
    date = dt.date(2024, 1, 1)
    values = {
        'number': [42, date, 'TBD'],
        'datetime': [dt.datetime(2024, 1, 1, 12, 34, 56, 123456), date],
        'date': [date, None],
    }[kind]
    nrows = 2 if kind == 'number' else 1
    df = pd.DataFrame({'d': pd.Series(values, dtype=object), 'key': range(len(values))})
    df.index += 7
    editors = {'d': NumberEditor()} if kind == 'number' else {}
    table = Tabulator(df, pagination=pagination, page_size=nrows, editors=editors)
    if pagination is None:
        table.add_filter(list(range(nrows)), 'key')
    model = table.get_root(document, comm)
    events = []
    table.on_edit(events.append)
    event = TableEditEvent(model, 'd', 0, value=np.nan, old=model.source.data['d'][0])

    if not patch_first:
        table._process_event(event)
    model.source.patch({'d': [(0, np.nan)]})
    if patch_first:
        table._process_event(event)

    assert pd.isna(df['d'].iloc[0])
    assert df['d'].tolist()[1:] == values[1:]
    assert len(events) == 1 and pd.isna(events[0].value)
    assert events[0].old == values[0]
    if kind != 'number':
        assert type(events[0].old) is type(values[0])
    assert not table._pending_edits


def test_tabulator_flattened_remote_patch_second_page(document, comm):
    index = pd.date_range('2024-01-01', periods=3, tz='UTC')
    df = pd.DataFrame([[1], [2], [3]], columns=[('value', 'A')], index=index)
    expected = df.copy()
    expected.iloc[2, 0] = 99
    table = Tabulator(df, pagination='remote', page_size=2, page=2)
    model = table.get_root(document, comm)

    edits = []
    table.on_edit(edits.append)
    table._process_event(TableEditEvent(model, 'value_A', 0, value=99, old=3))
    assert not edits
    model.source.patch({'value_A': [(0, 99)]})

    pd.testing.assert_frame_equal(df, expected)
    pd.testing.assert_frame_equal(table._processed, expected)
    assert [(e.column, e.row, e.old, e.value) for e in edits] == [('value_A', 2, 3, 99)]
    assert table._pending_edits == {}


@pd_old
def test_tabulator_flattened_style_reset_index(document, comm):
    index = pd.MultiIndex.from_tuples([('x', 1)], names=['group', 'pos'])
    columns = pd.MultiIndex.from_tuples([('value', 'A')])
    table = Tabulator(pd.DataFrame([[1]], index=index, columns=columns))
    table.style.map(lambda v: 'color: red')

    model = table.get_root(document, comm)

    assert model.cell_styles['data'][0]['group_'] == [('color', 'red')]
    assert model.cell_styles['data'][0]['value_A'] == [('color', 'red')]


def test_tabulator_flattened_group_key(document, comm):
    index = pd.MultiIndex.from_tuples([('x', 1), ('y', 2)], names=['g_a', 'pos'])
    df = pd.DataFrame([[3], [4]], index=index, columns=[('g', 'a')])
    table = Tabulator(df, hierarchical=True)
    model = table.get_root(document, comm)

    assert list(model.source.data['g_a']) == ['x', 'y']
    assert list(model.source.data['g_a_']) == [3, 4]


def test_tabulator_flattened_row_position(document, comm):
    table = Tabulator(pd.DataFrame([[42]], columns=[('', 'index')]))
    model = table.get_root(document, comm)

    assert model.columns[-1].field == '_index_'
    assert list(model.source.data['_index_']) == [42]


def test_tabulator_flattened_replace_headers(document, comm):
    table = Tabulator(pd.DataFrame([[1, 2]], columns=[('g', 'a'), 'g_a']), show_index=False)
    model = table.get_root(document, comm)
    assert model.columns[0].title == 'a'

    table.value = pd.DataFrame([[3, 4]], columns=['g_a_', ('g', 'a')])

    assert [(c.field, c.title) for c in model.columns] == [('g_a_', 'g_a_'), ('g_a', 'a')]
    assert [model.source.data[c.field][0] for c in model.columns] == [3, 4]
    first, group = model.configuration['columns']
    assert first['field'] == 'g_a_'
    assert group['title'] == 'g'
    assert group['columns'][0]['field'] == 'g_a'


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('patch_first', [False, True])
@pytest.mark.parametrize('multi', [False, True])
def test_tabulator_missing_row_edit_key(document, comm, pagination, patch_first, multi):
    old = dt.datetime(2024, 1, 1, 12, 34, 56)
    df = pd.DataFrame({'d': pd.Series([old, old], dtype=object)})
    df.index = pd.Index([np.nan, 50.])
    if multi:
        df.index = pd.MultiIndex.from_arrays([['a', 'b'], df.index], names=['group', 'id'])
    table = Tabulator(df, pagination=pagination, page_size=1)
    model = table.get_root(document, comm)
    events = []
    table.on_edit(events.append)
    wire = model.source.data['d'][0]

    for value in [np.nan, wire] * 3:
        event = TableEditEvent(model, 'd', 0, value=value, old=model.source.data['d'][0])
        if not patch_first:
            table._process_event(event)
        model.source.patch({'d': [(0, value)]})
        if patch_first:
            table._process_event(event)
        assert not table._pending_edits
        assert not table._cleared_cells

    assert len(events) == 6
    assert all(e.old == old and pd.isna(e.value) for e in events[::2])
    assert all(pd.isna(e.old) and e.value == old for e in events[1::2])
    assert df['d'].tolist() == [old, old]


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('action', ['patch', 'rollover'])
def test_tabulator_cleared_cells_keep_only_pending_rows(document, comm, pagination, action):
    old = dt.datetime(2024, 1, 1, 12, 34, 56)
    df = pd.DataFrame({'d': pd.Series([old, old, old], dtype=object)})
    table = Tabulator(df, pagination=pagination, page_size=3)
    model = table.get_root(document, comm)
    wire = model.source.data['d'][1]
    events = []
    table.on_edit(events.append)
    model.source.patch({'d': [(0, np.nan), (1, np.nan)]})
    assert len(table._cleared_cells) == 2

    if action == 'patch':
        table.patch({'d': [(0, old)]})
    else:
        table.stream(df.iloc[-1:].copy(), rollover=3)

    assert list(table._cleared_cells) == [('d', 1)]
    row = 1 if action == 'patch' else 0
    table._process_event(TableEditEvent(model, 'd', row, value=np.nan, old=wire))
    assert len(events) == 1 and events[0].old == old
    assert not table._cleared_cells


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('label', [0., np.nan])
def test_tabulator_replace_discards_pending_edit(document, comm, pagination, label):
    df = pd.DataFrame({'n': [1, 2]}, index=[label, 1.])
    table = Tabulator(df, pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))
    assert table._pending_edits

    table.value = pd.DataFrame({'n': [4, 5]}, index=df.index)
    table._process_event(TableEditEvent(model, 'n', 1, old=5, value=6))
    model.source.patch({'n': [(1, 6)]})

    assert [(e.row, e.old, e.value) for e in edits] == [(1, 5, 6)]
    assert not table._pending_edits
    assert table.value['n'].tolist() == [4, 6]


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('drop', ['row', 'columns'])
def test_tabulator_pending_edits_after_label_removal(document, comm, pagination, drop):
    old = dt.datetime(2024, 1, 1)
    df = pd.DataFrame({'d': pd.Series([old, old], dtype=object), 'n': [1, 2], 'keep': [0, 1]})
    df.index = [10, 20]
    table = Tabulator(df, pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    model.source.patch({'d': [(0, np.nan)]})
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))
    assert table._cleared_cells and table._pending_edits

    if drop == 'row':
        df.index = [30, 20]
    else:
        del df['d']
        del df['n']
    table.param.trigger('value')

    if drop == 'row':
        new = dt.datetime(2024, 1, 2)
        table.patch({'d': [(20, new)]})
        assert df.at[20, 'd'] == new
        assert model.source.data['d'][1] == new.replace(tzinfo=dt.timezone.utc).timestamp() * 1000
    assert not table._cleared_cells and not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('index', ['plain', 'missing', 'multi'])
def test_tabulator_pending_edit_after_reorder(document, comm, pagination, index):
    df = pd.DataFrame({'n': [1, 2]}, index=[10, 20])
    if index == 'missing':
        df.index = [np.nan, 20.]
    elif index == 'multi':
        df.index = pd.MultiIndex.from_arrays([['a', 'b'], [np.nan, 20.]], names=['group', 'id'])
    table = Tabulator(df, pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))

    df.index = df.index[::-1]
    df['n'] = [2, 1]
    table.param.trigger('value')
    model.source.patch({'n': [(1, 3)]})

    assert [(e.row, e.old, e.value) for e in edits] == [(1, 1, 3)]
    assert df['n'].tolist() == [2, 3]
    assert not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('refresh', ['trigger', 'assign', 'other'])
def test_tabulator_pending_edit_survives_refresh(document, comm, pagination, refresh):
    df = pd.DataFrame({'n': [1, 2], 'm': [10, 20]})
    table = Tabulator(df, pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))

    if refresh == 'trigger':
        table.param.trigger('value')
    elif refresh == 'assign':
        table.value = df
    else:
        model.source.patch({'m': [(1, 21)]})
    model.source.patch({'n': [(0, 3)]})

    assert table.value['n'].tolist() == [3, 2]
    assert [(e.row, e.old, e.value) for e in edits] == [(0, 1, 3)]
    assert not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('patch_first', [False, True])
def test_tabulator_cleared_cell_refresh(document, comm, pagination, patch_first):
    old = dt.datetime(2024, 1, 1, 12, 34, 56)
    df = pd.DataFrame({'d': pd.Series([old, old], dtype=object)})
    table = Tabulator(df, pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    event = TableEditEvent(model, 'd', 0, old=model.source.data['d'][0], value=np.nan)
    if patch_first:
        model.source.patch({'d': [(0, np.nan)]})
        table.param.trigger('value')
        table._process_event(event)
    else:
        table._process_event(event)
        table.param.trigger('value')
        model.source.patch({'d': [(0, np.nan)]})

    assert len(edits) == 1
    assert edits[0].old == old and pd.isna(edits[0].value)
    assert pd.isna(table.value.at[0, 'd'])
    assert not table._pending_edits and not table._cleared_cells


@pytest.mark.parametrize('pagination', [None, 'remote'])
def test_tabulator_pending_edit_replaced_by_watcher(document, comm, pagination):
    table = Tabulator(pd.DataFrame({'n': [1, 2], 'm': [10, 20]}), pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))
    replacement = pd.DataFrame({'n': [4, 5], 'm': [40, 50]})

    def replace(event):
        if event.new is not replacement:
            table.value = replacement

    watcher = table.param.watch(replace, 'value')
    table._process_events({'data': {'m': [10, 21]}})
    table.param.unwatch(watcher)
    assert table.value is replacement
    assert not table._pending_edits

    table._process_event(TableEditEvent(model, 'n', 1, old=5, value=6))
    table._process_events({'data': {'n': [4, 6]}})
    assert [(e.row, e.old, e.value) for e in edits] == [(1, 5, 6)]
    assert table.value['n'].tolist() == [4, 6]


def test_tabulator_remap_initial_filters(document, comm):
    full = pd.DataFrame([['red', 'other']], columns=[('a_b', 'c'), 'a_b_c'])
    original = full.iloc[:, :1].copy()
    rule = {'field': 'a_b_c', 'type': '!=', 'value': 'red'}
    config = {'initialFilter': [rule]}
    table = Tabulator(original, configuration=config)
    model = table.get_root(document, comm)

    table.value = full
    assert model.configuration['initialFilter'] == [dict(rule, field='a_b_c_')]
    assert config == {'initialFilter': [{'field': 'a_b_c', 'type': '!=', 'value': 'red'}]}
    table.value = original
    assert model.configuration['initialFilter'] == [rule]
    table.value = full.iloc[:, 1:].copy()
    assert model.configuration['initialFilter'] == []


@pytest.mark.parametrize('pagination', [None, 'remote'])
def test_tabulator_filtered_rollover_edit_state(document, comm, pagination):
    old = dt.datetime(2024, 1, 1)
    df = pd.DataFrame({'d': pd.Series([old, old], dtype=object), 'n': [1, 2], 'visible': [1, 1]})
    table = Tabulator(df, pagination=pagination, page_size=2)
    table.add_filter(1, 'visible')
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(edits.append)
    model.source.patch({'d': [(0, np.nan), (1, np.nan)]})
    assert len(table._cleared_cells) == 2
    table._process_event(TableEditEvent(model, 'n', 0, old=1, value=3))
    table._process_event(TableEditEvent(model, 'n', 1, old=2, value=4))

    incoming = pd.DataFrame({'d': pd.Series([old], dtype=object), 'n': [5], 'visible': [0]})
    table.stream(incoming, reset_index=False, rollover=2)

    assert table.value.index.tolist() == [1, 0]
    assert list(table._cleared_cells) == [('d', 1)]
    assert list(table._pending_edits) == [('n', 1)]
    model.source.patch({'n': [(0, 4)]})
    assert [(e.row, e.old, e.value) for e in edits] == [(0, 2, 4)]
    assert not table._pending_edits


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('explicit', [False, True])
def test_tabulator_remap_header_filter_options(document, comm, pagination, explicit):
    df = pd.DataFrame([['red blue', 'other'], ['red', 'red blue']], columns=[('g', 'a'), 'g_a'])
    spec = {'type': 'input', 'func': 'keywords', 'matchAll': True, 'separator': '|'}
    headers = {'g_a': spec}
    table = Tabulator(df.iloc[:, :1], header_filters=headers, pagination=pagination)
    model = table.get_root(document, comm)
    table.filters = [{'field': 'g_a', 'type': 'keywords', 'value': 'red|blue'}]
    assert list(table.current_view.index) == [0]

    if explicit:
        table.param.update(value=df, header_filters={'g_a_': dict(spec, matchAll=False)})
    else:
        table.value = df

    assert headers == {'g_a': spec}
    assert table.header_filters == {'g_a_': dict(spec, matchAll=not explicit)}
    assert table.filters[0]['field'] == 'g_a_'
    assert list(table.current_view.index) == ([0, 1] if explicit else [0])
    group = next(col for col in model.configuration['columns'] if 'columns' in col)
    column = group['columns'][0]
    assert column['field'] == 'g_a_'
    assert column['headerFilterFuncParams'] == {'separator': '|', 'matchAll': not explicit}


def test_tabulator_clear_object_cell_delayed_event(document, comm):
    date = dt.datetime(2024, 1, 1, 12, 34, 56, 123456)
    df = pd.DataFrame({'d': pd.Series([date, None], dtype=object), 'n': [1, 2]})
    table = Tabulator(df, pagination='remote', page_size=1)
    model = table.get_root(document, comm)
    events = []
    table.on_edit(events.append)
    event = TableEditEvent(model, 'd', 0, value=np.nan, old=model.source.data['d'][0])

    model.source.patch({'d': [(0, np.nan)]})
    model.source.patch({'n': [(0, 3)]})
    table._process_event(event)

    assert len(events) == 1 and events[0].old == date
    assert pd.isna(df['d'].iloc[0]) and df['n'].iloc[0] == 3
    assert not table._cleared_cells


@pytest.mark.parametrize('pagination', [None, 'remote'])
@pytest.mark.parametrize('change', ['add', 'remove', 'reorder'])
def test_tabulator_remap_active_fields(document, comm, pagination, change):
    label, other = ('a_b', 'c'), ('a', 'b_c')
    df = pd.DataFrame([[1, 30], [2, 20], [3, 10]], columns=[label, other if change == 'reorder' else 'a_b_c'])
    single = df.iloc[:, :1].copy()
    table = Tabulator(single if change == 'add' else df, pagination=pagination, header_filters=True)
    model = table.get_root(document, comm)
    original = 'a_b_c_' if change == 'remove' else 'a_b_c'
    renamed = 'a_b_c' if change == 'remove' else 'a_b_c_'
    sorters = [{'field': original, 'dir': 'desc'}]
    filters = [{'field': original, 'type': '>', 'value': 1}]
    table.param.update(sorters=sorters, filters=filters)
    assert list(table.current_view.index) == [2, 1]

    table.value = {'add': df, 'remove': single, 'reorder': df.iloc[:, ::-1]}[change]

    assert sorters[0]['field'] == filters[0]['field'] == original
    assert table.sorters == model.sorters == [dict(sorters[0], field=renamed)]
    assert table.filters == model.filters == [dict(filters[0], field=renamed)]
    assert list(table.current_view.index) == [2, 1]
    if pagination == 'remote':
        assert list(model.source.data[renamed]) == [3, 2]


def test_tabulator_remap_drops_removed_field(document, comm):
    df = pd.DataFrame([[1, 20], [2, 10]], columns=[('g', 'a'), 'g_a'])
    table = Tabulator(df, pagination='remote', sorters=[{'field': 'g_a', 'dir': 'asc'}])
    model = table.get_root(document, comm)
    table.filters = [{'field': 'g_a', 'type': '>', 'value': 15}]

    table.value = df.iloc[:, :1]

    assert table.sorters == model.sorters == []
    assert table.filters == model.filters == []
    assert list(model.source.data['g_a']) == [1, 2]


def test_tabulator_remap_respects_explicit_fields(document, comm):
    df = pd.DataFrame([[1, 20], [2, 10]], columns=[('g', 'a'), 'g_a'])
    table = Tabulator(df.iloc[:, :1], pagination='remote', sorters=[{'field': 'g_a', 'dir': 'asc'}])
    model = table.get_root(document, comm)

    table.param.update(value=df, sorters=[{'field': 'g_a', 'dir': 'asc'}])

    assert table.sorters == model.sorters == [{'field': 'g_a', 'dir': 'asc'}]
    assert list(model.source.data['g_a']) == [10, 20]


def test_tabulator_multi_index_columns(document, comm):
    level_1 = ['A', 'A', 'A', 'B', 'B', 'B']
    level_2 = ['one', 'one', 'two', 'two', 'three', 'three']
    level_3 = ['X', 'Y', 'X', 'Y', 'X', 'Y']

    # Combine these into a MultiIndex
    multi_index = pd.MultiIndex.from_arrays([level_1, level_2, level_3], names=['Level 1', 'Level 2', 'Level 3'])

    # Create a DataFrame with this MultiIndex as columns
    df = pd.DataFrame(np.random.randn(4, 6), columns=multi_index)

    formatters = {('A', 'one', 'Y'): NumberFormatter(format='0.0000')}
    text_align = {('A', 'two', 'X'): 'left'}
    titles = {}
    widths = {}
    frozen_columns = []
    header_tooltips = {('A', 'one', 'Y'): 'Tooltips 1'}
    header_align = {('A', 'one', 'X'): 'left'}
    sortable = {('B', 'three', 'X'): False}
    title_formatters = {('B', 'three', 'Y'): {'type': 'star', 'stars': 5}}

    table = Tabulator(
        df,
        show_index=True,
        formatters=formatters,
        text_align=text_align,
        titles=titles,
        widths=widths,
        frozen_columns=frozen_columns,
        header_tooltips=header_tooltips,
        header_align=header_align,
        sortable=sortable,
        title_formatters=title_formatters,
    )

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number', 'headerSort': True},
        {
            'title': 'A',
            'columns': [
                {
                    'title': 'one',
                    'columns': [
                        {'field': 'A_one_X', 'sorter': 'number', 'headerHozAlign': 'left', 'headerSort': True},
                        {'field': 'A_one_Y', 'sorter': 'number', 'headerTooltip': 'Tooltips 1', 'headerSort': True},
                    ],
                },
                {'title': 'two', 'columns': [{'field': 'A_two_X', 'sorter': 'number', 'hozAlign': 'left', 'headerHozAlign': 'left', 'headerSort': True}]},
            ],
        },
        {
            'title': 'B',
            'columns': [
                {'title': 'two', 'columns': [{'field': 'B_two_Y', 'sorter': 'number', 'headerSort': True, 'headerHozAlign': 'right'}]},
                {
                    'title': 'three',
                    'columns': [
                        {'field': 'B_three_X', 'sorter': 'number', 'headerSort': False, 'headerHozAlign': 'right'},
                        {
                            'field': 'B_three_Y', 'sorter': 'number', 'titleFormatter': 'star',
                            'titleFormatterParams': {'stars': 5}, 'headerSort': True, 'headerHozAlign': 'right'
                        },
                    ],
                },
            ],
        },
    ]

    assert model.columns[2].field == 'A_one_Y'
    mformatter = model.columns[2].formatter
    assert mformatter['type'] == 'NumberFormatter'
    assert mformatter['format'] == '0.0000'

    for field in ("index", "A_one_X", "A_one_Y", "A_two_X", "B_two_Y", "B_three_X", "B_three_Y"):
        assert field in model.source.data


def test_tabulator_multi_index_columns_hide_index(document, comm):
    level_1 = ['A', 'A', 'A', 'B', 'B', 'B']
    level_2 = ['one', 'one', 'two', 'two', 'three', 'three']
    level_3 = ['X', 'Y', 'X', 'Y', 'X', 'Y']

    # Combine these into a MultiIndex
    multi_index = pd.MultiIndex.from_arrays([level_1, level_2, level_3], names=['Level 1', 'Level 2', 'Level 3'])

    # Create a DataFrame with this MultiIndex as columns
    df = pd.DataFrame(np.random.randn(4, 6), columns=multi_index)

    table = Tabulator(df, show_index=False)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'title': 'A', 'columns': [
            {'title': 'one', 'columns': [
                {'field': 'A_one_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'A_one_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'two', 'columns': [
                {'field': 'A_two_X', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]},
        {'title': 'B', 'columns': [
            {'title': 'two', 'columns': [
                {'field': 'B_two_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'three', 'columns': [
                {'field': 'B_three_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'B_three_Y', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]}
    ]
    for field in ("A_one_X", "A_one_Y", "A_two_X", "B_two_Y", "B_three_X", "B_three_Y"):
        assert field in model.source.data


def test_tabulator_multi_index_multi_index_columns(document, comm):
    level_1 = ['A', 'A', 'A', 'B', 'B', 'B']
    level_2 = ['one', 'one', 'two', 'two', 'three', 'three']
    level_3 = ['X', 'Y', 'X', 'Y', 'X', 'Y']

    # Combine these into a MultiIndex
    multi_columns = pd.MultiIndex.from_arrays([level_1, level_2, level_3], names=['Level 1', 'Level 2', 'Level 3'])

    # Create multiIndex
    numbers = [0, 1, 2]
    colors = ['green', 'purple']
    multi_index = pd.MultiIndex.from_product([numbers, colors], names=['number', 'color'])

    # Create a DataFrame with MultiIndex as columns and MultiIndex as index
    df = pd.DataFrame(np.random.randn(6, 6), index=multi_index, columns=multi_columns)

    table = Tabulator(
        df,
        show_index=True,
        titles={
            ("A",): "Title a",
            ("A", "two"): "Title two",
            ("A", "two", "X"): "New title",
        },
    )

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'number__', 'sorter': 'number'},
        {'field': 'color__'},
        {'title': 'Title a', 'columns': [
            {'title': 'one', 'columns': [
                {'field': 'A_one_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'A_one_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'Title two', 'columns': [
                {'field': 'A_two_X', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]},
        {'title': 'B', 'columns': [
            {'title': 'two', 'columns': [
                {'field': 'B_two_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'three', 'columns': [
                {'field': 'B_three_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'B_three_Y', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]}
    ]
    for field in ("number__", "color__", "A_one_X", "A_one_Y", "A_two_X", "B_two_Y", "B_three_X", "B_three_Y"):
        assert field in model.source.data

    assert(model.columns[4].field == "A_two_X")
    assert(model.columns[4].title == "New title")

def test_tabulator_multi_index_multi_index_columns_hide_index(document, comm):
    level_1 = ['A', 'A', 'A', 'B', 'B', 'B']
    level_2 = ['one', 'one', 'two', 'two', 'three', 'three']
    level_3 = ['X', 'Y', 'X', 'Y', 'X', 'Y']

    # Combine these into a MultiIndex
    multi_columns = pd.MultiIndex.from_arrays([level_1, level_2, level_3], names=['Level 1', 'Level 2', 'Level 3'])

    # Create multiIndex
    numbers = [0, 1, 2]
    colors = ['green', 'purple']
    multi_index = pd.MultiIndex.from_product([numbers, colors], names=['number', 'color'])

    # Create a DataFrame with MultiIndex as columns and MultiIndex as index
    df = pd.DataFrame(np.random.randn(6, 6), index=multi_index, columns=multi_columns)

    table = Tabulator(df, show_index=False)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'title': 'A', 'columns': [
            {'title': 'one', 'columns': [
                {'field': 'A_one_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'A_one_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'two', 'columns': [
                {'field': 'A_two_X', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]},
        {'title': 'B', 'columns': [
            {'title': 'two', 'columns': [
                {'field': 'B_two_Y', 'sorter': 'number', 'headerHozAlign': 'right'},
            ]},
            {'title': 'three', 'columns': [
                {'field': 'B_three_X', 'sorter': 'number', 'headerHozAlign': 'right'},
                {'field': 'B_three_Y', 'sorter': 'number', 'headerHozAlign': 'right'}
            ]},
        ]}
    ]
    for field in ("A_one_X", "A_one_Y", "A_two_X", "B_two_Y", "B_three_X", "B_three_Y"):
        assert field in model.source.data


def test_tabulator_expanded_content(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(df, expanded=[0, 1], row_content=lambda r: r.A)

    model = table.get_root(document, comm)

    assert len(model.children) == 2

    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"

    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;1.0&lt;/pre&gt;"

    table.expanded = [1, 2]

    assert 0 not in model.children

    assert 1 in model.children
    assert row1 is model.children[1]

    assert 2 in model.children
    row2 = model.children[2]
    assert row2.text == "&lt;pre&gt;2.0&lt;/pre&gt;"


def resolve_async_row_content_text(model, idx):
    if idx not in model.children:
        return False
    child = model.children[idx]
    if not getattr(child, "children", None):
        return False
    if not hasattr(child.children[0], "text"):
        return False
    return child.children[0].text


async def test_tabulator_expanded_content_async(document, comm):
    df = makeMixedDataFrame()

    async def row_content(row):
        return row.A

    table = Tabulator(df, expanded=[0], row_content=row_content)

    model = table.get_root(document, comm)

    await async_wait_until(lambda: resolve_async_row_content_text(model, 0) == "&lt;pre&gt;0.0&lt;/pre&gt;")
    assert len(model.children) == 1


async def test_tabulator_content_embed_async(document, comm):
    df = makeMixedDataFrame()

    async def row_content(row):
        return row.A

    table = Tabulator(df, embed_content=True, row_content=row_content)

    model = table.get_root(document, comm)

    assert len(model.children) == len(df)

    for i, r in df.iterrows():
        await async_wait_until(lambda i=i, r=r: resolve_async_row_content_text(model, i) == f"&lt;pre&gt;{r.A}&lt;/pre&gt;")

    async def row_content(row):
        return row.A + 1

    table.row_content = row_content

    for i, r in df.iterrows():
        await async_wait_until(lambda i=i, r=r: resolve_async_row_content_text(model, i) == f"&lt;pre&gt;{r.A+1}&lt;/pre&gt;")


def test_tabulator_remote_paginated_expanded_content(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(
        df, expanded=[0, 4], row_content=lambda r: r.A, pagination='remote', page_size=3
    )

    model = table.get_root(document, comm)

    assert len(model.children) == 1
    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"

    table.page = 2

    assert len(model.children) == 1
    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;4.0&lt;/pre&gt;"


def test_tabulator_remote_sorted_paginated_expanded_content(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(
        df, expanded=[0, 1], row_content=lambda r: r.A, pagination='remote', page_size=2,
        sorters = [{'field': 'A', 'sorter': 'number', 'dir': 'desc', 'headerHozAlign': 'right'}], page=3
    )

    model = table.get_root(document, comm)

    assert len(model.children) == 1
    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"

    table.page = 2

    assert len(model.children) == 1
    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;1.0&lt;/pre&gt;"

    table.expanded = [0, 1, 2]

    assert len(model.children) == 2
    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;2.0&lt;/pre&gt;"


def test_tabulator_filtered_expanded_content_remote_pagination(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(
        df,
        expanded=[0, 1, 2, 3],
        filters=[{'field': 'B', 'sorter': 'number', 'type': '=', 'value': '1.0', 'headerHozAlign': 'right'}],
        pagination='remote',
        row_content=lambda r: r.A,
    )

    model = table.get_root(document, comm)

    assert len(model.children) == 2

    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;1.0&lt;/pre&gt;"

    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;3.0&lt;/pre&gt;"

    model.expanded = [0]
    assert table.expanded == [1]

    table.filters = [{'field': 'B', 'sorter': 'number', 'type': '=', 'value': '0', 'headerHozAlign': 'right'}]

    assert not model.expanded
    assert table.expanded == [1]

    table.expanded = [0, 1]

    assert len(model.children) == 1

    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"


@pytest.mark.parametrize('pagination', ['local', None])
def test_tabulator_filtered_expanded_content(document, comm, pagination):
    df = makeMixedDataFrame()

    table = Tabulator(
        df,
        expanded=[0, 1, 2, 3],
        filters=[{'field': 'B', 'sorter': 'number', 'type': '=', 'value': '1.0', 'headerHozAlign': 'right'}],
        pagination=pagination,
        row_content=lambda r: r.A,
    )

    model = table.get_root(document, comm)

    assert len(model.children) == 4

    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"

    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;1.0&lt;/pre&gt;"

    assert 2 in model.children
    row2 = model.children[2]
    assert row2.text == "&lt;pre&gt;2.0&lt;/pre&gt;"

    assert 3 in model.children
    row3 = model.children[3]
    assert row3.text == "&lt;pre&gt;3.0&lt;/pre&gt;"

    model.expanded = [1]
    assert table.expanded == [1]

    table.filters = [{'field': 'B', 'sorter': 'number', 'type': '=', 'value': '0', 'headerHozAlign': 'right'}]

    assert model.expanded == [1]
    assert table.expanded == [1]

    table.expanded = [0, 1]

    assert len(model.children) == 2

    assert 0 in model.children
    row0 = model.children[0]
    assert row0.text == "&lt;pre&gt;0.0&lt;/pre&gt;"

    assert 1 in model.children
    row1 = model.children[1]
    assert row1.text == "&lt;pre&gt;1.0&lt;/pre&gt;"


def test_tabulator_index_column(document, comm):
    df = pd.DataFrame({
        'int': [1, 2, 3],
        'float': [3.14, 6.28, 9.42],
        'index': ['A', 'B', 'C'],
    }, index=[1, 2, 3])
    table = Tabulator(value=df)

    model = table.get_root(document, comm=comm)

    assert np.array_equal(model.source.data['level_0'], np.array([1, 2, 3]))
    assert model.columns[0].field == 'level_0'
    assert model.columns[0].title == ''


def test_tabulator_expanded_content_pagination(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(df, expanded=[0, 1], row_content=lambda r: r.A, pagination='remote', page_size=2)

    model = table.get_root(document, comm)

    assert len(model.children) == 2

    table.page = 2

    assert len(model.children) == 0


def test_tabulator_content_embed(document, comm):
    df = makeMixedDataFrame()

    table = Tabulator(df, embed_content=True, row_content=lambda r: r.A)

    model = table.get_root(document, comm)

    assert len(model.children) == len(df)

    for i, r in df.iterrows():
        assert i in model.children
        row = model.children[i]
        assert row.text  == f"&lt;pre&gt;{r.A}&lt;/pre&gt;"

    table.row_content = lambda r: r.A + 1

    for i, r in df.iterrows():
        assert i in model.children
        row = model.children[i]
        assert row.text  == f"&lt;pre&gt;{r.A+1}&lt;/pre&gt;"


def test_tabulator_content_embed_and_expand(document, comm):
    # https://github.com/holoviz/panel/issues/6200
    df = makeMixedDataFrame()

    calls = []
    def row_content(row):
        calls.append(row)
        return row.A

    table = Tabulator(df, embed_content=True, row_content=row_content)

    model = table.get_root(document, comm)

    assert len(calls) == len(df)

    assert len(model.children) == len(df)

    for i, r in df.iterrows():
        assert i in model.children
        row = model.children[i]
        assert row.text  == f"&lt;pre&gt;{r.A}&lt;/pre&gt;"

    # Expanding a row should not call row_content again in this context.
    table.expanded = [1]

    assert len(calls) == len(df)


@pytest.mark.parametrize('embed_content', [True, False])
@pytest.mark.parametrize('pagination,update,expanded', [
    ('remote', lambda t: t.param.update(page=2), [4]),
    ('remote', lambda t: t.param.update(page_size=5), [1, 4]),
    ('remote', lambda t: t.param.update(sorters=[{'field': 'A', 'dir': 'desc'}]), [4]),
    ('remote', lambda t: t.param.update(filters=[{'field': 'A', 'type': '>', 'value': 2}]), [4]),
    ('remote', lambda t: t.param.update(pagination=None), [1, 4]),
    ('remote', lambda t: t.param.update(value=pd.DataFrame({'A': range(10, 14)})), []),
    ('remote', lambda t: t.add_filter((4, 6), 'A'), [4]),
    ('remote', lambda t: t.stream({'A': [7, 8]}, follow=False), [1]),
    (None, lambda t: t.param.update(value=pd.DataFrame({'A': range(10, 14)})), []),
    (None, lambda t: t.add_filter((4, 6), 'A'), [4]),
    (None, lambda t: t.stream({'A': [7, 8]}), [1, 4]),
], ids=[
    'page', 'page_size', 'sorters', 'filters', 'pagination', 'value', 'add_filter',
    'stream', 'value-unpaginated', 'add_filter-unpaginated', 'stream-unpaginated',
])
def test_tabulator_row_content_matches_rows(document, comm, embed_content, pagination, update, expanded):
    table = Tabulator(
        pd.DataFrame({'A': range(7)}), row_content=lambda row: row.A, expanded=[1, 4],
        embed_content=embed_content, pagination=pagination, page_size=3
    )
    model = table.get_root(document, comm)

    update(table)

    rows = model.source.data['A']
    assert [rows[i] for i in model.expanded] == expanded
    assert {i: child.text for i, child in model.children.items()} == {
        i: f'&lt;pre&gt;{rows[i]}&lt;/pre&gt;'
        for i in (range(len(rows)) if embed_content else model.expanded)
    }


def test_tabulator_content_embed_enabled_after_render(document, comm):
    table = Tabulator(pd.DataFrame({'A': range(3)}), row_content=lambda row: row.A)
    model = table.get_root(document, comm)
    assert model.children == {}

    table.embed_content = True

    assert list(model.children) == [0, 1, 2]


@pytest.mark.parametrize('expanded', [[], [1]])
def test_tabulator_content_embed_renders_new_rows_once(document, comm, expanded):
    rendered = []
    def row_content(row):
        rendered.append(row.A)
        return row.A

    table = Tabulator(
        pd.DataFrame({'A': range(5)}), embed_content=True, row_content=row_content,
        expanded=expanded, pagination='remote', page_size=2
    )
    table.add_filter((1, 9), 'A')
    assert rendered == []

    table.get_root(document, comm)
    assert rendered == [1, 2]

    table.page_size = 3
    assert rendered == [1, 2, 3]

    rendered.clear()
    table.value = pd.DataFrame({'A': range(2, 8)})
    assert rendered == [2, 3, 4]


def test_tabulator_row_content_not_rendered_for_hidden_rows(document, comm):
    rendered = []
    def row_content(row):
        rendered.append(row.A)
        return row.A

    table = Tabulator(
        pd.DataFrame({'A': range(5)}), row_content=row_content,
        expanded=[0, 4], pagination='remote', page_size=3
    )
    table.get_root(document, comm)
    assert rendered == [0]

    table.page = 2
    assert rendered == [0, 4]


@pytest.mark.parametrize('embed_content', [True, False])
@pytest.mark.parametrize('params', [
    {'page': 2},
    {'value': pd.DataFrame({'A': range(6)})},
    {'row_content': lambda row: row.A},
], ids=['page', 'value', 'row_content'])
def test_tabulator_row_content_cleans_up_replaced_content(document, comm, embed_content, params):
    contents = []
    def row_content(row):
        contents.append(Str(row.A))
        return contents[-1]

    table = Tabulator(
        pd.DataFrame({'A': range(5)}), embed_content=embed_content, row_content=row_content,
        expanded=[0, 1, 2], pagination='remote', page_size=3
    )
    table.get_root(document, comm)
    old = contents[:]
    assert [len(content._models) for content in old] == [1, 1, 1]

    table.param.update(**params)

    assert [len(content._models) for content in old] == [0, 0, 0]


@pytest.mark.parametrize('embed_content', [True, False])
@pytest.mark.parametrize('stream', [pd.Series({'A': 5}), pd.DataFrame({'A': [5]})], ids=['series', 'frame'])
def test_tabulator_row_content_stream_rollover(document, comm, embed_content, stream):
    table = Tabulator(
        pd.DataFrame({'A': range(5)}), embed_content=embed_content,
        row_content=lambda row: row.A, expanded=[1, 4]
    )
    model = table.get_root(document, comm)
    expanded = []
    model.on_change('expanded', lambda attr, old, new: expanded.append(new))

    table.stream(stream, rollover=3)

    assert list(model.source.data['A']) == [3, 4, 5]
    assert expanded == [[1]]
    assert model.children[1].text == '&lt;pre&gt;4&lt;/pre&gt;'


@pytest.mark.parametrize('closing', ['removed', 'destroyed'])
def test_tabulator_row_content_skips_closing_view(closing, monkeypatch):
    table = Tabulator(
        pd.DataFrame({'A': range(2)}), embed_content=True, row_content=lambda row: row.A
    )
    doc = Document()
    first = table.get_root(doc)
    second = table.get_root(Document())
    if closing == 'removed':
        monkeypatch.delitem(state._views, first.ref['id'])
    else:
        monkeypatch.delattr(doc, '_roots')

    table.stream({'A': [2]})

    assert list(first.children) == [0, 1]
    assert list(second.children) == [0, 1, 2]


def test_tabulator_selected_and_filtered_dataframe(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, selection=list(range(len(df))))

    pd.testing.assert_frame_equal(table.selected_dataframe, df)

    table.add_filter('foo3', 'C')

    assert table.selection == list(range(5))

    pd.testing.assert_frame_equal(table.selected_dataframe, df[df["C"] == "foo3"])

    table.remove_filter('foo3')

    table.selection = [0, 1, 2]

    table.add_filter('foo3', 'C')

    assert table.selection == [0, 1, 2]


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_selection_indices_on_remote_paginated_and_filtered_data(document, comm, df_strings, pagination):
    tbl = Tabulator(
        df_strings,
        pagination=pagination,
        page_size=6,
        show_index=False,
        height=300,
        width=400
    )

    descr_filter = TextInput(label='descr')

    def contains_filter(df, pattern=None):
        if not pattern:
            return df
        return df[df.descr.str.contains(pattern, case=False)]

    filter_fn = param.bind(contains_filter, pattern=descr_filter)
    tbl.add_filter(filter_fn)

    model = tbl.get_root(document, comm)

    descr_filter.value = 'cut'

    pd.testing.assert_frame_equal(
        tbl.current_view, df_strings[df_strings.descr.str.contains('cut', case=False)]
    )

    model.source.selected.indices = [0, 2]

    assert tbl.selection == [3, 8]

    model.page_size = 2
    model.source.selected.indices = [1]

    assert tbl.selection == [7]


def test_tabulator_config_defaults(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'C'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]
    assert model.configuration['selectable'] == True

def test_tabulator_config_widths_percent(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, widths={'A': '22%', 'B': 100})

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'width': '22%', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'C'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]
    assert model.columns[2].width == 100

def test_tabulator_header_filters_config_boolean(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters=True)

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number', 'headerFilter': 'number', 'headerFilterPlaceholder': 'Filter by index...'},
        {'field': 'A', 'sorter': 'number', 'headerFilter': True, 'headerFilterPlaceholder': 'Filter by A...', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerFilter': True, 'headerFilterPlaceholder': 'Filter by B...', 'headerHozAlign': 'right'},
        {'field': 'C', 'headerFilter': True, 'headerFilterPlaceholder': 'Filter by C...'},
        {'field': 'D', 'headerFilter': False, 'sorter': 'timestamp', 'headerHozAlign': 'right'} # Datetime header filtering not supported
    ]

def test_tabulator_header_filters_placeholder_uses_title(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters=True, titles={'A': 'Alpha'})

    model = table.get_root(document, comm)

    columns = {col['field']: col for col in model.configuration['columns']}
    assert columns['A']['headerFilterPlaceholder'] == 'Filter by Alpha...'
    assert columns['B']['headerFilterPlaceholder'] == 'Filter by B...'


def test_tabulator_header_filters_dict_config_has_no_default_placeholder(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters={'A': {'type': 'input', 'func': 'like'}})

    model = table.get_root(document, comm)

    columns = {col['field']: col for col in model.configuration['columns']}
    assert 'headerFilterPlaceholder' not in columns['A']


def test_tabulator_header_filters_column_config_list(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters={'C': 'list'})

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'C', 'headerFilter': 'list', 'headerFilterParams': {'valuesLookup': True}, 'headerFilterFunc': 'like'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]
    assert model.configuration['selectable'] == True

@pytest.mark.parametrize('editor', ['select', 'autocomplete'])
def test_tabulator_header_filters_column_config_select_autocomplete_backwards_compat(document, comm, editor):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters={
        'C': editor,
        'D': {'type': editor, 'values': True, 'multiselect': True}
    })

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'C', 'headerFilter': 'list', 'headerFilterParams': {'valuesLookup': True}, 'headerFilterFunc': 'like'},
        {
            'field': 'D', 'headerFilter': 'list', 'headerFilterParams': {'valuesLookup': True, 'multiselect': True},
            'sorter': 'timestamp', 'headerFilterFunc': 'in', 'headerHozAlign': 'right'
        },
    ]
    assert model.configuration['selectable'] == True

def test_tabulator_header_filters_column_config_dict(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters={
        'C': {'type': 'list', 'valuesLookup': True, 'func': '!=', 'placeholder': 'Not equal'}
    })

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {
            'field': 'C',
            'headerFilter': 'list',
            'headerFilterParams': {'valuesLookup': True},
            'headerFilterFunc': '!=',
            'headerFilterPlaceholder': 'Not equal'
        },
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]
    assert model.configuration['selectable'] == True


def test_tabulator_keywords_match_all_filter_config(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters={
        'C': {
            'type': 'input',
            'func': 'keywords',
            'matchAll': True,
            'separator': ',',
        },
    })

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {
            'field': 'C',
            'headerFilter': 'input',
            'headerFilterFunc': 'keywords',
            'headerFilterFuncParams': {'matchAll': True, 'separator': ','},
        },
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]


@pytest.mark.parametrize('with_na', [False, True])
def test_tabulator_masked_int_column_clear_cell(document, comm, with_na):
    values = [1, pd.NA, 3, 4] if with_na else [1, 2, 3, 4]
    df = pd.DataFrame({'A': pd.array(values, dtype='Int64')})
    table = Tabulator(df)
    model = table.get_root(document, comm)

    assert model.source.data['A'].dtype.kind == 'f'

    new = np.array(model.source.data['A'], dtype='float64')
    new[2] = np.nan
    table._process_events({'data': {'A': new}})

    assert table.value['A'].dtype == pd.Int64Dtype()
    assert table.value['A'].iloc[2] is pd.NA
    assert table.value['A'].iloc[0] == 1


@pytest.mark.parametrize('with_na', [False, True])
def test_tabulator_masked_int_column_large_values_survive_other_edit(document, comm, with_na):
    big = 2**60 + 1
    df = pd.DataFrame({
        'A': pd.array([big, pd.NA if with_na else 2, 3], dtype='Int64'),
        'B': [1, 2, 3],
    })
    table = Tabulator(df)
    model = table.get_root(document, comm)

    table._process_events({'data': {
        'A': np.array(model.source.data['A'], dtype='float64'),
        'B': np.array([1, 5, 3]),
    }})

    assert table.value['B'].tolist() == [1, 5, 3]
    assert table.value['A'].iloc[0] == big
    assert table.value['A'].dtype == pd.Int64Dtype()


def test_tabulator_masked_int_column_edit_keeps_large_values(document, comm):
    big = 2**60 + 1
    df = pd.DataFrame({'A': pd.array([big, 2, 3], dtype='Int64')})
    table = Tabulator(df)
    model = table.get_root(document, comm)

    new = np.array(model.source.data['A'], dtype='float64')
    new[1] = 7
    table._process_events({'data': {'A': new}})

    assert table.value['A'].tolist() == [big, 7, 3]


def test_tabulator_editors_default(document, comm):
    df = pd.DataFrame({
        'int': [1, 2],
        'float': [3.14, 6.28],
        'str': ['A', 'B'],
        'date': [dt.date(2009, 1, 8), dt.date(2010, 1, 8)],
        'datetime': [dt.datetime(2009, 1, 8), dt.datetime(2010, 1, 8)],
        'bool': [True, False],
    })
    table = Tabulator(df)
    model = table.get_root(document, comm)
    assert model.columns[1].editor == {'type': 'IntEditor', 'step': 1}
    assert model.columns[2].editor == {'type': 'NumberEditor', 'step': 0.01}
    assert model.columns[3].editor == {'type': 'StringEditor', 'completions': []}
    assert model.columns[4].editor == {'type': 'DateEditor'}
    assert model.columns[5].editor == {'type': 'DateEditor'}
    assert model.columns[6].editor == {'type': 'CheckboxEditor'}


def test_tabulator_formatters_default(document, comm):
    df = pd.DataFrame({
        'int': [1, 2],
        'float': [3.14, 6.28],
        'str': ['A', 'B'],
        'date': [dt.date(2009, 1, 8), dt.date(2010, 1, 8)],
        'datetime': [dt.datetime(2009, 1, 8), dt.datetime(2010, 1, 8)],
    })
    table = Tabulator(df)
    model = table.get_root(document, comm)
    mformatter = model.columns[1].formatter
    assert mformatter['type'] == 'NumberFormatter'
    assert mformatter['text_align'] == {'value': 'right'}
    mformatter = model.columns[2].formatter
    assert mformatter['type'] == 'NumberFormatter'
    assert mformatter['format'] == '0,0.0[00000]'
    mformatter = model.columns[3].formatter
    assert mformatter['type'] == 'StringFormatter'
    assert mformatter['null_format'] == ''
    mformatter = model.columns[4].formatter
    assert mformatter['type'] == 'DateFormatter'
    assert mformatter['format'] == '%Y-%m-%d'
    mformatter = model.columns[5].formatter
    assert mformatter['type'] == 'DateFormatter'
    assert mformatter['format'] == '%Y-%m-%d %H:%M:%S'


def test_tabulator_config_formatter_string(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, formatters={'B': 'tickCross'})

    model = table.get_root(document, comm)

    assert model.configuration['columns'][2] == {'field': 'B', 'sorter': 'number', 'formatter': 'tickCross'}


def test_tabulator_config_formatter_dict(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, formatters={'B': {'type': 'tickCross', 'tristate': True}})

    model = table.get_root(document, comm)

    assert model.configuration['columns'][2] == {'field': 'B', 'sorter': 'number', 'formatter': 'tickCross', 'formatterParams': {'tristate': True}}


def test_tabulator_config_editor_string_backwards_compat(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, editors={'B': 'select'})

    model = table.get_root(document, comm)

    assert model.configuration['columns'][2] == {'field': 'B', 'sorter': 'number', 'editor': 'list', 'headerHozAlign': 'right'}


def test_tabulator_config_editor_string(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, editors={'B': 'list'})

    model = table.get_root(document, comm)

    assert model.configuration['columns'][2] == {'field': 'B', 'sorter': 'number', 'editor': 'list', 'headerHozAlign': 'right'}


def test_tabulator_config_editor_dict(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, editors={'B': {'type': 'list', 'valuesLookup': True}})

    model = table.get_root(document, comm)

    assert model.configuration['columns'][2] == {
        'field': 'B', 'sorter': 'number', 'editor': 'list', 'editorParams': {'valuesLookup': True}, 'headerHozAlign': 'right'
    }


def test_tabulator_bool_column_formatted_with_tick(document, comm):
    df = pd.DataFrame({'flag': [True, False], 'other': [False, True]})
    table = Tabulator(df, show_index=False, formatters={'other': BooleanFormatter()})

    model = table.get_root(document, comm)

    flag, other = model.configuration['columns']
    assert flag['formatter'] == 'tickCross'
    assert flag['formatterParams'] == {'crossElement': False}
    assert flag['hozAlign'] == 'center'
    assert 'formatter' not in other


def test_tabulator_bool_column_formatter_overrides_tick(document, comm):
    df = pd.DataFrame({'flag': [True, False], 'text': [True, False]})
    table = Tabulator(
        df, show_index=False, formatters={'flag': {'type': 'tickCross'}},
        text_align={'flag': 'left'},
        configuration={'columns': [{'field': 'text', 'formatter': 'plaintext'}]}
    )

    model = table.get_root(document, comm)

    flag, text = model.configuration['columns']
    assert flag['formatter'] == 'tickCross'
    assert flag['formatterParams'] == {}
    assert flag['hozAlign'] == 'left'
    assert text['formatter'] == 'plaintext'


def test_tabulator_placeholder_and_page_size_options(document, comm):
    table = Tabulator(
        pd.DataFrame({'a': []}), placeholder='No rows', pagination='local',
        page_size=10, page_size_options=[10, 25, 50]
    )

    model = table.get_root(document, comm)

    assert model.placeholder == 'No rows'
    assert model.page_size_options == [10, 25, 50]

    table.placeholder = 'Nothing here'
    table.page_size_options = [5, 10]

    assert model.placeholder == 'Nothing here'
    assert model.page_size_options == [5, 10]


def test_tabulator_page_size_options_must_be_positive():
    with pytest.raises(ValueError, match='at least 1'):
        Tabulator(pd.DataFrame({'a': [1]}), page_size_options=[0, 10])

    table = Tabulator(pd.DataFrame({'a': [1]}), page_size_options=[10])
    with pytest.raises(ValueError, match='at least 1'):
        table.page_size_options = [-5]
    assert table.page_size_options == [10]


def test_tabulator_remote_page_size_clamps_page(table_backend, document, comm):
    table = Tabulator(
        table_backend({'a': list(range(41))}), pagination='remote', page=5, page_size=10,
        selection=[40], expanded=[40], row_content=lambda row: str(row['a']),
    )
    model = table.get_root(document, comm)
    pages = []
    table.param.watch(lambda e: pages.append(e.new), 'page')

    table._process_events({'page_size': 25})

    assert table.page == model.page == model.max_page == 2
    assert pages == [2]
    assert table.param.page.bounds == (1, 2)
    assert list(model.source.data['a']) == list(range(25, 41))
    assert model.source.selected.indices == [15]
    assert model.expanded == [15]

    table.filters = [{'field': 'a', 'type': '<', 'value': 0}]
    assert table.page == model.page == model.max_page == 1
    assert table.param.page.bounds == (1, 1)
    assert len(model.source.data['a']) == 0


@pytest.mark.parametrize('widget', ['slider', 'multichoice'])
def test_tabulator_remote_filter_clamp_preserves_expanded(document, comm, widget):
    df = pd.DataFrame({'a': range(5), 'group': ['A', 'A', 'A', 'B', 'B']})
    table = Tabulator(
        df, pagination='remote', page=3, page_size=2,
        expanded=[2], row_content=lambda row: str(row['a']),
    )
    model = table.get_root(document, comm)
    if widget == 'slider':
        slider = IntSlider(start=0, end=5, value=5)
        table.add_filter(bind(lambda df, limit: df[df.a < limit], limit=slider))
        slider.value = 3
    else:
        choice = MultiChoice(options=['A', 'B'], value=['A', 'B'])
        table.add_filter(choice, 'group')
        choice.value = ['A']

    assert table.page == model.page == model.max_page == 2
    assert list(model.source.data['a']) == [2]
    assert table.expanded == [2]
    assert model.expanded == [0]
    assert list(model.children) == [0]


@pytest.mark.parametrize('pagination', ['remote', 'local', None])
def test_tabulator_filter_parameter_named_page(document, comm, pagination):
    class Filter(param.Parameterized):
        page = param.Integer(default=1)

    state = Filter()
    table = Tabulator(pd.DataFrame({'a': [1, 1, 2]}), pagination=pagination, page_size=1)
    table.add_filter(state.param.page, 'a')
    model = table.get_root(document, comm)
    if pagination == 'remote':
        table.page = 2
    assert model.source.data['a'][0] == 1

    state.page = 2

    assert list(model.source.data['a']) == [2]
    assert table.page == model.page == 1
    if pagination:
        assert model.max_page == 1


@pytest.mark.parametrize('expanded', [12, 40])
def test_tabulator_remote_shrink_clears_expanded_before_page_change(document, comm, expanded):
    rendered = []

    def row_content(row):
        rendered.append(row['a'])
        return str(row['a'])

    table = Tabulator(
        pd.DataFrame({'a': range(41)}), pagination='remote', page=5, page_size=10,
        expanded=[expanded], row_content=row_content,
    )
    model = table.get_root(document, comm)
    rendered.clear()
    table.value = pd.DataFrame({'a': range(15)})

    assert table.page == model.page == 2
    assert table.expanded == model.expanded == []
    assert model.children == {}
    assert rendered == []


@pytest.mark.parametrize('change', ['page_size', 'filters', 'value'])
def test_tabulator_remote_clamped_page_watcher(document, comm, change):
    table = Tabulator(pd.DataFrame({'a': range(41)}), pagination='remote', page=5, page_size=10)
    model = table.get_root(document, comm)
    pages = []

    def reset_page(event):
        pages.append(event.new)
        assert table.param.page.bounds == (1, 2)
        assert model.max_page == 2
        assert model.page == event.new
        assert model.row_count == (41 if change == 'page_size' else 15)
        start = (event.new - 1) * table.page_size
        rows = list(range(start, min(start + table.page_size, model.row_count)))
        assert list(table._data['a']) == list(model.source.data['a']) == rows
        if event.new == 2:
            table.page = 1

    table.param.watch(reset_page, 'page')
    if change == 'page_size':
        table.page_size = 25
    elif change == 'filters':
        table.filters = [{'field': 'a', 'type': '<', 'value': 15}]
    else:
        table.value = table.value.iloc[:15]

    assert pages == [2, 1]
    assert table.page == model.page == 1
    assert list(model.source.data['a']) == list(range(table.page_size))


@pytest.fixture
def table_patches(server_document, monkeypatch):
    doc = server_document
    doc.session_context.server_context.application_context.io_loop = None
    session = doc.session_context.session
    session._subscribed_connections = set()
    session._pending_writes = session._lock = None
    monkeypatch.setitem(state._connected, doc, True)
    monkeypatch.setitem(state._loaded, doc, True)
    patches = []

    def record(doc, connections, events):
        patches.append(list(events))

    monkeypatch.setattr('panel.io.document.write_events', record)
    return patches


@pytest.mark.parametrize('pagination,change', [
    ('remote', 'frontend'), ('remote', 'page'), ('remote', 'scheduled'), ('remote', 'page_size'),
    ('remote', 'add_filter'), ('remote', 'filters'), ('remote', 'sorters'),
    ('remote', 'value'), ('local', 'value'), (None, 'value'),
])
def test_tabulator_sends_content_with_data(server_document, table_patches, pagination, change, monkeypatch):
    table = Tabulator(
        pd.DataFrame({'a': range(4)}), embed_content=True, pagination=pagination, page_size=2,
        row_content=lambda row: Button(label=f'Row {row.a}'),
    )
    model = table.get_root(server_document)
    server_document.add_root(model)
    server_document.to_json()

    if change == 'frontend':
        table._process_events({'page': 2})
    elif change == 'page':
        table.page = 2
    elif change == 'scheduled':
        # A second session's event loop may drain its queue after each submission.
        monkeypatch.setattr('panel.io.document._schedule_locked', lambda doc, fn, *args: fn(*args))
        with set_curdoc(Document()):
            table.page = 2
    elif change == 'page_size':
        table.page_size = 3
    elif change == 'add_filter':
        table.add_filter([2, 3], 'a')
    elif change == 'filters':
        table.filters = [{'field': 'a', 'type': '>', 'value': 1}]
    elif change == 'sorters':
        table.sorters = [{'field': 'a', 'dir': 'desc'}]
    else:
        table.value = table.value.iloc[2:]

    updates = [{'data', 'children'} & {e.attr for e in patch} for patch in table_patches]
    assert [attrs for attrs in updates if attrs] == [{'data', 'children'}]
    labels = [child.label for child in model.children.values()]
    assert labels == [f'Row {a}' for a in model.source.data['a']]


@pytest.mark.parametrize('clamp', [False, True])
def test_tabulator_page_watcher_sends_progress(server_document, table_patches, clamp):
    table = Tabulator(
        pd.DataFrame({'a': range(4)}), embed_content=True, pagination='remote',
        page=2 if clamp else 1, page_size=2, row_content=lambda row: str(row.a),
    )
    status = TextInput()
    model = status.get_root(server_document)
    server_document.add_root(model)
    server_document.add_root(table.get_root(server_document))
    server_document.to_json()

    def sent_values():
        return [e.new for patch in table_patches for e in patch if e.model is model and e.attr == 'value']

    def update_status(event):
        status.value = 'Loading'
        assert sent_values() == ['Loading']
        status.value = 'Done'

    table.param.watch(update_status, 'page')
    table._process_events({'page_size': 4} if clamp else {'page': 2})

    assert sent_values() == ['Loading', 'Done']


def test_tabulator_remote_page_size_and_page(document, comm):
    table = Tabulator(pd.DataFrame({'a': range(41)}), pagination='remote', page=5, page_size=10)
    model = table.get_root(document, comm)
    table._process_events({'page_size': 25, 'page': 1})
    assert table.page == model.page == 1
    assert list(model.source.data['a']) == list(range(25))

    table._process_events({'page_size': 10, 'page': 5})
    assert table.page == model.page == model.max_page == 5
    assert list(model.source.data['a']) == [40]


def test_tabulator_remote_page_size_reset(document, comm):
    table = Tabulator(
        pd.DataFrame({'a': range(41)}), pagination='remote', page=2,
        page_size=10, initial_page_size=17,
    )
    model = table.get_root(document, comm)
    table.page_size = None

    assert model.page_size is None
    assert model.initial_page_size == 17
    assert model.max_page == 3
    assert list(model.source.data['a']) == list(range(17, 34))


def test_tabulator_invalid_remote_page_preserves_bounds(document, comm):
    table = Tabulator(pd.DataFrame({'a': range(41)}), pagination='remote', page_size=25)
    table.get_root(document, comm)
    with pytest.raises(ValueError, match='page'):
        table._process_events({'page': 6, 'page_size': 10})
    assert table.page_size == 25
    assert table.param.page.bounds == (1, 2)


def test_tabulator_page_size_from_frontend(document, comm):
    df = pd.DataFrame({'a': range(30)})
    table = Tabulator(df, pagination='remote', page_size=10, page_size_options=[10, 25])

    model = table.get_root(document, comm)
    assert model.max_page == 3

    table._process_events({'page_size': 25})

    assert table.page_size == 25
    assert model.max_page == 2
    assert len(model.source.data['a']) == 25


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_row_count(document, comm, pagination):
    df = pd.DataFrame({'a': range(30)})
    table = Tabulator(df, pagination=pagination, page_size=10)

    model = table.get_root(document, comm)
    assert model.row_count == 30

    table.add_filter(lambda df: df[df.a < 12])
    assert model.row_count == 12

    table.value = df.iloc[:5]
    assert model.row_count == 5


def test_tabulator_sortable_bool(dataframe, document, comm):
    table = Tabulator(dataframe, sortable=False)
    model = table.get_root(document, comm)
    assert not any(col['headerSort'] for col in model.configuration['columns'])


def test_tabulator_sortable_dict(dataframe, document, comm):
    table = Tabulator(dataframe, sortable={'int': False})
    model = table.get_root(document, comm)
    assert all(not col['headerSort'] if col['field'] == 'int' else col['headerSort']
               for col in model.configuration['columns'])


def test_tabulator_groups(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, groups={'Number': ['A', 'B'], 'Other': ['C', 'D']})

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'title': 'Number',
         'columns': [
            {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
            {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'}
        ]},
        {'title': 'Other',
         'columns': [
            {'field': 'C'},
            {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
        ]}
    ]


def test_tabulator_numeric_groups(document, comm):
    df = pd.DataFrame(np.random.rand(10, 3))
    table = Tabulator(df, groups={'Number': [0, 1]})

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number'},
        {'title': 'Number',
         'columns': [
            {'field': '0', 'sorter': 'number', 'headerHozAlign': 'right'},
            {'field': '1', 'sorter': 'number', 'headerHozAlign': 'right'}
        ]},
        {'field': '2', 'sorter': 'number', 'headerHozAlign': 'right'}
    ]


def test_tabulator_frozen_cols(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, frozen_columns=['index'])

    model = table.get_root(document, comm)

    assert model.configuration['columns'] == [
        {'field': 'index', 'sorter': 'number', 'frozen': True},
        {'field': 'A', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'B', 'sorter': 'number', 'headerHozAlign': 'right'},
        {'field': 'C'},
        {'field': 'D', 'sorter': 'timestamp', 'headerHozAlign': 'right'}
    ]


def test_tabulator_movable_columns(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, movable_columns=True)

    model = table.get_root(document, comm)

    assert model.movable_columns is True

    table.movable_columns = False

    assert model.movable_columns is False


def test_tabulator_frozen_rows(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, frozen_rows=[0, -1])

    model = table.get_root(document, comm)

    assert model.frozen_rows == [0, 4]

    table.frozen_rows = [1, -2]

    assert model.frozen_rows == [1, 3]


def test_tabulator_selectable_rows(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, selectable_rows=lambda df: list(df[df.A>2].index.values))

    model = table.get_root(document, comm)

    assert model.selectable_rows == [3, 4]


def test_tabulator_selectable_rows_nonallowed_selection_error(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, selectable_rows=lambda df: [0])

    model = table.get_root(document, comm)
    assert model.selectable_rows == [0]

    err_msg = (
        "Values in 'selection' must not have values "
        "which are not available with 'selectable_rows'."
    )

    # This is available with selectable rows
    table.selection = []
    assert table.selection == []
    table.selection = [0]
    assert table.selection == [0]

    # This is not and should raise the error
    with pytest.raises(ValueError, match=err_msg):
        table.selection = [1]
    assert table.selection == [0]
    with pytest.raises(ValueError, match=err_msg):
        table.selection = [0, 1]
    assert table.selection == [0]

    # No selectable_rows everything should work
    table = Tabulator(df)
    table.selection = []
    assert table.selection == []
    table.selection = [0]
    assert table.selection == [0]
    table.selection = [1]
    assert table.selection == [1]
    table.selection = [0, 1]
    assert table.selection == [0, 1]


def test_tabulator_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    model = table.get_root(document, comm)

    assert model.max_page == 3
    assert model.page_size == 2
    assert model.page == 1

    expected = {
        'index': np.array([0, 1]),
        'A': np.array([0, 1]),
        'B': np.array([0, 1]),
        'C': np.array(['foo1', 'foo2']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

    table.page = 2

    expected = {
        'index': np.array([2, 3]),
        'A': np.array([2, 3]),
        'B': np.array([0., 1.]),
        'C': np.array(['foo3', 'foo4']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

    table.page_size = 3
    table.page = 1

    assert model.max_page == 2

    expected = {
        'index': np.array([0, 1, 2]),
        'A': np.array([0, 1, 2]),
        'B': np.array([0, 1, 0]),
        'C': np.array(['foo1', 'foo2', 'foo3']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_pagination_selection(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    model = table.get_root(document, comm)

    table.selection = [2, 3]

    assert model.source.selected.indices == []

    table.page = 2

    assert model.source.selected.indices == [0, 1]

def test_tabulator_pagination_selectable_rows(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(
        df, pagination='remote', page_size=3,
        selectable_rows=lambda df: list(df.index.values[::2])
    )

    model = table.get_root(document, comm)

    assert model.selectable_rows == [0, 2]

    table.page = 2

    assert model.selectable_rows == [3]

@pd_old
def test_tabulator_styling(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    def high_red(value):
        return 'color: red' if value > 2 else 'color: black'

    table.style.map(high_red, subset=['A'])

    model = table.get_root(document, comm)

    assert model.cell_styles['data'] == {
        0: {'A': [('color', 'black')]},
        1: {'A': [('color', 'black')]},
        2: {'A': [('color', 'black')]},
        3: {'A': [('color', 'red')]},
        4: {'A': [('color', 'red')]}
    }

def test_tabulator_empty_table(document, comm):
    value_df = makeMixedDataFrame()
    empty_df = pd.DataFrame([], columns=value_df.columns)
    table = Tabulator(empty_df)

    table.get_root(document, comm)

    assert table.value.shape == empty_df.shape

    table.stream(value_df, follow=True)

    assert table.value.shape == value_df.shape

def test_tabulator_sorters_unnamed_index(document, comm):
    df = pd.DataFrame(np.random.rand(10, 4))
    assert df.columns.dtype == np.int64
    table = Tabulator(df)

    table.sorters = [{'field': 'index', 'sorter': 'number', 'dir': 'desc'}]
    res = table.current_view
    exp = df.sort_index(ascending=False)

    pd.testing.assert_frame_equal(res, exp)
    assert df.columns.dtype == np.int64
    assert df.index.name is None

def test_tabulator_sorters_int_name_column(document, comm):
    df = pd.DataFrame(np.random.rand(10, 4))
    assert df.columns.dtype == np.int64
    table = Tabulator(df)

    table.sorters = [{'field': '0', 'dir': 'desc'}]
    res = table.current_view
    exp = df.sort_values([0], ascending=False)

    pd.testing.assert_frame_equal(res, exp)
    assert df.columns.dtype == np.int64


@pytest.mark.parametrize('columns', [
    ['2027', '2028'],
    [2027, 2028],
    pd.MultiIndex.from_tuples([('a', '2027'), ('a', '2028')]),
], ids=['str', 'int', 'multi_index'])
def test_tabulator_edit_does_not_rebuild_columns(document, comm, columns):
    df = pd.DataFrame([[1.0, 3.0], [2.0, 4.0]], columns=columns)
    table = Tabulator(df)
    model = table.get_root(document, comm)
    column_ids = [c.id for c in model.columns]
    field = model.columns[1].field

    table._process_events({'data': {field: [5.0, 2.0]}})

    assert table.value.iloc[:, 0].tolist() == [5.0, 2.0]
    assert [c.id for c in model.columns] == column_ids


def test_tabulator_stream_series(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    stream_value = pd.Series({'A': 5, 'B': 1, 'C': 'foo6', 'D': dt.datetime(2009, 1, 8)})

    table.stream(stream_value)

    assert len(table.value) == 6

    expected = {
        'index': np.array([0, 1, 2, 3, 4, 5]),
        'A': np.array([0, 1, 2, 3, 4, 5]),
        'B': np.array([0, 1, 0, 1, 0, 1]),
        'C': np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5', 'foo6']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_stream_series_rollover(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    stream_value = pd.Series({'A': 5, 'B': 1, 'C': 'foo6', 'D': dt.datetime(2009, 1, 8)})

    table.stream(stream_value, rollover=5)

    assert len(table.value) == 5

    expected = {
        'index': np.array([1, 2, 3, 4, 5]),
        'A': np.array([1, 2, 3, 4, 5]),
        'B': np.array([1, 0, 1, 0, 1]),
        'C': np.array(['foo2', 'foo3', 'foo4', 'foo5', 'foo6']),
        'D': np.array(['2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_stream_df_rollover(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    stream_value = pd.DataFrame({'A': [5], 'B': [1], 'C': ['foo6'], 'D': [np.datetime64(dt.datetime(2009, 1, 8))]})

    table.stream(stream_value, rollover=5)

    assert len(table.value) == 5

    expected = {
        'index': np.array([1, 2, 3, 4, 5]),
        'A': np.array([1, 2, 3, 4, 5]),
        'B': np.array([1, 0, 1, 0, 1]),
        'C': np.array(['foo2', 'foo3', 'foo4', 'foo5', 'foo6']),
        'D': np.array(['2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_stream_dict_rollover(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    stream_value = {'A': [5], 'B': [1], 'C': ['foo6'], 'D': [dt.datetime(2009, 1, 8)]}

    table.stream(stream_value, rollover=5)

    assert len(table.value) == 5

    expected = {
        'index': np.array([1, 2, 3, 4, 5]),
        'A': np.array([1, 2, 3, 4, 5]),
        'B': np.array([1, 0, 1, 0, 1]),
        'C': np.array(['foo2', 'foo3', 'foo4', 'foo5', 'foo6']),
        'D': np.array(['2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_patch_scalars(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch({'A': [(0, 2), (4, 1)], 'C': [(0, 'foo0')]})

    expected = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_dataframe(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(pd.DataFrame({'A': [2, 1]}, index=[0, 4]))

    expected = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_dataframe_custom_index(document, comm):
    df = pd.DataFrame(dict(A=[1, 4, 2]), index=['foo1', 'foo2', 'foo3'])
    df_patch = pd.DataFrame(dict(A=[10]), index=['foo2'])

    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(df_patch)

    expected = {
        'index': np.array(['foo1', 'foo2', 'foo3']),
        'A': np.array([1, 10, 2]),
    }
    for col, values in model.source.data.items():
        expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_dataframe_custom_index_name(document, comm):
    df = pd.DataFrame(dict(A=[1, 4, 2]), index=['foo1', 'foo2', 'foo3'])
    df.index.name = 'foo'
    df_patch = pd.DataFrame(dict(A=[10]), index=['foo2'])
    df.index.name = 'foo'

    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(df_patch)

    expected = {
        'foo': np.array(['foo1', 'foo2', 'foo3']),
        'A': np.array([1, 10, 2]),
    }
    for col, values in model.source.data.items():
        expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'foo':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_complete_dataframe_custom_index(document, comm):
    df = makeMixedDataFrame()[['A', 'B', 'C']]
    df.index = [0, 1, 2, 3, 10]

    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(df)

    expected = {
        'index': np.array([0, 1, 2, 3, 10]),
        'A': np.array([0, 1, 2, 3, 4]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5']),
    }
    for col, values in model.source.data.items():
        expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_dataframe_custom_index_multiple_error(document, comm):
    df = pd.DataFrame(dict(A=[1, 4, 2]), index=['foo1', 'foo1', 'foo3'])
    # Copy to assert at the end that the original dataframe hasn't been touched
    original = df.copy()
    df_patch = pd.DataFrame(dict(A=[20, 10]), index=['foo1', 'foo1'])

    table = Tabulator(df)

    with pytest.raises(
        ValueError,
        match=r"Patching a table with duplicate index values is not supported\. Found this duplicate index: 'foo1'"
    ):
        table.patch(df_patch)

    pd.testing.assert_frame_equal(table.value, original)

def test_tabulator_patch_with_dataframe_not_as_index(document, comm):
    df = makeMixedDataFrame().sort_values('A', ascending=False)
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(pd.DataFrame({'A': [2, 1]}, index=[0, 4]), as_index=False)

    expected = {
        'index': np.array([4, 3, 2, 1, 0]),
        'A': np.array([2, 3, 2, 1, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo5', 'foo4', 'foo3', 'foo2', 'foo1']),
        'D': np.array(['2009-01-07T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-01T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_series(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch(pd.Series([2, 1], index=[0, 4], name='A'))

    expected = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_scalars_not_as_index(document, comm):
    df = makeMixedDataFrame().sort_values('A', ascending=False)
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch({'A': [(0, 2), (4, 1)], 'C': [(0, 'foo0')]}, as_index=False)

    expected = {
        'index': np.array([4, 3, 2, 1, 0]),
        'A': np.array([2, 3, 2, 1, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo0', 'foo4', 'foo3', 'foo2', 'foo1']),
        'D': np.array(['2009-01-07T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-01T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_filters(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, filters=[{'field': 'A', 'sorter': 'number', 'type': '>', 'value': '2', 'headerHozAlign': 'right'}])

    model = table.get_root(document, comm)

    table.patch({'A': [(0, 2), (4, 1)], 'C': [(0, 'foo0')]})

    expected_df = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    expected_src = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2., 1., 2., 3., 1.]),
        'B': np.array([0., 1., 0., 1., 0.]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected_src[col])
        if col != 'index':
            np.testing.assert_array_equal(
                table.value[col].values, expected_df[col]
            )

    table.filters = []

    for col, values in model.source.data.items():
        expected = expected_df[col]
        if col == 'D':
            expected = expected.astype(np.int64) / 10e5
        np.testing.assert_array_equal(values, expected)

def test_tabulator_patch_with_sorters(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, sorters=[{'field': 'A', 'sorter': 'number', 'dir': 'desc', 'headerHozAlign': 'right'}])

    model = table.get_root(document, comm)

    table.patch({'A': [(0, 2), (4, 1)], 'C': [(0, 'foo0')]})

    expected_df = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    expected_src = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2., 1., 2., 3., 1.]),
        'B': np.array([0., 1., 0., 1., 0.]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected_src[col])
        if col != 'index':
            np.testing.assert_array_equal(
                table.value[col].values, expected_df[col]
            )

def test_tabulator_patch_with_sorters_and_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(
        df, sorters=[{'field': 'A', 'sorter': 'number', 'dir': 'desc', 'headerHozAlign': 'right'}],
        pagination='remote', page_size=3, page=2
    )

    model = table.get_root(document, comm)

    table.patch({'A': [(0, 2), (4, 1)], 'C': [(0, 'foo0')]})

    expected_df = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([2, 1, 2, 3, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo0', 'foo2', 'foo3', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    expected_src = {
        'index': np.array([1, 4]),
        'A': np.array([1, 1]),
        'B': np.array([1, 0]),
        'C': np.array(['foo2', 'foo5']),
        'D': np.array(['2009-01-02T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected_src[col])
        if col != 'index':
            np.testing.assert_array_equal(
                table.value[col].values, expected_df[col]
            )

def test_tabulator_patch_ranges(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch({
        'A': [(slice(0, 5), [5, 4, 3, 2, 1])],
        'C': [(slice(0, 3), ['foo3', 'foo2', 'foo1'])]
    })

    expected = {
        'index': np.array([0, 1, 2, 3, 4]),
        'A': np.array([5, 4, 3, 2, 1]),
        'B': np.array([0, 1, 0, 1, 0]),
        'C': np.array(['foo3', 'foo2', 'foo1', 'foo4', 'foo5']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'D':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

def test_tabulator_patch_with_timestamp(document, comm):
    # https://github.com/holoviz/panel/issues/5555
    df = pd.DataFrame(dict(A=pd.to_datetime(['1980-01-01', '1980-01-02'])))
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch({'A': [(0, pd.Timestamp('2021-01-01'))]})

    expected = {
        'index': np.array([0, 1]),
        'A': np.array(['2021-01-01T00:00:00.000000000',
                       '1980-01-02T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }
    for col, values in model.source.data.items():
        if col == 'A':
            expected_array = expected[col].astype(np.int64) / 10e5
        else:
            expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        if col != 'index':
            np.testing.assert_array_equal(table.value[col].values, expected[col])

@pytest.mark.parametrize('patch_value', [
    dt.datetime(2021, 1, 1),
    pd.Timestamp('2021-01-01'),
    np.datetime64('2021-01-01T00:00:00'),
], ids=['datetime', 'Timestamp', 'datetime64'])
@pytest.mark.parametrize('form', ['dict', 'dataframe', 'series'])
def test_tabulator_patch_datetime_column(document, comm, patch_value, form):
    # https://github.com/holoviz/panel/issues/4144
    df = pd.DataFrame(dict(A=pd.to_datetime(['1980-01-01', '1980-01-02'])))
    table = Tabulator(df)

    model = table.get_root(document, comm)

    if form == 'dict':
        table.patch({'A': [(0, patch_value)]})
    elif form == 'dataframe':
        table.patch(pd.DataFrame({'A': [patch_value]}, index=[0]))
    else:
        table.patch(pd.Series([patch_value], index=[0], name='A', dtype=object))

    expected = np.array(['2021-01-01T00:00:00', '1980-01-02T00:00:00'], dtype='datetime64[ns]')
    np.testing.assert_array_equal(table.value['A'].values, expected)
    np.testing.assert_array_equal(model.source.data['A'], expected.astype(np.int64) / 10e5)

@pytest.mark.parametrize('form', ['dict', 'series'])
def test_tabulator_patch_tz_aware_datetime_column(document, comm, form):
    index = pd.to_datetime(['2021-01-01', '2022-01-01']).tz_localize('US/Eastern')
    table = Tabulator(pd.DataFrame(dict(A=index)))

    model = table.get_root(document, comm)

    new = pd.Timestamp('2016-02-01', tz='US/Eastern')
    if form == 'dict':
        table.patch({'A': [(0, new)]})
    else:
        table.patch(pd.Series([new], index=[0], name='A'))

    assert model.source.data['A'][0] == new.value / 1e6
    assert model.source.data['A'][1] == index[1].value / 1e6

@pytest.mark.parametrize('form', ['dict', 'series'])
def test_tabulator_patch_date_column(document, comm, form):
    df = pd.DataFrame(dict(A=[dt.date(2021, 1, 1), dt.date(2022, 1, 1)]))
    table = Tabulator(df)

    model = table.get_root(document, comm)

    if form == 'dict':
        table.patch({'A': [(0, dt.date(2016, 2, 1))]})
    else:
        table.patch(pd.Series([dt.date(2016, 2, 1)], index=[0], name='A'))

    assert table.value['A'].iloc[0] == dt.date(2016, 2, 1)
    assert model.source.data['A'][0] == pd.Timestamp('2016-02-01').value / 1e6

def test_tabulator_patch_with_NaT(document, comm):
    df = pd.DataFrame(dict(A=pd.to_datetime(['1980-01-01', np.nan])))
    assert df.loc[1, 'A'] is pd.NaT
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.patch({'A': [(0, pd.NaT)]})

    # We're also checking that the NaT value that was in the original table
    # at .loc[1, 'A'] is converted in the model as np.nan.
    expected = {
        'index': np.array([0, 1]),
        'A': np.array([np.nan, np.nan])
    }
    for col, values in model.source.data.items():
        expected_array = expected[col]
        np.testing.assert_array_equal(values, expected_array)
        # Not checking that the data in table.value is the same as expected
        # In table.value we have NaT values, in expected np.nan.

@pytest.mark.parametrize('bad_data', [{'col': 'bad'}, {'col': ['bad']}, {'col': [(0, 1, 'bad')]}])
def test_tabulator_patch_with_bad_dict(bad_data):
    df = pd.DataFrame(dict(col=[0, 1]))

    table = Tabulator(df)

    with pytest.raises(ValueError, match='wrapped'):
        table.patch(bad_data)


def test_tabulator_stream_series_paginated_not_follow(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    model = table.get_root(document, comm)

    stream_value = pd.Series({'A': 5, 'B': 1, 'C': 'foo6', 'D': dt.datetime(2009, 1, 8)})

    table.stream(stream_value, follow=False)

    assert table.page == 1
    assert len(table.value) == 6

    expected = {
        'index': np.array([0, 1]),
        'A': np.array([0, 1]),
        'B': np.array([0, 1]),
        'C': np.array(['foo1', 'foo2']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_stream_series_paginated_follow(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    model = table.get_root(document, comm)

    stream_value = pd.Series({'A': 5, 'B': 1, 'C': 'foo6', 'D': dt.datetime(2009, 1, 8)})

    table.stream(stream_value, follow=True)

    assert table.page == 3
    assert len(table.value) == 6

    expected = {
        'index': np.array([4, 5]),
        'A': np.array([4, 5]),
        'B': np.array([0, 1]),
        'C': np.array(['foo5', 'foo6']),
        'D': np.array(['2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])


def test_tabulator_paginated_sorted_selection(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    table.sorters = [{'field': 'A', 'sorter': 'number', 'dir': 'dec', 'headerHozAlign': 'right'}]

    model = table.get_root(document, comm)

    table.selection = [3]
    assert model.source.selected.indices == [1]

    table.selection = [0, 1]
    assert model.source.selected.indices == []

    table.selection = [3, 4]
    assert model.source.selected.indices == [1, 0]

    table.selection = []
    assert model.source.selected.indices == []

    table._process_events({'indices': [0, 1]})
    assert table.selection == [4, 3]

    table._process_events({'indices': [1]})
    assert table.selection == [3]

    table.sorters = [{'field': 'A', 'sorter': 'number', 'dir': 'asc', 'headerHozAlign': 'right'}]
    table._process_events({'indices': [1]})
    assert table.selection == [1]


@pytest.mark.parametrize('reset_index', [True, False])
def test_tabulator_stream_datetime_index(document, comm, reset_index):
    # https://github.com/holoviz/panel/issues/4504
    index = pd.date_range('2023-01-01', periods=9, freq='8h')
    df = pd.DataFrame({'j': range(9)}, index=index)
    table = Tabulator(df.iloc[:3].copy())
    model = table.get_root(document, comm)

    table.stream(df.iloc[3:6], reset_index=reset_index)
    table.stream(df.iloc[6:], reset_index=reset_index)

    pd.testing.assert_index_equal(table.value.index, index)
    assert table.value.index.dtype == index.dtype
    assert list(table.value['j']) == list(range(9))
    np.testing.assert_array_equal(model.source.data['j'], np.arange(9))

    table.patch({'j': [(index[7], 70)]})

    assert table.value.loc[index[7], 'j'] == 70
    assert model.source.data['j'][7] == 70


def test_tabulator_stream_series_datetime_index(document, comm):
    index = pd.date_range('2023-01-01', periods=5, freq='8h')
    df = pd.DataFrame({'j': range(5)}, index=index)
    table = Tabulator(df.iloc[:3].copy())
    model = table.get_root(document, comm)

    table.stream(df.iloc[3])
    table.stream(df.iloc[4])

    assert list(table.value.index) == list(index)
    assert table.value.index.dtype == index.dtype
    assert list(table.value['j']) == list(range(5))
    np.testing.assert_array_equal(model.source.data['j'], np.arange(5))

    table.patch({'j': [(index[4], 40)]})

    assert table.value.loc[index[4], 'j'] == 40
    assert model.source.data['j'][4] == 40


def test_tabulator_stream_series_datetime_index_unnamed_error():
    index = pd.date_range('2023-01-01', periods=3, freq='8h')
    table = Tabulator(pd.DataFrame({'j': range(3)}, index=index))

    with pytest.raises(ValueError, match='unnamed Series'):
        table.stream(pd.Series({'j': 3}))
    with pytest.raises(ValueError, match='already exists'):
        table.stream(pd.Series({'j': 3}, name=index[0]))
    with pytest.raises(ValueError, match='dict'):
        table.stream({'j': [3]})

    pd.testing.assert_index_equal(table.value.index, index)


def test_tabulator_stream_dataframe(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    stream_value = pd.DataFrame({
        'A': [5, 6],
        'B': [1, 0],
        'C': ['foo6', 'foo7'],
        'D': [dt.datetime(2009, 1, 8), dt.datetime(2009, 1, 9)]
    })

    table.stream(stream_value)

    assert len(table.value) == 7

    expected = {
        'index': np.array([0, 1, 2, 3, 4, 5, 6]),
        'A': np.array([0, 1, 2, 3, 4, 5, 6]),
        'B': np.array([0, 1, 0, 1, 0, 1, 0]),
        'C': np.array(['foo1', 'foo2', 'foo3', 'foo4', 'foo5', 'foo6', 'foo7']),
        'D': np.array(['2009-01-01T00:00:00.000000000',
                       '2009-01-02T00:00:00.000000000',
                       '2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000',
                       '2009-01-08T00:00:00.000000000',
                       '2009-01-09T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_constant_scalar_filter_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination=pagination)

    table.filters = [{'field': 'C', 'type': '=', 'value': 'foo3'}]

    expected = pd.DataFrame({
        'A': np.array([2.]),
        'B': np.array([0.]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_constant_scalar_filter_on_index_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination=pagination)

    table.filters = [{'field': 'index', 'sorter': 'number', 'type': '=', 'value': 2}]

    expected = pd.DataFrame({
        'A': np.array([2.]),
        'B': np.array([0.]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_constant_scalar_filter_on_multi_index_client_side(document, comm, pagination):
    df = makeMixedDataFrame().set_index(['A', 'C'])
    table = Tabulator(df, pagination=pagination)

    table.filters = [
        {'field': 'A', 'sorter': 'number', 'type': '=', 'value': 2, 'headerHozAlign': 'right'},
        {'field': 'C', 'type': '=', 'value': 'foo3'}
    ]

    expected = pd.DataFrame({
        'A': np.array([2.]),
        'C': np.array(['foo3']),
        'B': np.array([0.]),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }).set_index(['A', 'C'])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_constant_list_filter_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination=pagination)

    table.filters = [{'field': 'C', 'type': 'in', 'value': ['foo3', 'foo5']}]

    expected = pd.DataFrame({
        'A': np.array([2, 4.]),
        'B': np.array([0, 0.]),
        'C': np.array(['foo3', 'foo5']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2, 4])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_constant_single_element_list_filter_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination=pagination)

    table.filters = [{'field': 'C', 'type': 'in', 'value': ['foo3']}]

    expected = pd.DataFrame({
        'A': np.array([2.]),
        'B': np.array([0.]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_keywords_filter_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination=pagination)

    table.filters = [{'field': 'C', 'type': 'keywords', 'value': 'foo3 foo5'}]

    expected = pd.DataFrame({
        'A': np.array([2, 4.]),
        'B': np.array([0, 0.]),
        'C': np.array(['foo3', 'foo5']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2, 4])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_tabulator_keywords_match_all_filter_client_side(document, comm, pagination):
    df = makeMixedDataFrame()
    table = Tabulator(
        df,
        header_filters={'C': {'type': 'input', 'func': 'keywords', 'matchAll': True}},
        pagination=pagination
    )

    table.filters = [{'field': 'C', 'type': 'keywords', 'value': 'f oo 3'}]

    expected = pd.DataFrame({
        'A': np.array([2.]),
        'B': np.array([0.]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]')
    }, index=[2])
    pd.testing.assert_frame_equal(
        table._processed, expected if pagination == 'remote' else df
    )

def test_tabulator_constant_scalar_filter_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote')

    model = table.get_root(document, comm)

    table.filters = [{'field': 'C', 'type': '=', 'value': 'foo3'}]

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_constant_scalar_filter_on_index_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote')

    model = table.get_root(document, comm)

    table.filters = [{'field': 'index', 'sorter': 'number', 'type': '=', 'value': 2}]

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_constant_scalar_filter_on_multi_index_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df.set_index(['A', 'C']), pagination='remote')

    model = table.get_root(document, comm)

    table.filters = [
        {'field': 'A', 'sorter': 'number', 'type': '=', 'value': 2, 'headerHozAlign': 'right'},
        {'field': 'C', 'type': '=', 'value': 'foo3'}
    ]

    expected = {
        'index': np.array([0]),
        'A': np.array([2]),
        'C': np.array(['foo3']),
        'B': np.array([0]),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_constant_list_filter_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote')

    model = table.get_root(document, comm)

    table.filters = [{'field': 'C', 'type': 'in', 'value': ['foo3', 'foo5']}]

    expected = {
        'index': np.array([2, 4]),
        'A': np.array([2, 4]),
        'B': np.array([0, 0]),
        'C': np.array(['foo3', 'foo5']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_keywords_filter_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote')

    model = table.get_root(document, comm)

    table.filters = [{'field': 'C', 'type': 'keywords', 'value': 'foo3 foo5'}]

    expected = {
        'index': np.array([2, 4]),
        'A': np.array([2, 4]),
        'B': np.array([0, 0]),
        'C': np.array(['foo3', 'foo5']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_keywords_match_all_filter_client_side_with_pagination(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(
        df, header_filters={'C': {'type': 'input', 'func': 'keywords', 'matchAll': True}},
        pagination='remote'
    )

    model = table.get_root(document, comm)

    table.filters = [{'field': 'C', 'type': 'keywords', 'value': 'f oo 3'}]

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_constant_scalar_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.add_filter('foo3', 'C')

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_widget_scalar_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    widget = TextInput(value='foo3')
    table.add_filter(widget, 'C')

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

    widget.value = 'foo1'

    expected = {
        'index': np.array([0]),
        'A': np.array([0]),
        'B': np.array([0]),
        'C': np.array(['foo1']),
        'D': np.array(['2009-01-01T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

@pytest.mark.parametrize('table_type', [DataFrame, Tabulator])
@pytest.mark.parametrize('filter_type', ['widget', 'parameter', 'function'])
def test_table_remove_reactive_filter(document, comm, table_type, filter_type):
    df = makeMixedDataFrame()
    table = table_type(df)
    model = table.get_root(document, comm)
    widget = TextInput(value='foo3')
    if filter_type == 'widget':
        filt = widget
    elif filter_type == 'parameter':
        filt = widget.param.value
    else:
        filt = bind(lambda df, value: df[df.C == value], value=widget)
    table.add_filter(filt, 'C')
    assert list(model.source.data['C']) == ['foo3']

    table.remove_filter(filt)

    pd.testing.assert_frame_equal(table.current_view, df)
    np.testing.assert_array_equal(model.source.data['C'], df.C)
    widget.value = 'foo1'
    np.testing.assert_array_equal(model.source.data['C'], df.C)


@pytest.mark.parametrize('filter_type', ['widget', 'parameter', 'function'])
def test_table_remove_filter_releases_table(filter_type):
    widget = TextInput(value='foo3')

    def make_table():
        df = makeMixedDataFrame()
        table = Tabulator(df)
        if filter_type == 'widget':
            filt = widget
        elif filter_type == 'parameter':
            filt = widget.param.value
        else:
            filt = bind(lambda df, value: df[df.C == value], value=widget)
        for _ in range(3):
            table.add_filter(filt, 'C')
            table.remove_filter(filt)
        return weakref.ref(table), weakref.ref(df)

    table_ref, df_ref = make_table()
    gc.collect()

    assert table_ref() is None
    assert df_ref() is None
    widget.value = 'foo1'


def test_filter_widget_releases_discarded_table():
    widget = TextInput(value='foo3')
    watchers = list(widget.param.watchers['value']['value'])
    table = Tabulator(makeMixedDataFrame())
    table.add_filter(bind(lambda df, value: df[df.C == value], value=widget))
    table.add_filter(widget, 'C')
    assert len(widget.param.watchers['value']['value']) == len(watchers) + 1
    table_ref = weakref.ref(table)
    del table
    gc.collect()

    assert table_ref() is None
    assert widget.param.watchers['value']['value'] == watchers


@pytest.mark.parametrize('table_type', [DataFrame, Tabulator])
def test_table_filter_repeated_binding(table_type):
    slider = IntSlider(value=1)
    table = table_type(makeMixedDataFrame())
    calls = []

    def select(df, a, b):
        calls.append((a, b))
        return df[(df.A >= a) & (df.B == b)]

    table.add_filter(bind(select, a=slider, b=slider.param.value))
    model = table.get_root(Document())
    calls.clear()
    slider.value = 0

    assert calls == [(0, 0)]
    assert list(model.source.data['A']) == [0, 2, 4]


def test_table_filter_distinct_dependencies():
    class Limits(param.Parameterized):
        low = param.Integer(0)
        high = param.Integer(4)

    limits = Limits()
    other = Limits()
    table = Tabulator(makeMixedDataFrame())
    calls = []

    def select(df, low, high, floor):
        calls.append((low, high, floor))
        return df[df.A.between(max(low, floor), high)]

    filt = bind(select, low=limits.param.low, high=limits.param.high, floor=other.param.low)
    table.add_filter(filt)
    table.add_filter(limits.param.low, 'A')
    calls.clear()
    limits.low = 1
    assert calls == [(1, 4, 0)]

    table.remove_filter(limits.param.low)
    calls.clear()
    limits.high = 3
    other.low = 2
    limits.low = 3

    assert calls == [(1, 3, 0), (1, 3, 2), (3, 3, 2)]


def test_table_remove_filter_preserves_shared_dependency(document, comm):
    table = Tabulator(makeMixedDataFrame())
    model = table.get_root(document, comm)
    widget = TextInput(value='foo3')
    filt = bind(lambda df, value: df[df.C == value], value=widget)
    other = bind(lambda df, value: df[df.C == value], value=widget)
    table.add_filter(other)
    table.add_filter(filt)

    table.remove_filter(other)
    widget.value = 'foo1'

    assert list(model.source.data['C']) == ['foo1']
    table.remove_filter(filt)
    assert len(model.source.data['C']) == 5


def test_table_remove_filter_repeated_registration():
    widget = TextInput(value='foo3')

    def make_table():
        table = Tabulator(makeMixedDataFrame())
        watchers = list(widget.param.watchers['value']['value'])
        table.add_filter(widget, 'C')
        table.add_filter(widget, 'C')
        assert len(widget.param.watchers['value']['value']) == len(watchers) + 1
        table.remove_filter(widget)
        assert widget.param.watchers['value']['value'] == watchers
        assert len(table.current_view) == 5
        return weakref.ref(table)

    table_ref = make_table()
    gc.collect()
    assert table_ref() is None


def test_table_remove_filter_class_parameter():
    class Filter(param.Parameterized):
        value = param.String(default='foo3')

    def make_table():
        table = Tabulator(makeMixedDataFrame())
        table.add_filter(Filter.param.value, 'C')
        table.remove_filter(Filter.param.value)
        assert len(table.current_view) == 5
        return weakref.ref(table)

    table_ref = make_table()
    gc.collect()
    assert table_ref() is None
    Filter.value = 'foo1'


def test_table_remove_filter_preserves_constant_identity():
    table = Tabulator(makeMixedDataFrame())
    first, second = ['foo1', 'foo3'], ['foo1', 'foo3']
    table.add_filter(first, 'C')
    table.add_filter(second, 'C')

    table.remove_filter(first)

    assert list(table.current_view.C) == second
    table.remove_filter(second)
    assert len(table.current_view) == 5


@pytest.mark.parametrize('order', ['source_first', 'table_first'])
def test_table_deepcopy_rebinds_filter_watchers(order):
    """Deep-copied table filters subscribe to the copied widget and stay removable."""
    df = makeMixedDataFrame()
    source = TextInput(value='foo1')
    baseline_watchers = len(source.param.watchers['value']['value'])
    table = Tabulator(df)
    table.add_filter(source, 'C')

    if order == 'source_first':
        copied_source, copied_table = copy.deepcopy((source, table))
    else:
        copied_table, copied_source = copy.deepcopy((table, source))

    assert len(copied_source.param.watchers['value']['value']) == baseline_watchers + 1
    orig_model = table.get_root(Document())
    copied_model = copied_table.get_root(Document())

    copied_source.value = 'foo2'
    assert list(copied_table.current_view.C) == ['foo2']
    assert list(copied_model.source.data['C']) == ['foo2']
    assert list(table.current_view.C) == ['foo1']
    assert list(orig_model.source.data['C']) == ['foo1']

    source.value = 'foo3'
    assert list(table.current_view.C) == ['foo3']
    assert list(orig_model.source.data['C']) == ['foo3']
    assert list(copied_table.current_view.C) == ['foo2']
    assert list(copied_model.source.data['C']) == ['foo2']

    copied_table.remove_filter(copied_source)
    assert len(copied_table.current_view) == 5
    assert len(copied_model.source.data['C']) == 5
    assert len(copied_source.param.watchers['value']['value']) == baseline_watchers

    source.value = 'foo4'
    assert list(table.current_view.C) == ['foo4']


def test_table_deepcopy_releases_discarded_copy():
    """Discarding a deep-copied table collects it and unregisters its watcher."""
    source = TextInput(value='foo1')
    baseline_watchers = len(source.param.watchers['value']['value'])
    table = Tabulator(makeMixedDataFrame())
    table.add_filter(bind(lambda df, value: df[df.C == value], value=source))
    table.add_filter(source, 'C')

    copied_source, copied_table = copy.deepcopy((source, table))
    assert len(copied_source.param.watchers['value']['value']) == baseline_watchers + 1
    copied_ref = weakref.ref(copied_table)
    del copied_table
    gc.collect()

    assert copied_ref() is None
    assert len(copied_source.param.watchers['value']['value']) == baseline_watchers

    source.value = 'foo2'
    assert list(table.current_view.C) == ['foo2']


def test_table_deepcopy_class_parameter_filter():
    """Deep-copied class parameter filter keeps independent removal."""
    class Filter(param.Parameterized):
        value = param.String(default='foo1')

    df = makeMixedDataFrame()
    table = Tabulator(df)
    table.add_filter(Filter.param.value, 'C')
    table.add_filter(Filter.param.value, 'C')
    copied_table = copy.deepcopy(table)
    assert len(Filter.param.value.watchers['value']) == 2

    Filter.value = 'foo2'
    assert list(table.current_view.C) == ['foo2']
    assert list(copied_table.current_view.C) == ['foo2']

    copied_table.remove_filter(Filter.param.value)
    Filter.value = 'foo3'
    assert list(table.current_view.C) == ['foo3']
    assert len(copied_table.current_view) == 5


@pytest.mark.parametrize('order', ['widget_first', 'table_first'])
def test_table_deepcopy_rebinds_bound_filter(order):
    """Deep-copied pn.bind filter rebinds its inputs and watcher to the copied widget."""
    df = makeMixedDataFrame()
    widget = TextInput(value='foo1')
    baseline_watchers = len(widget.param.watchers['value']['value'])
    filt = bind(lambda data, value: data[data.C == value], value=widget)
    bound_table = Tabulator(df)
    bound_table.add_filter(filt)
    bound_table.add_filter(widget, 'C')

    if order == 'widget_first':
        copied_widget, copied_bound = copy.deepcopy((widget, bound_table))
    else:
        copied_bound, copied_widget = copy.deepcopy((bound_table, widget))

    assert len(copied_widget.param.watchers['value']['value']) == baseline_watchers + 1
    copied_bound.remove_filter(copied_widget)

    copied_widget.value = 'foo5'
    assert list(bound_table.current_view.C) == ['foo1']
    assert list(copied_bound.current_view.C) == ['foo5']

    widget.value = 'foo2'
    assert list(bound_table.current_view.C) == ['foo2']
    assert list(copied_bound.current_view.C) == ['foo5']

    copied_bound.remove_filter(filt)
    assert len(copied_bound.current_view) == 5
    assert len(copied_widget.param.watchers['value']['value']) == baseline_watchers

    copied_widget.value = 'foo4'
    widget.value = 'foo3'
    assert list(bound_table.current_view.C) == ['foo3']
    assert len(copied_bound.current_view) == 5


@pytest.mark.parametrize('as_param', [False, True])
def test_table_deepcopy_parameterized_owner_self_filter(as_param):
    """Deep-copying a Parameterized owner filtering self.table by self.param.n rebinds cleanly."""
    if as_param:
        class Owner(param.Parameterized):
            n = param.Integer(default=1)
            table = param.Parameter()

            def __init__(self, **params):
                super().__init__(**params)
                self.table = Tabulator(pd.DataFrame({'n': [1, 2, 3]}))
                self.table.add_filter(self.param.n, 'n')
    else:
        class Owner(param.Parameterized):
            n = param.Integer(default=1)

            def __init__(self, **params):
                super().__init__(**params)
                self.table = Tabulator(pd.DataFrame({'n': [1, 2, 3]}))
                self.table.add_filter(self.param.n, 'n')

    owner = Owner()
    copied = copy.deepcopy(owner)
    assert len(copied.param.watchers['n']['value']) == 1

    copied.n = 2
    assert list(copied.table.current_view['n']) == [2]
    assert list(owner.table.current_view['n']) == [1]

    owner.n = 3
    assert list(owner.table.current_view['n']) == [3]
    assert list(copied.table.current_view['n']) == [2]

    copied.table.remove_filter(copied.param.n)
    assert list(copied.table.current_view['n']) == [1, 2, 3]
    assert len(copied.param.watchers['n']['value']) == 0

    copied.n = 1
    assert list(copied.table.current_view['n']) == [1, 2, 3]
    assert list(owner.table.current_view['n']) == [3]


def test_table_shallow_copy_value_reference():
    """Shallow-copied tables register independent subscriptions for value references."""
    class Source(param.Parameterized):
        frame = param.DataFrame()

    source = Source(frame=pd.DataFrame({'a': [1, 2]}))
    ta = Tabulator(source.param.frame)
    tb = copy.copy(ta)
    model_a = ta.get_root(Document())
    model_b = tb.get_root(Document())

    source.frame = pd.DataFrame({'a': [3, 4]})
    assert list(ta.value['a']) == [3, 4]
    assert list(tb.value['a']) == [3, 4]
    assert list(tb.current_view['a']) == [3, 4]
    assert list(model_a.source.data['a']) == [3, 4]
    assert list(model_b.source.data['a']) == [3, 4]

    tb.value = pd.DataFrame({'a': [5, 6]})
    source.frame = pd.DataFrame({'a': [7, 8]})
    assert list(ta.value['a']) == [7, 8]
    assert list(ta.current_view['a']) == [7, 8]
    assert list(model_a.source.data['a']) == [7, 8]
    assert list(tb.value['a']) == [5, 6]
    assert list(tb.current_view['a']) == [5, 6]
    assert list(model_b.source.data['a']) == [5, 6]


def test_tabulator_shallow_copy_ignores_pending_edits():
    original = Tabulator(pd.DataFrame({'a': [1]}))
    events = []
    original.on_edit(events.append)
    edit = TableEditEvent(None, 'a', 0, value=2, old=1)
    original._process_event(edit)
    copied = copy.copy(original)

    copied._process_events({'data': {'a': [3]}})
    assert events == []
    original._process_events({'data': {'a': [2]}})
    assert events == [edit]


def test_tabulator_shallow_copy_callbacks():
    calls = []

    def register(table, name):
        table.on_click(lambda event: calls.append((name, 'click')))
        table.on_click(lambda event: calls.append((name, 'column')), column='a')
        table.on_edit(lambda event: calls.append((name, 'edit')))

    original = Tabulator(pd.DataFrame({'a': [1], 'b': [2]}))
    register(original, 'shared')
    copied = copy.copy(original)
    register(original, 'original')
    register(copied, 'copy')
    copied.on_click(lambda event: calls.append(('copy', 'b')), column='b')

    assert copied.value is original.value
    for table, name in [(original, 'original'), (copied, 'copy')]:
        calls.clear()
        table._process_event(CellClickEvent(None, 'a', 0))
        table._process_event(TableEditEvent(None, 'a', 0, value=1, old=0))
        assert calls == [
            ('shared', 'click'), (name, 'click'), ('shared', 'column'), (name, 'column'),
            ('shared', 'edit'), (name, 'edit'),
        ]
        calls.clear()
        table._process_event(CellClickEvent(None, 'b', 0))
        expected = [('shared', 'click'), (name, 'click')]
        if table is copied:
            expected.append(('copy', 'b'))
        assert calls == expected


def test_table_shallow_copy_remote_pagination_page_bounds():
    """Shallow-copied tables own independent instance parameters such as page.bounds."""
    df = pd.DataFrame({'a': [1, 2, 3, 4]})
    slider = IntSlider(start=1, end=4, value=1)
    ta = Tabulator(df, pagination='remote', page_size=1)
    ta.add_filter(slider, 'a')
    tb = copy.copy(ta)

    model_a = ta.get_root(Document())
    model_b = tb.get_root(Document())

    assert ta.param.page is not tb.param.page
    assert tb.param.page.owner is tb

    tb.remove_filter(slider)
    slider.value = 2

    assert ta.param.page.bounds == (1, 1)
    assert tb.param.page.bounds == (1, 4)
    assert model_a.max_page == 1
    assert model_b.max_page == 4

    tb.page = 2
    assert tb.page == 2
    assert list(model_b.source.data['a']) == [2]
    assert list(ta.current_view['a']) == [2]
    assert list(model_a.source.data['a']) == [2]


@pytest.mark.parametrize('remove_from', ['copy', 'original'])
def test_table_shallow_copy_independent_filter_removal(remove_from):
    """Shallow-copied tables share filter inputs but own separate watchers."""
    df = makeMixedDataFrame()
    widget = TextInput(value='foo1')
    ta = Tabulator(df)
    baseline = len(widget.param.watchers['value']['value'])
    filt = bind(lambda df, value: df[df.C == value], value=widget)
    ta.add_filter(filt)
    ta.add_filter(widget, 'C')
    tb = copy.copy(ta)
    assert len(widget.param.watchers['value']['value']) == baseline + 2

    model_a = ta.get_root(Document())
    model_b = tb.get_root(Document())

    widget.value = 'foo2'
    assert list(ta.current_view.C) == ['foo2']
    assert list(tb.current_view.C) == ['foo2']
    assert list(model_a.source.data['C']) == ['foo2']
    assert list(model_b.source.data['C']) == ['foo2']

    target, survivor = (tb, ta) if remove_from == 'copy' else (ta, tb)
    target_model, survivor_model = (model_b, model_a) if remove_from == 'copy' else (model_a, model_b)

    target.remove_filter(filt)
    assert len(widget.param.watchers['value']['value']) == baseline + 2
    target.remove_filter(widget)
    assert len(widget.param.watchers['value']['value']) == baseline + 1
    widget.value = 'foo3'
    assert len(target.current_view) == 5
    assert len(target_model.source.data['C']) == 5
    assert list(survivor.current_view.C) == ['foo3']
    assert list(survivor_model.source.data['C']) == ['foo3']


def test_table_shallow_copy_bound_value_does_not_reevaluate():
    """Shallow-copying a table with a bound value subscribes without reevaluating."""
    calls = 0

    def load(v):
        nonlocal calls
        calls += 1
        return pd.DataFrame({'calls': [calls], 'v': [v]})

    slider = IntSlider(start=1, end=5, value=1)
    ta = Tabulator(bind(load, slider))
    assert calls == 1

    tb = copy.copy(ta)
    assert calls == 1

    model_a = ta.get_root(Document())
    model_b = tb.get_root(Document())
    assert list(tb.value['calls']) == [1]
    assert list(tb.current_view['calls']) == [1]
    assert list(model_b.source.data['calls']) == [1]
    assert list(model_a.source.data['calls']) == [1]

    slider.value = 2
    assert list(ta.value['v']) == [2]
    assert list(ta.current_view['v']) == [2]
    assert list(model_a.source.data['v']) == [2]
    assert list(tb.value['v']) == [2]
    assert list(tb.current_view['v']) == [2]
    assert list(model_b.source.data['v']) == [2]
    assert list(tb.value['calls']) == list(tb.current_view['calls'])
    assert list(tb.value['calls']) == list(model_b.source.data['calls'])


def test_table_shallow_copy_show_index():
    table = Tabulator(pd.DataFrame({'a': [1]}), show_index=False)
    copied = copy.copy(table)
    original = table.get_root(Document())
    model = copied.get_root(Document())
    assert model.hidden_columns == original.hidden_columns == ['index']

    copied.show_index = True
    assert model.hidden_columns == []
    assert original.hidden_columns == ['index']


def test_table_shallow_copy_shared_ref_source():
    """Both targets update once per table, even when they share an input."""
    calls = []

    def load(v):
        calls.append(v)
        return pd.DataFrame({'a': [v]})

    slider = IntSlider(value=1)
    table = Tabulator(bind(load, slider), titles={'a': bind(str, slider)})
    copied = copy.copy(table)
    slider.value = 2
    assert calls == [1, 2, 2]
    for t in (table, copied):
        assert t.value.a.tolist() == [2]
        assert t.titles == {'a': '2'}

    copied.titles = {'a': 'static'}
    slider.value = 3
    assert calls == [1, 2, 2, 3, 3]
    assert copied.titles == {'a': 'static'}
    assert table.titles == {'a': '3'}


def test_table_shallow_copy_reactive_refs():
    slider = IntSlider(value=1)
    table = Tabulator(refs=bind(lambda v: {'value': pd.DataFrame({'a': [v]})}, slider))
    copied = copy.copy(table)
    original = table.get_root(Document())
    model = copied.get_root(Document())

    slider.value = 2
    for t, m in [(table, original), (copied, model)]:
        assert t.value.a.tolist() == [2]
        assert list(m.source.data['a']) == [2]


def test_table_shallow_copy_rebinds_selection_callable():
    """Shallow-copied Tabulator validates selection against its own filtered rows."""
    df = pd.DataFrame({'a': [10, 20, 30]})
    slider = IntSlider(start=10, end=30, value=10)
    ta = Tabulator(df, selectable_rows=lambda d: list(d.index))
    ta.add_filter(slider, 'a')

    tb = copy.copy(ta)
    assert tb.param.selection.callable.__self__ is tb

    tb.remove_filter(slider)
    model_b = tb.get_root(Document())
    assert model_b.selectable_rows == [0, 1, 2]

    tb.selection = [2]
    assert tb.selection == [2]
    with pytest.raises(ValueError):
        ta.selection = [2]


@pytest.mark.parametrize('detach', [False, True])
def test_table_shallow_copy_releases_discarded_copy(detach):
    """Discarding shallow-copied tables cleans up filter and bound-value watchers."""
    class Source(param.Parameterized):
        frame = param.DataFrame()

    source = Source(frame=makeMixedDataFrame())
    widget = TextInput(value='foo1')
    ta = Tabulator(source.param.frame, titles={'C': widget.param.value})
    baseline_widget_watchers = len(widget.param.watchers['value']['value'])
    ta.add_filter(widget, 'C')
    baseline_source_watchers = len(source.param.watchers['frame']['value'])

    refs = []
    for _ in range(5):
        tb = copy.copy(ta)
        if detach:
            tb.titles = {'C': 'static'}
        refs.append(weakref.ref(tb))
    del tb
    gc.collect()

    assert all(ref() is None for ref in refs)
    assert len(widget.param.watchers['value']['value']) == baseline_widget_watchers + 1
    assert len(source.param.watchers['frame']['value']) == baseline_source_watchers

    widget.value = 'foo2'
    assert list(ta.current_view.C) == ['foo2']
    source.frame = makeMixedDataFrame().assign(C=['foo2', 'bar', 'baz', 'qux', 'quux'])
    assert list(ta.current_view.C) == ['foo2']
    assert len(ta.current_view) == 1


@pytest.mark.parametrize('col', ['A', 'B', 'C', 'D'])
def test_tabulator_constant_list_filter(document, comm, col):
    df = makeMixedDataFrame()
    # The mixed dataframe has duplicate number values in the B columns,
    # simplify the test by setting the targeted valued before filtering.
    df.at[2, 'B'] = 10.0
    df.at[4, 'B'] = 20.0
    table = Tabulator(df)

    model = table.get_root(document, comm)

    values = list(df.iloc[[2, 4], :][col])

    table.add_filter(values, col)

    expected = {
        'index': np.array([2, 4]),
        'A': np.array([2., 4.]),
        'B': np.array([10., 20.]),
        'C': np.array(['foo3', 'foo5']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-07T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_function_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    widget = TextInput(value='foo3')

    def filter_c(df, value):
        return df[df.C.str.contains(value)]

    table.add_filter(bind(filter_c, value=widget), 'C')

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

    widget.value = 'foo1'

    expected = {
        'index': np.array([0]),
        'A': np.array([0]),
        'B': np.array([0]),
        'C': np.array(['foo1']),
        'D': np.array(['2009-01-01T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_function_filter_selection(document, comm):
    # issue https://github.com/holoviz/panel/issues/7695
    def generate_random_string(min_length=5, max_length=20):
        length = random.randint(min_length, max_length)
        return ''.join(random.choices(string.ascii_letters + string.digits, k=length))

    def df_strings():
        num_strings = 12
        randomized_descr = [generate_random_string() for _ in range(num_strings)]
        code = [f'{i:02d}' for i in range(num_strings)]
        return pd.DataFrame(dict(code=code, descr=randomized_descr))

    df = df_strings()
    tbl = Tabulator(df)

    descr_filter = TextInput(label='descr', value='')

    def contains_filter(df, pattern=None):
        if not pattern:
            return df
        return df[df.descr.str.contains(pattern, case=False)]

    filter_fn = param.bind(contains_filter, pattern=descr_filter)

    tbl.add_filter(filter_fn)

    model = tbl.get_root(document, comm)

    tbl.selection = [0, 1, 2]

    assert model.source.selected.indices == [0, 1, 2]

    descr_filter.value = df.iloc[5, -1]

    assert model.source.selected.indices == []

    descr_filter.value = ""

    assert model.source.selected.indices == [0, 1, 2]


def test_tabulator_function_mask_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    widget = TextInput(value='foo3')

    def filter_c(df, value):
        return df.C.str.contains(value)

    table.add_filter(bind(filter_c, value=widget), 'C')

    expected = {
        'index': np.array([2]),
        'A': np.array([2]),
        'B': np.array([0]),
        'C': np.array(['foo3']),
        'D': np.array(['2009-01-05T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

    widget.value = 'foo1'

    expected = {
        'index': np.array([0]),
        'A': np.array([0]),
        'B': np.array([0]),
        'C': np.array(['foo1']),
        'D': np.array(['2009-01-01T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

@pytest.mark.parametrize('table_type', [DataFrame, Tabulator])
@pytest.mark.parametrize('mask_type', ['numpy', 'series', 'nullable'])
def test_table_function_filter_preserves_mask(document, comm, table_type, mask_type):
    df = pd.DataFrame({
        'project': ['Solar', 'Wind', 'Storage'],
        'region': ['East', 'West', 'East'],
        'score': [85, 75, 40],
    }, index=[10, 20, 30])
    mask = df.score >= 60
    if mask_type == 'numpy':
        mask = mask.to_numpy(copy=True)
    elif mask_type == 'nullable':
        mask = mask.astype('boolean')
        mask.iloc[2] = pd.NA
    original_mask = mask.copy()
    table = table_type(df)
    model = table.get_root(document, comm)
    region = Select(options={'All': None, 'East': 'East', 'West': 'West'})
    table.add_filter(lambda df: mask)
    table.add_filter(region, 'region')

    for value, expected in [
        (None, ['Solar', 'Wind']),
        ('East', ['Solar']),
        (None, ['Solar', 'Wind']),
        ('West', ['Wind']),
        (None, ['Solar', 'Wind']),
    ]:
        region.value = value
        assert list(model.source.data['project']) == expected
        assert table.current_view.project.tolist() == expected

    if isinstance(mask, pd.Series):
        pd.testing.assert_series_equal(mask, original_mask)
    else:
        np.testing.assert_array_equal(mask, original_mask)


@pytest.mark.parametrize('table_type', [DataFrame, Tabulator])
def test_table_function_filter_readonly_mask(document, comm, table_type):
    df = pd.DataFrame({'score': [85, 75, 40]})
    mask = (df.score >= 60).to_numpy()
    mask.setflags(write=False)
    table = table_type(df)
    model = table.get_root(document, comm)

    table.add_filter(lambda df: mask)

    assert list(model.source.data['score']) == [85, 75]
    assert not mask.flags.writeable
    np.testing.assert_array_equal(mask, [True, True, False])


def test_tabulator_constant_tuple_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.add_filter((2, 3), 'A')

    expected = {
        'index': np.array([2, 3]),
        'A': np.array([2, 3]),
        'B': np.array([0, 1]),
        'C': np.array(['foo3', 'foo4']),
        'D': np.array(['2009-01-05T00:00:00.000000000',
                       '2009-01-06T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_constant_filter_on_index(document, comm):
    df = pd.DataFrame(
        {'price': [10, 20, 30, 40]},
        index=pd.Index(['AAPL', 'MSFT', 'GOOG', 'AMZN'], name='ticker')
    )
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.add_filter(['AAPL', 'GOOG'], 'ticker')

    assert list(table.current_view.index) == ['AAPL', 'GOOG']
    np.testing.assert_array_equal(model.source.data['ticker'], np.array(['AAPL', 'GOOG']))
    np.testing.assert_array_equal(model.source.data['price'], np.array([10, 30]))

def test_tabulator_constant_tuple_filter_on_multi_index_level():
    df = pd.DataFrame(
        {'value': [1, 2, 3, 4]},
        index=pd.MultiIndex.from_tuples(
            [('a', 1), ('a', 2), ('b', 3), ('b', 4)], names=['group', 'step']
        )
    )
    table = Tabulator(df)

    table.add_filter((2, 3), 'step')

    assert list(table.current_view['value']) == [2, 3]

def test_tabulator_stream_dataframe_with_filter(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    table.add_filter(['foo2', 'foo7'], 'C')

    stream_value = pd.DataFrame({
        'A': [5, 6],
        'B': [1, 0],
        'C': ['foo6', 'foo7'],
        'D': [dt.datetime(2009, 1, 8), dt.datetime(2009, 1, 9)]
    })

    table.stream(stream_value)

    assert len(table.value) == 7

    expected = {
        'index': np.array([1, 6]),
        'A': np.array([1, 6]),
        'B': np.array([1, 0]),
        'C': np.array(['foo2', 'foo7']),
        'D': np.array(['2009-01-02T00:00:00.000000000',
                       '2009-01-09T00:00:00.000000000'],
                      dtype='datetime64[ns]').astype(np.int64) / 10e5
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

@pytest.mark.parametrize("pagination", [None, "local", "remote"])
@pytest.mark.parametrize("incoming_status", ["closed", "open"])
def test_tabulator_stream_rollover_with_filter(document, comm, pagination, incoming_status):
    df = pd.DataFrame({
        "order": list("ABCDE"),
        "status": ["open", "closed", "open", "open", "closed"],
    })
    table = Tabulator(df, pagination=pagination, page_size=5)
    model = table.get_root(document, comm)
    table.add_filter("open", "status")
    assert list(model.source.data["order"]) == ["A", "C", "D"]

    table.stream(pd.DataFrame({
        "order": ["F", "G"],
        "status": [incoming_status, "closed"],
    }), rollover=5, follow=False)

    expected = ["C", "D"] + (["F"] if incoming_status == "open" else [])
    assert list(table.value["order"]) == list("CDEFG")
    assert list(table.current_view["order"]) == expected
    assert list(model.source.data["order"]) == expected
    assert table.selection == []


def test_tabulator_stream_dataframe_selectable_rows(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, selectable_rows=lambda df: list(range(0, len(df), 2)))

    model = table.get_root(document, comm)

    assert model.selectable_rows == [0, 2, 4]

    stream_value = pd.DataFrame({
        'A': [5, 6],
        'B': [1, 0],
        'C': ['foo6', 'foo7'],
        'D': [dt.datetime(2009, 1, 8), dt.datetime(2009, 1, 9)]
    })

    table.stream(stream_value)

    assert model.selectable_rows == [0, 2, 4, 6]

def test_tabulator_dataframe_replace_data(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)

    model = table.get_root(document, comm)

    custom_df = pd.DataFrame({
        'C_l0_g0': {'R_l0_g0': 'R0C0', 'R_l0_g1': 'R1C0'},
        'C_l0_g1': {'R_l0_g0': 'R0C1', 'R_l0_g1': 'R1C1'}
    })
    custom_df.index.name = 'R0'
    custom_df.columns.name = 'C0'
    table.value = custom_df

    assert len(model.columns) == 3
    c1, c2, c3 = model.columns
    assert c1.field == 'R0'
    assert c2.field == 'C_l0_g0'
    assert c3.field == 'C_l0_g1'
    assert model.configuration == {
        'columns': [{'field': 'R0'}, {'field': 'C_l0_g0'}, {'field': 'C_l0_g1'}],
        'selectable': True,
        'dataTree': False
    }
    expected = {
        'C_l0_g0': np.array(['R0C0', 'R1C0'], dtype=object),
        'C_l0_g1': np.array(['R0C1', 'R1C1'], dtype=object),
        'R0': np.array(['R_l0_g0', 'R_l0_g1'], dtype=object)
    }
    for col, values in model.source.data.items():
        np.testing.assert_array_equal(values, expected[col])

def test_tabulator_download_menu_default():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    filename, button = table.download_menu()

    assert isinstance(filename, TextInput)
    assert isinstance(button, Button)

    assert filename.value == 'table.csv'
    assert filename.label == 'Filename'
    assert button.label == 'Download'

def test_tabulator_download_menu_custom_kwargs():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    filename, button = table.download_menu(
        text_kwargs={'label': 'Enter filename', 'value': 'file.csv'},
        button_kwargs={'label': 'Download table'},
    )

    assert isinstance(filename, TextInput)
    assert isinstance(button, Button)

    assert filename.value == 'file.csv'
    assert filename.label == 'Enter filename'
    assert button.label == 'Download table'

def test_tabulator_value_event_old_preserves_inplace(dataframe):
    df = dataframe.copy()
    table = Tabulator(df)

    events = []
    table.param.watch(events.append, 'value')

    table._process_events({'data': {'int': [5, 7, 9]}})

    # The value is edited in place, i.e. the DataFrame the user passed in
    # is mutated and remains the object held by the widget.
    assert table.value is df
    assert list(df['int']) == [5, 7, 9]

    assert len(events) == 1
    assert events[0].new is df
    assert events[0].old is not df
    assert list(events[0].old['int']) == [1, 2, 3]


def test_tabulator_from_param_value_event_old(dataframe):
    class Test(param.Parameterized):

        df = param.DataFrame()

    obj = Test(df=dataframe.copy())
    table = Tabulator.from_param(obj.param.df)

    events = []
    obj.param.watch(events.append, 'df')

    table._process_events({'data': {'int': [5, 7, 9]}})

    assert len(events) == 1
    assert events[0].old is not events[0].new
    assert list(events[0].old['int']) == [1, 2, 3]
    assert list(events[0].new['int']) == [5, 7, 9]


def test_tabulator_value_event_old_with_filter(dataframe):
    table = Tabulator(dataframe.copy())
    table.add_filter('A', 'str')
    assert len(table._processed) == 1

    events = []
    table.param.watch(events.append, 'value')

    table._process_events({'data': {'int': [5]}})

    assert len(events) == 1
    # The old value must be the full pre-edit table, not the filtered view
    pd.testing.assert_frame_equal(events[0].old, dataframe)
    assert list(events[0].new['int']) == [5, 2, 3]


@pytest.mark.parametrize('pagination', [None, 'local', 'remote'])
@pytest.mark.parametrize('filter_kind', ['function', 'widget'])
def test_tabulator_edit_with_selection_and_filter(document, comm, pagination, filter_kind):
    # issue https://github.com/holoviz/panel/issues/7525
    df = pd.DataFrame({'col': ['a', 'a', 'b', 'b', 'b'], 'num': [0, 1, 2, 3, 4]})
    table = Tabulator(df, selectable=1, pagination=pagination, page_size=2)
    if filter_kind == 'function':
        table.add_filter(bind(lambda df, pattern: df[df.col == pattern], pattern=TextInput(value='b')))
    else:
        table.add_filter(TextInput(value='b'), 'col')
    model = table.get_root(document, comm)
    if pagination == 'remote':
        table.page = 2
    table.selection = [4]

    events = []
    table.param.watch(events.append, 'value')
    data = {k: list(v) for k, v in model.source.data.items()}
    data['num'][0] = 10
    table._process_events({'data': data})

    assert table.selection == [4]
    assert len(table.value) == 5
    assert table.value.num.max() == 10
    assert len(events) == 1
    assert len(events[0].old) == 5


def test_tabulator_patch_event():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    values = []
    table.on_edit(lambda e: values.append((e.column, e.row, e.value)))

    for col in df.columns:
        for row in range(len(df)):
            value = df[col].iloc[row]
            event = TableEditEvent(model=None, column=col, row=row, value=value, old=value)
            table._process_event(event)
            # on_edit only fires once the edit's value actually lands in
            # self.value, so simulate that by re-applying the (unchanged)
            # column - as the real ColumnDataSource patch would eventually do.
            table._update_column(col, table.value[col].values)
            assert values[-1] == (col, row, value)

def test_server_edit_event():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    serve_and_request(table)

    wait_until(lambda: bool(table._models))
    ref, (model, _) = list(table._models.items())[0]
    doc = list(table._documents.keys())[0]

    events = []
    table.on_edit(lambda e: events.append(e))

    new_data = dict(model.source.data)
    new_data['B'][1] = 3.14

    # The edit event is sent (and its pending edit registered) before the
    # ColumnDataSource patch that carries the actual value change, matching
    # what the frontend does - on_edit only fires once that patch lands.
    # Both are dispatched asynchronously, so wait for the registration to
    # actually land before triggering the patch that is meant to consume it.
    table._server_event(doc, TableEditEvent(model, 'B', 1, value=3.14, old=1))
    wait_until(lambda: bool(table._pending_edits))
    table._server_change(doc, ref, None, 'data', model.source.data, new_data)

    wait_until(lambda: len(events) == 1)
    assert events[0].value == 3.14
    assert events[0].old == 1


@pytest.mark.parametrize('value', [3.14, np.nan])
def test_tabulator_edit_event_after_patch(document, comm, value):
    # An edit event deferred while the document is busy is processed after the patch.
    table = Tabulator(makeMixedDataFrame())
    model = table.get_root(document, comm)

    events = []
    table.on_edit(lambda e: events.append(e))

    new_data = dict(model.source.data)
    new_data['B'] = new_data['B'].copy()
    new_data['B'][1] = value
    table._process_events({'data': new_data})
    assert events == []

    table._process_event(TableEditEvent(model, 'B', 1, value=value, old=1))

    assert len(events) == 1
    assert events[0].old == 1
    np.testing.assert_equal(events[0].value, value)

    table._process_events({'data': new_data})
    assert len(events) == 1
    assert table._pending_edits == {}


@pytest.mark.parametrize('dtype', ['Float64', 'Int64'])
def test_tabulator_edit_event_after_patch_masked_na(document, comm, dtype):
    table = Tabulator(pd.DataFrame({'A': pd.array([1, 2, 3], dtype=dtype)}))
    model = table.get_root(document, comm)
    events = []
    table.on_edit(events.append)

    table._process_events({'data': dict(model.source.data, A=np.array([1, np.nan, 3]))})
    table._process_event(TableEditEvent(model, 'A', 1, value=np.nan, old=2))

    assert len(events) == 1
    assert table._pending_edits == {}


def test_tabulator_edit_event_revert_before_patch(document, comm):
    # The cell holds the reverted value only because the first patch has not
    # landed, so the second edit must wait instead of firing first.
    table = Tabulator(pd.DataFrame({'A': [1, 2, 3]}))
    model = table.get_root(document, comm)
    events = []
    table.on_edit(events.append)

    table._process_event(TableEditEvent(model, 'A', 1, value=5, old=2))
    table._process_event(TableEditEvent(model, 'A', 1, value=2, old=5))
    assert events == []

    table._process_events({'data': dict(model.source.data, A=np.array([1, 5, 3]))})
    assert [e.value for e in events] == [5, 2]
    assert table._pending_edits == {}


@pytest.mark.parametrize('a, b, expected', [
    (1.5, 1.5, True),
    (1.5, 2.5, False),
    ('a', 'a', True),
    ('a', 'b', False),
    (np.nan, np.nan, True),
    (np.nan, None, True),
    (pd.NA, np.nan, True),
    (pd.NA, pd.NA, True),
    (pd.NaT, np.datetime64('NaT', 'ns'), True),
    (pd.NA, 1, False),
    (np.nan, 0.0, False),
    (None, 'a', False),
    (pd.Timestamp('2020-01-01'), np.datetime64('2020-01-01'), True),
    (dt.datetime(2020, 1, 1), pd.Timestamp('2020-01-01'), True),
    (pd.Timestamp('2020-01-01'), pd.NaT, False),
    (np.array([1, 2]), np.array([1, 2]), False),
    ([1, 2], np.nan, False),
])
def test_tabulator_values_equal(a, b, expected):
    assert _values_equal(a, b) is expected


def test_server_edit_event_from_param():
    class Test(param.Parameterized):

        df = param.DataFrame()

    obj = Test(df=makeMixedDataFrame())
    table = Tabulator.from_param(obj.param.df)

    serve_and_request(table)

    wait_until(lambda: bool(table._models))
    ref, (model, _) = list(table._models.items())[0]
    doc = list(table._documents.keys())[0]

    events = []
    obj.param.watch(events.append, 'df')

    new_data = dict(model.source.data)
    new_data['B'][1] = 3.14

    table._server_change(doc, ref, None, 'data', model.source.data, new_data)

    wait_until(lambda: len(events) == 1)
    assert events[0].old is not events[0].new
    assert events[0].old['B'].iloc[1] == 1
    assert events[0].new['B'].iloc[1] == 3.14


def test_edit_with_datetime_aware_column():
    # https://github.com/holoviz/panel/issues/6673

    # The order of these columns matter, 'B' and 'C' should be first as it's in fact
    # processed first when 'A' is edited.
    data = {
        "B": pd.date_range(start='2024-01-01', end='2024-01-03', freq='D', tz='utc'),
        "C": pd.date_range(start='2024-01-01', end='2024-01-03', freq='D', tz=ZoneInfo('US/Eastern')),
        "A": ['a', 'b', 'c'],
    }
    df = pd.DataFrame(data)

    table = Tabulator(df)

    serve_and_request(table)

    wait_until(lambda: bool(table._models))
    ref, (model, _) = list(table._models.items())[0]
    doc = list(table._documents.keys())[0]

    events = []
    table.on_edit(lambda e: events.append(e))

    new_data = dict(model.source.data)
    new_data['A'][1] = 'new'

    table._server_event(doc, TableEditEvent(model, 'A', 1, value='new', old='b'))
    wait_until(lambda: bool(table._pending_edits))
    table._server_change(doc, ref, None, 'data', model.source.data, new_data)

    wait_until(lambda: len(events) == 1)
    assert events[0].value == 'new'
    assert events[0].old == 'b'


@pytest.fixture
def us_eastern_server(monkeypatch):
    if not hasattr(time, 'tzset'):  # Windows
        yield
        return
    monkeypatch.setenv('TZ', 'US/Eastern')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _edit_dates(df, row, value, **params):
    """
    Sends the 'date' column back the way the client does after a cell edit.
    """
    table = Tabulator(df, **params)
    model = table.get_root()
    values = np.array(model.source.data['date'])
    values[row] = np.nan if value is None else pd.Timestamp(value, tz='UTC').timestamp() * 1000
    table._process_events({'data': {'date': values}})
    return list(table.value['date'])


@pytest.mark.usefixtures('us_eastern_server')
def test_edit_date_column_on_server_behind_utc():
    df = pd.DataFrame({'date': [dt.date(2024, 1, 1), dt.date(2024, 1, 2)]})

    assert _edit_dates(df, 1, '2024-05-05') == [dt.date(2024, 1, 1), dt.date(2024, 5, 5)]


def test_edit_date_column_before_epoch():
    df = pd.DataFrame({'date': [dt.date(1950, 3, 1), dt.date(2024, 1, 2)]})

    assert _edit_dates(df, 1, '1949-05-05') == [dt.date(1950, 3, 1), dt.date(1949, 5, 5)]


@pytest.mark.parametrize('missing', [None, np.nan, pd.NaT, pd.NA])
def test_edit_date_column_with_missing_value(missing):
    dates = pd.Series([dt.date(2024, 1, 1), missing, dt.date(2024, 1, 3)], dtype=object)

    edited = _edit_dates(pd.DataFrame({'date': dates}), 2, '2024-05-05')
    assert edited[::2] == [dt.date(2024, 1, 1), dt.date(2024, 5, 5)]
    assert pd.isna(edited[1])


def test_clear_cell_in_date_column():
    df = pd.DataFrame({'date': [dt.date(2024, 1, 1), dt.date(2024, 1, 2)]})

    assert _edit_dates(df, 1, None) == [dt.date(2024, 1, 1), None]


def test_edit_object_datetime_column_keeps_time():
    times = [dt.datetime(2024, 1, 1, 10, 30), dt.datetime(2024, 1, 2)]
    df = pd.DataFrame({'date': pd.Series(times, dtype=object)})

    assert _edit_dates(df, 1, '2024-05-05 12:00') == [times[0], dt.datetime(2024, 5, 5, 12)]


@pytest.mark.parametrize('index', [None, ['x', 'y', 'z'], [5, 6, 7]])
@pytest.mark.parametrize('params', [{}, {'pagination': 'remote', 'page_size': 3}])
def test_edit_tz_aware_column_keeps_other_rows(index, params):
    # 07:30 UTC on 10 March 2024 falls into the DST gap if read as local time
    times = pd.to_datetime(
        ['2024-01-01 15:00', '2024-03-10 07:30', '2024-03-10 02:30'], utc=True
    ).tz_convert('US/Eastern')
    df = pd.DataFrame({'date': times}, index=index)

    # Tabulator displays tz-aware columns in UTC
    expected = [times[0], times[1], pd.Timestamp('2024-05-05 12:00', tz='UTC')]
    assert _edit_dates(df, 2, '2024-05-05 12:00', **params) == expected


def test_tz_aware_column_sent_back_unchanged_does_not_trigger():
    times = pd.date_range('2024-01-01 10:00', periods=2, tz='US/Eastern')
    table = Tabulator(pd.DataFrame({'date': times}, index=['x', 'y']))
    model = table.get_root()
    events = []
    table.param.watch(events.append, 'value')

    table._process_events({'data': {'date': np.array(model.source.data['date'])}})

    assert events == []

def test_tabulator_cell_click_event():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    values = []
    table.on_click(lambda e: values.append((e.column, e.row, e.value)))

    data = df.reset_index()
    for col in data.columns:
        for row in range(len(data)):
            event = CellClickEvent(model=None, column=col, row=row)
            table._process_event(event)
            assert values[-1] == (col, row, data[col].iloc[row])

def test_server_cell_click_async_event():
    df = makeMixedDataFrame()
    table = Tabulator(df)

    counts = []
    done = [0]
    async def cb(event, count=[0]):
        count[0] += 1
        counts.append(count[0])
        await asyncio.sleep(1)
        count[0] -= 1
        done[0] += 1

    table.on_click(cb)

    serve_and_request(table)

    wait_until(lambda: bool(table._models))
    doc = list(table._models.values())[0][0].document

    data = df.reset_index()
    n_events = len(data.columns) * len(data)
    with set_curdoc(doc):
        for col in data.columns:
            for row in range(len(data)):
                event = CellClickEvent(model=None, column=col, row=row)
                table._process_event(event)

    # Ensure multiple callbacks started concurrently
    wait_until(lambda: len(counts) >= 1 and max(counts) > 1)
    wait_until(lambda: done[0] == n_events)

def test_tabulator_pagination_remote_cell_click_event():
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    values = []
    table.on_click(lambda e: values.append((e.column, e.row, e.value)))

    data = df.reset_index()
    for col in data.columns:
        for p in range(len(df)//2):
            table.page = p+1
            for row in range(2):
                event = CellClickEvent(model=None, column=col, row=row)
                table._process_event(event)
                assert values[-1] == (col, (p*2)+row, data[col].iloc[(p*2)+row])

def test_tabulator_pagination_remote_cell_click_event_with_stream():
    df = makeMixedDataFrame()
    table = Tabulator(df, pagination='remote', page_size=2)

    values = []
    table.on_click(lambda e: values.append((e.column, e.row, e.value)))

    data = df.reset_index()
    for col in data.columns:
        for p in range(len(df)//2):
            table.page = p+1
            for row in range(2):
                event = CellClickEvent(model=None, column=col, row=row)
                table._process_event(event)
                assert values[-1] == (col, (p*2)+row, data[col].iloc[(p*2)+row])
            table.stream(pd.DataFrame([(5.0, 0, 'foo6', df.D.iloc[-1])], columns=df.columns, index=[5]))

def test_tabulator_cell_click_event_error_duplicate_index():
    df = pd.DataFrame(data={'A': [1, 2]}, index=['a', 'a'])
    table = Tabulator(df, sorters=[{'field': 'A', 'sorter': 'number', 'dir': 'desc', 'headerHozAlign': 'right'}])

    values = []
    table.on_click(lambda e: values.append((e.column, e.row, e.value)))

    event = CellClickEvent(model=None, column='y', row=0)
    with pytest.raises(ValueError, match="Found this duplicate index: 'a'"):
        table._process_event(event)

def test_tabulator_styling_empty_dataframe(document, comm):
    df = pd.DataFrame(columns=["A", "B", "C"]).astype({
        "A": float,
        "B": str,
        "C": int,
    })
    table = Tabulator(df)
    table.style.apply(lambda x: [
        "border-color: #dc3545; border-style: solid" for name, value in x.items()
    ], axis=1)

    model = table.get_root(document, comm)

    assert model.styles == {}

    table.value = pd.DataFrame({'A': [3.14], 'B': ['foo'], 'C': [3]})

    assert model.cell_styles['data'] == {
        0: {
            'A': [('border-color', '#dc3545'), ('border-style', 'solid')],
            'B': [('border-color', '#dc3545'), ('border-style', 'solid')],
            'C': [('border-color', '#dc3545'), ('border-style', 'solid')]
        }
    }

def test_tabulator_style_multi_index_dataframe(document, comm):
    # See https://github.com/holoviz/panel/issues/6151
    arrays = [['A', 'A', 'B', 'B'], [1, 2, 1, 2]]
    index = pd.MultiIndex.from_arrays(arrays, names=('Letters', 'Numbers'))
    df = pd.DataFrame({
        'Values': [1, 2, 3, 4],
        'X': [10, 20, 30, 40],
        'Y': [100, 200, 300, 400],
        'Z': [1000, 2000, 3000, 4000]
    }, index=index)

    def color_func(vals):
        return ["background-color: #ff0000;" for v in vals]

    tabulator = Tabulator(df, width=500, height=300)
    tabulator.style.apply(color_func, subset = ['X'])

    model = tabulator.get_root(document, comm)

    assert model.cell_styles['data'] == {
        0: {'X': [('background-color', '#ff0000')]},
        1: {'X': [('background-color', '#ff0000')]},
        2: {'X': [('background-color', '#ff0000')]},
        3: {'X': [('background-color', '#ff0000')]}
    }


def test_tabulator_style_multi_index_columns_keyed_by_field(document, comm):
    df = pd.DataFrame(
        np.ones((2, 2)), columns=pd.MultiIndex.from_tuples([('a', 'b'), ('a', 'c')])
    )
    table = Tabulator(df)
    table.style.map(lambda v: 'color: red', subset=[('a', 'b')])

    model = table.get_root(document, comm)

    assert 'a_b' in [col.field for col in model.columns]
    assert model.cell_styles['data'] == {
        0: {'a_b': [('color', 'red')]},
        1: {'a_b': [('color', 'red')]},
    }


def test_tabulator_style_non_string_column_names_keyed_by_field(document, comm):
    df = pd.DataFrame(np.ones((2, 2)), columns=[1, 2])
    table = Tabulator(df)
    table.style.map(lambda v: 'color: red', subset=[2])

    model = table.get_root(document, comm)

    assert '2' in [col.field for col in model.columns]
    assert set(model.cell_styles['data'][0]) == {'2'}


@mpl_available
def test_tabulator_style_background_gradient_with_frozen_columns(document, comm):
    df = pd.DataFrame(np.random.rand(3, 5), columns=list("ABCDE"))
    table = Tabulator(df, frozen_columns=['A'])
    table.style.background_gradient(
        cmap="RdYlGn_r", vmin=0, vmax=0.5, subset=["A", "C", "D"]
    )

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['A', 'C', 'D']

@mpl_available
def test_tabulator_style_background_gradient_with_frozen_columns_left_and_right(document, comm):
    df = pd.DataFrame(np.random.rand(3, 5), columns=list("ABCDE"))
    table = Tabulator(df, frozen_columns={'A': 'left', 'C': 'right'})
    table.style.background_gradient(
        cmap="RdYlGn_r", vmin=0, vmax=0.5, subset=["A", "C", "D"]
    )

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['A', 'C', 'D']

@mpl_available
def test_tabulator_style_background_with_frozen_index(document, comm):
    df = pd.DataFrame([[1, 2, 3, 4, 5]], columns=list("abcde")).set_index("a")
    table = Tabulator(df, frozen_columns=["a"])
    table.style.background_gradient(vmin=0, vmax=1, subset=["c"])

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['c']


@mpl_available
def test_tabulator_style_background_with_frozen_indexes(document, comm):
    df = pd.DataFrame([[1, 2, 3, 4, 5]], columns=list("abcde")).set_index(["a", "b"])
    table = Tabulator(df, frozen_columns=["a", "b"])
    table.style.background_gradient(vmin=0, vmax=1, subset=["c"])

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['c']


@mpl_available
def test_tabulator_style_background_with_frozen_index_and_column(document, comm):
    df = pd.DataFrame([[1, 2, 3, 4, 5]], columns=list("abcde")).set_index(["a", "d"])
    table = Tabulator(df, frozen_columns=["a", "b"])
    table.style.background_gradient(vmin=0, vmax=1, subset=["c"])

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['c']


@mpl_available
def test_tabulator_style_background_gradient(document, comm):
    df = pd.DataFrame(np.random.rand(3, 5), columns=list("ABCDE"))
    table = Tabulator(df)
    table.style.background_gradient(
        cmap="RdYlGn_r", vmin=0, vmax=0.5, subset=["A", "C", "D"]
    )

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['A', 'C', 'D']

@mpl_available
def test_tabulator_styled_df_with_background_gradient(document, comm):
    df = pd.DataFrame(np.random.rand(3, 5), columns=list("ABCDE")).style.background_gradient(
        cmap="RdYlGn_r", vmin=0, vmax=0.5, subset=["A", "C", "D"]
    )
    table = Tabulator(df)

    model = table.get_root(document, comm)

    assert list(model.cell_styles['data'][0]) == ['A', 'C', 'D']

def test_tabulator_style_bar_drops_width(document, comm):
    df = pd.DataFrame({'A': [1., 2., 3.], 'B': [1, 2, 3]})
    table = Tabulator(df)
    table.style.bar(subset=['A'], color='#d65f5f').set_properties(
        subset=['B'], width='5em', color='red'
    )

    model = table.get_root(document, comm)

    for row in model.cell_styles['data'].values():
        assert all(prop != 'width' for prop, _ in row['A'])
        assert any(prop == 'background' for prop, _ in row['A'])
        assert ('color', 'red') in row['B']

def test_tabulator_editor_property_change(dataframe, document, comm):
    editor = SelectEditor(options=['A', 'B', 'C'])
    table = Tabulator(dataframe, editors={'str': editor})
    model = table.get_root(document, comm)

    model_editor = model.columns[-1].editor
    assert model_editor == {'type': 'SelectEditor', 'options': ['A', 'B', 'C']}

    editor.options = ['D', 'E']
    model_editor = model.columns[-1].editor
    assert model_editor == {'type': 'SelectEditor', 'options': ['D', 'E']}

def test_tabulator_formatter_update(dataframe, document, comm):
    formatter = NumberFormatter(format='0.0000')
    table = Tabulator(dataframe, formatters={'float': formatter})
    model = table.get_root(document, comm)
    model_formatter = model.columns[2].formatter
    assert model_formatter['type'] == 'NumberFormatter'
    assert model_formatter['format'] == '0.0000'

    formatter.format = '0.0'
    model_formatter = model.columns[2].formatter
    assert model_formatter['format'] == '0.0'

def test_tabulator_formatter_field_spec(dataframe, document, comm):
    mapper = LinearColorMapper(palette=['red', 'blue'], low=0, high=10)
    formatter = StringFormatter(text_color=transform('int', mapper), font_style='bold')
    table = Tabulator(dataframe, formatters={'str': formatter})
    model = table.get_root(document, comm)
    model_formatter = model.columns[-1].formatter
    assert model_formatter['text_color'] == {'field': 'int', 'transform': mapper}
    assert model_formatter['font_style'] == {'value': 'bold'}

def test_tabulator_non_editable_index_spec(dataframe, document, comm):
    table = Tabulator(dataframe)
    model = table.get_root(document, comm)
    assert model.columns[0].editor == {'type': 'CellEditor'}

def test_tabulator_sortable_update(dataframe, document, comm):
    table = Tabulator(dataframe, sortable={'int': False})
    model = table.get_root(document, comm)
    assert not model.configuration['columns'][1]['headerSort']

    table.sortable = {'int': True, 'float': False}
    assert model.configuration['columns'][1]['headerSort']
    assert not model.configuration['columns'][2]['headerSort']

def test_tabulator_hidden_columns_fix():
    # Checks for: https://github.com/holoviz/panel/issues/4102
    #             https://github.com/holoviz/panel/issues/5209
    table = Tabulator(pd.DataFrame(), show_index=False)
    table.hidden_columns = ["a", "b", "c"]
    assert table.hidden_columns == ["a", "b", "c"]

@pytest.mark.parametrize('align', [{"x": "right"}, "right"], ids=["dict", "str"])
def test_bokeh_formatter_with_text_align(align):
    # https://github.com/holoviz/panel/issues/5807
    data = pd.DataFrame({"x": [1.1, 2.0, 3.47]})
    formatters = {"x": NumberFormatter(format="0.0")}
    assert formatters["x"].text_align == "left"  # default
    model = Tabulator(data, formatters=formatters, text_align=align)
    columns = model._get_column_definitions("x", data)
    output = columns[0].formatter.text_align
    assert output == "right"

@pytest.mark.parametrize('align', [{"x": "right"}, "right"], ids=["dict", "str"])
def test_bokeh_formatter_with_text_align_conflict(align):
    # https://github.com/holoviz/panel/issues/5807
    data = pd.DataFrame({"x": [1.1, 2.0, 3.47]})
    formatters = {"x": NumberFormatter(format="0.0", text_align="center")}
    model = Tabulator(data, formatters=formatters, text_align=align)
    msg = r"The 'text_align' in Tabulator\.formatters\['x'\] is overridden by Tabulator\.text_align"
    with pytest.warns(RuntimeWarning, match=msg):
        columns = model._get_column_definitions("x", data)
    output = columns[0].formatter.text_align
    assert output == "right"

def test_bokeh_formatter_index_with_no_textalign():
    df = pd.DataFrame({"A": [1, 2, 3], "B": [1, 2, 3]})
    df = df.set_index("A")

    index_format = HTMLTemplateFormatter(
        template='<a href="https://www.google.com/search?code=<%= value %>"><%= value %></a>'
    )

    table = Tabulator(df, formatters={"A": index_format})
    serve_and_request(table)
    wait_until(lambda: bool(table._models))

@pytest.mark.parametrize('text_align', [{"A": "center"}, "center"], ids=["dict", "str"])
def test_bokeh_formatter_column_with_no_textalign_but_text_align_set(document, comm, text_align):
    df = pd.DataFrame({"A": [1, 2, 3]})
    table = Tabulator(
        df,
        formatters=dict(A=HTMLTemplateFormatter(template='<b><%= value %>"></b>')),
        text_align=text_align,
    )

    model = table.get_root(document, comm)
    assert model.configuration['columns'][1]['hozAlign'] == 'center'


def test_selection_cleared_remote_pagination_new_values(document, comm):
    df = pd.DataFrame(range(200))
    table = Tabulator(df, page_size=50, pagination="remote", selectable="checkbox")
    table.selection = [1, 2, 3]

    table.value = df
    assert table.selection == [1, 2, 3]

    table.value = df.copy()
    assert table.selection == []


def test_save_user_columns_configuration(document, comm):
    df = pd.DataFrame({"header": [True, False, True]})
    configuration={"columns": [{"field": "header", "headerTooltip": True}]}
    tabulator = Tabulator(df, configuration=configuration, show_index=False)

    expected = [{
        'field': 'header', 'sorter': 'boolean', 'headerTooltip': True, 'formatter': 'tickCross',
        'formatterParams': {'crossElement': False}, 'hozAlign': 'center', 'headerHozAlign': 'center'
    }]
    model = tabulator.get_root(document, comm)
    assert model.configuration["columns"] == expected

def test_header_filters_categorial_dtype():
    # Test for https://github.com/holoviz/panel/issues/7234
    df = pd.DataFrame({'model': ['A', 'B', 'C', 'D', 'E']})
    df['model'] = df['model'].astype('category')

    widget = Tabulator(df, header_filters=True)
    widget.filters = [{'field': 'model', 'type': 'like', 'value': 'A'}]
    assert widget.current_view.size == 1


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_header_filter_starts(pagination):
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta', 'Alphanumeric']})
    widget = Tabulator(df, header_filters=True, pagination=pagination)

    widget.filters = [{'field': 'word', 'type': 'starts', 'value': 'bet'}]

    assert list(widget.current_view['word']) == ['beta']


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_header_filter_starts_is_case_insensitive(pagination):
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta', 'Alphanumeric']})
    widget = Tabulator(df, header_filters=True, pagination=pagination)

    widget.filters = [{'field': 'word', 'type': 'starts', 'value': 'ALPHA'}]

    assert list(widget.current_view['word']) == ['alpha', 'alphabet', 'Alphanumeric']


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_header_filter_ends(pagination):
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta', 'Alphanumeric']})
    widget = Tabulator(df, header_filters=True, pagination=pagination)

    widget.filters = [{'field': 'word', 'type': 'ends', 'value': 'a'}]

    assert list(widget.current_view['word']) == ['alpha', 'beta']


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_header_filter_ends_is_case_insensitive(pagination):
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta', 'Alphanumeric']})
    widget = Tabulator(df, header_filters=True, pagination=pagination)

    widget.filters = [{'field': 'word', 'type': 'ends', 'value': 'IC'}]

    assert list(widget.current_view['word']) == ['Alphanumeric']


@pytest.mark.parametrize('header_filters', [
    True, {'word': 'input'}, {'word': {'type': 'input', 'func': 'keywords'}}
])
def test_header_filter_keywords_matches_any_keyword(header_filters):
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta']})
    widget = Tabulator(df, header_filters=header_filters)

    widget.filters = [{'field': 'word', 'type': 'keywords', 'value': 'lph bet'}]

    assert list(widget.current_view['word']) == ['alpha', 'alphabet', 'beta']


def test_header_filter_keywords_match_all_needs_every_keyword():
    df = pd.DataFrame({'word': ['alpha', 'alphabet', 'beta']})
    widget = Tabulator(df, header_filters={
        'word': {'type': 'input', 'func': 'keywords', 'matchAll': True}
    })

    widget.filters = [{'field': 'word', 'type': 'keywords', 'value': 'lph bet'}]

    assert list(widget.current_view['word']) == ['alphabet']


@pytest.mark.parametrize(('op', 'value', 'expected'), [
    ('=', 2, [2]),
    ('!=', 2, [1, 3, 4]),
    ('<', 3, [1, 2]),
    ('<=', 2, [1, 2]),
    ('>', 2, [3, 4]),
    ('>=', 3, [3, 4]),
    ('in', [1, 3], [1, 3]),
])
def test_header_filter_comparison_operators(op, value, expected):
    widget = Tabulator(pd.DataFrame({'n': [1, 2, 3, 4]}), header_filters=True)

    widget.filters = [{'field': 'n', 'type': op, 'value': value}]

    assert list(widget.current_view['n']) == expected


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_header_filter_like_on_datetime_matches_that_day(pagination):
    # https://github.com/holoviz/panel/issues/4543
    df = pd.DataFrame({
        'dt': pd.date_range('2023-01-01', periods=6, freq='8h'),
        'j': range(6),
    })
    widget = Tabulator(
        df,
        header_filters={'dt': {'type': 'date', 'func': 'like'}},
        pagination=pagination,
    )

    widget.filters = [{'field': 'dt', 'type': 'like', 'value': '2023-01-01'}]

    assert list(widget.current_view['j']) == [0, 1, 2]


def test_header_filter_like_on_number_matches_the_digits():
    widget = Tabulator(pd.DataFrame({'n': [1, 12, 20]}), header_filters=True)

    widget.filters = [{'field': 'n', 'type': 'like', 'value': '1'}]

    assert list(widget.current_view['n']) == [1, 12]


def test_header_filter_like_stringifies_a_non_string_value():
    widget = Tabulator(pd.DataFrame({'n': [1, 12, 20]}), header_filters=True)

    widget.filters = [{'field': 'n', 'type': 'like', 'value': 1}]

    assert list(widget.current_view['n']) == [1, 12]


def test_header_filter_datetime_equals_keeps_that_timestamp():
    df = pd.DataFrame({'dt': pd.date_range('2023-01-01', periods=6, freq='8h')})
    widget = Tabulator(df, header_filters={'dt': {'type': 'date', 'func': '='}})

    widget.filters = [{'field': 'dt', 'type': '=', 'value': '2023-01-01'}]

    assert list(widget.current_view['dt']) == [pd.Timestamp('2023-01-01')]


@pytest.mark.parametrize('aggs', [{}, {'Country': 'sum'}, {'Country': {'Int': 'sum', 'Float': 'mean'}}])
def test_tabulator_aggregators(document, comm, df_agg, aggs):
    tabulator = Tabulator(df_agg, hierarchical=True, aggregators=aggs)
    tabulator.get_root(document, comm)


@pytest.mark.parametrize('leaves', [
    [2020, 2021], [True, False], pd.date_range('2020', periods=2), [dt.date(2020, 1, 1), dt.date(2021, 1, 1)],
])
def test_tabulator_hierarchical_mixed_index_formatter(document, comm, leaves):
    index = pd.MultiIndex.from_product([['Germany', 'UK'], leaves], names=['Country', 'Year'])
    df = pd.DataFrame({'value': range(4)}, index=index)
    model = Tabulator(df, hierarchical=True).get_root(document, comm)

    index_col = model.columns[0]
    assert index_col.title == 'Index: Country | Year'
    assert index_col.formatter['type'] == 'StringFormatter'
    config = model.configuration['columns'][0]
    assert 'sorter' not in config
    assert 'formatter' not in config

    table = Tabulator(df, hierarchical=True, formatters={'Year': 'plaintext'})
    assert table.get_root(document, comm).configuration['columns'][0]['formatter'] == 'plaintext'


@pytest.mark.parametrize('levels, formatter, sorter', [
    ([1, 2], 'NumberFormatter', 'number'),
    ([True, False], 'StringFormatter', 'boolean'),
    (pd.date_range('2020', periods=2), 'DateFormatter', 'timestamp'),
])
def test_tabulator_hierarchical_same_kind_index_formatter(document, comm, levels, formatter, sorter):
    index = pd.MultiIndex.from_product([levels, levels], names=['group', 'sub'])
    df = pd.DataFrame({'value': range(4)}, index=index)
    model = Tabulator(df, hierarchical=True).get_root(document, comm)

    assert model.columns[0].formatter['type'] == formatter
    config = model.configuration['columns'][0]
    assert config['sorter'] == sorter
    if sorter == 'boolean':
        assert config['formatter'] == 'tickCross'


def _assert_cds_data_equal(actual, expected):
    assert list(actual) == list(expected)
    for col in expected:
        a, e = actual[col], expected[col]
        assert isinstance(a, np.ndarray)
        assert a.dtype == e.dtype, col
        assert a.shape == e.shape, col
        if a.dtype.kind == 'O':
            for av, ev in zip(a, e):
                if ev is pd.NA or (isinstance(ev, float) and np.isnan(ev)):
                    assert av is ev or (isinstance(av, float) and np.isnan(av)), col
                else:
                    assert av == ev, col
        else:
            np.testing.assert_array_equal(a, e, err_msg=col)


def _cds_frames():
    rng = pd.date_range('2020-01-01', periods=3, freq='D')
    return {
        'plain': pd.DataFrame({'a': [1, 2, 3], 'b': [1.5, np.nan, 3.0]}),
        'named_index': pd.DataFrame({'a': [1, 2, 3]}, index=pd.Index([5, 6, 7], name='idx')),
        'index_column': pd.DataFrame({'index': ['A', 'B', 'C'], 'a': [1, 2, 3]}, index=[1, 2, 3]),
        'int_columns': pd.DataFrame(np.arange(6).reshape(3, 2)),
        'multiindex_rows': pd.DataFrame({'a': [1, 2, 3]}, index=pd.MultiIndex.from_tuples(
            [('x', 1), ('x', 2), ('y', 1)], names=['l0', 'l1'])),
        'multiindex_rows_unnamed': pd.DataFrame({'a': [1, 2, 3]}, index=pd.MultiIndex.from_tuples(
            [('x', 1), ('x', 2), ('y', 1)])),
        'multiindex_columns': pd.DataFrame(
            np.arange(6).reshape(3, 2), columns=pd.MultiIndex.from_tuples([('A', 'x'), ('A', 'y')])),
        'categorical': pd.DataFrame({'c': pd.Categorical(['u', 'v', 'u']), 'n': [1, 2, 3]}),
        'categorical_index': pd.DataFrame({'a': [1, 2, 3]}, index=pd.CategoricalIndex(['u', 'v', 'w'])),
        'categorical_columns': pd.DataFrame(
            np.arange(6).reshape(3, 2), columns=pd.CategoricalIndex(['p', 'q'])),
        'datetime_naive': pd.DataFrame({'d': rng, 'a': [1, 2, 3]}),
        'datetime_tz': pd.DataFrame({'d': rng.tz_localize('UTC').tz_convert('Europe/Berlin'), 'a': [1, 2, 3]}),
        'datetime_index': pd.DataFrame({'a': [1, 2, 3]}, index=rng),
        'datetime_tz_index': pd.DataFrame({'a': [1, 2, 3]}, index=rng.tz_localize('US/Eastern')),
        'object': pd.DataFrame({'o': ['a', 1, None], 'a': [1, 2, 3]}),
        'bool': pd.DataFrame({'b': [True, False, True]}),
        'nullable_int': pd.DataFrame({'i': pd.array([1, None, 3], dtype='Int64')}),
        'string_dtype': pd.DataFrame({'s': pd.array(['a', None, 'c'], dtype='string')}),
        'empty': pd.DataFrame({'a': pd.Series([], dtype=float), 's': pd.Series([], dtype=object)}),
        'empty_no_columns': pd.DataFrame(),
    }


@pytest.mark.filterwarnings("ignore:The inplace keyword in DataFrame.reset_index is deprecated")
@pytest.mark.parametrize('name', list(_cds_frames()))
def test_indexed_column_data_matches_bokeh_from_df(name):
    from bokeh.models import ColumnDataSource

    from panel.util.dataframe import indexed_column_data

    df = _cds_frames()[name]
    # bokeh's from_df uses DatetimeIndex.values, deprecated for tz-aware indexes in pandas 3.1
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='DatetimeIndex.values returning an ndarray')
        expected = ColumnDataSource.from_df(df)
    _assert_cds_data_equal(indexed_column_data(df), expected)


def test_indexed_column_data_multiindex_columns_non_string_raises():
    from panel.util.dataframe import indexed_column_data

    df = pd.DataFrame(np.arange(4).reshape(2, 2), columns=pd.MultiIndex.from_tuples([(1, 'x'), (1, 'y')]))
    with pytest.raises(TypeError, match='flatten'):
        indexed_column_data(df)


def test_tabulator_string_dtype_na_does_not_mutate_value(document, comm):
    df = pd.DataFrame({'s': pd.array(['a', None, 'c'], dtype='string')})
    table = Tabulator(df)
    model = table.get_root(document, comm)

    assert model.source.data['s'][1] is None
    assert df['s'].isna().tolist() == [False, True, False]
    assert df['s'][0] == 'a'


def test_tabulator_sort_int_ties_keep_original_order():
    df = pd.DataFrame({'a': [1, 0, 1, 0, 1] * 3, 'b': range(15)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}])
    view = table.current_view
    assert list(view['a']) == [0] * 6 + [1] * 9
    assert list(view.loc[view['a'] == 0, 'b']) == sorted(view.loc[view['a'] == 0, 'b'])
    assert list(view.loc[view['a'] == 1, 'b']) == sorted(view.loc[view['a'] == 1, 'b'])

    table.sorters = [{'field': 'a', 'dir': 'desc'}]
    view = table.current_view
    assert list(view['a']) == [1] * 9 + [0] * 6
    assert list(view.loc[view['a'] == 0, 'b']) == sorted(view.loc[view['a'] == 0, 'b'])
    assert list(view.loc[view['a'] == 1, 'b']) == sorted(view.loc[view['a'] == 1, 'b'])


def test_tabulator_sort_tie_order_is_numeric_not_lexical():
    # 12 ties: a lexical _index tie-break would order "10", "11" before "2"
    df = pd.DataFrame({'a': [0] * 12, 'b': range(12)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}])
    assert list(table.current_view['b']) == list(range(12))
    table.sorters = [{'field': 'a', 'dir': 'desc'}]
    assert list(table.current_view['b']) == list(range(12))


def test_tabulator_sort_floats_with_nans():
    df = pd.DataFrame({'a': [2.0, np.nan, 1.0, np.nan, 2.0, 0.5], 'b': range(6)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}])
    assert list(table.current_view['b']) == [5, 2, 0, 4, 1, 3]
    table.sorters = [{'field': 'a', 'dir': 'desc'}]
    assert list(table.current_view['b']) == [0, 4, 2, 5, 1, 3]


def test_tabulator_sort_strings_case_insensitive_with_ties():
    df = pd.DataFrame({'s': ['b', 'A', 'a', None, 'B', 'a'], 'n': range(6)})
    table = Tabulator(df, sorters=[{'field': 's', 'dir': 'asc'}])
    assert list(table.current_view['n']) == [3, 1, 2, 5, 0, 4]
    table.sorters = [{'field': 's', 'dir': 'desc'}]
    assert list(table.current_view['n']) == [0, 4, 1, 2, 5, 3]


@pytest.mark.parametrize('low,mid,high', [
    (dt.date(2024, 1, 1), dt.date(2024, 2, 1), dt.date(2024, 3, 1)),
    (dt.time(1), dt.time(2), dt.time(3)),
    (Decimal('2'), Decimal('10'), Decimal('30')),
    (2, 10, 30),
], ids=['date', 'time', 'decimal', 'int'])
def test_tabulator_sort_object_column_with_missing(low, mid, high):
    df = pd.DataFrame({'a': pd.Series([high, low, None, mid], dtype=object), 'n': range(4)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}])
    assert list(table.current_view['n']) == [1, 3, 0, 2]
    table.sorters = [{'field': 'a', 'dir': 'desc'}]
    assert list(table.current_view['n']) == [0, 3, 1, 2]


def test_tabulator_sort_mixed_object_column():
    df = pd.DataFrame({'a': pd.Series([10, 'b', 2, 'A', None], dtype=object), 'n': range(5)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}])
    assert list(table.current_view['n']) == [4, 3, 1, 0, 2]


def test_tabulator_sort_categorical_with_missing():
    cats = pd.Categorical(['mid', 'High', None, 'low'], categories=['low', 'mid', 'High'], ordered=True)
    table = Tabulator(pd.DataFrame({'a': cats, 'n': range(4)}), sorters=[{'field': 'a', 'dir': 'asc'}])
    assert list(table.current_view['n']) == [3, 0, 1, 2]


def test_tabulator_sort_multiple_columns():
    df = pd.DataFrame({'a': [1, 0, 1, 0], 'b': ['x', 'y', 'w', 'z'], 'n': range(4)})
    table = Tabulator(df, sorters=[{'field': 'a', 'dir': 'asc'}, {'field': 'b', 'dir': 'desc'}])
    assert list(table.current_view['n']) == [3, 1, 0, 2]


def test_tabulator_sort_named_index_and_hidden_index():
    df = pd.DataFrame({'a': [1, 2, 3]}, index=pd.Index([3, 1, 2], name='idx'))
    table = Tabulator(df, sorters=[{'field': 'idx', 'dir': 'asc'}])
    assert list(table.current_view['a']) == [2, 3, 1]
    table.show_index = False
    assert list(table.current_view['a']) == [2, 3, 1]


def test_tabulator_sort_does_not_copy_or_mutate_without_sorters():
    df = pd.DataFrame({'a': [3, 1, 2]})
    table = Tabulator(df)
    assert table.current_view is df
    table.sorters = [{'field': 'a', 'dir': 'asc'}]
    assert list(table.current_view['a']) == [1, 2, 3]
    assert list(df['a']) == [3, 1, 2]
    assert df.index.name is None


def test_tabulator_unknown_sorter_field_raises():
    table = Tabulator(pd.DataFrame({'a': [1]}), sorters=[{'field': 'missing', 'dir': 'asc'}])
    with pytest.raises(KeyError):
        _ = table.current_view


def test_tabulator_click_event_maps_row_through_processed_data(document, comm):
    df = pd.DataFrame({'a': [10, 20, 30, 40]}, index=['w', 'x', 'y', 'z'])
    table = Tabulator(df)
    table.get_root(document, comm)
    table.add_filter([20, 40], 'a')

    clicks = []
    table.on_click(clicks.append)
    table._process_event(CellClickEvent(model=None, column='a', row=1))

    assert clicks[0].row == 3
    assert clicks[0].value == 40


def test_tabulator_click_event_out_of_bounds_row_falls_back(document, comm):
    df = pd.DataFrame({'a': [10, 20]})
    table = Tabulator(df)
    table.get_root(document, comm)
    clicks = []
    table.on_click(clicks.append)
    table._process_event(CellClickEvent(model=None, column='a', row=1))
    assert clicks[0].row == 1
    with pytest.raises(KeyError):
        table._process_event(CellClickEvent(model=None, column='a', row=5))


@pytest.mark.parametrize('pagination', [None, 'local', 'remote'])
def test_tabulator_identical_data_resend_is_not_processed_as_edit(document, comm, dataframe, pagination):
    table = Tabulator(dataframe.copy(), pagination=pagination, page_size=2)
    model = table.get_root(document, comm)
    calls = []
    process_data = table._process_data
    table._process_data = lambda data: (calls.append(data), process_data(data))  # type: ignore[method-assign]
    edits = []
    table.on_edit(edits.append)

    table.param.trigger('value')
    table.filters = []
    assert calls == []
    assert edits == []

    # A genuine frontend edit afterwards is still processed
    data = {k: (v.copy() if isinstance(v, np.ndarray) else list(v)) for k, v in model.source.data.items()}
    data['int'] = np.array(data['int'], dtype=float)
    data['int'][0] = 99
    table._process_events({'data': data})
    assert len(calls) == 1
    assert table.value['int'].iloc[0] == 99


def test_tabulator_patch_with_local_sorter_patches_in_place(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, sorters=[{'field': 'A', 'dir': 'desc'}])
    model = table.get_root(document, comm)
    resends = []
    table._update_cds = lambda *events: resends.append(events)  # type: ignore[method-assign]

    table.patch({'A': [(0, 7.0), (4, 1.0)], 'C': [(0, 'foo0')]})

    assert resends == []
    np.testing.assert_array_equal(model.source.data['A'], [7., 1., 2., 3., 1.])
    np.testing.assert_array_equal(model.source.data['C'], ['foo0', 'foo2', 'foo3', 'foo4', 'foo5'])
    assert list(table.value['A']) == [7., 1., 2., 3., 1.]
    assert list(table.current_view['A']) == [7., 3., 2., 1., 1.]


def test_tabulator_patch_with_local_header_filter_patches_in_place(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df, header_filters=True, filters=[{'field': 'A', 'type': '>', 'value': '2'}])
    model = table.get_root(document, comm)
    resends = []
    table._update_cds = lambda *events: resends.append(events)  # type: ignore[method-assign]

    table.patch({'A': [(0, 7.0)], 'C': [(4, 'foo9')]})

    assert resends == []
    np.testing.assert_array_equal(model.source.data['A'], [7., 1., 2., 3., 4.])
    np.testing.assert_array_equal(model.source.data['C'], ['foo1', 'foo2', 'foo3', 'foo4', 'foo9'])
    assert list(table.current_view['A']) == [7., 3., 4.]


def test_tabulator_patch_with_python_filter_resends(document, comm):
    df = makeMixedDataFrame()
    table = Tabulator(df)
    model = table.get_root(document, comm)
    table.add_filter((2, 4), 'A')
    np.testing.assert_array_equal(model.source.data['A'], [2., 3., 4.])

    table.patch({'A': [(0, 7.0)]})

    np.testing.assert_array_equal(model.source.data['A'], [2., 3., 4.])
    assert list(table.value['A']) == [7., 1., 2., 3., 4.]


def test_tabulator_patch_remote_pagination_off_first_page(document, comm):
    df = pd.DataFrame({'a': np.arange(100, dtype=float), 'b': [str(i) for i in range(100)]})
    table = Tabulator(df, pagination='remote', page_size=50, page=2)
    model = table.get_root(document, comm)

    table.patch({'a': [(60, -1.0)], 'b': [(60, 'patched')]})

    assert model.source.data['a'][10] == -1.0
    assert model.source.data['b'][10] == 'patched'
    assert table.value.loc[60, 'a'] == -1.0
    assert len(model.source.data['a']) == 50


def test_tabulator_patch_remote_pagination_drops_rows_off_page(document, comm):
    df = pd.DataFrame({'a': np.arange(100, dtype=float)})
    table = Tabulator(df, pagination='remote', page_size=50, page=2)
    model = table.get_root(document, comm)

    table.patch({'a': [(5, -1.0), (99, -2.0)]})

    np.testing.assert_array_equal(model.source.data['a'], list(range(50, 99)) + [-2.0])
    assert table.value.loc[5, 'a'] == -1.0


def test_tabulator_patch_remote_pagination_slice_not_as_index(document, comm):
    df = pd.DataFrame({'a': np.arange(100, dtype=float)})
    table = Tabulator(df, pagination='remote', page_size=50, page=2)
    model = table.get_root(document, comm)

    table.patch({'a': [(slice(48, 52), [-1.0, -2.0, -3.0, -4.0])]}, as_index=False)

    assert model.source.data['a'][0] == -3.0
    assert model.source.data['a'][1] == -4.0
    assert model.source.data['a'][2] == 52.0
    assert list(table.value['a'].iloc[48:52]) == [-1.0, -2.0, -3.0, -4.0]


def test_tabulator_patch_remote_pagination_with_sorter_lands_on_sorted_page(document, comm):
    df = pd.DataFrame({'a': np.arange(100, dtype=float)})
    table = Tabulator(df, pagination='remote', page_size=10, sorters=[{'field': 'a', 'dir': 'desc'}])
    model = table.get_root(document, comm)
    np.testing.assert_array_equal(model.source.data['a'], np.arange(99, 89, -1))

    table.patch({'a': [(3, 1000.0)]})

    assert model.source.data['a'][0] == 1000.0
    assert model.source.data['index'][0] == 3
    assert table.value.loc[3, 'a'] == 1000.0


def test_tabulator_patch_remote_pagination_with_python_filter(document, comm):
    df = pd.DataFrame({'a': np.arange(100, dtype=float)})
    table = Tabulator(df, pagination='remote', page_size=10, page=2)
    model = table.get_root(document, comm)
    table.add_filter(lambda df: df[df.a % 2 == 0])
    np.testing.assert_array_equal(model.source.data['a'], np.arange(20, 40, 2))

    table.patch({'a': [(22, -2.0)]})

    assert model.source.data['a'][1] == -2.0
    assert table.value.loc[22, 'a'] == -2.0


def test_tabulator_cell_styles_accepts_nested_styles(document, comm):
    df = pd.DataFrame({'a': [1.0, -1.0], 'b': [2.0, -2.0]})
    table = Tabulator(df)
    table.style.apply(lambda s: np.where(s > 0, 'color: red', 'color: blue'), subset=['a', 'b'])
    model = table.get_root(document, comm)

    assert model.cell_styles['data'] == {
        0: {'a': [('color', 'red')], 'b': [('color', 'red')]},
        1: {'a': [('color', 'blue')], 'b': [('color', 'blue')]},
    }


def test_tabulator_header_align_follows_column_alignment(document, comm):
    df = pd.DataFrame({
        'int': [1, 2], 'str': ['a', 'b'], 'bool': [True, False],
        'date': pd.to_datetime(['2024-01-01', '2024-01-02']),
    })
    table = Tabulator(df, show_index=False)

    model = table.get_root(document, comm)

    aligns = {c['field']: c.get('headerHozAlign') for c in model.configuration['columns']}
    assert aligns == {'int': 'right', 'str': None, 'bool': 'center', 'date': 'right'}


def test_tabulator_header_align_follows_text_align(document, comm):
    df = pd.DataFrame({'int': [1, 2], 'str': ['a', 'b']})
    table = Tabulator(df, show_index=False, text_align={'int': 'left', 'str': 'center'})

    model = table.get_root(document, comm)

    aligns = {c['field']: c.get('headerHozAlign') for c in model.configuration['columns']}
    assert aligns == {'int': 'left', 'str': 'center'}


def test_tabulator_header_align_explicit_overrides_text_align(document, comm):
    df = pd.DataFrame({'int': [1, 2], 'float': [1.5, 2.5]})
    table = Tabulator(
        df, show_index=False, text_align={'float': 'center'},
        header_align={'int': 'center', 'float': 'left'}
    )

    model = table.get_root(document, comm)

    aligns = {c['field']: c.get('headerHozAlign') for c in model.configuration['columns']}
    assert aligns == {'int': 'center', 'float': 'left'}


def test_tabulator_header_align_skips_tabulator_formatters(document, comm):
    df = pd.DataFrame({'progress': [10, 20], 'custom': [1.0, 2.0]})
    table = Tabulator(
        df, show_index=False,
        formatters={'progress': {'type': 'progress'}, 'custom': NumberFormatter(format='0.0')}
    )

    model = table.get_root(document, comm)

    aligns = {c['field']: c.get('headerHozAlign') for c in model.configuration['columns']}
    assert aligns == {'progress': None, 'custom': None}


def test_tabulator_header_align_index_stays_left(document, comm):
    df = pd.DataFrame({'value': [1, 2]}, index=pd.Index([10, 20], name='id'))
    table = Tabulator(df)

    model = table.get_root(document, comm)

    aligns = {c['field']: c.get('headerHozAlign') for c in model.configuration['columns']}
    assert aligns == {'id': None, 'value': 'right'}


def test_tabulator_theme_change_keeps_native_design_stylesheets(document, comm):
    from bokeh.models import ImportedStyleSheet

    from panel.theme import Native

    table = Tabulator(pd.DataFrame({'a': [1, 2]}), design=Native)
    model = table.get_root(document, comm)

    table.theme = 'midnight'

    urls = [s.url for s in model.stylesheets if isinstance(s, ImportedStyleSheet)]
    assert any('/css/loading.css' in url for url in urls)
    assert any(url.endswith('native.css') for url in urls)
    assert any(url.endswith('tabulator_midnight.min.css') for url in urls)
    assert not any(url.endswith('tabulator_simple.min.css') for url in urls)


@pytest.fixture(params=['pandas', 'polars', 'pyarrow'])
def table_module(request):
    return pytest.importorskip(request.param)


@pytest.fixture
def table_backend(table_module):
    return table_module.table if table_module.__name__ == 'pyarrow' else table_module.DataFrame


@pytest.mark.parametrize('field, op, value, expected', [
    ('i', '=', 'nan', []),
    ('i', '!=', np.nan, [0, 1, 2]),
    ('i', '<', 'nan', []),
    ('i', 'in', [1, 'nan'], [0]),
    ('i', '=', '1.0', [0]),
    ('i', '=', '1e1', [2]),
    ('i', '=', 1.5, []),
    ('i', '<', '1.5', [0]),
    ('i', '>=', 1.5, [1, 2]),
    ('i', 'in', [1.5, 2.5], []),
    ('i', 'in', ['1.0', 2.5, '1e1'], [0, 2]),
    ('i', 'in', [], [0, 1, 2]),
    ('b', '=', 'false', [1]),
    ('b', 'in', ['false', '0'], [1]),
    ('f', 'in', ['1.5', '2'], [0, 1]),
    ('id', '=', str(2**53 + 1), [1]),
    ('id', 'in', [str(2**53 + 1), 1.5], [1]),
    ('u', '>', -1, [0, 1, 2]),
    ('u', '=', str(2**64 - 1), [2]),
    ('u', '<', str(2**64), [0, 1, 2]),
    ('u', 'in', [-1, '1', str(2**64)], [1]),
    ('u', 'in', [0, str(2**64 - 1)], [0, 2]),
    ('small', 'in', [0, str(2**63)], [0]),
    ('f', '>', '1.5', [1]),
])
def test_tabulator_numeric_header_filters(table_backend, field, op, value, expected):
    df = table_backend({
        'row': [0, 1, 2], 'i': [1, 2, 10], 'b': [True, False, True], 'f': [1.5, 2., None],
        'id': [2**53, 2**53 + 1, 2**53 + 2], 'u': np.array([0, 1, 2**64 - 1], dtype='uint64'),
        'small': np.array([0, 1, 255], dtype='uint8'),
    })
    table = Tabulator(df, pagination='remote', filters=[{'field': field, 'type': op, 'value': value}])
    assert list(table._data['row']) == expected


@pytest.mark.parametrize('field, op, value, expected', [
    ('i', 'in', [1, None], [0]),
    ('u', 'in', [1, None], [1]),
    ('b', 'in', [True, None], [0]),
    ('f', 'in', [1.5, None], [0]),
    ('i', 'in', [None], []),
    ('i', '!=', 1.5, [0, 1]),
    ('i', '=', 1.5, []),
    ('u', '>', -1, [0, 1]),
    ('u', '<', -1, []),
    ('b', '=', 'false', [1]),
])
def test_tabulator_nullable_numeric_header_filters(table_module, field, op, value, expected):
    data = {
        'row': [0, 1, 2], 'i': [1, 2, None], 'u': [0, 1, None],
        'b': [True, False, None], 'f': [1.5, 2., None],
    }
    if table_module is pd:
        df = pd.DataFrame(data).astype({'i': 'Int64', 'u': 'UInt64', 'b': 'boolean'})
    elif table_module.__name__ == 'polars':
        df = table_module.DataFrame(data, schema_overrides={'u': table_module.UInt64})
    else:
        data['u'] = table_module.array(data['u'], type=table_module.uint64())
        df = table_module.table(data)
    table = Tabulator(df, pagination='remote', filters=[{'field': field, 'type': op, 'value': value}])
    assert list(table._data['row']) == expected


def test_tabulator_invalid_integer_header_filter(table_backend):
    filters = [{'field': 'i', 'type': '=', 'value': 'abc'}]
    with pytest.raises(ValueError, match='abc'):
        Tabulator(table_backend({'i': [1]}), pagination='remote', filters=filters)


@pytest.mark.parametrize('op, message', [('bogus', 'not recognized'), ('regex', 'not supported')])
def test_tabulator_invalid_numeric_header_filter(table_backend, op, message):
    filters = [{'field': 'i', 'type': op, 'value': str(2**100)}]
    with pytest.raises(ValueError, match=message):
        Tabulator(table_backend({'i': [1]}), pagination='remote', filters=filters)


def test_tabulator_header_filter_fractional_value_on_int_column():
    df = pd.DataFrame({'i': [1, 2, 3]})
    table = Tabulator(df, pagination='remote')
    table.filters = [{'field': 'i', 'type': '=', 'value': 1.5}]
    assert len(table._processed) == 0


def test_tabulator_header_filter_false_string_on_bool_column():
    df = pd.DataFrame({'b': [True, False, True]})
    table = Tabulator(df, pagination='remote')
    table.filters = [{'field': 'b', 'type': '=', 'value': 'false'}]
    assert list(table._processed['b']) == [False]


def _block_first_value_event(table):
    entered, release = threading.Event(), threading.Event()

    def block(event):
        if not entered.is_set():
            entered.set()
            release.wait(5)

    table.param.watch(block, 'value')
    return entered, release


def test_tabulator_concurrent_edits_from_other_thread_not_dropped(dataframe):
    table = Tabulator(dataframe)
    entered, release = _block_first_value_event(table)
    edit_a = threading.Thread(target=table._process_events, args=({'data': {'int': [5, 7, 9]}},))
    edit_a.start()
    try:
        assert entered.wait(5)
        table._process_events({'data': {'str': ['C', 'B', 'A']}})
    finally:
        release.set()
        edit_a.join(5)

    assert list(table.value['int']) == [5, 7, 9]
    assert list(table.value['str']) == ['C', 'B', 'A']


def test_tabulator_filter_from_other_thread_synced_during_edit(dataframe, document, comm):
    table = Tabulator(dataframe)
    model = table.get_root(document, comm)
    entered, release = _block_first_value_event(table)
    edit = threading.Thread(target=table._process_events, args=({'data': {'int': [5, 7, 9]}},))
    edit.start()
    try:
        assert entered.wait(5)
        table.add_filter(lambda df: df[df['int'] > 6])
    finally:
        release.set()
        edit.join(5)

    assert list(model.source.data['int']) == [7, 9]


def test_tabulator_multiindex_editable(document, comm):
    df = pd.DataFrame(
        {'A': [1, 2, 3, 4], 'B': [10, 20, 30, 40]},
        index=pd.MultiIndex.from_tuples(
            [('A', 'a'), ('A', 'b'), ('B', 'a'), ('B', 'b')],
            names=['Level1', 'Level2'],
        ),
    )

    table = Tabulator(df)
    model = table.get_root(document, comm=comm)
    assert model.editable is True

    edits = []
    table.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))
    data = {k: list(v) for k, v in table._get_data()[1].items()}
    data['A'][1] = 99
    table._process_event(TableEditEvent(model, column='A', row=1, value=99, old=2))
    table._process_data(data)

    assert table.value.iloc[1]['A'] == 99
    assert edits == [('A', 1, 2, 99)]

    hier_table = Tabulator(df, hierarchical=True)
    hier_model = hier_table.get_root(document, comm=comm)
    assert hier_model.editable is False
    hier_hidden = Tabulator(df, hierarchical=True, show_index=False)
    hier_hidden_model = hier_hidden.get_root(document, comm=comm)
    assert hier_hidden_model.editable is False


@pytest.mark.parametrize('show_index', [True, False])
@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
def test_tabulator_multiindex_remote_pagination_filtered_edit(document, comm, show_index, order):
    df = pd.DataFrame(
        {'A': ['A', 'A', 'B', 'B'], 'B': [10, 20, 30, 40]},
        index=pd.MultiIndex.from_tuples(
            [('A', 'a'), ('A', 'b'), ('B', 'a'), ('B', 'b')],
            names=['Level1', 'Level2'],
        ),
    )

    table = Tabulator(
        df, pagination='remote', page_size=2, header_filters=True, show_index=show_index
    )
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))
    table.filters = [{'field': 'A', 'type': '=', 'value': 'B'}]
    data = {k: list(v) for k, v in model.source.data.items()}
    data['A'][0] = 'Q'
    event = TableEditEvent(model, column='A', row=0, value='Q', old='B')
    if order == 'event_first':
        table._process_event(event)
        assert edits == []
        table._process_events({'data': data})
    else:
        table._process_events({'data': data})
        assert edits == []
        table._process_event(event)

    assert table.value.iloc[2]['A'] == 'Q'
    assert edits == [('A', 2, 'B', 'Q')]
    assert table._pending_edits == {}
    table._process_events({'data': data})
    assert edits == [('A', 2, 'B', 'Q')]


def test_tabulator_multiindex_datetime_remote_pagination_filtered_edit():
    dates = pd.date_range('2024-01-01', periods=4, freq='D')
    df = pd.DataFrame(
        {'A': ['A', 'A', 'B', 'B']},
        index=pd.MultiIndex.from_arrays([dates, ['a', 'b', 'a', 'b']], names=['Date', 'Level2']),
    )

    table = Tabulator(
        df, pagination='remote', page_size=2, header_filters=True, show_index=True
    )
    edits = []
    table.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))
    table.filters = [{'field': 'A', 'type': '=', 'value': 'B'}]
    data = {k: list(v) for k, v in table._get_data()[1].items()}
    # Simulate browser sending datetime index values as epoch milliseconds
    data['Date'] = [int(pd.Timestamp(v).value // 10**6) for v in data['Date']]
    table._process_event(TableEditEvent(None, column='A', row=0, value='Q', old='B'))
    data['A'][0] = 'Q'
    table._process_data(data)

    assert table.value.iloc[2]['A'] == 'Q'
    assert edits == [('A', 2, 'B', 'Q')]


@pytest.mark.parametrize('pagination', [None, 'remote'])
def test_tabulator_multiindex_index_level_filter_edit_callback(pagination):
    df = pd.DataFrame(
        {'A': [1, 2, 3, 4], 'B': [10, 20, 30, 40]},
        index=pd.MultiIndex.from_tuples(
            [('A', 'a'), ('A', 'b'), ('B', 'a'), ('B', 'b')],
            names=['Level1', 'Level2'],
        ),
    )

    table = Tabulator(df, pagination=pagination, header_filters=True)
    edits = []
    table.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))
    table.filters = [{'field': 'Level2', 'type': '=', 'value': 'b'}]
    data = {k: list(v) for k, v in table._get_data()[1].items()}
    row = 0 if pagination == 'remote' else 1
    table._process_event(TableEditEvent(None, column='A', row=row, value=99, old=2))
    data['A'][row] = 99
    table._process_data(data)

    assert table.value.iloc[1]['A'] == 99
    assert edits == [('A', 1, 2, 99)]


@pytest.mark.parametrize('order', ['event_first', 'patch_first'])
def test_tabulator_multiindex_keywords_match_all_remove_second_keyword(document, comm, order):
    df = pd.DataFrame(
        {'A': ['red blue', 'green yellow', 'red blue']},
        index=pd.MultiIndex.from_tuples([('a', 0), ('a', 1), ('b', 0)], names=['L1', 'L2']),
    )

    table = Tabulator(
        df,
        pagination='remote',
        page_size=2,
        header_filters={'A': {'type': 'input', 'func': 'keywords', 'matchAll': True}},
    )
    model = table.get_root(document, comm)
    edits = []
    table.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))
    table.filters = [{'field': 'A', 'type': 'keywords', 'value': 'red blue'}]
    data = {k: list(v) for k, v in model.source.data.items()}
    data['A'][0] = 'red'
    event = TableEditEvent(model, column='A', row=0, value='red', old='red blue')
    if order == 'event_first':
        table._process_event(event)
        table._process_events({'data': data})
    else:
        table._process_events({'data': data})
        table._process_event(event)

    assert table.value.iloc[0]['A'] == 'red'
    assert edits == [('A', 0, 'red blue', 'red')]
    assert ('a', 0) in table.current_view.index


def test_tabulator_hierarchical_editable_updates_on_value_change(document, comm):
    multi_df = pd.DataFrame(
        {'A': [1, 2]},
        index=pd.MultiIndex.from_tuples([('A', 'a'), ('A', 'b')], names=['L1', 'L2']),
    )
    flat_df = pd.DataFrame({'A': [1, 2]})

    table = Tabulator(None, hierarchical=True, show_index=False)
    model = table.get_root(document, comm)
    assert model.editable is True

    table.value = multi_df
    assert model.editable is False

    table.value = flat_df
    assert model.editable is True

    table.disabled = True
    assert model.editable is False
    table.value = multi_df
    assert model.editable is False
    table.value = flat_df
    assert model.editable is False

    table.disabled = False
    assert model.editable is True
    table.value = multi_df
    assert model.editable is False
