"""
Serves each tutorial app in examples/tutorials with `panel serve` and checks
that it loads in the browser without errors.
"""
import pathlib

import pytest

pytest.importorskip("playwright")

from panel.tests.util import run_panel_serve, wait_for_port, wait_until

pytestmark = pytest.mark.ui

TUTORIALS_PATH = pathlib.Path(__file__).parents[3] / "examples" / "tutorials"
tutorial_apps = sorted(TUTORIALS_PATH.rglob("app.py"))


@pytest.mark.skipif(not tutorial_apps, reason="folder 'examples/tutorials' not found")
@pytest.mark.parametrize(
    "app", tutorial_apps,
    ids=[a.parent.relative_to(TUTORIALS_PATH).as_posix() for a in tutorial_apps]
)
def test_tutorial_app_loads(app, page, port, cache_remote_requests, sample_server, tmp_path):
    source = app.read_text(encoding='utf-8')
    turbines = 'https://assets.holoviz.org/panel/tutorials/turbines.csv.gz'
    if turbines in source:
        app = tmp_path / app.name
        app.write_text(source.replace(turbines, f'{sample_server}/turbines.csv.gz'), encoding='utf-8')

    errors, messages = [], []
    page.on("console", lambda msg: (messages if msg.type != "error" else errors).append(msg.text))
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("requestfailed", lambda req: errors.append(f"{req.url} failed: {req.failure}"))
    page.on("response", lambda resp: resp.status >= 400 and errors.append(f"{resp.url} returned {resp.status}"))

    with run_panel_serve(["--port", port, app.name], cwd=app.parent) as p:
        port = wait_for_port(p.stdout)
        page.goto(f"http://localhost:{port}/app")
        wait_until(lambda: any("Websocket connection 0 is now open" in msg for msg in messages), page)
        page.wait_for_load_state("networkidle")
        assert not errors
