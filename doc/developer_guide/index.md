# Developer Guide

Welcome. We are so happy you've decided to contribute.

## Setting up a development environment

The Panel library is a project that provides a wide range of data interfaces and an extensible set of plotting backends, which means the development and testing process involves a broad set of libraries.

This guide describes how to install and configure development environments.

If you have any problems with the steps here, please reach out in the `dev` channel on [Discord](https://discord.gg/rb6gPXbdAr) or on [Discourse](https://discourse.holoviz.org/).

## Preliminaries

### Basic understanding of how to contribute to Open Source

If this is your first open-source contribution, please study one
or more of the below resources.

- [How to Get Started with Contributing to Open Source | Video](https://youtu.be/RGd5cOXpCQw)
- [Contributing to Open-Source Projects as a New Python Developer | Video](https://youtu.be/jTTf4oLkvaM)
- [How to Contribute to an Open Source Python Project | Blog post](https://www.educative.io/blog/contribue-open-source-python-project)

### Git

The Panel source code is stored in a [Git](https://git-scm.com) source control repository. The first step to working on Panel is to install Git onto your system. There are different ways to do this, depending on whether you use Windows, Mac, or Linux.

To install Git on any platform, refer to the [Installing Git](https://git-scm.com/book/en/v2/Getting-Started-Installing-Git) section of the [Pro Git Book](https://git-scm.com/book/en/v2).

To contribute to Panel, you will also need [Github account](https://github.com/join) and knowledge of the [_fork and pull request workflow_](https://docs.github.com/en/get-started/quickstart/contributing-to-projects).

### Pixi

Developing all aspects of Panel requires a wide range of packages in different environments. To make this more manageable, Pixi manages the developer experience. To install Pixi, follow [this guide](https://pixi.sh/latest/#installation).

:::{admonition} Note
:class: info

You may want to update Pixi occasionally, especially when troubleshooting, to get the latest fixes and improvements:

```bash
pixi self-update
```

:::


#### Glossary

- Tasks: A task is what can be run with `pixi run <task-name>`. Tasks can be anything from installing packages to running tests.
- Environments: An environment is a set of packages installed in a virtual environment. Each environment has a name; you can run tasks in a specific environment with the `-e` flag. For example, `pixi run -e test-core test-unit` will run the `test-unit` task in the `test-core` environment.
- Lock-file: A lock-file is a file that contains all the information about the environments.

For more information, see the [Pixi documentation](https://pixi.sh/latest/).

:::{admonition} Note
:class: info

The first time you run `pixi`, it will create a `.pixi` directory in the source directory.
This directory will contain all the files needed for the virtual environments.
The `.pixi` directory can be large, so it is advised not to put the source directory into a cloud-synced directory.
:::

## Installing the Project

### Cloning the Project

The source code for the Panel project is hosted on [GitHub](https://github.com/holoviz/panel). The first thing you need to do is clone the repository.

1. Go to [github.com/holoviz/panel](https://github.com/holoviz/panel)
2. [Fork the repository](https://docs.github.com/en/get-started/quickstart/contributing-to-projects#forking-a-repository)
3. Run in your terminal: `git clone https://github.com/<Your Username Here>/panel`

The instructions for cloning above created a `panel` directory at your file system location.
This `panel` directory is the _source checkout_ for the remainder of this document, and your current working directory is this directory.

### Fetch tags from upstream

The version number of the package depends on [`git tags`](https://git-scm.com/book/en/v2/Git-Basics-Tagging), so you need to fetch the tags from the upstream repository:

```bash
git remote add upstream https://github.com/holoviz/panel.git
git fetch --tags upstream
git push --tags
```

## Start developing

To start developing, run the following command, this will create an environment called `default` (in `.pixi/envs`), install Panel in [editable mode](https://pip.pypa.io/en/stable/topics/local-project-installs/#editable-installs), and install `pre-commit` git hooks:

```bash
pixi run setup-dev
```

:::{admonition} Note
:class: info

The first time you run it, it will create a `pixi.lock` file with information for all available environments.
This command will take a minute or so to run.
:::

All available tasks can be found by running `pixi task list`, the following sections will give a brief introduction to the most common tasks.

:::{admonition} Note
:class: info

If a pixi command fails to lock or install an environment, you can try to limit the number of [concurrent solves](https://pixi.sh/latest/reference/cli/pixi/install/#arg---concurrent-solves) and/or [concurrent downloads](https://pixi.sh/latest/reference/cli/pixi/install/#arg---concurrent-downloads), An example of this is:

```bash
pixi install --concurrent-solves 4 --concurrent-downloads 4
```
:::

### Editable install

It can be advantageous to install Panel in [editable mode](https://pip.pypa.io/en/stable/topics/local-project-installs/#editable-installs):

```bash
pixi run install
```

:::{admonition} Note
:class: info

Currently, this needs to be run for each environment. So, if you want to install in the `test-ui` environment, you can add `--environment` / `-e` to the command:

```bash
pixi run -e test-ui install
```

You can find the list of environments in the **pixi.toml** file or via the command `pixi info`.

:::

### Syncing Git tags with upstream repository

If you are working from a forked repository of Panel, you will need to sync the tags with the upstream repository.
This is needed because the Panel version number depends on [`git tags`](https://git-scm.com/book/en/v2/Git-Basics-Tagging).
Syncing the git tags can be done with:

```bash
pixi run sync-git-tags
```

## Developer Environment

The `default` environment is meant to provide all the tools needed to develop Panel.

This environment is created by running `pixi run setup-dev`. Run `pixi shell` to activate it; this is equivalent to `source venv/bin/activate` in a Python virtual environment or `conda activate` in a conda environment.

If you need to run a command directly instead of via `pixi`, activate the environment and run the command (e.g. `pixi shell` and `pytest panel/tests/<somefile.py>`).

### VS Code

This environment can also be selected in your IDE. In VS Code, this can be done by running the command `Python: Select Interpreter` and choosing `{'default': Pixi}`.

<p style="text-align: center">
  <img
    src="https://assets.holoviews.org/static/dev_guide/001.png"
    alt="001"
    style="width: 45%; display: inline-block"
  />
  <img
    src="https://assets.holoviews.org/static/dev_guide/002.png"
    alt="002"
    style="width: 45%; display: inline-block"
  />
</p>

To confirm you are using this dev environment, check the bottom right corner:

![003](https://assets.holoviews.org/static/dev_guide/003.png)

### Jupyter Lab

You can launch Jupyter lab with the `default` environment with `pixi run lab`. This can be advantageous when you need to edit the documentation or debug an example notebook.

## Linting

Panel uses [`pre-commit`](https://pre-commit.com/) to lint and format the source code. `pre-commit` is installed automatically when running `pixi run setup-dev`; it can also be installed with `pixi run lint-install`.
`pre-commit` runs all the linters when a commit is made locally. Linting can be forced to run for all the files with:

```bash
pixi run lint
```

:::{admonition} Note
:class: info

Alternatively, if you have `pre-commit` installed elsewhere you can run:

```bash
pre-commit install  # To install
pre-commit run --all-files  # To run on all files
```

:::

## Testing

To help keep Panel maintainable, all Pull Requests (PR) with code changes should typically be accompanied by relevant tests. While exceptions may be made for specific circumstances, the default assumption should be that a Pull Request without tests will not be merged.

There are three types of tasks and five environments related to tests.

### Unit tests

Unit tests are usually small tests executed with [pytest](https://docs.pytest.org). They can be found in `panel/tests/`.
Unit tests can be run with the `test-unit` task:

```bash
pixi run test-unit
```

The task is available in the following environments: `test-310`, `test-311`, `test-312`, and `test-core`. Where the first ones have the same environments except for different Python versions, and `test-core` only has a core set of dependencies.

If you haven't set the environment flag in the command, a menu will help you select which one of the environments to use.

### Performance benchmarks

Run `pixi run benchmark` from the repository root to try each [ASV](https://asv.readthedocs.io/) benchmark once. The task initializes ASV's machine file if needed. The suite measures Python work from a cold import through session cleanup, including the first WebSocket document response. Interaction benchmarks apply patches under the document lock, run scheduled callbacks and serialize the reply. For example, a slider change can replace a HoloViews plot in a rendered pane. These benchmarks exclude browser rendering and debounce delays.

In an environment with Panel installed from this checkout, install `asv`, `virtualenv`, `diskcache`, `hvplot`, `matplotlib`, `pandas` and `plotly`. The Material UI cases also need `panel-material-ui`. Then run:

```bash
asv machine --yes  # once per machine
asv run --python=same --quick
asv run --python=same --quick -b 'layout.NamedLayout'
```

`--python=same` uses the installed Panel without rebuilding it. If your editable install points elsewhere, set `ASV_PYTHONPATH` to the absolute path of this checkout for that command only. ASV ignores `PYTHONPATH`.

To compare commits, leave `ASV_PYTHONPATH` unset and commit your changes first. ASV builds a wheel for each revision with `PANEL_LITE=1` to skip TypeScript compilation and asset downloads. This makes comparisons possible without Node.js, but benchmarks can't depend on generated bundles. Run the full suite from the repository root with Python 3.14:

```bash
python -m pip install asv==0.6.6 virtualenv==21.19.0
asv machine --yes  # once per machine
asv check
asv continuous main HEAD --factor 1.15 --no-stats --interleave-rounds
asv compare main HEAD --split --factor 1.15 --no-stats
python scripts/check_benchmark_tracks.py "$(git rev-parse main)" "$(git rev-parse HEAD)"
```

ASV runs the current benchmarks against both wheels with the runtime dependencies pinned in `benchmarks/requirements.txt`. Check that both wheels pass `pip check` when updating the pins or Panel's dependency bounds. The suite sets `PANEL_INLINE=false` so development builds and releases both load bundles from the CDN by default. `--python=same` uses your installed dependencies instead of the pins.

The track check compares results from the same machine and ASV environment. If more than one pair matches, pass `--machine NAME` or `--env NAME` to `scripts/check_benchmark_tracks.py` to select one.

Add the `run-benchmarks` label to a pull request to compare GitHub's test merge commit with its first parent, the tip of the base branch. This isolates the PR even when its branch is behind the base. New commits rerun the comparison while the label is present. Every Monday the same job compares `main` in `holoviz/panel` with its first-parent history from a week earlier.

CI runs all `track_*` cases and a subset of timings for components, interactions, layouts, query edits and cache hits. The job summary shows the split comparison and lists any count or size changes separately. A median time increase over 15% or any change to a tracked value, even a decrease, fails the job.

Cases that need an API missing from an older release (such as the chat queue in 1.11.2) show up as `n/a`. A change to a private API's signature or return value can cause an error instead. Pass `--show-stderr` to see the details.

For a focused comparison, run `asv continuous main HEAD -b 'layout.NamedLayout'`. Use `--quick` to check that benchmarks work, not to compare timings. `asv publish` graphs saved results for commits on `main`; run `asv preview` to view them.

Some timings cover a batch of operations to reduce noise. For example, each `state.Execute` sample runs 100 callbacks. Expect more noise from first page and autoload requests, which use a fresh server per sample, and from the cold-start benchmark `timeraw_first_root`. Check the spread before interpreting a small difference.

`interaction.Updates` counts extra Bokeh models still alive after 100 bound output replacements and garbage collection. `document.Cleanup` counts surviving models after destroying five documents with 500 sliders each. These counts don't measure total process memory.

To add a benchmark, put a class in the relevant module under `benchmarks/`. Prepare inputs in `setup`, measure one operation in `time_*`, and release resources in `teardown`. Use `params` and `param_names` to vary input sizes, or `track_*` for counts and sizes. Run `asv check` and a quick run filtered to the new class.

### Example tests

Panel's documentation consists mainly of Jupyter Notebooks. The example tests execute all the notebooks and fail if an error is raised. Example tests are possible thanks to [nbval](https://nbval.readthedocs.io/) and can be found in the `examples/` folder.
Example tests can be run with the following command:

```bash
pixi run test-example
```

This task has the same environments as the unit tests except for `test-core`.

### UI tests

Panel provides web components that users can interact with through the browser. UI tests allow checking that these components get displayed as expected and that the backend <-> front-end bi-communication works correctly. UI tests are possible thanks to [Playwright](https://playwright.dev/python/).
The tests can be found in the `panel/tests/ui/` folder.
UI tests can be run with the following task. This task is only available in the `test-ui` environment. The first time you run it, it will download the necessary browser files to run the tests in Chromium.

```bash
pixi run test-ui
```

#### Testing with a slow connection

Some tests only pass because everything is fast. To find out whether a test waits for what it needs, delay the messages between Python and the browser with `--ui-delay=browser`, `server` or `both`, or the browser's animation frames with `--ui-delay=frames`:

```bash
pytest panel/tests/ui/widgets/test_tabulator.py --ui -p panel.tests.ui.latency --ui-delay=both --force-reruns=0
```

#### Testing with other browsers

The `test-ui` task explicitly selects Chromium.
To run the UI tests with WebKit instead, install its browser files and invoke pytest directly in the same environment:

```bash
pixi run -e test-ui playwright install webkit
pixi run -e test-ui pytest panel/tests/ui --ui --browser webkit
```

For Firefox, replace `webkit` with `firefox` in both commands.
You can also repeat `--browser` to run the tests with multiple browsers:

```bash
pixi run -e test-ui playwright install chromium firefox webkit
pixi run -e test-ui pytest panel/tests/ui --ui --browser chromium --browser firefox --browser webkit
```

To investigate a particular failure, replace `panel/tests/ui` with the path to the affected test file, or add `-k` followed by a test-name expression.
Add `--headed` to observe the browser while the test runs.

WebKit can help reproduce browser-specific failures seen on macOS when you are developing on another operating system.
However, running WebKit on Linux or Windows is not a substitute for testing on macOS, since platform-specific behavior can still differ.
See the [Playwright pytest plugin reference](https://playwright.dev/python/docs/test-runners) for more browser and debugging options.

## Documentation

The documentation can be built with the command:

```bash
pixi run docs-build
```

As Panel uses notebooks for much of the documentation, this will take significant time to run (around an hour).

A development version of Panel can be found [here](https://holoviz-dev.github.io/panel/). You can ask a maintainer if they want to make a dev release for your PR, but there is no guarantee they will say yes.

To be able to run cells interactively you need `pyodide` server, this can be run with:

```bash
pixi run docs-server
```

### Markdown docs and `llms.txt`

As part of `docs-build`, Panel also generates clean Markdown versions of its documentation together with an `llms.txt` index file that points AI assistants at the most relevant pages.

The build produces:

- `builtdocs/markdown/` - a Markdown rendering of the documentation
- `builtdocs/llms.txt` - an index of the most useful documentation pages for LLM-assisted development

See [Using Panel with an AI assistant](../how_to/use_llms.md) for how to consume these docs with an AI assistant.

## Build

Panel has four build tasks, for building packages for Pip, Conda, Pyodide, and NPM.

```bash
pixi run build-pip
pixi run build-conda
pixi run build-pyodide
pixi run build-npm
```

## Continuous Integration

Every push to the `main` branch or any PR branch on GitHub automatically triggers a test build with [GitHub Actions](https://github.com/features/actions).

You can see the list of all current and previous builds at [this URL](https://github.com/holoviz/panel/actions)

### Etiquette

GitHub Actions provides free build workers for open-source projects. A few considerations will help you be considerate of others needing these limited resources:

- Run the tests locally before opening or pushing to an opened PR.

- Group commits to meaningful chunks of work before pushing to GitHub (i.e., don't push on every commit).


## Next Steps

You will likely want to check out the

- [Extensions Guide](extensions.md)
- [WASM Guide](wasm.md)
- [Developing custom models](custom_models.md)

## Useful Links

- [Dev version of Panel Site](https://holoviz-dev.github.io/panel)
  - Use this to explore new, not yet released features and docs
- [Panel main branch on Binder](https://mybinder.org/v2/gh/holoviz/panel/main?urlpath=lab/tree/examples)
  - Use this to quickly explore and manually test the newest panel features in a fresh environment with all requirements installed.
  - Replace `main` with `name-of-other-branch` or `version`for other branches.
    - For example https://mybinder.org/v2/gh/holoviz/panel/v1.2.1?urlpath=lab/tree/examples

```{toctree}
:titlesonly:
:hidden:
:maxdepth: 2

extensions
wasm
Developing custom models <custom_models>
```
