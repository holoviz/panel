"""
Implementation of the Tabulator model.

See http://tabulator.info/
"""
from bokeh.core.properties import (
    Any, Bool, Dict, Either, Enum, Instance, Int, List, Nullable, String,
)
from bokeh.events import ModelEvent
from bokeh.model import Model
from bokeh.models import ColumnDataSource, LayoutDOM

from ..config import config
from ..io.resources import bundled_files
from ..util import classproperty
from .layout import HTMLBox

# Recheck private Page module access in tabulator.ts on upgrade, especially
# setRowCount, pageSizeSelector, setRemotePage and setPageSize.
TABULATOR_VERSION = "6.7.1"

JS_SRC = f"{config.npm_cdn}/tabulator-tables@{TABULATOR_VERSION}/dist/js/tabulator.min.js"
MOMENT_SRC = f"{config.npm_cdn}/luxon/build/global/luxon.min.js"

THEME_PATH = f"tabulator-tables@{TABULATOR_VERSION}/dist/css/"
THEME_URL = f"{config.npm_cdn}/{THEME_PATH}"
TABULATOR_THEMES = [
    'default', 'site', 'simple', 'midnight', 'modern', 'bootstrap',
    'bootstrap4', 'bootstrap4', 'bootstrap5', 'materialize', 'bulma',
    'semantic-ui'
]
# Theme names were renamed in Tabulator 5.0.
_TABULATOR_THEMES_MAPPING = {
    'bootstrap': 'bootstrap3',
    'semantic-ui': 'semanticui',
}

class TableEditEvent(ModelEvent):
    """
    Event passed to `Tabulator.on_edit` callbacks when a cell is edited.

    Attributes
    ----------
    column : str
        The name of the edited column.
    row : int
        The integer position of the row in `Tabulator.value`, regardless
        of sorting, filtering and pagination, i.e. `value.iloc[row]`.
    index : Any
        The index label of the row, i.e. `value.loc[index]`. None if the
        DataFrame has no index, e.g. for Polars.
    value : Any
        The new value of the cell.
    old : Any
        The value of the cell before the edit.
    """

    event_name = 'table-edit'

    def __init__(self, model, column, row, value=None, old=None, index=None):
        self.column = column
        self.row = row
        self.index = index
        self.value = value
        self.old = old
        super().__init__(model=model)

    def __repr__(self):
        return (
            f'{type(self).__name__}(column={self.column}, row={self.row}, '
            f'index={self.index}, value={self.value}, old={self.old})'
        )

class SelectionEvent(ModelEvent):

    event_name = 'selection-change'

    def __init__(self, model, indices, selected, flush):
        """ Selection Event

        Parameters
        ----------
        model : ModelEvent
            An event send when a selection is changed on the frontend.
        indices : list[int]
            A list of changed indices selected/deselected rows.
        selected : bool
            If true the rows were selected, if false they were deselected.
        flush : bool
            Whether the current selection should be emptied before adding the new indices.
        """
        self.indices = indices
        self.selected = selected
        self.flush = flush
        super().__init__(model=model)

    def __repr__(self):
        return (
            f'{type(self).__name__}(indices={self.indices}, selected={self.selected}, flush={self.flush})'
        )


class CellClickEvent(ModelEvent):
    """
    Event passed to `Tabulator.on_click` callbacks when a cell is clicked.

    Attributes
    ----------
    column : str
        The name of the clicked column.
    row : int
        The integer position of the row in `Tabulator.value`, regardless
        of sorting, filtering and pagination, i.e. `value.iloc[row]`.
    index : Any
        The index label of the row, i.e. `value.loc[index]`. None if the
        DataFrame has no index, e.g. for Polars.
    value : Any
        The value of the cell, None for button columns.
    """

    event_name = 'cell-click'

    def __init__(self, model, column, row, value=None, index=None):
        self.column = column
        self.row = row
        self.index = index
        self.value = value
        super().__init__(model=model)

    def __repr__(self):
        return (
            f'{type(self).__name__}(column={self.column}, row={self.row}, '
            f'index={self.index}, value={self.value})'
        )


CSS_URLS = []
for theme in TABULATOR_THEMES:
    if theme == 'default':
        _theme_file = 'tabulator.min.css'
    else:
        theme = _TABULATOR_THEMES_MAPPING.get(theme, theme)
        _theme_file = f'tabulator_{theme}.min.css'
    CSS_URLS.append(f'{THEME_URL}{_theme_file}')


class TabulatorColumn(Model):
    """
    Column definition for the DataTabulator model. Unlike Bokeh's
    TableColumn the formatter and editor are plain specs, so the
    bokeh-tables bundle is not required to render a Tabulator.
    """

    field = String(help="""
    The name of the field mapping to a column in the data source.
    """)

    title = Nullable(String, help="""
    The title of this column.
    """)

    width = Int(default=300, help="""
    The width of the column, zero means it is determined automatically.
    """)

    formatter = Nullable(Any, help="""
    Spec of a Bokeh CellFormatter or a custom CellFormatter model.
    """)

    editor = Nullable(Any, help="""
    Spec of a Bokeh CellEditor or a custom CellEditor model.
    """)


class DataTabulator(HTMLBox):
    """A Bokeh Model that enables easy use of Tabulator tables
    See http://tabulator.info/
    """

    aggregators = Dict(Either(String, Int), Either(String, Dict(Either(String, Int), String)))

    buttons = Dict(String, String)

    configuration = Dict(String, Any)

    columns = List(Instance(TabulatorColumn), help="""
    The list of child column widgets.
    """)

    download = Bool(default=False)

    children = Dict(Int, Instance(LayoutDOM))

    editable = Bool(default=True)

    embed_content = Bool(default=False)

    expanded = List(Int)

    filename = String(default="table.csv")

    filters = List(Any)

    follow = Bool(True)

    frozen_rows = List(Int)

    groupby = List(String)

    hidden_columns = List(String)

    indexes = List(String)

    initial_page_size = Int(default=20)

    layout = Enum('fit_data', 'fit_data_fill', 'fit_data_stretch', 'fit_data_table', 'fit_columns', default="fit_data")

    movable_columns = Bool(default=False)

    source = Instance(ColumnDataSource)

    # Validating the nested per-cell styles costs tens of milliseconds for
    # large tables and the frontend treats the value as opaque anyway.
    cell_styles = Dict(String, Any)

    pagination = Nullable(String)

    page = Nullable(Int)

    page_size = Nullable(Int)

    page_size_options = List(Int)

    max_page = Int()

    placeholder = Nullable(String)

    row_count = Int(default=0)

    sorters = List(Dict(String, String))

    select_mode = Any()

    selectable_rows = Nullable(List(Int))

    theme_classes = List(String)

    container_popup  = Bool(True)

    __css_raw__ = CSS_URLS

    @classproperty
    def __css__(cls):
        cls.__css_raw__ = [
            url for url in cls.__css_raw__ if 'simple' in url or
            len(cls.__css_raw__) == 1
        ]
        return bundled_files(cls, 'css')

    __javascript_raw__ = [
        JS_SRC,
        MOMENT_SRC
    ]

    @classproperty
    def __javascript__(cls):
        return bundled_files(cls)

    @classproperty
    def __js_skip__(cls):
        return {'Tabulator': cls.__javascript__[:1], 'luxon': cls.__javascript__[1:]}

    __js_require__ = {
        'paths': {
            'tabulator': JS_SRC[:-3],
            'moment': MOMENT_SRC[:-3]
        },
        'exports': {
            'tabulator': 'Tabulator',
            'moment': 'moment'
        }
    }
