from functools import partial

import pytest

from panel.tests import util


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    # Mark before xdist groups the tests.
    for item in items:
        if item.get_closest_marker('webgl'):
            item.add_marker(pytest.mark.xdist_group('webgl'))


@pytest.fixture
def browser(request, browser, browser_name, browser_type_launch_args, launch_browser, monkeypatch):
    if not request.node.get_closest_marker('webgl'):
        yield browser
        return

    from playwright.sync_api import expect

    monkeypatch.setattr(util, 'WAIT_TIMEOUT', 20_000)
    request.addfinalizer(partial(expect.set_options, timeout=expect._timeout))
    expect.set_options(timeout=util.WAIT_TIMEOUT)

    if browser_name != 'chromium' or not browser_type_launch_args.get('headless', True):
        yield browser
        return

    args = [
        *browser_type_launch_args.get('args', []),
        '--use-gl=angle', '--use-angle=swiftshader',
    ]
    with launch_browser(args=args) as instance:
        with instance.new_page() as page:
            assert page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')"), (
                f'Chromium {instance.version} could not create a WebGL2 context with SwiftShader'
            )
        yield instance
