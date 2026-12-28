import pytest

from panel.tests import util


def pytest_configure(config):
    config.addinivalue_line('markers', 'webgl: requires a working WebGL renderer')


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    # loadgroup must see the mark before xdist schedules the tests.
    for item in items:
        if item.get_closest_marker('webgl'):
            item.add_marker(pytest.mark.xdist_group('webgl'))


@pytest.fixture
def browser(request, browser, browser_name, browser_type_launch_args, launch_browser, monkeypatch):
    if not request.node.get_closest_marker('webgl'):
        yield browser
        return

    monkeypatch.setattr(util, 'WAIT_TIMEOUT', 20_000)
    if browser_name != 'chromium' or not browser_type_launch_args.get('headless', True):
        yield browser
        return

    # Only WebGL needs SwiftShader, not the browser compositor.
    args = [
        *browser_type_launch_args.get('args', []),
        '--use-gl=angle', '--use-angle=swiftshader-webgl', '--enable-unsafe-swiftshader',
    ]
    with launch_browser(args=args) as instance:
        yield instance
