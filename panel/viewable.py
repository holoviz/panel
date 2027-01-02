"""
Defines the baseclasses that make a component render to a bokeh model
and become viewable including:

* Layoutable: Defines parameters concerned with layout and style
* ServableMixin: Mixin class that defines methods to serve object on server
* Renderable: Defines methods to render a component as a bokeh model
* Viewable: Defines methods to view the component in the
  notebook, on the server or in static exports
"""
from __future__ import annotations

import asyncio
import functools
import inspect
import itertools
import logging
import sys
import traceback
import typing as t
import uuid
import weakref

from collections.abc import Mapping
from html import escape

import param  # type: ignore

from bokeh.core.serialization import DeserializationError
from bokeh.document import Document
from bokeh.models import UIElement
from param import Undefined
from param.parameterized import instance_descriptor

from ._param import Align, Aspect, Margin
from .config import config, panel_extension
from .io import serve
from .io.document import _is_destroyed, create_doc_if_none_exists, init_doc
from .io.embed import embed_state
from .io.loading import start_loading_spinner, stop_loading_spinner
from .io.model import add_to_doc, patch_cds_msg
from .io.notebook import (
    JupyterCommManagerBinary as JupyterCommManager, ipywidget,
    patch_inline_stylesheets, render_embed, render_mimebundle, render_model,
)
from .io.resources import set_resource_mode
from .io.save import save
from .io.state import set_curdoc, state
from .util import param_reprs
from .util.parameters import get_params_to_inherit

if t.TYPE_CHECKING:
    import os
    import threading

    from collections.abc import Callable, Iterable

    from bokeh.model import Model
    from bokeh.resources import Resources
    from bokeh.server.contexts import BokehSessionContext
    from bokeh.server.server import Server
    from jinja2 import Template
    from pyviz_comms import Comm
    from typing_extensions import Self

    from .io.location import Location
    from .io.notebook import Mimebundle
    from .io.server import StoppableThread
    from .theme import Design


_tasks: set[asyncio.Task] = set()

_hook_arities: weakref.WeakKeyDictionary[Callable, int] = weakref.WeakKeyDictionary()

# Shares the added subtrees between the hooks of a single _preprocess call
_subtrees_cache: dict[tuple[int, str, int], tuple[Viewable, list[Model], list[Viewable]]] = {}


def _hook_arity(hook: Callable) -> int:
    try:
        return _hook_arities[hook]
    except (KeyError, TypeError):
        pass
    arity = len(inspect.signature(hook).parameters)
    try:
        _hook_arities[hook] = arity
    except TypeError:
        pass
    return arity


def _added_subtrees(
    root_view: Viewable, changed: Viewable | None = None, ref: str | None = None,
    old_models: list[Model] | None = None
) -> list[Viewable]:
    """
    Returns the roots of the Viewable subtrees a preprocessing pass has
    to inspect, i.e. the children of the changed component whose models
    were not reused. Falls back to the changed component (or the root)
    when the new children cannot be determined cheaply.
    """
    if changed is None:
        return [root_view]
    if old_models is None or ref is None:
        return [changed]
    key = (id(changed), ref, id(old_models))
    cached = _subtrees_cache.get(key)
    if cached is not None and cached[0] is changed and cached[1] is old_models:
        return cached[2]
    from .custom import ReactiveESM
    from .layout.base import Panel
    select = type(changed).select
    children: Iterable[Viewable]
    if select is Panel.select and isinstance(getattr(changed, 'objects', None), list):
        children = changed.objects  # type: ignore[attr-defined]
    elif isinstance(changed, ReactiveESM) and select is ReactiveESM.select:
        children = changed._iter_children()
    else:
        return [changed]
    old = {id(model) for model in old_models}
    subtrees = [
        child for child in children
        if id(child._models.get(ref, (None,))[0]) not in old
    ]
    _subtrees_cache[key] = (changed, old_models, subtrees)
    return subtrees


class Layoutable(param.Parameterized):
    """
    Layoutable defines shared style and layout related parameters
    for all Panel components with a visual representation.
    """

    align = Align(default="start", doc="""
        Whether the object should be aligned with the start, end or
        center of its container. If set as a tuple it will declare
        (vertical, horizontal) alignment.""")

    aspect_ratio = Aspect(default=None, doc="""
        Describes the proportional relationship between component's
        width and height.  This works if any of component's dimensions
        are flexible in size. If set to a number, ``width / height =
        aspect_ratio`` relationship will be maintained.  Otherwise, if
        set to ``"auto"``, component's preferred width and height will
        be used to determine the aspect (if not set, no aspect will be
        preserved).""")

    css_classes = param.List(default=[], item_type=str, nested_refs=True, doc="""
        CSS classes to apply to the layout.""")

    design: t.Any = param.Selector(default=None, objects=[], doc="""
        The design system to use to style components.""")  # type: ignore[assignment, ty:invalid-assignment]

    height = param.Integer(default=None, bounds=(0, None), doc="""
        The height of the component (in pixels).  This can be either
        fixed or preferred height, depending on height sizing policy.""")

    min_width = param.Integer(default=None, bounds=(0, None), doc="""
        Minimal width of the component (in pixels) if width is adjustable.""")

    min_height = param.Integer(default=None, bounds=(0, None), doc="""
        Minimal height of the component (in pixels) if height is adjustable.""")

    max_width = param.Integer(default=None, bounds=(0, None), doc="""
        Maximum width of the component (in pixels) if width is adjustable.""")

    max_height = param.Integer(default=None, bounds=(0, None), doc="""
        Maximum height of the component (in pixels) if height is adjustable.""")

    margin = Margin(default=0, doc="""
        Allows to create additional space around the component. May
        be specified as a two-tuple of the form (vertical, horizontal)
        or a four-tuple (top, right, bottom, left).""")

    styles = param.Dict(default={}, nested_refs=True, doc="""
        Dictionary of CSS rules to apply to DOM node wrapping the
        component.""")

    stylesheets = param.List(default=[], item_type=str, nested_refs=True, doc="""
        List of stylesheets defined as URLs pointing to .css files
        or raw CSS defined as a string.""")

    tags: list[t.Any] = param.List(default=[], nested_refs=True, doc="""
        List of arbitrary tags to add to the component.
        Can be useful for templating or for storing metadata on
        the model.""")  # type: ignore[assignment, ty:invalid-assignment]

    width = param.Integer(default=None, bounds=(0, None), doc="""
        The width of the component (in pixels). This can be either
        fixed or preferred width, depending on width sizing policy.""")

    width_policy: t.Literal[
        'auto', 'fixed', 'fit', 'min', 'max'
    ] = param.Selector(
        default="auto", objects=['auto', 'fixed', 'fit', 'min', 'max'], doc="""
        Describes how the component should maintain its width.

        ``"auto"``
            Use component's preferred sizing policy.

        ``"fixed"``
            Use exactly ``width`` pixels. Component will overflow if
            it can't fit in the available horizontal space.

        ``"fit"``
            Use component's preferred width (if set) and allow it to
            fit into the available horizontal space within the minimum
            and maximum width bounds (if set). Component's width
            neither will be aggressively minimized nor maximized.

        ``"min"``
            Use as little horizontal space as possible, not less than
            the minimum width (if set).  The starting point is the
            preferred width (if set). The width of the component may
            shrink or grow depending on the parent layout, aspect
            management and other factors.

        ``"max"``
            Use as much horizontal space as possible, not more than
            the maximum width (if set).  The starting point is the
            preferred width (if set). The width of the component may
            shrink or grow depending on the parent layout, aspect
            management and other factors.
    """)  # type: ignore[assignment, ty:invalid-assignment]

    height_policy: t.Literal[
        'auto', 'fixed', 'fit', 'min', 'max'
    ] = param.Selector(
        default="auto", objects=['auto', 'fixed', 'fit', 'min', 'max'], doc="""
        Describes how the component should maintain its height.

        ``"auto"``
            Use component's preferred sizing policy.

        ``"fixed"``
            Use exactly ``height`` pixels. Component will overflow if
            it can't fit in the available vertical space.

        ``"fit"``
            Use component's preferred height (if set) and allow to fit
            into the available vertical space within the minimum and
            maximum height bounds (if set). Component's height neither
            will be aggressively minimized nor maximized.

        ``"min"``
            Use as little vertical space as possible, not less than
            the minimum height (if set).  The starting point is the
            preferred height (if set). The height of the component may
            shrink or grow depending on the parent layout, aspect
            management and other factors.

        ``"max"``
            Use as much vertical space as possible, not more than the
            maximum height (if set).  The starting point is the
            preferred height (if set). The height of the component may
            shrink or grow depending on the parent layout, aspect
            management and other factors.
    """)  # type: ignore[assignment, ty:invalid-assignment]

    sizing_mode: t.Literal[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both'
    ] | None = param.Selector(default=None, objects=[
        'fixed', 'stretch_width', 'stretch_height', 'stretch_both',
        'scale_width', 'scale_height', 'scale_both', None], doc="""
        How the component should size itself.

        This is a high-level setting for maintaining width and height
        of the component. To gain more fine grained control over
        sizing, use ``width_policy``, ``height_policy`` and
        ``aspect_ratio`` instead (those take precedence over
        ``sizing_mode``).

        ``"fixed"``
            Component is not responsive. It will retain its original
            width and height regardless of any subsequent browser
            window resize events.

        ``"stretch_width"``
            Component will responsively resize to stretch to the
            available width, without maintaining any aspect ratio. The
            height of the component depends on the type of the
            component and may be fixed or fit to component's contents.

        ``"stretch_height"``
            Component will responsively resize to stretch to the
            available height, without maintaining any aspect
            ratio. The width of the component depends on the type of
            the component and may be fixed or fit to component's
            contents.

        ``"stretch_both"``
            Component is completely responsive, independently in width
            and height, and will occupy all the available horizontal
            and vertical space, even if this changes the aspect ratio
            of the component.

        ``"scale_width"``
            Component will responsively resize to stretch to the
            available width, while maintaining the original or
            provided aspect ratio.

        ``"scale_height"``
            Component will responsively resize to stretch to the
            available height, while maintaining the original or
            provided aspect ratio.

        ``"scale_both"``
            Component will responsively resize to both the available
            width and height, while maintaining the original or
            provided aspect ratio.
    """)  # type: ignore[assignment, ty:invalid-assignment]

    visible = param.Boolean(default=True, doc="""
        Whether the component is visible. Setting visible to false will
        hide the component entirely.""")

    __abstract = True

    def __init__(self, **params):
        # Track which sizing parameters were explicitly supplied by the
        # user (as opposed to their defaults or values inferred from
        # children). This is computed before the config driven defaults
        # below are applied so config defaults are not treated as explicit.
        self._explicit_sizing_mode = params.get('sizing_mode') is not None
        self._explicit_width_policy = params.get('width_policy') not in (None, 'auto')
        self._explicit_height_policy = params.get('height_policy') not in (None, 'auto')
        self._sizing_initializing = True
        sizing_mode = params.get('sizing_mode')
        if (sizing_mode in ('stretch_width', 'scale_width', 'stretch_both', 'scale_both') and
            params.get('width') is not None):
            error = (
                f"Providing a width-responsive sizing_mode ({params['sizing_mode']!r}) "
                "and a fixed width is not supported. Converting fixed width to min_width. "
                "If you intended the component to be fully width-responsive remove the height"
                "setting, otherwise change it to min_height."
            )
            if config.layout_compatibility == 'warn':
                error += ' To error on the incorrect specification disable the config.layout_compatibility option.'
                self.param.warning(error)
            else:
                raise ValueError(error)
            params['min_width'] = params.pop('width')
        if (sizing_mode in ('stretch_height', 'scale_height', 'stretch_both', 'scale_both') and
            params.get('height') is not None):
            error = (
                f"Providing a height-responsive sizing_mode ({params['sizing_mode']!r}) "
                "and a fixed height is not supported. Converting fixed height to min_height. "
                "If you intended the component to be fully height-responsive remove the height "
                "setting, otherwise change it to min_height."
            )
            if config.layout_compatibility == 'warn':
                error += ' To error on the incorrect specification disable the config.layout_compatibility option.'
                self.param.warning(error)
            else:
                raise ValueError(error)
            params['min_height'] = params.pop('height')
        if (params.get('width') is not None and
            params.get('height') is not None and
            params.get('width_policy') is None and
            params.get('height_policy') is None and
            'sizing_mode' not in params):
            params['sizing_mode'] = 'fixed'
        elif (not (self.param.sizing_mode.constant or self.param.sizing_mode.readonly) and
              type(self).sizing_mode is None and 'sizing_mode' not in params):
            default_sizing_mode = config.sizing_mode
            if default_sizing_mode == 'stretch_both':
                if params.get('height') is not None:
                    params['sizing_mode'] = 'stretch_width'
                elif params.get('width') is not None:
                    params['sizing_mode'] = 'stretch_height'
                else:
                    params['sizing_mode'] = default_sizing_mode
            elif default_sizing_mode == 'stretch_width' and 'width' not in params:
                params['sizing_mode'] = default_sizing_mode
            elif default_sizing_mode == 'stretch_height' and 'height' not in params:
                params['sizing_mode'] = default_sizing_mode
        super().__init__(**params)
        self._sizing_initializing = False
        # Track dynamic (post-init) updates to the sizing parameters so
        # that explicitly set values are honored rather than being
        # overridden by values inferred from a layout's children. Child
        # inference writes to the underlying model rather than the
        # parameter, so it does not trigger this watcher.
        watcher = self.param.watch(
            self._update_explicit_sizing,
            ['sizing_mode', 'width_policy', 'height_policy']
        )
        if not hasattr(self, '_internal_callbacks'):
            self._internal_callbacks = []
        self._internal_callbacks.append(watcher)

    def _update_explicit_sizing(self, *events):
        if self._sizing_initializing:
            return
        for event in events:
            explicit = event.new is not None if event.name == 'sizing_mode' else event.new != 'auto'
            setattr(self, f'_explicit_{event.name}', explicit)


class ServableMixin:
    """
    Mixin to define methods shared by objects which can served.
    """

    def _modify_doc(
        self,
        server_id: str | None,
        title: str | None,
        doc: Document,
        location: Location | bool | None
    ) -> Document:
        """
        Callback to handle FunctionHandler document creation.
        """
        if server_id and server_id in state._servers:
            state._servers[server_id][2].append(doc)
        return self.server_doc(doc, title, location) # type: ignore

    def _add_location(
        self,
        doc: Document,
        location: Location | bool,
        root: Model | None = None
    ) -> Location | None:
        from .io.location import Location
        loc: Location | None
        if isinstance(location, Location):
            loc = location
            state._locations[doc] = loc
        elif doc in state._locations:
            loc = state._locations[doc]
        else:
            with set_curdoc(doc):
                loc = state.location
        if loc is None:
            return None

        if root is None:
            loc_model = loc.get_root(doc)
        else:
            loc_model = loc._get_model(doc, root)
        loc_model.name = 'location'
        doc.on_session_destroyed(loc._server_destroy) # type: ignore
        doc.add_root(loc_model)
        return loc

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def servable(
        self, title: str | None = None, location: bool | Location = True,
        area: str = 'main', target: str | None = None
    ) -> Self:
        """
        Serves the object or adds it to the configured
        pn.state.template if in a `panel serve` context, writes to the
        DOM if in a pyodide context and returns the Panel object to
        allow it to display itself in a notebook context.

        Parameters
        ----------
        title : str
          A string title to give the Document (if served as an app)
        location : boolean or panel.io.location.Location
          Whether to create a Location component to observe and
          set the URL location.
        area: str (deprecated)
          The area of a template to add the component too. Only has an
          effect if pn.config.template has been set.
        target: str
          Target area to write to. If a template has been configured
          on pn.config.template this refers to the target area in the
          template while in pyodide this refers to the ID of the DOM
          node to write to.

        Returns
        -------
        The Panel object itself
        """
        doc = state.curdoc
        if doc and doc.session_context:
            logger = logging.getLogger('bokeh')
            for handler in logger.handlers:
                if isinstance(handler, logging.StreamHandler):
                    handler.setLevel(logging.WARN)
            if config.template:
                area = target or area or 'main'
                template = state.template
                assert template is not None
                if template.title == template.param.title.default and title:
                    template.title = title
                for obj in self.select():
                    if not obj.design:
                        obj.design = template.design
                from .template.base import BaseTemplate
                if not isinstance(template, BaseTemplate):
                    # Page-like templates hold areas as Children lists, which
                    # must be reassigned so a render already in flight updates.
                    if isinstance(self, type(template)):
                        raise RuntimeError(
                            f'Cannot mark a {type(self).__name__} as servable while '
                            'it is also set as `pn.config.template`. Either serve '
                            'the page explicitly OR set `pn.config.template`, not both.'
                        )
                    areas = [
                        name for name, p in template.param.objects().items()
                        if isinstance(p, Children) and not name.startswith('_')
                    ]
                    if area not in areas:
                        raise ValueError(
                            f'{type(template).__name__} has no {area!r} area to '
                            f'serve to; valid targets are {areas}.'
                        )
                    setattr(template, area, [*getattr(template, area), self])
                elif area == 'main':
                    template.main.append(self)
                elif area == 'sidebar':
                    template.sidebar.append(self)
                elif area == 'modal':
                    template.modal.append(self)
                elif area == 'header':
                    template.header.append(self)
            else:
                self.server_doc(doc, title=title, location=location) # type: ignore
        elif state._is_pyodide and 'pyodide_kernel' not in sys.modules:
            from .io.pyodide import (
                _IN_PYSCRIPT_WORKER, _IN_WORKER, _get_pyscript_target, write,
            )
            if _IN_WORKER and not _IN_PYSCRIPT_WORKER:
                return self
            try:
                target = target or _get_pyscript_target()
            except Exception:
                target = None
            if target is not None:
                task = asyncio.create_task(write(target, self))
                _tasks.add(task)
                task.add_done_callback(_tasks.discard)
        return self

    def show(
        self, title: str | None = None, port: int = 0, address: str | None = None,
        websocket_origin: str | None = None, threaded: bool = False, verbose: bool = True,
        open: bool = True, location: bool | Location = True, **kwargs
    ) -> StoppableThread | Server:
        """
        Starts a Bokeh server and displays the Viewable in a new tab.

        Parameters
        ----------
        title : str | None
          A string title to give the Document (if served as an app)
        port: int (optional, default=0)
          Allows specifying a specific port
        address : str
          The address the server should listen on for HTTP requests.
        websocket_origin: str or list(str) (optional)
          A list of hosts that can connect to the websocket.
          This is typically required when embedding a server app in
          an external web site.
          If None, "localhost" is used.
        threaded: boolean (optional, default=False)
          Whether to launch the Server on a separate thread, allowing
          interactive use.
        verbose: boolean (optional, default=True)
          Whether to print the address and port
        open : boolean (optional, default=True)
          Whether to open the server in a new browser tab
        location : boolean or panel.io.location.Location
          Whether to create a Location component to observe and
          set the URL location.

        Returns
        -------
        server: bokeh.server.Server or panel.io.server.StoppableThread
          Returns the Bokeh server instance or the thread the server
          was launched on (if threaded=True)
        """
        return serve(
            self, port=port, address=address, websocket_origin=websocket_origin,
            show=open, start=True, title=title, verbose=verbose,
            location=location, threaded=threaded, **kwargs
        )


class MimeRenderMixin:
    """
    Mixin class to allow rendering and syncing objects in notebook
    contexts.
    """

    def _on_msg(self, ref: str, manager, msg) -> None:
        """
        Handles Protocol messages arriving from the client comm.
        """
        root, doc, comm = state._views[ref][1:]
        patch_cds_msg(root, msg)
        held = doc.callbacks.hold_value
        patch = manager.assemble(msg)
        doc.hold()
        try:
            patch.apply_to_document(doc, comm.id if comm else None)
        except DeserializationError:
            self.param.warning(
                "Comm received message that could not be deserialized."
            )
        finally:
            doc.unhold()
            if held:
                doc.hold(held)

    def _on_error(self, ref: str, error: Exception) -> None:
        if ref not in state._handles or config.console_output in [None, 'disable']:
            return
        handle, accumulator = state._handles[ref]
        formatted = '\n<pre>'+escape(traceback.format_exc())+'</pre>\n'
        if config.console_output == 'accumulate':
            accumulator.append(formatted)
        elif config.console_output == 'replace':
            accumulator[:] = [formatted]
        if accumulator:
            handle.update({'text/html': '\n'.join(accumulator)}, raw=True)

    def _on_stdout(self, ref: str, stdout: t.Any) -> None:
        if ref not in state._handles or config.console_output in [None, 'disable']:
            return
        handle, accumulator = state._handles[ref]
        formatted = [f"{o}</br>" for o in stdout]
        if config.console_output == 'accumulate':
            accumulator.extend(formatted)
        elif config.console_output == 'replace':
            accumulator[:] = formatted
        if accumulator:
            handle.update({'text/html': '\n'.join(accumulator)}, raw=True)

    def _render_mimebundle(self, model: Model, doc: Document, comm: Comm, location: Location | None = None):
        from .models.comm_manager import CommManager

        ref = model.ref['id']
        manager = CommManager(comm_id=comm.id, plot_id=ref)
        client_comm = state._comm_manager.get_client_comm(
            on_msg=functools.partial(self._on_msg, ref, manager),
            on_error=functools.partial(self._on_error, ref),
            on_stdout=functools.partial(self._on_stdout, ref),
            on_open=lambda _: comm.init()
        )
        self._comms[ref] = (comm, client_comm)
        manager.client_comm_id = client_comm.id
        return render_mimebundle(
            model, doc, comm, manager, location,
            resources='inline' if config.inline else 'cdn'
        )


# Stamps parameter changes that are synced to models so that a render
# can tell which changes it may have missed: one that read a value
# before another thread changed it and registered its model after the
# change was applied to all models registered at the time.
_SYNC_CLOCK = itertools.count(1)


def _resync_rendered(view: Renderable, ref: str, since: int) -> None:
    """
    Applies changes made to the view and its children since the render
    of root ref started at clock value since to the rendered models.
    """
    if next(_SYNC_CLOCK) == since + 1 or not isinstance(view, Viewable):
        return
    for obj in view.select():
        obj._resync(ref, since)


class Renderable(param.Parameterized, MimeRenderMixin):
    """
    Baseclass for objects which can be rendered to a Bokeh model.

    It therefore declare APIs for initializing the models from
    parameter values.
    """

    __abstract = True

    # Only flat property mappings (including dotted keys) are filtered,
    # not nested values or event objects.
    _log_redacted: t.ClassVar[tuple[str, ...]] = ()

    def __init__(self, **params):
        self._internal_callbacks = []
        self._documents = {}
        self._models = {}
        self._model_parents = {}
        self._comms = {}
        self._kernels = {}
        super().__init__(**params)
        self._found_links = set()
        self._logger = logging.getLogger(f'{__name__}.{type(self).__name__}')

    def _log(self, msg: str, *args, level: str = 'debug') -> None:
        if self._log_redacted:
            args = tuple(self._redact(arg) for arg in args)
        getattr(self._logger, level)(f'Session %s {msg}', id(state.curdoc), *args)

    def _redacted_keys(self, obj: t.Any) -> set[str]:
        """
        Returns the keys of a mapping of parameter or property names
        whose values must not be logged.
        """
        if not self._log_redacted or not isinstance(obj, Mapping):
            return set()
        mapping = getattr(type(self), '_property_mapping', {})
        redacted = {
            *self._log_redacted,
            *(mapping.get(p) for p in self._log_redacted)
        }
        return {
            k for k in obj if isinstance(k, str) and
            (k in redacted or k.rsplit('.', 1)[-1] in redacted)
        }

    def _redact(self, obj: t.Any) -> t.Any:
        """
        Returns a copy of a mapping of parameter or property names to
        values with the values of the _log_redacted parameters replaced.
        """
        redacted = self._redacted_keys(obj)
        if not redacted:
            return obj
        return {
            k: '<redacted>' if k in redacted else v
            for k, v in obj.items()
        }

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        """
        Converts the objects being wrapped by the viewable into a
        bokeh model that can be composed in a bokeh layout.

        Parameters
        ----------
        doc: bokeh.Document
          Bokeh document the bokeh model will be attached to.
        root: bokeh.Model
          The root layout the viewable will become part of.
        parent: bokeh.Model
          The parent layout the viewable will become part of.
        comm: pyviz_comms.Comm
          Optional pyviz_comms when working in notebook

        Returns
        -------
        model: bokeh.Model
        """
        raise NotImplementedError

    def _acquire_model(
        self, doc: Document, root: Model, parent: Model | None = None,
        comm: Comm | None = None
    ) -> Model:
        """
        Returns the model for this object in the given root, creating
        it only if it does not exist yet, and registers the parent as
        a user of the model.

        This allows the same object to be rendered in multiple places
        within a single root, with all of them sharing a single model.
        Acquiring a model is idempotent for a given parent and should
        be balanced by a call to `_release_model` once the parent no
        longer renders the object.

        Parameters
        ----------
        doc: bokeh.Document
          Bokeh document the bokeh model will be attached to.
        root: bokeh.Model
          The root layout the viewable will become part of.
        parent: bokeh.Model
          The parent layout the viewable will become part of.
        comm: pyviz_comms.Comm
          Optional pyviz_comms when working in notebook

        Returns
        -------
        model: bokeh.Model
        """
        ref = root.ref['id']
        if ref in self._models:
            model, owner = self._models[ref]
            # A model created by calling _get_model directly is owned
            # by the parent it was created for.
            parents = self._model_parents.setdefault(ref, [owner])
        else:
            since = next(_SYNC_CLOCK)
            model = self._get_model(doc, root, parent, comm)
            if ref in state._views:
                # get_root resyncs roots that are still being rendered
                _resync_rendered(self, ref, since)
            parents = self._model_parents.setdefault(ref, [])
        if not any(p is parent for p in parents):
            parents.append(parent)
        return model

    def _release_model(self, root: Model | None, parent: Model | None = None) -> None:
        """
        Releases the model acquired by the parent via `_acquire_model`
        and cleans up the object once no other parent in the same root
        is using the model. Releasing from a parent that does not hold
        the model while other parents still do is a no-op.

        Parameters
        ----------
        root: bokeh.model.Model
          Bokeh model for the view being cleaned up
        parent: bokeh.model.Model
          The parent model releasing the model.
        """
        parents = self._model_parents.get(root.ref['id']) if root else None
        if parents:
            index = next((i for i, p in enumerate(parents) if p is parent), None)
            if index is None:
                return
            parents.pop(index)
            if parents:
                return
        self._cleanup(root)

    def _resync(self, ref: str, since: int) -> None:
        """
        Applies parameter changes stamped after the supplied clock value
        to the model rendered for the root ref.
        """

    def _cleanup(self, root: Model | None = None) -> None:
        """
        Clean up method which is called when a Viewable is destroyed.

        Pgarameters
        -----------
        root: bokeh.model.Model
          Bokeh model for the view being cleaned up
        """
        if root is None:
            return
        ref = root.ref['id']
        self._model_parents.pop(ref, None)
        for doc, model in list(self._documents.items()):
            if model is root:
                del self._documents[doc]
        if ref in state._handles:
            del state._handles[ref]

    def _get_live_view(self, ref: str) -> tuple[Renderable, Model, Document, Comm | None] | None:
        view = state._views.get(ref)
        if view is None or _is_destroyed(view[2]):
            return None
        return view

    def _preprocess(self, root: Model, changed=None, old_models=None) -> None:
        """
        Applies preprocessing hooks to the root model.

        Some preprocessors have to always iterate over the entire
        model tree but others only have to update newly added models.
        To support the optimized case we optionally provide the
        Panel object that was changed and any old, unchanged models
        so they can be skipped (see https://github.com/holoviz/panel/pull/4989)
        """
        ref = root.ref['id']
        if changed is not None:
            view = self._get_live_view(ref)
            if view is None:
                return
            _, _, doc, comm = view
            entry = changed._models.get(ref)
            if entry is not None and comm is not None and config.inline:
                for model in entry[0].select({'type': UIElement}):
                    patch_inline_stylesheets(model, doc)

        changed = self if changed is None else changed
        hooks = self._preprocessing_hooks+self._hooks
        try:
            for hook in hooks:
                if _hook_arity(hook) >= 4:
                    hook(self, root, changed, old_models)
                else:
                    hook(self, root)
        finally:
            _subtrees_cache.clear()

    def _render_model(self, doc: Document | None = None, comm: Comm | None = None) -> Model:
        if doc is None:
            doc = Document()
        if comm is None:
            comm = state._comm_manager.get_server_comm()
        model = self.get_root(doc, comm)

        if config.embed:
            embed_state(self, model, doc,
                        json=config.embed_json,
                        json_prefix=config.embed_json_prefix,
                        save_path=config.embed_save_path,
                        load_path=config.embed_load_path,
                        progress=False)
        else:
            add_to_doc(model, doc)
        return model

    def _init_params(self) -> Mapping[str, t.Any]:
        return {k: v for k, v in self.param.values().items() if v is not None}

    def _server_destroy(self, session_context: BokehSessionContext) -> None:
        """
        Server lifecycle hook triggered when session is destroyed.
        """
        doc = session_context._document
        if doc not in self._documents:
            return
        root = self._documents[doc]
        ref = root.ref['id']
        self._cleanup(root)
        self._documents.pop(doc, None)
        if ref in state._views:
            del state._views[ref]

    def __repr__(self, depth: int = 0) -> str:
        return '{cls}({params})'.format(cls=type(self).__name__,
                                        params=', '.join(param_reprs(self)))

    @property
    def mounted_documents(self) -> frozenset[Document]:
        """Live documents rendering this object, including as a child of another component.

        A mount lasts from ``get_root`` to cleanup. It does not imply that
        the component is visible or that the browser has finished rendering.
        """
        return frozenset(
            view[2] for ref in self._models if (view := self._get_live_view(ref)) is not None
        )

    def get_root(
        self, doc: Document | None = None, comm: Comm | None = None,
        preprocess: bool = True
    ) -> Model:
        """
        Returns the root model and applies pre-processing hooks

        Parameters
        ----------
        doc: bokeh.Document
          Bokeh document the bokeh model will be attached to.
        comm: pyviz_comms.Comm
          Optional pyviz_comms when working in notebook
        preprocess: boolean (default=True)
          Whether to run preprocessing hooks

        Returns
        -------
        Returns the bokeh model corresponding to this panel object
        """
        doc = create_doc_if_none_exists(doc)
        since = next(_SYNC_CLOCK)
        if self._design and (comm or (state._is_pyodide and not doc.session_context)):
            wrapper = self._design._wrapper(self)
            if wrapper is self:
                root = self._get_model(doc, comm=comm)
                if preprocess:
                    self._preprocess(root)
            else:
                root = wrapper.get_root(doc, comm, preprocess)
            root_view = wrapper
        else:
            root = self._get_model(doc, comm=comm)
            root_view = self
            if preprocess:
                self._preprocess(root)
        ref = root.ref['id']
        state._views[ref] = (root_view, root, doc, comm)
        _resync_rendered(root_view, ref, since)
        return root


class Viewable(Renderable, Layoutable, ServableMixin):
    """
    Viewable is the baseclass all visual components in the panel
    library are built on. It defines the interface for declaring any
    object that displays itself by transforming the object(s) being
    wrapped into models that can be served using bokeh's layout
    engine. The class also defines various methods that allow Viewable
    objects to be displayed in the notebook and on bokeh server.
    """

    loading = param.Boolean(doc="""
        Whether or not the Viewable is loading. If True a loading spinner
        is shown on top of the Viewable.""")

    _preprocessing_hooks: t.ClassVar[list[Callable[[Viewable, Model], None]]] = []

    def __init__(self, **params):
        hooks = params.pop('hooks', [])
        # An explicit design=None opts out of the configured design.
        explicit_none = 'design' in params and params['design'] is None
        super().__init__(**params)
        self._hooks = hooks

        if self.loading:
            self._update_loading()
        self._update_design(explicit_none)
        self._internal_callbacks.append(
            self.param.watch(self._update_design_or_loading, ['design', 'loading'])
        )

    def _update_design_or_loading(self, *events):
        for event in events:
            if event.name == 'design':
                self._update_design()
            else:
                self._update_loading()

    @staticmethod
    @functools.cache
    def _instantiate_design(design: type[Design], theme: str) -> Design:
        return design(theme=theme)

    @property
    def _design(self):
        # Without an assigned design the configuration is read when the
        # component renders, so a design a session selects after creating
        # the component still applies to it.
        design = getattr(self, '_assigned_design', None)
        if design is not None:
            return design
        document_designs = self.__dict__.get('_document_designs')
        if document_designs and (doc := state.curdoc) is not None:
            design = document_designs.get(doc)
            if design is not None:
                return design
        from .theme.native import Native
        return self._instantiate_design(config.design or Native, config.theme)

    @_design.setter
    def _design(self, design):
        self._assigned_design = design

    def _set_document_design(self, doc: Document, design: Design) -> None:
        """
        Records the design a template or parent applied to this component
        in one Document, without affecting the other Documents it is
        rendered in.
        """
        document_designs = self.__dict__.get('_document_designs')
        if document_designs is None:
            document_designs = self.__dict__.setdefault('_document_designs', weakref.WeakKeyDictionary())
        document_designs[doc] = design

    def _update_design(self, explicit=True):
        from .theme import Design, resolve_design
        from .theme.native import Native
        if isinstance(self.design, Design):
            self._design = self.design
        elif self.design is None:
            self._design = self._instantiate_design(Native, config.theme) if explicit else None
        else:
            design = resolve_design(self.design)
            self._design = self._instantiate_design(design, config.theme)

    def _update_loading(self, *_) -> None:
        if self.loading:
            start_loading_spinner(self)
        else:
            stop_loading_spinner(self)

    def _render_model(self, doc: Document | None = None, comm: Comm | None = None) -> Model:
        if doc is None:
            doc = Document()
        if comm is None:
            comm = state._comm_manager.get_server_comm()
        model = self.get_root(doc, comm)

        if self._design and self._design.theme.bokeh_theme:
            doc.theme = self._design.theme.bokeh_theme

        if config.embed:
            embed_state(self, model, doc,
                        json=config.embed_json,
                        json_prefix=config.embed_json_prefix,
                        save_path=config.embed_save_path,
                        load_path=config.embed_load_path,
                        progress=False)
        else:
            add_to_doc(model, doc)
        return model

    def _repr_mimebundle_(self, include=None, exclude=None):
        if state._is_pyodide:
            from .io.pyodide import (
                _IN_WORKER, _get_pyscript_target, render_script,
            )

            # If in pyodide and not in a worker we are probably in
            # PyScript otherwise we are probabably in JupyterLite
            if not _IN_WORKER:
                target = _get_pyscript_target()
                return {'text/html': render_script(self, target)}, {}

        loaded = panel_extension._loaded
        if not loaded and 'holoviews' in sys.modules:
            import holoviews as hv  # type: ignore
            loaded = hv.extension._loaded

        if config.comms in ('vscode', 'ipywidgets'):
            widget = ipywidget(self)
            if hasattr(widget, '_repr_mimebundle_'):
                return widget._repr_mimebundle_(include=include, exclude=exclude), {}
            plaintext = repr(widget)
            if len(plaintext) > 110:
                plaintext = plaintext[:110] + '…'
            data = {
                'text/plain': plaintext,
            }
            if widget._view_name is not None:
                data['application/vnd.jupyter.widget-view+json'] = {
                    'version_major': 2,
                    'version_minor': 0,
                    'model_id': widget._model_id
                }
            if config.comms == 'vscode':
                from IPython.display import display  # type: ignore
                display(data, raw=True)
                return {'text/html': '<div style="display: none"></div>'}, {}
            return data, {}

        if not loaded:
            self.param.warning('Displaying Panel objects in the notebook '
                               'requires the panel extension to be loaded. '
                               'Ensure you run pn.extension() before '
                               'displaying objects in the notebook.')
            return None

        if config.comms == 'colab':
            from .io.notebook import load_notebook
            load_notebook(config.inline)

        try:
            from IPython import get_ipython  # type: ignore
            assert get_ipython().kernel is not None
            state._comm_manager = JupyterCommManager
        except Exception:
            pass

        if not state._views:
            # Initialize the global Location
            from .io.location import Location
            state._location = location = Location()
        else:
            location = None

        doc = Document()
        comm = state._comm_manager.get_server_comm()

        resources = 'inline' if config.inline and not state._is_pyodide else 'cdn'
        with set_resource_mode(resources):
            model = self._render_model(doc, comm)
        if config.embed:
            return render_model(model)

        if resources == 'inline':
            # Each stylesheets update would otherwise recompute the whole
            # model graph, making the inlining quadratic in the model count
            with doc.models.freeze():
                for submodel in model.select({'type': UIElement}):
                    if not isinstance(submodel, UIElement):
                        continue
                    patch_inline_stylesheets(submodel, doc)

        bundle, meta = self._render_mimebundle(model, doc, comm, location)

        if config.console_output != 'disable' and not state._is_pyodide:
            from IPython.display import display

            ref = model.ref['id']
            handle = display(display_id=uuid.uuid4().hex)
            state._handles[ref] = (handle, [])

        return bundle, meta

    def __str__(self) -> str:
        return self.__repr__()

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def clone(self, *objects: t.Any, **params: t.Any) -> Self:
        """
        Makes a copy of the object sharing the same parameters.

        Parameters
        ----------
        params: Keyword arguments override the parameters on the clone.

        Returns
        -------
        Cloned Viewable object
        """
        if objects:
            raise TypeError(f"{type(self).__name__}.clone does not accept positional arguments.")
        inherited = get_params_to_inherit(self)
        return type(self)(**dict(inherited, **params))

    def select(
        self, selector: type | Callable[[Viewable], bool] | None = None
    ) -> list[Viewable]:
        """
        Iterates over the Viewable and any potential children in the
        applying the Selector.

        Parameters
        ----------
        selector: type or callable or None
          The selector allows selecting a subset of Viewables by
          declaring a type or callable function to filter by.

        Returns
        -------
        viewables: list(Viewable)
        """
        if (selector is None or
            (isinstance(selector, type) and isinstance(self, selector)) or
            (callable(selector) and not isinstance(selector, type) and selector(self))):
            return [self]
        else:
            return []

    def embed(
        self, max_states: int = 1000, max_opts: int = 3, json: bool = False,
        json_prefix: str = '', save_path: str = './', load_path: str | None = None,
        progress: bool = False, states={}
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
        return render_embed(
            self, max_states, max_opts, json, json_prefix, save_path,
            load_path, progress, states
        )

    def save(
        self, filename: str | os.PathLike | t.IO, title: str | None = None,
        resources: Resources | str | None = None, template: str | Template | None = None,
        template_variables: dict[str, t.Any] = {}, embed: bool = False,
        max_states: int = 1000, max_opts: int = 3, embed_json: bool = False,
        json_prefix: str='', save_path: str='./', load_path: str | None = None,
        progress: bool = True, embed_states: dict[t.Any, t.Any] = {},
        as_png: bool | None = None, favicon: str | os.PathLike | None = None, **kwargs
    ) -> None:
        """
        Saves Panel objects to file.

        Parameters
        ----------
        filename: str or file-like object
           Filename to save the plot to
        title: string
           Optional title for the plot
        resources: bokeh resources
           One of the valid bokeh.resources (e.g. CDN or INLINE)
        template:
           passed to underlying io.save
        template_variables:
           passed to underlying io.save
        embed: bool
           Whether the state space should be embedded in the saved file.
        max_states: int
           The maximum number of states to embed
        max_opts: int
           The maximum number of states for a single widget
        embed_json: boolean (default=True)
           Whether to export the data to json files
        json_prefix: str (default='')
           Prefix for the auto-generated json directory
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
        favicon: str or os.PathLike (default=None)
          Path to a local icon file (embedded as a data URI), URL, or
          data URI to use as the page favicon.
        """
        return save(
            self, filename, title, resources, template,
            template_variables, embed, max_states, max_opts,
            embed_json, json_prefix, save_path, load_path, progress,
            embed_states, as_png, favicon=favicon, **kwargs
        )

    def server_doc(
        self, doc: Document | None = None, title: str | None = None,
        location: bool | Location = True
    ) -> Document:
        """
        Returns a serveable bokeh Document with the panel attached

        Parameters
        ----------
        doc : bokeh.Document (optional)
          The bokeh Document to attach the panel to as a root,
          defaults to bokeh.io.curdoc()
        title : str
          A string title to give the Document
        location : boolean or panel.io.location.Location
          Whether to create a Location component to observe and
          set the URL location.

        Returns
        -------
        doc : bokeh.Document
          The bokeh document the panel was attached to
        """
        doc = init_doc(doc)
        if title or doc.title == 'Bokeh Application':
            title = title or 'Panel Application'
            doc.title = title

        # Set up before any model sets up a session destroy hook
        doc.on_session_destroyed(state._destroy_session)
        doc.on_session_destroyed(self._server_destroy) # type: ignore

        if self._design:
            wrapper = self._design._wrapper(self)
            if wrapper is self:
                model = self.get_root(doc)
            else:
                model = wrapper.get_root(doc)
                ref = model.ref['id']
                state._views[ref] = (wrapper, model, doc, None)
        else:
            model = self.get_root(doc)

        self._documents[doc] = model
        with doc.models.freeze():
            add_to_doc(model, doc)
            if location:
                self._add_location(doc, location, model)
            if config.notifications and doc is state.curdoc:
                notification = state._resolve_notifications()
                if notification:
                    notification_model = notification.get_root(doc)
                    notification._documents[doc] = notification_model
                    notification_model.name = 'notifications'
                    doc.add_root(notification_model)
            if config.browser_info and doc is state.curdoc:
                browser = state.browser_info
                if browser:
                    browser_model = browser._get_model(doc, model)
                    browser_model.name = 'browser_info'
                    doc.add_root(browser_model)
        return doc


class Viewer(param.Parameterized):
    """
    A baseclass for custom components that behave like a Panel object.
    By implementing __panel__ method an instance of this class will
    behave like the returned Panel component when placed in a layout,
    render itself in a notebook and provide show and servable methods.
    """

    def __panel__(self) -> Viewable:
        """
        Subclasses should return a Panel component to be rendered.
        """
        raise NotImplementedError

    def _create_view(self):
        from .pane import panel
        from .param import ParamMethod

        if hasattr(self.__panel__, "_dinfo"):
            view = ParamMethod(self.__panel__, lazy=True)
        else:
            view = panel(self.__panel__())

        return view

    def servable(
        self, title: str | None=None, location: bool | Location = True,
        area: str = 'main', target: str | None = None
    ) -> Viewable:
        return self._create_view().servable(title, location, area, target)

    servable.__doc__ = ServableMixin.servable.__doc__

    def show(
        self, title: str | None = None, port: int = 0, address: str | None = None,
        websocket_origin: str | None = None, threaded: bool = False, verbose: bool = True,
        open: bool = True, location: bool | Location = True, **kwargs
    ) -> threading.Thread | Server:
        return self._create_view().show(
            title, port, address, websocket_origin, threaded,
            verbose, open, location, **kwargs
        )

    show.__doc__ = ServableMixin.show.__doc__

    def _repr_mimebundle_(self, include=None, exclude=None):
        return self._create_view()._repr_mimebundle_(include, exclude)


class Child(param.ClassSelector):
    """
    A Parameter type that holds a single `Viewable` object.

    Given a non-`Viewable` object it will automatically promote it to a `Viewable`
    by calling the `pn.panel` utility.
    """

    @t.overload  # type: ignore
    def __init__(
        self,
        default=None, *, is_instance=True, allow_None=False, doc=None,
        label=None, precedence=None, instantiate=True, constant=False,
        readonly=False, pickle_default_value=True, per_instance=True,
        allow_refs=False, nested_refs=False
    ):
        ...

    def __init__(self, /, default=Undefined, class_=Viewable, allow_refs=False, **params):
        if isinstance(class_, type) and not issubclass(class_, Viewable):
            raise TypeError(
                f"Child.class_ must be an instance of Viewable, not {type(class_)}."
            )
        elif isinstance(class_, tuple) and not all(issubclass(it, Viewable) for it in class_):
            invalid = ' or '.join([str(type(it)) for it in class_ if issubclass(it, Viewable)])
            raise TypeError(
                f"Child.class_ must be an instance of Viewable, not {invalid}."
            )
        super().__init__(
            default=self._transform_value(default), class_=class_,
            allow_refs=allow_refs, **params
        )

    def _transform_value(self, val):
        if not isinstance(val, Viewable) and val not in (None, Undefined):
            from .pane import panel
            val = panel(val)
        return val

    @instance_descriptor
    def __set__(self, obj, val):
        super().__set__(obj, self._transform_value(val))


class Children(param.List):
    """
    A Parameter type that defines a list of ``Viewable`` objects. Given
    a non-Viewable object it will automatically promote it to a ``Viewable``
    by calling the ``panel`` utility.
    """

    def __init__(
        self,
        /,
        default: list[t.Any] = t.cast("list[t.Any]", Undefined),  # noqa: B008
        instantiate: bool = t.cast("bool", Undefined),  # noqa: B008
        bounds: tuple[int, int | None] = t.cast("tuple[int, int | None]", Undefined),
        item_type=Viewable, **params
    ):
        if isinstance(item_type, type) and not issubclass(item_type, Viewable):
            raise TypeError(
                f"Children.item_type must be an instance of Viewable, not {type(item_type)}."
            )
        elif isinstance(item_type, tuple) and not all(issubclass(it, Viewable) for it in item_type):
            invalid = ' or '.join([str(type(it)) for it in item_type if issubclass(it, Viewable)])
            raise TypeError(
                f"Children.item_type must be an instance of Viewable, not {invalid}."
            )
        elif 'item_type' in params:
            raise ValueError("Children does not support item_type, use item_type instead.")
        super().__init__(
            default=self._transform_value(default), instantiate=instantiate,
            item_type=item_type, **params
        )

    def _transform_value(self, val):
        if isinstance(val, list) and val:
            from .pane import panel
            new = []
            mutated = False
            for v in val:
                n = panel(v)
                mutated |= v is not n
                new.append(n)
            if mutated:
                val = new
        return val

    @instance_descriptor
    def __set__(self, obj, val):
        super().__set__(obj, self._transform_value(val))


class ChildDict(param.Dict):

    def __init__(
        self, /, default=Undefined, instantiate=Undefined, **params
    ):
        default = self._transform_value(default)
        super().__init__(
            default=default, instantiate=instantiate, **params
        )

    def _transform_value(self, val):
        if isinstance(val, dict) and val:
            from .pane import panel
            new = {}
            mutated = False
            for k, v in val.items():
                n = panel(v)
                mutated |= v is not n
                new[k] = n
            if mutated:
                val = new
        return val

    @instance_descriptor
    def __set__(self, obj, val):
        super().__set__(obj, self._transform_value(val))



def _is_viewable_class_selector(class_selector: param.ClassSelector) -> bool:
    if not class_selector.class_:
        return False
    if isinstance(class_selector.class_, tuple):
        return all(issubclass(cls, Viewable) for cls in class_selector.class_)
    return issubclass(class_selector.class_, Viewable)

def _is_viewable_list(param_list: param.List) -> bool:
    if not param_list.item_type:
        return False
    if isinstance(param_list.item_type, tuple):
        return all(issubclass(cls, Viewable) for cls in param_list.item_type)
    return issubclass(param_list.item_type, Viewable)


def is_viewable_param(parameter: param.Parameter) -> bool:
    """
    Determines if a parameter uniquely identifies a Viewable type.

    Parameters
    ----------
    parameter : param.Parameter
        The parameter to evaluate.

    Returns
    -------
    bool
        True if the parameter specifies a Viewable type, False otherwise.
    """
    if isinstance(parameter, (Child, Children)):
        return True
    if isinstance(parameter, param.ClassSelector) and _is_viewable_class_selector(parameter) and parameter.is_instance:
        return True
    if isinstance(parameter, param.List) and _is_viewable_list(parameter):
        return True

    return False


__all__ = (
    "Layoutable",
    "Viewable",
    "Viewer"
)
