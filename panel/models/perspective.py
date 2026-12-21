from bokeh.core.properties import (
    Any, Bool, Dict, Either, Enum, Instance, List, Null, String,
)
from bokeh.events import ModelEvent
from bokeh.models import ColumnDataSource

from ..config import config
from ..io.resources import bundled_files
from ..util import classproperty
from .layout import HTMLBox

PERSPECTIVE_THEMES = [
    'blueprint', 'botanical', 'dracula', 'eggplant', 'gruvbox', 'gruvbox-dark',
    'ledger', 'monokai', 'nord', 'phosphor', 'pro', 'pro-dark', 'solarized',
    'solarized-dark', 'vaporwave', 'velvet',
]

PERSPECTIVE_VERSION = '5.12.0'

PERSPECTIVE_CDN = f"{config.npm_cdn}/@perspective-dev"
THEME_PATH = f"@perspective-dev/viewer@{PERSPECTIVE_VERSION}/dist/css/"
THEME_URL = f"{config.npm_cdn}/{THEME_PATH}"

# themes.css carries the base styles along with every bundled theme
CSS_URLS = [f"{THEME_URL}themes.css"]

class PerspectiveClickEvent(ModelEvent):

    event_name = 'perspective-click'

    def __init__(self, model, config, column_names, row):
        self.config = config
        self.column_names = column_names
        self.row = row
        super().__init__(model=model)

    def __repr__(self):
        return (
            f'{type(self).__name__}(config={self.config}, '
            f'column_names={self.column_names}, row={self.row}'
        )

class Perspective(HTMLBox):

    aggregates = Either(Dict(String, Any), Null())

    split_by = Either(List(String), Null())

    columns = Either(List(Either(String, Null)), Null())

    columns_config = Either(Dict(String, Any), Null())

    expressions = Either(Dict(String, Any), Null())

    editable = Bool(default=True)

    filters = Either(List(Any), Null())

    plugin = String()

    plugin_config = Either(Dict(String, Any), Null, default={})

    group_by = Either(List(String), Null())

    selectable = Bool(default=True)

    settings = Bool(default=True)

    schema = Dict(String, String)

    sort = Either(List(List(String)), Null())

    source = Instance(ColumnDataSource)

    theme = Enum(*PERSPECTIVE_THEMES, default="pro")

    title = Either(String(), Null())

    __javascript_module_exports__ = ['perspective', 'perspective_viewer']

    # The cdn builds locate their wasm relative to their own url, the
    # server wasm in the sibling @perspective-dev/server package.
    __javascript_modules_raw__ = [
        f"{PERSPECTIVE_CDN}/client@{PERSPECTIVE_VERSION}/dist/cdn/perspective.js",
        f"{PERSPECTIVE_CDN}/viewer@{PERSPECTIVE_VERSION}/dist/cdn/perspective-viewer.js",
        f"{PERSPECTIVE_CDN}/viewer-datagrid@{PERSPECTIVE_VERSION}/dist/cdn/perspective-viewer-datagrid.js",
        f"{PERSPECTIVE_CDN}/viewer-charts@{PERSPECTIVE_VERSION}/dist/cdn/perspective-viewer-charts.js",
        f"{PERSPECTIVE_CDN}/client@{PERSPECTIVE_VERSION}/dist/wasm/perspective-js.wasm",
        f"{PERSPECTIVE_CDN}/client@{PERSPECTIVE_VERSION}/dist/wasm/perspective-migrate.wasm",
        f"{PERSPECTIVE_CDN}/viewer@{PERSPECTIVE_VERSION}/dist/wasm/perspective-viewer.wasm",
        f"{PERSPECTIVE_CDN}/server@{PERSPECTIVE_VERSION}/dist/wasm/perspective-server.wasm",
        f"{PERSPECTIVE_CDN}/server@{PERSPECTIVE_VERSION}/dist/wasm/perspective-server.memory64.wasm",
    ]

    @classproperty
    def __javascript_modules__(cls):
        return [js for js in bundled_files(cls, 'javascript_modules') if 'wasm' not in js]

    @classproperty
    def __js_skip__(cls):
        return {
            "customElements.get('perspective-viewer')": cls.__javascript_modules__
        }

    __css_raw__ = CSS_URLS

    @classproperty
    def __css__(cls):
        return bundled_files(cls, 'css')
