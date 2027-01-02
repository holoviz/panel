import datetime as dt

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from bokeh.document import Document

from panel.models import ReactiveESM
from panel.models.vizzu import VIZZU_VERSION
from panel.pane import Vizzu

DATA = {"x": ["a", "b"], "y": [1.0, 2.0]}


@pytest.fixture(params=["polars", "pyarrow"])
def frame(request):
    if request.param == "polars":
        pl = pytest.importorskip("polars")
        return pl.DataFrame(DATA)
    pa = pytest.importorskip("pyarrow")
    return pa.table(DATA)


def test_can_import_version():
    assert VIZZU_VERSION


def test_vizzu_applies():
    assert Vizzu.applies(DATA) == 0
    assert Vizzu.applies({}) is None
    assert Vizzu.applies(pd.DataFrame(DATA)) == 0
    assert Vizzu.applies({"x": "not-a-list"}) is False
    assert Vizzu.applies(42) is False


def test_vizzu_applies_indexless(frame):
    assert Vizzu.applies(frame) == 0


def test_vizzu_initial_selection(document, comm):
    vizzu = Vizzu(DATA, selection=[1])
    model = vizzu.get_root(document, comm)

    assert model.data._source.selected.indices == [1]
    vizzu.selection = [0]
    assert model.data._source.selected.indices == [0]


def test_vizzu_dict_and_dataframe_data(document, comm):
    vizzu = Vizzu(DATA)
    model = vizzu.get_root(document, comm)

    assert isinstance(model, ReactiveESM)
    assert list(model.data._source.data) == ["x", "y"]
    np.testing.assert_array_equal(model.data._source.data["y"], [1.0, 2.0])
    assert model.data._columns == [
        {"name": "x", "type": "dimension"},
        {"name": "y", "type": "measure"},
    ]

    df = pd.DataFrame(DATA)
    vizzu_df = Vizzu(df)
    model_df = vizzu_df.get_root(document, comm)
    assert "x" in model_df.data._source.data
    assert "y" in model_df.data._source.data
    assert "index" in model_df.data._source.data


def test_vizzu_subclass(document):
    class CustomVizzu(Vizzu):
        pass

    model = CustomVizzu(DATA).get_root(document)
    document.add_root(model)
    assert model.class_name == "Vizzu"
    assert model.data._source.document is document
    np.testing.assert_array_equal(model.data._source.data["y"], DATA["y"])


def test_vizzu_none_object(document, comm):
    vizzu = Vizzu()
    model = vizzu.get_root(document, comm)
    assert model.data._source.data == {}
    assert model.data._columns == []


def test_vizzu_column_types_and_inference(document, comm):
    data = {
        "cat": ["a", "b"],
        "val": [1, 2],
        "flag": [True, False],
        "day": [dt.date(2025, 1, 1), dt.date(2025, 1, 2)],
        "ts": np.array(["2025-01-01", "2025-01-02"], dtype="datetime64[D]"),
    }
    vizzu = Vizzu(data, column_types={"val": "dimension"})
    model = vizzu.get_root(document, comm)

    by_name = {c["name"]: c["type"] for c in model.data._columns}
    assert by_name == {
        "cat": "dimension",
        "val": "dimension",
        "flag": "dimension",
        "day": "datetime",
        "ts": "datetime",
    }

    vizzu.column_types = {}
    by_name = {c["name"]: c["type"] for c in model.data._columns}
    assert by_name["val"] == "measure"


def test_vizzu_empty_list_column_is_dimension():
    """An empty list is not a sequence of dates (holoviz/panel#9455)."""
    vizzu = Vizzu(pd.DataFrame({"tags": [[], ["a", "b"]], "val": [1, 2]}))
    columns = {col["name"]: col["type"] for col in vizzu._columns}
    assert columns["tags"] == "dimension"
    assert columns["val"] == "measure"


@pytest.mark.parametrize("tags", [[[], ["a"]], [[], []], [[1], [2]]])
def test_vizzu_list_valued_dict_column(tags):
    assert Vizzu({"tags": tags})._columns == [{"name": "tags", "type": "dimension"}]


def test_vizzu_nullable_boolean_is_dimension():
    vizzu = Vizzu(pd.DataFrame({"flag": [True, None]}))
    assert {"name": "flag", "type": "dimension"} in vizzu._columns


def test_vizzu_indexless_data(frame, document, comm):
    vizzu = Vizzu(frame)
    model = vizzu.get_root(document, comm)

    assert list(model.data._source.data) == ["x", "y"]
    np.testing.assert_array_equal(model.data._source.data["y"], [1.0, 2.0])
    assert model.data._columns == [
        {"name": "x", "type": "dimension"},
        {"name": "y", "type": "measure"},
    ]


def test_vizzu_indexless_stream_and_patch(frame, document, comm):
    vizzu = Vizzu(frame)
    model = vizzu.get_root(document, comm)

    vizzu.stream({"x": ["c"], "y": [3.0]})
    vizzu.patch({"y": [(0, 10.0)]})

    assert type(vizzu.object) is type(frame)
    np.testing.assert_array_equal(model.data._source.data["y"], [10.0, 2.0, 3.0])
    np.testing.assert_array_equal(model.data._source.data["x"], ["a", "b", "c"])


def test_vizzu_pandas_stream_and_patch(document, comm):
    df = pd.DataFrame(DATA)
    vizzu = Vizzu(df)
    model = vizzu.get_root(document, comm)

    vizzu.stream(pd.DataFrame({"x": ["c"], "y": [3.0]}))
    vizzu.patch({"y": [(0, 10.0)]})

    np.testing.assert_array_equal(model.data._source.data["y"], [10.0, 2.0, 3.0])
    np.testing.assert_array_equal(model.data._source.data["x"], ["a", "b", "c"])


@pytest.mark.parametrize(("column", "value"), [("y", 10.0), ("x", "ab")])
def test_vizzu_pandas_slice_patch(document, comm, column, value):
    """Bokeh 3.11 requires one value per patched row (holoviz/panel#9462)."""
    vizzu = Vizzu(pd.DataFrame(DATA))
    source = vizzu.get_root(document, comm).data._source
    with patch.object(type(source), "patch", wraps=source.patch) as apply_patch:
        vizzu.patch({column: [(slice(0, 2), value)]})
    apply_patch.assert_called_once_with({column: [(slice(0, 2), [value, value])]})
    np.testing.assert_array_equal(source.data[column], [value, value])


def test_vizzu_dict_stream_and_patch(document, comm):
    vizzu = Vizzu({"x": ["a", "b"], "y": [1.0, 2.0]})
    model = vizzu.get_root(document, comm)

    vizzu.stream({"x": ["c"], "y": [3.0]})
    vizzu.patch({"y": [(0, 10.0)]})

    np.testing.assert_array_equal(model.data._source.data["y"], [10.0, 2.0, 3.0])
    np.testing.assert_array_equal(model.data._source.data["x"], ["a", "b", "c"])


def test_vizzu_stream_before_render(document, comm):
    """New views must include all rows streamed before they were created."""
    vizzu = Vizzu({"x": [1]})
    vizzu.stream({"x": [2]})
    vizzu.stream({"x": [3]})
    model = vizzu.get_root(document, comm)
    np.testing.assert_array_equal(model.data._source.data["x"], [1, 2, 3])


def test_vizzu_stream_rollover(document, comm):
    vizzu = Vizzu({"x": [1, 2]})
    model = vizzu.get_root(document, comm)
    vizzu.stream({"x": [3]}, rollover=2)
    np.testing.assert_array_equal(model.data._source.data["x"], [2, 3])


def test_vizzu_animate(document, comm):
    vizzu = Vizzu(DATA, config={"x": "x", "y": "y", "geometry": "rectangle"})
    model = vizzu.get_root(document, comm)

    vizzu.animate({"geometry": "circle"})
    assert vizzu.config == {"x": "x", "y": "y", "geometry": "circle"}
    assert model.data.config["geometry"] == "circle"

    vizzu.animate({"config": {"geometry": "area"}, "style": {"plot": {"paddingLeft": "5em"}}}, 300)
    assert vizzu.duration == 300
    assert vizzu.config["geometry"] == "area"
    assert vizzu.style == {"plot": {"paddingLeft": "5em"}}

    vizzu.animate({"config": {"title": "Updated"}}, {"duration": "0.2s", "easing": "ease-in"})
    assert vizzu.animation == {"duration": "0.2s", "easing": "ease-in"}
    assert vizzu.config["title"] == "Updated"

    vizzu.animate({"data": {"x": ["d", "e"], "y": [4.0, 5.0]}})
    np.testing.assert_array_equal(model.data._source.data["y"], [4.0, 5.0])

    with pytest.raises(ValueError, match="Could not update"):
        vizzu.animate({"config": {"geometry": "line"}, "invalid_key": {}})


def test_vizzu_click_callbacks():
    received = []
    vizzu = Vizzu(DATA, on_click=received.append)

    extra = []
    vizzu.on_click(extra.append)

    payload = {"categories": {"x": "a"}, "values": {"y": 1.0}}
    vizzu._handle_msg({"type": "click", "data": payload})

    assert vizzu.click == payload
    assert received == [payload]
    assert extra == [payload]


def test_vizzu_ignores_missing_click_data():
    received = []
    vizzu = Vizzu(DATA, on_click=received.append)
    vizzu._handle_msg({"type": "click"})
    vizzu._handle_msg({"type": "click", "data": None})
    assert not received


def test_vizzu_clone_and_multiple_documents(comm):
    vizzu = Vizzu(DATA, config={"x": "x", "y": "y"}, duration=300, tooltip=True)
    cloned = vizzu.clone()

    assert cloned.config == vizzu.config
    assert cloned.duration == 300
    assert cloned.tooltip is True

    doc1, doc2 = Document(), Document()
    m1 = vizzu.get_root(doc1, comm)
    m2 = vizzu.get_root(doc2, comm)
    assert m1.data._source is not m2.data._source


def test_vizzu_controls():
    vizzu = Vizzu(DATA, config={"x": "x", "y": "y"})
    controls = vizzu.controls(jslink=True)
    assert controls is not None
    assert "_columns" not in vizzu._linkable_params
    assert "_source" not in vizzu._linkable_params
    assert "config" in vizzu._linkable_params
    assert "duration" in vizzu._linkable_params
    assert "tooltip" in vizzu._linkable_params
