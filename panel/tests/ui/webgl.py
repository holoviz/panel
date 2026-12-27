import pytest


@pytest.fixture(scope='module')
def browser(launch_browser, browser_name, browser_type_launch_args):
    # Headless Chromium on Linux doesn't reliably fall back to software WebGL.
    args = list(browser_type_launch_args.get('args', []))
    if browser_name == 'chromium':
        args.extend(['--use-gl=angle', '--use-angle=swiftshader'])
    instance = launch_browser(args=args)
    yield instance
    instance.close()
