import json

import numpy as np
import pandas as pd
import pytest

try:
    import pydeck
except ImportError:
    pydeck = None

pydeck_available = pytest.mark.skipif(pydeck is None, reason="requires pydeck")

from bokeh.core.serialization import Serializer

from panel.models.esm import ReactiveESM as _BkReactiveESM
from panel.pane import PaneBase, panel
from panel.pane.deckgl import (
    BASEMAPS, DeckGL, DeckGLClickEvent, DeckGLHoverEvent,
)


@pytest.fixture
def json_input():
    return (
        '{"initialViewState": {"bearing": -27.36, "latitude": 52.2323, '
        '"longitude": -1.415, "maxZoom": 15, "minZoom": 5, "pitch": 40.5, '
        '"zoom": 6}, "layers": [{"@@type": "HexagonLayer", "autoHighlight": '
        'true, "coverage": 1, "data": "https://raw.githubusercontent.com/'
        'uber-common/deck.gl-data/master/examples/3d-heatmap/heatmap-data.csv", '
        '"elevationRange": [0, 3000], "elevationScale": 50, "extruded": true, '
        '"getPosition": "@@=[lng, lat]", "id": "18a4e022-062c-428f-877f-c8c089472297", '
        '"pickable": true}], "mapStyle": "mapbox://styles/mapbox/dark-v9", '
        '"views": [{"@@type": "MapView", "controller": true}]}'
    )


def test_constructor_from_json(json_input, document, comm):
    mapbox_api_key = 'test-token'
    data = json.loads(json_input)
    expected_layers = data.pop("layers")
    expected_view_state = data.pop("initialViewState")

    pane = DeckGL(json_input, mapbox_api_key=mapbox_api_key, tooltips=True)
    model = pane.get_root(document, comm=comm)

    assert isinstance(model, _BkReactiveESM)
    assert model.data.spec == data
    assert model.data.layers == expected_layers
    assert model.data.initialViewState == expected_view_state
    assert model.data.mapbox_api_key == mapbox_api_key
    assert model.data.tooltips is True

    pane._cleanup(model)
    assert pane._models == {}


@pydeck_available
def test_get_pydeck_pane_type_from_deck():
    deck = pydeck.Deck()
    pane_type = PaneBase.get_pane_type(deck)
    assert pane_type is DeckGL
    assert type(panel(deck)) is DeckGL


@pydeck_available
def test_pydeck_pane_deck(document, comm):
    deck = pydeck.Deck(tooltip=True, api_keys={"mapbox": "ABC"})
    pane = DeckGL(deck)

    model = pane.get_root(document, comm=comm)
    assert isinstance(model, _BkReactiveESM)
    assert pane._models[model.ref["id"]][0] is model
    # Older pydeck releases emit a MapView with a controller; newer ones put controller and
    # showError at the top level instead.
    spec = dict(model.data.spec)
    views = spec.pop("views", None)
    controller = spec.pop("controller", None)
    spec.pop("showError", None)
    assert spec.pop("tooltip", True) is True
    assert spec == {
        "mapProvider": "carto",
        "mapStyle": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    }
    assert controller is True or views == [{"@@type": "MapView", "controller": True}]
    assert model.data.mapbox_api_key == deck.mapbox_key
    assert model.data.tooltips == deck._tooltip

    new_deck = pydeck.Deck(tooltip=False)
    pane.object = new_deck

    assert pane._models[model.ref["id"]][0] is model
    assert model.data.tooltips == new_deck._tooltip

    pane._cleanup(model)
    assert pane._models == {}


@pydeck_available
@pytest.mark.parametrize("server", [False, True], ids=["comm", "held-server"])
def test_pydeck_settings_do_not_carry_over(document, comm, monkeypatch, server):
    """Deck settings belong to the current object, not the pane's defaults."""
    monkeypatch.setattr(pydeck.settings, "configuration", '{"id": 1}')
    pane = DeckGL(pydeck.Deck(tooltip={"text": "A"}, api_keys={"mapbox": "first"}))
    if server:
        pane.server_doc(document)
        model = document.roots[0]
    else:
        model = pane.get_root(document, comm=comm)

    for tooltip, key, configuration in [({"text": "B"}, "second", '{"id": 2}'), (False, None, "")]:
        monkeypatch.setattr(pydeck.settings, "configuration", configuration)
        layer = pydeck.Layer("ScatterplotLayer", data=[{"x": 1}])
        deck = pydeck.Deck(layers=[layer], tooltip=tooltip)
        deck.mapbox_key = key
        if server:
            document.hold()
        pane.object = deck
        if server:
            document.unhold()

        assert model.data.tooltips == tooltip
        assert model.data.mapbox_api_key == (key or "")
        assert model.data.configuration == configuration
        assert len(model.data.data_sources) == 1
        assert pane._data_sources == []
        assert pane.tooltips is True
        assert pane.mapbox_api_key is None
        assert pane.configuration == ""


@pydeck_available
@pytest.mark.parametrize("tooltips", [False, {"points": {"text": "{name}"}}])
def test_pydeck_pane_tooltips_override_deck_default(document, comm, tooltips):
    pane = DeckGL(pydeck.Deck(), tooltips=tooltips)
    model = pane.get_root(document, comm=comm)
    assert model.data.tooltips == tooltips
    pane.object = pydeck.Deck()
    assert model.data.tooltips == tooltips


@pydeck_available
@pytest.mark.parametrize(
    ("name", "override", "default", "expected"),
    [
        ("tooltips", False, True, {"text": "A"}),
        ("configuration", '{"id": 2}', "", '{"id": 1}'),
        ("mapbox_api_key", "second", None, "first"),
        ("mapbox_api_key", "", None, "first"),
    ],
)
@pytest.mark.parametrize("at_init", [True, False], ids=["constructor", "assignment"])
def test_pydeck_pane_override(document, comm, monkeypatch, name, override, default, expected, at_init):
    """Pane overrides survive a deck update until reset to the parameter default."""
    monkeypatch.setattr(pydeck.settings, "configuration", '{"id": 1}')
    deck = pydeck.Deck(tooltip={"text": "A"}, api_keys={"mapbox": "first"})
    pane = DeckGL(deck, **({name: override} if at_init else {}))
    model = pane.get_root(document, comm=comm)
    if not at_init:
        setattr(pane, name, override)
    assert getattr(model.data, name) == override
    pane.map_style = "blank"
    assert getattr(model.data, name) == override
    assert "mapboxKey" not in model.data.spec
    setattr(pane, name, default)
    assert getattr(model.data, name) == expected
    assert getattr(pane, name) == default


def test_deckgl_does_not_change_input_views(document, comm):
    view = {"@@type": "MapView", "width": None, "height": None}
    model = DeckGL({"views": [view]}).get_root(document, comm=comm)
    assert model.data.spec["views"] == [{"@@type": "MapView"}]
    assert view == {"@@type": "MapView", "width": None, "height": None}


def test_duck_typed_pydeck_transform(document, comm):
    class FakeViewState:
        def __init__(self):
            self.latitude = 37.7749
            self.longitude = -122.4194
            self.zoom = 10
            self.min_zoom = None

        def to_json(self):
            return "{}"

    class FakeWidget:
        tooltip = {"text": "{name}"}
        configuration = "{}"

    class FakeDeck:
        def __init__(self):
            self.mapbox_key = "KEY123"
            self.deck_widget = FakeWidget()
            self.initial_view_state = FakeViewState()
            self.map_style = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"
            self.layers = [{"@@type": "ScatterplotLayer", "data": [{"x": 1, "y": 2}]}]
            self.views = [{"@@type": "MapView", "width": None, "height": None, "controller": True}]

    pane = DeckGL(None)
    pane.param.update(object=None)
    transformed = pane._transform_object(FakeDeck())
    assert transformed["mapbox_api_key"] == "KEY123"
    assert transformed["tooltip"] == {"text": "{name}"}
    assert transformed["configuration"] == "{}"
    assert transformed["data"]["initialViewState"] == {
        "latitude": 37.7749,
        "longitude": -122.4194,
        "zoom": 10,
    }
    assert transformed["data"]["views"] == [{"@@type": "MapView", "controller": True}]

    pane.object = FakeDeck()
    model = pane.get_root(document, comm=comm)
    pane.tooltips = {"text": "Override"}
    pane.tooltips = True
    assert model.data.tooltips == {"text": "{name}"}


def test_mapbox_api_key_cleared(document, comm):
    pane = DeckGL({"layers": []}, mapbox_api_key="ABC")
    model = pane.get_root(document, comm=comm)
    pane.mapbox_api_key = None
    assert model.data.mapbox_api_key == ""


def test_deckgl_public_imports(panel_ui):
    import panel as pn

    from panel.models.deckgl import DECKGL_VERSION
    from panel.pane.deckgl import DECKGL_VERSION as version

    assert pn.pane.DeckGL is panel_ui.DeckGL is DeckGL
    assert DECKGL_VERSION == version


@pydeck_available
def test_deckgl_with_standalone_package(document):
    external = pytest.importorskip("panel_deckgl")
    deck = pydeck.Deck()
    builtin = panel(deck)
    other = external.DeckGL(deck)
    assert type(builtin) is DeckGL
    assert type(other) is not DeckGL
    assert builtin.get_root(document).data.spec == other.get_root(document).data._spec


def test_deckgl_empty_constructor(document, comm):
    pane = DeckGL()

    model = pane.get_root(document, comm)

    assert (model.width, model.height) == (600, 400)
    assert model.data.throttle == {"view": 200, "hover": 200}
    assert model.data.tooltips is True
    assert model.data.click_state == model.data.hover_state == model.data.view_state == {}
    assert model.data.layers == []
    assert model.data.initialViewState == {}
    assert model.data.spec == {}
    assert model.data.data_sources == []

    pane._cleanup(model)
    assert pane._models == {}


def test_deckgl_construct_layer(document, comm):
    pane = DeckGL({"layers": [{"data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]}]})

    model = pane.get_root(document, comm)

    assert model.data.layers == [{"data": 0}]
    assert len(model.data.data_sources) == 1
    data = model.data.data_sources[0].data
    assert np.array_equal(data["a"], np.array([1, 3]))
    assert np.array_equal(data["b"], np.array([2, 7]))


def test_deckgl_construct_dataframe_layer(document, comm):
    df = pd.DataFrame({"lng": [-122.4, -122.5], "lat": [37.7, 37.8]})
    pane = DeckGL({"layers": [{"@@type": "ScatterplotLayer", "data": df}]})

    model = pane.get_root(document, comm)

    assert model.data.layers == [{"@@type": "ScatterplotLayer", "data": 0}]
    assert len(model.data.data_sources) == 1
    data = model.data.data_sources[0].data
    assert np.array_equal(data["lng"], np.array([-122.4, -122.5]))
    assert np.array_equal(data["lat"], np.array([37.7, 37.8]))


def test_deckgl_update_layer(document, comm):
    layer = {"data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]}
    pane = DeckGL({"layers": [layer]})

    model = pane.get_root(document, comm)

    cds = model.data.data_sources[0]
    old_data = cds.data
    a_vals = cds.data["a"]
    layer["data"] = [{"a": 1, "b": 3}, {"a": 3, "b": 9}]
    pane.param.trigger("object")

    assert cds.data["a"] is a_vals
    assert cds.data is old_data
    assert np.array_equal(cds.data["b"], np.array([3, 9]))


def test_deckgl_update_layer_columns(document, comm):
    layer = {"data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]}
    pane = DeckGL({"layers": [layer]})

    model = pane.get_root(document, comm)

    cds = model.data.data_sources[0]
    old_data = cds.data
    layer["data"] = [{"c": 1, "b": 3}, {"c": 3, "b": 9}]
    pane.param.trigger("object")

    assert "a" not in cds.data
    assert cds.data is not old_data
    assert np.array_equal(cds.data["b"], np.array([3, 9]))
    assert np.array_equal(cds.data["c"], np.array([1, 3]))


def test_deckgl_source_change_sees_updated_accessor(document):
    pane = DeckGL({"layers": [{"data": [{"a": 1}], "getRadius": "@@=a"}]})
    model = pane.get_root(document)
    document.add_root(model)
    cds, = model.data.data_sources
    accessors = []

    def record_accessor(event):
        if event.model is cds:
            accessors.append(model.data.layers[0]["getRadius"])

    document.on_change(record_accessor)
    pane.object = {"layers": [{"data": [{"b": 2}], "getRadius": "@@=b"}]}

    assert accessors == ["@@=b"]


def test_deckgl_append_layer(document, comm):
    layer = {"data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]}
    pane = DeckGL({"layers": [layer]})

    model = pane.get_root(document, comm)

    pane.object["layers"].append({"data": [{"c": 1, "b": 3}, {"c": 3, "b": 9}]})
    pane.param.trigger("object")

    assert len(model.data.layers) == 2
    assert len(model.data.data_sources) == 2
    cds1, cds2 = model.data.data_sources
    old_data = cds1.data
    a_vals, b_vals = old_data["a"], old_data["b"]
    layer1, layer2 = model.data.layers
    assert layer1["data"] == 0
    assert layer2["data"] == 1

    assert cds1.data is old_data
    assert cds1.data["a"] is a_vals
    assert cds1.data["b"] is b_vals
    assert np.array_equal(cds2.data["b"], np.array([3, 9]))
    assert np.array_equal(cds2.data["c"], np.array([1, 3]))


def test_deckgl_multiple_layers_keep_source_order(document, comm):
    first = {"id": "first", "data": [{"a": 1}, {"a": 2}]}
    second = {"id": "second", "data": [{"a": 3}, {"a": 4}]}
    pane = DeckGL({"layers": [first, second]})

    model = pane.get_root(document, comm)

    assert model.data.layers == [
        {"id": "first", "data": 0},
        {"id": "second", "data": 1},
    ]

    first["data"] = [{"a": 5}, {"a": 6}]
    second["data"] = [{"a": 7}, {"a": 8}]
    pane.param.trigger("object")

    assert np.array_equal(model.data.data_sources[0].data["a"], np.array([5, 6]))
    assert np.array_equal(model.data.data_sources[1].data["a"], np.array([7, 8]))


def test_deckgl_insert_layer(document, comm):
    layer = {"data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]}
    pane = DeckGL({"layers": [layer]})

    model = pane.get_root(document, comm)

    pane.object["layers"].insert(0, {"data": [{"c": 1, "b": 3}, {"c": 3, "b": 9}]})
    pane.param.trigger("object")

    assert len(model.data.layers) == 2
    assert len(model.data.data_sources) == 2
    cds1, cds2 = model.data.data_sources
    old_data = cds1.data
    a_vals, b_vals = old_data["a"], old_data["b"]
    layer1, layer2 = model.data.layers
    assert layer1["data"] == 1
    assert layer2["data"] == 0

    assert cds1.data is old_data
    assert cds1.data["a"] is a_vals
    assert cds1.data["b"] is b_vals
    assert np.array_equal(cds2.data["b"], np.array([3, 9]))
    assert np.array_equal(cds2.data["c"], np.array([1, 3]))


@pydeck_available
def test_pydeck_mapbox_api_key_issue_5790(document, comm):
    deck_wo_key = pydeck.Deck()
    pane_w_key = DeckGL(deck_wo_key, mapbox_api_key="ABC")

    model = pane_w_key.get_root(document, comm=comm)
    assert model.data.mapbox_api_key == "ABC"


@pydeck_available
def test_pydeck_no_min_max_zoom_issue_5790(document, comm):
    state_w_no_min_max_zoom = {
        "latitude": 37.7749,
        "longitude": -122.4194,
        "zoom": 10,
        "bearing": 0,
        "pitch": 0,
    }
    view_state = pydeck.ViewState(**state_w_no_min_max_zoom)
    deck = pydeck.Deck(initial_view_state=view_state)
    pane = DeckGL(deck)

    model = pane.get_root(document, comm=comm)
    assert model.data.initialViewState == state_w_no_min_max_zoom


@pydeck_available
def test_pydeck_type_string_can_be_serialized_issue_5790(document, comm):
    serializer = Serializer(references=document.models.synced_references)
    data = [
        {
            "name": "24th St. Mission (24TH)",
            "code": "24",
            "address": "2800 Mission Street, San Francisco CA 94110",
            "entries": 12817,
            "exits": 12529,
        }
    ]

    layer = pydeck.Layer(
        "TextLayer",
        data,
        get_text_anchor=pydeck.types.String("middle"),
        get_alignment_baseline=pydeck.types.String("center"),
        size_units=pydeck.types.String("meters"),
    )
    deck = pydeck.Deck(layers=[layer])
    pane = DeckGL(deck)

    model = pane.get_root(document, comm=comm)
    serializer.serialize(model)
    assert pydeck.types.String in Serializer._encoders


@pytest.mark.parametrize(
    "paths",
    [
        [[[6.1, 46.1], [6.1, 46.2], [6.2, 46.2]]] * 4,
        [[[6.1, 46.1], [6.2, 46.2]], [[6.3, 46.3], [6.3, 46.4], [6.4, 46.4]]],
    ],
    ids=["equal-length", "ragged"],
)
def test_deckgl_nested_path_columns_keep_row_structure_issue_3953(document, comm, paths):
    records = [{"coordinates": path} for path in paths]
    pane = DeckGL({"layers": [{"@@type": "PathLayer", "data": records}]})

    model = pane.get_root(document, comm)

    column = model.data.data_sources[0].data["coordinates"]
    assert column.dtype == object
    assert column.shape == (len(paths),)
    for row, path in zip(column, paths):
        assert np.array_equal(row, path)


def test_deckgl_controls_jslink(document, comm):
    pane = DeckGL({"layers": []})
    controls = pane.controls(jslink=True)
    model = controls.get_root(document, comm=comm)
    assert model is not None
    assert panel(pane) is pane


def test_basemaps_presets_and_map_style(document, comm):
    assert "carto-positron" in BASEMAPS
    assert "openfreemap-liberty" in BASEMAPS
    assert "osm" in BASEMAPS
    assert "blank" in BASEMAPS

    pane = DeckGL({"layers": [], "mapStyle": "carto-dark-matter"}, map_style="carto-positron")
    model = pane.get_root(document, comm=comm)
    assert model.data.spec["mapStyle"] == BASEMAPS["carto-positron"]

    pane.map_style = "osm"
    assert model.data.spec["mapStyle"] == BASEMAPS["osm"]
    assert model.data.spec["mapStyle"] is not BASEMAPS["osm"]

    custom_style = {"version": 8, "sources": {}, "layers": []}
    pane.map_style = custom_style
    assert model.data.spec["mapStyle"] == custom_style

    pane_from_spec = DeckGL({"layers": [], "mapStyle": "openfreemap-liberty"})
    model2 = pane_from_spec.get_root(document, comm=comm)
    assert model2.data.spec["mapStyle"] == BASEMAPS["openfreemap-liberty"]


def test_interleaved_param(document, comm):
    pane = DeckGL({"layers": []}, map_style="blank", interleaved=True)
    model = pane.get_root(document, comm=comm)
    assert model.data.interleaved is True

    pane.interleaved = False
    assert model.data.interleaved is False


def test_polars_dataframe_layer(document, comm):
    pl = pytest.importorskip("polars")
    df = pl.DataFrame(
        {
            "lng": [-122.4, -122.5],
            "lat": [37.7, 37.8],
            "name": ["A", "B"],
        }
    )
    pane = DeckGL({"layers": [{"@@type": "ScatterplotLayer", "data": df}]})
    model = pane.get_root(document, comm=comm)

    assert model.data.layers == [{"@@type": "ScatterplotLayer", "data": 0}]
    cds = model.data.data_sources[0]
    assert "index" not in cds.data
    assert np.array_equal(cds.data["lng"], np.array([-122.4, -122.5]))
    assert np.array_equal(cds.data["lat"], np.array([37.7, 37.8]))


def test_pyarrow_table_layer(document, comm):
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"lng": [-122.4, -122.5], "lat": [37.7, 37.8], "value": [10, 20]})
    pane = DeckGL({"layers": [{"@@type": "ScatterplotLayer", "data": table}]})
    model = pane.get_root(document, comm=comm)

    cds = model.data.data_sources[0]
    assert np.array_equal(cds.data["lng"], np.array([-122.4, -122.5]))
    assert np.array_equal(cds.data["value"], np.array([10, 20]))


def test_geopandas_geodataframe_layer(document, comm):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    gdf = gpd.GeoDataFrame(
        {
            "name": ["SF", "Oakland"],
            "count": np.array([10, 20], dtype=np.int64),
            "score": [1.5, float("nan")],
            "ts": [pd.Timestamp("2025-01-01T12:00:00"), pd.Timestamp("2025-01-02T12:00:00")],
        },
        geometry=[Point(-122.4194, 37.7749), Point(-122.2711, 37.8044)],
        crs="EPSG:4326",
    )
    pane = DeckGL({"layers": [{"@@type": "GeoJsonLayer", "data": gdf}]})
    model = pane.get_root(document, comm=comm)

    assert model.data.data_sources == []
    geojson = model.data.layers[0]["data"]
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) == 2
    assert geojson["features"][0]["properties"]["name"] == "SF"
    assert geojson["features"][0]["properties"]["count"] == 10
    assert geojson["features"][1]["properties"]["score"] is None
    assert geojson["features"][0]["properties"]["ts"] == "2025-01-01T12:00:00"

    serializer = Serializer(references=document.models.synced_references)
    serializer.serialize(model)


def test_binary_layer_attributes(document, comm):
    positions = np.array([[-122.4, 37.7], [-122.5, 37.8], [-122.6, 37.9]], dtype=np.float32)
    colors_flat = np.array([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255], dtype=np.uint8)
    radii = np.array([100.0, 200.0, 300.0], dtype=np.float32)

    layer = {
        "@@type": "ScatterplotLayer",
        "id": "binary-pts",
        "data": {
            "length": 3,
            "attributes": {
                "getPosition": {"value": positions, "size": 2},
                "getFillColor": {"value": colors_flat, "size": 4},
                "getRadius": radii,
            },
        },
    }
    pane = DeckGL({"layers": [layer]})
    model = pane.get_root(document, comm=comm)

    layer_data = model.data.layers[0]["data"]
    assert layer_data["__panel_deckgl_binary__"] is True
    assert layer_data["source"] == 0
    assert layer_data["length"] == 3
    assert layer_data["attributes"]["getPosition"] == {"size": 2, "dtype": "float32"}
    assert layer_data["attributes"]["getFillColor"] == {"size": 4, "dtype": "uint8"}
    assert layer_data["attributes"]["getRadius"] == {"size": 1, "dtype": "float32"}

    cds = model.data.data_sources[0]
    assert cds.data["getPosition"].dtype == np.float32
    assert cds.data["getPosition"].shape == (3, 2)
    assert cds.data["getFillColor"].dtype == np.uint8
    assert cds.data["getFillColor"].shape == (3, 4)
    assert cds.data["getRadius"].dtype == np.float32
    assert cds.data["getRadius"].shape == (3,)

    # Updating binary layer reuses the CDS in place.
    old_data = cds.data
    new_radii = np.array([400.0, 500.0, 600.0], dtype=np.float32)
    layer["data"]["attributes"]["getRadius"] = new_radii
    pane.param.trigger("object")
    assert cds.data is old_data
    assert np.array_equal(cds.data["getRadius"], new_radii)


@pytest.mark.parametrize("channels", [3, 4])
def test_bitmap_layer_numpy_image(document, comm, channels):
    image = np.arange(2 * 3 * channels, dtype=np.uint8).reshape(2, 3, channels)
    layer = {"@@type": "BitmapLayer", "bounds": [0, 0, 1, 1], "image": image}
    pane = DeckGL({"layers": [{"data": [{"a": 1}]}, layer]})
    model = pane.get_root(document, comm=comm)

    points, bitmap = model.data.layers
    assert points["data"] == 0
    assert bitmap["image"] == {"__panel_deckgl_image__": True, "source": 1}
    assert layer["image"] is image

    sent = model.data.data_sources[1].data["image"]
    assert sent.dtype == np.uint8
    assert sent.shape == (2, 3, 4)
    np.testing.assert_array_equal(sent[..., :channels], image)
    if channels == 3:
        assert (sent[..., 3] == 255).all()


def test_bitmap_layer_numpy_image_update(document, comm):
    image = np.zeros((2, 3, 4), dtype=np.uint8)
    layer = {"@@type": "BitmapLayer", "bounds": [0, 0, 1, 1], "image": image}
    pane = DeckGL({"layers": [layer]})
    model = pane.get_root(document, comm=comm)
    cds, = model.data.data_sources
    sent = cds.data["image"]

    layer["opacity"] = 0.5
    pane.param.trigger("object")
    assert cds.data["image"] is sent

    image[0, 0] = 255
    pane.param.trigger("object")
    assert model.data.data_sources == [cds]
    np.testing.assert_array_equal(cds.data["image"], image)

    layer["image"] = np.ones((4, 5, 3), dtype=np.uint8)
    pane.param.trigger("object")
    assert model.data.data_sources == [cds]
    assert cds.data["image"].shape == (4, 5, 4)

    layer["image"] = "https://example.com/image.png"
    pane.param.trigger("object")
    assert model.data.layers[0]["image"] == "https://example.com/image.png"


@pytest.mark.parametrize("image", [
    np.zeros((2, 3, 3)),
    np.zeros((2, 3), dtype=np.uint8),
    np.zeros((2, 3, 2), dtype=np.uint8),
], ids=["float", "2d", "two-channel"])
def test_bitmap_layer_invalid_numpy_image(document, comm, image):
    pane = DeckGL({"layers": [{"@@type": "BitmapLayer", "image": image}]})
    with pytest.raises(ValueError, match="BitmapLayer image must be a uint8 array"):
        pane.get_root(document, comm=comm)


@pydeck_available
def test_pydeck_bitmap_layer_numpy_image(document, comm):
    image = np.zeros((2, 3, 4), dtype=np.uint8)
    layer = pydeck.Layer("BitmapLayer", image=image, bounds=[0, 0, 1, 1])
    pane = DeckGL(pydeck.Deck(layers=[layer]))
    model = pane.get_root(document, comm=comm)

    assert model.data.layers[0]["image"] == {"__panel_deckgl_image__": True, "source": 0}
    np.testing.assert_array_equal(model.data.data_sources[0].data["image"], image)


def test_stream_binary_attributes(document, comm):
    data = {"attributes": {
        "getPosition": np.array([[1, 2]], dtype=np.float32),
        "getFillColor": np.array([[255, 0, 0, 255]], dtype=np.uint8),
        "getRadius": np.array([10], dtype=np.float32),
    }}
    pane = DeckGL({"layers": [{"data": data}]})
    model = pane.get_root(document, comm)
    cds, = model.data.data_sources

    pane.stream({
        "getPosition": np.array([[3, 4], [5, 6]]),
        "getFillColor": np.array([0, 255, 0, 255, 0, 0, 255, 255]),
        "getRadius": [20, 30],
    }, rollover=2)

    np.testing.assert_array_equal(cds.data["getPosition"], [[3, 4], [5, 6]])
    np.testing.assert_array_equal(cds.data["getFillColor"], [[0, 255, 0, 255], [0, 0, 255, 255]])
    np.testing.assert_array_equal(cds.data["getRadius"], [20, 30])
    assert cds.data["getPosition"].dtype == np.float32
    assert cds.data["getFillColor"].dtype == np.uint8

    with pytest.raises(ValueError, match="all existing binary attributes"):
        pane.stream({"getRadius": [40]})
    with pytest.raises(ValueError, match="same length"):
        pane.stream({"getPosition": [[7, 8]], "getFillColor": [[0, 0, 0, 0]], "getRadius": [40, 50]})
    np.testing.assert_array_equal(cds.data["getRadius"], [20, 30])


def test_stream_and_patch_by_index_and_id(document, comm):
    pane = DeckGL(
        {
            "layers": [
                {"id": "pts", "data": [{"a": 1, "b": 2}, {"a": 3, "b": 7}]},
                {"id": "remote", "data": "https://example.com/data.json"},
            ]
        }
    )
    model = pane.get_root(document, comm=comm)
    cds = model.data.data_sources[0]

    pane.stream({"a": [5], "b": [11]}, layer=0)
    assert np.array_equal(cds.data["a"], np.array([1, 3, 5]))
    assert np.array_equal(cds.data["b"], np.array([2, 7, 11]))

    pane.stream([{"a": 7, "b": 13}], layer="pts", rollover=3)
    assert np.array_equal(cds.data["a"], np.array([3, 5, 7]))
    assert np.array_equal(cds.data["b"], np.array([7, 11, 13]))

    pane.patch({"b": [(0, 99)]}, layer="pts")
    assert np.array_equal(cds.data["b"], np.array([99, 11, 13]))

    with pytest.raises(KeyError, match="missing"):
        pane.stream({"a": [1], "b": [2]}, layer="missing")

    with pytest.raises(ValueError, match="ColumnDataSource"):
        pane.stream({"a": [1]}, layer="remote")


def test_stream_dataframe_auto_index_and_polars(document, comm):
    df = pd.DataFrame({"lng": [-122.4, -122.5], "lat": [37.7, 37.8]})
    pane = DeckGL({"layers": [{"id": "df-layer", "data": df}]})
    model = pane.get_root(document, comm=comm)
    cds = model.data.data_sources[0]

    pane.stream({"lng": -122.6, "lat": 37.9}, layer="df-layer")
    assert len(cds.data["lng"]) == 3
    assert list(cds.data["index"]) == [0, 1, 2]

    pl = pytest.importorskip("polars")
    pane.stream(pl.DataFrame({"lng": [-122.7], "lat": [38.0]}), layer="df-layer")
    assert len(cds.data["lng"]) == 4
    assert list(cds.data["index"]) == [0, 1, 2, 3]


def test_click_and_hover_callbacks():
    clicks: list[DeckGLClickEvent] = []
    hovers: list[DeckGLHoverEvent] = []

    pane = DeckGL({"layers": []}, on_click=clicks.append, on_hover=hovers.append)

    pane._handle_msg(
        {
            "type": "click",
            "coordinate": [-122.4, 37.77],
            "index": 2,
            "layer": "points",
            "x": 150,
            "y": 200,
            "object": {"name": "San Francisco"},
        }
    )
    pane._handle_msg(
        {
            "type": "hover",
            "coordinate": [-122.5, 37.8],
            "index": 1,
            "layer": "points",
            "x": 120,
            "y": 180,
            "object": {"name": "Marin"},
        }
    )

    assert len(clicks) == 1
    assert isinstance(clicks[0], DeckGLClickEvent)
    assert clicks[0].coordinate == [-122.4, 37.77]
    assert clicks[0].lng_lat == [-122.4, 37.77]
    assert clicks[0].index == 2
    assert clicks[0].layer == "points"
    assert clicks[0].object == {"name": "San Francisco"}

    assert len(hovers) == 1
    assert isinstance(hovers[0], DeckGLHoverEvent)
    assert hovers[0].object == {"name": "Marin"}


def test_fly_to_and_fit_bounds_messages(monkeypatch):
    sent = []
    pane = DeckGL({"layers": []})
    monkeypatch.setattr(pane, "_send_msg", sent.append)

    pane.fly_to(-122.4, 37.77, zoom=12, pitch=45, bearing=10, duration=500)
    assert sent[-1] == {
        "type": "fly_to",
        "view_state": {
            "longitude": -122.4,
            "latitude": 37.77,
            "zoom": 12.0,
            "pitch": 45.0,
            "bearing": 10.0,
        },
        "duration": 500,
    }

    pane.fit_bounds([-122.5, 37.7, -122.3, 37.8], padding=20, max_zoom=14, duration=300)
    assert sent[-1] == {
        "type": "fit_bounds",
        "bounds": [[-122.5, 37.7], [-122.3, 37.8]],
        "padding": 20,
        "max_zoom": 14.0,
        "duration": 300,
    }

    pane.fit_bounds([[-122.5, 37.7], [-122.3, 37.8]])
    assert sent[-1]["bounds"] == [[-122.5, 37.7], [-122.3, 37.8]]

    with pytest.raises(ValueError, match="bounds"):
        pane.fit_bounds([1, 2, 3])


@pytest.mark.parametrize("initial", [{}, {"longitude": -100, "latitude": 40, "zoom": 3, "pitch": 20}])
def test_saved_view_state_does_not_trigger_camera_reset(document, comm, initial):
    saved = {"longitude": 6.2, "latitude": 46.03, "zoom": 11}
    pane = DeckGL({"initialViewState": initial, "layers": []}, view_state=saved)
    model = pane.get_root(document, comm)
    changes = []
    model.data.on_change("initialViewState", lambda attr, old, new: changes.append(new))

    pane.param.trigger("object")
    pane.object = {"initialViewState": dict(initial), "layers": [{"data": []}]}

    assert changes == []
    assert model.data.initialViewState == initial
    assert model.data.view_state == saved


def _path_layer(kind, *paths):
    data = [{'path': path} for path in paths]
    return {'layers': [{'data': pd.DataFrame(data) if kind == 'dataframe' else data}]}


@pytest.mark.parametrize('operation', ['stream', 'array', 'patch', 'slice'])
def test_deckgl_numpy_geometry_edits(document, comm, operation):
    path = np.array([[0., 0.], [1., 1.]])
    pane = DeckGL(_path_layer('records', path))
    model = pane.get_root(document, comm)
    cds, = model.data.data_sources
    rings = [path, path + 1]

    if operation == 'stream':
        pane.stream([{'path': rings}])
    elif operation == 'array':
        pane.stream({'path': np.array([rings])})
    elif operation == 'patch':
        pane.patch({'path': [(0, rings)]})
    else:
        pane.patch({'path': [(slice(0, 1), [rings])]})

    assert cds.data['path'][-1] == [ring.tolist() for ring in rings]


def test_deckgl_patch_mixed_numpy_geometries(document, comm):
    path = np.array([[0., 0.], [1., 1.]])
    pane = DeckGL(_path_layer('records', path, path))
    model = pane.get_root(document, comm)
    cds, = model.data.data_sources

    pane.patch({'path': [(slice(0, 2), [None, path])]})
    assert list(cds.data['path']) == [None, path.tolist()]

    pane.patch({'path': [(0, [1, {'coordinates': path}])]})
    assert cds.data['path'][0] == [1, {'coordinates': path.tolist()}]


@pytest.mark.parametrize('kind', ['records', 'dataframe'])
@pytest.mark.parametrize('path', [
    np.array([[0., 0.], [1., 5.]]),
    np.array([[0., 0.], [1., 5.], [2., 2.]]),
    [np.array([0., 0.]), np.array([1., 5.])],
    [np.array([[0., 0.], [1., 5.]]), np.array([[2., 2.]])],
], ids=['array', 'longer_array', 'list_of_arrays', 'ragged_polygon'])
def test_deckgl_numpy_paths_are_sent_as_lists(document, comm, kind, path):
    other = np.array([[2., 2.], [3., 3.]])
    pane = DeckGL(_path_layer(kind, np.array([[0., 0.], [1., 1.]]), other))
    model = pane.get_root(document, comm)
    cds, = model.data.data_sources
    assert list(cds.data['path']) == [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]

    pane.object = _path_layer(kind, path, other)

    expected = path.tolist() if isinstance(path, np.ndarray) else [p.tolist() for p in path]
    assert list(cds.data['path']) == [expected, [[2, 2], [3, 3]]]


@pytest.mark.parametrize('kind', ['records', 'dataframe'])
def test_deckgl_unchanged_numpy_paths_are_not_resent(document, comm, kind):
    path = np.array([[0., 0.], [1., 1.]])
    pane = DeckGL(_path_layer(kind, path, path))
    model = pane.get_root(document, comm)
    cds, = model.data.data_sources
    events = []
    cds.on_change('data', lambda attr, old, new: events.append(new))

    pane.object = dict(_path_layer(kind, path.copy(), path), initialViewState={'zoom': 5})

    assert model.data.initialViewState == {'zoom': 5}
    assert events == []


def test_deckgl_update_numpy_coordinates_in_geometry(document, comm):
    def spec(lat):
        return {'layers': [{'data': [{'geometry': {'coordinates': np.array([0, lat])}}]}]}
    pane = DeckGL(spec(1))
    model = pane.get_root(document, comm)

    pane.object = spec(2)

    cds, = model.data.data_sources
    assert list(cds.data['geometry']) == [{'coordinates': [0, 2]}]
