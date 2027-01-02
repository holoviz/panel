# Smoke test apps

This guide addresses how to quickly check that one or many Panel app scripts run and render without errors.

---

A smoke test does not check *what* an app does, only that it does not crash. It is the cheapest test you can write, and it is a good first check for every app, including apps that were generated or edited by an AI assistant. Once an app passes its smoke test, add [unit tests](pytest) for its logic and [UI tests](uitests) for its behavior in the browser.

Before you get started ensure you have installed the required dependencies:

```bash
pip install panel pytest
```

## Create the apps

Let's create a folder `apps/` with two small apps. Most Panel apps only call `pn.extension()` and `.servable()` when they are served with `panel serve`, so both apps put that code inside an `if pn.state.served:` block.

:::{card} apps/app_slider.py

```{code-block} python
import panel as pn

slider = pn.ui.IntSlider(label="Value", start=0, end=10, value=5)
layout = pn.ui.Column(slider, pn.bind(lambda value: f"Value: {value}", slider))

if pn.state.served:
    pn.extension()
    layout.servable()
```

:::

The second app has a bug: it uses a variable that does not exist, but only inside the `if pn.state.served:` block.

:::{card} apps/app_broken.py

```{code-block} python
import panel as pn

slider = pn.ui.IntSlider(label="Value", start=0, end=10, value=5)

if pn.state.served:
    pn.extension()
    pn.ui.Column(slider, undefined_name).servable()
```

:::

## Create the smoke test

A plain `import` of `app_broken.py` would succeed, because `pn.state.served` is `False` outside of `panel serve` and the broken line never runs. The smoke test below therefore runs each script the way `panel serve` does: `panel serve` runs your script as a module whose name starts with `bokeh_app_`, which is what makes `pn.state.served` return `True` (this relies on a Panel implementation detail, so check it again when you upgrade Panel). The test then renders every Panel object and `pn.viewable.Viewer` the script defines, which catches errors that only happen when a component is displayed.

Create the file `test_smoke.py` next to the `apps/` folder and add the code below.

:::{card} test_smoke.py

```{code-block} python
"""Smoke tests: every app in apps/ runs and renders without errors."""
import runpy

from pathlib import Path

import pytest

import panel as pn

APPS_DIR = Path(__file__).parent / "apps"
APP_FILES = sorted(APPS_DIR.glob("app_*.py"))


@pytest.fixture(autouse=True)
def reset_panel_state():
    """Clean up the Panel state after each test."""
    yield
    pn.state.reset()


@pytest.mark.parametrize("app_path", APP_FILES, ids=[p.stem for p in APP_FILES])
def test_app_runs_and_renders(app_path, monkeypatch):
    # Apps may read files or import helper modules relative to their own folder
    monkeypatch.chdir(app_path.parent)
    monkeypatch.syspath_prepend(str(app_path.parent))

    # A module name starting with "bokeh_app_" makes pn.state.served True
    namespace = runpy.run_path(str(app_path), run_name="bokeh_app_smoke_test")

    for obj in namespace.values():
        if isinstance(obj, (pn.viewable.Viewable, pn.viewable.Viewer)):
            pn.panel(obj).get_root()
```

:::

Run `pytest test_smoke.py`:

```bash
$ pytest test_smoke.py
=================================== test session starts
...
collected 2 items

test_smoke.py F.                                                                      [100%]

======================================== FAILURES
...
>       pn.ui.Column(slider, undefined_name).servable()
E       NameError: name 'undefined_name' is not defined

apps/app_broken.py:7: NameError
================================= short test summary info
FAILED test_smoke.py::test_app_runs_and_renders[app_broken] - NameError: name 'undefined_name' is not defined
=============================== 1 failed, 1 passed
```

The test points straight at the broken line. Fix `app_broken.py` by replacing `undefined_name` with `"Fixed"` and run the test again to see both apps pass.

Every new `apps/app_*.py` file is picked up automatically, so this one test file covers all your apps.

:::{tip}
`runpy.run_path` runs the script in a fresh namespace every time, so you do not need to remove it from `sys.modules` afterwards. Global settings such as `pn.extension(sizing_mode=...)` do carry over to the apps that run after it.
:::

:::{note}
The smoke test runs without a user session, so `pn.state.curdoc` and `pn.state.location` are `None`. Apps that use them, for example to sync widgets with the URL, fail this test even though they work with `panel serve`. Test those with the `served_script` fixture described in [Test UI rendering](uitests).
:::

## Smoke test in the browser

The test above runs your Python code, but it does not run the JavaScript that displays the app in the browser. To also check that the app loads in a real browser without errors, serve it and open it with Playwright as described in [Test UI rendering](uitests).

## Related Resources

- [Test functionality and performance](pytest) with Pytest.
- [Test UI rendering](uitests) with Pytest and Playwright.
- [Panel's own tests](https://github.com/holoviz/panel/tree/main/panel/tests).
