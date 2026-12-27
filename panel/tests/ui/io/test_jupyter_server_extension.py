import os
import sys

from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.tests.util import open_jupyter_preview, wait_until

pytestmark = pytest.mark.jupyter


def test_jupyter_server(page, jupyter_preview):
    open_jupyter_preview(page, f"{jupyter_preview}/app.py")
    page.wait_for_load_state('networkidle')

    assert page.text_content('pre') == '0'

    page.click('button')

    wait_until(lambda: page.text_content('pre') == '1', page)

    page.click('button')

    wait_until(lambda: page.text_content('pre') == '2', page)


def test_jupyter_server_custom_resources(page, jupyter_preview):
    open_jupyter_preview(page, f"{jupyter_preview}/app.py")
    page.wait_for_load_state('networkidle')

    assert page.locator('.bk-Row').evaluate("""(element) =>
        window.getComputedStyle(element).getPropertyValue('background-color')""") == 'rgb(128, 0, 128)'


@pytest.mark.flaky(reruns=3, reruns_delay=5)
def test_jupyter_server_kernel_error(page, jupyter_preview):
    open_jupyter_preview(page, f"{jupyter_preview}/app.py?kernel=blah")
    page.wait_for_load_state('networkidle')

    expect(page.locator('#error-type')).to_have_text("Kernel Error")
    expect(page.locator('#error')).to_have_text("No such kernel 'blah'")

    page.select_option('select#kernel-select', 'python3')

    wait_until(lambda: page.text_content('pre') == '0', page)

    page.click('button')

    wait_until(lambda: page.text_content('pre') == '1', page)


def test_jupyter_server_session_arg_theme(page, jupyter_preview):
    open_jupyter_preview(page, f"{jupyter_preview}/app.py?theme=dark")
    page.wait_for_load_state('networkidle')

    # The base template styles the body for the dark theme.
    expect(page.locator('body')).to_have_css('color', 'rgb(255, 255, 255)')
    expect(page.locator('body')).to_have_css('background-color', 'rgb(18, 18, 18)')


def test_jupyter_server_direct_navigation_requires_confirmation(page, jupyter_preview):
    page.goto(f"{jupyter_preview}/app.py?theme=dark")

    expect(page.locator('#confirm-path')).to_have_text('panel/tests/ui/io/app.py'.replace("/", os.sep))
    expect(page.locator('#confirm-kernel')).to_have_text('default')
    expect(page.locator('pre')).to_have_count(0)

    page.locator('#confirm-run').click()

    expect(page.locator('pre')).to_have_text('0', timeout=30000)
    assert page.url == f"{jupyter_preview}/app.py?theme=dark"
    page.click('button')
    wait_until(lambda: page.text_content('pre') == '1', page)


def test_jupyter_config():
    # If this test fails, run `pip install -e .` again
    jp_files = (Path(sys.prefix) / 'etc' / 'jupyter').rglob('panel-client-jupyter.json')
    assert len(list(jp_files)) == 2
