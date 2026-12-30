"""
Defines base classes for Pane components which allow wrapping a Python
object transforming it into a Bokeh model that can be rendered.
"""
from __future__ import annotations

import threading
import typing as t
import weakref

from contextlib import ExitStack, contextmanager
from functools import partial

import numpy as np
import param

from bokeh.models.layouts import (
    GridBox as _BkGridBox, TabPanel as _BkTabPanel, Tabs as _BkTabs,
)
from param.parameterized import batch_call_watchers

from .._param import Margin
from ..io.cache import _generate_hash
from ..io.document import create_doc_if_none_exists, hold, unlocked
from ..io.notebook import push
from ..io.resources import imported_stylesheet, stylesheet_scope
from ..io.state import set_curdoc, state
from ..layout.base import (
    Column, ListLike, NamedListLike, Row, _isolate_watchers,
)
from ..links import Link
from ..models import (
    ReactiveESM as _ReactiveESM, ReactiveHTML as _BkReactiveHTML,
)
from ..reactive import Reactive, drop_default_properties
from ..util import (
    _descendents, _UpdateLock, param_reprs, thread_local_flag,
)
from ..util.checks import is_dataframe, is_series
from ..util.parameters import get_params_to_inherit
from ..viewable import (
    _SYNC_CLOCK, Layoutable, ServableMixin, Viewable, Viewer, _resync_rendered,
)

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm


def panel(obj: t.Any, **kwargs) -> Viewable | ServableMixin:
    """
    Creates a displayable Panel object given any valid Python object.

    The appropriate Pane to render a specific object is determined by
    iterating over all defined Pane types and querying it's `.applies`
    method for a priority value.

    Any keyword arguments are passed down to the applicable Pane.

    Setting `loading_indicator=True` will display a loading indicator while the function is being
    evaluated.

    To lazily render components when the application loads, you may also provide a Python
    function, with or without bound parameter dependencies and set
    `defer_load=True`.

    Reference: https://panel.holoviz.org/explanation/components/components_overview.html#panes

    >>> pn.panel(some_python_object, width=500)

    Parameters
    ----------
    obj: object
       Any object to be turned into a Panel
    **kwargs: dict
       Any keyword arguments to be passed to the applicable Pane

    Returns
    -------
    layout: Viewable
       A Viewable representation of the input object
    """
    if isinstance(obj, (Viewable, ServableMixin)):
        return obj
    elif hasattr(obj, '__panel__'):
        if isinstance(obj, Viewer):
            return obj._create_view()
        if isinstance(obj, type) and issubclass(obj, Viewer):
            return panel(obj().__panel__())
        return panel(obj.__panel__())
    if kwargs.get('name', False) is None:
        kwargs.pop('name')
    pane = PaneBase.get_pane_type(obj, **kwargs)(obj, **kwargs)
    if len(pane.layout) == 1 and pane._unpack:
        return pane.layout[0]
    return pane.layout


class RerenderError(RuntimeError):
    """
    Error raised when a pane requests re-rendering during initial render.
    """

    def __init__(self, *args, layout=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.layout = layout


T = t.TypeVar('T', bound='PaneBase')


class PaneBase(Layoutable):
    """
    PaneBase represents an abstract baseclass which can be used as a
    mix-in class to define a component that mirrors the Pane API.
    This means that this component will participate in the automatic
    resolution of the appropriate pane type when Panel is asked to
    render an object of unknown type.

    The resolution of the appropriate pane type can be implemented
    using the ``applies`` method and the ``priority`` class attribute.
    The applies method should either return a boolean value indicating
    whether the pane can render the supplied object. If it can the
    priority determines which of the panes that apply will be selected.
    If the priority is None then the ``applies`` method must return
    a priority value.
    """

    default_layout = param.ClassSelector(
        default=Row, class_=(ListLike, NamedListLike), is_instance=False, doc="""
        Defines the layout the model(s) returned by the pane will
        be placed in."""
    )

    margin = Margin(default=(5, 10), doc="""
        Allows to create additional space around the component. May
        be specified as a two-tuple of the form (vertical, horizontal)
        or a four-tuple (top, right, bottom, left).""")

    object: t.Any = param.Parameter(default=None, allow_refs=True, doc="""
        The object being wrapped, which will be converted to a
        Bokeh model.""")  # type: ignore[assignment, ty:invalid-assignment]

    # When multiple Panes apply to an object, the one with the highest
    # numerical priority is selected. The default is an intermediate value.
    # If set to None, applies method will be called to get a priority
    # value for a specific object type.
    priority: t.ClassVar[float | bool | None] = 0.5

    # Whether applies requires full set of keywords
    _applies_kw: t.ClassVar[bool] = False

    _skip_layoutable: tuple[str, ...] = ('css_classes', 'margin', 'name')

    # Whether the Pane layout can be safely unpacked
    _unpack: t.ClassVar[bool] = True

    # Whether updates to object are checked with applies like the constructor does
    _validate_on_update: t.ClassVar[bool] = False

    # Whether the object is being updated in place by a ReplacementPane
    _object_changing = thread_local_flag()

    __abstract = True

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        _isolate_watchers(self)
        if not hasattr(self, '_internal_callbacks'):
            self._internal_callbacks = []
        self._check_object_type(self.object, **(params if self._applies_kw else {}))
        if self._validate_on_update:
            # Runs before every other object watcher so a rejected object is
            # never rendered; watchers of other parameters updated in the same
            # batch are skipped once it raises.
            self._internal_callbacks.append(
                self.param._watch(self._revert_invalid_object, ['object'], precedence=-1)
            )

        kwargs = {
            k: v for k, v in params.items() if k in Layoutable.param and
            k not in self._skip_layoutable
        }
        self.layout = self.default_layout(self, **kwargs)
        self._internal_callbacks.append(
            self.param.watch(self._sync_layoutable, list(Layoutable.param))
        )
        # The layout was constructed from the same parameters, so the sync
        # only changes it when margins pad the width or height, when refs
        # were resolved into the pane or when the class defaults differ.
        if ('refs' in params or
            (self.margin and (self.width is not None or self.height is not None)) or
            self._layout_defaults_differ(type(self.layout))):
            self._sync_layoutable()

    @classmethod
    def _layout_defaults_differ(cls, layout_type: type[Layoutable]) -> bool:
        cache = cls.__dict__.get('_layout_defaults_cache')
        if cache is None:
            cache = {}
            cls._layout_defaults_cache = cache
        differ = cache.get(layout_type)
        if differ is None:
            sizing_mode = cls.param.sizing_mode
            differ = cache[layout_type] = (
                sizing_mode.constant or sizing_mode.readonly or any(
                    cls.param[p].default != layout_type.param[p].default
                    for p in Layoutable.param if p not in cls._skip_layoutable
                )
            )
        return differ

    def _validate_ref(self, pname, value):
        super()._validate_ref(pname, value)
        if pname == 'object' and not self._applies_kw:
            applies = self.applies(value)
            if isinstance(applies, bool) and not applies:
                raise RuntimeError('Value is not valid.')

    def _sync_layoutable(self, *events: param.parameterized.Event):
        included = set(Layoutable.param) - set(self._skip_layoutable)
        if events:
            kwargs = {
                event.name: event.new for event in events if event.name in included
            }
        else:
            kwargs = {
                p: getattr(self, p) for p in self.param if p in included
            }
        if self.margin:
            margin = self.margin
            if isinstance(margin, tuple):
                if len(margin) == 2:
                    t = b = margin[0]
                    r = l = margin[1]
                else:
                    t, r, b, l = margin
            else:
                t = r = b = l = margin
            if kwargs.get('width') is not None:
                kwargs['width'] = kwargs['width'] + l + r
            if kwargs.get('height') is not None:
                kwargs['height'] = kwargs['height'] + t + b
        old_values = {p: getattr(self.layout, p) for p in self.layout.param}
        self.layout.param.update({k: v for k, v in kwargs.items() if v != old_values[k]})

    def _check_object_type(self, obj: t.Any, **kwargs) -> None:
        if obj is None:
            return
        applies = self.applies(obj, **kwargs)
        if isinstance(applies, bool) and not applies:
            self._type_error(obj)

    def _revert_invalid_object(self, event: param.parameterized.Event) -> None:
        try:
            self._check_object_type(event.new)
        except ValueError:
            with param.parameterized.discard_events(self):
                self.object = event.old
            raise

    def _type_error(self, object):
        raise ValueError(f"{type(self).__name__} pane does not support objects of type '{type(object).__name__}'.")

    def __repr__(self, depth: int = 0) -> str:
        cls = type(self).__name__
        params = param_reprs(self, ['object'])
        obj = 'None' if self.object is None else type(self.object).__name__
        template = '{cls}({obj}, {params})' if params else '{cls}({obj})'
        return template.format(cls=cls, params=', '.join(params), obj=obj)

    def __getitem__(self, index: int | str) -> Viewable:
        """
        Allows pane objects to behave like the underlying layout
        """
        return self.layout[index]

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        """
        Returns boolean or float indicating whether the Pane
        can render the object.

        If the priority of the pane is set to
        `None`, this method may also be used to define a float priority
        depending on the object being rendered.
        """
        return None

    @t.overload
    @classmethod
    def get_pane_type(cls, obj: Viewable, **kwargs: t.Any) -> type[Viewable]: ...

    @t.overload
    @classmethod
    def get_pane_type(cls, obj: t.Any, **kwargs: t.Any) -> type[PaneBase]: ...

    @classmethod
    def get_pane_type(cls, obj: t.Any, **kwargs: t.Any) -> type[Viewable] | type[PaneBase]:
        """
        Returns the applicable Pane type given an object by resolving
        the precedence of all types whose applies method declares that
        the object is supported.

        Parameters
        ----------
        obj (object): The object type to return a Pane type for

        Returns
        -------
        The applicable Pane type with the highest precedence.
        """
        if isinstance(obj, Viewable):
            return type(obj)
        panes, static, dynamic = cls._dispatch_order()
        candidates = list(static)
        for idx in dynamic:
            p = panes[idx]
            try:
                priority = p.applies(obj, **(kwargs if p._applies_kw else {}))
            except Exception:
                priority = False
            if isinstance(priority, bool) and priority:
                raise ValueError('If a Pane declares no priority '
                                 'the applies method should return a '
                                 'priority value specific to the '
                                 f'object type or False, but the {p.__name__} pane '
                                 'declares no priority.')
            elif priority is None or priority is False:
                continue
            candidates.append((priority, idx))
        if dynamic:
            candidates.sort(reverse=True)
        for _, idx in candidates:
            pane_type = panes[idx]
            if idx in dynamic:
                return pane_type
            try:
                applies = pane_type.applies(obj, **(kwargs if pane_type._applies_kw else {}))
            except Exception:
                applies = False
            if applies:
                return pane_type
        raise TypeError(f'{type(obj).__name__} type could not be rendered.')

    # Resolved dispatch order: weak references to the concrete panes in
    # _descendents order, the (priority, index) of the panes with a static
    # priority sorted highest first and the indices of the panes with a
    # dynamic priority. Rebuilt when the set of pane classes changes;
    # a priority reassigned on an existing class is not picked up.
    _dispatch_cache: t.ClassVar[
        tuple[list[weakref.ReferenceType[type]], list[tuple[float, int]], list[int]] | None
    ] = None

    @classmethod
    def _dispatch_order(cls) -> tuple[list[type[PaneBase]], list[tuple[float, int]], list[int]]:
        panes = t.cast('list[type[PaneBase]]', _descendents(PaneBase, concrete=True))
        cache = PaneBase._dispatch_cache
        if (cache is None or len(cache[0]) != len(panes) or
            any(ref() is not p for ref, p in zip(cache[0], panes, strict=True))):
            static, dynamic = [], []
            for idx, p in enumerate(panes):
                if p.priority is None:
                    dynamic.append(idx)
                else:
                    static.append((p.priority, idx))
            # Ties keep the reversed _descendents order, matching the
            # reversed stable sort this replaces.
            static.sort(reverse=True)
            cache = ([weakref.ref(p) for p in panes], static, dynamic)
            PaneBase._dispatch_cache = cache
        return panes, cache[1], cache[2]


class Pane(PaneBase, Reactive):
    """
    Pane is the abstract baseclass for all atomic displayable units
    in the Panel library.

    Panes defines an extensible interface for wrapping arbitrary
    objects and transforming them into renderable components.

    Panes are reactive in the sense that when the object they are
    wrapping is replaced or modified the UI will reflect the updated
    object.
    """

    # Declares whether Pane supports updates to the Bokeh model
    _updates: t.ClassVar[bool] = False

    # Mapping from parameter name to bokeh model property name
    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'default_layout': None, 'loading': None
    }

    # List of parameters that trigger a rerender of the Bokeh model
    _rerender_params: t.ClassVar[list[str]] = ['object']

    __abstract = True

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        self._internal_callbacks.append(
            self.param.watch(self._update_pane, self._rerender_params)
        )

    #----------------------------------------------------------------
    # Callback API
    #----------------------------------------------------------------

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        return tuple(
            self._property_mapping.get(p, p) for p in self.param
            if p not in PaneBase.param and self._property_mapping.get(p, p) is not None
        )

    @property
    def _linkable_params(self) -> list[str]:
        return [
            p for p in self._synced_params
            if self._property_mapping.get(p, False) is not None
            and p not in ('design', 'stylesheets')
        ]

    @property
    def _synced_params(self) -> list[str]:
        ignored_params = [
            'name', 'default_layout', 'loading'
        ] + self._rerender_params
        return [p for p in self.param if p not in ignored_params and not p.startswith('_')]

    def _param_change(self, *events: param.parameterized.Event) -> None:
        if self._object_changing:
            return
        super()._param_change(*events)

    @staticmethod
    def _replace_model(parent: Model, old_model: Model, new_model: Model) -> bool:
        """
        Replaces the old model with the new model in the parent model,
        returning whether the old model was found.
        """
        if isinstance(parent, _BkGridBox):
            for i, child in enumerate(parent.children):  # type: ignore
                if child[0] is old_model:
                    parent.children[i] = (new_model,) + child[1:]  # type: ignore
                    return True
        elif isinstance(parent, _BkReactiveHTML):
            for node, children in parent.children.items():
                if old_model in children:
                    new_models = list(children)
                    new_models[children.index(old_model)] = new_model
                    parent.children[node] = new_models  # type: ignore
                    return True
        elif isinstance(parent, _BkTabs):
            tabs = t.cast('list[_BkTabPanel]', parent.tabs)
            for i, tab in enumerate(tabs):
                if tab.child is old_model:
                    props = dict(tab.properties_with_values(), child=new_model)
                    parent.tabs[i] = _BkTabPanel(**props)  # type: ignore
                    return True
        elif isinstance(parent, _ReactiveESM):
            for child_prop in parent.children:
                try:
                    values = getattr(parent.data, child_prop)
                except AttributeError:
                    # Skip child properties that are not present on parent.data
                    continue
                if isinstance(values, list) and old_model in values:
                    new_values = list(values)
                    new_values[values.index(old_model)] = new_model
                    setattr(parent.data, child_prop, new_values)
                    return True
                elif old_model is values:
                    setattr(parent.data, child_prop, new_model)
                    return True
        elif old_model in parent.children:
            parent.children[parent.children.index(old_model)] = new_model
            return True
        return False

    def _update_object(
        self, ref: str, doc: Document, root: Model, parent: Model, comm: Comm | None
    ) -> None:
        entry = self._models.get(ref)
        if entry is None or self._get_live_view(ref) is None:
            return
        old_model = entry[0]
        if self._updates:
            self._update(ref, old_model)
            return

        new_model = self._get_model(doc, root, parent, comm)

        current = self._get_live_view(ref)
        if current is None:
            self._cleanup(root)
            return

        # Ensure we also update any fake root referencing the object
        view = current[0]
        for fake_ref in state._fake_roots.copy():
            fake = self._get_live_view(fake_ref)
            if fake is None or fake[2] is not doc:
                continue
            alias = self._models.get(fake_ref)
            if alias is None or alias[0] is not old_model:
                continue
            self._models[fake_ref] = (new_model, alias[1])
            if hasattr(self, '_plots') and fake_ref in self._plots:
                if (plot := self._plots.get(ref)) is not None:
                    self._plots[fake_ref] = plot
            view, root = fake[:2]
            break

        # The model may be shared by multiple parents in the same root
        parents: list[Model] = []
        for p in self._model_parents.get(ref) or [parent]:
            if p is not None and not any(p is q for q in parents):
                parents.append(p)
        replaced = [p for p in parents if self._replace_model(p, old_model, new_model)]
        if not replaced:
            self.param.warning(
                f'{type(self).__name__} pane model {old_model!r} could not be '
                f'replaced with new model {new_model!r}, ensure that the parent '
                'is not modified at the same time the panel is being updated.'
            )
            return

        layout_parent = self.layout._models.get(ref, [None])[0]
        if any(p is layout_parent for p in replaced):
            layout_parent.update(**self.layout._compute_sizing_mode(
                layout_parent.children,
                dict(
                    sizing_mode=self.layout.sizing_mode,
                    styles=self.layout.styles,
                    width=self.layout.width,
                    min_width=self.layout.min_width,
                    margin=self.layout.margin
                )
            ))

        view._preprocess(root, self)

    def _update_document(self, doc: Document, callback: Callable[[], None]) -> None:
        """
        Applies a change to a Document the pane is rendered in. Another
        session's Document may only be changed while its lock is held,
        so unless the calling context holds it the change is scheduled.
        """
        if not doc.session_context or state._unblocked(doc):
            callback()
        else:
            with set_curdoc(doc):
                state.execute(callback, schedule=True)

    def _update_pane(self, *events) -> None:
        self._stamp_sync(events)
        for ref in self._models.copy():
            self._apply_object_update(ref)

    def _apply_object_update(self, ref: str) -> None:
        view = self._get_live_view(ref)
        rendered = self._models.get(ref)
        if view is None or rendered is None or ref in state._fake_roots:
            return
        _, parent = rendered
        _, root, doc, comm = view
        if comm or state._unblocked(doc) or not doc.session_context:
            with unlocked():
                self._update_object(ref, doc, root, parent, comm)
            if comm and 'embedded' not in root.tags:
                push(doc, comm)
        else:
            cb = partial(self._update_object, ref, doc, root, parent, comm)
            with set_curdoc(doc):
                state.execute(cb, schedule=True)

    def _resync(self, ref: str, since: int) -> None:
        versions = self._sync_versions
        ident = threading.get_ident()
        stamps = [versions.get(p) for p in self._rerender_params] if versions else []
        if any(stamp and stamp[0] > since and stamp[1] != ident for stamp in stamps):
            self._apply_object_update(ref)
        super()._resync(ref, since)

    def _update(self, ref: str, model: Model) -> None:
        """
        If _updates=True this method is used to update an existing
        Bokeh model instead of replacing the model entirely. The
        supplied model should be updated with the current state.
        """
        raise NotImplementedError

    def _get_root_model(
        self, doc: Document, comm: Comm | None = None,
        preprocess: bool = True
    ) -> tuple[Viewable, Model]:
        if self._updates:
            root = self._get_model(doc, comm=comm)
            root_view = self
        else:
            root = self.layout._get_model(doc, comm=comm)
            root_view = self.layout
        if preprocess:
            self._preprocess(root)
        return root_view, root

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def clone(self: T, object: t.Any | None = None, **params) -> T:
        """
        Makes a copy of the Pane sharing the same parameters.

        Parameters
        ----------
        object: Optional new object to render
        params: Keyword arguments override the parameters on the clone.

        Returns
        -------
        Cloned Pane object
        """
        inherited = get_params_to_inherit(self)
        params = dict(inherited, **params)
        old_object = params.pop('object', None)
        if object is None:
            object = old_object
        return type(self)(object, **params)

    def get_root(
        self, doc: Document | None = None, comm: Comm | None = None,
        preprocess: bool = True
    ) -> Model:
        """
        Returns the root model and applies pre-processing hooks

        Parameters
        ----------
        doc: bokeh.document.Document
          Optional Bokeh document the bokeh model will be attached to.
        comm: pyviz_comms.Comm
          Optional pyviz_comms when working in notebook
        preprocess: bool (default=True)
          Whether to run preprocessing hooks

        Returns
        -------
        Returns the bokeh model corresponding to this panel object
        """
        doc = create_doc_if_none_exists(doc)
        since = next(_SYNC_CLOCK)
        if self._design and comm:
            wrapper = self._design._wrapper(self)
            if wrapper is self:
                root_view, root = self._get_root_model(doc, comm, preprocess)
            else:
                root_view = wrapper
                root = wrapper.get_root(doc, comm, preprocess)
        else:
            root_view, root = self._get_root_model(doc, comm, preprocess)
        ref = root.ref['id']
        state._views[ref] = (root_view, root, doc, comm)
        _resync_rendered(root_view, ref, since)
        return root


class ModelPane(Pane):
    """
    ModelPane provides a baseclass that allows quickly wrapping a
    Bokeh model and translating parameters defined on the class
    with properties defined on the model.

    In simple cases subclasses only have to define the Bokeh model to
    render to and the `_transform_object` method which transforms the
    Python object being wrapped into properties that the
    `bokeh.model.Model` can consume.
    """

    _bokeh_model: t.ClassVar[type[Model] | None] = None

    __abstract = True

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if self._bokeh_model is None:
            raise NotImplementedError(
                f'Pane {type(self).__name__} did not define a _bokeh_model'
            )
        properties = drop_default_properties(self._bokeh_model, self._get_properties(doc))
        model = self._bokeh_model(**properties)
        if root is None:
            root = model
        self._models[root.ref['id']] = (model, parent)
        self._link_props(model, self._linked_properties, doc, root, comm)
        return model

    def _update(self, ref: str, model: Model) -> None:
        model.update(**self._get_rerender_properties(model.document))

    def _get_rerender_properties(self, doc: Document | None) -> dict[str, t.Any]:
        """
        Computes the properties derived from the ``_rerender_params``,
        the only parameters that can have changed when an existing
        model is updated in place since all others are synced directly.
        Recomputing every property here would also allocate fresh
        stylesheet models on each update.
        """
        params = {}
        for p in self._rerender_params:
            v = getattr(self, p)
            if v is not None or p == 'object':
                params[p] = v
        with stylesheet_scope(doc):
            properties = self._process_param_change(params)
        self._resolve_stylesheets(properties, doc)
        return properties

    def _init_params(self) -> dict[str, t.Any]:
        params = {}
        for p in self.param:
            if p in ('name', 'default_layout'):
                continue
            v = getattr(self, p)
            if v is not None:
                params[p] = v
        params['object'] = self.object
        return params

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        return dict(object=obj)

    def _process_param_change(self, params):
        if 'object' in params:
            params.update(self._transform_object(params.pop('object')))
        if self._bokeh_model is not None and 'stylesheets' in params:
            css = getattr(self._bokeh_model, '__css__', [])
            params['stylesheets'] = [
                imported_stylesheet(ss) for ss in css if ss
            ] + params['stylesheets']
        return super()._process_param_change(params)


class ReplacementPane(Pane):
    """
    ReplacementPane provides a baseclass for dynamic components that
    may have to dynamically update or switch out their contents, e.g.
    a dynamic callback that may return different objects to be rendered.

    When the pane updates it either entirely replaces the underlying
    `bokeh.model.Model`, by creating an internal layout to replace the
    children on, or updates the existing model in place.
    """

    inplace = param.Boolean(default=False, doc="""
        Whether to update the object inplace.""")

    object = param.Parameter(default=None, allow_refs=False, doc="""
        The object being wrapped, which will be converted to a
        Bokeh model.""")

    _pane = param.ClassSelector(class_=Viewable, allow_refs=False)

    _ignored_refs: t.ClassVar[tuple[str,...]] = ('object',)

    _linked_properties: tuple[str,...] = ()

    _rename: t.ClassVar[Mapping[str, str | None]] = {'_pane': None, 'inplace': None}

    _updates: t.ClassVar[bool] = True

    __abstract = True

    def __init__(self, object: t.Any=None, **params):
        self._kwargs =  {p: params.pop(p) for p in list(params)
                         if p not in self.param}
        # Keep _pane and _internal consistent when deciding whether to reuse a pane.
        # Take this lock before the inner layout's mutation lock, never the reverse.
        self._update_lock = _UpdateLock()
        super().__init__(object, **params)
        self._run = 0
        self._internal = True
        self._layout_overrides: set[str] = {
            p for p in self._explicit_layout_params
            if p not in ('design', 'name')
        }
        # The placeholder pane is created on demand (see _init_placeholder)
        # since most panes replace it with the real content immediately.
        self._inner_layout = Column(**{k: v for k, v in params.items() if k in Column.param})
        self._internal_callbacks.append(
            self.param.watch(self._update_inner_layout, list(Layoutable.param))
        )

    @property
    def current_pane(self) -> Viewable | None:
        """
        The pane currently rendered by this ReplacementPane (read-only).
        Reading it does not re-evaluate the underlying object.
        """
        return self._pane

    @contextmanager
    def _publish(self) -> Iterator[ExitStack]:
        # A watcher may synchronously update another pane which updates this one.
        with ExitStack() as stack, self._update_lock:
            stack.enter_context(batch_call_watchers(self._inner_layout))
            stack.enter_context(batch_call_watchers(self))
            yield stack

    def _init_placeholder(self) -> None:
        if self._pane is not None:
            return
        placeholder = panel(None)
        with self._publish():
            if self._pane is None:
                self._pane = placeholder
                self._inner_layout[:] = [placeholder]

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if root:
            ref = root.ref['id']
            if ref in self._models:
                self._cleanup(root)
        self._init_placeholder()
        model = self._inner_layout._get_model(doc, root, parent, comm)
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        return model

    @param.depends('_pane', '_pane.sizing_mode', '_pane.width_policy', '_pane.height_policy', watch=True)
    def _sync_layout(self):
        if not hasattr(self, '_inner_layout') or self._pane is None or getattr(self._pane, '_object_changing', False):
            return
        self._inner_layout.param.update({
            p: getattr(self._pane, p) for p in ('sizing_mode', 'width_policy', 'height_policy')
        })

    def _update_inner_layout(self, *events):
        self._init_placeholder()
        updates = {}
        for event in events:
            if event.name not in ('design', 'name'):
                if (
                    event.new == self.param[event.name].default
                    and event.name not in ('visible', 'css_classes')
                ):
                    self._layout_overrides.discard(event.name)
                else:
                    self._layout_overrides.add(event.name)
            value = event.new
            if event.name in ('css_classes', 'stylesheets'):
                value = [
                    v for v in getattr(self._pane, event.name)
                    if v not in event.old
                ] + event.new
            updates[event.name] = value
        self._pane.param.update(updates)

    @staticmethod
    def _defer_watchers(stack: ExitStack, child: t.Any) -> None:
        # On Param 2.5 a second thread can start a batch before this one flushes.
        if isinstance(getattr(child._param__private, 'parameters_state', None), dict):
            _isolate_watchers(child)
        stack.enter_context(batch_call_watchers(child))

    @classmethod
    def _recursive_update(cls, old: Reactive, new: Reactive, stack: ExitStack | None = None):
        """
        Recursively descends through Panel layouts and diffs their
        contents updating only changed parameters ensuring we don't
        have to trigger a full re-render of the entire component.

        Parameters
        ----------
        old: Reactive
          The Reactive component being updated or replaced.
        new: Reactive
          The new Reactive component that the old one is being updated
          or replaced with.
        """
        if stack is not None:
            if isinstance(old, PaneBase):
                stack.callback(setattr, old, '_object_changing', old._object_changing)
            cls._defer_watchers(stack, old)
        ignored: tuple[str, ...] = ('name',)
        if isinstance(old, ListLike) and isinstance(new, ListLike):
            if len(old) == len(new):
                for i, (sub_old, sub_new) in enumerate(zip(old, new, strict=True)):
                    if type(sub_old) is not type(sub_new):
                        old[i] = sub_new
                        continue
                    if isinstance(new, NamedListLike):
                        old._names[i] = new._names[i]
                    if isinstance(sub_old, Reactive) and isinstance(sub_new, Reactive):
                        cls._recursive_update(sub_old, sub_new, stack)
                ignored += ('objects',)
        new_params = {}
        for p in new.param:
            if p in ignored:
                continue

            p_new = getattr(new, p)
            p_old = getattr(old, p)
            if p_new is p_old:
                continue
            try:
                equal = p_new == p_old
                if is_dataframe(equal) or is_series(equal) or isinstance(equal, np.ndarray):
                    equal = equal.all()
                equal = bool(equal)
            except Exception:
                try:
                    equal = _generate_hash(p_new) == _generate_hash(p_old)
                except Exception:
                    equal = False
            if not equal:
                new_params[p] = p_new
        if isinstance(old, PaneBase):
            changing = any(p in old._rerender_params for p in new_params)
            old._object_changing = changing
            try:
                with param.edit_constant(old):
                    old.param.update(**new_params)
            finally:
                if stack is None:
                    old._object_changing = False
        else:
            with param.edit_constant(old):
                old.param.update(**new_params)

    @staticmethod
    def _is_internal(pane: Viewable | ServableMixin, obj: t.Any) -> bool:
        return pane is not obj and not hasattr(obj, '__panel__')

    @classmethod
    def _prepare_update(cls, object: t.Any, old_object: t.Any, was_internal: bool, inplace: bool=False, **kwargs):
        pane_type = cls.get_pane_type(object)
        if old_object is None and pane_type is cls.get_pane_type(None):
            # The placeholder would have been updated without forwarding kwargs.
            pane = panel(object)
            return pane, cls._is_internal(pane, object)
        try:
            links = Link.registry.get(object)
        except TypeError:
            links = []
        custom_watchers = []
        if isinstance(object, Reactive):
            watchers = [
                w for pwatchers in object.param.watchers.values()
                for awatchers in pwatchers.values() for w in awatchers
            ]
            custom_watchers = [
                wfn for wfn in watchers if wfn not in object._internal_callbacks and
                not hasattr(wfn.fn, '_watcher_name')
            ]

        if type(old_object) is pane_type and ((not links and not custom_watchers and was_internal) or inplace):
            return None, was_internal
        pane_params = {k: v for k, v in kwargs.items() if k in pane_type.param}
        pane = panel(object, **pane_params)
        return pane, cls._is_internal(pane, object)

    @classmethod
    def _update_inplace(cls, object: t.Any, old_object: t.Any, stack: ExitStack | None = None):
        if isinstance(object, ListLike) and isinstance(old_object, ListLike):
            if stack is not None:
                cls._defer_watchers(stack, old_object)
            old_panel = old_object
            old_items = old_panel.objects
            new_items = object.objects
            if len(old_items) == len(new_items):
                for i, (old, new) in enumerate(zip(old_items, new_items, strict=True)):
                    if type(old) is not type(new):
                        t.cast('t.Any', old_panel)[i] = new
                        continue
                    cls._recursive_update(old, new, stack)
            elif isinstance(object, Reactive):
                cls._recursive_update(t.cast('Reactive', old_object), object, stack)
        elif isinstance(object, Reactive):
            cls._recursive_update(t.cast('Reactive', old_object), object, stack)
        elif old_object.object is not object:
            if stack is not None:
                cls._defer_watchers(stack, old_object)
            # See https://github.com/holoviz/param/pull/901
            old_object.object = object

    @classmethod
    def _update_from_object(cls, object: t.Any, old_object: t.Any, was_internal: bool, inplace: bool=False, **kwargs):
        pane, internal = cls._prepare_update(object, old_object, was_internal, inplace, **kwargs)
        if pane is None:
            cls._update_inplace(object, old_object)
        return pane, internal

    def _update_inner(self, new_object: t.Any, run: int | None = None) -> None:
        kwargs = {
            p: getattr(self, p) for p in self.param
            if p not in Layoutable.param or p in ('design', 'name') or p in self._layout_overrides
        }
        kwargs.update(self._kwargs)
        del kwargs['object']
        # Forwarding an unset design would opt the inner pane out of the
        # configured design, so only an explicit opt-out is forwarded.
        if self.design is None and getattr(self, '_assigned_design', None) is None:
            del kwargs['design']
        with self._update_lock:
            if run is None:
                self._run += 1
                run = self._run
            elif run != self._run:
                return
            # An append generator clears the layout before its first yield.
            old_pane = self._pane if self._inner_layout else None
            was_internal = self._internal
        with hold():
            # Pane selection and construction can themselves start another update.
            new_pane, internal = self._prepare_update(new_object, old_pane, was_internal, **kwargs)
            with self._publish() as stack:
                if run != self._run:
                    return
                if new_pane is None:
                    self._update_inplace(new_object, old_pane, stack)
                else:
                    self._pane = new_pane
                    self._internal = internal
                    self._inner_layout[:] = [new_pane]

    def clone(self: T, object: t.Any | None = None, **params) -> T:
        inherited = {
            k: v for k, v in get_params_to_inherit(self).items()
            if k not in Layoutable.param or k == 'design'
        }
        for k in self._layout_overrides:
            v = getattr(self, k)
            inherited[k] = list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v
        inherited.update(self._kwargs)
        params = dict(inherited, **params)
        old_object = params.pop('object', None)
        if object is None:
            object = old_object
        return type(self)(object, **params)

    def _cleanup(self, root: Model | None = None) -> None:
        self._inner_layout._cleanup(root)
        super()._cleanup(root)

    #----------------------------------------------------------------
    # Developer API
    #----------------------------------------------------------------

    def _update_pane(self, *events) -> None:
        """
        Updating of the object should be handled manually.
        """

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def select(self, selector: type | Callable | None = None) -> list[Viewable]:
        """
        Iterates over the Viewable and any potential children in the
        applying the Selector.

        Parameters
        ----------
        selector: (type | callable | None)
          The selector allows selecting a subset of Viewables by
          declaring a type or callable function to filter by.

        Returns
        -------
        viewables: list(Viewable)
        """
        selected = super().select(selector)
        selected += self._inner_layout.select(selector)
        return selected
