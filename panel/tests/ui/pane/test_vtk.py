"""UI tests rendering the VTK panes in a browser."""

import io
import sys
import textwrap
import zipfile

import numpy as np
import pytest

import panel as pn

from panel.pane import VTK, VTKVolume
from panel.pane.vtk.vtk import VTKJS
from panel.tests.util import (
    run_panel_serve, serve_component, wait_for_port, wait_until,
)

pytest.importorskip("playwright")
PIL = pytest.importorskip("PIL.Image")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui


def count_colors(locator):
    image = PIL.open(io.BytesIO(locator.screenshot())).convert("RGB")
    return len(image.getcolors(maxcolors=1 << 24))


def expect_rendered(page, min_colors=50):
    canvas = page.locator("canvas").first
    expect(canvas).to_be_visible()
    wait_until(lambda: count_colors(canvas) > min_colors, page, timeout=15000)
    return canvas


def drag(page, canvas, dx=-120, dy=-40):
    # Start in the lower right corner, away from the volume controller
    box = canvas.bounding_box()
    x, y = box["x"] + box["width"] * 0.8, box["y"] + box["height"] * 0.8
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y + dy / 2, steps=5)
    page.mouse.move(x + dx, y + dy, steps=5)
    page.mouse.up()


@pytest.fixture
def vtkjs_file(tmp_path):
    vtk = pytest.importorskip("vtk")
    cone = vtk.vtkConeSource(resolution=32)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(cone.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.9, 0.4, 0.2)
    renderer = vtk.vtkRenderer()
    renderer.AddActor(actor)
    render_window = vtk.vtkRenderWindow()
    render_window.SetOffScreenRendering(True)
    render_window.AddRenderer(renderer)
    render_window.Render()

    scene_dir = tmp_path / "scene"
    exporter = vtk.vtkJSONSceneExporter()
    exporter.SetFileName(str(scene_dir))
    exporter.SetRenderWindow(render_window)
    exporter.Write()
    render_window.Finalize()

    path = tmp_path / "cone.vtkjs"
    with zipfile.ZipFile(path, "w") as zf:
        for file in scene_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(scene_dir).as_posix())
    return path


def test_vtkvolume_renders_and_syncs_camera(page):
    x, y, z = np.mgrid[-1:1:32j, -1:1:32j, -1:1:32j]
    pane = VTKVolume(np.exp(-(x**2 + y**2 + z**2) * 3), width=400, height=400, orientation_widget=True)
    serve_component(page, pane)

    canvas = expect_rendered(page)
    expect(page.locator(".js-pv-controller, [class*=VolumeController]").first).to_be_attached()

    wait_until(lambda: pane.camera is not None, page)
    position = list(pane.camera["position"])
    drag(page, canvas)
    wait_until(lambda: list(pane.camera["position"]) != position, page)


def test_remove_volume_releases_webgl(page):
    pane = VTKVolume(np.random.rand(16, 16, 16), orientation_widget=True)
    remove = pn.widgets.Button(label="Remove")
    layout = pn.Column(remove, pane)
    remove.on_click(lambda event: layout.pop(1))
    serve_component(page, layout)

    canvas = expect_rendered(page)
    canvas.evaluate("""canvas => {
        const gl = canvas.getContext('webgl2') || canvas.getContext('webgl')
        window.contextLost = () => gl.isContextLost()
    }""")
    assert not page.evaluate("window.contextLost()")
    page.get_by_role("button", name="Remove").click()
    expect(canvas).not_to_be_attached()
    page.wait_for_function("window.contextLost()", timeout=5000)


def test_vtkvolume_slices_follow_python(page):
    pane = VTKVolume(np.random.rand(20, 20, 20), width=400, height=400, display_volume=False, display_slices=True)
    first = pn.widgets.Button(label="First slice")
    first.on_click(lambda event: pane.param.update(slice_k=0))
    serve_component(page, pn.Column(first, pane))

    canvas = expect_rendered(page)
    before = canvas.screenshot()
    page.get_by_role("button", name="First slice").click()
    wait_until(lambda: canvas.screenshot() != before, page)


def test_vtkjs_file_renders_and_syncs_camera(page, vtkjs_file):
    pane = VTK(str(vtkjs_file), width=400, height=400, orientation_widget=True)
    assert isinstance(pane, VTKJS)
    serve_component(page, pane)

    canvas = expect_rendered(page)
    wait_until(lambda: pane.camera is not None, page)
    position = list(pane.camera["position"])
    drag(page, canvas)
    wait_until(lambda: list(pane.camera["position"]) != position, page)


def test_vtkjs_camera_set_from_python(page, vtkjs_file):
    pane = VTK(str(vtkjs_file), width=400, height=400)
    zoom = pn.widgets.Button(label="Zoom")
    zoom.on_click(lambda event: pane.param.update(camera={**pane.camera, "viewAngle": 10}))
    serve_component(page, pn.Column(zoom, pane))

    canvas = expect_rendered(page)
    wait_until(lambda: pane.camera is not None, page)
    before = canvas.screenshot()
    page.get_by_role("button", name="Zoom").click()
    wait_until(lambda: canvas.screenshot() != before, page)


SYNCHRONIZED_APP = '''
import panel as pn
import pyvista as pv

from panel.pane import VTK

plotter = pv.Plotter(off_screen=True)
plotter.add_mesh(pv.Sphere(), scalars=pv.Sphere().points[:, 2], cmap="viridis")
cube = plotter.add_mesh(pv.Cube(center=(1.5, 0, 0)), color="tomato")
plotter.camera_position = "iso"

pane = VTK(plotter.ren_win, width=400, height=400, orientation_widget=True)
camera = pn.pane.Str(pn.bind(lambda c: repr(c and c["position"]), pane.param.camera), name="camera")

def recolor(event):
    cube.prop.color = "blue"
    pane.synchronize()

button = pn.widgets.Button(label="Recolor")
button.on_click(recolor)

outline = pn.widgets.Toggle(label="Outline")
outline.jslink(pane, code={"value": """
    const actor = target.getActors(actor_id)[0]
    target.outline.setInputData(actor.getMapper().getInputData())
    target.renderer_el.getRenderer().addActor(target.outline_actor)
    target.renderer_el.getRenderWindow().render()
    target.orientation_widget = !source.active
    target.camera = {...target.camera, viewAngle: 15}
"""}, args={"actor_id": cube.__this__})
state = pn.bind(lambda c, o: str((c and c["viewAngle"], o)), pane.param.camera, pane.param.orientation_widget)
pn.Column(pane, camera, button, outline, pn.pane.Str(state)).servable()
'''


@pytest.mark.skipif(sys.platform == "win32", reason="panel serve subprocess handling")
def test_synchronized_pyvista_renders_and_syncs_camera(page, tmp_path):
    """
    Served from a subprocess because VTK render windows must be
    rendered on the main thread on macOS.
    """
    pytest.importorskip("pyvista")
    app = tmp_path / "app.py"
    app.write_text(textwrap.dedent(SYNCHRONIZED_APP))
    with run_panel_serve(["--port", "0", app]) as p:
        port = wait_for_port(p.stdout)
        page.goto(f"http://localhost:{port}/app", timeout=30000)

        canvas = expect_rendered(page)
        camera = page.locator("pre").first
        expect(camera).not_to_have_text("None", timeout=10000)
        position = camera.inner_text()
        drag(page, canvas)
        expect(camera).not_to_have_text(position, timeout=10000)

        before = canvas.screenshot()
        page.get_by_role("button", name="Recolor").click()
        wait_until(lambda: canvas.screenshot() != before, page, timeout=10000)
        page.get_by_role("button", name="Outline").click()
        expect(page.locator("pre").last).to_have_text("(15, False)")
