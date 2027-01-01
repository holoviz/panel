import sys

import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect

from panel.tests import util

pytestmark = pytest.mark.ui


@pytest.fixture
def headless_ci(monkeypatch, browser_type_launch_args):
    # Automatic fallback can mask a missing explicit software renderer.
    args = [*browser_type_launch_args.get('args', []), '--disable-software-rasterizer']
    monkeypatch.setitem(browser_type_launch_args, 'args', args)
    if sys.platform == 'linux' and browser_type_launch_args.get('headless', True):
        # CI sets DISPLAY even when there is no X server.
        monkeypatch.setitem(browser_type_launch_args, 'env', {'DISPLAY': ':65535'})


@pytest.mark.only_browser('chromium')
@pytest.mark.webgl
def test_webgl_without_automatic_fallback(headless_ci, page):
    assert page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')")


@pytest.mark.webgl
def test_webgl_wait_limits(page):
    assert expect._timeout == util.WAIT_TIMEOUT == (60_000 if util.CI else 20_000)
    assert util.LOAD_TIMEOUT == (60_000 if util.CI else 30_000)


def test_default_wait_limits(page):
    assert expect._timeout == util.WAIT_TIMEOUT == (60_000 if util.CI else 5000)
    assert util.LOAD_TIMEOUT == (60_000 if util.CI else 15_000)
