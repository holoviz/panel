import sys

from http.client import HTTPConnection
from subprocess import PIPE, Popen

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.tests.util import wait_until

pytestmark = [pytest.mark.jupyter, pytest.mark.pyodide]


def _assert_serves_mjs_as_javascript():
    conn = HTTPConnection("localhost:8123")
    try:
        conn.request("HEAD", '/static/pyodide/pyodide.mjs')
        response = conn.getresponse()
    finally:
        conn.close()
    assert response.status == 200
    assert response.getheader('Content-Type', '').startswith(('text/javascript', 'application/javascript'))


@pytest.fixture()
def launch_jupyterlite():
    process = Popen(
        [
            sys.executable, "-c",
            "import mimetypes, runpy; "
            "mimetypes.add_type('text/javascript', '.mjs'); "
            "runpy.run_module('http.server', run_name='__main__')",
            "8123", "--directory", 'lite/dist/',
        ], stdout=PIPE
    )
    def serving():
        conn = HTTPConnection("localhost:8123")
        try:
            conn.request("HEAD", 'index.html')
            return conn.getresponse() is not None
        except ConnectionRefusedError:
            return False
        finally:
            conn.close()

    try:
        wait_until(serving)
    except TimeoutError as e:
        process.terminate()
        process.wait()
        raise RuntimeError("Failed to start http server") from e
    try:
        _assert_serves_mjs_as_javascript()
        yield
    finally:
        process.terminate()
        process.wait()


@pytest.mark.flaky(reruns=3, reruns_delay=5)
@pytest.mark.filterwarnings("ignore::ResourceWarning")
def test_jupyterlite_execution(launch_jupyterlite, page):
    # INFO: Needs TS changes uploaded to CDN. Relevant when
    # testing a new version of Bokeh.
    page.goto("http://localhost:8123/index.html")
    page.wait_for_load_state('networkidle')

    page.locator('text="Getting_Started.ipynb"').first.dblclick()
    page.wait_for_load_state('networkidle')

    for _ in range(6):
        page.locator('jp-button[data-command="notebook:run-cell-and-select-next"]').click()
        if page.locator('.jp-Dialog').count() == 1: # Select the kernel if pop-up
            page.locator('.jp-select-wrapper > select').select_option('Python (Pyodide)')
            page.locator('.jp-Dialog button.jp-mod-accept').click()
        page.wait_for_load_state('networkidle')
        expect(page.locator('.jp-Notebook-ExecutionIndicator')).to_have_attribute('data-status', 'idle', timeout=60_000)

    page.locator('.noUi-handle').click()

    page.keyboard.press('ArrowRight')

    expect(page.locator('.bk-panel-models-markup-HTML').locator('div').locator('pre')).to_have_text('0.1')
