# Test the optional test dependencies

```bash
python scripts/check_test_extra.py --report-dir test-extra-results
```

This creates a fresh virtual environment, installs only the local checkout's
`[tests]` extra, and runs a small smoke suite both serially and with two xdist
workers. One test intentionally fails on its first attempt and must pass when
`pytest-rerunfailures` retries it. The suite also exercises configured plugins,
async tests, timeout registration, and Panel binding and Bokeh model creation.
Reports include the resolved plugin versions and both JUnit XML results.

No optional plotting packages or pandas are preinstalled. The environment is
deleted after the subprocesses finish. `PANEL_LITE=1` skips JavaScript build hooks,
since these smoke tests exercise Python integration. The check requires package
index access, and is a dependency-install check, not the full Panel test suite.

The test extra and Pixi both allow current `pytest-rerunfailures` releases.
The `pytest<9.2` bound remains because of the documented xdist grouping issue in
`pixi.toml`. The rerun plugin's [changelog](https://github.com/pytest-dev/pytest-rerunfailures/blob/master/CHANGES.rst)
documents pytest 9.1 support in 16.4 and subsequent retry fixes.
