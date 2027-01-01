import gzip
import os
import shutil
import sys

from functools import partial
from pathlib import Path
from urllib.parse import urlparse

import pytest

from panel.config import config
from panel.io.resources import BUNDLE_DIR
from panel.tests import util
from panel.tests.ui.build_esm import NPM_CACHE, ROOT as ESM_ROOT


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    # Mark before xdist groups the tests.
    for item in items:
        if item.get_closest_marker('webgl'):
            item.add_marker(pytest.mark.xdist_group('webgl'))


@pytest.fixture(autouse=True, scope='session')
def expect_timeout():
    try:
        from playwright.sync_api import expect
    except ImportError:
        return
    expect.set_options(timeout=util.WAIT_TIMEOUT)


@pytest.fixture(autouse=True, scope='session')
def resource_timeout():
    if util.CI:
        config.resource_timeout = util.WAIT_TIMEOUT


@pytest.fixture
def page(page):
    # Preload tests remove context routes to restore the HTTP cache.
    context = page.context
    context.route('https://fonts.googleapis.com/**', lambda route: route.fulfill(content_type='text/css', body=''))
    # Icon tests need a glyph that scales with the font size, not the webfont's artwork.
    context.route('https://cdn.jsdelivr.net/npm/@tabler/icons-webfont@*/tabler-icons.min.css', lambda route: route.fulfill(
        content_type='text/css', body='.ti::before { content: "■"; display: inline-block; width: 1em; line-height: 1; }'
    ))
    font_awesome = 'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/4.5.0'
    context.route(f'{font_awesome}/css/font-awesome.css', lambda route: route.fulfill(
        path=BUNDLE_DIR / 'font-awesome/css/all.min.css'
    ))
    context.route(f'{font_awesome}/webfonts/*', lambda route: route.fulfill(
        path=BUNDLE_DIR / 'font-awesome/webfonts' / Path(urlparse(route.request.url).path).name,
        headers={'Access-Control-Allow-Origin': '*'},
    ))
    material = 'material-components-web@7.0.0/dist/material-components-web.min.css'
    context.route(f'https://cdn.jsdelivr.net/npm/{material}', lambda route: route.fulfill(path=BUNDLE_DIR / material))
    return page


@pytest.fixture(scope='session')
def esm_files():
    files = {f'panel-tests/{p.relative_to(ESM_ROOT).as_posix()}': p for p in ESM_ROOT.glob('*/*/chunk-*.js')}
    for version in ('18.3.1', '19'):
        folder = ESM_ROOT / version / 'production'
        files[f'react@{version}'] = folder / 'react.js'
        files[f'react-dom@{version}?deps=react@{version}&external=react'] = folder / 'dom.js'
        files[f'react-dom@{version}&deps=react@{version}&external=react/client'] = folder / 'client.js'
    prod = ESM_ROOT / '18.3.1' / 'production'
    dev = ESM_ROOT / '18.3.1' / 'development'
    files.update({
        'react@18.3.1?dev': dev / 'react.js',
        'react-dom@18.3.1&deps=react@18.3.1&dev&external=react/client': dev / 'client.js',
        '@anywidget/react@0.2.2?deps=react@19,react-dom@19&external=react,react-dom': ESM_ROOT / '19' / 'production' / 'anywidget.js',
        '@emotion/cache?deps=react@18.3.1,react-dom@18.3.1': prod / 'cache.js',
        '@emotion/react?deps=react@18.3.1,react-dom@18.3.1&external=react,react-is': prod / 'emotion.js',
        '@mui/material@5.16.7?deps=react@18.3.1,react-dom@18.3.1&external=react,react-dom,react-is,@emotion/react&path=/Button': prod / 'button.js',
    })
    return files


@pytest.fixture
def esm_modules(page, esm_files, monkeypatch):
    for path in esm_files.values():
        if not path.is_file():
            raise FileNotFoundError(f'Missing {path}. Run python -m panel.tests.ui.build_esm.')

    # The build step also fills npm's cache for the compilation tests.
    monkeypatch.setenv('npm_config_cache', str(NPM_CACHE))
    monkeypatch.setenv('npm_config_offline', 'true')

    def serve_module(route):
        url = route.request.url
        path = esm_files.get(url.removeprefix('https://esm.sh/'))
        if path is None:
            route.fulfill(status=404, content_type='text/plain', body=f'No local test module for {url}')
            return
        route.fulfill(path=path, content_type='text/javascript', headers={'Access-Control-Allow-Origin': '*'})

    page.route('https://esm.sh/**', serve_module)


@pytest.fixture(scope='session')
def sample_server(tmp_path_factory):
    from PIL import Image

    samples = tmp_path_factory.mktemp('samples')
    Image.new('RGB', (800, 600)).save(samples / 'sample.png')
    (samples / 'sample.svg').write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="507.25" height="427.865"></svg>'
    )
    shutil.copy(Path(__file__).parents[1] / 'test_data' / 'sample.pdf', samples)
    (samples / 'turbines.csv.gz').write_bytes(gzip.compress(
        b't_state,p_year,t_manu,p_cap,t_cap\nTX,2010,A,4,2\nTX,2011,B,8,4\nIA,2011,A,6,3\n'
    ))
    server, url = util.http_serve_directory(samples)
    try:
        yield url
    finally:
        server.shutdown()


@pytest.fixture
def browser(request, browser, browser_name, browser_type_launch_args, launch_browser, connect_options, monkeypatch):
    if not request.node.get_closest_marker('webgl'):
        yield browser
        return

    from playwright.sync_api import expect

    monkeypatch.setattr(util, 'WAIT_TIMEOUT', max(20_000, util.WAIT_TIMEOUT))
    monkeypatch.setattr(util, 'LOAD_TIMEOUT', max(30_000, util.LOAD_TIMEOUT))
    request.addfinalizer(partial(expect.set_options, timeout=expect._timeout))
    expect.set_options(timeout=util.WAIT_TIMEOUT)

    if browser_name != 'chromium' or not browser_type_launch_args.get('headless', True):
        yield browser
        return

    args = [
        *browser_type_launch_args.get('args', []),
        '--use-gl=angle', '--use-angle=swiftshader',
    ]
    options = {}
    if sys.platform == 'linux' and not connect_options:
        # DISPLAY makes SwiftShader require X11 even in headless Chromium.
        env = dict(browser_type_launch_args.get('env', os.environ))
        env.pop('DISPLAY', None)
        options['env'] = env
    with launch_browser(args=args, **options) as instance:
        with instance.new_page() as page:
            assert page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')"), (
                f'Chromium {instance.version} could not create a WebGL2 context with SwiftShader'
            )
        yield instance
