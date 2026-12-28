import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect

from panel.tests import util

pytestmark = pytest.mark.ui


@pytest.fixture
def no_automatic_fallback(monkeypatch, browser_type_launch_args):
    # Automatic fallback can mask a missing explicit software renderer.
    args = [*browser_type_launch_args.get('args', []), '--disable-software-rasterizer']
    monkeypatch.setitem(browser_type_launch_args, 'args', args)


@pytest.mark.only_browser('chromium')
@pytest.mark.webgl
def test_webgl_without_automatic_fallback(no_automatic_fallback, page):
    assert page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')")


@pytest.mark.webgl
def test_webgl_wait_limits(page):
    assert expect._timeout == util.WAIT_TIMEOUT == 20_000


def test_default_wait_limits(page):
    assert expect._timeout is None
    assert util.WAIT_TIMEOUT == 5000
