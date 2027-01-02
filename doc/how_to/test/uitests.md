# Test UI rendering

This guide addresses how to test the UI with Pytest and Playwright.

---

Testing is key to developing robust and performant applications. Particularly when you build complex UIs you will want to ensure that it behaves as expected. Unit tests will allow you test that the logic on the backend behaves correctly, but it is also useful to test that the UI is rendered correctly and responds appropriately.

For testing the UI we recommend the framework [Playwright](https://playwright.dev/). Panel itself is tested with this framework.

Before you get started ensure you have installed the required dependencies:

```bash
pip install panel pytest pytest-playwright
```

and ensure `playwright` sets up the browsers it will use to display the applications:

```bash
playwright install
```

## Create the app

Let's create a simple data app for testing. The app sleeps 0.5 seconds (default) when loaded and when the button is clicked.

![app.py](https://assets.holoviz.org/panel/gifs/pytest.gif)

Create the file `app.py` and add the code below (don't worry about the contents of the app for now):

:::{card} app.py

```{code-block} python

import time

import panel as pn
import param

class App(pn.viewable.Viewer):
    run = param.Event(doc="Runs for click_delay seconds when clicked")
    runs = param.Integer(doc="The number of runs")
    status = param.String(default="No runs yet")

    load_delay = param.Number(default=0.5)
    run_delay = param.Number(default=0.5)

    def __init__(self, **params):
        super().__init__(**params)

        result = self._load()
        self._time = time.time()


        self._status_pane = pn.ui.Markdown(self.status, height=40, align="start", margin=(0,5,10,5))
        self._result_pane = pn.ui.Column(result)
        self._view = pn.ui.Column(
            pn.ui.Row(pn.ui.Button.from_param(self.param.run, sizing_mode="fixed"), self._status_pane),
            self._result_pane
        )

    def __panel__(self):
        return self._view

    def _start_run(self):
        self.status = f"Running ..."
        self._time = time.time()

    def _stop_run(self):
        now = time.time()
        duration = round(now-self._time,3)
        self._time = now
        self.runs+=1
        self.status=f"Finished run {self.runs} in {duration}sec"

    @param.depends("run", watch=True)
    def _run_with_status_update(self):
        self._start_run()
        self._result_pane[:] = [self._run()]
        self._stop_run()

    @param.depends("status", watch=True)
    def _update_status_pane(self):
        self._status_pane.object = self.status

    def _load(self):
        time.sleep(self.load_delay)
        return "Loaded"

    def _run(self):
        time.sleep(self.run_delay)
        return f"Result {self.runs+1}"


if pn.state.served:
    pn.extension(sizing_mode="stretch_width")

    App().servable()
```

:::

Serve the app via `panel serve app.py` and open [http://localhost:5006/app](http://localhost:5006/app) in your browser to see what it does.

## Create a conftest.py

The `conftest.py` file should be placed alongside your tests and will be loaded automatically by pytest. It is often used to declare [fixtures](https://docs.pytest.org/en/latest/explanation/fixtures.html) that allow you declare reusable components. It will:

- provide a `serve` fixture that serves a Panel app in a background thread, waits until the server responds, returns the URL and stops the server after the test.
- provide a `served_script` fixture that runs `panel serve` on a script in a separate process, waits until the server responds, returns the URL and stops the process after the test.
- clean up the Panel *state* after each test.

Both fixtures pick a free port for each server, so tests do not collide on a fixed port, and they wait for the server instead of sleeping for a fixed time, so tests are neither flaky nor slow.

Create the file `conftest.py` and add the code below.

:::{card} conftest.py

```{code-block} python
"""Shared configuration and fixtures for testing Panel apps"""
import socket
import subprocess
import sys
import time
import urllib.request

from pathlib import Path

import panel as pn
import pytest


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(url, timeout=10):
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(url):
                return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


@pytest.fixture
def serve():
    """Serve a Panel app in a thread and return its URL."""
    servers = []

    def _serve(app, **kwargs):
        port = _free_port()
        server = pn.serve(
            app, port=port, address="127.0.0.1", websocket_origin=f"127.0.0.1:{port}",
            threaded=True, show=False, **kwargs
        )
        servers.append(server)
        url = f"http://127.0.0.1:{port}"
        _wait_for_server(url)
        return url

    yield _serve
    for server in servers:
        server.stop()


@pytest.fixture
def served_script():
    """Serve a script with `panel serve` in a subprocess and return its URL."""
    processes = []

    def _serve(path, *args):
        port = _free_port()
        process = subprocess.Popen([
            sys.executable, "-m", "panel", "serve", str(path),
            "--port", str(port), "--address", "127.0.0.1",
            "--allow-websocket-origin", f"127.0.0.1:{port}", *args
        ])
        processes.append(process)
        url = f"http://127.0.0.1:{port}/{Path(path).stem}"
        _wait_for_server(url, timeout=30)
        return url

    yield _serve
    for process in processes:
        process.terminate()
        process.wait()


@pytest.fixture(autouse=True)
def server_cleanup():
    """Clean up the Panel state after each test."""
    yield
    pn.state.reset()
```

:::

For more inspiration see the [Panel `conftest.py` file](https://github.com/holoviz/panel/blob/main/panel/tests/conftest.py).

## Test the app UI

Now let us actually set up some UI tests, we will want to assert that the app:

- Renders a *Run* button and the initial status
- Updates as expected when the *Run* button is clicked

Create the file `test_app_frontend.py` and add the code below.

:::{card} test_app_frontend.py

```{code-block} python
from playwright.sync_api import expect

from app import App


def create_app():
    return App(load_delay=0.1, run_delay=0.1)


def test_app_runs(page, serve):
    # Given
    page.goto(serve(create_app))
    button = page.get_by_role("button", name="Run")
    expect(button).to_be_visible()
    expect(page.get_by_text("No runs yet")).to_be_visible()

    for index in range(2):
        # When
        button.click()
        # Then
        expect(page.get_by_text(f"Finished run {index + 1}")).to_be_visible()
        expect(page.get_by_text(f"Result {index + 1}")).to_be_visible()
```

:::

A few things to notice:

- We pass the *function* `create_app` to `serve` rather than an `App` instance. Panel calls the function once per browser session, so every session gets its own `App`, exactly like `panel serve app.py` does.
- We use Playwright's [`expect`](https://playwright.dev/python/docs/test-assertions) assertions. They retry until the condition is met or a timeout (5 seconds by default) is reached, so there is no need for `time.sleep` while the browser and the server talk to each other.
- We find elements with [locators](https://playwright.dev/python/docs/locators) like `get_by_role` and `get_by_text`, which find elements the way a user sees them instead of relying on the internal HTML structure of Panel components.

Let's run `pytest`. We will add the `--headed` and `--slowmo` arguments to see what is going on in the browser. This is very illustrative and also helpful for debugging purposes.

```bash
pytest test_app_frontend.py --headed --slowmo 1000
```

![Playwright UI test with --headed enabled](https://assets.holoviz.org/panel/gifs/uitest.gif)

## Test a served script

The `serve` fixture serves a Python object. To test an app script exactly the way it runs in production, including the code inside `if pn.state.served:`, serve the script with `panel serve` using the `served_script` fixture.

Create the file `test_app_script.py` and add the code below.

:::{card} test_app_script.py

```{code-block} python
from playwright.sync_api import expect


def test_app_script(page, served_script):
    page.goto(served_script("app.py"))

    page.get_by_role("button", name="Run").click()

    expect(page.get_by_text("Finished run 1")).to_be_visible()
```

:::

Any extra arguments are passed on to `panel serve`, for example `served_script("app.py", "--num-procs", "1")`.

## Check for browser errors

Some errors only show up in the browser console, for example a JavaScript error raised while rendering a component. Listen to the `console` and `pageerror` events of the page to fail the test when they happen.

Add the test below to `test_app_frontend.py`.

:::{card} test_app_frontend.py

```{code-block} python
def test_app_has_no_browser_errors(page, serve):
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    page.goto(serve(create_app))
    expect(page.get_by_role("button", name="Run")).to_be_visible()

    assert errors == []
```

:::

## Take screenshots

Screenshots let you, a reviewer or an AI assistant *see* what the app looks like without opening a browser. Use [`page.screenshot`](https://playwright.dev/python/docs/screenshots) for the whole page or `locator.screenshot` for a single element. Set the viewport size first so the screenshots have the same size every time.

Add the test below to `test_app_frontend.py`.

:::{card} test_app_frontend.py

```{code-block} python
def test_app_screenshot(page, serve, tmp_path):
    page.set_viewport_size({"width": 800, "height": 400})
    page.goto(serve(create_app))
    button = page.get_by_role("button", name="Run")
    button.click()
    expect(page.get_by_text("Finished run 1")).to_be_visible()

    page.screenshot(path=tmp_path / "app.png", full_page=True)
    button.screenshot(path=tmp_path / "button.png")
```

:::

Always wait for the UI to reach the state you want to capture, here with `expect`, before taking the screenshot. Replace `tmp_path` with a folder of your own, for example `Path("screenshots")`, if you want to keep the files after the test run.

You can also let `pytest-playwright` take a screenshot automatically whenever a test fails:

```bash
pytest test_app_frontend.py --screenshot only-on-failure --output test-results
```

The screenshots are saved in the `test-results` folder.

## Debug a failing test

`pytest-playwright` provides several options that help you understand why a UI test fails:

| Option | Effect |
|---|---|
| `--headed` | Show the browser window while the test runs. |
| `--slowmo 1000` | Wait 1000 milliseconds between each Playwright action. |
| `--screenshot only-on-failure` | Save a screenshot of each failing test in the `--output` folder. |
| `--tracing retain-on-failure` | Save a [trace](https://playwright.dev/python/docs/trace-viewer) of each failing test in the `--output` folder. Open it with `playwright show-trace <path to trace.zip>`. |
| `--browser firefox` | Run the tests in Firefox instead of Chromium. The options are `chromium`, `firefox` and `webkit`. |

## Record the test code

Writing code to test complex UIs can be quite cumbersome, thankfully there is an easier way. Playwright allows you to record UI interactions as you navigate your live app and translates these interactions as code (see the [Playwright codegen](https://playwright.dev/python/docs/codegen) documentation for more detail).

You can try it yourself by launching the app again:

```bash
panel serve app.py
```

and starting the Playwright recorder:

```bash
playwright codegen http://localhost:5006/app
```

![Playwright Code generation demo](https://assets.holoviz.org/panel/gifs/codegen.gif)

## Related Resources

- [Smoke test apps](smoke) to check that app scripts run and render without errors.
- [Test functionality and performance](pytest) with Pytest.
- [Playwright for Python](https://playwright.dev/python/docs/intro) documentation.
- [Panel's own UI tests](https://github.com/holoviz/panel/tree/main/panel/tests/ui).
