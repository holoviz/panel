from __future__ import annotations

import typing as t

import bokeh.core.properties as bp

from bokeh.events import ModelEvent
from bokeh.model import DataModel, Model

from ..config import config
from ..io.model import _themed_values
from ..io.resources import bundled_files
from ..util import classproperty
from .layout import HTMLBox


class DataEvent(ModelEvent):

    event_name = 'data_event'

    def __init__(self, model, data=None):
        self.data = data
        super().__init__(model=model)

    def event_values(self) -> dict[str, t.Any]:
        return dict(super().event_values(), data=self.data)


class ESMEvent(DataEvent):

    event_name = 'esm_event'


class ESMBundle(Model):

    files = bp.Dict(bp.String, bp.String)

    source = bp.String()


class _PendingCallbacks:
    """Flush a render batch if an extension uses a child before its parent returns."""

    def __init__(self, name: str):
        self.name = name

    def __get__(self, obj, owner):
        if obj is None:
            return self
        batch = obj.__dict__.get('_pending_subscriptions')
        if batch is not None:
            batch.register()
        # Another thread may have registered the batch since the lookup started.
        try:
            return obj.__dict__[self.name]
        except KeyError:
            raise AttributeError(self.name) from None


class ReactiveESM(HTMLBox):

    _event_callbacks = _PendingCallbacks('_event_callbacks')

    _data_aliases = bp.List(bp.Either(bp.String, bp.Tuple(bp.String, bp.String)))

    _defs = bp.List(bp.Any)

    css_bundle = bp.Nullable(bp.String)

    bundle = bp.Nullable(bp.String)

    class_name = bp.String()

    children = bp.List(bp.String)

    data = bp.Instance(DataModel)

    dev = bp.Bool(False)

    esm = bp.Either(bp.String, bp.Instance(ESMBundle), default="")

    events = bp.List(bp.String)

    importmap = bp.Dict(bp.String, bp.Either(
        bp.Dict(bp.String, bp.String),
        bp.Dict(bp.String, bp.Dict(bp.String, bp.String))
    ))

    render_policy = bp.Enum('manual', 'children', default="children")

    __javascript_raw__ = [
        f"{config.npm_cdn}/es-module-shims@^1.10.0/dist/es-module-shims.min.js"
    ]

    if not t.TYPE_CHECKING:
        # Only instances declaring aliases expose extra attributes.
        def __getattr__(self, name: str) -> t.Any:
            if not name.startswith('_') and name in self._data_aliases:
                return getattr(self.data, name)
            return super().__getattr__(name)

    themed_values = _themed_values

    def js_on_change(self, event, *callbacks):
        aliases = (a if isinstance(a, str) else a[0] for a in self._data_aliases)
        if event in aliases and event not in self.properties():
            event = f'change:{event}'
        super().js_on_change(event, *callbacks)

    @classproperty
    def __javascript__(cls):
        return bundled_files(cls)


class ReactComponent(ReactiveESM):
    """
    Renders jsx/tsx based ESM bundles using React.
    """

    hosted = bp.Bool(False)

    render_policy = bp.Override(default="manual") # type: ignore

    root_node = bp.Nullable(bp.String)

    use_shadow_dom = bp.Bool(True)


class AnyWidgetComponent(ReactComponent):
    """
    Renders AnyWidget esm definitions by adding a compatibility layer.
    """
