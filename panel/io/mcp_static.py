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
import importlib
import importlib.util
import inspect
import json
import os
import pathlib
import re
import secrets
import sys
import threading
import time
import typing as t
import weakref

from contextlib import ExitStack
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
    CDN_DIST, DIST_DIR, JS_VERSION, LOCAL_DIST, _env, _extension_modules,
)
from .state import set_curdoc

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from ..viewable import Viewable

__all__ = (
    'DiskDocumentStore',
    'DocumentStore',
    'MemoryDocumentStore',
    'default_summary',
    'mcp_app',
    'mcp_result',
    'render_shell',
)

#: URI of the shared shell resource every Panel tool on a server renders into.
SHELL_URI = 'ui://panel/app.html'

#: Name of the app-only tool the shell calls to fetch large documents.
DOCUMENT_TOOL = 'panel_document'

#: Key under which the document travels in the tool result ``_meta``.
META_KEY = 'panel'

#: Version of the payload format, bumped on incompatible changes.
PAYLOAD_VERSION = 1

#: Claude rejects results of model-initiated calls above 1 MB including
#: ``_meta``; the margin leaves room for the host's own additions.
DEFAULT_THRESHOLD = 900_000

#: Extensions included in the shell by default, in addition to anything
#: loaded with ``pn.extension`` in the server process.
DEFAULT_EXTENSIONS = ('tabulator',)

DEFAULT_EXPIRY = 30 * 24 * 3600

THEME_CSS_DIR = pathlib.Path(__file__).parent.parent / 'theme' / 'css'

_TEMPLATES = pathlib.Path(__file__).parent.parent / '_templates'

MCP_BRIDGE_JS = (_TEMPLATES / 'mcp_bridge.js').read_text(encoding='utf-8')
_RENDERER_JS = (_TEMPLATES / 'mcp_static.js').read_text(encoding='utf-8')

_SHELL_TEMPLATE = _env.get_template('mcp_static.html')

_BOKEH_COMPONENTS = ('bokeh', 'bokeh-gl', 'bokeh-widgets', 'bokeh-tables')

_UNSUPPORTED_EXTENSIONS = {'ipywidgets'}

# Local builds carry a version like 1.10.1a1.post14+g9ceae7942, whose JS is
# not on the CDN (or is an older build of the same pre-release there).
_UNRELEASED = '+' in __version__

_HANDLE_RE = re.compile(r'[A-Za-z0-9_-]{16,128}')

ResourceMode = t.Literal['inline', 'cdn']
ThemeMode = t.Literal['auto', 'default', 'dark']


# ---------------------------------------------------------------------------
# Document stores
# ---------------------------------------------------------------------------

class DocumentStore:
    """
    Holds documents too large to inline in a tool result until the View
    fetches them through the app-only document tool.

    Hosts re-render past Views from the conversation history, possibly long
    after the call that produced them, so documents should outlive the server
    process; use :class:`DiskDocumentStore` unless that is not a concern.
    """

    def put(self, data: str) -> str:
        """
        Stores a serialized document and returns the handle to fetch it by.
        """
        raise NotImplementedError

    def get(self, handle: str) -> str | None:
        """
        Returns the serialized document or None if it is unknown or expired.
        """
        raise NotImplementedError

    @staticmethod
    def _new_handle() -> str:
        return secrets.token_urlsafe(24)


class MemoryDocumentStore(DocumentStore):
    """
    Keeps documents in memory, so they are lost when the server restarts.

    Parameters
    ----------
    expiry: float
        Seconds after which a document expires.
    max_items: int
        Maximum number of documents to keep, evicting the oldest first.
    """

    def __init__(self, expiry: float = 24 * 3600, max_items: int = 256):
        self.expiry = expiry
        self.max_items = max_items
        self._items: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def put(self, data: str) -> str:
        handle = self._new_handle()
        now = time.time()
        with self._lock:
            self._items[handle] = (now, data)
            expired = [h for h, (ts, _) in self._items.items() if now - ts > self.expiry]
            for h in expired:
                del self._items[h]
            while len(self._items) > self.max_items:
                del self._items[next(iter(self._items))]
        return handle

    def get(self, handle: str) -> str | None:
        with self._lock:
            item = self._items.get(handle)
        if item is None or time.time() - item[0] > self.expiry:
            return None
        return item[1]


def _user_cache_dir() -> pathlib.Path:
    if sys.platform == 'darwin':
        base = pathlib.Path.home() / 'Library' / 'Caches'
    elif sys.platform == 'win32':
        base = pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home() / 'AppData' / 'Local')
    else:
        base = pathlib.Path(os.environ.get('XDG_CACHE_HOME') or pathlib.Path.home() / '.cache')
    return base / 'panel' / 'mcp-documents'


class DiskDocumentStore(DocumentStore):
    """
    Keeps documents as files on disk so they survive server restarts.

    Parameters
    ----------
    directory: str | os.PathLike | None
        Directory to store documents in, defaults to a ``panel/mcp-documents``
        folder in the user's cache directory.
    expiry: float
        Seconds after which a document expires and is deleted.
    """

    _CLEANUP_INTERVAL = 3600

    def __init__(self, directory: str | os.PathLike | None = None, expiry: float = DEFAULT_EXPIRY):
        self.directory = pathlib.Path(directory) if directory is not None else _user_cache_dir()
        self.expiry = expiry
        self._last_cleanup = 0.0

    def _path(self, handle: str) -> pathlib.Path | None:
        if not _HANDLE_RE.fullmatch(handle):
            return None
        return self.directory / f'{handle}.json'

    def put(self, data: str) -> str:
        self.directory.mkdir(parents=True, exist_ok=True)
        handle = self._new_handle()
        path = self.directory / f'{handle}.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(data, encoding='utf-8')
        tmp.replace(path)
        self._cleanup()
        return handle

    def get(self, handle: str) -> str | None:
        path = self._path(handle)
        if path is None:
            return None
        try:
            if time.time() - path.stat().st_mtime > self.expiry:
                path.unlink(missing_ok=True)
                return None
            return path.read_text(encoding='utf-8')
        except OSError:
            return None

    def _cleanup(self) -> None:
        now = time.time()
        if now - self._last_cleanup < self._CLEANUP_INTERVAL:
            return
        self._last_cleanup = now
        for path in self.directory.glob('*.json'):
            try:
                if now - path.stat().st_mtime > self.expiry:
                    path.unlink(missing_ok=True)
            except OSError:
                pass


def _local_transport() -> bool:
    from fastmcp.server.dependencies import get_context, get_http_request
    try:
        get_http_request()
    except RuntimeError:
        try:
            return get_context().transport in (None, 'stdio')
        except RuntimeError:
            return True
    return False


def _resolve_store(store: DocumentStore | str | os.PathLike | None) -> DocumentStore:
    if isinstance(store, DocumentStore):
        return store
    if store is None or store == 'disk':
        return DiskDocumentStore()
    if store == 'memory':
        return MemoryDocumentStore()
    return DiskDocumentStore(store)


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

def _dist_key(url: str) -> str | None:
    """
    Path of a Panel dist resource relative to the dist directory, which is
    the key the shell's stylesheet map uses irrespective of version or CDN.
    """
    url = url.split('?')[0]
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
    try:
        return path.read_text(encoding='utf-8')
    except OSError:
        return None


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme in ('http', 'https') and parts.netloc:
        return f'{parts.scheme}://{parts.netloc}'
    return None


def _extension_models(name: str) -> list[type[Model]]:
    module_name = panel_extension._imports.get(name)
    if module_name is None or name in _UNSUPPORTED_EXTENSIONS:
        return []
    module = importlib.import_module(module_name)
    return [
        obj for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, Model) and obj.__module__ == module_name
    ]


def _as_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


class _Resources:
    """
    Ordered JS and CSS for a shell or a document, either inlined or
    referenced by URL.
    """

    def __init__(self, mode: ResourceMode):
        self.mode = mode
        self.js: list[tuple[str, str]] = []
        self.css: list[tuple[str, str]] = []
        self.stylesheets: dict[str, str] = {}
        self.domains: set[str] = set()
        self._seen: set[str] = set()

    @property
    def _inline_dist(self) -> bool:
        return self.mode == 'inline' or _UNRELEASED

    def _normalize(self, url: str) -> str:
        # Model resources resolve to server-relative paths when Panel is
        # imported outside a server context.
        if url.startswith(LOCAL_DIST):
            return CDN_DIST + url[len(LOCAL_DIST):]
        return url

    def add_js(self, url: str) -> None:
        url = self._normalize(url)
        if url in self._seen:
            return
        self._seen.add(url)
        key = _dist_key(url)
        text = _read_dist(key) if key and self._inline_dist else None
        if text is not None:
            self.js.append(('raw', text))
        else:
            self.js.append(('url', url))
            if origin := _origin(url):
                self.domains.add(origin)

    def add_css(self, url: str) -> None:
        url = self._normalize(url)
        if url in self._seen:
            return
        self._seen.add(url)
        key = _dist_key(url)
        text = _read_dist(key) if key and self._inline_dist else None
        if text is not None:
            self.css.append(('raw', text))
            # Extension models also reference their CSS as stylesheets
            # inside shadow roots, which the renderer maps by key.
            self.stylesheets[key] = text  # type: ignore[index]
        else:
            self.css.append(('url', url))
            if origin := _origin(url):
                self.domains.add(origin)

    def add_models(self, models: Iterable[type[Model]]) -> None:
        for cls in models:
            for url in _as_list(getattr(cls, '__javascript__', None)):
                self.add_js(url)
            for url in _as_list(getattr(cls, '__css__', None)):
                self.add_css(url)
            for url in _as_list(getattr(cls, '__javascript_modules__', None)):
                # Modules resolve their own imports relative to their URL, so
                # they are always loaded from where they live.
                if url not in self._seen:
                    self._seen.add(url)
                    self.js.append(('module', url))
                    if origin := _origin(url):
                        self.domains.add(origin)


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
    #: Origins the shell loads resources from, declared in the CSP.
    domains: set[str]
    #: Keys of the stylesheets the renderer substitutes for imported ones.
    stylesheets: frozenset[str]


def _build_shell(mode: ResourceMode, extensions: Iterable[str]) -> _Shell:
    """
    Renders the shell HTML for the given resources mode and extensions.
    """
    extensions = list(dict.fromkeys(extensions))
    components = list(_BOKEH_COMPONENTS)
    if 'mathjax' in extensions:
        components.append('bokeh-mathjax')
    resources = _Resources(mode)

    # Only the BokehJS bundles themselves: the public js_files/js_raw also
    # pull in the resources of every model class that happens to be imported.
    bk_files, bk_raw, _ = BkResources(mode=mode, components=components)._resolve('js')
    resources.js.extend(('raw', js) for js in bk_raw)
    for url in bk_files:
        resources.add_js(url)

    # ESM components (JSComponent, ReactComponent, AnyWidgetComponent and
    # libraries built on them) import their code through es-module-shims.
    from ..models.esm import ReactiveESM
    resources.add_models([ReactiveESM])

    for name in extensions:
        resources.add_models(_extension_models(name))

    panel_js = DIST_DIR / 'panel.min.js'
    if (mode == 'inline' or _UNRELEASED) and panel_js.is_file():
        resources.js.append(('raw', panel_js.read_text(encoding='utf-8')))
    else:
        resources.add_js(f'{CDN_DIST}panel.min.js')

    stylesheets = _panel_stylesheets() if resources._inline_dist else {}
    stylesheets.update(_with_dark_variants(dict(resources.stylesheets)))
    if mode == 'cdn':
        resources.domains.add(_origin(CDN_DIST) or CDN_DIST)

    static_config = {
        'stylesheets': stylesheets,
        'bokehThemes': {'dark': _bokeh_dark_theme()},
        'extensions': extensions,
        'versions': {'panel': __version__, 'bokeh': bokeh.__version__},
    }
    html = _SHELL_TEMPLATE.render(
        version=JS_VERSION,
        bridge_js=_script_safe(MCP_BRIDGE_JS),
        renderer_js=_script_safe(_RENDERER_JS),
        static_config=json.dumps(static_config, separators=(',', ':')).replace('<', r'<'),
        js=[(kind, _script_safe(value) if kind == 'raw' else value) for kind, value in resources.js],
        css=[(kind, value.replace('</style', '<\\/style') if kind == 'raw' else value) for kind, value in resources.css],
    )
    return _Shell(html, resources.domains, frozenset(stylesheets))


def _script_safe(text: str) -> str:
    return re.sub(r'</(?=script)', r'<\\/', text, flags=re.IGNORECASE)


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


def _inline_stylesheets(doc_json: dict[str, t.Any], known: Iterable[str], mode: ResourceMode) -> None:
    """
    Inlines stylesheets the shell does not carry, so that the document does
    not depend on origins the View's CSP does not allow.
    """
    if mode != 'inline' and not _UNRELEASED:
        return
    known = set(known)
    for obj in _walk_objects(doc_json):
        if obj['name'] != 'ImportedStyleSheet':
            continue
        url = (obj.get('attributes') or {}).get('url')
        if not isinstance(url, str):
            continue
        key = _dist_key(url)
        if key is None or key in known:
            continue
        if (text := _read_dist(key)) is not None:
            obj['name'] = 'InlineStyleSheet'
            obj['attributes'] = {'css': text}


def _missing_extensions(doc_json: dict[str, t.Any], included: Iterable[str]) -> list[str]:
    included = set(included)
    missing = []
    for obj in _walk_objects(doc_json):
        cls = Model.model_class_reverse_map.get(obj['name'])
        if cls is None:
            continue
        ext = _extension_modules().get(cls.__module__)
        if ext and ext not in included and ext not in missing and ext not in _UNSUPPORTED_EXTENSIONS:
            missing.append(ext)
    return missing


_STRETCH_HEIGHT = ('stretch_height', 'stretch_both', 'scale_height', 'scale_both')


def _serialize(
    obj: t.Any, *, mode: ResourceMode, theme: ThemeMode, extensions: Iterable[str],
    stylesheets: Iterable[str], height: int | None,
) -> tuple[dict[str, t.Any], Viewable]:
    from pyviz_comms import Comm

    from ..pane import panel as as_panel
    from ..template.base import BaseTemplate
    from ..widgets.tables import Tabulator

    if isinstance(obj, BaseTemplate):
        raise TypeError(
            'Templates cannot be rendered as MCP App Views, return the '
            'components (e.g. a pn.Column) instead.'
        )
    doc = Document()
    theme_name = 'default' if theme == 'auto' else theme
    with ExitStack() as stack:
        stack.enter_context(set_curdoc(doc))
        config._session_overrides(doc).update(theme=theme_name, inline=False)
        viewable = as_panel(obj)
        # Remote pagination needs a server to page through the data.
        for table in viewable.select(Tabulator):
            if table.pagination == 'remote':
                stack.enter_context(table.param.update(pagination='local'))
        model = viewable.get_root(doc, Comm())
        doc.add_root(model)
        # The View is laid out by the host, so the outermost component sits
        # flush with the chat column; children keep their own margins.
        if hasattr(model, 'margin'):
            model.margin = 0
        design = viewable._design
        if design and design.theme.bokeh_theme:
            doc.theme = design.theme.bokeh_theme
        try:
            docs_json, _ = standalone_docs_json_and_render_items(
                doc.roots, suppress_callback_warning=True
            )
        finally:
            viewable._cleanup(model)
    (doc_json,) = docs_json.values()
    _inline_stylesheets(doc_json, stylesheets, mode)

    payload: dict[str, t.Any] = {
        'doc': doc_json,
        'roots': [m.id for m in doc.roots],
        'theme': theme,
        'versions': {'panel': __version__, 'bokeh': bokeh.__version__},
    }
    sizing_mode = getattr(model, 'sizing_mode', None)
    if height is None and sizing_mode in _STRETCH_HEIGHT and getattr(model, 'height', None) is None:
        height = 500
    if height is not None:
        payload['height'] = height

    missing = _missing_extensions(doc_json, extensions)
    if missing:
        extra = _Resources('inline')
        for name in missing:
            extra.add_models(_extension_models(name))
        payload['resources'] = {
            'js': [[kind, value] for kind, value in extra.js],
            'css': [[kind, value] for kind, value in extra.css],
        }
        warn(
            f'The returned object uses the {missing} Panel extension(s), which '
            'the shared MCP App shell does not include, so their resources are '
            'shipped with every result. Pass extensions=[...] to mcp_app or '
            'call pn.extension(...) before the server starts to include them '
            'in the shell instead.', UserWarning
        )
    return payload, viewable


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
    try:
        import pandas as pd
    except ImportError:
        return lines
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
    The model-facing text for a rendered View: what was rendered and, for
    data components, the shape of the data. The document itself never
    reaches the model.
    """
    lines = [f'Rendered an interactive Panel view: {_describe(viewable)}.']
    lines.extend(_describe_data(viewable))
    lines.append('The user can see and interact with it in the chat.')
    return ' '.join(lines)


# ---------------------------------------------------------------------------
# Server registration
# ---------------------------------------------------------------------------

class _ServerApps:
    """
    Per-server state shared by all Panel tools: the shell resource and the
    document tool are registered once no matter how many tools use them.
    """

    def __init__(self, mcp, mode: ResourceMode):
        self.mcp = mcp
        self.mode = mode
        self.extensions: list[str] = []
        self.stores: list[DocumentStore] = []
        self.document_tool = DOCUMENT_TOOL
        self._shell: tuple[tuple[str, ...], _Shell] | None = None
        self._lock = threading.Lock()
        self._resource = self._register_resource()
        self._register_document_tool()

    def all_extensions(self) -> list[str]:
        names = list(self.extensions)
        for name in panel_extension._loaded_extensions:
            if name in panel_extension._imports and name not in names:
                names.append(name)
        return names

    def add_extensions(self, extensions: Iterable[str]) -> None:
        for name in extensions:
            if name not in panel_extension._imports:
                raise ValueError(
                    f'{name!r} is not a Panel extension, available extensions '
                    f'include: {sorted(panel_extension._imports)}.'
                )
            if name not in self.extensions:
                self.extensions.append(name)

    def add_store(self, store: DocumentStore) -> None:
        if not any(s is store for s in self.stores):
            self.stores.append(store)

    def shell(self) -> _Shell:
        extensions = tuple(self.all_extensions())
        with self._lock:
            if self._shell is None or self._shell[0] != extensions:
                shell = _build_shell(self.mode, extensions)
                if self.mode == 'cdn':
                    shell.domains.update(_cdn_domains())
                self._shell = (extensions, shell)
                self._update_csp(shell.domains)
            return self._shell[1]

    def _csp(self, domains: Iterable[str]) -> dict[str, t.Any]:
        from fastmcp.apps import ResourceCSP
        resource_domains = sorted(set(domains) | _material_domains())
        # es-module-shims fetches module source, so the Material UI bundle's
        # origin must be allowed for connections as well as scripts.
        connect_domains = sorted(_material_domains())
        if not resource_domains:
            return {}
        csp = ResourceCSP(
            resource_domains=resource_domains,
            connect_domains=connect_domains or None,
        )
        return {'csp': csp.model_dump(by_alias=True, exclude_none=True)}

    def _update_csp(self, domains: set[str]) -> None:
        if self._resource is None:
            return
        meta = dict(self._resource.meta or {})
        ui = dict(meta.get('ui') or {})
        ui.pop('csp', None)
        ui.update(self._csp(domains))
        if ui:
            meta['ui'] = ui
        else:
            meta.pop('ui', None)
        self._resource.meta = meta or None

    def _register_resource(self):
        from fastmcp.resources import Resource

        def panel_app() -> str:
            return self.shell().html

        domains = _cdn_domains() if self.mode == 'cdn' else set()
        csp = self._csp(domains)
        resource = Resource.from_function(
            panel_app, SHELL_URI, name='panel_app',
            description='Renders Panel and Bokeh documents returned by Panel tools.',
            meta={'ui': csp} if csp else None,
        )
        self.mcp.add_resource(resource)
        return resource

    def _register_document_tool(self) -> None:
        from fastmcp.apps import AppConfig
        from fastmcp.tools import ToolResult

        def panel_document(handle: str):
            """Fetches a Panel document too large to inline in a tool result."""
            for store in self.stores if _local_transport() else []:
                data = store.get(handle)
                if data is not None:
                    return ToolResult(
                        content=f'Panel document {handle}.',
                        meta={META_KEY: {'version': PAYLOAD_VERSION, 'document': json.loads(data)}},
                    )
            return ToolResult(
                content=f'The Panel document {handle} has expired, re-run the tool to view it again.',
                meta={META_KEY: {'version': PAYLOAD_VERSION, 'expired': True}},
                is_error=True,
            )

        self.mcp.tool(
            panel_document, name=self.document_tool,
            app=AppConfig(visibility=['app']), output_schema=None,
        )


def _material_domains() -> set[str]:
    """
    Origins Material UI (pn.ui) components load their bundle from. The bundle
    is never inlined: it is large, versioned and cached by the browser.
    """
    if importlib.util.find_spec('panel_material_ui') is None:
        return set()
    root = os.environ.get('PANEL_MATERIAL_UI_CDN_ROOT', 'https://cdn.holoviz.org/panel-material-ui/v')
    origin = _origin(root)
    return {origin} if origin else set()


def _cdn_domains() -> set[str]:
    bk_files, _, _ = BkResources(mode='cdn', components=['bokeh'])._resolve('js')
    domains = {_origin(CDN_DIST), _origin(config.npm_cdn), *(_origin(url) for url in bk_files)}
    return {d for d in domains if d}


_SERVERS: weakref.WeakKeyDictionary[t.Any, _ServerApps] = weakref.WeakKeyDictionary()
_SERVERS_LOCK = threading.Lock()


def _server_apps(mcp, mode: ResourceMode) -> _ServerApps:
    with _SERVERS_LOCK:
        apps = _SERVERS.get(mcp)
        if apps is None:
            apps = _SERVERS[mcp] = _ServerApps(mcp, mode)
        elif apps.mode != mode:
            raise ValueError(
                f'The Panel MCP App shell of this server already uses '
                f'resources={apps.mode!r}; all Panel tools on a server share '
                'one shell and must use the same resources mode.'
            )
    return apps


def _supports_ui() -> bool:
    from fastmcp.apps import UI_EXTENSION_ID
    from fastmcp.server.dependencies import get_context
    try:
        ctx = get_context()
    except RuntimeError:
        return True
    return ctx.client_supports_extension(UI_EXTENSION_ID)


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
    obj, *, summary=None, link=None, threshold=DEFAULT_THRESHOLD, store=None,
    resources='inline', extensions=DEFAULT_EXTENSIONS, compress=True,
    theme='auto', height=None, fallback=None, _apps=None,
):
    """Build a snapshot for an existing tool without decorating its function."""
    from fastmcp.tools import ToolResult
    from mcp.types import TextContent

    from ..pane import panel as as_panel

    if isinstance(obj, ToolResult):
        return obj
    viewable = as_panel(obj)
    text = summary(obj, viewable) if callable(summary) else summary
    if text is None:
        text = default_summary(obj, viewable)
    if not _supports_ui():
        return ToolResult(content=[
            TextContent(type='text', text=text), *_fallback_content(fallback, obj, viewable)
        ])
    if _apps is not None:
        extensions = _apps.all_extensions()
        stylesheets = _apps.shell().stylesheets
    else:
        stylesheets = _build_shell(resources, extensions).stylesheets
    payload, _ = _serialize(
        viewable, mode=resources, theme=theme, extensions=extensions,
        stylesheets=stylesheets, height=height,
    )
    if callable(link):
        link = link(obj, viewable)
    if link:
        label, url = ('app', link) if isinstance(link, str) else link
        if not _origin(url):
            raise ValueError('link must be an absolute HTTP or HTTPS URL.')
        payload['link'] = {'label': label, 'url': url}
    document = _encode(payload, compress)
    meta = {'version': PAYLOAD_VERSION, 'tool': DOCUMENT_TOOL, 'document': document}
    wire = {'content': [{'type': 'text', 'text': text}], '_meta': {META_KEY: meta}}
    size = len(json.dumps(wire, ensure_ascii=False, separators=(',', ':')).encode())
    if size > threshold:
        if not _local_transport():
            raise ValueError('Snapshot too large for inline delivery over HTTP.')
        handle = _resolve_store(store).put(json.dumps(document, separators=(',', ':')))
        meta = {'version': PAYLOAD_VERSION, 'tool': DOCUMENT_TOOL, 'handle': handle, 'size': size}
    return ToolResult(content=text, meta={META_KEY: meta})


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
    Registers a function returning a Panel object as a FastMCP tool whose
    result renders as an interactive MCP App View, without a Panel server.

    The object is serialized into a static document rendered entirely in the
    browser, so Python callbacks do not run; interactivity comes from
    ``jslink``, ``jscallback``, ``CustomJS`` and the components' own
    client-side behaviour.

    The first Panel tool on a server also registers the shared shell
    resource (``ui://panel/app.html``) and an app-only ``panel_document``
    tool through which the View fetches documents too large to inline.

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
        Where documents above the threshold are kept, defaults to a
        :class:`DiskDocumentStore` in the user cache directory.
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
    >>> mcp = FastMCP('sales')
    >>> @pn.io.mcp_app(mcp)
    ... def explore_sales(region: str):
    ...     return pn.Column(df.hvplot.scatter(...), pn.widgets.Tabulator(df))
    """
    try:
        from fastmcp.apps import AppConfig
    except ImportError as e:
        raise ImportError(
            'pn.io.mcp_app requires fastmcp>=3, install it with `pip install fastmcp`.'
        ) from e

    if resources not in ('inline', 'cdn'):
        raise ValueError(f"resources must be 'inline' or 'cdn', got {resources!r}.")
    if theme not in ('auto', 'default', 'dark'):
        raise ValueError(f"theme must be 'auto', 'default' or 'dark', got {theme!r}.")

    apps = _server_apps(mcp, resources)
    apps.add_extensions(extensions)
    doc_store = _resolve_store(store)
    apps.add_store(doc_store)

    render = functools.partial(
        mcp_result, _apps=apps, summary=summary, link=link, threshold=threshold, store=doc_store,
        resources=resources, compress=compress, theme=theme, height=height, fallback=fallback,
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

        mcp.tool(
            tool, name=name or f.__name__, title=title, description=description,
            app=AppConfig(resource_uri=SHELL_URI), output_schema=None, **tool_kwargs
        )
        return f

    if func is not None:
        return decorator(func)
    return decorator


def render_shell(resources: ResourceMode = 'inline', extensions: Iterable[str] = DEFAULT_EXTENSIONS) -> str:
    """
    Renders the shell HTML for the given resources mode and extensions.
    """
    names = list(dict.fromkeys([*extensions, *(
        n for n in panel_extension._loaded_extensions if n in panel_extension._imports
    )]))
    return _build_shell(resources, names).html
