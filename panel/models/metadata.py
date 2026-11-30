from bokeh.core.properties import (
    AnyRef, Bool, Dict, Nullable, String,
)
from bokeh.model import DataModel


class PanelMetadata(DataModel):
    """Metadata reserved for Bokeh models created by Panel."""

    extra = Dict(String, AnyRef, default={})

    link_id = Nullable(String)

    prompt = Bool(False)
