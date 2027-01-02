"""
Renders Panel objects returned by FastMCP tools as static MCP App Views.

A tool decorated with :func:`mcp_app` returns a Panel object (or anything
``pn.panel`` can render). The object is serialized into a Bokeh document that
travels to the host in the tool result's ``_meta`` and is rendered client side
by a shared shell resource, so no Panel server has to be reachable from the
host. Interactivity is limited to what runs in the browser: ``jslink``,
``jscallback``, ``CustomJS`` and the built-in client-side behaviour of the
components.
"""
from __future__ import annotations

import base64
import functools
import gzip
import hashlib
import importlib
import inspect
import json
import os
import re
import secrets
import threading
import time
import typing as t
import weakref

from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

import bokeh

from bokeh.document import Document
from bokeh.embed.util import standalone_docs_json_and_render_items
from bokeh.model import Model
from bokeh.resources import Resources as BkResources

from .. import __version__
from ..config import config, panel_extension
from ..util.warnings import warn
from .resources import (
    CDN_DIST, DIST_DIR, JS_VERSION, LOCAL_DIST, Resources, _env,
    _extension_modules, _resource_key, extension_cdn_map,
)
from .state import set_curdoc, state

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from bokeh.document.json import DocJson
    from bokeh.resources import Component

    from ..viewable import Viewable

__all__ = (
    'DiskDocumentStore',
    'DocumentStore',
    'MemoryDocumentStore',
    'default_summary',
    'mcp_app',
    'mcp_result',
    'register_mcp',
    'render_shell',
)

SHELL_URI = 'ui://panel/app.html'
DOCUMENT_TOOL = 'panel_document'
META_KEY = 'panel'
PAYLOAD_VERSION = 1

# Leave room for host metadata under Claude Desktop's 1 MB limit.
DEFAULT_THRESHOLD = 900_000
DEFAULT_EXTENSIONS = ('tabulator',)

THEME_CSS_DIR = Path(__file__).parent.parent / 'theme' / 'css'
_TEMPLATES = Path(__file__).parent.parent / '_templates'

MCP_BRIDGE_JS = (_TEMPLATES / 'mcp_bridge.js').read_text(encoding='utf-8')
_RENDERER_JS = (_TEMPLATES / 'mcp_static.js').read_text(encoding='utf-8')

_SHELL_TEMPLATE = _env.get_template('mcp_static.html')

_UNSUPPORTED_EXTENSIONS = {'ipywidgets'}

# Local builds carry a version like 1.10.1a1.post14+g9ceae7942, whose JS is
# not on the CDN (or is an older build of the same pre-release there).
_UNRELEASED = '+' in __version__

_HANDLE_RE = re.compile(r'[A-Za-z0-9_-]{32}')

ResourceMode = t.Literal['inline', 'cdn']
ThemeMode = t.Literal['auto', 'default', 'dark']


def _encode_for_store(data: str, max_bytes: int) -> bytes:
    encoded = data.encode()
    if len(encoded) > max_bytes:
        raise ValueError(
            f'Snapshot requires {len(encoded)} bytes but the document store has max_bytes={max_bytes}. '
            'Reduce the snapshot size or increase max_bytes on the store.'
        )
    return encoded


class DocumentStore:
    """Storage for snapshots too large to include in a tool result."""

    def put(self, data: str) -> str:
        """Return an unpredictable handle for the serialized document."""
        raise NotImplementedError

    def get(self, handle: str) -> str | None:
        """Return None for unknown and expired handles."""
        raise NotImplementedError


class MemoryDocumentStore(DocumentStore):
    """Keep the most recent snapshots until expiry (seconds) or server shutdown."""

    def __init__(self, expiry: float = 3600, max_items: int = 256, max_bytes: int = 64 * 1024**2):
        if expiry <= 0 or max_items < 1 or max_bytes < 1:
            raise ValueError('expiry, max_items and max_bytes must be positive.')
        self.expiry = expiry
        self.max_items = max_items
        self.max_bytes = max_bytes
        self._size = 0
        self._items: dict[str, tuple[float, bytes]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        while self._items:
            first = next(iter(self._items))
            if self._items[first][0] > now and len(self._items) <= self.max_items and self._size <= self.max_bytes:
                break
            self._size -= len(self._items.pop(first)[1])

    def put(self, data: str) -> str:
        encoded = _encode_for_store(data, self.max_bytes)
        handle = secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            self._items[handle] = (now + self.expiry, encoded)
            self._size += len(encoded)
            self._prune(now)
        return handle

    def get(self, handle: str) -> str | None:
        with self._lock:
            self._prune(time.monotonic())
            item = self._items.get(handle)
        return item[1].decode() if item else None


class DiskDocumentStore(DocumentStore):
    """Keep snapshots across restarts in a private directory, for up to an hour by default.

    The byte budget applies to all documents in this store. Writes evict
    expired documents first, then the oldest remaining ones.
    """

    _lock = threading.Lock()

    def __init__(self, directory: str | os.PathLike | None = None, expiry: float = 3600,
                 max_bytes: int = 64 * 1024**2):
        if expiry <= 0 or max_bytes < 1:
            raise ValueError('expiry and max_bytes must be positive.')
        if directory is None:
            from platformdirs import user_cache_path
            directory = user_cache_path('panel') / 'mcp-documents'
        self.directory = Path(directory)
        self.expiry = expiry
        self.max_bytes = max_bytes

    def _check_directory(self) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or (os.name == 'posix' and self.directory.stat().st_mode & 0o077):
            raise PermissionError('Use a private directory (mode 0700) for Panel snapshots.')

    def put(self, data: str) -> str:
        encoded = _encode_for_store(data, self.max_bytes)
        self._check_directory()
        handle = secrets.token_urlsafe(24)
        path = self.directory / f'{handle}.json'
        with self._lock:
            # Never expose a partial document to another process.
            tmp = path.with_suffix('.tmp')
            try:
                with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as f:
                    f.write(encoded)
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
            remaining = self.max_bytes - len(encoded)
            cutoff = time.time() - self.expiry
            files = []
            for entry in self.directory.glob('*.json'):
                if entry == path or not _HANDLE_RE.fullmatch(entry.stem):
                    continue
                try:
                    stat = entry.lstat()
                except FileNotFoundError:
                    continue
                files.append((stat.st_mtime_ns, entry, stat.st_size))
            for modified, entry, size in sorted(files, reverse=True):
                remaining -= size
                if modified < cutoff * 1e9 or remaining < 0:
                    entry.unlink(missing_ok=True)
        return handle

    def get(self, handle: str) -> str | None:
        if not _HANDLE_RE.fullmatch(handle):
            return None
        self._check_directory()
        path = self.directory / f'{handle}.json'
        try:
            if path.is_symlink():
                return None
            if time.time() - path.stat().st_mtime >= self.expiry:
                path.unlink(missing_ok=True)
                return None
            return path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return None


def _owner() -> str | None:
    from fastmcp.server.dependencies import (
        get_access_token, get_context, get_http_request,
    )

    try:
        get_http_request()
    except RuntimeError:
        try:
            transport = getattr(get_context(), 'transport', None)
        except RuntimeError:
            transport = None
        if transport in (None, 'stdio'):
            return 'local'
    # App-only visibility is not an authorization boundary. Require the
    # same verified credential at fetch time, not a caller-supplied ID.
    token = get_access_token()
    return hashlib.sha256(token.token.encode()).hexdigest() if token and token.token else None


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

def _dist_key(url: str) -> str | None:
    """
    Path of a Panel dist resource relative to the dist directory, which is
    the key the shell's stylesheet map uses irrespective of version or CDN.
    """
    url = url.split('?')[0].removeprefix('./')
    for prefix in (CDN_DIST, LOCAL_DIST):
        if url.startswith(prefix):
            return url[len(prefix):]
    match = re.search(r'/panel/[^/]+/dist/(.+)$', url) or re.search(r'@holoviz/panel@[^/]+/dist/(.+)$', url)
    return match.group(1) if match else None


def _read_dist(key: str) -> str | None:
    path = (DIST_DIR / key).resolve()
    if not path.is_relative_to(DIST_DIR.resolve()):
        return None
    if not path.is_file() and key.startswith('bundled/theme/'):
        path = THEME_CSS_DIR / key.rsplit('/', 1)[-1]
    return path.read_text(encoding='utf-8') if path.is_file() else None


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme in ('http', 'https') and parts.netloc:
        return f'{parts.scheme}://{parts.netloc}'
    return None


def _extension_models(name: str) -> list[type[Model]]:
    module_name = panel_extension._imports.get(name)
    if module_name is None or name in _UNSUPPORTED_EXTENSIONS:
        raise ValueError(f'{name!r} is not a Panel extension supported by MCP Apps.')
    module = importlib.import_module(module_name)
    return [
        obj for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, Model) and obj.__module__ == module_name
    ]


class _Resources:
    """Collect only the extensions in this shell, not all imported models."""

    def __init__(self, mode: ResourceMode):
        self.inline = mode == 'inline' or _UNRELEASED
        self.js: list[tuple[str, str]] = []
        self.css: list[tuple[str, str]] = []
        self.stylesheets: dict[str, str] = {}
        self.domains: set[str] = set()
        self._seen: set[str] = set()
        self._cdn = Resources(mode='cdn')

    def add(self, url: str, kind: str = 'js') -> None:
        url = url.removeprefix('./')
        for prefix, cdn in extension_cdn_map():
            if url.startswith(prefix):
                url = cdn + url.removeprefix(prefix)
                break
        url, = self._cdn.adjust_paths([url])
        identifier = _resource_key(url)
        if identifier in self._seen:
            return
        self._seen.add(identifier)
        entries = self.css if kind == 'css' else self.js
        key = _dist_key(url)
        if key and self.inline and kind != 'module' and (source := _read_dist(key)) is not None:
            entries.append(('raw', source))
            if kind == 'css':
                self.stylesheets[key] = source
        else:
            entries.append(('module' if kind == 'module' else 'url', url))
            if origin := _origin(url):
                self.domains.add(origin)

    def add_models(self, models: Iterable[type[Model]]) -> None:
        for cls in models:
            for kind, attr in [('js', '__javascript__'), ('css', '__css__'), ('module', '__javascript_modules__')]:
                urls = getattr(cls, attr, None) or []
                for url in [urls] if isinstance(urls, str) else urls:
                    self.add(str(url), kind)


def _dark_variant(key: str) -> str | None:
    """
    Key of the dark counterpart of a theme stylesheet, mirrored by
    ``darkKey`` in mcp_static.js.
    """
    if key.startswith('bundled/theme/'):
        dark = re.sub(r'(^|/|_)default\.css$', r'\1dark.css', key)
    else:
        dark = re.sub(r'/tabulator(_simple)?\.min\.css$', '/tabulator_midnight.min.css', key)
    return None if dark == key else dark


def _with_dark_variants(stylesheets: dict[str, str]) -> dict[str, str]:
    for key in list(stylesheets):
        dark = _dark_variant(key)
        if dark and dark not in stylesheets and (text := _read_dist(dark)) is not None:
            stylesheets[dark] = text
    return stylesheets


def _panel_stylesheets() -> dict[str, str]:
    sheets = {}
    for path in sorted((DIST_DIR / 'css').glob('*.css')):
        sheets[f'css/{path.name}'] = path.read_text(encoding='utf-8')
    for path in sorted(THEME_CSS_DIR.glob('*.css')):
        sheets[f'bundled/theme/{path.name}'] = path.read_text(encoding='utf-8')
    return sheets


def _bokeh_dark_theme() -> dict[str, t.Any]:
    from ..theme.base import BOKEH_DARK
    return BOKEH_DARK['attrs']


class _Shell(t.NamedTuple):
    html: str
    extensions: tuple[str, ...]
    domains: set[str]
    stylesheets: frozenset[str]


def _build_shell(mode: ResourceMode, extensions: Iterable[str]) -> _Shell:
    if mode not in ('inline', 'cdn'):
        raise ValueError(f"resources must be 'inline' or 'cdn', got {mode!r}.")
    components: list[Component] = ['bokeh', 'bokeh-gl', 'bokeh-widgets', 'bokeh-tables']
    if 'mathjax' in extensions:
        components.append('bokeh-mathjax')
    resources = _Resources(mode)

    # Only the BokehJS bundles themselves: the public js_files/js_raw also
    # pull in the resources of every model class that happens to be imported.
    bk_files, bk_raw, _ = BkResources(mode=mode, components=components)._resolve('js')
    resources.js.extend(('raw', js) for js in bk_raw)
    for url in bk_files:
        resources.add(url)

    # ESM components (JSComponent, ReactComponent, AnyWidgetComponent and
    # libraries built on them) import their code through es-module-shims.
    from ..models.esm import ReactiveESM
    resources.add_models([ReactiveESM])

    for name in extensions:
        resources.add_models(_extension_models(name))

    resources.add(f'{CDN_DIST}panel.min.js')
    stylesheets = _panel_stylesheets() if resources.inline else {}
    stylesheets.update(_with_dark_variants(dict(resources.stylesheets)))
    if mode == 'cdn' and (origin := _origin(CDN_DIST)):
        resources.domains.add(origin)

    static_config = {
        'stylesheets': stylesheets,
        'bokehThemes': {'dark': _bokeh_dark_theme()},
    }
    html = _SHELL_TEMPLATE.render(
        version=JS_VERSION,
        bridge_js=_script_safe(MCP_BRIDGE_JS),
        renderer_js=_script_safe(_RENDERER_JS),
        static_config=static_config,
        js=[(kind, _script_safe(value) if kind == 'raw' else value) for kind, value in resources.js],
        css=[(kind, _script_safe(value) if kind == 'raw' else value) for kind, value in resources.css],
    )
    return _Shell(html, tuple(extensions), resources.domains, frozenset(stylesheets))


def _script_safe(text: str) -> str:
    return re.sub(r'</(?=script|style)', r'<\\/', text, flags=re.IGNORECASE)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def _walk_objects(obj: t.Any) -> Iterable[dict[str, t.Any]]:
    stack = [obj]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item.get('type') == 'object' and 'name' in item:
                yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _inline_stylesheets(doc_json: DocJson, known: Iterable[str], mode: ResourceMode) -> None:
    """
    Inlines stylesheets the shell does not carry, so that the document does
    not depend on origins the View's CSP does not allow.
    """
    known = set(known)
    for obj in _walk_objects(doc_json):
        if obj['name'] != 'ImportedStyleSheet':
            continue
        url = (obj.get('attributes') or {}).get('url')
        if not isinstance(url, str):
            continue
        key = _dist_key(url)
        if key is None:
            continue
        if mode == 'cdn' and not _UNRELEASED:
            obj['attributes']['url'] = CDN_DIST + key
        elif key not in known and (text := _read_dist(key)) is not None:
            obj['name'] = 'InlineStyleSheet'
            obj['attributes'] = {'css': text}


def _inline_bundles(viewable: Viewable, root: Model, doc: Document) -> None:
    from ..custom import ReactiveESM, _bundle_hash, _read_esm_source

    for component in viewable.select(ReactiveESM):
        if root.id not in component._models:
            continue
        model, _ = component._models[root.id]
        if model.bundle != 'url' or not isinstance(model.esm, str):
            continue
        if not (model.esm.removeprefix('./').startswith('static/extensions/') or model.esm.startswith(CDN_DIST)):
            continue
        # Only read the file declared by the Python class, never a path from tool data.
        if not (path := component._bundle_path):
            raise ValueError(f'No compiled bundle for {type(component).__name__}.')
        model.bundle = _bundle_hash(str(path))
        model.esm = component._bundle_esm(doc, model.bundle, _read_esm_source(Path(path)))
        if styles := component._bundle_css:
            model.css_bundle = _read_esm_source(styles[0])


def _missing_extensions(doc_json: DocJson, included: Iterable[str]) -> list[str]:
    included = set(included)
    # The ipywidgets extension registers its models outside panel.io.ipywidget.
    modules = {
        **_extension_modules(),
        'ipywidgets_bokeh.widget': 'ipywidgets',
        'panel.models.ipywidget': 'ipywidgets',
    }
    missing = []
    for obj in _walk_objects(doc_json):
        cls = Model.model_class_reverse_map.get(obj['name'])
        if cls is None:
            continue
        ext = modules.get(cls.__module__)
        if ext and ext not in included and ext not in missing:
            missing.append(ext)
    return missing


_STRETCH_HEIGHT = ('stretch_height', 'stretch_both', 'scale_height', 'scale_both')


def _serialize(
    viewable: Viewable, *, mode: ResourceMode, theme: ThemeMode, shell: _Shell, height: int | None,
) -> dict[str, t.Any]:
    from pyviz_comms import Comm

    from ..widgets.tables import Tabulator

    doc = Document()
    theme_name = 'default' if theme == 'auto' else theme
    with ExitStack() as stack:
        stack.enter_context(set_curdoc(doc))
        config._session_overrides(doc).update(theme=theme_name, inline=False, lazy_resources=False)
        # Remote pagination needs a server to page through the data.
        for table in viewable.select(Tabulator):
            if table.pagination == 'remote':
                stack.enter_context(table.param.update(pagination='local'))
        model = viewable.get_root(doc, Comm())
        # get_root may have introduced a design wrapper that owns the models.
        root_view = state._views[model.id][0]
        stack.callback(state._views.pop, model.id, None)
        stack.callback(root_view._cleanup, model)
        _inline_bundles(viewable, model, doc)
        doc.add_root(model)
        stack.callback(doc.remove_root, model)
        # The View is laid out by the host, so the outermost component sits
        # flush with the chat column; children keep their own margins.
        if hasattr(model, 'margin'):
            model.margin = 0
        design = viewable._design
        if design and design.theme.bokeh_theme:
            doc.theme = design.theme.bokeh_theme
        docs_json, _ = standalone_docs_json_and_render_items(doc.roots, suppress_callback_warning=True)
    (doc_json,) = docs_json.values()
    _inline_stylesheets(doc_json, shell.stylesheets, mode)

    payload: dict[str, t.Any] = {
        'doc': doc_json,
        'roots': [model.id],
        'theme': theme,
        'versions': {'panel': __version__, 'bokeh': bokeh.__version__},
    }
    sizing_mode = getattr(model, 'sizing_mode', None)
    if height is None and sizing_mode in _STRETCH_HEIGHT and getattr(model, 'height', None) is None:
        height = 500
    if height is not None:
        payload['height'] = height

    missing = _missing_extensions(doc_json, shell.extensions)
    if missing:
        extra = _Resources('inline')
        for name in missing:
            extra.add_models(_extension_models(name))
        payload['resources'] = {'js': extra.js, 'css': extra.css}
        warn(
            f'The returned object uses the {missing} Panel extension(s), which '
            'the shared MCP App shell does not include, so their resources are '
            'shipped with every result. Pass extensions=[...] to mcp_app or '
            'call pn.extension(...) before the server starts to include them '
            'in the shell instead.', UserWarning
        )
    return payload


def _encode(payload: dict[str, t.Any], compress: bool) -> dict[str, t.Any]:
    raw = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    if compress:
        packed = base64.b64encode(gzip.compress(raw, compresslevel=6, mtime=0)).decode('ascii')
        if len(packed) < len(raw):
            return {'encoding': 'gzip+base64', 'data': packed}
    return {'encoding': 'json', 'data': payload}


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------

def _describe_data(viewable: Viewable) -> list[str]:
    lines = []
    seen: set[int] = set()
    import pandas as pd
    for obj in viewable.select():
        df = None
        for attr in ('value', 'object'):
            value = getattr(obj, attr, None)
            if isinstance(value, pd.DataFrame):
                df = value
                break
        if df is None or id(df) in seen:
            continue
        seen.add(id(df))
        columns = [str(c) for c in df.columns]
        shown = ', '.join(columns[:20]) + (', ...' if len(columns) > 20 else '')
        lines.append(
            f'{type(obj).__name__} showing {len(df)} rows x {len(columns)} '
            f'columns ({shown}).'
        )
    return lines


def _describe(viewable: Viewable) -> str:
    from ..layout.base import ListLike
    from ..pane.base import PaneBase

    name = type(viewable).__name__
    if isinstance(viewable, PaneBase):
        name = f'{name} pane of a {type(viewable.object).__name__}'
        if hasattr(viewable.object, 'title') and getattr(viewable.object.title, 'text', None):
            name += f' titled {viewable.object.title.text!r}'
    elif isinstance(viewable, ListLike) and len(viewable):
        children = ', '.join(type(o).__name__ for o in list(viewable)[:10])
        name = f'{name} containing {children}'
    return name


def default_summary(obj: t.Any, viewable: Viewable) -> str:
    """
    Describe the snapshot and the shape of its data for the model.
    """
    return ' '.join([f'Panel snapshot: {_describe(viewable)}.', *_describe_data(viewable)])


# ---------------------------------------------------------------------------
# Server registration
# ---------------------------------------------------------------------------

def _extensions(extensions: Iterable[str]) -> tuple[str, ...]:
    supported = panel_extension._imports.keys() - _UNSUPPORTED_EXTENSIONS
    loaded = (name for name in panel_extension._loaded_extensions if name in supported)
    return tuple(dict.fromkeys([*extensions, *loaded]))


def _tool_result_class():
    from fastmcp import tools
    if hasattr(tools, 'ToolResult'):
        return tools.ToolResult
    # FastMCP 2 exports ToolResult only from the tool module.
    return importlib.import_module('fastmcp.tools.tool').ToolResult


class _ServerApps:
    def __init__(self, mcp, mode: ResourceMode, extensions: tuple[str, ...]):
        from fastmcp.resources import Resource

        ToolResult = _tool_result_class()

        self.mode = mode
        self.memory = MemoryDocumentStore()
        self.stores: list[DocumentStore] = []

        def panel_app() -> str:
            return self.shell.html

        def panel_document(handle: str):
            """Fetch a large Panel snapshot for this view."""
            owner = _owner()
            for store in self.stores if owner else ():
                data = store.get(handle)
                if data is None:
                    continue
                stored_owner, _, encoded = data.partition(':')
                if stored_owner == owner:
                    return ToolResult(content='Panel snapshot.', meta={META_KEY: {
                        'version': PAYLOAD_VERSION, 'document': json.loads(encoded),
                    }})
            return ToolResult(
                content='The Panel snapshot has expired, re-run the tool to view it again.',
                meta={META_KEY: {'version': PAYLOAD_VERSION, 'expired': True}},
                **({'is_error': True} if 'is_error' in inspect.signature(ToolResult).parameters else {}),
            )

        self.resource = Resource.from_function(panel_app, SHELL_URI, mime_type='text/html;profile=mcp-app')
        self.configure(extensions)
        mcp.add_resource(self.resource)
        mcp.tool(panel_document, meta={'ui': {'visibility': ['app']}}, output_schema=None)

    def configure(self, extensions: tuple[str, ...]) -> None:
        # Hosts can cache the CSP from resources/list before reading any HTML.
        self.shell = _build_shell(self.mode, extensions)
        domains = self.shell.domains.copy()
        root = os.environ.get('PANEL_MATERIAL_UI_CDN_ROOT', 'https://cdn.holoviz.org')
        if origin := _origin(root):
            domains.add(origin)
        self.resource.meta = {'ui': {'csp': {
            'resourceDomains': sorted(domains), 'connectDomains': sorted(domains),
        }}}


_SERVERS: weakref.WeakKeyDictionary[t.Any, _ServerApps] = weakref.WeakKeyDictionary()


def register_mcp(
    mcp, *, store: DocumentStore | str | os.PathLike | None = None,
    resources: ResourceMode = 'inline', extensions: Iterable[str] = DEFAULT_EXTENSIONS,
) -> Callable:
    """Register the shared shell and document tool and return a bound mcp_result.

    Call this at startup for tools registered with FastMCP directly. Set
    their app resource URI to ``ui://panel/app.html``.
    """
    names = _extensions(extensions)
    apps = _SERVERS.get(mcp)
    if apps is None:
        apps = _SERVERS[mcp] = _ServerApps(mcp, resources, names)
    elif apps.mode != resources:
        raise ValueError('All Panel tools on a server must use the same resources mode.')
    elif not set(names).issubset(apps.shell.extensions):
        apps.configure(_extensions((*apps.shell.extensions, *names)))
    if store is None or store == 'memory':
        store = apps.memory
    elif not isinstance(store, DocumentStore):
        store = DiskDocumentStore(None if store == 'disk' else store)
    if store not in apps.stores:
        apps.stores.append(store)
    return functools.partial(mcp_result, _apps=apps, store=store, resources=resources)


def _supports_ui() -> bool:
    from fastmcp.server.dependencies import get_context
    try:
        ctx = get_context()
    except RuntimeError:
        return True
    extension = 'io.modelcontextprotocol/ui'
    if hasattr(ctx, 'client_supports_extension'):
        return ctx.client_supports_extension(extension)
    params = ctx.session.client_params
    return bool(params and extension in (getattr(params.capabilities, 'extensions', None) or {}))


def _fallback_content(fallback, obj, viewable) -> list[t.Any]:
    from mcp.types import TextContent
    if fallback is None:
        return []
    extra = fallback(obj, viewable)
    if extra is None:
        return []
    blocks = extra if isinstance(extra, list) else [extra]
    return [TextContent(type='text', text=b) if isinstance(b, str) else b for b in blocks]


def mcp_result(
    obj: t.Any, *, summary: str | Callable | None = None,
    link: str | tuple[str, str] | Callable | None = None,
    threshold: int = DEFAULT_THRESHOLD, store: DocumentStore | None = None,
    resources: ResourceMode = 'inline', extensions: Iterable[str] = DEFAULT_EXTENSIONS,
    compress: bool = True, theme: ThemeMode = 'auto', height: int | None = None,
    fallback: Callable | None = None, _apps: _ServerApps | None = None,
):
    """Build a FastMCP ToolResult from an object Panel can display.

    Use with :func:`render_shell` for inline snapshots, or call the
    builder returned by :func:`register_mcp` to enable handle retrieval.
    The remaining options are the same as for :func:`mcp_app`.
    """
    from mcp.types import TextContent

    from ..pane import panel as as_panel
    from ..template.base import BaseTemplate

    ToolResult = _tool_result_class()
    if isinstance(obj, ToolResult):
        return obj
    if isinstance(obj, BaseTemplate):
        raise TypeError('Templates cannot be rendered as MCP App Views. Return a layout instead.')
    viewable = t.cast('Viewable', as_panel(obj))
    text = summary(obj, viewable) if callable(summary) else summary
    if text is None:
        text = default_summary(obj, viewable)
    if not _supports_ui():
        return ToolResult(content=[
            TextContent(type='text', text=text), *_fallback_content(fallback, obj, viewable)
        ])
    if theme not in ('auto', 'default', 'dark'):
        raise ValueError(f'Unsupported snapshot theme: {theme!r}.')
    shell = _apps.shell if _apps else _build_shell(resources, _extensions(extensions))
    payload = _serialize(viewable, mode=resources, theme=theme, shell=shell, height=height)
    target = link(obj, viewable) if callable(link) else link
    if target:
        label, url = ('app', target) if isinstance(target, str) else target
        if not _origin(url):
            raise ValueError('link must be an absolute HTTP or HTTPS URL.')
        payload['link'] = {'label': label, 'url': url}
    document = _encode(payload, compress)
    meta = {'version': PAYLOAD_VERSION, 'tool': DOCUMENT_TOOL, 'document': document}
    result = ToolResult(content=text, meta={META_KEY: meta})
    wire = result.to_mcp_result().model_dump_json(by_alias=True, exclude_none=True)
    size = len(wire.encode())
    if size > threshold:
        owner = _owner()
        if owner is None:
            raise ValueError('Large snapshots over HTTP require FastMCP authentication.')
        if not isinstance(store, DocumentStore):
            raise ValueError('Use register_mcp to enable large snapshot retrieval.')
        handle = store.put(owner + ':' + json.dumps(document, separators=(',', ':')))
        meta = {'version': PAYLOAD_VERSION, 'tool': DOCUMENT_TOOL, 'handle': handle, 'size': size}
        return ToolResult(content=text, meta={META_KEY: meta})
    return result


def mcp_app(
    mcp, func: Callable | None = None, /, *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    summary: str | Callable[[t.Any, Viewable], str] | None = None,
    link: str | tuple[str, str] | Callable | None = None,
    threshold: int = DEFAULT_THRESHOLD,
    store: DocumentStore | str | os.PathLike | None = None,
    resources: ResourceMode = 'inline',
    extensions: Iterable[str] = DEFAULT_EXTENSIONS,
    compress: bool = True,
    theme: ThemeMode = 'auto',
    height: int | None = None,
    fallback: Callable[[t.Any, Viewable], t.Any] | None = None,
    **tool_kwargs,
) -> Callable:
    """
    Register a FastMCP tool that displays a snapshot in the chat.

    Browser interactions such as jslink work without a Panel server.
    Python callbacks cannot run in the snapshot. Everything serialized
    in the document reaches the client, including hidden data.

    Parameters
    ----------
    mcp: fastmcp.FastMCP
        The server to register the tool on.
    name: str
        Tool name, defaults to the function name.
    title: str
        Human readable tool title.
    description: str
        Tool description, defaults to the docstring.
    summary: str | callable
        Model-facing text content of the result, or a function called with
        the returned object and the Panel component rendering it. Defaults to
        a short description of what was rendered.
    link: str | tuple[str, str] | callable
        App URL, (app name, URL), or a function of the object and viewable
        returning either. The host opens the link on request.
    threshold: int
        Maximum size in bytes of a result that carries its document inline;
        larger documents are put in the store and fetched by the View. Hosts
        cap results of model-initiated calls (Claude at 1 MB).
    store: DocumentStore | 'disk' | 'memory' | path
        Defaults to a shared memory store per server (256 snapshots, 64 MiB,
        one hour). Use 'disk' or a private directory to persist across restarts.
    resources: 'inline' | 'cdn'
        Whether the shell inlines BokehJS, Panel and the extensions or loads
        them from their CDNs (declared in the resource CSP).
    extensions: list[str]
        Panel extensions to include in the shared shell, in addition to any
        loaded with ``pn.extension``. Extensions a document uses that the
        shell lacks are shipped with each result instead.
    compress: bool
        Whether to gzip and base64 encode the document when that is smaller.
    theme: 'auto' | 'default' | 'dark'
        'auto' follows the host's light or dark theme on the client, the
        others fix the theme.
    height: int
        Height of the View in pixels when inline; layouts that stretch in
        height default to 500 px.
    fallback: callable
        Called with the returned object and its Panel component for hosts
        that do not support MCP Apps; may return content blocks (e.g. a PNG
        ``ImageContent``) that are added to the text summary.
    **tool_kwargs
        Passed on to ``mcp.tool``, e.g. ``tags`` or ``annotations``.

    Examples
    --------
    >>> import panel as pn
    >>> from fastmcp import FastMCP
    >>> mcp = FastMCP('reports')
    >>> @pn.io.mcp_app(mcp)
    ... def status():
    ...     return pn.indicators.Number(name='Orders', value=42)
    """
    build = register_mcp(mcp, store=store, resources=resources, extensions=extensions)
    render = functools.partial(
        build, summary=summary, link=link, threshold=threshold, compress=compress,
        theme=theme, height=height, fallback=fallback,
    )

    def decorator(f: Callable) -> Callable:
        if inspect.iscoroutinefunction(f):
            @functools.wraps(f)
            async def tool(*args, **kwargs):
                return render(await f(*args, **kwargs))
        else:
            @functools.wraps(f)
            def tool(*args, **kwargs):
                return render(f(*args, **kwargs))

        # FastMCP derives the output schema from the return annotation, but
        # the tool returns a ToolResult, not the function's Panel object.
        signature = inspect.signature(f)
        tool.__signature__ = signature.replace(return_annotation=inspect.Signature.empty)  # type: ignore[attr-defined]
        tool.__annotations__ = {k: v for k, v in getattr(f, '__annotations__', {}).items() if k != 'return'}
        del tool.__wrapped__  # type: ignore[attr-defined]

        tool_kwargs['meta'] = {**(tool_kwargs.get('meta') or {}), 'ui': {'resourceUri': SHELL_URI}}
        mcp.tool(
            tool, name=name or f.__name__, title=title, description=description,
            output_schema=None, **tool_kwargs,
        )
        return f

    if func is not None:
        return decorator(func)
    return decorator


def render_shell(resources: ResourceMode = 'inline', extensions: Iterable[str] = DEFAULT_EXTENSIONS) -> str:
    """
    Renders the shell HTML for the given resources mode and extensions.
    """
    return _build_shell(resources, _extensions(extensions)).html
