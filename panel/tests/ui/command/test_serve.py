import os

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.tests.util import (
    linux_only, run_panel_serve, wait_for_port, wait_until, write_file,
)
from panel.util.checks import import_available

pytestmark = pytest.mark.ui


@linux_only
def test_autoreload_app(py_file, port, page):
    app = "import panel as pn; pn.Row('Example 1').servable()"
    app2 = "import panel as pn; pn.Row('Example 2').servable()"
    write_file(app, py_file.file)

    app_name = os.path.basename(py_file.name)[:-3]

    with run_panel_serve(["--port", str(port), '--autoreload', py_file.name]) as p:
        port = wait_for_port(p.stdout)

        msgs = []
        page.on("console", lambda msg: msgs.append(msg.text))
        page.goto(f"http://localhost:{port}/{app_name}")
        expect(page.locator(".markdown")).to_have_text("Example 1")
        wait_until(lambda: any("Websocket connection 0 is now open" in msg for msg in msgs), page)

        write_file(app2, py_file.file)
        expect(page.locator(".markdown")).to_have_text('Example 2')


@linux_only
@pytest.mark.skipif(not import_available('watchfiles'), reason='watchfiles is not installed')
def test_autoreload_directory_app_falls_back_on_watcher_limit(tmp_path, port, page, monkeypatch):
    app_dir = tmp_path / "example"
    app_dir.mkdir()
    main_py = app_dir / "main.py"
    main_py.write_text("import panel as pn; pn.Row('Example 1').servable()", encoding="utf-8")

    hook_dir = tmp_path / "hook"
    hook_dir.mkdir()
    marker = tmp_path / "emfile_triggered"
    (hook_dir / "sitecustomize.py").write_text(
        "import pathlib\n"
        "import watchfiles\n"
        "from watchfiles._rust_notify import WatchfilesRustInternalError\n"
        "async def _failing_awatch(*paths, stop_event=None):\n"
        f"    pathlib.Path({str(marker)!r}).write_text('1', encoding='utf-8')\n"
        "    raise WatchfilesRustInternalError(\n"
        "        'Error creating recommended watcher: Too many open files (os error 24)'\n"
        "    )\n"
        "    yield\n"
        "watchfiles.awatch = _failing_awatch\n",
        encoding="utf-8",
    )

    existing_pythonpath = os.environ.get("PYTHONPATH")
    pythonpath = f"{hook_dir}{os.pathsep}{existing_pythonpath}" if existing_pythonpath else str(hook_dir)
    monkeypatch.setenv("PYTHONPATH", pythonpath)

    with run_panel_serve(["--port", str(port), "--autoreload", str(app_dir)]) as p:
        port = wait_for_port(p.stdout)

        msgs = []
        page.on("console", lambda msg: msgs.append(msg.text))
        page.goto(f"http://localhost:{port}/example")
        expect(page.locator(".markdown")).to_have_text("Example 1")
        wait_until(lambda: any("Websocket connection 0 is now open" in msg for msg in msgs), page)
        wait_until(lambda: marker.exists(), page)

        dir_mtime = app_dir.stat().st_mtime
        with open(main_py, "w", encoding="utf-8") as f:
            f.write("import panel as pn; pn.Row('Example 2').servable()")
        assert app_dir.stat().st_mtime == dir_mtime
        expect(page.locator(".markdown")).to_have_text("Example 2")
