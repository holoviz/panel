import base64
import gzip
import json
import os
import subprocess
import sys
import time

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastmcp", minversion="4.0.0b1")

from bokeh.plotting import figure
from fastmcp import Client, FastMCP
from fastmcp.apps import UI_EXTENSION_ID, AppConfig
from mcp.client import advertise

import panel as pn

from panel.io.mcp_static import (
    _UNRELEASED, DOCUMENT_TOOL, SHELL_URI, DiskDocumentStore,
    MemoryDocumentStore, _dark_variant, _dist_key, mcp_app, register_mcp,
    render_shell,
)
from panel.io.resources import CDN_DIST


def ui_client(mcp):
    return Client(mcp, extensions=[
        advertise(UI_EXTENSION_ID, {'mimeTypes': ['text/html;profile=mcp-app']})
    ])


def decode(document):
    if document['encoding'] == 'json':
        return document['data']
    assert document['encoding'] == 'gzip+base64'
    return json.loads(gzip.decompress(base64.b64decode(document['data'])))


def walk_objects(obj):
    if isinstance(obj, dict):
        if obj.get('type') == 'object' and 'name' in obj:
            yield obj
        for value in obj.values():
            yield from walk_objects(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from walk_objects(value)


def make_figure(n=10):
    p = figure(sizing_mode='stretch_width', height=300, title='Scatter')
    p.scatter(list(range(n)), list(range(n)))
    return p


@pytest.fixture
def store():
    return MemoryDocumentStore()


async def test_mcp_app_registers_tool_resource_and_document_tool(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def first(n: int = 10):
        return make_figure(n)

    @mcp_app(mcp, store=store)
    def second():
        return pn.pane.Markdown('# Hi')

    async with ui_client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        resources = await client.list_resources()

    assert set(tools) == {'first', 'second', DOCUMENT_TOOL}
    assert tools['first'].meta['ui'] == {'resourceUri': SHELL_URI}
    assert tools['second'].meta['ui'] == {'resourceUri': SHELL_URI}
    assert tools[DOCUMENT_TOOL].meta['ui'] == {'visibility': ['app']}
    assert [str(r.uri) for r in resources] == [SHELL_URI]
    assert resources[0].mime_type == 'text/html;profile=mcp-app'
    # Inline shells only load the Material UI bundle from its CDN.
    assert resources[0].meta['ui']['csp'] == {
        'resourceDomains': ['https://cdn.holoviz.org'],
        'connectDomains': ['https://cdn.holoviz.org'],
    }


async def test_mcp_app_cdn_declares_csp(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, resources='cdn')
    def plot():
        return make_figure()

    async with ui_client(mcp) as client:
        (resource,) = await client.list_resources()
        (content,) = await client.read_resource(SHELL_URI)

    domains = resource.meta['ui']['csp']['resourceDomains']
    assert 'https://cdn.bokeh.org' in domains
    assert 'https://cdn.holoviz.org' in domains
    assert content.meta['ui']['csp']['resourceDomains'] == domains
    assert 'https://cdn.bokeh.org/bokeh/release/bokeh-' in content.text
    if _UNRELEASED:
        # Local builds are not on the CDN, so Panel's own JS stays inline.
        assert f'{CDN_DIST}panel.min.js' not in content.text
    else:
        assert f'{CDN_DIST}panel.min.js' in content.text


def test_mcp_app_resources_mode_must_match(store):
    mcp = FastMCP('test')
    mcp_app(mcp, store=store)(make_figure)
    with pytest.raises(ValueError, match='same resources mode'):
        mcp_app(mcp, store=store, resources='cdn')(make_figure)


@pytest.mark.parametrize('extension', ['foo', 'ipywidgets'])
def test_mcp_app_unsupported_extension(store, extension):
    with pytest.raises(ValueError, match='not a Panel extension'):
        mcp_app(FastMCP('test'), store=store, extensions=[extension])(make_figure)


def test_mcp_result_ignores_unrelated_ipywidgets(monkeypatch):
    monkeypatch.setattr(pn.extension, '_loaded_extensions', ['ipywidgets'])
    result = pn.io.mcp_result(make_figure())
    assert decode(result.meta['panel']['document'])['roots']


def test_mcp_result_rejects_embedded_ipywidget():
    pytest.importorskip('ipywidgets_bokeh')
    # Loading panel.io.ipywidget registers Font Awesome globally for later renders.
    script = """
import ipywidgets
import pytest
import panel as pn

with pytest.raises(ValueError, match='ipywidgets'):
    pn.io.mcp_result(pn.Column(ipywidgets.IntSlider()))
"""
    subprocess.run([sys.executable, '-c', script], check=True, timeout=60)


def test_render_shell_inline():
    html = render_shell('inline')
    assert '<script src=' not in html
    assert 'window.__panelMCP__ = bridge' in html
    assert 'window.__panelMCPStatic__' in html
    assert 'pn-mcp-root' in html


async def test_mcp_app_preserves_signature(store):
    mcp = FastMCP('test')

    def explore(region: str, limit: int = 5) -> pn.Column:
        """Explore sales in a region."""
        return pn.Column(region, limit)

    decorated = mcp_app(mcp, store=store)(explore)
    assert decorated is explore

    async with ui_client(mcp) as client:
        tool = next(t for t in await client.list_tools() if t.name == 'explore')

    assert tool.description == 'Explore sales in a region.'
    assert tool.input_schema['properties'] == {
        'region': {'type': 'string'},
        'limit': {'type': 'integer', 'default': 5},
    }
    assert tool.input_schema['required'] == ['region']
    assert tool.output_schema is None


async def test_mcp_app_custom_name_and_description(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, name='custom', description='A custom tool.', title='Custom')
    def plot():
        return make_figure()

    async with ui_client(mcp) as client:
        tool = next(t for t in await client.list_tools() if t.name == 'custom')
    assert tool.description == 'A custom tool.'
    assert tool.title == 'Custom'


async def test_mcp_app_inlines_small_document(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def plot():
        return make_figure()

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})

    assert result.structured_content is None
    (content,) = result.content
    assert len(content.text) < 300
    assert "titled 'Scatter'" in content.text
    meta = result.meta['panel']
    assert meta['tool'] == DOCUMENT_TOOL
    assert 'handle' not in meta
    assert meta['document']['encoding'] == 'gzip+base64'
    payload = decode(meta['document'])
    assert payload['theme'] == 'auto'
    assert payload['roots']
    names = {obj['name'] for obj in walk_objects(payload['doc'])}
    assert 'Figure' in names


async def test_mcp_app_uncompressed_document(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, compress=False)
    def plot():
        return make_figure()

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})

    document = result.meta['panel']['document']
    assert document['encoding'] == 'json'
    assert 'doc' in document['data']


async def test_mcp_app_large_document_uses_handle(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, threshold=1000)
    def plot():
        return make_figure(5000)

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})
        meta = result.meta['panel']
        assert 'document' not in meta
        assert meta['size'] > 1000
        fetched = await client.call_tool_mcp(DOCUMENT_TOOL, {'handle': meta['handle']})

    assert not fetched.is_error
    payload = decode(fetched.meta['panel']['document'])
    assert 'Figure' in {obj['name'] for obj in walk_objects(payload['doc'])}


async def test_mcp_app_document_tool_expired_handle(store):
    mcp = FastMCP('test')
    mcp_app(mcp, store=store)(make_figure)

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp(DOCUMENT_TOOL, {'handle': 'x' * 32})

    assert result.is_error
    assert result.meta['panel']['expired'] is True
    assert 're-run the tool' in result.content[0].text


def test_mcp_result_without_server():
    result = pn.io.mcp_result(make_figure(), summary='Sales', link='https://example.org/')
    assert result.content[0].text == 'Sales'
    payload = decode(result.meta['panel']['document'])
    assert payload['link'] == {'label': 'app', 'url': 'https://example.org/'}
    with pytest.raises(ValueError, match='absolute HTTP'):
        pn.io.mcp_result(make_figure(), link='javascript:void(0)')


def test_mcp_result_releases_roots():
    before = set(pn.state._views)
    plot = make_figure()
    for _ in range(2):
        pn.io.mcp_result(plot)
        assert plot.document is None
        assert set(pn.state._views) == before


def snapshot_globals():
    from panel.config import panel_extension
    from panel.io.resources import get_resource_mode
    from panel.models.tabulator import DataTabulator
    from panel.reactive import ReactiveMetaBase

    return {
        'config': (pn.config.theme, pn.config.inline, pn.config.lazy_resources),
        'resources': get_resource_mode(),
        'theme': pn.widgets.Tabulator.theme,
        'raw_css': tuple(DataTabulator.__css_raw__),
        'css': tuple(DataTabulator.__css__),
        'js': tuple(DataTabulator.__javascript__),
        'extensions': tuple(panel_extension._loaded_extensions),
        'session_extensions': tuple(pn.state._extensions or ()),
        'reactive': set(ReactiveMetaBase._loaded_extensions),
        'document': pn.state.curdoc,
    }


@pytest.mark.parametrize('fail', [False, True])
def test_mcp_snapshot_preserves_globals(monkeypatch, fail):
    def raise_error(*args, **kwargs):
        raise RuntimeError('serialization failed')

    before = snapshot_globals()
    table = pn.widgets.Tabulator(pd.DataFrame({'a': [1]}), theme='site')
    if fail:
        monkeypatch.setattr('panel.io.mcp_static.standalone_docs_json_and_render_items', raise_error)
        with pytest.raises(RuntimeError, match='serialization failed'):
            pn.io.mcp_result(table, theme='dark')
    else:
        pn.io.mcp_result(table, theme='dark')
    assert snapshot_globals() == before


def test_mcp_concurrent_snapshots_preserve_globals():
    before = snapshot_globals()
    barrier = Barrier(3, timeout=15)

    class Capture(pn.Column):
        def get_root(self, *args, **kwargs):
            root = super().get_root(*args, **kwargs)
            barrier.wait()
            barrier.wait()
            assert pn.config.theme == self.name
            return root

    def snapshot(theme, table_theme):
        table = pn.widgets.Tabulator(pd.DataFrame({'a': [1]}), theme=table_theme)
        pn.io.mcp_result(Capture(table, name=theme), theme=theme)

    with ThreadPoolExecutor(max_workers=2) as pool:
        light = pool.submit(snapshot, 'default', 'site')
        dark = pool.submit(snapshot, 'dark', 'midnight')
        barrier.wait()
        during = snapshot_globals()
        barrier.wait()
        light.result()
        dark.result()
    assert during == before
    assert snapshot_globals() == before


@pytest.mark.parametrize('authenticated', [False, True])
async def test_mcp_app_http_isolation(authenticated):
    import httpx2

    from fastmcp.client.transports import StreamableHttpTransport
    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

    auth = StaticTokenVerifier(tokens={
        key: {'client_id': 'same-client', 'scopes': []} for key in ('alice', 'bob')
    })
    mcp = FastMCP('test', auth=auth if authenticated else None)
    snapshot = register_mcp(mcp)

    @mcp.tool(app=AppConfig(resource_uri=SHELL_URI))
    def plot():
        return snapshot(make_figure(), threshold=0)

    app = mcp.http_app(json_response=True)

    def connect(token):
        return ui_client(StreamableHttpTransport(
            'http://localhost/mcp', headers={'Authorization': f'Bearer {token}'},
            httpx_client_factory=lambda **kw: httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), **kw),
        ))

    async with app.router.lifespan_context(app), connect('alice') as alice, connect('bob') as bob:
        result = await alice.call_tool_mcp('plot', {})
        if not authenticated:
            assert result.is_error
            assert 'authentication' in result.content[0].text
            return
        args = {'handle': result.meta['panel']['handle']}
        assert (await bob.call_tool_mcp(DOCUMENT_TOOL, args)).is_error
        assert 'document' in (await alice.call_tool_mcp(DOCUMENT_TOOL, args)).meta['panel']


async def test_mcp_app_async_tool(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    async def plot(n: int = 3):
        return make_figure(n)

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('plot', {'n': 3})

    assert 'document' in result.meta['panel']


async def test_mcp_app_without_ui_support_returns_summary(store, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail('A text-only client should not serialize the document.')

    monkeypatch.setattr('panel.io.mcp_static._serialize', fail)
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def plot():
        return make_figure()

    async with Client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})

    assert 'panel' not in (result.meta or {})
    (content,) = result.content
    assert content.text.startswith('Panel snapshot:')


async def test_mcp_app_without_ui_support_fallback(store):
    mcp = FastMCP('test')
    calls = []

    def fallback(obj, viewable):
        calls.append((obj, viewable))
        return 'A static rendering.'

    @mcp_app(mcp, store=store, fallback=fallback)
    def plot():
        return make_figure()

    async with Client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})

    assert [c.text for c in result.content][1] == 'A static rendering.'
    assert len(calls) == 1


async def test_mcp_app_summary_override(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, summary='A plot of things.')
    def fixed():
        return make_figure()

    @mcp_app(mcp, store=store, summary=lambda obj, viewable: f'{type(obj).__name__} via {type(viewable).__name__}')
    def computed():
        return make_figure()

    async with ui_client(mcp) as client:
        fixed_result = await client.call_tool_mcp('fixed', {})
        computed_result = await client.call_tool_mcp('computed', {})

    assert fixed_result.content[0].text == 'A plot of things.'
    assert computed_result.content[0].text == 'figure via Bokeh'


async def test_mcp_app_summary_describes_data(store):
    mcp = FastMCP('test')
    df = pd.DataFrame(np.random.rand(12, 3), columns=['x', 'y', 'z'])

    @mcp_app(mcp, store=store)
    def table():
        return pn.Column(pn.widgets.Tabulator(df))

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('table', {})

    text = result.content[0].text
    assert 'Column containing Tabulator' in text
    assert '12 rows x 3 columns (x, y, z)' in text


async def test_mcp_app_tabulator_remote_pagination_becomes_local(store):
    mcp = FastMCP('test')
    table = pn.widgets.Tabulator(pd.DataFrame({'a': np.arange(20_000)}))
    assert table.pagination == 'remote'

    @mcp_app(mcp, store=store)
    def big():
        return table

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('big', {})

    payload = decode(result.meta['panel']['document'])
    (model,) = [o for o in walk_objects(payload['doc']) if o['name'].endswith('DataTabulator')]
    assert model['attributes']['pagination'] == 'local'
    assert table.pagination == 'remote'


async def test_mcp_app_inlines_stylesheets_missing_from_shell(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def table():
        return pn.widgets.Tabulator(pd.DataFrame({'a': [1, 2]}), theme='site')

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('table', {})

    payload = decode(result.meta['panel']['document'])
    objects = list(walk_objects(payload['doc']))
    imported = [_dist_key(o['attributes']['url']) for o in objects if o['name'] == 'ImportedStyleSheet']
    assert not any('tabulator_site' in key for key in imported if key)
    assert any(
        o['name'] == 'InlineStyleSheet' and '.tabulator' in o['attributes'].get('css', '')
        for o in objects
    )


async def test_mcp_app_ships_extensions_missing_from_shell(store, monkeypatch):
    monkeypatch.setattr(pn.extension, '_loaded_extensions', [])
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, extensions=())
    def table():
        return pn.widgets.Tabulator(pd.DataFrame({'a': [1, 2]}))

    async with ui_client(mcp) as client:
        with pytest.warns(UserWarning, match="'tabulator'"):
            result = await client.call_tool_mcp('table', {})

    payload = decode(result.meta['panel']['document'])
    assert any('Tabulator' in value for kind, value in payload['resources']['js'] if kind == 'raw')


async def test_mcp_app_fixed_theme(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store, theme='dark')
    def plot():
        return make_figure()

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('plot', {})

    payload = decode(result.meta['panel']['document'])
    assert payload['theme'] == 'dark'
    (fig,) = [o for o in walk_objects(payload['doc']) if o['name'] == 'Figure']
    assert fig['attributes']['background_fill_color'] == '#2b3035'


async def test_mcp_app_stretch_height_default(store):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def stretch():
        return pn.Column(make_figure(), sizing_mode='stretch_both')

    @mcp_app(mcp, store=store, height=320)
    def fixed():
        return make_figure()

    async with ui_client(mcp) as client:
        stretch_result = await client.call_tool_mcp('stretch', {})
        fixed_result = await client.call_tool_mcp('fixed', {})

    assert decode(stretch_result.meta['panel']['document'])['height'] == 500
    assert decode(fixed_result.meta['panel']['document'])['height'] == 320


def test_mcp_app_rejects_templates(store):
    with pytest.raises(TypeError, match='Templates cannot be rendered'):
        pn.io.mcp_result(pn.template.BootstrapTemplate())


def test_dark_variant():
    assert _dark_variant('bundled/theme/default.css') == 'bundled/theme/dark.css'
    assert _dark_variant('bundled/theme/bootstrap_default.css') == 'bundled/theme/bootstrap_dark.css'
    assert _dark_variant('bundled/datatabulator/x/dist/css/tabulator_simple.min.css') == 'bundled/datatabulator/x/dist/css/tabulator_midnight.min.css'
    assert _dark_variant('css/loading.css') is None


def test_dist_key():
    assert _dist_key(f'{CDN_DIST}css/loading.css?v=1') == 'css/loading.css'
    assert _dist_key('static/extensions/panel/css/loading.css') == 'css/loading.css'
    assert _dist_key('https://cdn.holoviz.org/panel/1.0.0/dist/bundled/theme/dark.css') == 'bundled/theme/dark.css'
    assert _dist_key('https://example.com/style.css') is None


# ---------------------------------------------------------------------------
# Stores
# ---------------------------------------------------------------------------

def test_default_memory_store_is_shared_per_server():
    mcp = FastMCP('test')
    first = register_mcp(mcp)
    second = register_mcp(mcp, store='memory')
    other = register_mcp(FastMCP('other'))
    assert first.keywords['store'] is second.keywords['store']
    assert first.keywords['store'] is not other.keywords['store']


def test_memory_store_byte_budget():
    store = MemoryDocumentStore(max_bytes=4)
    first = store.put('123')
    second = store.put('é')
    assert store.get(first) is None
    assert store.get(second) == 'é'
    with pytest.raises(ValueError, match='6 bytes.*max_bytes=4'):
        store.put('ééé')
    assert store.get(second) == 'é'
    assert store.get(store.put('éé')) == 'éé'
    assert store.get(second) is None


def test_memory_store_roundtrip():
    store = MemoryDocumentStore()
    handle = store.put('{"a": 1}')
    assert store.get(handle) == '{"a": 1}'
    assert store.get('unknown-handle-xxxxxxxx') is None


def test_memory_store_expiry():
    store = MemoryDocumentStore(expiry=0.05)
    handle = store.put('data')
    time.sleep(0.1)
    assert store.get(handle) is None


def test_memory_store_max_items():
    store = MemoryDocumentStore(max_items=2)
    first = store.put('1')
    store.put('2')
    store.put('3')
    assert store.get(first) is None


def test_disk_store_persists_across_instances(tmp_path):
    handle = DiskDocumentStore(tmp_path).put('{"doc": 1}')
    assert DiskDocumentStore(tmp_path).get(handle) == '{"doc": 1}'


def test_disk_store_budget_and_permissions(tmp_path):
    store = DiskDocumentStore(tmp_path / 'cache', max_bytes=4)
    first = store.put('123')
    second = store.put('é')
    assert first != second
    assert store.get(first) is None
    assert store.get(second) == 'é'
    with pytest.raises(ValueError, match='6 bytes.*max_bytes=4'):
        store.put('ééé')
    if os.name == 'posix':
        assert store.directory.stat().st_mode & 0o777 == 0o700
        assert (store.directory / f'{second}.json').stat().st_mode & 0o777 == 0o600
        store.directory.chmod(0o755)
        with pytest.raises(PermissionError):
            store.put('a')


def test_disk_store_expiry(tmp_path):
    store = DiskDocumentStore(tmp_path, expiry=60)
    handle = store.put('data')
    path = tmp_path / f'{handle}.json'
    old = time.time() - 120
    os.utime(path, (old, old))
    assert store.get(handle) is None
    assert not path.exists()


def test_disk_store_cleans_up_expired(tmp_path):
    store = DiskDocumentStore(tmp_path, expiry=60)
    stale = tmp_path / ('s' * 32 + '.json')
    stale.write_text('old')
    old = time.time() - 120
    os.utime(stale, (old, old))
    store.put('new')
    assert not stale.exists()


def test_disk_store_rejects_invalid_handles(tmp_path):
    (tmp_path.parent / 'secret.json').write_text('secret')
    store = DiskDocumentStore(tmp_path)
    assert store.get('../secret') is None


async def test_mcp_app_disk_store_survives_restart(tmp_path):
    def build():
        mcp = FastMCP('test')
        mcp_app(mcp, store=DiskDocumentStore(tmp_path), threshold=0)(make_figure)
        return mcp

    async with ui_client(build()) as client:
        handle = (await client.call_tool_mcp('make_figure', {})).meta['panel']['handle']

    async with ui_client(build()) as client:
        fetched = await client.call_tool_mcp(DOCUMENT_TOOL, {'handle': handle})

    assert not fetched.is_error
    assert decode(fetched.meta['panel']['document'])['roots']


async def test_mcp_app_material_ui_bundle_from_cdn(store, panel_ui):
    mcp = FastMCP('test')

    @mcp_app(mcp, store=store)
    def controls():
        return panel_ui.Column(panel_ui.IntSlider(label='x'), panel_ui.Button(label='Go'))

    async with ui_client(mcp) as client:
        result = await client.call_tool_mcp('controls', {})

    payload = decode(result.meta['panel']['document'])
    components = [o for o in walk_objects(payload['doc']) if o['name'] == 'panel.models.esm.ReactComponent']
    assert components
    for component in components:
        attrs = component['attributes']
        assert attrs['bundle'] == 'url'
        assert attrs['esm'].startswith('https://cdn.holoviz.org/panel-material-ui/')
    assert len(result.meta['panel']['document']['data']) < 50_000
