from __future__ import annotations

import typing as t

import bokeh.core.properties as bp

from bokeh.events import ModelEvent
from bokeh.model import DataModel, Model

from ..config import config
from ..io.resources import bundled_files
from ..util import classproperty
from .layout import HTMLBox


class DataEvent(ModelEvent):

    event_name = 'data_event'

    def __init__(self, model, data=None, buffers=None):
        self.data = data
        self.buffers = [memoryview(buffer).tobytes() for buffer in buffers or ()]
        super().__init__(model=model)

    def event_values(self) -> dict[str, t.Any]:
        values = dict(super().event_values(), data=self.data)
        if self.buffers:
            values['buffers'] = self.buffers
        return values


class ESMEvent(DataEvent):

    event_name = 'esm_event'


class SaveEvent(DataEvent):
    """The traits an anywidget saved together."""

    event_name = 'save_event'


class StateEvent(DataEvent):
    """Traits of an anywidget that changed together in Python."""

    event_name = 'state_event'


class ESMBundle(Model):

    files = bp.Dict(bp.String, bp.String)

    source = bp.String()


class ReactiveESM(HTMLBox):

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

    render_policy = bp.Override(default="manual") # type: ignore

    root_node = bp.Nullable(bp.String)

    use_shadow_dom = bp.Bool(True)


class AnyWidgetComponent(ReactComponent):
    """
    Renders AnyWidget esm definitions by adding a compatibility layer.
    """

    trait_prefix = bp.String()  # Added to the names the ESM uses to get those in data.
