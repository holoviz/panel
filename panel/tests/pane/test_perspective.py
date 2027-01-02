import numpy as np
import pytest

from bokeh.document.events import ColumnsPatchedEvent

from panel.models.esm import DataEvent, ReactiveESM
from panel.models.perspective import PerspectiveClickEvent
from panel.pane import Perspective
from panel.pane.perspective import PERSPECTIVE_VERSION, THEMES, Plugin

data = {
    0: ['1981 01 01 00   161    28 10173   270    21     0     0     0',
        '1981 01 01 01   111    33 10175   270    21     0     0 -9999',
        '1981 01 01 02   111    39 10183   330    26     0     0 -9999',
        '1981 01 01 03    94    39 10192 -9999     0     0     0 -9999',
        '1981 01 01 04    72    39 10196 -9999     0     0     0 -9999'],
    'year': [1981, 1981, 1981, 1981, 1981],
 }


def test_perspective_rejects_unsupported_object():
    with pytest.raises(ValueError, match='does not support objects of type'):
        Perspective('not tabular')


def test_perspective_rejects_unsupported_object_on_assignment():
    psp = Perspective(data)

    with pytest.raises(ValueError, match='does not support objects of type'):
        psp.object = 'not tabular'


def test_perspective_int_cols(document, comm):
    psp = Perspective(
        data, columns=[0], aggregates={0: 'mean'}, sort=[[0, 'desc']],
        group_by=[0], split_by=[0], filters=[[0, '==', 'None']]
    )

    model = psp.get_root(document, comm)
    assert '0' in model.source.data
    assert model.columns == ['0']
    assert model.group_by == ['0']
    assert model.split_by == ['0']
    assert model.aggregates == {'0': 'mean'}
    assert model.filters == [['0', '==', 'None']]
    assert model.sort == [['0', 'desc']]

    psp2 = Perspective(data)

    psp2._process_events({
        'columns': ['0'],
        'group_by': ['0'],
        'split_by': ['0'],
        'aggregates': {'0': 'mean'},
        'filters': [['0', '==', 'None']],
        'sort': [['0', 'desc']]
    })

    assert psp2.columns == [0]
    assert psp2.group_by == [0]
    assert psp2.split_by == [0]
    assert psp2.aggregates == {0: 'mean'}
    assert psp2.sort == [[0, 'desc']]
    assert psp2.filters == [[0, '==', 'None']]

def test_perspective_can_drag_to_filter():
    # Given
    msg = {'filters': [['Curve', '==', None, 'integer', 'sum']]}
    # When
    actual = Perspective()._process_property_change(msg)
    # Then
    assert actual == msg

def test_perspective_can_filter_to_value():
    # Given
    msg = {'filters': [['Curve', '==', 4]]}
    # When
    actual = Perspective()._process_property_change(msg)
    # Then
    assert actual == msg

def test_perspective_can_drag_to_sort():
    # Given
    msg = {'sort': [['Curve']]}
    # When
    actual = Perspective()._process_property_change(msg)
    # Then
    assert actual == msg

def test_perspective_can_sort_desc():
    # Given
    msg = {'sort': [['Curve', 'desc']]}
    # When
    actual = Perspective()._process_property_change(msg)
    # Then
    assert actual == msg


def _polars_frame(data):
    pl = pytest.importorskip('polars')
    return pl.DataFrame(data)


def _pyarrow_frame(data):
    pa = pytest.importorskip('pyarrow')
    return pa.table(data)


def _pandas_frame(data):
    pd = pytest.importorskip('pandas')
    return pd.DataFrame(data)


def _column(df, col):
    from panel.util.dataframe import to_narwhals
    return to_narwhals(df)[col].to_list()


@pytest.fixture(params=[_polars_frame, _pyarrow_frame], ids=['polars', 'pyarrow'])
def indexless_backend(request):
    return request.param


@pytest.mark.parametrize('backend', [_pandas_frame, _polars_frame, _pyarrow_frame])
def test_perspective_applies_dataframe(backend):
    assert Perspective.applies(backend({'a': [1, 2]})) == 0


def test_perspective_indexless_frame(indexless_backend, document, comm):
    import datetime as dt

    df = indexless_backend({
        'int': [1, 2], 'float': [1.5, 2.5], 'str': ['a', 'b'], 'bool': [True, False],
        'datetime': [dt.datetime(2020, 1, 1), dt.datetime(2020, 1, 2)],
    })
    psp = Perspective(df, columns=['int', 'str'])

    model = psp.get_root(document, comm)

    assert list(model.source.data) == ['int', 'float', 'str', 'bool', 'datetime']
    assert list(model.source.data['int']) == [1, 2]
    assert list(model.source.data['str']) == ['a', 'b']
    assert model.schema == {
        'int': 'integer', 'float': 'float', 'str': 'string', 'bool': 'boolean',
        'datetime': 'datetime',
    }
    assert model.columns == ['int', 'str']


def test_perspective_polars_categorical(document, comm):
    pl = pytest.importorskip('polars')
    df = pl.DataFrame({'cat': ['a', 'b']}, schema={'cat': pl.Categorical})

    model = Perspective(df).get_root(document, comm)

    assert model.schema == {'cat': 'string'}
    assert list(model.source.data['cat']) == ['a', 'b']


@pytest.mark.parametrize('rollover', [None, 2])
def test_perspective_indexless_stream(indexless_backend, rollover, document, comm):
    df = indexless_backend({'a': [1, 2], 'b': ['x', 'y']})
    psp = Perspective(df)
    model = psp.get_root(document, comm)
    events = []
    psp.param.watch(events.append, 'object')

    psp.stream({'a': [3], 'b': ['z']}, rollover=rollover)

    expected = [1, 2, 3][-(rollover or 3):]
    assert type(psp.object) is type(df)
    assert _column(psp.object, 'a') == expected
    assert list(model.source.data['a']) == expected
    assert len(events) == 1


def test_perspective_pandas_stream_does_not_duplicate(document, comm):
    psp = Perspective(_pandas_frame({'a': [1, 2]}))
    model = psp.get_root(document, comm)

    psp.stream({'a': [3]})

    assert list(model.source.data['a']) == [1, 2, 3]


@pytest.mark.parametrize('rollover', [None, 2])
def test_perspective_pandas_stream_shares_columns(document, comm, rollover):
    pd = pytest.importorskip('pandas', minversion='3.0.0')
    psp = Perspective(pd.DataFrame({'a': [1, 2], 'b': [np.nan, 2.5]}))
    model = psp.get_root(document, comm)

    psp.stream({'a': [3], 'b': [3.5]}, rollover=rollover)

    assert list(psp.object.columns) == ['a', 'b']
    assert list(model.source.data['a']) == [1, 2, 3][-(rollover or 3):]
    for col in psp.object.columns:
        assert np.shares_memory(psp.object[col].to_numpy(), model.source.data[col])


def test_perspective_pandas_stream_keeps_index(document, comm):
    psp = Perspective(_pandas_frame({'a': [1, 2]}))
    psp.get_root(document, comm)

    psp.stream({'a': [3]})

    assert list(psp.object.columns) == ['a']
    model = psp.get_root(document, comm)
    assert list(model.source.data['index']) == [0, 1, 2]


@pytest.mark.parametrize('stream', [{'a': [1]}, {'a': 1}])
def test_perspective_pandas_stream_into_empty(document, comm, stream):
    pd = pytest.importorskip('pandas')
    psp = Perspective(pd.DataFrame({'a': []}, dtype='int64'))
    model = psp.get_root(document, comm)

    psp.stream(stream)

    assert list(model.source.data['index']) == [0]
    assert list(model.source.data['a']) == [1]


@pytest.mark.parametrize('kind', ['scalar', 'series', 'columns'])
@pytest.mark.parametrize('initial, rollover', [([], 1), ([1, 2], 1), ([1, 2], 2)])
def test_perspective_pandas_row_rollover(document, comm, kind, initial, rollover):
    pd = pytest.importorskip('pandas')
    frame = pd.DataFrame({'a': initial}, index=pd.Index(initial, name='row', dtype='int64'), dtype='int64')
    psp = Perspective(frame)
    models = [psp.get_root(document, comm) for _ in range(2)]
    row = {'scalar': {'a': 3}, 'series': pd.Series({'a': 3}), 'columns': {'a': [3]}}

    psp.stream(row[kind], rollover=rollover)

    models.append(psp.get_root(document, comm))
    expected = (initial + [3])[-rollover:]
    index = expected.copy() if initial else [0]
    assert list(psp.object['a']) == expected
    assert list(psp.object.index) == index
    psp.patch({'a': [(0, 10)]})
    expected[0] = 10
    assert list(psp.object['a']) == expected
    for model in models:
        assert list(model.source.data['row']) == index
        assert list(model.source.data['a']) == expected


def test_perspective_pandas_patch_does_not_write_streamed_columns(document, comm):
    psp = Perspective(_pandas_frame({'a': [1, 2]}))
    model = psp.get_root(document, comm)
    psp.stream({'a': [3]})
    old = model.source.data['a']

    psp.patch({'a': [(1, 20)]})

    assert list(old) == [1, 2, 3]
    assert list(model.source.data['a']) == [1, 20, 3]
    assert list(psp.object['a']) == [1, 20, 3]


def test_perspective_object_replaces_data_once(document):
    from bokeh.document.events import ColumnDataChangedEvent

    psp = Perspective({'a': [1, 2]})
    model = psp.get_root(document)
    document.add_root(model)
    events = []
    document.on_change(events.append)

    psp.object = {'a': [3]}

    assert model.source.data == {'a': [3]}
    assert len([e for e in events if isinstance(e, ColumnDataChangedEvent)]) == 1


def test_perspective_pandas_queued_shrink(server_document):
    from bokeh.document import Document
    from bokeh.document.events import (
        ColumnDataChangedEvent, ColumnsStreamedEvent,
    )

    from panel.io.state import set_curdoc

    psp = Perspective(_pandas_frame({'a': [0, 1, 2, 3, 4]}))
    server_document.session_context.session = None
    model = psp.get_root(server_document)
    server_document.add_root(model)
    events = []
    server_document.on_change(events.append)
    with set_curdoc(Document()):
        psp.stream({'a': [5]}, rollover=3)
        psp.stream({'a': [6]}, rollover=3)
    callback, = server_document.session_callbacks
    callback.callback()

    replace, stream = [e for e in events if isinstance(e, (ColumnDataChangedEvent, ColumnsStreamedEvent))]
    assert isinstance(replace, ColumnDataChangedEvent)
    assert list(replace.data['a']) == [3, 4, 5]
    assert isinstance(stream, ColumnsStreamedEvent)
    assert list(stream.data['a']) == [6]
    assert list(model.source.data['a']) == [4, 5, 6]


def test_perspective_pandas_queued_updates(server_document):
    from bokeh.document import Document
    from bokeh.document.events import ColumnsPatchedEvent, ColumnsStreamedEvent

    from panel.io.state import set_curdoc

    psp = Perspective(_pandas_frame({'a': [10, 11]}))
    server_document.session_context.session = None
    model = psp.get_root(server_document)
    server_document.add_root(model)
    events = []
    server_document.on_change(events.append)

    with set_curdoc(Document()):
        psp.stream({'a': [12]}, rollover=3)
        psp.patch({'a': [(1, 20)]})
        psp.stream({'a': [13]}, rollover=3)
    callback, = server_document.session_callbacks
    callback.callback()

    events = [e for e in events if isinstance(e, (ColumnsStreamedEvent, ColumnsPatchedEvent))]
    assert [type(e) for e in events] == [ColumnsStreamedEvent, ColumnsPatchedEvent, ColumnsStreamedEvent]
    assert [e.rollover for e in events if isinstance(e, ColumnsStreamedEvent)] == [3, 3]
    assert list(model.source.data['a']) == [20, 12, 13]
    assert list(model.source.data['index']) == [1, 2, 3]


@pytest.mark.parametrize('backend', [_pandas_frame, _polars_frame, _pyarrow_frame])
def test_perspective_stream_new_view(backend, document, comm):
    psp = Perspective(backend({'a': [1, 2]}))
    psp.get_root(document, comm)

    psp.stream({'a': [3]})

    model = psp.get_root(document, comm)
    assert list(model.source.data['a']) == [1, 2, 3]


def test_perspective_indexless_patch(indexless_backend, document, comm):
    df = indexless_backend({'a': [1, 2, 3], 'b': ['x', 'y', 'z']})
    psp = Perspective(df)
    model = psp.get_root(document, comm)

    psp.patch({'a': [(0, 10), (slice(1, 3), [20, 30])], 'b': [(1, 'Y')]})

    assert type(psp.object) is type(df)
    assert _column(psp.object, 'a') == [10, 20, 30]
    assert _column(psp.object, 'b') == ['x', 'Y', 'z']
    assert list(model.source.data['a']) == [10, 20, 30]
    assert list(model.source.data['b']) == ['x', 'Y', 'z']


def test_perspective_pandas_patch_dict(document, comm):
    pd = pytest.importorskip('pandas')
    df = pd.DataFrame({'a': [1, 2, 3], 'b': ['x', 'y', 'z']})
    psp = Perspective(df)
    model = psp.get_root(document, comm)

    psp.patch({'a': [(0, 10), (slice(1, 3), [20, 30])], 'b': [(1, 'Y')]})

    assert psp.object is df
    assert df.to_dict('list') == {'a': [10, 20, 30], 'b': ['x', 'Y', 'z']}
    assert list(model.source.data['a']) == [10, 20, 30]
    assert list(model.source.data['b']) == ['x', 'Y', 'z']


def test_perspective_patch_slice_scalar(document):
    pd = pytest.importorskip("pandas")
    psp = Perspective(pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}))
    model = psp.get_root(document)
    document.add_root(model)
    events = []
    document.on_change(events.append)

    psp.patch({"b": [(slice(0, 2), "w")]})

    event, = (e for e in events if isinstance(e, ColumnsPatchedEvent))
    assert event.patches == {"b": [(slice(0, 2), ["w", "w"])]}

    assert psp.object["b"].tolist() == ["w", "w", "z"]
    assert list(model.source.data["b"]) == ["w", "w", "z"]


def test_perspective_pandas_patch_dataframe_custom_index(document, comm):
    pd = pytest.importorskip('pandas')
    psp = Perspective(pd.DataFrame({'a': [1, 2, 3]}, index=[10, 20, 30]))
    model = psp.get_root(document, comm)

    psp.patch(pd.DataFrame({'a': [5]}, index=[20]))

    assert psp.object['a'].tolist() == [1, 5, 3]
    assert list(model.source.data['a']) == [1, 5, 3]


def test_perspective_pandas_patch_series(document, comm):
    pd = pytest.importorskip('pandas')
    psp = Perspective(pd.DataFrame({'a': [1, 2], 'b': ['x', 'y']}))
    model = psp.get_root(document, comm)

    psp.patch(pd.Series({'index': 1, 'a': 9, 'b': 'z'}))

    assert psp.object.to_dict('list') == {'a': [1, 9], 'b': ['x', 'z']}
    assert list(model.source.data['b']) == ['x', 'z']


def test_perspective_dict_patch(document, comm):
    psp = Perspective({'a': np.array([1, 2])})
    model = psp.get_root(document, comm)

    psp.patch({'a': [(0, 5)]})

    assert list(psp.object['a']) == [5, 2]
    assert list(model.source.data['a']) == [5, 2]


def test_perspective_theme_follows_config_theme():
    from panel.config import config
    with config.set(theme='dark'):
        assert Perspective(data).theme == 'pro-dark'
        assert Perspective(data, theme='nord').theme == 'nord'
    assert Perspective(data).theme == 'pro'


@pytest.mark.parametrize('theme, expected', [
    ('material', 'pro'), ('material-dark', 'pro-dark'), ('velvet', 'velvet'),
])
def test_perspective_theme_on_model(document, comm, theme, expected):
    psp = Perspective(data, theme=theme)

    model = psp.get_root(document, comm)

    assert model.theme == expected


def test_perspective_click_event_dispatch(document):
    received = []
    psp = Perspective(data, on_click=received.append)
    model = psp.get_root(document)
    psp._process_event(DataEvent(model, {
        "type": "click",
        "config": {"filter": []},
        "column_names": ["year"],
        "row": {"year": 1981},
    }))
    assert received[0].model is model
    assert len(received) == 1
    assert isinstance(received[0], PerspectiveClickEvent)
    assert received[0].config == {"filter": []}
    assert received[0].column_names == ["year"]
    assert received[0].row == {"year": 1981}
    assert "PerspectiveClickEvent" in repr(received[0])


def test_perspective_controls():
    psp = Perspective(data)
    controls = psp.controls(jslink=True)
    assert controls is not None
    assert "_schema" not in psp._linkable_params
    assert "_source" not in psp._linkable_params
    assert "plugin" in psp._linkable_params
    assert "theme" in psp._linkable_params


def test_perspective_imports():
    from panel.models import perspective
    from panel.pane import perspective as pane

    assert Perspective is pane.Perspective
    assert not hasattr(perspective, 'Perspective')
    assert PerspectiveClickEvent is pane.PerspectiveClickEvent
    assert PERSPECTIVE_VERSION == perspective.PERSPECTIVE_VERSION
    assert Plugin.GRID.value == 'datagrid'
    assert set(THEMES) == {*perspective.PERSPECTIVE_THEMES, 'material', 'material-dark'}


def test_perspective_stylesheets(document):
    initial = '.pnx-perspective-viewer { border: 1px solid red; }'
    updated = '.pnx-perspective-viewer { border: 2px solid blue; }'
    pane = Perspective({'A': [1]}, stylesheets=[initial])
    model = pane.get_root(document)
    assert initial in model.stylesheets

    pane.stylesheets = [updated]
    assert updated in model.stylesheets
    assert initial not in model.stylesheets


def test_perspective_model_aliases(document):
    pane = Perspective({'A': [1, 2]}, selection=[1])
    model = pane.get_root(document)
    assert isinstance(model, ReactiveESM)
    assert model.source is model.data.source
    assert model.source.selected.indices == [1]
    assert model.schema == {'A': 'integer'}
    pane.object = {'B': ['one']}
    assert model.schema == {'B': 'string'}
    assert model.source.data == {'B': ['one']}
    pane.selection = [0]
    assert model.source.selected.indices == [0]


@pytest.mark.parametrize('plugin', ['d3_y_bar', 'box', 'density', 'map_scatter'])
def test_perspective_plugin(document, comm, plugin):
    psp = Perspective(data, plugin=plugin)

    model = psp.get_root(document, comm)

    assert model.plugin == plugin


def test_perspective_unset_columns(document, comm):
    psp = Perspective(data, columns=['year'])

    model = psp.get_root(document, comm)
    psp.columns = None

    assert model.columns is None
