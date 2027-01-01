import base64
import gc
import os
import sys
import threading

from io import BytesIO
from unittest import mock
from zipfile import ZipFile

import numpy as np
import param
import pytest

try:
    import vtk
except Exception:
    vtk = None  # type: ignore

try:
    import pyvista as pv
except Exception:
    pv = None  # type: ignore

from bokeh.document import Document
from bokeh.models import ColorBar, LinearColorMapper

from panel.io import location
from panel.layout import Row
from panel.models import ReactiveESM
from panel.pane import (
    VTK, PaneBase, VTKVolume, panel,
)
from panel.pane.vtk.vtk import (
    VTKJS, VTKRenderWindow, VTKRenderWindowSynchronized,
)

vtk_available = pytest.mark.skipif(vtk is None, reason="requires vtk")
pyvista_available = pytest.mark.skipif(pv is None, reason="requires pyvista")


# Freeing the NSWindow a rendered window owns off the main thread deadlocks macOS
@pytest.fixture(autouse=True)
def release_render_windows():
    yield
    if vtk is None:
        return
    for obj in gc.get_objects():
        try:
            is_render_window = isinstance(obj, vtk.vtkRenderWindow)
        except ReferenceError:
            continue
        if is_render_window:
            obj.Finalize()


def make_render_window():
    #cone actor
    cone = vtk.vtkConeSource()
    coneMapper = vtk.vtkPolyDataMapper()
    coneMapper.SetInputConnection(cone.GetOutputPort())
    coneActor = vtk.vtkActor()
    coneActor.SetMapper(coneMapper)

    #text actor following camera
    text = vtk.vtkVectorText()
    text.SetText("Origin")
    textMapper = vtk.vtkPolyDataMapper()
    textMapper.SetInputConnection(text.GetOutputPort())
    textActor = vtk.vtkFollower()
    textActor.SetMapper(textMapper)

    ren = vtk.vtkRenderer()
    ren.AddActor(coneActor)
    ren.AddActor(textActor)
    textActor.SetCamera(ren.GetActiveCamera())

    renWin = vtk.vtkRenderWindow()
    renWin.AddRenderer(ren)
    return renWin

@pytest.fixture
def pyvista_render_window():
    """
    A scene exercising textures, scalars, structured grids, composite
    datasets and volumes, built without downloads.
    """
    sphere = pv.Sphere() #test actor
    plane = pv.Plane(center=(0, 0, -2))
    texture = pv.numpy_to_texture((255 * np.random.rand(16, 16, 3)).astype(np.uint8))
    uniform = pv.ImageData(dimensions=(10, 10, 10))
    uniform.cell_data["Spatial Cell Data"] = np.arange(uniform.n_cells, dtype=float)
    volume = pv.ImageData(dimensions=(20, 20, 20))
    volume.point_data["density"] = np.random.rand(volume.n_points)

    scalars = sphere.points[:, 2]
    sphere.point_data["values"] = scalars #allow to test scalars
    sphere.set_active_scalars("values")

    uniform.set_active_scalars("Spatial Cell Data")

    #test datasetmapper
    threshed = uniform.threshold_percent([0.15, 0.50], invert=True)
    bodies = threshed.split_bodies().as_polydata_blocks()
    mapper = vtk.vtkCompositePolyDataMapper()
    mapper.SetInputDataObject(0, bodies)
    multiblock = vtk.vtkActor()
    multiblock.SetMapper(mapper)

    pl = pv.Plotter(off_screen=True)
    pl.add_mesh(plane, texture=texture)
    pl.add_mesh(sphere)
    pl.add_mesh(uniform)
    pl.add_actor(multiblock)
    pl.add_volume(volume)
    yield pl.ren_win
    pv.close_all()

def make_image_data():
    image_data = vtk.vtkImageData()
    image_data.SetDimensions(3, 4, 5)
    image_data.AllocateScalars(vtk.VTK_DOUBLE, 1)

    dims = image_data.GetDimensions()

    # Fill every entry of the image data with random double
    for z in range(dims[2]):
        for y in range(dims[1]):
            for x in range(dims[0]):
                image_data.SetScalarComponentFromDouble(x, y, z, 0, np.random.rand())
    return image_data


@pytest.mark.parametrize("factory", (VTKJS, VTK))
def test_vtkjs_object_cannot_sync_with_url(factory):
    pane = factory("https://example.com/scene.vtkjs")
    with pytest.raises(ValueError, match="Cannot sync.*'object'"):
        location.Location().sync(pane, ["object"])


def test_get_vtkjs_pane_type_from_url():
    url = r'https://raw.githubusercontent.com/Kitware/vtk-js/master/Data/StanfordDragon.vtkjs'
    assert PaneBase.get_pane_type(url) is VTKJS


def test_get_vtkjs_pane_type_from_file():
    file = r'StanfordDragon.vtkjs'
    assert PaneBase.get_pane_type(file) is VTKJS


def test_vtkjs_applies_ignores_query_and_fragment():
    assert VTKJS.applies('https://example.com/a.vtkjs?x=1')
    assert VTKJS.applies('https://example.com/a.vtkjs#frag')
    assert not VTKJS.applies('https://example.com#a.vtkjs')
    assert not VTKJS.applies('https://example.com/a.txt?f=a.vtkjs')
    assert not VTKJS.applies('file:///etc/passwd#a.vtkjs')
    assert not VTKJS.applies('ftp://example.com/a.vtkjs')


@pytest.mark.parametrize('obj', [
    'file:///etc/passwd#a.vtkjs',
    'file:///etc/passwd?a.vtkjs',
    'ftp://example.com/a.vtkjs',
    'data://text/plain;base64,AAAA#a.vtkjs',
    'https://example.com#a.vtkjs',
    'https://example.com/a.txt?f=a.vtkjs',
])
def test_vtkjs_rejects_unsupported_urls(obj):
    pane = VTKJS(obj)
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        with pytest.raises(ValueError):
            pane._get_vtkjs()
    urlopen.assert_not_called()


@pytest.mark.parametrize('url', [
    'https://example.com/a.vtkjs',
    'http://example.com/a.vtkjs',
    'https://example.com/a.vtkjs?x=1',
])
def test_vtkjs_fetches_http_urls(url):
    pane = VTKJS(url)
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        urlopen.return_value.read.return_value = b'data'
        data_url, vtkjs = pane._get_vtkjs()
    urlopen.assert_called_once_with(url)
    assert data_url == url
    assert vtkjs == b'data'


def test_vtkjs_no_fetch_returns_url():
    url = 'https://example.com/a.vtkjs'
    pane = VTKJS(url)
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        assert pane._get_vtkjs(fetch=False) == (url, None)
    urlopen.assert_not_called()


def test_vtkjs_reads_local_file(tmp_path):
    path = tmp_path / 'scene.vtkjs'
    path.write_bytes(b'local')
    pane = VTKJS(str(path))
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        assert pane._get_vtkjs() == (None, b'local')
    urlopen.assert_not_called()


def test_vtkjs_reads_file_like_object():
    pane = VTKJS(BytesIO(b'stream'))
    assert pane._get_vtkjs() == (None, b'stream')


def test_vtkjs_url_is_loaded_by_the_frontend(document, comm):
    url = 'https://example.com/a.vtkjs'
    pane = VTK(url)
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        model = pane.get_root(document, comm=comm)
    urlopen.assert_not_called()
    assert isinstance(model, ReactiveESM)
    assert pane._models[model.id][0] is model
    assert model.class_name == 'VTKJS'
    assert model.data._data_url == url
    assert model.data._data is None


def test_vtkjs_export_url_and_reload(document, comm, tmp_path):
    scene = BytesIO()
    with ZipFile(scene, 'w') as archive:
        archive.writestr('index.json', '{}')
    pane = VTK('https://example.com/scene.vtkjs')
    model = pane.get_root(document, comm=comm)
    path = tmp_path / 'export.vtkjs'
    with mock.patch('panel._extensions.vtk.panes.urlopen') as urlopen:
        urlopen.return_value.read.return_value = scene.getvalue()
        pane.export_vtkjs(path)
    with path.open('rb') as stream:
        pane.object = stream
    with ZipFile(BytesIO(model.data._data)) as archive:
        assert archive.read('index.json') == b'{}'
    assert VTK(str(path)).get_root(document, comm=comm).data._data == scene.getvalue()


def test_vtkjs_local_file_is_sent_to_the_frontend(document, comm, tmp_path):
    path = tmp_path / 'scene.vtkjs'
    path.write_bytes(b'local')
    pane = VTK(str(path))
    assert isinstance(pane, VTKJS)
    model = pane.get_root(document, comm=comm)
    assert model.data._data == b'local'
    assert model.data._data_url is None

    other = tmp_path / 'other.vtkjs'
    other.write_bytes(b'other')
    pane.object = str(other)
    assert model.data._data == b'other'

    exported = tmp_path / 'exported.vtkjs'
    pane.export_vtkjs(str(exported))
    assert exported.read_bytes() == b'other'

    pane._cleanup(model)
    assert pane._models == {}


def test_vtkjs_missing_local_file_raises_on_render(document, comm, tmp_path):
    path = tmp_path / 'missing.vtkjs'
    pane = VTK(str(path))
    with pytest.raises(FileNotFoundError):
        pane.get_root(document, comm=comm)

    path.write_bytes(b'local')
    assert pane.get_root(document, comm=comm).data._data == b'local'
    assert pane._loaded() == VTKJS._loaded()


@pytest.mark.parametrize('factory', (VTKJS, VTKVolume, pytest.param(VTKRenderWindow, marks=vtk_available)))
def test_vtk_controls_exclude_scene_data(factory, document, comm):
    pane = factory()
    controls = pane.controls(jslink=True)
    labels = {widget.name for widget in controls[0]}
    assert pane.param.camera.label in labels
    for name in pane.param:
        if name.startswith('_'):
            assert name not in pane._linkable_params
            assert pane.param[name].label not in labels
    assert not set(pane._rename).intersection(pane._synced_params)
    aliases = pane.get_root(document, comm=comm)._data_aliases
    assert 'camera' in aliases
    assert not {'name', 'tags'}.intersection(aliases)


@vtk_available
def test_get_vtk_pane_type_from_render_window():
    assert PaneBase.get_pane_type(vtk.vtkRenderWindow()) is VTKRenderWindowSynchronized
    assert PaneBase.get_pane_type(vtk.vtkRenderWindow(), serialize_on_instantiation=True) is VTKRenderWindow


@pyvista_available
@pytest.mark.parametrize('snapshot, pane_type', [(False, VTKRenderWindowSynchronized), (True, VTKRenderWindow)])
def test_pyvista_render_window_dispatch(pyvista_render_window, snapshot, pane_type):
    for factory in (panel, VTK):
        pane = factory(pyvista_render_window, serialize_on_instantiation=snapshot)
        assert isinstance(pane, pane_type)


@vtk_available
def test_vtk_import_paths():
    from panel._extensions import vtk as extension
    from panel.pane.vtk import (
        enums, synchronizable_deserializer, synchronizable_serializer, vtk,
    )

    assert VTK is vtk.VTK is extension.VTK
    assert VTKVolume is vtk.VTKVolume is extension.VTKVolume
    assert enums.PRESET_CMAPS is vtk.PRESET_CMAPS
    assert synchronizable_serializer.SynchronizationContext is extension.synchronizable_serializer.SynchronizationContext
    assert synchronizable_deserializer.import_synch_file is extension.synchronizable_deserializer.import_synch_file


def test_get_vtkvol_pane_type_from_np_array():
    assert PaneBase.get_pane_type(np.array([]).reshape((0,0,0))) is VTKVolume


@vtk_available
def test_get_vtkvol_pane_type_from_vtk_image():
    image_data = make_image_data()
    assert PaneBase.get_pane_type(image_data) is VTKVolume


@vtk_available
@pytest.mark.skipif(sys.platform == "win32", reason="cache cleanup fails on windows")
def test_vtk_pane_from_renwin(document, comm):
    renWin = make_render_window()
    pane = VTK(renWin)

    # Create pane
    model = pane.get_root(document, comm=comm)
    assert isinstance(model, ReactiveESM)
    assert model.class_name == 'VTKRenderWindowSynchronized'
    assert pane._models[model.ref['id']][0] is model
    assert model.data._scene['dependencies']
    assert set(model.data._arrays) == set(pane._context.dataArrayCache)

    # Check array release when actor are removed from scene
    ctx = pane._context
    assert len(ctx.dataArrayCache.keys()) == 4
    pane.remove_all_actors()
    # Default : 20s before removing arrays
    assert len(ctx.dataArrayCache.keys()) == 4
    # Force 0s for removing arrays
    ctx.checkForArraysToRelease(0)

    assert len(ctx.dataArrayCache.keys()) == 0

    # Synchronizing sends the updated scene
    scene = model.data._scene
    pane.synchronize()
    assert model.data._scene is not scene
    assert model.data._arrays == {}

    # Cleanup
    pane._cleanup(model)
    assert pane._context is None
    assert pane._models == {}

@vtk_available
def test_vtk_initial_scene_after_synchronize(document, comm):
    pane = VTK(make_render_window())
    pane.synchronize()

    for _ in range(2):
        model = pane.get_root(document, comm=comm)
        scene = model.data._scene
        assert any(method == 'addRenderer' for method, _ in scene['calls'])
        renderer = scene['dependencies'][0]
        assert sum(method == 'addViewProp' for method, _ in renderer['calls']) == 2


@vtk_available
def test_vtk_new_view_preserves_pending_actor_removal(document, comm):
    pane = VTK(make_render_window())
    first = pane.get_root(document, comm=comm)
    scene = first.data._scene
    removed, kept = [args for method, args in scene['dependencies'][0]['calls'] if method == 'addViewProp']

    pane.remove_actors([pane.actors[0]])
    second = pane.get_root(Document(), comm=comm)
    assert first.data._scene is scene
    calls = second.data._scene['dependencies'][0]['calls']
    assert [args for method, args in calls if method == 'addViewProp'] == [kept]

    pane.synchronize()
    assert ['removeViewProp', removed] in first.data._scene['dependencies'][0]['calls']


@vtk_available
def test_vtk_synchronize_modified_points(document, comm):
    pane = VTK(make_render_window())
    model = pane.get_root(document, comm=comm)
    points = pane.actors[0].GetMapper().GetInput().GetPoints()
    before = bytes(memoryview(points.GetData()))
    assert before in model.data._arrays.values()
    n_arrays = len(model.data._arrays)

    points.SetPoint(0, 3, 4, 5)
    points.Modified()
    pane.synchronize()

    assert bytes(memoryview(points.GetData())) in model.data._arrays.values()
    assert before not in model.data._arrays.values()
    assert len(model.data._arrays) == n_arrays


@vtk_available
def test_vtk_serialize_on_instantiation(document, comm, tmp_path):
    renWin = make_render_window()
    pane = VTK(renWin, serialize_on_instantiation=True)
    assert isinstance(pane, VTKRenderWindow)
    scene = pane._scene
    assert scene

    model = pane.get_root(document, comm=comm)
    assert isinstance(model, ReactiveESM)
    assert model.class_name == 'VTKRenderWindow'
    assert model.data._scene == scene

    pane.param.trigger('object')
    assert model.data._scene is not scene

    # test export to file
    tmpfile = os.path.join(*tmp_path.joinpath('scene').parts)
    exported_file = pane.export_scene(filename=tmpfile)
    assert exported_file.endswith('.synch')

    # test import from file
    imported_pane = VTK.import_scene(filename=exported_file,
                                     synchronizable=False)
    assert isinstance(imported_pane, VTKRenderWindow)


@vtk_available
@pytest.mark.skipif(sys.platform != 'linux', reason="Cocoa windows only render on the main thread, WGL is untested")
def test_vtk_synchronize_from_other_thread(document, comm):
    # Server callbacks may run on a worker thread after the first render
    # happened on the event loop thread.
    pane = VTK(make_render_window())
    model = pane.get_root(document, comm=comm)
    scene = model.data._scene
    thread = threading.Thread(target=pane.synchronize)
    thread.start()
    thread.join()
    assert model.data._scene is not scene
    pane.synchronize()
    pane._cleanup(model)


@vtk_available
def test_vtk_sync_helpers(document, comm):
    renWin1 = make_render_window()
    renWin2 = make_render_window()

    # Create 2 panes to compare each other
    pane1 = VTK(renWin1)
    pane2 = VTK(renWin2)

    assert isinstance(pane1, VTKRenderWindowSynchronized)
    assert isinstance(pane2, VTKRenderWindowSynchronized)

    # Create get models
    model1 = pane1.get_root(document, comm=comm)
    model2 = pane2.get_root(document, comm=comm)

    assert isinstance(model1, ReactiveESM)
    assert isinstance(model2, ReactiveESM)

    # Actors getter
    assert len(pane1.actors) == 2
    assert len(pane2.actors) == 2
    assert pane1.actors[0] is not pane2.actors[0]

    # Actors add
    pane1.add_actors(pane2.actors)
    assert len(pane1.actors) == 4
    assert pane1.actors[3] is pane2.actors[1]

    # Actors remove
    save_actor = pane1.actors[0]
    pane1.remove_actors([pane1.actors[0]])
    assert pane1.actors[2] is pane2.actors[1]

    # Actors remove all
    pane1.add_actors([save_actor])
    assert len(pane1.actors) == 4
    pane1.remove_all_actors()
    assert len(pane1.actors) == 0

    # Connect camera
    save_vtk_camera2 = pane2.vtk_camera
    assert pane1.vtk_camera is not save_vtk_camera2
    pane1.link_camera(pane2)
    assert pane1.vtk_camera is save_vtk_camera2

    # Unconnect camera
    pane2.unlink_camera()
    assert pane2.vtk_camera is not save_vtk_camera2

    # SetBackground
    pane1.set_background(0, 0, 0)
    assert list(renWin1.GetRenderers())[0].GetBackground() == (0, 0, 0)

    # Reset camera toggles a one time reset on the frontend
    reset = model1.data._one_time_reset
    pane1.reset_camera()
    assert model1.data._one_time_reset is not reset

    # Cleanup
    pane1._cleanup(model1)
    pane2._cleanup(model2)


@vtk_available
def test_vtk_unlink_camera_applies_camera_state():
    pane = VTK(make_render_window())
    pane.camera = {
        'position': [1, 2, 3], 'focalPoint': [0, 0, 0], 'viewUp': [0, 0, 1],
        'viewAngle': 45, 'mtime': 10, 'projectionMatrix': None,
    }
    pane.unlink_camera()
    assert pane.vtk_camera.GetPosition() == (1, 2, 3)
    assert pane.vtk_camera.GetViewAngle() == 45


@vtk_available
def test_vtk_camera_synced_from_frontend(document, comm):
    pane = VTK(make_render_window())
    model = pane.get_root(document, comm=comm)
    camera = {'position': [1, 2, 3], 'focalPoint': [0, 0, 0], 'viewUp': [0, 1, 0]}
    pane._process_events({'camera': camera})
    assert pane.camera == camera
    pane._cleanup(model)


@pyvista_available
def test_vtk_pane_more_complex(pyvista_render_window, document, comm, tmp_path):
    pane = VTK(pyvista_render_window)

    # Create pane
    model = pane.get_root(document, comm=comm)
    assert isinstance(model, ReactiveESM)
    assert pane._models[model.ref['id']][0] is model

    colorbars_infered = pane.construct_colorbars().object

    assert len(colorbars_infered.below) == 2 # infer only actor color bars
    assert all(isinstance(cb, ColorBar) for cb in colorbars_infered.below)

    colorbars_in_scene = pane.construct_colorbars(infer=False).object()
    assert len(colorbars_in_scene.below) == 3
    assert all(isinstance(cb, ColorBar) for cb in colorbars_in_scene.below)

    # Color mappers are sent to the frontend as plain data
    assert len(model.data.color_mappers) == 3
    for cmapper, data in zip(pane.color_mappers, model.data.color_mappers):
        assert data == {
            'name': cmapper.name, 'low': cmapper.low, 'high': cmapper.high,
            'palette': list(cmapper.palette)
        }

    # add axes
    pane.axes = dict(
        origin = [-5, 5, -2],
        xticker = {'ticks': np.linspace(-5,5,5)},
        yticker = {'ticks': np.linspace(-5,5,5)},
        zticker = {'ticks': np.linspace(-2,2,5),
                   'labels': [''] + [str(int(item)) for item in np.linspace(-2,2,5)[1:]]},
        fontsize = 12,
        digits = 1,
        grid_opacity = 0.5,
        show_grid=True
    )
    assert model.data.axes['origin'] == [-5, 5, -2]
    assert model.data.axes['xticker'] == {'ticks': [-5.0, -2.5, 0.0, 2.5, 5.0]}
    assert model.data.axes['zticker']['labels'] == ['', '-1', '0', '1', '2']

    # test export to file
    tmpfile = os.path.join(*tmp_path.joinpath('scene').parts)
    exported_file = pane.export_scene(filename=tmpfile)
    assert exported_file.endswith('.synch')

    # test import from file
    # (TODO test if the scene imported is identical to the one exported)
    imported_scene = VTK.import_scene(filename=exported_file)
    assert isinstance(imported_scene, VTKRenderWindowSynchronized)

    # Cleanup
    pane._cleanup(model)
    assert pane._context is None
    assert pane._models == {}


def test_vtk_color_mappers_serialized():
    cmapper = LinearColorMapper(low=0, high=1, palette=['#000000', '#ffffff'], name='scalars')
    pane = VTKVolume(color_mappers=[cmapper])
    props = pane._process_param_change({'color_mappers': pane.color_mappers})
    assert props['color_mappers'] == [
        {'name': 'scalars', 'low': 0, 'high': 1, 'palette': ['#000000', '#ffffff']}
    ]


@vtk_available
def test_vtkvol_pane_from_np_array(document, comm):
    # Test empty initialisation
    pane = VTKVolume()
    model = pane.get_root(document, comm=comm)

    pane.object = np.ones((10,10,10))
    from operator import eq

    # Create pane
    assert isinstance(model, ReactiveESM)
    assert model.class_name == 'VTKVolume'
    assert pane._models[model.ref['id']][0] is model
    assert np.all(np.frombuffer(base64.b64decode(model.data._volume_data['buffer'].encode())) == 1)
    assert all([eq(getattr(pane, k), getattr(model.data, k))
                for k in ['slice_i', 'slice_j', 'slice_k']])

    # Test update data
    pane.object = 2*np.ones((10,10,10))
    assert np.all(np.frombuffer(base64.b64decode(model.data._volume_data['buffer'].encode())) == 2)

    # Test size limitation of date sent
    pane.max_data_size = 0.1 # limit data size to 0.1MB
    # with uint8
    data = (255*np.random.rand(50,50,50)).astype(np.uint8)
    assert data.nbytes/1e6 > 0.1
    pane.object = data
    data_model = np.frombuffer(base64.b64decode(model.data._volume_data['buffer'].encode()))
    assert data_model.nbytes/1e6 <= 0.1
    # with float64
    data = np.random.rand(50,50,50)
    assert data.nbytes/1e6 > 0.1
    pane.object = data
    data_model = np.frombuffer(base64.b64decode(model.data._volume_data['buffer'].encode()), dtype=np.float64)
    assert data_model.nbytes/1e6 <= 0.1

    # Test conversion of the slice_i number with subsample array
    param = pane._process_property_change({'slice_i': (np.cbrt(data_model.size)-1)//2})
    assert param == {'slice_i': (50-1)//2}

    # Cleanup
    pane._cleanup(model)
    assert pane._models == {}


@vtk_available
def test_vtkvol_pane_from_image_data(document, comm):
    image_data = make_image_data()
    pane = VTKVolume(image_data)
    from operator import eq

    # Create pane
    model = pane.get_root(document, comm=comm)
    assert isinstance(model, ReactiveESM)
    assert pane._models[model.ref['id']][0] is model
    assert all([eq(getattr(pane, k), getattr(model.data, k))
                for k in ['slice_i', 'slice_j', 'slice_k']])
    # Cleanup
    pane._cleanup(model)
    assert pane._models == {}

@vtk_available
def test_vtkvol_serialization_coherence(document, comm):
    from vtk.util import numpy_support

    data_matrix = np.zeros([50, 75, 100], dtype=np.uint8)
    data_matrix[0:35, 0:35, 0:35] = 50
    data_matrix[25:50, 25:55, 25:55] = 100
    data_matrix[45:50, 45:74, 45:100] = 150

    origin = (0, 10, 20)
    spacing = (3,2,1)

    data_matrix_c = np.ascontiguousarray(data_matrix)
    data_matrix_f = np.asfortranarray(data_matrix)
    image_data = vtk.vtkImageData()
    image_data.SetDimensions(*data_matrix.shape)
    image_data.SetOrigin(*origin)
    image_data.SetSpacing(*spacing)
    vtk_arr = numpy_support.numpy_to_vtk(data_matrix.ravel(order='F'))
    image_data.GetPointData().SetScalars(vtk_arr)

    p_c = VTKVolume(data_matrix_c, origin=origin, spacing=spacing)
    p_f = VTKVolume(data_matrix_f, origin=origin, spacing=spacing)
    p_id = VTKVolume(image_data)
    assert p_c._sub_spacing == p_f._sub_spacing == p_id._sub_spacing == spacing
    vd_c = p_c._get_volume_data()
    vd_f = p_f._get_volume_data()
    vd_id = p_id._get_volume_data()
    data_decoded = np.frombuffer(base64.b64decode(vd_c["buffer"]), dtype=vd_c["dtype"]).reshape(vd_c["dims"], order="F")
    assert np.all(data_decoded==data_matrix)
    assert vd_id == vd_c == vd_f

    p_c_ds = VTKVolume(data_matrix_c, origin=origin, spacing=spacing, max_data_size=0.1)
    p_f_ds = VTKVolume(data_matrix_f, origin=origin, spacing=spacing, max_data_size=0.1)
    p_id_ds = VTKVolume(image_data, max_data_size=0.1)
    assert p_c_ds._sub_spacing == p_f_ds._sub_spacing == p_id_ds._sub_spacing != spacing
    vd_c_ds = p_c_ds._get_volume_data()
    vd_f_ds = p_f_ds._get_volume_data()
    vd_id_ds = p_id_ds._get_volume_data()
    assert vd_id_ds == vd_c_ds == vd_f_ds


def test_vtkvol_volume_data_is_json_compatible():
    pane = VTKVolume(np.arange(27, dtype=np.int16).reshape(3, 3, 3), origin=(1, 2, 3))
    data = pane._volume_data
    assert data['dims'] == [3, 3, 3]
    assert data['spacing'] == [1, 1, 1]
    assert data['origin'] == [1, 2, 3]
    assert data['data_range'] == (0, 26)
    assert all(type(v) is int for v in data['data_range'])
    assert data['dtype'] == 'int16'


def test_vtkvol_slices_synced_from_frontend(document, comm):
    pane = VTKVolume(np.random.rand(10, 10, 10))
    model = pane.get_root(document, comm=comm)
    pane._process_events({'colormap': 'Viridis (matplotlib)', 'mapper': {'low': 0, 'high': 1, 'palette': ['#000000']}})
    assert pane.colormap == 'Viridis (matplotlib)'
    assert pane.mapper == {'low': 0, 'high': 1, 'palette': ['#000000']}
    pane.slice_i = 2
    assert model.data.slice_i == 2
    pane._cleanup(model)


@pytest.mark.parametrize('sizing_mode,width,height', [
    (None, 300, 300),
    ('stretch_width', None, 300),
    ('stretch_height', 300, None),
    ('stretch_both', None, None),
])
def test_vtk_default_size(document, comm, sizing_mode, width, height):
    pane = VTKVolume(np.random.rand(5, 5, 5), sizing_mode=sizing_mode)
    model = pane.get_root(document, comm=comm)
    assert model.width == width
    assert model.height == height


def test_vtk_explicit_size(document, comm):
    pane = VTKVolume(np.random.rand(5, 5, 5), width=500, height=400)
    model = pane.get_root(document, comm=comm)
    assert (model.width, model.height) == (500, 400)


def test_vtk_subclass_uses_bundled_component(document, comm):
    class CustomVolume(VTKVolume):
        extra = param.Boolean(default=False)

        __abstract = True

    pane = CustomVolume(np.random.rand(5, 5, 5))
    model = pane.get_root(document, comm=comm)
    assert model.class_name == 'VTKVolume'
    assert PaneBase.get_pane_type(pane.object) is VTKVolume


def test_vtk_pane_in_layout(document, comm):
    pane = VTKVolume(np.random.rand(5, 5, 5))
    row = Row(pane)
    model = row.get_root(document, comm=comm)
    assert model.children[0] is pane._models[model.ref['id']][0]
    assert pane.object is not None
    pane.object = np.random.rand(6, 6, 6)
    assert pane._models[model.ref['id']][0].data._volume_data['dims'] == [6, 6, 6]
