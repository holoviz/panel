"""UI tests rendering the VTK panes in a browser."""

import io
import subprocess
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

pytestmark = [pytest.mark.ui, pytest.mark.xdist_group("vtk")]


@pytest.fixture(scope="module")
def browser(launch_browser, browser_name, browser_type_launch_args):
    # Headless Chromium on Linux doesn't reliably fall back to software WebGL.
    args = list(browser_type_launch_args.get("args", []))
    if browser_name == "chromium":
        args.extend(["--use-gl=angle", "--use-angle=swiftshader"])
    instance = launch_browser(args=args)
    yield instance
    instance.close()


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
    # The exporter needs camera bounds, not a native OpenGL context.
    render_window = vtk.vtkGenericOpenGLRenderWindow()
    render_window.AddRenderer(renderer)
    renderer.ResetCamera()

    scene_dir = tmp_path / "scene"
    exporter = vtk.vtkJSONSceneExporter()
    exporter.SetFileName(str(scene_dir))
    exporter.SetRenderWindow(render_window)
    exporter.Write()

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


@pytest.mark.parametrize("remote", [False, True])
def test_vtkjs_file_renders_and_syncs_camera(page, vtkjs_file, remote):
    source = str(vtkjs_file)
    if remote:
        source = "https://example.com/cone.vtkjs"
        page.route(source, lambda route: route.fulfill(
            path=vtkjs_file, headers={"Access-Control-Allow-Origin": "*"},
        ))
    pane = VTK(source, width=400, height=400, orientation_widget=True)
    assert isinstance(pane, VTKJS)
    serve_component(page, pane)

    canvas = expect_rendered(page)
    wait_until(lambda: pane.camera is not None, page)
    position = list(pane.camera["position"])
    drag(page, canvas)
    wait_until(lambda: list(pane.camera["position"]) != position, page)


def test_vtkjs_keybindings(page, vtkjs_file):
    pane = VTK(str(vtkjs_file), enable_keybindings=True)
    serve_component(page, pane)
    canvas = expect_rendered(page, min_colors=10)
    wait_until(lambda: pane.camera is not None, page)
    canvas.hover()
    representation = "Bokeh.documents[0].get_model_by_name('VTKJS').getActors()[0].getProperty().getRepresentation()"
    surface = page.evaluate(representation)
    page.keyboard.press("w")
    assert page.evaluate(representation) != surface
    page.keyboard.press("s")
    assert page.evaluate(representation) == surface


def test_vtkjs_camera_jslink(page, vtkjs_file):
    left = VTK(str(vtkjs_file), css_classes=["left"])
    right = VTK(str(vtkjs_file), css_classes=["right"])
    left.jslink(right, camera="camera", bidirectional=True)
    serve_component(page, pn.Row(left, right))
    wait_until(lambda: left.camera is not None and right.camera is not None, page)

    def check_link(source, target):
        before = target.screenshot()
        drag(page, source)
        wait_until(lambda: target.screenshot() != before, page)
        wait_until(lambda: left.camera["position"] == right.camera["position"], page)

    left_canvas = page.locator(".left canvas").first
    right_canvas = page.locator(".right canvas").first
    check_link(left_canvas, right_canvas)
    check_link(right_canvas, left_canvas)


@pytest.fixture(scope="module")
def pv():
    pyvista = pytest.importorskip("pyvista")
    # VTK can segfault rather than raise if there is no off-screen OpenGL backend.
    probe = """
import pyvista as pv
plotter = pv.Plotter(off_screen=True)
plotter.add_mesh(pv.Sphere())
plotter.ren_win.Render()
plotter.close()
"""
    result = subprocess.run([sys.executable, "-c", probe], timeout=30)
    if result.returncode < 0 or result.returncode > 128:
        pytest.skip(f"VTK off-screen rendering crashed (exit code {result.returncode})")
    result.check_returncode()
    return pyvista


def test_vtk_snapshot_annotations_and_colorbars(page, pv):
    plotter = pv.Plotter(off_screen=True)
    sphere = pv.Sphere()
    plotter.add_mesh(sphere, scalars=sphere.points[:, 2])
    plotter.add_text("Elevation", position="upper_left")
    pane = VTK(plotter.ren_win, serialize_on_instantiation=True, width=400, height=400)
    plotter.close()
    serve_component(page, pane)
    expect_rendered(page)
    expect(page.get_by_text("Elevation")).to_be_visible()
    toggle = page.get_by_role("button", name="Colorbars")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(toggle.locator("canvas")).to_be_visible()
    toggle.press("Space")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle.locator("canvas")).not_to_be_visible()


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

ticks = {"ticks": [-1, 0, 1]}
axes = dict(origin=[-1, -1, -1], xticker=ticks, yticker=ticks, zticker=ticks)
pane = VTK(plotter.ren_win, width=400, height=400, orientation_widget=True, axes=axes)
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
@pytest.mark.usefixtures("pv")
def test_synchronized_pyvista_renders_and_syncs_camera(page, tmp_path):
    """
    Served from a subprocess because VTK render windows must be
    rendered on the main thread on macOS.
    """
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

        actor_count = "Bokeh.documents[0].get_model_by_name('VTKRenderWindowSynchronized').getActors().length"
        before = canvas.screenshot()
        count = page.evaluate(actor_count)
        old_axes = page.locator(".axes-canvas").element_handle()
        page.get_by_role("button", name="Recolor").click()
        old_axes.wait_for_element_state("hidden")
        expect(page.locator(".axes-canvas")).to_be_visible()
        expect_rendered(page)
        assert canvas.screenshot() != before
        assert page.evaluate(actor_count) == count
        page.get_by_role("button", name="Outline").click()
        expect(page.locator("pre").last).to_have_text("(15, False)")
