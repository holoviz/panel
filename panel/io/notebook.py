"""
Various utilities for loading JS dependencies and rendering plots
inside the Jupyter notebook.
"""
from __future__ import annotations

import json
import os
import re
import sys
import typing as t
import uuid
import warnings

from contextlib import contextmanager
from functools import partial
from html import escape

import bokeh
import bokeh.embed.notebook

from bokeh.core.json_encoder import serialize_json
from bokeh.core.templates import MACROS
from bokeh.document import Document
from bokeh.embed import server_document
from bokeh.embed.elements import div_for_render_item, script_for_render_items
from bokeh.embed.util import standalone_docs_json_and_render_items
from bokeh.embed.wrappers import wrap_in_script_tag
from bokeh.models import (
    ImportedStyleSheet, InlineStyleSheet, Model, UIElement,
)
from bokeh.resources import CDN, INLINE
from bokeh.util.serialization import make_id
from param.display import (
    register_display_accessor, unregister_display_accessor,
)
from pyviz_comms import (
    PYVIZ_PROXY, Comm, JupyterCommJS,
    JupyterCommManager as _JupyterCommManager, nb_mime_js,
)

from ..util import _descendents
from .document import _document_hold
from .embed import embed_state
from .model import add_to_doc, diff
from .resources import (
    CDN_DIST, DIST_DIR, LOCAL_DIST, PANEL_DIR, Resources, _env,
    bundle_resources, is_cdn_url, jupyter_endpoint_available,
    notebook_extension_url, patch_model_css, set_default_resource_mode,
    set_resource_mode,
)
from .state import state

if t.TYPE_CHECKING:
    from collections.abc import Iterator

    from bokeh.protocol.message import Message
    from bokeh.server.server import Server
    from jinja2 import Template

    from ..models.comm_manager import CommManager
    from ..viewable import Viewable
    from ..widgets.base import Widget
    from .location import Location


#---------------------------------------------------------------------
# Private API
#---------------------------------------------------------------------

LOAD_MIME: str = 'application/vnd.holoviews_load.v0+json'
EXEC_MIME: str = 'application/vnd.holoviews_exec.v0+json'
HTML_MIME: str = 'text/html'

def _jupyter_server_extension_paths() -> list[dict[str, str]]:
    return [{"module": "panel.io.jupyter_server_extension"}]

def push(doc: Document, comm: Comm, binary: bool = True, msg: Message | None = None) -> None:
    """
    Pushes events stored on the document across the provided comm.
    """
    if msg is None:
        notebook = getattr(doc, '_panel_notebook_patches', None)
        if notebook is None:
            msg = diff(doc, binary=binary)
        else:
            _, patches = notebook
            with _document_hold(doc).lock:
                msg = diff(doc, binary=binary, events=[*patches, *doc.callbacks._held_events])
                if msg is not None:
                    patches.clear()
    if msg is None:
        return
    elif not comm._comm:
        try:
            from tornado.ioloop import IOLoop
            IOLoop.current().call_later(0.1, partial(push, doc, comm, binary, msg=msg))
        except Exception:
            warnings.warn(
                'Attempted to send message over Jupyter Comm but it was not '
                'yet open and also could not be rescheduled to a later time. '
                'The update will not be sent.', UserWarning, stacklevel=0
            )
    else:
        send(comm, msg)

def send(comm: Comm, msg: Message):
    """
    Sends a bokeh message across a pyviz_comms.Comm.
    """
    # WARNING: CommManager model assumes that either JSON content OR a buffer
    #          is sent. Therefore we must NEVER(!!!) send both at once.
    comm.send(msg.header_json)
    comm.send(msg.metadata_json)
    comm.send(msg.content_json)

    for buffer in msg.buffers:
        header = json.dumps(buffer.ref)
        payload = buffer.to_bytes()
        comm.send(header)
        comm.send(buffers=[payload])

def push_on_root(ref: str):
    view = state._views.get(ref)
    if view is None:
        return
    (self, root, doc, comm) = view
    if comm and 'embedded' not in root.tags:
        push(doc, comm)

DOC_NB_JS: Template = _env.get_template("doc_nb_js.js")
AUTOLOAD_NB_JS: Template = _env.get_template("autoload_panel_js.js")
NB_TEMPLATE_BASE: Template = _env.get_template('nb_template.html')

def _require_stages(requirements, shim):
    """
    Groups requirements into stages so each loads after its dependencies.

    RequireJS ignores ``shim`` deps for scripts that call ``define``
    themselves (deck.gl's carto and json bundles do), so those are ordered
    via stages instead, which also gives a stage's globals time to be
    assigned before the next one runs.
    """
    pending = {
        name: {
            dep for dep in (shim.get(name, {}).get('deps') or [])
            if dep in requirements and dep != name
        }
        for name in requirements
    }
    stages, resolved = [], set()
    while pending:
        stage = [name for name, deps in pending.items() if deps <= resolved]
        if not stage:
            # A dependency cycle, so give up on ordering the remainder.
            stage = list(pending)
        stages.append(stage)
        resolved.update(stage)
        for name in stage:
            del pending[name]
    return stages


#: Suffix of the helper modules that assign a library's browser global as
#: soon as its own module resolves.
GLOBAL_MODULE_SUFFIX = '__panel_global'


def _autoload_js(
    *, bundle, configs, requirements, exports, error_id, skip_imports, require_skip,
    check_extension=False, ipywidget, reloading=False, load_timeout=5000,
    cdn_map=()
):
    config = {'packages': {}, 'paths': {}, 'shim': {}}
    for conf in configs:
        for key, c in conf.items():
            config[key].update(c)
    stages = _require_stages(requirements, config['shim'])
    # A deps-only shim entry is now redundant (the stages above order it
    # instead), and leaving it in makes RequireJS treat a module that calls
    # define() itself as shimmed, resolving it to undefined.
    config['shim'] = {
        name: shim for name, shim in config['shim'].items() if shim.get('exports')
    }
    stages = [
        [f'{r}{GLOBAL_MODULE_SUFFIX}' if r in exports else r for r in stage]
        for stage in stages
    ]
    return AUTOLOAD_NB_JS.render(
        bundle    = bundle,
        force     = not reloading,
        reloading = reloading,
        timeout   = load_timeout,
        cdn_dist  = CDN_DIST,
        cdn_map   = [list(pair) for pair in cdn_map],
        config    = config,
        requirements = requirements,
        require_stages = stages,
        exports   = exports,
        global_suffix = GLOBAL_MODULE_SUFFIX,
        error_id  = error_id,
        skip_imports = skip_imports,
        require_skip = require_skip,
        check_extension = check_extension,
        ipywidget = ipywidget,
        version = bokeh.__version__
    )

def html_for_render_items(docs_json, render_items, template=None, template_variables={}):
    json_id = make_id()
    json = escape(serialize_json(docs_json), quote=False)
    json = wrap_in_script_tag(json, "application/json", json_id)

    script = wrap_in_script_tag(script_for_render_items(json_id, render_items))

    context = template_variables.copy()

    context.update(dict(
        title = '',
        plot_script = json + script,
        docs = render_items,
        base = NB_TEMPLATE_BASE,
        macros = MACROS,
    ))

    if len(render_items) == 1:
        context["doc"] = context["docs"][0]
        context["roots"] = context["doc"].roots

    if template is None:
        template = NB_TEMPLATE_BASE
    elif isinstance(template, str):
        template = _env.from_string("{% extends base %}\n" + template)

    return template.render(context)

def render_template(
    document: Document, comm: Comm | None = None, manager: CommManager | None = None
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    ref = document.roots[0].ref['id']
    (docs_json, render_items) = standalone_docs_json_and_render_items(document, suppress_callback_warning=True)

    # We do not want the CommManager to appear in the roots because
    # the custom template may not reference it
    if manager:
        item = render_items[0]
        item.roots._roots = dict(list(item.roots._roots.items())[:-1])

    html = html_for_render_items(
        docs_json, render_items, template=document.template,
        template_variables=document.template_variables
    )
    return ({'text/html': html, EXEC_MIME: ''}, {EXEC_MIME: {'id': ref}})

def render_model(
    model: Model, comm: Comm | None = None, resources: str = 'cdn'
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    if not isinstance(model, Model):
        raise ValueError("notebook_content expects a single Model instance")
    from ..config import panel_extension as pnext

    target = model.ref['id']

    dist_url = None
    if not state._is_pyodide and resources == 'server':
        # ALERT: Replace with better approach before Bokeh 3.x compatible release
        dist_url = '/panel-preview/static/extensions/panel/'
    elif resources == 'cdn':
        dist_url = notebook_extension_url(LOCAL_DIST)
    if dist_url:
        patch_model_css(model, dist_url=dist_url)
        if model.document:
            model.document._template_variables['dist_url'] = dist_url

    (docs_json, [render_item]) = standalone_docs_json_and_render_items([model], suppress_callback_warning=True)
    div = div_for_render_item(render_item)
    render_json = render_item.to_json()
    requirements = [pnext._globals[ext] for ext in pnext._loaded_extensions
                    if ext in pnext._globals]

    ipywidget = 'ipywidgets_bokeh' in sys.modules
    if not state._is_pyodide:
        ipywidget &= "PANEL_IPYWIDGET" in os.environ

    script = DOC_NB_JS.render(
        docs_json=serialize_json(docs_json),
        render_items=serialize_json([render_json]),
        requirements=requirements,
        ipywidget=ipywidget
    )
    bokeh_script, bokeh_div = script, div
    html = f"<div id='{target}'>{bokeh_div}</div>"

    data = {'text/html': html, 'application/javascript': bokeh_script}
    return ({'text/html': mimebundle_to_html(data), EXEC_MIME: ''},
            {EXEC_MIME: {'id': target}})


def mime_renderer(obj):
    """
    Generates a function that will render the supplied object as a
    mimebundle, e.g. to monkey-patch a _repr_mimebundle_ method onto
    an existing object.
    """
    from ..pane import panel
    def _repr_mimebundle_(include=None, exclude=None):
        return panel(obj)._repr_mimebundle_(include, exclude)
    return _repr_mimebundle_


def render_mimebundle(
    model: Model, doc: Document, comm: Comm | None,
    manager: CommManager | None = None,
    location: Location | None = None,
    resources: str = 'cdn'
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """
    Displays bokeh output inside a notebook using the PyViz display
    and comms machinery.
    """
    # WARNING: Patches the client comm created by some external library
    #          e.g. HoloViews, with an on_open handler that will initialize
    #          the server comm.
    if comm is not None and manager and manager.client_comm_id in _JupyterCommManager._comms:
        client_comm = _JupyterCommManager._comms[manager.client_comm_id]
        if not client_comm._on_open:
            client_comm._on_open = lambda _: comm.init()
    if not isinstance(model, Model):
        raise ValueError('Can only render bokeh LayoutDOM models')
    add_to_doc(model, doc)
    if manager is not None:
        doc.add_root(manager)
    if location is not None:
        loc = location._get_model(doc, model, model, comm)
        doc.add_root(loc)
    bundle = render_model(model, comm, resources)
    # A Bokeh hold defers Python callbacks as well as outgoing patches.
    if comm is not None:
        doc._panel_notebook_patches = (comm.id, [])
    return bundle


def mimebundle_to_html(bundle: dict[str, t.Any]) -> str:
    """
    Converts a MIME bundle into HTML.
    """
    if isinstance(bundle, tuple):
        data, metadata = bundle
    else:
        data = bundle
    html = data.get('text/html', '')
    if 'application/javascript' in data:
        js = data['application/javascript']
        html += f'\n<script type="application/javascript">{js}</script>'
    return html


def _cdn_url_key(url):
    """
    Normalizes a cdn url so a RequireJS path and a resource url for the
    same file compare equal, ignoring the ``.js`` suffix and protocol.
    """
    url = url.split('?')[0].split('#')[0]
    url = re.sub(r'^(?:[a-z][a-z0-9+.-]*:)?//', '', url)
    if '/npm/' in url:
        url = url.split('/npm/', 1)[1]
    elif '/' in url:
        # Drop the host, keeping the path for cdns without an /npm/ prefix.
        url = url.split('/', 1)[1]
    return url[:-3] if url.endswith('.js') else url


def _bundled_require_path(path_key, raw_key, url):
    """
    The RequireJS path for a bundled file, given the keys of the path it
    replaces and of the resource it was bundled from, or None if the two
    name different files.
    """
    stem = url[:-3] if url.endswith('.js') else None
    if raw_key == path_key:
        # RequireJS appends `.js` to every path unless it has a query, so a
        # bundled file without that extension needs an (empty) one.
        return stem if stem is not None else f'{url}?'
    if path_key.startswith(f'{raw_key}/'):
        # A resource url may name the package rather than a file in it
        # (``vega@6.1.2``, which the cdn resolves to the package default),
        # while a RequireJS path always names the file
        # (``vega@6.1.2/build/vega.min``). Both refer to the same library.
        return stem if stem is not None else f'{url}?'
    rest = raw_key[len(path_key):]
    if raw_key.startswith(f'{path_key}/') and stem is not None and stem.endswith(rest):
        # A path naming a directory (``ace`` resolving ``ace/ace``) maps to
        # the directory the bundled files live in.
        return stem[:-len(rest)]
    return None


def _require_bundled_paths(model, paths, resources=None):
    """
    Matches a model's RequireJS paths against its bundled resources.

    Returns the resolved urls of the bundled scripts RequireJS is going to
    load, which must not also get a script tag (that would fetch them twice
    and corrupt RequireJS' resolution), and for each matched path the url
    of its bundled copy. Pointing RequireJS at the bundled copy is what
    keeps the notebook working where the public npm CDNs are unreachable.
    """
    path_keys = {}
    for name, value in (paths or {}).items():
        for url in (value if isinstance(value, (list, tuple)) else (value,)):
            if isinstance(url, str):
                path_keys.setdefault(name, _cdn_url_key(url))
    if not path_keys:
        return [], {}

    try:
        raw = list(getattr(model, '__javascript_raw__', None) or [])
        declared = list(getattr(model, '__javascript__', None) or [])
    except Exception:
        return [], {}
    if len(raw) != len(declared):
        return [], {}

    resolved = resources.adjust_paths(declared) if resources is not None else declared
    covered, bundled = [], {}
    for raw_url, declared_url, url in zip(raw, declared, resolved):
        if not isinstance(raw_url, str):
            continue
        raw_key = _cdn_url_key(raw_url)
        matched = False
        for name, path_key in path_keys.items():
            path = _bundled_require_path(path_key, raw_key, url)
            if path is None:
                continue
            matched = True
            if name not in bundled and declared_url != raw_url:
                bundled[name] = (path, declared_url)
        if matched:
            covered.append(url)
    return covered, bundled


def _strip_require(model_require, names):
    """
    Removes paths from a RequireJS config, along with their exports, shims
    and any shim dependencies on them.
    """
    removed = set()
    paths = {}
    for key, value in model_require.get('paths', {}).items():
        if key in names:
            removed.update(key[1] if isinstance(key, tuple) else (key,))
        else:
            paths[key] = value
    model_require['paths'] = paths
    if 'exports' in model_require:
        model_require['exports'] = {
            k: v for k, v in model_require['exports'].items() if k not in removed
        }
    if 'shim' in model_require:
        shim = {}
        for name, conf in model_require['shim'].items():
            if name in removed:
                continue
            if conf.get('deps'):
                conf = dict(conf, deps=[d for d in conf['deps'] if d not in removed])
            shim[name] = conf
        model_require['shim'] = shim


def _resolve_js_skip(skip, resources=None):
    """
    Resolves ``__js_skip__`` urls into the form the bundle emits, so they
    can be compared against it. Without this, a component whose global is
    already present would still get a second, duplicate script tag.
    """
    resolved = {}
    for name, urls in (skip or {}).items():
        if isinstance(urls, str):
            urls = [urls]
        elif not isinstance(urls, (list, tuple)):
            continue
        urls = [url for url in urls if isinstance(url, str)]
        resolved[name] = resources.adjust_paths(urls) if resources is not None else urls
    return resolved


def require_components(resources=None):
    """
    Returns JS snippet to load the required dependencies in the classic
    notebook using REQUIRE JS.

    The ``__js_require__`` declarations this reads are deprecated and have
    no effect outside the classic notebook. Components should declare
    ``__javascript__``/``__javascript_modules__``/``__css__`` instead and
    let panel.io.resource_spec derive the rest.

    ``resources``, if given, resolves the ``__js_skip__`` urls so they
    match what the bundle emits, and points RequireJS at Panel's bundled
    copies of the libraries rather than at the npm CDN, or drops them from
    RequireJS altogether when they are inlined.
    """
    from ..config import config, panel_extension

    configs, requirements, exports = [], [], {}
    js_requires = []
    inline = resources is not None and resources.mode == 'inline'
    active_modules = tuple(
        panel_extension._imports[extension]
        for extension in panel_extension._loaded_extensions
        if extension in panel_extension._imports
    )

    for qual_name, model in Model.model_class_reverse_map.items():
        # Third-party models have no Panel extension metadata, so retain their
        # requirements. Panel models only contribute when their extension was
        # explicitly activated in this notebook.
        module = model.__module__
        if "." in qual_name and (
            not module.startswith('panel.') or module.startswith(active_modules)
        ):
            js_requires.append(model)

    from ..reactive import ReactiveHTML
    js_requires += list(_descendents(ReactiveHTML, concrete=True))

    for export, js in config.js_files.items():
        name = js.split('/')[-1].replace('.min', '').split('.')[-2]
        conf = {'paths': {name: js[:-3]}, 'exports': {name: export}}
        js_requires.append(conf)

    skip_import = {}
    require_skip = []
    for model in js_requires:
        if not isinstance(model, dict) and issubclass(model, ReactiveHTML) and not model._loaded():
            continue

        if hasattr(model, '__js_skip__'):
            skip_import.update(_resolve_js_skip(model.__js_skip__, resources))

        if not (hasattr(model, '__js_require__') or isinstance(model, dict)):
            continue

        if isinstance(model, dict):
            model_require = model
        else:
            model_require = dict(model.__js_require__)
            paths = dict(model_require.get('paths', {}))
            covered, bundled = _require_bundled_paths(model, paths, resources)
            if inline:
                # The inlined copy already assigned the global, since the
                # bootstrap shadows `define` for inline code, so RequireJS
                # would only fetch the library a second time.
                _strip_require(model_require, {
                    name for name, (_, url) in bundled.items() if is_cdn_url(url)
                })
                if not model_require['paths']:
                    continue
            else:
                for name, (path, _) in bundled.items():
                    original = paths[name]
                    fallbacks = list(original) if isinstance(original, (list, tuple)) else [original]
                    # The original url stays as a fallback for when the
                    # bundled copy is unavailable.
                    paths[name] = [path, *(url for url in fallbacks if url != path)]
                model_require['paths'] = paths
                for url in covered:
                    if url not in require_skip:
                        require_skip.append(url)

        model_exports = model_require.pop('exports', {})
        if not any(model_require == config for config in configs):
            configs.append(model_require)

        for req in list(model_require.get('paths', [])):
            if isinstance(req, tuple):
                model_require['paths'] = dict(model_require['paths'])
                model_require['paths'][req[0]] = model_require['paths'].pop(req)

            reqs = req[1] if isinstance(req, tuple) else (req,)
            for r in reqs:
                if r not in requirements:
                    requirements.append(r)
                    if r in model_exports:
                        exports[r] = model_exports[r]

    return configs, requirements, exports, skip_import, require_skip


class JupyterCommJSBinary(JupyterCommJS):
    """
    Extends pyviz_comms.JupyterCommJS with support for repacking
    binary buffers.
    """

    @classmethod
    def decode(cls, msg):
        buffers = {i: v for i, v in enumerate(msg['buffers'])}
        return dict(msg['content']['data'], _buffers=buffers)

class JupyterCommManagerBinary(_JupyterCommManager):

    client_comm = JupyterCommJSBinary


class Mimebundle:
    """
    Wraps a generated mimebundle.
    """
    def __init__(self, mimebundle):
        self._mimebundle = mimebundle

    def _repr_mimebundle_(self, include=None, exclude=None):
        return self._mimebundle

def replace_inline_css(
    stylesheet: ImportedStyleSheet, cache: dict[str, InlineStyleSheet] | None = None
) -> ImportedStyleSheet | InlineStyleSheet:
    if not stylesheet.url.startswith(CDN_DIST):
        return stylesheet
    url = stylesheet.url.split('?')[0]
    if cache is not None and url in cache:
        return cache[url]
    path = DIST_DIR / url.replace(CDN_DIST, '')  # type: ignore
    if not path.exists():
        return stylesheet
    inlined = InlineStyleSheet(css=path.read_text(encoding='utf-8'))
    if cache is not None:
        cache[url] = inlined
    return inlined

def patch_inline_stylesheets(model: UIElement, doc: Document | None = None):
    doc = doc or model.document
    # Registering the Document makes later updates, which re-resolve
    # stylesheets to CDN urls, inline them too (see Reactive._resolve_stylesheets).
    cache = None if doc is None else state._inline_stylesheets.setdefault(doc, {})
    stylesheets = []
    for sts in model.stylesheets:
        if isinstance(sts, ImportedStyleSheet):
            sts = replace_inline_css(sts, cache)
        stylesheets.append(sts)
    if stylesheets != model.stylesheets:
        model.stylesheets = stylesheets

#---------------------------------------------------------------------
# Public API
#---------------------------------------------------------------------

def push_notebook(*objs: Viewable) -> None:
    """
    A utility for pushing updates to the frontend given a Panel
    object.  This is required when modifying any Bokeh object directly
    in a notebook session.

    Parameters
    ----------
    objs: panel.viewable.Viewable
    """
    for obj in objs:
        for ref in obj._models:
            push_on_root(ref)

@contextmanager
def block_comm() -> Iterator:
    """
    Context manager to temporarily block comm push
    """
    state._hold = True
    try:
        yield
    finally:
        state._hold = False

def load_notebook(
    inline: bool = True,
    reloading: bool = False,
    enable_mathjax: bool | t.Literal['auto'] = 'auto',
    load_timeout: int = 5000
) -> None:
    from IPython.display import publish_display_data

    from ..config import config

    resources = INLINE if inline and not state._is_pyodide else CDN
    # The Jupyter extension endpoint only exists for a plain notebook kernel:
    # 'vscode'/'colab'/'ipywidgets' render through a different mimebundle
    # path (see Renderable._repr_mimebundle_) and never hit this endpoint.
    # Other frontends, e.g. nteract, also use 'default' comms, so the server
    # has to have announced the endpoint as well.
    nb_endpoint = (
        not state._is_pyodide and config.comms == 'default'
        and jupyter_endpoint_available()
    )

    # Components rendered in a later cell resolve their resources outside
    # any set_resource_mode block, so the notebook mode has to become the
    # default rather than being scoped to the bootstrap. Panel resources use
    # the Jupyter extension endpoint; Bokeh resources keep their CDN urls.
    set_default_resource_mode('cdn' if resources.mode == 'inline' else resources.mode, notebook=nb_endpoint)

    with set_resource_mode(resources.mode):
        resources = Resources.from_bokeh(resources, notebook=nb_endpoint)
        bundle = bundle_resources(
            None, resources, notebook=nb_endpoint, reloading=reloading,
            enable_mathjax=enable_mathjax
        )
        configs, requirements, exports, skip_imports, require_skip = require_components(resources)
        ipywidget = 'ipywidgets_bokeh' in sys.modules
        error_id = make_id()
        bokeh_js = _autoload_js(
            bundle=bundle,
            configs=configs,
            requirements=requirements,
            exports=exports,
            error_id=error_id,
            skip_imports=skip_imports,
            require_skip=require_skip,
            check_extension=nb_endpoint,
            cdn_map=resources.jupyter_cdn_map() if nb_endpoint else (),
            ipywidget=ipywidget,
            reloading=reloading,
            load_timeout=load_timeout
        )

    CSS = (PANEL_DIR / '_templates' / 'jupyter.css').read_text(encoding='utf-8')
    shim = '<script type="esms-options">{"shimMode": true}</script>'
    error = f'<div id="{error_id}" role="alert" hidden></div>'
    publish_display_data(data={'text/html': f'{shim}<style>{CSS}</style>{error}'})
    publish_display_data({
        'application/javascript': bokeh_js,
        LOAD_MIME: bokeh_js,
    })
    bokeh.io.state.curstate().output_notebook()

    # Publish comm manager
    JS = '\n'.join([PYVIZ_PROXY, _JupyterCommManager.js_manager, nb_mime_js])
    publish_display_data(data={LOAD_MIME: JS, 'application/javascript': JS})


def show_server(panel: t.Any, notebook_url: str, port: int = 0) -> Server:
    """
    Displays a bokeh server inline in the notebook.

    Parameters
    ----------
    panel: Viewable
      Panel Viewable object to launch a server for
    notebook_url: str
      The URL of the running Jupyter notebook server
    port: int (optional, default=0)
      Allows specifying a specific port

    Returns
    -------
    server: bokeh.server.Server
    """
    from IPython.display import publish_display_data

    from .server import _origin_url, _server_url, get_server

    if callable(notebook_url):
        origin = notebook_url(None)
    else:
        origin = _origin_url(notebook_url)
    server_id = uuid.uuid4().hex
    server = get_server(
        panel, port=port, websocket_origin=origin, start=True, show=False,
        server_id=server_id
    )

    if callable(notebook_url):
        url = notebook_url(server.port)
    else:
        url = _server_url(notebook_url, server.port or port)

    script = server_document(url, resources=None)

    publish_display_data({
        HTML_MIME: script,
        EXEC_MIME: ""
    }, metadata={
        EXEC_MIME: {"server_id": server_id}
    })
    return server

def render_embed(
    panel, max_states: int = 1000, max_opts: int = 3, json: bool = False,
    json_prefix: str = '', save_path: str = './', load_path: str | None = None,
    progress: bool = True, states: dict[Widget, list[t.Any]] = {}
) -> Mimebundle:
    """
    Renders a static version of a panel in a notebook by evaluating
    the set of states defined by the widgets in the model. Note
    this will only work well for simple apps with a relatively
    small state space.

    Parameters
    ----------
    max_states: int
      The maximum number of states to embed
    max_opts: int
      The maximum number of states for a single widget
    json: boolean (default=True)
      Whether to export the data to json files
    json_prefix: str (default='')
      Prefix for JSON filename
    save_path: str (default='./')
      The path to save json files to
    load_path: str (default=None)
      The path or URL the json files will be loaded from.
    progress: boolean (default=False)
      Whether to report progress
    states: dict (default={})
      A dictionary specifying the widget values to embed for each widget
    """
    from ..config import config

    doc = Document()
    comm = Comm()
    with config.set(embed=True):
        model = panel.get_root(doc, comm)
        embed_state(panel, model, doc, max_states, max_opts,
                    json, json_prefix, save_path, load_path, progress,
                    states)
    return Mimebundle(render_model(model))

def show_embed(panel, *args, **kwargs):
    from IPython.display import publish_display_data
    return publish_display_data(render_embed(panel, *args, **kwargs))

def ipywidget(obj: t.Any, doc=None, **kwargs: t.Any):
    """
    Returns an ipywidget model which renders the Panel object.

    Requires `jupyter_bokeh` to be installed.

    Parameters
    ----------
    obj: object
      Any Panel object or object which can be rendered with Panel
    doc: bokeh.Document
        Bokeh document the bokeh model will be attached to.
    **kwargs: dict
      Keyword arguments passed to the pn.panel utility function

    Returns
    -------
    Returns an ipywidget model which renders the Panel object.
    """
    from jupyter_bokeh.widgets import BokehModel

    from ..pane import panel
    doc = doc if doc else Document()
    model = panel(obj, **kwargs).get_root(doc=doc)
    widget = BokehModel(model, combine_events=True)
    if hasattr(widget, '_view_count'):
        widget._view_count = 0
        def view_count_changed(change, current=[model]):
            new_model = None
            if change['old'] > 0 and change['new'] == 0 and current:
                try:
                    obj._cleanup(current[0])
                except Exception:
                    pass
                current[:] = []
            elif (change['old'] == 0 and change['new'] > 0 and
                  (not current or current[0] is not model)):
                if current:
                    try:
                        obj._cleanup(current[0])
                    except Exception:
                        pass
                new_model = obj.get_root(doc=widget._document)
                widget.update_from_model(new_model)
                current[:] = [new_model]
        widget.observe(view_count_changed, '_view_count')
    return widget


try:
    unregister_display_accessor('_ipython_display_')
except KeyError:
    pass

try:
    register_display_accessor('_repr_mimebundle_', mime_renderer)
except Exception:
    pass
