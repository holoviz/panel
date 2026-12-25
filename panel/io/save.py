"""
Defines utilities to save panel objects to files as HTML or PNG.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import mimetypes
import os
import pathlib
import re
import threading
import typing as t

from contextlib import contextmanager

from bokeh.document.document import Document
from bokeh.embed.elements import html_page_for_render_items
from bokeh.embed.util import (
    OutputDocumentFor, standalone_docs_json_and_render_items,
)
from bokeh.io import browser as bk_browser, webdriver as bk_webdriver
from bokeh.io.export import get_screenshot_as_png
from bokeh.model import Model
from bokeh.models import UIElement
from bokeh.resources import CDN, INLINE, Resources as BkResources
from bokeh.settings import settings as bk_settings
from pyviz_comms import Comm

from ..config import config
from .embed import embed_state
from .model import add_to_doc
from .resources import (
    BASE_TEMPLATE, CDN_DIST, DEFAULT_TITLE, DIST_DIR, Resources,
    bundle_resources, dedupe_template_resources, set_resource_mode,
)
from .state import state

if t.TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from bokeh.embed.standalone import ThemeLike
    from bokeh.io.export import ExportBackendType
    from jinja2 import Template

    from ..template.base import BaseTemplate
    from ..viewable import Viewable
    from .resources import MODES, ResourcesType

#---------------------------------------------------------------------
# Private API
#---------------------------------------------------------------------

_WAIT_SCRIPT = """
// add private window prop to check that render is complete
window._bokeh_render_complete = false;
function done() {
  setTimeout(() => { window._bokeh_render_complete = true; }, 500);
}

var doc = Bokeh.documents[0];

if (doc.is_idle)
  done();
else
  doc.idle.connect(done);
"""

# save_png shares state.webdriver and patches Bokeh's export modules, so
# concurrent exports would drive one browser and see each other's page.
_SAVE_PNG_LOCK = threading.Lock()

@contextmanager
def _patch_export_html(get_layout_html: t.Callable[..., str]) -> Iterator[None]:
    # Since Bokeh 3.10 each export backend imports these from bokeh.io.util
    # into its own namespace, so that is where they have to be replaced.
    patches = {"get_layout_html": get_layout_html, "_WAIT_SCRIPT": _WAIT_SCRIPT}
    originals = [(module, {attr: getattr(module, attr) for attr in patches}) for module in (bk_browser, bk_webdriver)]
    for module, _ in originals:
        for attr, value in patches.items():
            setattr(module, attr, value)
    try:
        yield
    finally:
        for module, values in originals:
            for attr, value in values.items():
                setattr(module, attr, value)


def save_png(
    model: UIElement | Document,
    filename: str | os.PathLike | t.IO,
    resources: BkResources = CDN,
    template=None,
    template_variables: dict[str, t.Any] | None = None,
    timeout: int = 5,
    backend: ExportBackendType | None = None,
) -> None:
    """
    Saves a bokeh model to png

    Parameters
    ----------
    model: bokeh.model.Model
      Model to save to png
    filename: str
      Filename to save to
    resources: str
      Resources
    template:
      template file, as used by bokeh.file_html. If None will use bokeh defaults
    template_variables:
      template_variables file dict, as used by bokeh.file_html
    timeout: int
      The maximum amount of time (in seconds) to wait for
    backend: 'selenium' | 'playwright' | None
      Browser automation used to take the screenshot. If None, a browser
      set on ``pn.state.webdriver`` is used, otherwise Bokeh's default
      (the ``BOKEH_EXPORT_BACKEND`` setting, else Selenium if installed,
      else Playwright).
    """
    if template is None:
        template = r"""\
        {% block preamble %}
        <style>
        html, body {
        box-sizing: border-box;
            width: 100%;
            height: 100%;
            margin: 0;
            border: 0;
            padding: 0;
            overflow: hidden;
        }
        </style>
        {% endblock %}
        """

    def get_layout_html(obj: UIElement | Document, resources: Resources, width: int | None, height: int | None, **kwargs):
        resources = Resources.from_bokeh(resources)
        return file_html(
            obj, resources, title="", template=template,
            template_variables=template_variables or {},
            _always_new=True
        )

    with _SAVE_PNG_LOCK:
        if backend is None and state.webdriver is None:
            # Bokeh's own resolution order, so a Selenium driver is only created
            # (and cached on state) when Bokeh would have picked Selenium anyway.
            configured = bk_settings.export_backend()
            if configured not in ("selenium", "playwright"):
                configured = "selenium" if importlib.util.find_spec("selenium") else "playwright"
            backend = t.cast("ExportBackendType", configured)
        if backend == "playwright":
            # Bokeh's Playwright backend launches and reuses its own browser.
            webdriver = None
        else:
            if state.webdriver is None:
                state.webdriver = bk_webdriver.webdriver_control.create()
            webdriver = state.webdriver

        with _patch_export_html(get_layout_html):
            img = get_screenshot_as_png(
                model, driver=webdriver, timeout=timeout, resources=resources, backend=backend
            )

    if img.width == 0 or img.height == 0:
        raise ValueError("unable to save an empty image")

    img.save(filename, format="png")

def _title_from_models(models: Iterable[Model], title: str) -> str:
    if title is not None:
        return title

    for p in models:
        if isinstance(p, Document):
            return p.title

    for p in models:
        if p.document is not None:
            return p.document.title

    return DEFAULT_TITLE

_RELATIVE_IMPORT_RE = re.compile(
    r"""(\b(?:import|export)\b[^;'"]*\bfrom\s*|\bimport\s+)(['"])(\.\.?/[^'"]+)\2"""
)
_SCRIPT_CLOSE_RE = re.compile(r"</(script)", re.IGNORECASE)


def _dist_path_for_url(url: str) -> Path | None:
    if not isinstance(url, str) or not url.startswith(CDN_DIST):
        return None
    rel = url.split('?', 1)[0].removeprefix(CDN_DIST)
    dist_root = DIST_DIR.resolve()
    path = (dist_root / rel).resolve()
    try:
        path.relative_to(dist_root)
    except ValueError:
        return None
    return path if path.is_file() else None


def _escape_inline_script(js: str) -> str:
    return _SCRIPT_CLOSE_RE.sub(r"<\/\1", js)


def _inline_js_module(
    path: Path,
    imported: set[Path],
    visiting: set[Path] | None = None,
) -> str | None:
    visiting = set() if visiting is None else visiting
    if path in visiting:
        return None
    text = path.read_text(encoding='utf-8')
    if 'import.meta.url' in text:
        return None
    dist_root = DIST_DIR.resolve()
    visiting.add(path)
    failed = False

    def _replace_import(match: re.Match[str]) -> str:
        nonlocal failed
        prefix, quote, spec = match.groups()
        target = (path.parent / spec).resolve()
        try:
            target.relative_to(dist_root)
        except ValueError:
            failed = True
            return match.group(0)
        if not target.is_file():
            failed = True
            return match.group(0)
        target_code = _inline_js_module(target, imported, visiting)
        if target_code is None:
            failed = True
            return match.group(0)
        imported.add(target)
        b64 = base64.b64encode(target_code.encode('utf-8')).decode('ascii')
        return f"{prefix}{quote}data:text/javascript;base64,{b64}{quote}"

    try:
        rewritten = _RELATIVE_IMPORT_RE.sub(_replace_import, text)
    finally:
        visiting.discard(path)
    return None if failed else rewritten


def _inline_template_resources(template_resources: ResourcesType) -> ResourcesType:
    """
    Inlines local Panel distribution CSS, JS, and ES module assets from
    template_resources so HTML files saved with inline resources do not
    depend on cdn.holoviz.org.
    """
    from .loading import loading_resources

    resources = t.cast('ResourcesType', dict(template_resources))
    dist_root = DIST_DIR.resolve()
    loading_css_path = (dist_root / 'css' / 'loading.css').resolve()

    if css_urls := template_resources.get('css'):
        kept_css: dict[str, str] = {}
        inlined_css: list[str] = list(template_resources.get('inlined_css', []))
        for name, url in css_urls.items():
            path = _dist_path_for_url(url)
            if path is None:
                kept_css[name] = url
            elif path == loading_css_path:
                inlined_css.append(loading_resources(inline=True, dist_path=None)['raw_css'][0])
            else:
                inlined_css.append(path.read_text(encoding='utf-8'))
        resources['css'] = kept_css
        if inlined_css:
            resources['inlined_css'] = inlined_css

    if js_urls := template_resources.get('js'):
        kept_js: dict[str, str] = {}
        raw_js: list[str] = list(template_resources.get('raw_js', []))
        for name, url in js_urls.items():
            path = _dist_path_for_url(url)
            if path is None:
                kept_js[name] = url
            else:
                raw_js.append(_escape_inline_script(path.read_text(encoding='utf-8')))
        resources['js'] = kept_js
        if raw_js:
            resources['raw_js'] = raw_js

    if js_modules := template_resources.get('js_modules'):
        kept_modules: dict[str, str] = {}
        inlined_modules: list[tuple[Path, str]] = []
        imported: set[Path] = set()
        for name, url in js_modules.items():
            path = _dist_path_for_url(url)
            code = None if path is None else _inline_js_module(path, imported)
            if path is None or code is None:
                kept_modules[name] = url
            else:
                inlined_modules.append((path, _escape_inline_script(code)))
        raw_js_modules: list[str] = list(template_resources.get('raw_js_modules', []))
        raw_js_modules.extend(
            code for path, code in inlined_modules if path not in imported
        )
        resources['js_modules'] = kept_modules
        if raw_js_modules:
            resources['raw_js_modules'] = raw_js_modules

    return resources


def _inline_bundle_js_modules(
    js_modules: list[str], js_module_exports: dict[str, str]
) -> list[str]:
    exported_urls = set(js_module_exports.values())
    imported: set[Path] = set()
    entries: list[tuple[Path | None, str]] = []
    for url in js_modules:
        if url in exported_urls:
            entries.append((None, url))
            continue
        path = _dist_path_for_url(url)
        code = None if path is None else _inline_js_module(path, imported)
        if path is None or code is None:
            entries.append((None, url))
        else:
            b64 = base64.b64encode(code.encode('utf-8')).decode('ascii')
            entries.append((path, f'data:text/javascript;base64,{b64}'))
    return [url for path, url in entries if path is None or path not in imported]


def _absolute_template_resources(template_resources: ResourcesType) -> ResourcesType:
    """
    A saved file may be opened from disk, where a scheme-relative url
    resolves against file:// and fails to load, so give it https.
    """
    resources = t.cast('ResourcesType', dict(template_resources))
    for rtype in ('js', 'js_modules', 'css'):
        urls = template_resources.get(rtype)
        if urls:
            resources[rtype] = {  # type: ignore
                name: f'https:{url}' if str(url).startswith('//') else url
                for name, url in urls.items()  # type: ignore
            }
    return resources

def file_html(
    models: Model | Document | list[Model],
    resources: BkResources,
    title: str | None = None,
    template: Template | str = BASE_TEMPLATE,
    template_variables: dict[str, t.Any] = {},
    theme: ThemeLike = None,
    _always_new: bool = False
):
    models_seq = []
    if isinstance(models, Model):
        models_seq = [models]
    elif isinstance(models, Document):
        models_seq = models.roots
    else:
        models_seq = models

    from ..theme.base import design_template_variables
    template_variables = {
        **design_template_variables(), **template_variables, 'dist_url': CDN_DIST
    }

    with OutputDocumentFor(models_seq, apply_theme=theme, always_new=_always_new):
        (docs_json, render_items) = standalone_docs_json_and_render_items(
            models_seq, suppress_callback_warning=True
        )
        title = _title_from_models(models_seq, title or 'Panel Application')
        bundle = bundle_resources(models_seq, resources)
        if template_resources := template_variables.get('template_resources'):
            template_resources = dedupe_template_resources(template_resources, bundle)
            if resources.mode == 'inline':
                template_resources = _inline_template_resources(template_resources)
            template_variables['template_resources'] = _absolute_template_resources(
                template_resources
            )
        if resources.mode == 'inline' and getattr(bundle, 'js_modules', None):
            bundle.js_modules = _inline_bundle_js_modules(
                bundle.js_modules, getattr(bundle, 'js_module_exports', {})
            )
        return html_page_for_render_items(
            bundle, docs_json, render_items, title=title, template=template,
            template_variables=template_variables
        )

def _resolve_favicon(favicon: str | os.PathLike) -> str:
    path = os.fspath(favicon)
    if not path.startswith(('http://', 'https://', 'data:')) and os.path.isfile(path):
        mime = mimetypes.guess_type(path)[0] or 'image/png'
        if path.lower().endswith('.ico'):
            mime = 'image/x-icon'
        data = base64.b64encode(pathlib.Path(path).read_bytes()).decode('ascii')
        return f'data:{mime};base64,{data}'
    return path

#---------------------------------------------------------------------
# Public API
#---------------------------------------------------------------------

def save(
    panel: Viewable | Document | BaseTemplate,
    filename: str | os.PathLike | t.IO,
    title: str | None = None,
    resources: BkResources | str | None = None,
    template: Template | str | None = None,
    template_variables: dict[str, t.Any] | None = None,
    embed: bool = False,
    max_states: int = 1000,
    max_opts: int = 3,
    embed_json: bool = False,
    json_prefix: str = '',
    save_path: str = './',
    load_path: str | None = None,
    progress: bool = True,
    embed_states={},
    as_png: bool | None = None,
    favicon: str | os.PathLike | None = None,
    **kwargs
) -> None:
    """
    Saves Panel objects to file.

    Parameters
    ----------
    panel: Viewable | bokeh.document.Document | panel.template.base.BaseTemplate
      The Panel Viewable to save to file
    filename: str or file-like object
      Filename to save the plot to
    title: str
      Optional title for the plot
    resources: bokeh.resources.Resources
      One of the valid bokeh.resources (e.g. CDN or INLINE)
    template: jinja2.Template | str
      template file, as used by bokeh.file_html. If None will use bokeh defaults
    template_variables: Dict[str, Any]
      template_variables file dict, as used by bokeh.file_html
    embed: bool
      Whether the state space should be embedded in the saved file.
    max_states: int
      The maximum number of states to embed
    max_opts: int
      The maximum number of states for a single widget
    embed_json: boolean (default=True)
      Whether to export the data to json files
    json_prefix: str (default='')
      Prefix for the randomly json directory
    save_path: str (default='./')
      The path to save json files to
    load_path: str (default=None)
      The path or URL the json files will be loaded from.
    progress: boolean (default=True)
      Whether to report progress
    embed_states: dict (default={})
      A dictionary specifying the widget values to embed for each widget
    as_png: boolean (default=None)
        To save as a .png. If None save_png will be true if filename is
        string and ends with png.
    favicon: str or os.PathLike
      Path to a local icon file (embedded as a data URI), URL, or
      data URI to use as the page favicon.
    **kwargs
        Passed to `save_png` when saving a .png, e.g. ``timeout`` or
        ``backend='playwright'``.
    """
    from ..pane import PaneBase
    from ..template import BaseTemplate

    if isinstance(panel, PaneBase) and len(panel.layout) > 1:
        panel = panel.layout

    if as_png is None:
        as_png = isinstance(filename, str) and filename.endswith('png')

    if isinstance(panel, Document):
        doc = panel
    else:
        doc = Document()

    mode: MODES
    if resources is None:
        resources = CDN
        mode = 'cdn'
    elif isinstance(resources, str):
        if resources.lower() == 'cdn':
            resources = CDN
            mode = 'cdn'
        elif resources.lower() == 'inline':
            resources = INLINE
            mode = 'inline'
        else:
            raise ValueError(f"Resources {resources!r} not recognized, specify one "
                             "of 'CDN' or 'INLINE'.")
    elif isinstance(resources, BkResources):
        mode = resources.mode

    template_variables = dict(template_variables) if template_variables else {}
    comm = Comm()
    with config.set(embed=embed):
        if isinstance(panel, Document):
            model: Document | Model = panel
        elif isinstance(panel, BaseTemplate):
            with set_resource_mode(mode):
                panel._init_doc(doc, title=title)
                template_variables.update(doc._template_variables)
            model = doc
        else:
            # Models resolve the urls of the resources they need when they are
            # created, so the mode has to be set before rendering, not just
            # when the page is written out.
            with set_resource_mode(mode):
                model = panel.get_root(doc, comm)
                if embed:
                    embed_state(
                        panel, model, doc, max_states, max_opts, embed_json,
                        json_prefix, save_path, load_path, progress, embed_states
                    )
                else:
                    add_to_doc(model, doc, True)

    if isinstance(model, Model) and not isinstance(model, UIElement):
        raise ValueError("Cannot render non-UI components.")

    if favicon:
        resolved_favicon = _resolve_favicon(favicon)
        template_variables['favicon'] = resolved_favicon
        template_variables['app_favicon'] = resolved_favicon

    if as_png:
        return save_png(
            model, resources=resources, filename=filename, template=template,
            template_variables=template_variables, **kwargs
        )
    elif isinstance(filename, str) and not filename.endswith('.html'):
        filename = filename + '.html'

    kwargs = {}
    if title is None:
        title = 'Panel'

    if template:
        kwargs['template'] = template
    if template_variables:
        kwargs['template_variables'] = template_variables

    save_resources = Resources.from_bokeh(resources, absolute=True)

    if save_resources.mode == 'inline':
        from .notebook import patch_inline_stylesheets

        # Component stylesheets resolve to CDN urls even in inline mode,
        # which a self-contained file must not depend on.
        for submodel in doc.select({'type': UIElement}):
            patch_inline_stylesheets(submodel, doc)

    # Set resource mode
    with set_resource_mode(save_resources.mode):
        html = file_html(doc, save_resources, title, **kwargs)
    if hasattr(filename, 'write'):
        if isinstance(filename, io.BytesIO):
            html = html.encode('utf-8')
        filename.write(html)
    else:
        with open(filename, mode="w", encoding="utf-8") as f:
            f.write(html)
