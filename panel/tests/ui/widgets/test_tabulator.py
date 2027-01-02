from __future__ import annotations

import datetime as dt
import re
import typing as t

from contextlib import contextmanager

import numpy as np
import pandas as pd
import param
import pytest

pytest.importorskip("playwright")

from bokeh.models import LinearColorMapper
from bokeh.models.widgets.tables import (
    BooleanFormatter, CheckboxEditor, DateEditor, DateFormatter,
    HTMLTemplateFormatter, IntEditor, NumberEditor, NumberFormatter,
    ScientificFormatter, SelectEditor, StringEditor, StringFormatter,
    TextEditor,
)
from bokeh.transform import transform
from playwright.sync_api import Error, expect

from panel import extension
from panel.custom import JSComponent
from panel.depends import bind
from panel.io.model import JSCode
from panel.io.state import state
from panel.layout.base import Column
from panel.models.tabulator import _TABULATOR_THEMES_MAPPING
from panel.pane import HTML, Markdown
from panel.tests.util import get_ctrl_modifier, serve_component, wait_until
from panel.widgets import (
    Button, Select, Switch, Tabulator, TextInput,
)

pytestmark = pytest.mark.ui


@pytest.fixture(scope='session')
def df_mixed_as_string():
    return """index
        int
        float
        str
        bool
        date
        datetime
        idx0
        1
        3.14
        A
        2019-01-01
        2019-01-01 10:00:00
        idx1
        2
        6.28
        B
        2020-01-01
        2020-01-01 12:00:00
        idx2
        3
        9.42
        C
        2020-01-10
        2020-01-10 13:00:00
        idx3
        4
        -2.45
        D
        2019-01-10
        2020-01-15 13:00:00
    """


def count_per_page(count: int, page_size: int):
    """
    >>> count_per_page(12, 7)
    [7, 5]
    """
    original_count = count
    count_per_page = []
    while True:
        page_count = min(count, page_size)
        count_per_page.append(page_count)
        count -= page_count
        if count == 0:
            break
    assert sum(count_per_page) == original_count
    return count_per_page


def bounding_boxes(page, *locators):
    # A redraw can briefly take the cells out of the layout.
    boxes = []

    def _laid_out():
        boxes[:] = [locator.bounding_box() for locator in locators]
        assert None not in boxes

    wait_until(_laid_out, page)
    return boxes


def box_in_table(page, locator):
    # A redraw resets the scroll until the table restores it.
    table = page.locator('.pnx-tabulator.tabulator')
    boxes = []

    def _in_table():
        outer, inner = bounding_boxes(page, table, locator)
        assert outer['x'] <= inner['x'] and inner['x'] + inner['width'] <= outer['x'] + outer['width']
        assert outer['y'] <= inner['y'] and inner['y'] + inner['height'] <= outer['y'] + outer['height']
        boxes[:] = [inner]

    wait_until(_in_table, page)
    return boxes[0]


def wait_for_data_synced(page, widget):
    # Rows the server sends replace the table, closing any editor opened before.
    model = next(iter(widget._models.values()))[0]

    def _synced():
        expected = {key: [str(v) for v in values] for key, values in model.source.data.items()}
        actual = page.evaluate("""(id) => {
            const data = Bokeh.documents[0].get_model_by_id(id).data
            const entries = data instanceof Map ? [...data.entries()] : Object.entries(data)
            return Object.fromEntries(entries.map(([key, values]) => [key, Array.from(values, String)]))
        }""", model.source.id)
        assert actual == expected

    wait_until(_synced, page)


@contextmanager
def wait_for_data_update(page):
    # Replacing even identical data closes an editor opened before it arrives.
    page.evaluate("""() => {
      const view = Bokeh.index.query_one((view) => view.model.type.endsWith('DataTabulator'))
      window.__data_changes = 0
      view.model.source.properties.data.change.connect(() => { window.__data_changes += 1 })
    }""")
    yield
    wait_until(lambda: page.evaluate("""() => {
      const view = Bokeh.index.query_one((view) => view.model.type.endsWith('DataTabulator'))
      return window.__data_changes > 0 && !view._updating_data
    }"""), page)


def apply_header_filter(page, widget, header, value):
    with wait_for_data_update(page):
        header.click()
        header.fill(value)
        header.press('Enter')
        wait_until(lambda: len(widget.filters) == 1, page)
    wait_for_data_synced(page, widget)


def click_sorter(page, field, direction):
    header = page.locator(f'.tabulator-col[tabulator-field="{field}"]')
    header.locator('.tabulator-col-sorter').click()
    expect(header).to_have_attribute('aria-sort', direction)


def wait_for_table(page):
    # Cells exist while the table is still hidden being built and styled, and
    # once shown it is redrawn to fit, which rebuilds the cells and resets the
    # scroll, so interacting earlier races with both.
    wait_until(lambda: page.evaluate("""async () => {
      const view = Bokeh.index.query_one((view) => view.model.type.endsWith('DataTabulator'))
      const settled = () => (
        view?.tabulator?.element.style.visibility === 'visible' && !view._initializing &&
        !view.is_drawing && !view._resize_pending && view._resize_flush === null &&
        view._pending_scroll_restores === 0
      )
      if (!settled()) {
        return false
      }
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      return settled()
    }"""), page)


def tabulator_column_values(page, col_name: str) -> list[str]:
    """Get the values of a column.

    >>> tabulator_column_values(page, 'color')
    ['blue', 'red']
    """
    cells = page.locator(f'[tabulator-field={col_name}][role=gridcell]')
    return cells.all_inner_texts()


def test_tabulator_no_console_error(page, df_mixed):
    widget = Tabulator(df_mixed)

    msgs, _ = serve_component(page, widget)

    page.wait_for_timeout(1000)

    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []


def test_tabulator_with_loading_ipywidgets_no_console_error(page, df_mixed):

    def app():
        extension("ipywidgets", "tabulator")
        return Tabulator(df_mixed)

    msgs, _ = serve_component(page, app)
    page.wait_for_timeout(1000)

    assert [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []


def test_tabulator_default(page, df_mixed, df_mixed_as_string):
    nrows, ncols = df_mixed.shape
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    expected_ncols = ncols + 3  # _index + index + data columns + empty

    # Check that the whole table content is on the page
    table = page.locator('.pnx-tabulator.tabulator')
    expect(table).to_have_text(
        df_mixed_as_string,
        use_inner_text=True
    )

    # Check that the default layout is fitDataTable
    assert widget.layout == 'fit_data_table'
    assert table.get_attribute('tabulator-layout') == 'fitDataTable'

    # Check the table has the right number of rows
    rows = page.locator('.tabulator-row')
    assert rows.count() == nrows

    # Check that the hidden _index column is added by Panel
    cols = page.locator(".tabulator-col")
    assert cols.count() == expected_ncols
    assert cols.nth(0).get_attribute('tabulator-field') == '_index'
    assert cols.nth(0).is_hidden()

    # Check that the first visible is the index column
    assert widget.show_index
    assert page.locator('text="index"').is_visible()
    assert cols.nth(1).is_visible()

    # Check that the columns except the empty one are sortable by default
    assert page.locator(".tabulator-sortable").count() == expected_ncols - 1
    # And that none of them is sorted on start
    for i in range(expected_ncols - 1):
        assert cols.nth(i).get_attribute('aria-sort') == 'none'


def test_tabulator_value_changed(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)

    df_mixed.loc['idx0', 'str'] = 'AA'
    # Need to trigger the value as the dataframe was modified
    # in place which is not detected.
    widget.param.trigger('value')

    expect(page.locator('text="AA"')).to_have_count(1)


def test_tabulator_disabled(page, df_mixed):
    widget = Tabulator(df_mixed, disabled=True)

    serve_component(page, widget)

    cell = page.locator('text="A"')
    cell.click()
    # If the cell was editable then this input element should
    # be found.
    expect(page.locator('input[type="text"]')).to_have_count(0)


def test_tabulator_show_index_disabled(page, df_mixed):
    widget = Tabulator(df_mixed, show_index=False)

    serve_component(page, widget)

    expect(page.locator('text="index"')).to_have_count(0)


def test_tabulator_movable_columns(page):
    widget = Tabulator(
        pd.DataFrame({'A': [1], 'B': [2], 'C': [3]}),
        movable_columns=True,
        show_index=False,
    )

    serve_component(page, widget)

    headers = page.locator(
        '.tabulator-col[tabulator-field]:visible:not([tabulator-field="_index"])'
    )
    expect(headers).to_have_count(3)
    assert [headers.nth(i).get_attribute('tabulator-field') for i in range(3)] == [
        'A', 'B', 'C'
    ]

    assert page.evaluate(
        "() => Object.values(Bokeh.index)[0].tabulator.options.movableColumns"
    )

    page.evaluate(
        """() => {
          const table = Object.values(Bokeh.index)[0].tabulator
          table.moveColumn('A', 'B', true)
        }"""
    )

    assert [headers.nth(i).get_attribute('tabulator-field') for i in range(3)] == [
        'B', 'A', 'C'
    ]

    moved_cell = page.locator('[tabulator-field="A"][role=gridcell]').first
    moved_cell.click()
    editor = page.locator('input[type="number"]')
    editor.fill('11')
    editor.press('Enter')

    wait_until(lambda: widget.value.at[0, 'A'] == 11, page)
    assert widget.value.at[0, 'B'] == 2

    widget.movable_columns = False

    wait_until(
        lambda: not page.evaluate(
            "() => Object.values(Bokeh.index)[0].tabulator.options.movableColumns"
        ),
        page,
    )


def test_tabulator_titles(page, df_mixed):
    titles = {col: col.upper() for col in df_mixed.columns}
    widget = Tabulator(df_mixed, titles=titles)

    serve_component(page, widget)

    for col in df_mixed.columns:
        expected_title = titles[col]
        expect(page.locator(f'text="{expected_title}"')).to_have_count(1)


def test_tabulator_hidden_columns(page, df_mixed):
    widget = Tabulator(df_mixed, hidden_columns=['float', 'date', 'datetime'])

    serve_component(page, widget)

    expected_text = """
        index
        int
        str
        bool
        idx0
        1
        A
        idx1
        2
        B
        idx2
        3
        C
        idx3
        4
        D
    """
    # Check that the whole table content is on the page
    table = page.locator('.pnx-tabulator.tabulator')
    expect(table).to_have_text(expected_text, use_inner_text=True)


def test_tabulator_buttons_display(page, df_mixed):
    nrows, ncols = df_mixed.shape
    icon_text = 'icon'
    widget = Tabulator(df_mixed, buttons={'Print': icon_text})

    serve_component(page, widget)

    expected_ncols = ncols + 4  # _index + index + data columns + button col + empty

    # Check that an additional column has been added to the table
    # with no header title
    cols = page.locator(".tabulator-col")
    expect(cols).to_have_count(expected_ncols)
    button_col_idx = expected_ncols - 2
    # The table stays hidden until it is built, and hidden elements have no inner text.
    expect(cols.nth(button_col_idx)).to_be_visible()
    assert not cols.nth(button_col_idx).get_attribute('tabulator-field')
    assert cols.nth(button_col_idx).inner_text() == '\xa0'

    # Check the button column has the right content
    icons = page.locator(f'text="{icon_text}"')
    expect(icons).to_have_text([icon_text] * nrows, use_inner_text=True)

    # Check the buttons are centered
    for i in range(icons.count()):
        assert 'text-align: center' in icons.nth(i).get_attribute('style')


def test_tabulator_buttons_class_and_no_sort(page, df_mixed):
    widget = Tabulator(df_mixed, buttons={'Print': 'icon'})

    serve_component(page, widget)

    cells = page.locator('.tabulator-cell.pnx-button')
    expect(cells).to_have_count(len(df_mixed))
    header = page.locator('.tabulator-col.pnx-button')
    expect(header).to_have_count(1)
    expect(header).not_to_have_class(re.compile('tabulator-sortable'))

    first_index = page.locator('.tabulator-row').first.locator('.tabulator-cell[tabulator-field="index"]')
    expect(first_index).to_have_text(str(df_mixed.index[0]))

    header.click()
    expect(header).not_to_have_attribute('aria-sort', re.compile('ascending|descending'))
    expect(first_index).to_have_text(str(df_mixed.index[0]))
    assert widget.sorters == []


def test_tabulator_header_align_follows_text_align(page):
    df = pd.DataFrame({'int': [1, 2], 'str': ['a', 'b'], 'bool': [True, False]})
    widget = Tabulator(df, show_index=False, text_align={'str': 'center'})

    serve_component(page, widget)

    def title_align(field):
        title = page.locator(f'.tabulator-col[tabulator-field="{field}"] .tabulator-col-title')
        expect(title).to_have_count(1)
        return title.evaluate('el => getComputedStyle(el).textAlign')

    assert title_align('int') == 'right'
    assert title_align('str') == 'center'
    assert title_align('bool') == 'center'


def test_tabulator_material_design_stylesheet(page):
    from panel.theme import Material

    df = pd.DataFrame({'int': [1, 2, 3]})
    widget = Tabulator(df, design=Material)

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(3)
    odd, even = (
        rows.nth(i).evaluate('el => getComputedStyle(el).backgroundColor') for i in (0, 1)
    )
    assert odd != even
    sheets = page.locator('.pnx-tabulator').evaluate(
        "el => [...el.getRootNode().adoptedStyleSheets, ...el.getRootNode().styleSheets].map(s => s.href).filter(Boolean)"
    )
    assert any(href.split('?')[0].endswith('bundled/theme/material_tabulator.css') for href in sheets)


def test_tabulator_buttons_event(page, df_mixed):
    button_col_name = 'Print'
    widget = Tabulator(df_mixed, buttons={button_col_name: 'icon'})

    state = []
    expected_state = [(button_col_name, 0, None)]

    def cb(e):
        state.append((e.column, e.row, e.value))

    widget.on_click(cb)

    serve_component(page, widget)

    icon = page.locator("text=icon").first
    icon.wait_for()
    # Click on the first button
    icon.click()

    wait_until(lambda: state == expected_state, page)


def test_tabulator_formatters_jscode(page, df_mixed):
    s = [True] * len(df_mixed)
    s[-1] = False
    df_mixed['bool'] = s
    widget = Tabulator(df_mixed, formatters={'bool': JSCode("function(cell) { return cell.getValue() ? 'foo' : 'bar' }")})

    serve_component(page, widget)

    cells = page.locator('.tabulator-cell[tabulator-field="bool"]')
    expect(cells).to_have_count(len(df_mixed))

    for i in range(len(df_mixed) - 1):
        expect(cells.nth(i)).to_have_text('foo' if df_mixed.iloc[i, 5] else 'bar')


def test_tabulator_formatters_bokeh_bool(page, df_mixed):
    s = [True] * len(df_mixed)
    s[-1] = False
    df_mixed['bool'] = s
    widget = Tabulator(df_mixed, formatters={'bool': BooleanFormatter()})

    serve_component(page, widget)

    # The BooleanFormatter renders with svg icons.
    cells = page.locator(".tabulator-cell", has=page.locator("svg"))
    expect(cells).to_have_count(len(df_mixed))

    for i in range(len(df_mixed) - 1):
        assert cells.nth(i).get_attribute('aria-checked') == 'true'
    assert cells.last.get_attribute('aria-checked') == 'false'


def test_tabulator_formatters_bokeh_date(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        formatters={
            'date': DateFormatter(format='COOKIE'),
            'datetime': DateFormatter(format='%H:%M'),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="10:00"')).to_have_count(1)
    assert page.locator('text="Tue, 01 Jan 2019"').count() == 1


def test_tabulator_formatters_bokeh_date_with_nan(page, df_mixed):
    df_mixed.loc['idx1', 'date'] = np.nan
    df_mixed.loc['idx1', 'datetime'] = np.nan
    widget = Tabulator(
        df_mixed,
        formatters={
            'date': DateFormatter(format='COOKIE', nan_format='nan-date'),
            'datetime': DateFormatter(format='%H:%M', nan_format= 'nan-datetime'),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="10:00"')).to_have_count(1)
    assert page.locator('text="Tue, 01 Jan 2019"').count() == 1
    assert page.locator('text="nan-date"').count() == 1
    assert page.locator('text="nan-datetime"').count() == 1


def test_tabulator_formatters_bokeh_number(page, df_mixed):
    df_mixed.loc['idx1', 'int'] = np.nan
    df_mixed.loc['idx1', 'float'] = np.nan
    widget = Tabulator(
        df_mixed,
        formatters={
            'int': NumberFormatter(format='0.000', nan_format='nan-int'),
            'float': NumberFormatter(format='0.000', nan_format='nan-float'),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="1.000"')).to_have_count(1)
    assert page.locator('text="3.140"').count() == 1
    assert page.locator('text="nan-int"').count() == 1
    assert page.locator('text="nan-float"').count() == 1


def test_tabulator_formatters_bokeh_string(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        formatters={
            'str': StringFormatter(font_style='bold', text_align='center', text_color='red'),
        },
    )

    serve_component(page, widget)

    style = "font-weight: bold; text-align: center; color: red;"
    expect(page.locator('text="A"')).to_have_attribute("style", style)


def test_tabulator_formatters_bokeh_string_color_mapper(page, df_mixed):
    mapper = LinearColorMapper(palette=['#ff0000', '#0000ff'], low=1, high=4)
    widget = Tabulator(
        df_mixed,
        formatters={
            'str': StringFormatter(background_color=transform('int', mapper)),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="A"')).to_have_css("background-color", "rgb(255, 0, 0)")
    expect(page.locator('text="D"')).to_have_css("background-color", "rgb(0, 0, 255)")


def test_tabulator_renders_without_bokeh_tables(page, df_mixed):
    widget = Tabulator(df_mixed, formatters={'float': NumberFormatter(format='0.000')})

    serve_component(page, widget)

    expect(page.locator('text="3.140"')).to_have_count(1)
    assert not page.evaluate("Bokeh.Models._known_models.has('DataTable')")


def test_tabulator_formatters_bokeh_html_multiple_columns(page, df_mixed):
    htmlfmt = HTMLTemplateFormatter(
        template='<p class="html-format"><%= str %> <%= bool %></p>'
    )
    widget = Tabulator(df_mixed, formatters={'str': htmlfmt})

    serve_component(page, widget)

    # The BooleanFormatter renders with svg icons.
    cells = page.locator(".tabulator-cell .html-format")
    expect(cells).to_have_count(len(df_mixed))

    for i, (_, row) in enumerate(df_mixed.iterrows()):

        expect(cells.nth(i)).to_have_text(f"{row['str']} {str(row['bool']).lower()}")


def test_tabulator_formatters_bokeh_html(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        formatters={
            'str': HTMLTemplateFormatter(template='<p style="font-weight: bold;"><%= value %></p>'),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="A"')).to_have_attribute(
        "style",
        "font-weight: bold;"
    )


def test_tabulator_formatters_bokeh_scientific(page, df_mixed):
    df_mixed['float'] = df_mixed['float'] * 1e6
    df_mixed.loc['idx1', 'float'] = np.nan
    widget = Tabulator(
        df_mixed,
        formatters={
            'float': ScientificFormatter(precision=3, nan_format='nan-float'),
        },
    )

    serve_component(page, widget)

    expect(page.locator('text="3.140e+6"')).to_have_count(1)
    assert page.locator('text="nan-float"').count() == 1


def test_tabulator_formatters_tabulator_str(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        formatters={'int': 'star'},
    )

    serve_component(page, widget)

    # The star formatter renders with svg icons.
    cells = page.locator('.tabulator-cell[tabulator-field="int"]', has=page.locator("svg"))
    expect(cells).to_have_count(len(df_mixed))


def test_tabulator_formatters_tabulator_dict(page, df_mixed):
    nstars = 10
    widget = Tabulator(
        df_mixed,
        formatters={'int': {'type': 'star', 'stars': nstars}},
    )

    serve_component(page, widget)

    # The star formatter renders with svg icons.
    cells = page.locator('.tabulator-cell[tabulator-field="int"]', has=page.locator("svg"))
    expect(cells).to_have_count(len(df_mixed))

    stars = page.locator('.tabulator-cell[tabulator-field="int"] svg')
    assert stars.count() == len(df_mixed) * nstars


def test_tabulator_formatters_after_init(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    # Wait until the table is rendered
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))

    # Formatters can be set after initialization, the table should be
    # updated accordingly
    widget.formatters = {
        'str': HTMLTemplateFormatter(template='<p style="font-weight: bold;"><%= value %></p>'),
    }

    expect(page.locator('text="A"')).to_have_attribute(
        "style",
        "font-weight: bold;"
    )


def test_tabulator_editors_bokeh_string(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': StringEditor()})

    serve_component(page, widget)

    cell = page.locator('text="A"')
    cell.click()
    # A StringEditor is turned into an input text tabulator editor
    expect(page.locator('input[type="text"]')).to_have_count(1)


def test_tabulator_editor_stays_open_during_resize_redraw(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': StringEditor()})

    serve_component(page, widget)
    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('[tabulator-field="str"][role=gridcell]').first
    cell.click()

    editor = page.locator('input[type="text"]')
    expect(editor).to_have_count(1)

    viewport = page.viewport_size or {"width": 1280, "height": 720}
    page.set_viewport_size({
        "width": max(viewport["width"] - 40, 300),
        "height": viewport["height"],
    })

    # A resize-triggered redraw should not close an active editor.
    expect(editor).to_have_count(1)


_ENLARGE_HEADERS = """() => {
  const view = Object.values(Bokeh.index)[0]
  const style = document.createElement('style')
  style.textContent = '.tabulator-col-title { font-size: 40px !important; }'
  view.shadow_el.appendChild(style)
}"""

_STR_COLUMN_WIDTH = """() => {
  const view = Object.values(Bokeh.index)[0]
  return view.shadow_el.querySelector('.tabulator-col[tabulator-field="str"]').offsetWidth
}"""


def test_tabulator_redraws_after_web_font_loads(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))

    width = page.evaluate(_STR_COLUMN_WIDTH)
    page.evaluate(_ENLARGE_HEADERS)
    page.evaluate("() => document.fonts.dispatchEvent(new FontFaceSetLoadEvent('loadingdone'))")

    wait_until(lambda: page.evaluate(_STR_COLUMN_WIDTH) > width, page)


def test_tabulator_resize_redraw_not_blocked_by_pending_root_ready(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))

    width = page.evaluate(_STR_COLUMN_WIDTH)
    # Simulates a removed view whose pending work never settles.
    page.evaluate("() => { Object.values(Bokeh.index)[0]._ready = new Promise(() => {}) }")
    page.evaluate(_ENLARGE_HEADERS)
    page.evaluate("() => document.fonts.dispatchEvent(new FontFaceSetLoadEvent('loadingdone'))")

    wait_until(lambda: page.evaluate(_STR_COLUMN_WIDTH) > width, page)


def test_tabulator_empty_column_has_no_sorter(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))

    expect(page.locator('.tabulator-col.empty')).to_have_count(1)
    expect(page.locator('.tabulator-col.empty .tabulator-col-sorter')).to_have_count(0)


def test_tabulator_editor_jscode(page, df_mixed):

    editor = """
    function simpleInputEditor(cell, onRendered, success, cancel, editorParams){
      const value = cell.getValue();
      const input = document.createElement("input");
      input.className = "custom-jscode"
      input.type = "text";
      input.value = value ?? "";
      input.style.width = "100%";
      input.style.boxSizing = "border-box";

      // Prevent clicks inside the editor from bubbling to Tabulator
      input.addEventListener("click", e => e.stopPropagation());

      // Commit on Enter, cancel on Esc
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") success(input.value);
        else if (e.key === "Escape") cancel();
      });

      // Commit on blur (optional; remove if you want explicit Enter only)
      input.addEventListener("blur", () => success(input.value));

      // Focus/select after Tabulator finishes rendering
      onRendered(() => {
        input.focus();
        input.select();
      });

      return input;
    }"""

    widget = Tabulator(df_mixed, editors={'str': JSCode(editor)})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="A"')
    cell.click()
    expect(page.locator('.custom-jscode')).to_have_count(1)


def test_tabulator_editors_bokeh_string_completions(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': StringEditor(completions=['AAA'])})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="A"')
    cell.click()
    # A StringEditor with completions is turned into an autocomplete
    # tabulator editor.
    expect(page.locator('text="AAA"')).to_have_count(1)


def test_tabulator_editors_bokeh_text(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': TextEditor()})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="A"')
    cell.click()
    # A TextEditor with completions is turned into a textarea
    # tabulator editor.
    expect(page.locator('textarea')).to_have_count(1)


def test_tabulator_editors_bokeh_int(page, df_mixed):
    step = 2
    widget = Tabulator(df_mixed, editors={'int': IntEditor(step=step)})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="1"').first
    cell.click()
    # An IntEditor with step is turned into a number tabulator editor
    # with step respected
    input = page.locator('input[type="number"]')
    expect(input).to_have_count(1)
    assert int(input.get_attribute('step')) == step


def test_tabulator_editors_bokeh_number(page, df_mixed):
    step = 0.1
    widget = Tabulator(df_mixed, editors={'float': NumberEditor(step=step)})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="3.14"')
    cell.click()
    # A NumberEditor with step is turned into a number tabulator editor
    # with step respected
    input = page.locator('input[type="number"]')
    expect(input).to_have_count(1)
    assert input.get_attribute('step') == str(step)


def test_tabulator_editors_bokeh_checkbox(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'bool': CheckboxEditor()})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('.tabulator-cell[tabulator-field="bool"]').first
    cell.click()
    # A CheckboxEditor is turned into a tickCross tabulator editor
    input = page.locator('input[type="checkbox"]')
    expect(input).to_have_count(1)
    assert input.get_attribute('value') == "true"


def test_tabulator_editors_bokeh_date(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'date': DateEditor()})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="2019-01-01"')
    cell.click()
    # A DateEditor is turned into a Panel date editor
    expect(page.locator('input[type="date"]')).to_have_count(1)


def test_tabulator_editors_bokeh_select(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': SelectEditor(options=['option1'])})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="A"')
    cell.click()
    # A SelectEditor with options is turned into a select tabulator editor.
    expect(page.locator('text="option1"')).to_have_count(1)


def test_tabulator_editors_panel_date(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'date': 'date'})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="2019-01-01"')
    cell.click()
    # A date editor is turned into an date input
    cell_edit = page.locator('input[type="date"]')
    new_date = "1980-01-01"
    cell_edit.fill(new_date)
    # Need to Enter to validate the change
    page.locator('input[type="date"]').press('Enter')
    expect(page.locator(f'text="{new_date}"')).to_have_count(1)
    new_date = dt.datetime.strptime(new_date, '%Y-%m-%d').date()
    wait_until(lambda: new_date in widget.value['date'].tolist(), page)

    cell = page.locator(f'text="{new_date}"')
    cell.click()
    cell_edit = page.locator('input[type="date"]')
    new_date2 = "1990-01-01"
    cell_edit.fill(new_date2)
    # Escape invalidates the change
    page.locator('input[type="date"]').press('Escape')
    expect(page.locator(f'text="{new_date2}"')).to_have_count(0)
    expect(cell).to_have_count(1)
    new_date2 = dt.datetime.strptime(new_date2, '%Y-%m-%d').date()
    assert new_date2 not in widget.value['date'].tolist()


def test_tabulator_editors_panel_datetime(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'datetime': 'datetime'})

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cell = page.locator('text="2019-01-01 10:00:00"')
    cell.click()
    # A date editor is turned into an date input
    cell_edit = page.locator('input[type="datetime-local"]')
    new_datetime = dt.datetime(1980, 11, 30, 4, 51, 0)
    time_to_fill = new_datetime.isoformat()
    # Somehow the seconds don't seem to be handled by datetime-local
    time_to_fill = time_to_fill[:-3]
    cell_edit.fill(time_to_fill)
    # Need to Enter to validate the change
    page.locator('input[type="datetime-local"]').press('Enter')
    new_datetime_display = new_datetime.strftime('%Y-%m-%d %H:%M:%S')
    expect(page.locator(f'text="{new_datetime_display}"')).to_have_count(1)
    wait_until(lambda: new_datetime in widget.value['datetime'].tolist(), page)

    cell = page.locator(f'text="{new_datetime_display}"')
    cell.click()
    cell_edit = page.locator('input[type="datetime-local"]')
    new_datetime2 = dt.datetime(1990, 3, 31, 12, 45, 0)
    time_to_fill2 = new_datetime2.isoformat()
    time_to_fill2 = time_to_fill2[:-3]
    cell_edit.fill(time_to_fill2)
    # Escape invalidates the change
    page.locator('input[type="datetime-local"]').press('Escape')
    new_datetime_display2 = new_datetime2.strftime('%Y-%m-%d %H:%M:%S')
    expect(page.locator(f'text="{new_datetime_display2}"')).to_have_count(0)
    assert new_datetime2 not in widget.value['datetime'].tolist()


def test_tabulator_editors_tabulator_disable_one(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        editors={'float': None},
    )

    serve_component(page, widget)

    page.locator('text="3.14"').click()

    expect(page.locator('input[type="number"]')).to_have_count(0)


def test_tabulator_editors_tabulator_str(page, df_mixed):
    widget = Tabulator(df_mixed, editors={'str': 'textarea'})

    serve_component(page, widget)

    cell = page.locator('text="A"')
    cell.click()
    expect(page.locator('textarea')).to_have_count(1)


def test_tabulator_editors_tabulator_dict(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        editors={'str': {'type': 'textarea', 'elementAttributes': {'maxlength': '10'}}}
    )

    serve_component(page, widget)

    cell = page.locator('text="A"')
    cell.click()

    textarea = page.locator('textarea')
    expect(textarea).to_have_count(1)
    expect(textarea).to_have_attribute('maxlength', '10')


def test_tabulator_editors_tabulator_list_default(page):
    df = pd.DataFrame({'values': ['A', 'B']})
    widget = Tabulator(df, header_filters={'values': 'list'})

    serve_component(page, widget)

    header = page.locator('input[type="search"]')
    expect(header).to_have_count(1)
    header.click()

    # There should be a select element with the list of unique values
    # found in the column.
    expect(page.locator('.tabulator-edit-list')).to_have_text('AB')


def test_tabulator_editors_tabulator_multiselect(page, exception_handler_accumulator):
    # https://github.com/holoviz/panel/issues/5556
    df = pd.DataFrame({"tags": ['', '', '']}, index=['foo1', 'foo2', 'foo3'], dtype=object)
    tabulator_editors = {
        'tags': {
            'type': 'list',
            'values': ['red', 'green', 'blue', 'orange'],
            'multiselect': True,
        }
    }
    widget = Tabulator(value=df, editors=tabulator_editors)
    clicks = []
    widget.on_click(clicks.append)

    serve_component(page, widget)

    cell = page.locator('.tabulator-cell:visible').nth(3)
    cell.click()
    val = ['red', 'blue']
    for v in val:
        item = page.locator(f'.tabulator-edit-list-item:has-text("{v}")')
        item.evaluate("el => el.click()")
    # Validating the filters doesn't have a very nice behavior, you need to lose
    # focus on the multiselect by clicking somewhere else.
    # Delay required before clicking for the focus to be lost and the filters accounted for.
    page.wait_for_timeout(200)
    page.locator('text="foo1"').click(force=True)

    cell.click()
    val = ['red', 'blue']
    for v in val:
        item = page.locator(f'.tabulator-edit-list-item:has-text("{v}")')
        item.evaluate("el => el.click()")
    page.wait_for_timeout(200)
    page.locator('text="foo1"').click(force=True)

    assert not exception_handler_accumulator


@pytest.mark.parametrize("opt0", ['A', 'B'])
@pytest.mark.parametrize("opt1", ["1", "2"])
def test_tabulator_editors_nested(page, opt0, opt1):
    df = pd.DataFrame({"0": ["A"], "1": [1], "2": [None]})

    options = {
        "A": list(range(5)),
        "B": { "1": list(range(5, 10)), "2": list(range(10, 15))},
    }
    tabulator_editors = {
        "0": {"type": "list", "values": ["A", "B"]},
        "1": {"type": "list", "values": [1, 2]},
        "2": {"type": "nested", "options": options, "lookup_order": ["0", "1"]},
    }

    widget = Tabulator(df, editors=tabulator_editors, show_index=False)
    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    cells = page.locator('.tabulator-cell.tabulator-editable')
    expect(cells).to_have_count(3)

    # Change the 0th column
    cells.nth(0).click()
    page.wait_for_timeout(200)
    item = page.locator('.tabulator-edit-list-item', has_text=opt0)
    expect(item).to_have_count(1)
    item.click(force=True)

    # Change the 1th column
    cells.nth(1).click()
    page.wait_for_timeout(200)
    item = page.locator('.tabulator-edit-list-item', has_text=opt1)
    expect(item).to_have_count(1)
    item.click(force=True)

    # Check the last column matches
    cells.nth(2).click()
    page.wait_for_timeout(200)
    items = page.locator('.tabulator-edit-list-item')
    expect(items).to_have_count(5)

    items_text = items.all_inner_texts()
    expected = options[opt0][opt1] if opt0 == "B" else options[opt0]
    assert items_text == list(map(str, expected))


def test_tabulator_editable(page, df_mixed):
    code = """
    function format(cell) {
        var data = cell.getRow().getData();
        return data.bool;
    }
    """
    jscode = JSCode(code)
    widget = Tabulator(
        df_mixed,
        editors={
            "str": StringEditor(),
            "float": None,
            "int": IntEditor(),
            "bool": CheckboxEditor(),
            "date": None,
            "datetime": None,
        },
        editables={
            "str": jscode,
            "float": jscode,
            "int": False,
            "bool": True,
            "date": False,
            "datetime": True,
        },
    )

    serve_component(page, widget)

    expect(page.locator('.tabulator')).to_have_count(1)

    # ``str`` is editable depending of the value of bool
    cell = page.locator('text="A"')
    cell.click()
    expect(page.locator('input[type="text"]')).to_have_count(1)
    cell = page.locator('text="D"')
    cell.click()
    expect(page.locator('input[type="text"]')).to_have_count(0)

    # ``float`` is not editable since editor is None
    cell = page.locator('text="3.14"')
    cell.click()
    expect(page.locator('input[type="number"]')).to_have_count(0)

    # ``int`` is not editable since editable is False
    cell = page.locator('text="1"').first
    cell.click()
    expect(page.locator('input[type="number"]')).to_have_count(0)

    # ``bool`` is editable
    cell = page.locator('.tabulator-cell[tabulator-field="bool"]').first
    cell.click()
    expect(page.locator('input[type="checkbox"]')).to_have_count(1)
    page.locator('text="D"').click() # To ensure editing mode is not active
    expect(page.locator('input[type="checkbox"]')).to_have_count(0)

    # ``date`` is not editable since editor is None
    cell = page.locator('text="2019-01-01"')
    cell.click()
    expect(page.locator('input[type="date"]')).to_have_count(0)

    # ``datetime`` is not editable since editor is None
    cell = page.locator('text="2019-01-01 10:00:00"')
    cell.click()
    expect(page.locator('input[type="datetime-local"]')).to_have_count(0)

    # Change the False on the same row of D to True and check that D is editable
    cell = page.locator('.tabulator-cell[tabulator-field="bool"]').nth(3)
    cell.click()
    checkboxes = page.locator('input[type="checkbox"]')
    checkboxes.first.click(force=True)
    cell = page.locator('text="D"')
    cell.click()
    expect(page.locator('input[type="text"]')).to_have_count(1)
    # Exit edit mode before toggling disabled to avoid racing an active editor teardown.
    page.locator('[tabulator-field="int"][role=gridcell]').first.click(force=True)
    expect(page.locator('input[type="text"]')).to_have_count(0)

    # Disable the Tabulator to check that all cell are non editable
    widget.disabled = True
    model = next(iter(widget._models.values()))[0]
    page.wait_for_function('id => !Bokeh.documents[0].get_model_by_id(id).editable', arg=model.id)

    cell = page.locator('text="A"')
    cell.click()
    expect(page.locator('input[type="text"]')).to_have_count(0)
    cell = page.locator('text="D"')
    cell.click()
    expect(page.locator('input[type="text"]')).to_have_count(0)

    cell = page.locator('text="3.14"')
    cell.click()
    expect(page.locator('input[type="number"]')).to_have_count(0)

    cell = page.locator('text="1"').first
    cell.click()
    expect(page.locator('input[type="number"]')).to_have_count(0)

    cell = page.locator('.tabulator-cell[tabulator-field="bool"]').first
    cell.click()
    expect(page.locator('input[type="checkbox"]')).to_have_count(0)

    cell = page.locator('text="2019-01-01"')
    cell.click()
    expect(page.locator('input[type="date"]')).to_have_count(0)

    cell = page.locator('text="2019-01-01 10:00:00"')
    cell.click()
    expect(page.locator('input[type="datetime-local"]')).to_have_count(0)


@pytest.mark.parametrize('layout', Tabulator.param['layout'].objects)
def test_tabulator_column_layouts(page, df_mixed, layout):
    widget = Tabulator(df_mixed, layout=layout)

    serve_component(page, widget)

    layout_mapping = {
        "fit_data": "fitData",
        "fit_data_fill": "fitDataFill",
        "fit_data_stretch": "fitDataStretch",
        "fit_data_table": "fitDataTable",
        "fit_columns": "fitColumns",
    }

    expected_layout = layout_mapping[layout]

    expect(page.locator('.pnx-tabulator')).to_have_attribute('tabulator-layout', expected_layout)


def test_tabulator_alignment_header_default(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    # Headers follow the alignment of their column
    expected = {
        'int': 'right', 'float': 'right', 'str': 'left', 'bool': 'center',
        'date': 'right', 'datetime': 'right'
    }
    for col, align in expected.items():
        expect(page.locator(f'text="{col}"')).to_have_css('text-align', align)


def test_tabulator_alignment_text_default(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    findex = df_mixed.index[0]
    cell = page.locator(f'text="{findex}"')
    # Indexes are left aligned
    expect(cell).to_have_css('text-align', 'left')

    val = df_mixed.at[findex, 'int']
    # Selecting the visible 1 as there's a non displayed 1 in the hidden index
    cell = page.locator(f'text="{val}"').first
    # Integers are right aligned
    expect(cell).to_have_css('text-align', 'right')

    val = df_mixed.at[findex, 'float']
    cell = page.locator(f'text="{val}"')
    # Floats are right aligned
    expect(cell).to_have_css('text-align', 'right')

    cell = page.locator('.tabulator-cell[tabulator-field="bool"]').first
    # Booleans are centered
    expect(cell).to_have_css('text-align', 'center')

    val = df_mixed.at[findex, 'datetime']
    val = val.strftime('%Y-%m-%d %H:%M:%S')
    cell = page.locator(f'text="{val}"')
    # Datetimes are right aligned
    expect(cell).to_have_css('text-align', 'right')

    val = df_mixed.at[findex, 'str']
    cell = page.locator(f'text="{val}"')
    # Other types are left aligned
    expect(cell).to_have_css('text-align', 'left')


def test_tabulator_alignment_header_str(page, df_mixed):
    halign = 'center'
    widget = Tabulator(df_mixed, header_align=halign)

    serve_component(page, widget)

    for col in df_mixed.columns:
        expect(page.locator(f'text="{col}"')).to_have_css('text-align', halign)


def test_tabulator_alignment_header_dict(page, df_mixed):
    halign = {'int': 'left'}
    widget = Tabulator(df_mixed, header_align=halign)

    serve_component(page, widget)

    # for col in df_mixed.columns:
    for col, align in halign.items():
        expect(page.locator(f'text="{col}"')).to_have_css('text-align', align)


def test_tabulator_alignment_text_str(page, df_mixed):
    talign = 'center'
    widget = Tabulator(df_mixed, text_align=talign)

    serve_component(page, widget)

    cells = page.locator('.tabulator-cell:visible')

    expect(cells).to_have_count(len(df_mixed) * (df_mixed.shape[1] + 1))

    for i in range(cells.count()):
        expect(cells.nth(i)).to_have_css('text-align', talign)


def test_tabulator_frozen_columns(page, df_mixed):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    frozen_cols = ['float', 'int']
    widget = Tabulator(df_mixed, frozen_columns=frozen_cols, width=width, widths=widths)

    serve_component(page, widget)

    expected_text = """
    float
    int
    index
    str
    bool
    date
    datetime
    3.14
    1
    idx0
    A
    2019-01-01
    2019-01-01 10:00:00
    6.28
    2
    idx1
    B
    2020-01-01
    2020-01-01 12:00:00
    9.42
    3
    idx2
    C
    2020-01-10
    2020-01-10 13:00:00
    -2.45
    4
    idx3
    D
    2019-01-10
    2020-01-15 13:00:00
    """
    # Check that the whole table content is on the page, it is not in the
    # same order as if the table was displayed without frozen columns
    table = page.locator('.pnx-tabulator.tabulator')
    expect(table).to_have_text(
        expected_text,
        use_inner_text=True
    )

    float_bb, int_bb, bool_bb = bounding_boxes(
        page, page.locator('text="float"'), page.locator('text="int"'), page.locator('text="bool"')
    )

    # Check that the float column is rendered before the int column
    assert float_bb['x'] < int_bb['x']

    # Scroll to the right, and give it a little extra time
    cell = page.locator('text="2019-01-01 10:00:00"')

    def _scroll_into_view():
        try:
            cell.scroll_into_view_if_needed(timeout=1000)
        except Error as e:
            raise AssertionError(str(e)) from e

    wait_until(_scroll_into_view, page)

    # Check that the position of one of the non frozen columns has indeed moved
    wait_until(lambda: bounding_boxes(page, page.locator('text="bool"'))[0]['x'] < bool_bb['x'], page)

    # Check that the two frozen columns haven't moved after scrolling right
    assert float_bb == page.locator('text="float"').bounding_box()
    assert int_bb == page.locator('text="int"').bounding_box()


def test_tabulator_frozen_columns_with_positions(page, df_mixed):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    frozen_cols = {"float": "left", "int": "right"}
    widget = Tabulator(df_mixed, frozen_columns=frozen_cols, width=width, widths=widths)

    serve_component(page, widget)

    expected_text = """
    float
    index
    str
    bool
    date
    datetime
    int
    3.14
    idx0
    A
    2019-01-01
    2019-01-01 10:00:00
    1
    6.28
    idx1
    B
    2020-01-01
    2020-01-01 12:00:00
    2
    9.42
    idx2
    C
    2020-01-10
    2020-01-10 13:00:00
    3
    -2.45
    idx3
    D
    2019-01-10
    2020-01-15 13:00:00
    4
    """
    # Check that the whole table content is on the page, it is not in the
    # same order as if the table was displayed without frozen columns
    table = page.locator('.pnx-tabulator.tabulator')
    expect(table).to_have_text(
        expected_text,
        use_inner_text=True
    )

    float_bb, int_bb, str_bb = bounding_boxes(
        page, page.locator('text="float"'), page.locator('text="int"'), page.locator('text="str"')
    )

    # Check that the float column is rendered before the int col
    assert float_bb['x'] < int_bb['x']

    # Check the bool is before int column
    assert str_bb['x'] < int_bb['x']

    # Scroll to the right, and give it a little extra time
    cell = page.locator('text="2019-01-01 10:00:00"')
    expect(cell).to_be_attached()

    def _scroll_into_view():
        try:
            cell.scroll_into_view_if_needed(timeout=1000)
        except Error as e:
            raise AssertionError(str(e)) from e

    wait_until(_scroll_into_view, page)

    # Check that the position of one of the non-frozen columns has indeed moved
    wait_until(lambda: bounding_boxes(page, page.locator('text="str"'))[0]['x'] < str_bb['x'], page)

    # Check that the two frozen columns haven't moved after scrolling right
    assert float_bb == page.locator('text="float"').bounding_box()
    assert int_bb == page.locator('text="int"').bounding_box()


def test_tabulator_frozen_rows(page):
    arr = np.array(['a'] * 10)

    arr[1] = 'X'
    arr[-2] = 'Y'
    arr[-1] = 'T'
    df = pd.DataFrame({'col': arr})
    height, width = 200, 200
    widget = Tabulator(df, frozen_rows=[-2, 1], height=height, width=width)

    serve_component(page, widget)

    expected_text = """
    index
    col
    1
    X
    8
    Y
    0
    a
    2
    a
    3
    a
    4
    a
    5
    a
    6
    a
    7
    a
    9
    T
    """

    expect(page.locator('.tabulator')).to_have_text(
        expected_text,
        use_inner_text=True
    )

    x_cell = page.locator('[tabulator-field="col"][role=gridcell]', has_text='X')
    y_cell = page.locator('[tabulator-field="col"][role=gridcell]', has_text='Y')
    expect(x_cell).to_be_visible()
    expect(y_cell).to_be_visible()
    expect(x_cell).to_have_count(1)
    expect(y_cell).to_have_count(1)
    X_bb, Y_bb = bounding_boxes(page, x_cell.first, y_cell.first)

    # Scroll the non-frozen area to the bottom.
    page.locator('.pnx-tabulator .tabulator-tableholder').evaluate(
        "el => { el.scrollTop = el.scrollHeight; }"
    )
    expect(page.locator('[tabulator-field="col"][role=gridcell]', has_text='T')).to_have_count(1)
    page.wait_for_timeout(200)

    # Check that the two frozen columns haven't moved after scrolling right
    def _frozen_rows_unchanged():
        assert X_bb == x_cell.first.bounding_box()
        assert Y_bb == y_cell.first.bounding_box()

    wait_until(_frozen_rows_unchanged, page)


def test_tabulator_frozen_rows_patch_updates_styles(page):
    df = pd.DataFrame({'v': np.arange(50)})
    widget = Tabulator(df, frozen_rows=[0, 1], height=300)
    widget.style.apply(
        lambda s: ['background-color: red' if v % 3 == 0 else '' for v in s], subset=['v']
    )

    serve_component(page, widget)

    frozen = page.locator('.tabulator-frozen-rows-holder .tabulator-cell[tabulator-field="v"]')
    expect(frozen).to_have_count(2)
    expect(frozen.first).to_have_css('background-color', 'rgb(255, 0, 0)')

    widget.patch({'v': [(0, 1), (1, 3)]})

    expect(frozen.first).to_have_text('1')
    expect(frozen.first).not_to_have_css('background-color', 'rgb(255, 0, 0)')
    expect(frozen.nth(1)).to_have_css('background-color', 'rgb(255, 0, 0)')


def test_tabulator_patch_no_horizontal_rescroll(page, df_mixed):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    df_mixed['tomodify'] = 'target'
    widget = Tabulator(df_mixed.iloc[:1], width=width, widths=widths)

    serve_component(page, widget)

    wait_for_table(page)

    # Scroll to the right
    table_holder = page.locator('.pnx-tabulator .tabulator-tableholder')
    table_holder.evaluate("el => { el.scrollLeft = el.scrollWidth; }")
    # A redraw may reset the scroll again, so keep the position the check saw.
    scrolled_to = []

    def scrolled():
        scrolled_to.append(table_holder.evaluate("el => el.scrollLeft"))
        return scrolled_to[-1] > 0

    wait_until(scrolled, page)
    # Patch a cell in the latest column
    widget.patch({'tomodify': [(0, 'target-modified')]}, as_index=False)
    expect(page.locator('text="target-modified"')).to_be_attached()

    # The table should keep the same scroll position
    def kept_position():
        now = table_holder.evaluate("el => el.scrollLeft")
        assert abs(now - scrolled_to[-1]) < 1, (scrolled_to[-1], now)

    wait_until(kept_position, page)


def test_tabulator_scroll_during_resize_redraw_kept(page, df_mixed):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    widget = Tabulator(df_mixed, width=width, widths=widths)

    serve_component(page, widget)

    table_holder = page.locator('.pnx-tabulator .tabulator-tableholder')
    wait_until(lambda: table_holder.evaluate("el => el.scrollWidth > el.clientWidth"), page)
    page.evaluate("""() => {
      const view = Object.values(Bokeh.index)[0]
      view._resize_redraw()
      const el = view.shadow_el.querySelector('.tabulator-tableholder')
      el.scrollLeft = el.scrollWidth
    }""")
    page.evaluate("""async () => {
      for (let i = 0; i < 20; i++) {
        await new Promise((resolve) => requestAnimationFrame(resolve))
      }
    }""")
    assert table_holder.evaluate("el => el.scrollLeft") > 0


def test_tabulator_patch_no_vertical_rescroll(page):
    size = 10
    arr = np.random.choice(list('abcd'), size=size)

    target, new_val = 'X', 'Y'
    arr[-1] = target
    df = pd.DataFrame({'col': arr})
    height, width = 100, 200
    widget = Tabulator(df, height=height, width=width)

    serve_component(page, widget)

    wait_for_table(page)

    table_holder = page.locator('.pnx-tabulator .tabulator-tableholder')
    table_holder.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    # A redraw may reset the scroll again, so keep the position the check saw.
    scrolled_to = []

    def scrolled():
        scrolled_to.append(table_holder.evaluate("el => el.scrollTop"))
        return scrolled_to[-1] > 0

    wait_until(scrolled, page)
    # Patch a cell in the latest row
    widget.patch({'col': [(size-1, new_val)]})
    expect(page.locator(f'text="{new_val}"')).to_be_attached()

    # The table should keep the same scroll position
    def kept_position():
        now = table_holder.evaluate("el => el.scrollTop")
        assert abs(now - scrolled_to[-1]) < 1, (scrolled_to[-1], now)

    wait_until(kept_position, page)


def test_tabulator_patch_with_filter_no_vertical_rescroll(page):
    df = pd.DataFrame({
        "value": [0.0] * 30,
        "state": ["Present" if i % 2 == 0 else "Hidden" for i in range(30)],
    })
    widget = Tabulator(df, height=300)
    widget.add_filter("Present", "state")

    serve_component(page, widget)

    wait_for_table(page)
    tableholder = page.locator(".tabulator-tableholder")

    # Scrolling is a no-op until the rows have been laid out, so retry it
    wait_until(lambda: tableholder.evaluate(
        "el => { el.scrollTop = 10000; return el.scrollTop > 0 }"
    ), page)

    scroll_top_before = tableholder.evaluate("el => el.scrollTop")

    # Patch a visible (non-filtered) row
    widget.patch({"value": [(0, 999.0)]})

    # Wait to catch a potential scroll reset
    page.wait_for_timeout(400)

    scroll_top_after = tableholder.evaluate("el => el.scrollTop")
    assert scroll_top_before == scroll_top_after


def test_tabulator_patch_no_height_resize(page):
    header = Column('Text', height=1000)
    df = pd.DataFrame(np.random.random((150, 1)), columns=['a'])
    widget = Tabulator(df)
    app = Column(header, widget)

    serve_component(page, app)

    page.wait_for_timeout(100)

    page.mouse.wheel(delta_x=0, delta_y=10000)
    at_bottom_script = """
    () => {
      const diff = document.body.scrollHeight - (window.innerHeight + window.scrollY);
      return Math.abs(diff) <= 5;
    }"""
    wait_until(lambda: page.evaluate(at_bottom_script), page)

    widget.patch({'a': [(len(df)-1, 100)]})

    # Give it some time to potentially "re-scroll"
    page.wait_for_timeout(400)

    wait_until(lambda: page.locator('.pnx-tabulator').evaluate(at_bottom_script), page)


def test_tabulator_max_height_set(page):
    df = pd.DataFrame({'col': np.random.random(100)})
    widget = Tabulator(df, max_height=200)

    serve_component(page, widget)

    table = page.locator('.pnx-tabulator')
    expect(table).to_have_css('max-height', '200px')
    assert table.bounding_box()['height'] <= 200


def test_tabulator_max_height_unset(page):
    """
    If max_height is not set, Tabulator should not set it to null;
    else there's some recursion issues in the console and lag
    """
    df = pd.DataFrame({'col': np.random.random(100)})
    widget = Tabulator(df)

    serve_component(page, widget)

    table = page.locator('.pnx-tabulator')
    expect(table).to_have_css('max-height', 'none')
    assert table.bounding_box()['height'] >= 200


@pytest.mark.parametrize(
    'pagination', ('local', 'remote', None)
)
def test_tabulator_header_filter_no_horizontal_rescroll(page, df_mixed, pagination):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    col_name = 'newcol'
    df_mixed[col_name] = 'on'
    widget = Tabulator(
        df_mixed,
        width=width,
        widths=widths,
        header_filters={col_name: {'type': 'input', 'func': 'like'}},
        pagination=pagination
    )

    serve_component(page, widget)

    wait_for_table(page)
    table_holder = page.locator('.pnx-tabulator .tabulator-tableholder')
    # Setting scrollLeft is a no-op before the layout settles and a redraw
    # can reset it, so retry it.
    wait_until(lambda: table_holder.evaluate(
        "el => { el.scrollLeft = el.scrollWidth; return el.scrollLeft > 0 }"
    ), page)

    header = page.locator(
        f'.tabulator-col[tabulator-field="{col_name}"] '
        '.tabulator-header-filter input[type="search"]'
    )
    expect(header).to_have_count(1)
    header.click()
    header.fill('off')
    header.press('Enter')

    # With remote pagination current_view is None while the server recomputes it.
    wait_until(lambda: (view := widget.current_view) is not None and view.empty, page)

    # Focusing the filter scrolls it into view by a few pixels.
    wait_until(lambda: table_holder.evaluate(
        "el => el.scrollLeft >= el.scrollWidth - el.clientWidth - 10"
    ), page)


def test_tabulator_header_filter_always_visible(page, df_mixed):
    col_name = 'newcol'
    df_mixed[col_name] = 'on'
    widget = Tabulator(
        df_mixed,
        header_filters={col_name: {'type': 'input', 'func': 'like'}},
    )

    serve_component(page, widget)

    header = page.locator('input[type="search"]')
    expect(header).to_have_count(1)
    header.click()
    header.fill('off')
    header.press('Enter')

    wait_until(lambda: widget.current_view.empty, page)

    header = page.locator('input[type="search"]')
    expect(header).to_have_count(1)


@pytest.mark.parametrize('theme', Tabulator.param['theme'].objects)
def test_tabulator_theming(page, df_mixed, df_mixed_as_string, theme):
    # Subscribe the response events to check that the CSS is loaded
    responses = []
    page.on("response", lambda response: responses.append(response))
    widget = Tabulator(df_mixed, theme=theme)

    serve_component(page, widget)

    # Check that the whole table content is on the page
    table = page.locator('.pnx-tabulator.tabulator')
    expect(table).to_have_text(
        df_mixed_as_string,
        use_inner_text=True
    )
    found = False
    theme = _TABULATOR_THEMES_MAPPING.get(theme, theme)
    for response in responses:
        base = response.url.split('/')[-1]
        if base.startswith(('tabulator.min.css', f'tabulator_{theme}.min.css')):
            found = True
            break
    assert found
    assert response.status


def test_tabulator_fast_theme_tick_cross_colors(page, df_mixed):
    widget = Tabulator(df_mixed, theme='fast', formatters={'bool': 'tickCross'})

    serve_component(page, widget)

    icons = page.locator('.tabulator-cell[tabulator-field="bool"] svg path')
    expect(icons).to_have_count(len(df_mixed))
    expect(icons.first).to_have_css('fill', 'rgb(45, 194, 20)')
    expect(icons.last).to_have_css('fill', 'rgb(206, 21, 21)')


def test_tabulator_hidden_until_stylesheet_loads(page, df_mixed):
    # The theme CSS is also linked from the document head, and whether the
    # table then requests it again depends on the browser cache, so hold a
    # stylesheet only the table links.
    held = []
    page.route('https://example.com/held.css', lambda route: held.append(route))
    widget = Tabulator(df_mixed, stylesheets=['https://example.com/held.css'])

    serve_component(page, widget, wait=False)

    table = page.locator('.pnx-tabulator.tabulator')
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))
    # wait_until waits for the network to idle, which the held request prevents.
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert held
    page.wait_for_timeout(200)
    expect(table).to_have_css('visibility', 'hidden')

    for route in held:
        route.fulfill(content_type='text/css', body='.tabulator-cell { padding: 12px; }')

    expect(table).to_have_css('visibility', 'visible')
    widths = table.locator('.tabulator-col').evaluate_all(
        'cols => cols.map(c => c.getBoundingClientRect().width)'
    )
    page.wait_for_timeout(200)
    assert table.locator('.tabulator-col').evaluate_all(
        'cols => cols.map(c => c.getBoundingClientRect().width)'
    ) == widths


def test_tabulator_selection_selectable_by_default(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    assert widget.selectable
    # Click on the first row of the index column to select the row
    rows = page.locator('.tabulator-row')
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    wait_until(lambda: widget.selection == [0], page)
    assert 'tabulator-selected' in rows.first.get_attribute('class')
    for i in range(1, rows.count()):
        assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    expected_selected = df_mixed.loc[['idx0'], :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_selectable_one_at_a_time(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    # Click on the first row of the index column to select the row
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    wait_until(lambda: widget.selection == [0], page)
    expected_selected = df_mixed.loc[['idx0'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    # Click on the second row should deselect the first one
    page.locator('text="idx1"').click()
    wait_until(lambda: widget.selection == [1], page)
    expected_selected = df_mixed.loc[['idx1'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    for i in range(rows.count()):
        if i == 1:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    # Clicking again on the second row should not change anything
    page.locator('text="idx1"').click()
    wait_until(lambda: widget.selection == [1], page)
    assert widget.selected_dataframe.equals(expected_selected)
    for i in range(rows.count()):
        if i == 1:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')


def test_tabulator_selection_selectable_ctrl(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    # Click on the first row of the index column to select the row
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    # Click on the third row with CTRL pressed should add that row to the selection
    modifier = get_ctrl_modifier()
    page.locator("text=idx2").click(modifiers=[modifier])
    expected_selection = [0, 2]
    wait_until(lambda: widget.selection == expected_selection, page)
    expected_selected = df_mixed.loc[['idx0', 'idx2'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    for i in range(rows.count()):
        if i in expected_selection:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    # Clicking again on the third row with CTRL pressed should remove the row from the selection
    page.locator("text=idx2").click(modifiers=[modifier])
    expected_selection = [0]
    wait_until(lambda: widget.selection == expected_selection, page)
    expected_selected = df_mixed.loc[['idx0'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    for i in range(rows.count()):
        if i in expected_selection:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')


def test_tabulator_selection_selectable_shift(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    # Click on the first row of the index column to select the row
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    # Click on the third row with SHIFT pressed should select the 2nd row too
    page.locator("text=idx2").click(modifiers=['Shift'])
    expected_selection = [0, 1, 2]
    wait_until(lambda: widget.selection == expected_selection, page)
    expected_selected = df_mixed.loc['idx0':'idx2', :]
    assert widget.selected_dataframe.equals(expected_selected)
    for i in range(rows.count()):
        if i in expected_selection:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')


def test_tabulator_selection_selectable_disabled(page, df_mixed):
    widget = Tabulator(df_mixed, selectable=False)

    serve_component(page, widget)

    # Click on the first row of the index column
    rows = page.locator('.tabulator-row')
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    # Wait for a potential selection event to be propagated, this should not
    # be the case.
    page.wait_for_timeout(200)
    assert widget.selection == []
    assert widget.selected_dataframe.empty
    for i in range(rows.count()):
        assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')


def test_tabulator_selectable_disabled_rows_not_marked_selectable(page, df_mixed):
    widget = Tabulator(df_mixed, selectable=False)

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    expect(rows.first).to_be_visible()
    for i in range(rows.count()):
        assert 'tabulator-selectable' not in rows.nth(i).get_attribute('class')


def test_tabulator_selection_default_selection(page, df_mixed):
    selection = [0, 2]
    widget = Tabulator(df_mixed, selection=[0, 2])

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(len(df_mixed))

    # Check that the rows in the selection are selected in the front-end,
    # the initial selection is only applied once the table is laid out.
    for i in range(len(df_mixed)):
        if i in selection:
            expect(rows.nth(i)).to_contain_class('tabulator-selected')
        else:
            expect(rows.nth(i)).not_to_contain_class('tabulator-selected')
    expected_selected = df_mixed.loc[['idx0', 'idx2'], :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_selectable_checkbox_all(page, df_mixed):
    widget = Tabulator(df_mixed, selectable='checkbox')

    serve_component(page, widget)

    # Select the first checkbox and check it
    checkboxes = page.locator('input[type="checkbox"]')
    checkboxes.first.wait_for()
    checkboxes.first.check()
    # All the checkboxes should be checked
    for i in range(checkboxes.count()):
        assert checkboxes.nth(i).is_checked()
    # And all the rows should be selected
    rows = page.locator('.tabulator-row')
    for i in range(rows.count()):
        assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
    # The selection should have all the indexes
    wait_until(lambda: widget.selection == list(range(len(df_mixed))), page)
    assert widget.selected_dataframe.equals(df_mixed)


def test_tabulator_selection_selectable_checkbox_multiple(page, df_mixed):
    widget = Tabulator(df_mixed, selectable='checkbox')

    serve_component(page, widget)

    checkboxes = page.locator('input[type="checkbox"]')
    checkboxes.first.wait_for()
    checkboxes.nth(1).check()
    checkboxes.last.check()

    expected_selection = [0, len(df_mixed) - 1]

    for i in range(1, checkboxes.count()):
        if (i - 1) in expected_selection:
            assert checkboxes.nth(i).is_checked()
        else:
            assert not checkboxes.nth(i).is_checked()

    rows = page.locator('.tabulator-row')
    for i in range(rows.count()):
        if i in expected_selection:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')

    wait_until(lambda: widget.selection == expected_selection, page)
    expected_selected = df_mixed.iloc[expected_selection, :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_selectable_checkbox_single(page, df_mixed):
    widget = Tabulator(df_mixed, selectable='checkbox-single')

    serve_component(page, widget)

    checkboxes = page.locator('input[type="checkbox"]')
    expect(checkboxes).to_have_count(len(df_mixed))
    checkboxes.first.check()
    checkboxes.last.check()

    expected_selection = [0, len(df_mixed) - 1]

    for i in range(checkboxes.count()):
        if i in expected_selection:
            assert checkboxes.nth(i).is_checked()
        else:
            assert not checkboxes.nth(i).is_checked()

    rows = page.locator('.tabulator-row')
    for i in range(rows.count()):
        if i in expected_selection:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')

    wait_until(lambda: widget.selection == expected_selection, page)
    expected_selected = df_mixed.iloc[expected_selection, :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_selectable_toggle(page, df_mixed):
    widget = Tabulator(df_mixed, selectable='toggle')

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    # Click on the first row of the index column to select the row
    c0 = page.locator('text="idx0"')
    c0.wait_for()
    c0.click()
    for i in range(rows.count()):
        if i == 0:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    wait_until(lambda: widget.selection == [0], page)
    expected_selected = df_mixed.loc[['idx0'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    # Click on the second row, the first row should still be selected
    page.locator('text="idx1"').click()
    for i in range(rows.count()):
        if i in [0, 1]:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    wait_until(lambda: widget.selection == [0, 1], page)
    expected_selected = df_mixed.loc[['idx0', 'idx1'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    # Click on a selected row deselect it
    page.locator('text="idx1"').click()
    for i in range(rows.count()):
        if i == 0:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    wait_until(lambda: widget.selection == [0], page)
    expected_selected = df_mixed.loc[['idx0'], :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_selectable_rows(page, df_mixed):
    widget = Tabulator(df_mixed, selectable_rows=lambda df: [1])

    serve_component(page, widget)

    rows = page.locator('.tabulator-row')
    # Click on the first row of the index column to select the row
    c1 = page.locator('text="idx1"')
    c1.wait_for()
    c1.click()
    wait_until(lambda: widget.selection == [1], page)
    expected_selected = df_mixed.loc[['idx1'], :]
    assert widget.selected_dataframe.equals(expected_selected)
    # Click on the first row with CTRL pressed should NOT add that row to the selection
    # as this row is not selectable
    modifier = get_ctrl_modifier()
    page.locator("text=idx0").click(modifiers=[modifier])
    page.wait_for_timeout(200)
    assert widget.selection == [1]
    for i in range(rows.count()):
        if i == 1:
            assert 'tabulator-selected' in rows.nth(i).get_attribute('class')
        else:
            assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    assert widget.selected_dataframe.equals(expected_selected)


@pytest.mark.parametrize('pagination', ['remote', 'local', None])
def test_tabulator_selection_on_multi_index(page, pagination):
    index = pd.MultiIndex.from_tuples([(i, j) for i in range(10) for j in range(10)], names=["A", "B"])
    df = pd.DataFrame(index=index, data={"C": range(100)})

    widget = Tabulator(df, pagination=pagination, selectable='checkbox')

    serve_component(page, widget)

    checkboxes = page.locator('input[type="checkbox"]')
    expect(checkboxes).to_have_count(widget.initial_page_size+1 if pagination else len(df)+1)
    checkboxes.nth(1).check()
    checkboxes.nth(17).check()

    wait_until(lambda: widget.selection == [0, 16], page)


def test_tabulator_selection_add_filter(page):
    # https://github.com/holoviz/panel/issues/7505
    df = pd.DataFrame(
        {"col": ["a", "aa", "b", "bb", "bbb"]},
        index=["idx0", "idx1", "idx2", "idx3", "idx4"],
    )
    w_col = Select(value="b", options=["a", "b"])
    widget = Tabulator(df, selectable=1)

    def f(df, pattern):
        return df[df['col'].str.contains(pattern)]

    widget.add_filter(bind(f, pattern=w_col))

    serve_component(page, widget)

    # Click on the first row of the index column to select the row
    rows = page.locator('.tabulator-row')
    c0 = page.locator('text="idx2"')
    c0.wait_for()
    c0.click()
    wait_until(lambda: widget.selection == [2], page)
    assert 'tabulator-selected' in rows.first.get_attribute('class')
    for i in range(1, rows.count()):
        assert 'tabulator-selected' not in rows.nth(i).get_attribute('class')
    expected_selected = df.loc[['idx2'], :]
    assert widget.selected_dataframe.equals(expected_selected)


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content(page, df_mixed, embed_content):
    widget = Tabulator(
        df_mixed,
        row_content=lambda i: f"{i['str']}-row-content",
        embed_content=embed_content
    )

    serve_component(page, widget)

    expect(page.locator('text="►"')).to_have_count(len(df_mixed))

    expected_expanded = []
    for i in range(len(df_mixed)):
        page.locator('text="►"').first.click()

        row_content = page.locator(f'text="{df_mixed.iloc[i]["str"]}-row-content"')
        expect(row_content).to_have_count(1)

        closables = page.locator('text="▼"')
        expect(closables).to_have_count(i + 1)
        expect(row_content).to_be_visible()

        expected_expanded.append(i)
        wait_until(lambda: widget.expanded == expected_expanded, page)

    for i in range(len(df_mixed)):
        closables = page.locator('text="▼"')
        closables.first.click()

        row_content = page.locator(f'text="{df_mixed.iloc[i]["str"]}-row-content"')
        if embed_content:
            expect(row_content).not_to_be_visible()
        else:
            expect(row_content).to_have_count(0)

        expected_expanded.remove(i)
        wait_until(lambda: widget.expanded == expected_expanded, page)


def test_tabulator_row_content_expand_cell_class_and_aria(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        row_content=lambda i: f"{i['str']}-row-content",
        expanded=[1],
    )

    serve_component(page, widget)

    cells = page.locator('.tabulator-cell.pnx-expand')
    expect(cells).to_have_count(len(df_mixed))
    expect(cells.nth(0)).to_have_attribute('aria-expanded', 'false')
    expect(cells.nth(1)).to_have_attribute('aria-expanded', 'true')

    header = page.locator('.tabulator-col.pnx-expand')
    expect(header).not_to_have_class(re.compile('tabulator-sortable'))

    cells.nth(0).click()
    expect(cells.nth(0)).to_have_attribute('aria-expanded', 'true')
    wait_until(lambda: sorted(widget.expanded) == [0, 1], page)

    widget.expanded = []
    expect(page.locator('.tabulator-cell.pnx-expand[aria-expanded="true"]')).to_have_count(0)


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content_expand_from_python_init(page, df_mixed, embed_content):
    widget = Tabulator(
        df_mixed,
        row_content=lambda i: f"{i['str']}-row-content",
        expanded = [0, 2],
        embed_content=embed_content
    )

    serve_component(page, widget)

    for i in range(len(df_mixed)):
        row_content = page.locator(f'text="{df_mixed.iloc[i]["str"]}-row-content"')
        if i in widget.expanded:
            expect(row_content).to_have_count(1)
        else:
            expect(row_content).to_have_count(0)

    openables = page.locator('text="►"')
    closables = page.locator('text="▼"')
    expect(closables).to_have_count(len(widget.expanded))
    expect(openables).to_have_count(len(df_mixed) - len(widget.expanded))


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content_expand_from_python_after(page, df_mixed, embed_content):
    widget = Tabulator(
        df_mixed,
        row_content=lambda i: f"{i['str']}-row-content",
        embed_content=embed_content
    )

    serve_component(page, widget)

    # Expanding the rows after the server is launched
    widget.expanded = [0, 2]

    for i in range(len(df_mixed)):
        row_content = page.locator(f'text="{df_mixed.iloc[i]["str"]}-row-content"')
        if i in widget.expanded:
            expect(row_content).to_have_count(1)
        else:
            expect(row_content).to_have_count(0)

    expect(page.locator('text="▼"')).to_have_count(len(widget.expanded))
    expect(page.locator('text="►"')).to_have_count(len(df_mixed) - len(widget.expanded))

    widget.expanded = []

    expect(page.locator('text="▼"')).to_have_count(0)
    expect(page.locator('text="►"')).to_have_count(len(df_mixed))


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content_expand_after_filtered(page, df_mixed, embed_content):
    table = Tabulator(
        df_mixed,
        row_content=lambda e: f"Hello {e.int}",
        header_filters=True,
        embed_content=embed_content
    )

    serve_component(page, table)

    idx_filter = page.locator('.tabulator-col').nth(2).locator('input[type="search"]')
    idx_filter.click()
    idx_filter.fill('idx1')
    idx_filter.press('Enter')

    rows = page.locator('.tabulator-row')

    expect(rows).to_have_count(1)

    page.locator('.tabulator-row').nth(0).locator('.tabulator-cell').nth(1).click()

    expect(page.locator('.markdown')).to_have_text('Hello 2')

    idx_filter.click()
    idx_filter.fill('')
    idx_filter.press('Enter')

    expect(rows).to_have_count(4)

    expect(rows.nth(0).locator('.markdown')).to_have_count(0)
    expect(rows.nth(1).locator('.markdown')).to_have_text('Hello 2')


def test_tabulator_content_embed_remote_pagination(page):
    clicks = []
    widget = Tabulator(
        pd.DataFrame({'a': range(4)}), embed_content=True, pagination='remote', page_size=2,
        row_content=lambda row: Button(label=f'Row {row.a}', on_click=lambda _: clicks.append(row.a)),
    )

    serve_component(page, widget)
    page.evaluate("""() => {
      const view = Object.values(Bokeh.index)[0]
      view.model.source.properties.data.change.connect(() => {
        queueMicrotask(() => { window.rowLabel = view.get_child(0).label })
      })
    }""")

    page.locator('.tabulator-page', has_text='Next').click()
    cells = page.locator('.tabulator-cell[tabulator-field="a"]')
    expect(cells).to_have_text(['2', '3'])
    assert page.evaluate('window.rowLabel') == 'Row 2'
    page.locator('.tabulator-cell.pnx-expand').first.click()
    page.locator('.row-content button').click()

    wait_until(lambda: clicks == [2], page)


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content_follows_filtered_row(page, embed_content):
    widget = Tabulator(
        pd.DataFrame({'a': range(4)}), embed_content=embed_content, expanded=[2],
        row_content=lambda row: HTML('<input>'),
    )

    serve_component(page, widget)

    page.locator('.row-content input').fill('typed')

    widget.add_filter([2, 3], 'a')

    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(2)
    # The content is moved rather than rendered again
    expect(rows.nth(0).locator('.row-content input')).to_have_value('typed')
    expect(page.locator('.row-content')).to_have_count(1)


@pytest.mark.parametrize('embed_content', [False, True])
def test_tabulator_row_content_replaced_before_it_is_drawn(page, embed_content):
    widget = Tabulator(
        pd.DataFrame({'a': range(4), 'b': 'x'}), embed_content=embed_content,
        expanded=[0, 1, 2, 3], pagination='remote', page_size=2,
        row_content=lambda row: f'Row {row.a}',
    )

    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    serve_component(page, widget)

    contents = page.locator('.row-content')
    expect(contents).to_have_text(['Row 0', 'Row 1'])

    # Content is only drawn once the table itself has finished
    hold = '() => { Object.values(Bokeh.index)[0]._table_finished = () => false }'
    release = '() => { delete Object.values(Bokeh.index)[0]._table_finished }'

    page.evaluate(hold)
    widget.page = 2
    expect(page.locator('.tabulator-cell[tabulator-field="a"]')).to_have_text(['2', '3'])
    page.evaluate(release)
    expect(contents).to_have_text(['Row 2', 'Row 3'])

    # Replaces the rows but not their content
    page.evaluate(hold)
    for value in 'yz':
        widget.value = widget.value.assign(b=value)
        expect(page.locator('.tabulator-cell[tabulator-field="b"]')).to_have_text([value, value])
    page.evaluate(release)
    expect(contents).to_have_text(['Row 2', 'Row 3'])
    assert errors == []


def test_tabulator_row_content_custom_component(page):
    class Detail(JSComponent):

        text = param.String()

        _esm = """
        export function render({ model }) {
          const el = document.createElement('div')
          el.textContent = model.text
          return el
        }
        """

    widget = Tabulator(
        pd.DataFrame({'a': range(3)}), row_content=lambda row: Detail(text=f'Row {row.a}')
    )

    serve_component(page, widget)

    page.locator('.tabulator-cell.pnx-expand').nth(1).click()

    expect(page.locator('.row-content')).to_have_text(['Row 1'])


def test_tabulator_groups(page, df_mixed):
    widget = Tabulator(
        df_mixed,
        groups={'Group1': ['int', 'float'], 'Group2': ['date', 'datetime']},
    )

    serve_component(page, widget)

    expected_text = """
    index
    Group1
    int
    float
    str
    bool
    Group2
    date
    datetime
    idx0
    1
    3.14
    A
    2019-01-01
    2019-01-01 10:00:00
    idx1
    2
    6.28
    B
    2020-01-01
    2020-01-01 12:00:00
    idx2
    3
    9.42
    C
    2020-01-10
    2020-01-10 13:00:00
    idx3
    4
    -2.45
    D
    2019-01-10
    2020-01-15 13:00:00
    """

    expect(page.locator('.tabulator')).to_have_text(
        expected_text,
        use_inner_text=True,
    )

    expect(page.locator('.tabulator-col-group')).to_have_count(2)


def test_tabulator_groupby(page):
    df = pd.DataFrame({
        'cat1': ['A', 'B', 'A', 'A', 'B', 'B', 'B'],
        'cat2': ['X', 'X', 'X', 'X', 'Y', 'Y', 'Y'],
        'value': list(range(7)),
    })

    widget = Tabulator(df, groupby=['cat1', 'cat2'])

    serve_component(page, widget)

    expected_text = """
    index
    cat1
    cat2
    value
    cat1: A, cat2: X(3 items)
    0
    A
    X
    0
    2
    A
    X
    2
    3
    A
    X
    3
    cat1: B, cat2: X(1 item)
    1
    B
    X
    1
    cat1: B, cat2: Y(3 items)
    4
    B
    Y
    4
    5
    B
    Y
    5
    6
    B
    Y
    6
    """

    expect(page.locator('.tabulator')).to_have_text(
        expected_text,
        use_inner_text=True,
    )

    expect(page.locator('.tabulator-group')).to_have_count(3)


@pytest.mark.xfail(reason='See https://github.com/holoviz/panel/issues/3564')
def test_tabulator_hierarchical(page, df_multiindex):
    widget = Tabulator(df_multiindex, hierarchical=True)

    serve_component(page, widget)

    expect(page.locator('text="Index: groups | subgroups"')).to_have_count(1)

    for i in range(len(df_multiindex.index.get_level_values(0).unique())):
        gr = page.locator(f'text="group{i}"')
        expect(gr).to_have_count(1)
        expect(gr).to_be_visible()

    for i in range(len(df_multiindex.index.get_level_values(1).unique())):
        subgr = page.locator(f'text="subgroup{i}"')
        expect(subgr).to_have_count(0)

    # This fails
    page.locator("text=group1 >> div").first.click(timeout=2000)

    for i in range(len(df_multiindex.index.get_level_values(1).unique())):
        subgr = page.locator(f'text="subgroup{i}"')
        expect(subgr).to_have_count(1)
        expect(subgr).to_be_visible()


def test_tabulator_groupby_patch_regroups(page):
    df = pd.DataFrame({'g': ['a', 'b'] * 10, 'v': np.arange(20)})
    widget = Tabulator(df, groupby=['g'], height=600)

    serve_component(page, widget)

    groups = page.locator('.pnx-tabulator .tabulator-group')
    expect(groups).to_have_count(2)

    widget.patch({'g': [(0, 'b'), (2, 'b')]})

    expect(groups.filter(has_text='g: a')).to_contain_text('(8 items)')
    expect(groups.filter(has_text='g: b')).to_contain_text('(12 items)')


def test_tabulator_cell_click_event(page, df_mixed):
    widget = Tabulator(df_mixed)

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    page.locator('text="idx0"').click()
    wait_until(lambda: len(values) >= 1, page)
    assert values[-1] == ('index', 0, 'idx0')

    page.locator('text="A"').click()
    wait_until(lambda: len(values) >= 2, page)
    assert values[-1] == ('str', 0, 'A')


def test_tabulator_cell_click_event_disabled(page, df_mixed):
    widget = Tabulator(df_mixed, disabled=True)

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    page.locator('text="B"').click()
    wait_until(lambda: values == [('str', 1, 'B')], page)


def test_tabulator_edit_event(page, df_mixed):
    widget = Tabulator(df_mixed)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = page.locator('text="A"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("AA")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) >= 1, page)
    assert values[0] == ('str', 0, 'A', 'AA')
    assert df_mixed.at['idx0', 'str'] == 'AA'


def _tickcross_table(**kwargs):
    options = dict(
        editors={'Col1': {'type': 'tickCross'}},
        formatters={'Col1': {'type': 'tickCross'}},
        show_index=False,
    )
    options.update(kwargs)
    return Tabulator(**options)


def _tickcross_cell(page, field='Col1', row=0):
    return page.locator(f'.tabulator-cell[tabulator-field="{field}"]').nth(row)


def test_tabulator_edit_event_tickcross(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df, selectable='checkbox')

    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    box = cell.locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert not box.is_checked()
    cell.click()

    wait_until(lambda: len(edits) == 1, page)
    assert edits == [('Col1', 0, False, True)]
    assert widget.value.at[0, 'Col1'] == True
    assert box.is_checked()
    page.wait_for_timeout(200)
    assert len(edits) == 1


def test_tabulator_tickcross_validation_reject_and_correct(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(
        value=df,
        configuration={'columns': [{
            'field': 'Col1',
            'validator': [{
                'type': JSCode('function(cell, value) { return value !== true }'),
            }],
        }]},
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    box = cell.locator('input[type="checkbox"]')
    cell.click()
    expect(cell).to_have_class(re.compile(r'.*tabulator-validation-fail.*'))
    page.wait_for_timeout(200)
    assert edits == []
    assert widget.value.at[0, 'Col1'] == False

    page.keyboard.press('Escape')
    expect(box).to_have_count(1)
    assert not box.is_checked()
    assert widget.value.at[0, 'Col1'] == False

    cell.click()
    expect(cell).to_have_class(re.compile(r'.*tabulator-validation-fail.*'))
    # The rejected editor stays open with the proposed true value. Space corrects it to false.
    page.keyboard.press('Space')
    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    wait_until(lambda: not box.is_checked(), page)
    assert widget.value.at[0, 'Col1'] == False
    assert all(edit[3] is not True for edit in edits)


def test_tabulator_tickcross_validation_correct_without_rebuild(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(
        value=df,
        configuration={'columns': [{
            'field': 'Col1',
            'validator': [{
                'type': JSCode('function(cell, value) { return value !== true }'),
            }],
        }]},
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.click()
    expect(cell).to_have_class(re.compile(r'.*tabulator-validation-fail.*'))
    assert widget.value.at[0, 'Col1'] == False

    # Correct the rejected true value by toggling the still-open editor back to false.
    page.keyboard.press('Space')
    page.wait_for_timeout(200)
    # Space toggles true->false, which the validator accepts.
    wait_until(lambda: widget.value.at[0, 'Col1'] == False, page)
    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert not box.is_checked()


def test_tabulator_tickcross_rapid_clicks(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df)
    edits = []
    widget.on_edit(lambda e: edits.append(e.value))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.click()
    wait_until(lambda: len(edits) == 1, page)
    cell.click()
    wait_until(lambda: len(edits) == 2, page)
    cell.click()
    wait_until(lambda: len(edits) == 3, page)
    assert edits == [True, False, True]
    assert widget.value.at[0, 'Col1'] == True
    assert cell.locator('input[type="checkbox"]').is_checked()


def test_tabulator_tickcross_cancelled_pointer_does_not_stale_toggle(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df, disabled=True)
    edits = []
    widget.on_edit(lambda e: edits.append(e.value))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    box = bounding_boxes(page, cell)[0]
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.down()
    page.mouse.move(0, 0)
    page.mouse.up()
    page.wait_for_timeout(100)

    widget.disabled = False
    page.wait_for_timeout(200)
    cell = _tickcross_cell(page)
    cell.focus()
    page.wait_for_timeout(100)
    assert widget.value.at[0, 'Col1'] == False
    assert edits == []

    page.keyboard.press('Space')
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [True]
    assert widget.value.at[0, 'Col1'] == True


def test_tabulator_tickcross_mouse_then_keyboard(page):
    df = pd.DataFrame({'Col1': [False], 'Col2': ['A']})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}, 'Col2': {'type': 'input'}},
        formatters={'Col1': {'type': 'tickCross'}},
        show_index=False,
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.click()
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [('Col1', True)]

    page.wait_for_timeout(200)
    assert edits == [('Col1', True)]
    assert widget.value.at[0, 'Col1'] == True
    _tickcross_cell(page).focus()
    page.keyboard.press('Space')
    wait_until(lambda: len(edits) == 2, page)
    assert edits == [('Col1', True), ('Col1', False)]
    assert widget.value.at[0, 'Col1'] == False
    assert not _tickcross_cell(page).locator('input[type="checkbox"]').is_checked()


def test_tabulator_tickcross_keyboard_navigation(page):
    df = pd.DataFrame({'Col1': [False], 'Col2': ['A']})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}, 'Col2': {'type': 'input'}},
        formatters={'Col1': {'type': 'tickCross'}},
        show_index=False,
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.focus()
    expect(cell.locator('input[type="checkbox"]')).to_have_count(1)
    page.keyboard.press('Space')
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [('Col1', True)]
    assert widget.value.at[0, 'Col1'] == True
    focused_in_table = page.evaluate(
        """() => {
            const host = document.querySelector('.bk-panel-models-tabulator-DataTabulator')
            const active = host && host.shadowRoot && host.shadowRoot.activeElement
            return !!(active && active.closest('.tabulator'))
        }"""
    )
    assert focused_in_table

    page.keyboard.press('Tab')
    editable = page.locator('.tabulator-cell[tabulator-field="Col2"] input')
    expect(editable).to_have_count(1)
    page.keyboard.press('Shift+Tab')
    expect(_tickcross_cell(page).locator('input[type="checkbox"]')).to_have_count(1)
    page.keyboard.press('Enter')
    page.wait_for_timeout(200)
    assert widget.value.at[0, 'Col2'] == 'A'


def test_tabulator_tickcross_disabled_refresh(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df, disabled=True)

    serve_component(page, widget)

    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_be_disabled()
    widget.disabled = False
    page.wait_for_timeout(200)
    expect(box).to_be_enabled()
    _tickcross_cell(page).click()
    wait_until(lambda: widget.value.at[0, 'Col1'] == True, page)


def test_tabulator_tickcross_disable_during_edit(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df)
    edits = []
    widget.on_edit(lambda e: edits.append(e.value))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.focus()
    expect(cell.locator('input[type="checkbox"]')).to_have_count(1)
    widget.disabled = True
    page.wait_for_timeout(200)
    page.keyboard.press('Space')
    page.keyboard.press('Enter')
    page.wait_for_timeout(200)
    assert edits == []
    assert widget.value.at[0, 'Col1'] == False


def test_tabulator_tickcross_row_dependent_editable(page):
    df = pd.DataFrame({'Col1': [False], 'ok': [False]})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}, 'ok': {'type': 'tickCross'}},
        formatters={'Col1': {'type': 'tickCross'}, 'ok': {'type': 'tickCross'}},
        editables={'Col1': JSCode('function(cell) { return cell.getRow().getData().ok }'), 'ok': True},
        show_index=False,
    )

    serve_component(page, widget)

    flag = _tickcross_cell(page, 'Col1')
    expect(flag.locator('input[type="checkbox"]')).to_be_disabled()
    _tickcross_cell(page, 'ok').click()
    wait_until(lambda: widget.value.at[0, 'ok'] == True, page)
    expect(_tickcross_cell(page, 'Col1').locator('input[type="checkbox"]')).to_be_enabled()
    _tickcross_cell(page, 'Col1').click()
    wait_until(lambda: widget.value.at[0, 'Col1'] == True, page)


def test_tabulator_tickcross_multiple_rows(page):
    df = pd.DataFrame({'Col1': [False, True, False]})
    widget = _tickcross_table(value=df)
    edits = []
    widget.on_edit(lambda e: edits.append((e.row, e.value)))

    serve_component(page, widget)

    _tickcross_cell(page, row=0).click()
    wait_until(lambda: len(edits) == 1, page)
    _tickcross_cell(page, row=2).click()
    wait_until(lambda: len(edits) == 2, page)
    assert edits == [(0, True), (2, True)]
    assert list(widget.value['Col1']) == [True, True, True]
    assert _tickcross_cell(page, row=0).locator('input[type="checkbox"]').is_checked()
    assert _tickcross_cell(page, row=1).locator('input[type="checkbox"]').is_checked()
    assert _tickcross_cell(page, row=2).locator('input[type="checkbox"]').is_checked()


def test_tabulator_tickcross_stock_fallback_and_defaults(page):
    df = pd.DataFrame({
        'custom': [True],
        'empty': [None],
        'tri': [False],
        'true_value': [1],
        'false_value': [0],
    })
    widget = Tabulator(
        df,
        editors={
            'custom': {'type': 'tickCross'},
            'empty': {'type': 'tickCross'},
            'tri': {'type': 'tickCross', 'tristate': True},
            'true_value': {'type': 'tickCross', 'trueValue': 1},
            'false_value': {'type': 'tickCross', 'falseValue': 0},
        },
        formatters={
            'custom': {'type': 'tickCross', 'tickElement': '<span>Y</span>'},
            'empty': {'type': 'tickCross', 'allowEmpty': True},
            'tri': {'type': 'tickCross'},
            'true_value': {'type': 'tickCross'},
            'false_value': {'type': 'tickCross'},
        },
        show_index=False,
    )
    serve_component(page, widget)
    for field in ('custom', 'empty', 'tri', 'true_value', 'false_value'):
        expect(page.locator(f'.tabulator-cell[tabulator-field="{field}"] input[type="checkbox"]')).to_have_count(0)
    expect(page.locator('.tabulator-cell[tabulator-field="custom"]')).to_contain_text('Y')


def test_tabulator_tickcross_explicit_defaults_stay_custom(page):
    df = pd.DataFrame({'Col1': [False]})
    default_tick = (
        '<svg enable-background="new 0 0 24 24" height="14" width="14" viewBox="0 0 24 24" xml:space="preserve" >'
        '<path fill="#2DC214" clip-rule="evenodd" d="M21.652,3.211c-0.293-0.295-0.77-0.295-1.061,0L9.41,14.34  '
        'c-0.293,0.297-0.771,0.297-1.062,0L3.449,9.351C3.304,9.203,3.114,9.13,2.923,9.129C2.73,9.128,2.534,9.201,2.387,9.351  '
        'l-2.165,1.946C0.078,11.445,0,11.63,0,11.823c0,0.194,0.078,0.397,0.223,0.544l4.94,5.184c0.292,0.296,0.771,0.776,1.062,1.07  '
        'l2.124,2.141c0.292,0.293,0.769,0.293,1.062,0l14.366-14.34c0.293-0.294,0.293-0.777,0-1.071L21.652,3.211z" fill-rule="evenodd"/></svg>'
    )
    widget = _tickcross_table(
        value=df,
        formatters={'Col1': {'type': 'tickCross', 'tickElement': default_tick, 'allowEmpty': False}},
    )
    serve_component(page, widget)
    expect(_tickcross_cell(page).locator('input[type="checkbox"]')).to_have_count(1)


def test_tabulator_tickcross_element_attributes_and_string_one(page):
    df = pd.DataFrame({'Col1': ['1']})
    widget = _tickcross_table(
        value=df,
        editors={'Col1': {'type': 'tickCross', 'elementAttributes': {'aria-label': 'Flag', '+class': ' extra'}}},
    )
    serve_component(page, widget)
    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert box.is_checked()
    assert box.get_attribute('aria-label') == 'Flag'
    assert 'extra' in (box.get_attribute('class') or '')


def test_tabulator_tickcross_on_click(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(value=df)
    clicks = []
    widget.on_click(lambda e: clicks.append((e.column, e.row)))

    serve_component(page, widget)
    _tickcross_cell(page).click()
    wait_until(lambda: len(clicks) >= 1, page)
    assert clicks[0] == ('Col1', 0)
    page.wait_for_timeout(200)
    assert clicks == [('Col1', 0)]


def test_tabulator_tickcross_string_one_click_updates_value(page):
    df = pd.DataFrame({'Col1': pd.Series(['1'], dtype=object)})
    widget = _tickcross_table(value=df, selectable=False)
    edits = []
    widget.on_edit(lambda e: edits.append((e.old, e.value)))

    serve_component(page, widget)

    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert box.is_checked()

    _tickcross_cell(page).click()
    wait_until(lambda: len(edits) == 1, page)
    # A displayed checked "1" toggles off and stays a string.
    assert edits == [('1', '0')]
    assert widget.value.at[0, 'Col1'] == '0'
    assert isinstance(widget.value.at[0, 'Col1'], str)
    assert not _tickcross_cell(page).locator('input[type="checkbox"]').is_checked()


def test_tabulator_tickcross_stock_fallback_string_one_click(page):
    df = pd.DataFrame({'Col1': pd.Series(['1'], dtype=object)})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}},
        formatters={'Col1': {'type': 'tickCross', 'allowEmpty': True}},
        show_index=False,
        selectable=False,
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.old, e.value)))

    serve_component(page, widget)

    expect(_tickcross_cell(page).locator('input[type="checkbox"]')).to_have_count(0)
    _tickcross_cell(page).click()
    page.wait_for_timeout(400)
    # Stock editor treats "1" as unchecked and does not commit on the opening click.
    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert not box.is_checked()
    assert edits == []
    assert widget.value.at[0, 'Col1'] == '1'


def test_tabulator_tickcross_string_one_stringdtype_update(page):
    df = pd.DataFrame({'Col1': ['1']})
    widget = _tickcross_table(value=df, selectable=False)
    edits = []
    widget.on_edit(lambda e: edits.append((e.old, e.value)))

    serve_component(page, widget)

    box = _tickcross_cell(page).locator('input[type="checkbox"]')
    expect(box).to_have_count(1)
    assert box.is_checked()
    _tickcross_cell(page).click()
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [('1', '0')]
    assert widget.value.at[0, 'Col1'] == '0'
    assert isinstance(widget.value['Col1'].dtype, pd.StringDtype)
    assert not _tickcross_cell(page).locator('input[type="checkbox"]').is_checked()

    # Toggling back on keeps the string vocabulary.
    _tickcross_cell(page).click()
    wait_until(lambda: len(edits) == 2, page)
    assert edits[1] == ('0', '1')
    assert widget.value.at[0, 'Col1'] == '1'
    assert isinstance(widget.value['Col1'].dtype, pd.StringDtype)


def test_tabulator_tickcross_selection_and_toggle(page):
    df = pd.DataFrame({'Col1': [False, True], 'Col2': ['A', 'B']})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}},
        formatters={'Col1': {'type': 'tickCross'}},
        show_index=True,
        selectable=True,
    )
    edits = []
    clicks = []
    widget.on_edit(lambda e: edits.append((e.row, e.column, e.value)))
    widget.on_click(lambda e: clicks.append((e.row, e.column)))

    serve_component(page, widget)

    _tickcross_cell(page, row=0).click()
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [(0, 'Col1', True)]
    assert widget.value.at[0, 'Col1'] == True
    wait_until(lambda: widget.selection == [0], page)
    page.wait_for_timeout(300)
    assert clicks == [(0, 'Col1')]
    selection_after_checkbox = list(widget.selection)

    page.locator('.tabulator-cell[tabulator-field="index"]').nth(1).click()
    wait_until(lambda: widget.selection == [1], page)
    assert widget.value.at[1, 'Col2'] == 'B'

    _tickcross_cell(page, row=1).click()
    wait_until(lambda: len(edits) == 2, page)
    assert edits == [(0, 'Col1', True), (1, 'Col1', False)]
    assert list(widget.value['Col1']) == [True, False]
    page.wait_for_timeout(300)
    # Clicking the checkbox selects its row like any other cell click.
    assert selection_after_checkbox == [0]
    assert widget.selection == [1]
    assert clicks == [(0, 'Col1'), (1, 'index'), (1, 'Col1')]


def test_tabulator_tickcross_stock_fallback_selection(page):
    df = pd.DataFrame({'Col1': [False, True], 'Col2': ['A', 'B']})
    widget = Tabulator(
        df,
        editors={'Col1': {'type': 'tickCross'}},
        formatters={'Col1': {'type': 'tickCross', 'allowEmpty': True}},
        show_index=True,
        selectable=True,
    )

    serve_component(page, widget)

    expect(page.locator('.tabulator-cell[tabulator-field="Col1"] input[type="checkbox"]')).to_have_count(0)
    _tickcross_cell(page, row=0).click()
    page.wait_for_timeout(300)
    stock_selection = list(widget.selection)

    page.locator('.tabulator-cell[tabulator-field="index"]').nth(1).click()
    wait_until(lambda: widget.selection == [1], page)
    assert stock_selection == [0]


def test_tabulator_tickcross_highlight_validation(page):
    df = pd.DataFrame({'Col1': [False]})
    widget = _tickcross_table(
        value=df,
        selectable=False,
        configuration={
            'validationMode': 'highlight',
            'columns': [{
                'field': 'Col1',
                'validator': [{
                    'type': JSCode('function(cell, value) { return value !== true }'),
                }],
            }],
        },
    )
    edits = []
    widget.on_edit(lambda e: edits.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = _tickcross_cell(page)
    cell.click()
    wait_until(lambda: widget.value.at[0, 'Col1'] == True, page)
    wait_until(lambda: len(edits) == 1, page)
    assert edits == [('Col1', 0, False, True)]
    expect(cell).to_have_class(re.compile(r'.*tabulator-validation-fail.*'))
    expect(cell).not_to_have_class(re.compile(r'.*tabulator-editing.*'))
    assert _tickcross_cell(page).locator('input[type="checkbox"]').is_checked()


def test_tabulator_tickcross_two_tables(page):
    widget_a = _tickcross_table(value=pd.DataFrame({'Col1': [False, True]}), selectable=False)
    widget_b = _tickcross_table(value=pd.DataFrame({'Col1': [True, False]}), selectable=False)
    edits_a = []
    edits_b = []
    widget_a.on_edit(lambda e: edits_a.append((e.row, e.value)))
    widget_b.on_edit(lambda e: edits_b.append((e.row, e.value)))

    serve_component(page, Column(widget_a, widget_b))

    tables = page.locator('.tabulator')
    expect(tables).to_have_count(2)
    cell_a = tables.nth(0).locator('.tabulator-cell[tabulator-field="Col1"]')
    cell_b = tables.nth(1).locator('.tabulator-cell[tabulator-field="Col1"]')

    cell_a.nth(0).click()
    wait_until(lambda: len(edits_a) == 1, page)
    assert edits_a == [(0, True)]
    assert list(widget_a.value['Col1']) == [True, True]
    assert list(widget_b.value['Col1']) == [True, False]
    assert edits_b == []

    cell_b.nth(1).click()
    wait_until(lambda: len(edits_b) == 1, page)
    assert edits_b == [(1, True)]
    assert list(widget_b.value['Col1']) == [True, True]
    assert list(widget_a.value['Col1']) == [True, True]

    cell_a.nth(0).focus()
    page.keyboard.press('Space')
    wait_until(lambda: len(edits_a) == 2, page)
    assert edits_a == [(0, True), (0, False)]
    assert list(widget_a.value['Col1']) == [False, True]
    assert list(widget_b.value['Col1']) == [True, True]
    assert edits_b == [(1, True)]

    cell_b.nth(0).focus()
    page.keyboard.press('Space')
    wait_until(lambda: len(edits_b) == 2, page)
    assert edits_b == [(1, True), (0, False)]
    assert list(widget_b.value['Col1']) == [False, True]
    assert list(widget_a.value['Col1']) == [False, True]

    cell_a.nth(1).click()
    wait_until(lambda: len(edits_a) == 3, page)
    cell_b.nth(1).click()
    wait_until(lambda: len(edits_b) == 3, page)
    assert list(widget_a.value['Col1']) == [False, False]
    assert list(widget_b.value['Col1']) == [False, False]


def test_tabulator_edit_event_abort(page, df_mixed):
    widget = Tabulator(df_mixed)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    cell = page.locator('text="3.14"')
    cell.click()
    editable_cell = page.locator('input[type="number"]')
    editable_cell.fill('0')
    editable_cell.press('Escape')

    expect(cell).to_contain_text('3.14')

    page.wait_for_timeout(200)

    assert values == []


def test_tabulator_edit_event_empty_to_nan(page, df_mixed):
    widget = Tabulator(df_mixed)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    wait_for_table(page)
    cell = page.locator('text="3.14"')
    cell.click()
    editable_cell = page.locator('input[type="number"]')
    editable_cell.fill('')
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    assert values[0][:-1] == ('float', 0, 3.14)
    assert np.isnan(values[0][-1])
    assert page.query_selector('text="-"') is not None


def test_tabulator_edit_masked_int_clear_cell_to_na(page):
    df = pd.DataFrame({'A': pd.array([1, 2, 3], dtype='Int64')})
    widget = Tabulator(df)

    serve_component(page, widget)

    cell = page.locator('.tabulator-cell[tabulator-field="A"]').nth(1)
    cell.click()
    editable_cell = page.locator('input[type="number"]')
    editable_cell.fill('')
    editable_cell.press('Enter')

    wait_until(lambda: widget.value['A'].isna().tolist() == [False, True, False], page)
    assert widget.value['A'].dtype == pd.Int64Dtype()
    assert widget.value['A'].iloc[1] is pd.NA


@pytest.mark.parametrize('pagination', ['remote', 'local'])
def test_tabulator_pagination(page, df_mixed, pagination):
    page_size = 2
    widget = Tabulator(df_mixed, pagination=pagination, page_size=page_size)

    serve_component(page, widget)

    counts = count_per_page(len(df_mixed), page_size)
    i = 0
    while True:
        wait_until(lambda: widget.page == i + 1, page)  # noqa: B023
        rows = page.locator('.tabulator-row')
        expect(rows).to_have_count(counts[i])
        assert page.locator(f'[aria-label="Show Page {i+1}"]').count() == 1
        df_page = df_mixed.iloc[i * page_size: (i + 1) * page_size]
        for idx in df_page.index:
            expect(page.locator(f'text="{idx}"')).to_have_count(1)
        if i < len(counts) - 1:
            page.locator(f'[aria-label="Show Page {i+2}"]').click()
            i += 1
        else:
            break


def test_tabulator_pagination_programmatic_update(page, df_mixed):
    widget = Tabulator(df_mixed, pagination='local', page_size=2)

    serve_component(page, widget)

    widget.page = 2

    expect(page.locator('.tabulator-page.active')).to_have_text('2')


@pytest.mark.parametrize('pagination', [None, 'local', 'remote'])
def test_tabulator_remove_widget_filter(page, pagination):
    region = Select(options=['East', 'West'], value='East')
    table = Tabulator(
        pd.DataFrame({'region': ['East', 'West', 'East'], 'sales': [100, 200, 300]}),
        pagination=pagination, page_size=10
    )
    table.add_filter(region, 'region')
    remove = Button(label='Remove region filter')
    remove.on_click(lambda event: table.remove_filter(region))
    serve_component(page, Column(region, remove, table))

    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(2)
    page.get_by_role('button', name='Remove region filter', exact=True).click()
    expect(rows).to_have_count(3)

    page.locator('select').select_option(label='West')
    wait_until(lambda: region.value == 'West', page)
    expect(rows).to_have_count(3)
    pd.testing.assert_frame_equal(table.current_view, table.value)


def test_tabulator_filter_constant_scalar(page, df_mixed):
    widget = Tabulator(df_mixed)

    fltr, col = 'A', 'str'
    widget.add_filter(fltr, col)

    serve_component(page, widget)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(1)

    assert page.locator('text="A"').count() == 1
    assert page.locator('text="B"').count() == 0

    expected_current_view = df_mixed.loc[ df_mixed[col] == fltr, :]
    assert widget.current_view.equals(expected_current_view)


def test_tabulator_filter_constant_list(page, df_mixed):
    widget = Tabulator(df_mixed)

    fltr, col = ['A', 'B'], 'str'
    widget.add_filter(fltr, col)

    serve_component(page, widget)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(2)

    assert page.locator('text="A"').count() == 1
    assert page.locator('text="B"').count() == 1
    assert page.locator('text="C"').count() == 0

    expected_current_view = df_mixed.loc[df_mixed[col].isin(fltr), :]
    assert widget.current_view.equals(expected_current_view)


def test_tabulator_filter_constant_tuple_range(page, df_mixed):
    widget = Tabulator(df_mixed)

    fltr, col = (1, 2), 'int'
    widget.add_filter(fltr, col)

    serve_component(page, widget)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(2)

    assert page.locator('text="A"').count() == 1
    assert page.locator('text="B"').count() == 1
    assert page.locator('text="C"').count() == 0

    expected_current_view = df_mixed.loc[(df_mixed[col] >= fltr[0]) & (df_mixed[col] <= fltr[1]), : ]
    assert widget.current_view.equals(expected_current_view)


def test_tabulator_filter_param(page, df_mixed):
    widget = Tabulator(df_mixed)

    class P(param.Parameterized):
        s = param.String()

    filt_val, filt_col = 'A', 'str'
    p = P(s=filt_val)
    widget.add_filter(p.param['s'], column=filt_col)

    serve_component(page, widget)

    df_filtered = df_mixed.loc[df_mixed[filt_col] == filt_val, :]

    wait_until(lambda: widget.current_view.equals(df_filtered), page)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(len(df_filtered))

    for filt_val in ['B', 'NOT']:
        p.s = filt_val
        df_filtered = df_mixed.loc[df_mixed[filt_col] == filt_val, :]

        wait_until(lambda: widget.current_view.equals(df_filtered), page)  # noqa: B023

        # Check the table has the right number of rows
        expect(page.locator('.tabulator-row')).to_have_count(len(df_filtered))


def test_tabulator_filter_bound_function(page, df_mixed):
    widget = Tabulator(df_mixed)

    def filt_(df, val):
        return df[df['str'] == val]

    filt_val = 'A'
    w_filter = Select(value='A', options=['A', 'B', ''])
    widget.add_filter(bind(filt_, val=w_filter))

    serve_component(page, widget)

    df_filtered = filt_(df_mixed, w_filter.value)

    wait_until(lambda: widget.current_view.equals(df_filtered), page)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(len(df_filtered))

    for filt_val in w_filter.options[1:]:
        w_filter.value = filt_val
        df_filtered = filt_(df_mixed, filt_val)

        wait_until(lambda: widget.current_view.equals(df_filtered), page)  # noqa: B023

        # Check the table has the right number of rows
        expect(page.locator('.tabulator-row')).to_have_count(len(df_filtered))


@pytest.mark.parametrize(
    'cols',
    [
        ['int', 'float', 'str', 'bool'],
        pytest.param(['date', 'datetime'], marks=pytest.mark.xfail(reason='See https://github.com/holoviz/panel/issues/3655')),
    ],
)
def test_tabulator_header_filters_default(page, df_mixed, cols):
    df_mixed = df_mixed[cols]
    widget = Tabulator(df_mixed, header_filters=True)

    serve_component(page, widget)

    # Check that all the columns have a header filter, including the index column
    expect(page.locator('.tabulator-header-filter')).to_have_count(len(cols) + 1)

    # Check the table has the right number of rows, i.e. no filter is applied by default
    expect(page.locator('.tabulator-row')).to_have_count(len(df_mixed))

    assert widget.filters == []
    assert widget.current_view.equals(df_mixed)


@pytest.mark.parametrize(
    ('index', 'expected_selector'),
    (
        (['idx0', 'idx1'], 'input[type="search"]'),
        ([0, 1], 'input[type="number"]'),
        (np.array([0, 1], dtype=np.uint64), 'input[type="number"]'),
        ([0.1, 1.1], 'input[type="number"]'),
    ),
)
def test_tabulator_header_filters_default_index(page, index, expected_selector):
    df = pd.DataFrame(index=index)
    widget = Tabulator(df, header_filters=True)

    serve_component(page, widget)

    # The number columns (unit, int and float) are expected to have a number input
    expect(page.locator(expected_selector)).to_have_count(1)


def test_tabulator_header_filters_init_from_editors(page, df_mixed):
    df_mixed = df_mixed[['float']]
    editors = {
        'float': {'type': 'number', 'step': 0.5},
        'str': {'type': 'autocomplete', 'values': True}
    }
    widget = Tabulator(df_mixed, header_filters=True, editors=editors)

    serve_component(page, widget)

    number_header = page.locator('input[type="number"]')
    expect(number_header).to_have_count(1)
    assert number_header.get_attribute('step') == '0.5'


def test_tabulator_header_filters_init_explicitly(page, df_mixed):
    header_filters = {
        'float': {'type': 'number', 'func': '>=', 'placeholder': 'Placeholder float'},
        'str': {'type': 'input', 'func': 'like', 'placeholder': 'Placeholder str'},
    }
    widget = Tabulator(df_mixed, header_filters=header_filters)

    serve_component(page, widget)

    # Check that only the columns explicitly given a header filter spec have a header filter
    expect(page.locator('.tabulator-header-filter')).to_have_count(len(header_filters))

    number_header = page.locator('input[type="number"]')
    expect(number_header).to_have_count(1)
    assert number_header.get_attribute('placeholder') == 'Placeholder float'
    str_header = page.locator('input[type="search"]')
    expect(str_header).to_have_count(1)
    assert str_header.get_attribute('placeholder') == 'Placeholder str'


def test_tabulator_header_filters_set_from_client(page, df_mixed):
    header_filters = {
        'float': {'type': 'number', 'func': '>=', 'placeholder': 'Placeholder float'},
        'str': {'type': 'input', 'func': 'like', 'placeholder': 'Placeholder str'},
    }
    widget = Tabulator(df_mixed, header_filters=header_filters)

    serve_component(page, widget)

    number_header = page.locator('input[type="number"]')
    number_header.click()
    val, cmp, col = '0', '>=', 'float'
    number_header.fill(val)
    number_header.press('Enter')
    query1 = f'{col} {cmp} {val}'
    expected_filter_df = df_mixed.query(query1)
    expected_filter1 = {'field': col, 'type': cmp, 'value': val}
    expect(page.locator('.tabulator-row')).to_have_count(len(expected_filter_df))
    wait_until(lambda: widget.filters == [expected_filter1], page)
    wait_until(lambda: widget.current_view.equals(expected_filter_df), page)

    str_header = page.locator('input[type="search"]')
    str_header.click()
    val, cmp, col = 'A', 'like', 'str'
    str_header.fill(val)
    str_header.press('Enter')
    query2 = f'{col} == {val!r}'
    expected_filter_df = df_mixed.query(f'{query1} and {query2}')
    expected_filter2 = {'field': col, 'type': cmp, 'value': val}
    expect(page.locator('.tabulator-row')).to_have_count(len(expected_filter_df))
    wait_until(lambda: widget.filters == [expected_filter1, expected_filter2], page)
    wait_until(lambda: widget.current_view.equals(expected_filter_df), page)


def test_tabulator_header_filters_multiselect(page, df_mixed):
    header_filters = {
        'str': {
            'type': 'list',
            'func': 'in',
            'valuesLookup': True,
            'autocomplete': False,
            'multiselect': True
        },
    }
    widget = Tabulator(df_mixed, header_filters=header_filters, widths=dict(str=200))

    serve_component(page, widget)

    str_header = page.locator('input[type="search"]')
    str_header.click()
    expect(page.locator('.tabulator-edit-list')).to_have_count(1)
    page.wait_for_timeout(150)
    cmp, col = 'in', 'str'
    val = ['A', 'D']
    for v in val:
        item = page.locator('.tabulator-edit-list-item', has_text=v)
        expect(item).to_have_count(1)
        item.first.evaluate("el => el.click()")
    # Validating the filters doesn't have a very nice behavior, you need to lose
    # focus on the multiselect by clicking somewhere else.
    # Delay required before clicking for the focus to be lost and the filters accounted for.
    # Keep this local to the test: resize redraw can race this blur action in CI.
    page.wait_for_timeout(350)
    page.locator('[tabulator-field="int"][role=gridcell]').first.click(force=True)
    expected_filter_df = df_mixed.query(f'{col} {cmp} {val}')
    expected_filter = {'field': col, 'type': cmp, 'value': val}
    expect(page.locator('.tabulator-row')).to_have_count(len(expected_filter_df))
    wait_until(lambda: widget.filters == [expected_filter], page)
    wait_until(lambda: widget.current_view.equals(expected_filter_df), page)


def test_tabulator_header_filters_list_choose_selected_value_clears_filter(page):
    df = pd.DataFrame({'str': ['AAA', 'AA', 'BBB', 'BB']})
    editors = {'str': {'type': 'list', 'valuesLookup': True, 'clearable': True}}
    widget = Tabulator(df, editors=editors, header_filters=True, widths=200)

    serve_component(page, widget)

    header = page.locator('.tabulator-col[tabulator-field="str"] .tabulator-header-filter input')
    header.click()
    page.locator('.tabulator-edit-list-item', has_text='AAA').click()
    expect(page.locator('.tabulator-row')).to_have_count(1)
    wait_until(lambda: len(widget.current_view) == 1, page)

    header.click()
    page.locator('.tabulator-edit-list-item.active', has_text='AAA').click()
    expect(page.locator('.tabulator-row')).to_have_count(4)
    wait_until(lambda: len(widget.current_view) == 4, page)


def test_tabulator_download(page, df_mixed, df_mixed_as_string):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    # Check that the whole table content is on the page, just
    # to make sure the page is loaded before triggering the
    # download.
    table = page.locator('.tabulator')
    expect(table).to_have_text(
        df_mixed_as_string,
        use_inner_text=True
    )

    # Start waiting for the download
    with page.expect_download() as download_info:
        widget.download()
    download = download_info.value
    # Wait for the download process to complete
    path = download.path()

    saved_df = pd.read_csv(path, index_col='index')
    # Some transformations required to reform the dataframe as the original one.
    saved_df['date'] = pd.to_datetime(saved_df['date'], unit='ms')
    saved_df['date'] = [d.to_pydatetime().date() for d in saved_df['date']]
    saved_df['datetime'] = pd.to_datetime(saved_df['datetime'], unit='ms').astype(df_mixed['datetime'].dtype)
    saved_df.index.name = None

    pd.testing.assert_frame_equal(df_mixed, saved_df)


def test_tabulator_streaming_default(page):
    df = pd.DataFrame(np.random.random((3, 2)), columns=['A', 'B'])
    widget = Tabulator(df)

    serve_component(page, widget)

    page.wait_for_timeout(100)

    expect(page.locator('.tabulator-row')).to_have_count(len(df))

    height_start = page.locator('.pnx-tabulator.tabulator').bounding_box()['height']

    def stream_data():
        widget.stream(df)  # follow is True by default

    repetitions = 3
    state.add_periodic_callback(stream_data, period=100, count=repetitions)

    expected_len = len(df) * (repetitions + 1)
    expect(page.locator('.tabulator-row')).to_have_count(expected_len)
    assert len(widget.value) == expected_len
    assert widget.current_view.equals(widget.value)

    assert page.locator('.pnx-tabulator.tabulator').bounding_box()['height'] > height_start


@pytest.mark.parametrize('pagination', ['remote', 'local'])
def test_tabulator_streaming_follow_pagination(page, pagination):
    df = pd.DataFrame(np.random.random((3, 2)), columns=['A', 'B'])
    widget = Tabulator(df, pagination=pagination, page_size=3)

    serve_component(page, widget)

    expect(page.locator('.tabulator-row')).to_have_count(len(df))

    widget.stream(df)

    expect(page.locator('.tabulator-page.active')).to_have_text('2')

    widget.stream(df)

    expect(page.locator('.tabulator-page.active')).to_have_text('3')


def test_tabulator_streaming_no_follow(page):
    nrows1 = 10
    arr = np.random.randint(10, 20, (nrows1, 2))
    val = [-1]
    arr[0, :] = val[0]
    df = pd.DataFrame(arr, columns=['A', 'B'])
    widget = Tabulator(df, height=100)

    serve_component(page, widget)

    page.wait_for_timeout(100)

    expect(page.locator('.tabulator-row')).to_have_count(len(df))
    expect(page.locator('text="-1"')).to_have_count(2)

    height_start = page.locator('.pnx-tabulator.tabulator').bounding_box()['height']

    scroll_top = page.locator('.pnx-tabulator.tabulator').evaluate("(el) => el.scrollTop")
    assert scroll_top == 0

    recs = []
    nrows2 = 5
    def stream_data():
        arr = np.random.randint(10, 20, (nrows2, 2))
        val[0] = val[0] - 1
        arr[-1, :] = val[0]
        recs.append(val[0])
        new_df = pd.DataFrame(arr, columns=['A', 'B'])
        widget.stream(new_df, follow=False)

    repetitions = 3
    state.add_periodic_callback(stream_data, period=100, count=repetitions)

    # Wait until data is updated
    wait_until(lambda: len(widget.value) == nrows1 + repetitions * nrows2, page)

    # Explicit wait to make sure the periodic callback has propagated
    page.wait_for_timeout(500)

    scroll_top = page.locator('.pnx-tabulator.tabulator').evaluate("(el) => el.scrollTop")
    assert scroll_top == 0

    # Assert the data matches what we expect
    assert widget.current_view.equals(widget.value)

    assert page.locator('.pnx-tabulator.tabulator').bounding_box()['height'] == height_start


def test_tabulator_patching(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    new_vals = {
        'str': ['AA', 'BB'],
        'int': [100, 101],
    }

    widget.patch({
        'str': [(0, new_vals['str'][0]), (1, new_vals['str'][1])],
        'int': [(slice(0, 2), new_vals['int'])]
    }, as_index=False)

    for v in new_vals:
        expect(page.locator(f'text="{v}"')).to_have_count(1)

    assert list(widget.value['str'].iloc[[0, 1]]) == new_vals['str']
    assert list(widget.value['int'].iloc[0 : 2]) == new_vals['int']
    assert df_mixed.equals(widget.current_view)
    assert df_mixed.equals(widget.value)


def test_tabulator_patching_no_event(page, df_mixed):
    # Patching should not emit emit any event when watching `value`
    widget = Tabulator(df_mixed)

    events = []
    widget.param.watch(lambda e: events.append(e), 'value')

    serve_component(page, widget)

    new_vals = {
        'str': ['AA', 'BB'],
    }

    widget.patch({
        'str': [(0, new_vals['str'][0]), (1, new_vals['str'][1])],
    }, as_index=False)

    for v in new_vals:
        expect(page.locator(f'text="{v}"')).to_have_count(1)

    assert list(widget.value['str'].iloc[[0, 1]]) == new_vals['str']
    assert df_mixed.equals(widget.value)

    assert len(events) == 0

def test_tabulator_patch_scalar_as_index_filtered(page):
    # https://github.com/holoviz/panel/issues/7619
    sample_data = pd.DataFrame({"Number": np.arange(100, 110)})
    table = Tabulator(sample_data, height=200)

    def filt(df):
        return df[df.index >= 5]

    table.add_filter(filt)

    def edit(e):
        table.patch({"Number": [(sample_data.index[e.row], 10)]}, as_index=True)

    table.on_edit(edit)

    serve_component(page, table)

    # Chankge the cell that contains B to BB
    cell = page.locator('text="107"')
    cell.click()
    editable_cell = page.locator('input[type="number"]')
    editable_cell.fill("120")
    editable_cell.press('Enter')

    def test():
        assert table.value.shape[0] > 7
        assert table.value.iloc[7, 0] == 10

    wait_until(test, page)


def color_false(val):
    color = 'red' if not val else 'black'
    return f'color: {color}'

def highlight_max(s):
    is_max = s == s.max()
    return ['background-color: yellow' if v else '' for v in is_max]

# Playwright returns the colors as RGB
_color_mapping = {
    'red': 'rgb(255, 0, 0)',
    'black': 'rgb(0, 0, 0)',
    'yellow': 'rgb(255, 255, 0)',
}

def test_tabulator_styling_init(page, df_mixed):
    df_styled = (
        df_mixed.style
        .apply(highlight_max, subset=['int'])
        .map(color_false, subset=['bool'])
    )
    widget = Tabulator(df_styled)

    serve_component(page, widget)

    max_int = df_mixed['int'].max()
    max_cell = page.locator('.tabulator-cell', has=page.locator(f'text="{max_int}"'))
    expect(max_cell).to_have_count(1)
    expect(max_cell).to_have_css('background-color', _color_mapping['yellow'])
    expect(page.locator('.tabulator-cell[tabulator-field="bool"]').nth(3)).to_have_css('color', _color_mapping['red'])

def test_tabulator_styling_multi_index_columns(page):
    df = pd.DataFrame(
        [[1, 2], [3, 4]], columns=pd.MultiIndex.from_tuples([('a', 'b'), ('a', 'c')])
    )
    widget = Tabulator(df)
    widget.style.map(lambda v: 'color: red', subset=[('a', 'c')])

    serve_component(page, widget)

    row = page.locator('.tabulator-row').first
    expect(row.locator('.tabulator-cell[tabulator-field="a_c"]')).to_have_css('color', _color_mapping['red'])
    expect(row.locator('.tabulator-cell[tabulator-field="a_b"]')).not_to_have_css('color', _color_mapping['red'])


def test_tabulator_styling_bar_keeps_column_width(page):
    df = pd.DataFrame({'A': [1., 2., 3.], 'B': [4, 5, 6]})
    widget = Tabulator(df, show_index=False)
    widget.style.bar(subset=['A'], color='#d65f5f')

    serve_component(page, widget)

    wait_for_table(page)
    cell = page.locator('.tabulator-row').first.locator('.tabulator-cell[tabulator-field="A"]')
    expect(cell).to_have_css('background-image', re.compile('linear-gradient'))
    header = page.locator('.tabulator-col[tabulator-field="A"]')
    cell_box, header_box = bounding_boxes(page, cell, header)
    assert cell_box['width'] == header_box['width']


@pytest.mark.parametrize('kwargs', [
    {'groups': {'G1': ['A', 'C'], 'G2': ['B', 'D']}},
    {'groups': {'G1': ['A', 'C'], 'G2': ['B', 'D']}, 'hidden_columns': ['A']},
    {'groups': {'G1': ['A', 'C'], 'G2': ['B', 'D']}, 'frozen_columns': ['D']},
    {'groups': {'G1': ['A', 'C'], 'G2': ['B', 'D']}, 'selectable': 'checkbox'},
    {'groups': {'G1': ['A', 'C'], 'G2': ['B', 'D']}, 'row_content': lambda row: 'content'},
], ids=['groups', 'hidden', 'frozen', 'checkbox', 'row_content'])
def test_tabulator_styling_with_column_groups(page, kwargs):
    df = pd.DataFrame({'A': [1, 2], 'B': [3, 4], 'C': [5, 6], 'D': [7, 8]})
    widget = Tabulator(df, **kwargs)
    widget.style.map(lambda v: 'color: red', subset='C')

    serve_component(page, widget)

    for field in 'ABCD':
        cell = page.locator('.tabulator-row').first.locator(f'.tabulator-cell[tabulator-field="{field}"]')
        if field in kwargs.get('hidden_columns', []):
            continue
        if field == 'C':
            expect(cell).to_have_css('color', _color_mapping['red'])
        else:
            expect(cell).not_to_have_css('color', _color_mapping['red'])

def test_tabulator_patching_and_styling(page, df_mixed):
    df_styled = df_mixed.style.apply(highlight_max, subset=['int'])
    widget = Tabulator(df_styled)

    serve_component(page, widget)

    expect(page.locator('.tabulator-cell')).not_to_have_count(0)

    # Changing the highest value in the int column should
    # update the style so that this cell gets a yellow background
    widget.patch({'int': [(0, 100)]}, as_index=False)

    max_int = df_mixed['int'].max()
    expect(page.locator('.tabulator-cell', has=page.locator(f'text="{max_int}"'))).to_have_count(1)
    max_cell = page.locator('.tabulator-cell', has=page.locator(f'text="{max_int}"'))
    expect(max_cell).to_have_count(1)
    expect(max_cell).to_have_css('background-color', _color_mapping['yellow'])


def test_tabulator_filters_and_styling(page, df_mixed):
    df_styled = df_mixed.style.apply(highlight_max, subset=['int'])

    select = Select(options = [None, 'A', 'B', 'C', 'D'], size = 5)
    table = Tabulator(df_styled)
    table.add_filter(select, 'str')
    layout = Column(select, table)

    serve_component(page, layout)

    # Filtering to one field and then clicking None again should display all data, with styling
    page.locator('option').nth(1).click()
    page.locator('option').nth(0).click()

    max_int = df_mixed['int'].max()
    max_cell = page.locator('.tabulator-cell', has=page.locator(f'text="{max_int}"'))
    expect(max_cell).to_have_count(1)
    expect(max_cell).to_have_css('background-color', _color_mapping['yellow'])


def test_tabulator_configuration(page, df_mixed):
    # By default the Tabulator widget has sortable columns.
    # Pass a configuration property to disable this behaviour.
    widget = Tabulator(df_mixed, configuration={'columnDefaults': {'headerSort': False}})

    serve_component(page, widget)

    expect(page.locator(".tabulator-sortable")).to_have_count(0)


def test_tabulator_editor_datetime_nan(page, df_mixed):
    df_mixed.at['idx0', 'datetime'] = np.nan
    widget = Tabulator(df_mixed, configuration={'headerSort': False})

    events = []
    def callback(e):
        events.append(e)

    widget.on_edit(callback)

    serve_component(page, widget)

    # Doesn't trigger a table edit event
    cell = page.locator('text="-"')
    cell.wait_for()
    cell.click()
    page.locator('input[type="date"]').press("Escape")

    # Error: these two triggers a table edit event, i.e. hit Enter
    # or click away
    page.locator('text="-"').click()
    page.locator('input[type="date"]').press("Enter")
    page.locator('text="-"').click()
    page.locator("html").click()

    wait_until(lambda: len(events) == 0, page)


@pytest.mark.parametrize('col', ['index', 'int', 'float', 'str', 'date', 'datetime'])
@pytest.mark.parametrize('dir', ['ascending', 'descending'])
def test_tabulator_sorters_on_init(page, df_mixed, col, dir):
    dir_ = 'asc' if dir == 'ascending' else 'desc'
    widget = Tabulator(df_mixed, sorters=[{'field': col, 'dir': dir_}])

    serve_component(page, widget)

    sorted_header = page.locator(f'[aria-sort="{dir}"]:visible')
    expect(sorted_header).to_have_attribute('tabulator-field', col)

    ascending = dir == 'ascending'
    if col == 'index':
        expected_current_view = df_mixed.sort_index(ascending=ascending)
    else:
        expected_current_view = df_mixed.sort_values(col, ascending=ascending)
    assert widget.current_view.equals(expected_current_view)


@pytest.mark.xfail(reason='See https://github.com/holoviz/panel/issues/3657')
def test_tabulator_sorters_on_init_multiple(page):
    df = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [1, 4, 3, 2],
    })
    sorters = [{'field': 'col1', 'dir': 'desc'}, {'field': 'col2', 'dir': 'asc'}]
    widget = Tabulator(df, sorters=sorters)

    serve_component(page, widget)

    s1 = page.locator('[aria-sort="descending"]:visible')
    expect(s1).to_have_attribute('tabulator-field', 'col1')
    s2 = page.locator('[aria-sort="ascending"]:visible')
    expect(s2).to_have_attribute('tabulator-field', 'col2')

    first_index_rendered = page.locator('.tabulator-cell:visible').first.inner_text()
    df_sorted = df.sort_values('col1', ascending=True).sort_values('col2', ascending=False)
    expected_first_index = df_sorted.index[0]

    # This fails
    assert int(first_index_rendered) == expected_first_index

def test_tabulator_sorters_set_after_init(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)

    widget.sorters = [{'field': 'int', 'dir': 'desc'}]

    sheader = page.locator('[aria-sort="descending"]:visible')
    wait_until(lambda: expect(sheader).to_have_count(1), page)
    assert sheader.get_attribute('tabulator-field') == 'int'

    expected_df_sorted = df_mixed.sort_values('int', ascending=False)

    assert widget.current_view.equals(expected_df_sorted)


def test_tabulator_sorters_from_client(page, df_mixed):
    widget = Tabulator(df_mixed)

    serve_component(page, widget)

    page.locator('.tabulator-col', has_text='float').locator('.tabulator-col-sorter').click()

    sheader = page.locator('[aria-sort="ascending"]:visible')
    expect(sheader).to_have_count(1)
    assert sheader.get_attribute('tabulator-field') == 'float'

    wait_until(lambda: widget.sorters == [{'field': 'float', 'dir': 'asc'}], page)

    expected_df_sorted = df_mixed.sort_values('float', ascending=True)
    assert widget.current_view.equals(expected_df_sorted)


def test_tabulator_sorters_pagination_no_page_reset(page):
    widget = Tabulator(
        pd.DataFrame({'score': list(range(12, 0, -1))}),
        pagination='remote', page_size=4, show_index=False,
    )

    serve_component(page, widget)

    active_page = page.locator('.tabulator-page.active')
    cells = page.locator('.tabulator-row [tabulator-field="score"]')
    page.locator('[aria-label="Show Page 2"]').click()
    expect(cells).to_have_text(['8', '7', '6', '5'])

    widget.sorters = [{'field': 'score', 'dir': 'asc'}]
    expect(cells).to_have_text(['5', '6', '7', '8'])
    expect(active_page).to_have_text('2')
    assert widget.page == 2

    page.locator('.tabulator-col[tabulator-field="score"] .tabulator-col-sorter').click()
    expect(cells).to_have_text(['8', '7', '6', '5'])
    expect(active_page).to_have_text('2')
    assert widget.page == 2

    page.locator('[aria-label="Show Page 3"]').click()
    expect(cells).to_have_text(['4', '3', '2', '1'])
    expect(active_page).to_have_text('3')
    assert widget.page == 3


@pytest.mark.parametrize('pagination', ['remote', 'local'])
def test_tabulator_sorters_pagination(page, df_mixed, pagination):
    widget = Tabulator(df_mixed, pagination=pagination, page_size=2)

    serve_component(page, widget)

    click_sorter(page, 'str', 'ascending')
    click_sorter(page, 'str', 'descending')

    sheader = page.locator('[aria-sort="descending"]:visible')
    expect(sheader).to_have_count(1)
    assert sheader.get_attribute('tabulator-field') == 'str'

    expected_sorted_df = df_mixed.sort_values('str', ascending=False)
    wait_until(lambda: widget.current_view.equals(expected_sorted_df), page)

    # Check that if we go to the next page the current_view hasn't changed
    page.locator('text="Next"').click()
    wait_until(lambda: widget.page == 2, page)
    expect(page.locator('.tabulator-cell[tabulator-field="str"]')).to_have_text(['B', 'A'])
    assert widget.current_view.equals(expected_sorted_df)


def test_tabulator_edit_event_sorters_not_automatically_applied(page, df_mixed):
    widget = Tabulator(df_mixed, sorters=[{'field': 'str', 'dir': 'desc'}])

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    expected_vals = list(df_mixed['str'].sort_values(ascending=False))

    wait_until(lambda: tabulator_column_values(page, 'str') == expected_vals, page)

    # Chankge the cell that contains B to BB
    cell = page.locator('text="B"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("Z")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)

    expected_vals = [item if item != 'B' else 'Z' for item in expected_vals]
    wait_until(lambda: tabulator_column_values(page, 'str') == expected_vals, page)


def test_tabulator_click_event_and_header_filters(page):
    df = pd.DataFrame({
        'col1': list('ABCDD'),
        'col2': list('XXXXZ'),
    })
    widget = Tabulator(
        df,
        header_filters={'col1': {'type': 'input', 'func': 'like'}},
    )

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    # Set a filter on col1
    str_header = page.locator('input[type="search"]')
    str_header.click()
    str_header.fill('D')
    str_header.press('Enter')
    wait_until(lambda: len(widget.filters) == 1, page)

    # Click on the last cell
    cell = page.locator('text="Z"')
    cell.click()

    wait_until(lambda: len(values) == 1, page)
    # This cell was at index 4 in col2 of the original dataframe
    assert values[0] == ('col2', 4, 'Z')


def test_tabulator_click_event_and_header_filters_and_streamed_data(page):
    df = pd.DataFrame({
        'col1': list('ABCDD'),
        'col2': list('XXXXZ'),
    })
    widget = Tabulator(
        df,
        header_filters={'col1': {'type': 'input', 'func': 'like'}},
    )

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    # Set a filter on col1
    str_header = page.locator('input[type="search"]')
    apply_header_filter(page, widget, str_header, 'D')

    # Stream data in ensuring that it does not mess up the index
    widget.stream(pd.DataFrame([('D', 'Y')], columns=['col1', 'col2'], index=[5]))

    expect(page.locator('text="Y"')).to_be_visible()

    cell = page.locator('text="Z"')
    cell.click(force=True)

    wait_until(lambda: len(values) == 1, page)
    # This cell was at index 4 in col2 of the original dataframe
    assert values[0] == ('col2', 4, 'Z')

    cell = page.locator('text="Y"')
    cell.click(force=True)

    wait_until(lambda: len(values) == 2, page)
    # This cell was at index 5 in col2 of the original dataframe
    assert values[1] == ('col2', 5, 'Y')


def test_tabulator_edit_event_and_header_filters_last_row(page):
    df = pd.DataFrame({
        'col1': list('ABCDD'),
        'col2': list('XXXXZ'),
    })
    widget = Tabulator(
        df,
        header_filters={'col1': {'type': 'input', 'func': 'like'}},
    )

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    # Set a filter on col1
    str_header = page.locator('input[type="search"]')
    apply_header_filter(page, widget, str_header, 'D')

    # Click on the last cell
    cell = page.locator('text="Z"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("ZZ")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    wait_for_data_synced(page, widget)
    # This cell was at index 4 in col2 of the original dataframe
    assert values[0] == ('col2', 4, 'Z', 'ZZ')
    assert df['col2'].iloc[-1] == 'ZZ'
    assert widget.value.equals(df)
    assert widget.current_view.equals(df.query('col1 == "D"'))


def test_tabulator_edit_event_and_header_filters(page):
    df = pd.DataFrame({
        'col1': list('aaabcd'),
        'col2': list('ABCDEF')
    })
    widget = Tabulator(
        df,
        header_filters={'col1': {'type': 'input', 'func': 'like'}},
    )

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    # Set a filter on col1
    str_header = page.locator('input[type="search"]')
    apply_header_filter(page, widget, str_header, 'a')

    # Change the cell that contains B to BB
    cell = page.locator('text="B"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("BB")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    wait_for_data_synced(page, widget)
    # This cell was at index 1 in col2 of the original dataframe
    assert values[0] == ('col2', 1, 'B', 'BB')
    assert df['col2'][1] == 'BB'
    assert widget.value.equals(df)
    assert widget.current_view.equals(df.query('col1 == "a"'))


@pytest.mark.parametrize('show_index', [True, False])
@pytest.mark.parametrize('index_name', ['index', 'foo'])
def test_tabulator_edit_event_and_header_filters_same_column(page, show_index, index_name):
    df = pd.DataFrame({
        'values':  ['A', 'A', 'B', 'B'],
    }, index=['idx0', 'idx1', 'idx2', 'idx3'])
    df.index.name = index_name

    widget = Tabulator(
        df,
        header_filters={'values': {'type': 'input', 'func': 'like'}},
        show_index=show_index,
    )

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    header = page.locator('input[type="search"]')
    apply_header_filter(page, widget, header, 'B')

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(2)

    # Edit a cell in the filtered column, from B to X
    cell = page.locator('text="B"').nth(1)
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("X")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    wait_for_data_synced(page, widget)
    assert values[0] == ('values', len(df) - 1, 'B', 'X')
    assert df.at['idx3', 'values'] == 'X'
    # The current view should show the edited value
    assert len(widget.current_view) == 2

    # In the same column, edit X to Y
    cell = page.locator('text="X"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("Y")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 2, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', len(df) - 1, 'X', 'Y')
    assert df.at['idx3', 'values'] == 'Y'
    assert len(widget.current_view) == 2

    # Edit the last B value found in that column, from B to Z
    cell = page.locator('text="B"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("Z")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 3, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', len(df) - 2, 'B', 'Z')
    assert df.at['idx2', 'values'] == 'Z'
    # current_view should show Y and Z, there's no more B
    assert len(widget.current_view) == 2


@pytest.mark.parametrize('pagination', ['remote', 'local'])
def test_tabulator_edit_event_and_header_filters_same_column_pagination(page, pagination):
    df = pd.DataFrame({
        'values':  ['A', 'A', 'B', 'B', 'B', 'B'],
    }, index=['idx0', 'idx1', 'idx2', 'idx3', 'idx4', 'idx5'])

    widget = Tabulator(
        df,
        header_filters={'values': {'type': 'input', 'func': 'like'}},
        pagination=pagination,
        page_size=2,
    )

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    header = page.locator('input[type="search"]')
    apply_header_filter(page, widget, header, 'B')

    wait_until(lambda: widget.current_view is not None and widget.current_view.equals(df[df['values'] == 'B']))

    cell = page.locator('text="B"').first
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("Q")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', 2, 'B', 'Q')
    assert df.at['idx2', 'values'] == 'Q'
    # current_view should show Y and Z, there's no more B
    assert len(widget.current_view) == 4

    page.locator('text="Last"').click()

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(2)

    # Edit a cell in the filtered column, from B to X
    cell = page.locator('text="B"').nth(1)
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("X")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 2, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', len(df) - 1, 'B', 'X')
    assert df.at['idx5', 'values'] == 'X'
    # The current view should show the edited value
    assert len(widget.current_view) == 4

    # In the same column, edit X to Y
    cell = page.locator('text="X"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("Y")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 3, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', len(df) - 1, 'X', 'Y')
    assert df.at['idx5', 'values'] == 'Y'
    assert len(widget.current_view) == 4

    # Edit the last B value found in that column, from B to Z
    cell = page.locator('text="B"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    # For some reason there's sometimes an edit event sent with the old
    # value as new value. Waiting here helps.
    page.wait_for_timeout(200)
    editable_cell.fill("Z")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 4, page)
    wait_for_data_synced(page, widget)
    assert values[-1] == ('values', len(df) - 2, 'B', 'Z')
    assert df.at['idx4', 'values'] == 'Z'
    # current_view should show Y and Z, there's no more B
    assert len(widget.current_view) == 4


@pytest.mark.parametrize('sorter', ['sorter', 'no_sorter'])
@pytest.mark.parametrize('python_filter', ['python_filter', 'no_python_filter'])
@pytest.mark.parametrize('header_filter', ['header_filter', 'no_header_filter'])
@pytest.mark.parametrize('pagination', ['remote', 'local', 'no_pagination'])
def test_tabulator_edit_event_integrations(page, sorter, python_filter, header_filter, pagination):
    sorter_col = 'col3'
    python_filter_col = 'col2'
    python_filter_val = 'd'
    header_filter_col = 'col1'
    header_filter_val = 'Y'
    target_col = 'col4'
    target_val = 'G'
    new_val = 'GG'

    df = pd.DataFrame({
        'col1': list('XYYYYYYZ'),
        'col2': list('abcddddd'),
        'col3': list(range(8)),
        'col4': list('ABCDEFGH')
    })

    target_index = df.set_index(target_col).index.get_loc(target_val)

    kwargs = {}
    if pagination != 'no_pagination':
        kwargs = dict(pagination=pagination, page_size=3)
    if header_filter == 'header_filter':
        kwargs.update(dict(header_filters={header_filter_col: {'type': 'input', 'func': 'like'}}))

    widget = Tabulator(df, **kwargs)

    if python_filter == 'python_filter':
        widget.add_filter(python_filter_val, python_filter_col)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    if sorter == 'sorter':
        click_sorter(page, sorter_col, 'ascending')
        click_sorter(page, sorter_col, 'descending')

    if header_filter == 'header_filter':
        str_header = page.locator('input[type="search"]')
        apply_header_filter(page, widget, str_header, header_filter_val)

    if pagination != 'no_pagination' and sorter == 'no_sorter':
        page.locator('text="Last"').click()
        page.wait_for_timeout(200)

    wait_for_data_synced(page, widget)

    cell = page.locator(f'text="{target_val}"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill(new_val)
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    assert values[0] == (target_col, target_index, target_val, new_val)
    assert df[target_col][target_index] == new_val
    assert widget.value.equals(df)
    if sorter == 'sorter':
        expected_current_view = widget.value.sort_values(sorter_col, ascending=False)
    else:
        expected_current_view = widget.value
    if python_filter == 'python_filter':
        expected_current_view = expected_current_view.query(f'{python_filter_col} == @python_filter_val')
    if header_filter == 'header_filter':
        expected_current_view = expected_current_view.query(f'{header_filter_col} == @header_filter_val')
    pd.testing.assert_frame_equal(widget.current_view, expected_current_view)


@pytest.mark.parametrize('sorter', ['sorter', 'no_sorter'])
@pytest.mark.parametrize('python_filter', ['python_filter', 'no_python_filter'])
@pytest.mark.parametrize('header_filter', ['header_filter', 'no_header_filter'])
@pytest.mark.parametrize('pagination', ['remote', 'local', 'no_pagination'])
def test_tabulator_click_event_selection_integrations(page, sorter, python_filter, header_filter, pagination):
    sorter_col = 'col3'
    python_filter_col = 'col2'
    python_filter_val = 'd'
    header_filter_col = 'col1'
    header_filter_val = 'Y'
    target_col = 'col4'
    target_val = 'G'

    df = pd.DataFrame({
        'col1': list('XYYYYYYZ'),
        'col2': list('abcddddd'),
        'col3': list(range(8)),
        'col4': list('ABCDEFGH')
    })

    target_index = df.set_index(target_col).index.get_loc(target_val)

    kwargs = {}
    if pagination != 'no_pagination':
        kwargs.update(dict(pagination=pagination, page_size=3))
    if header_filter == 'header_filter':
        kwargs.update(dict(header_filters={header_filter_col: {'type': 'input', 'func': 'like'}}))
    widget = Tabulator(df, disabled=True, **kwargs)

    if python_filter == 'python_filter':
        widget.add_filter(python_filter_val, python_filter_col)

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    if sorter == 'sorter':
        click_sorter(page, sorter_col, 'ascending')
        click_sorter(page, sorter_col, 'descending')

    if header_filter == 'header_filter':
        str_header = page.locator('input[type="search"]')
        apply_header_filter(page, widget, str_header, header_filter_val)

    if pagination != 'no_pagination' and sorter == 'no_sorter':
        page.locator('text="Last"').click()

    # Click on the cell
    cell = page.locator(f'text="{target_val}"')
    cell.click()

    wait_until(lambda: len(values) == 1, page)
    assert values[0] == (target_col, target_index, target_val)
    target_selection_index = widget.current_view.index.get_loc(target_index)
    if python_filter == 'python_filter' or header_filter == 'header_filter' or sorter == 'sorter':
        pytest.xfail(reason='See https://github.com/holoviz/panel/issues/3664')
    wait_until(lambda: widget.selection == [target_selection_index], page)

    if header_filter == 'header_filter' or sorter == 'sorter' or (pagination == 'remote' and python_filter == 'python_filter'):
        pytest.xfail(reason='See https://github.com/holoviz/panel/issues/3664')
    expected_selected = df.iloc[[target_index], :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_sorters_on_init(page, df_mixed):
    widget = Tabulator(df_mixed, sorters=[{'field': 'int', 'dir': 'desc'}])

    serve_component(page, widget)

    # Click on the last index cell to select it
    last_index = df_mixed.index[-1]
    cell = page.locator(f'text="{last_index}"')
    cell.click()

    wait_until(lambda: widget.selection == [len(df_mixed) - 1], page)
    expected_selected = df_mixed.loc[[last_index], :]
    assert widget.selected_dataframe.equals(expected_selected)


def test_tabulator_selection_header_filter_unchanged(page):
    df = pd.DataFrame({
        'col1': list('XYYYYY'),
        'col2': list('abcddd'),
        'col3': list('ABCDEF')
    })
    selection = [2, 3]
    widget = Tabulator(
        df,
        selection=selection,
        header_filters={'col1': {'type': 'input', 'func': 'like'}}
    )

    serve_component(page, widget)

    str_header = page.locator('input[type="search"]')
    str_header.click()
    str_header.fill('Y')
    str_header.press('Enter')
    page.wait_for_timeout(300)

    assert widget.selection == selection
    expected_selected = df.iloc[selection, :]
    assert widget.selected_dataframe.equals(expected_selected)


@pytest.mark.xfail(reason='See https://github.com/holoviz/panel/issues/3670')
def test_tabulator_selection_header_filter_changed(page):
    df = pd.DataFrame({
        'col1': list('XYYYYY'),
        'col2': list('abcddd'),
        'col3': list('ABCDEF')
    })
    selection = [0, 3]
    widget = Tabulator(
        df,
        selection=selection,
        header_filters={'col1': {'type': 'input', 'func': 'like'}}
    )

    serve_component(page, widget)

    str_header = page.locator('input[type="search"]')
    str_header.click()
    str_header.fill('Y')
    str_header.press('Enter')
    page.wait_for_timeout(300)

    assert widget.selection == selection
    expected_selected = df.iloc[selection, :]
    assert widget.selected_dataframe.equals(expected_selected)

def test_tabulator_sorter_not_reversed_after_init(page):
    df = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [1, 4, 3, 2],
    })

    sorters = [
        {'field': 'col1', 'dir': 'desc'},
        {'field': 'col2', 'dir': 'asc'}
    ]
    table = Tabulator(df, sorters=sorters)

    serve_component(page, table)

    expect(page.locator('.pnx-tabulator.tabulator')).to_have_count(1)
    page.wait_for_timeout(300)
    assert table.sorters == sorters

def test_tabulator_loading_no_horizontal_rescroll(page, df_mixed):
    widths = 100
    width = int(((df_mixed.shape[1] + 1) * widths) / 2)
    df_mixed['Target'] = 'target'
    widget = Tabulator(df_mixed, width=width, widths=widths)

    serve_component(page, widget)

    cell = page.locator('text="target"').first
    # A scroll made before the table has finished building is lost.
    expect(page.locator('.pnx-tabulator.tabulator')).to_be_visible()
    # Scroll to the right
    page.wait_for_timeout(200)

    def _scroll_into_view():
        try:
            cell.scroll_into_view_if_needed(timeout=1000)
        except Error as e:
            raise AssertionError(str(e)) from e

    wait_until(_scroll_into_view, page)
    page.wait_for_timeout(200)
    target = page.locator('text="Target"')
    bb = box_in_table(page, target)

    widget.loading = True
    page.wait_for_timeout(200)
    widget.loading = False

    # To catch a potential rescroll
    page.wait_for_timeout(400)
    # The table should keep the same scroll position
    wait_until(lambda: target.bounding_box() == bb, page)


def test_tabulator_loading_no_vertical_rescroll(page):
    arr = np.array(['a'] * 10)

    arr[-1] = 'T'
    df = pd.DataFrame({'col': arr})
    height, width = 200, 200
    widget = Tabulator(df, height=height, width=width)

    serve_component(page, widget)

    # Scroll to the bottom, and give it a little extra time
    cell = page.locator('text="T"')
    # A scroll made before the table has finished building is lost.
    expect(page.locator('.pnx-tabulator.tabulator')).to_be_visible()
    page.wait_for_timeout(200)

    def _scroll_into_view():
        try:
            cell.scroll_into_view_if_needed(timeout=1000)
        except Error as e:
            raise AssertionError(str(e)) from e

    wait_until(_scroll_into_view, page)
    page.wait_for_timeout(200)

    target = page.locator('text="T"')
    bb = box_in_table(page, target)

    widget.loading = True
    page.wait_for_timeout(200)
    widget.loading = False

    # To catch a potential rescroll
    page.wait_for_timeout(400)
    # The table should keep the same scroll position
    wait_until(lambda: target.bounding_box() == bb, page)


def test_tabulator_loading_spinner_not_clipped_without_value(page):
    # https://github.com/holoviz/panel/issues/8555
    widget = Tabulator(loading=True)

    serve_component(page, widget)

    table = page.locator('.pn-loading')
    expect(table).to_have_count(1)
    # Without columns the table would be 1px wide and clip the 40px spinner
    wait_until(lambda: table.bounding_box()['width'] >= 40, page)
    wait_until(lambda: table.bounding_box()['height'] >= 40, page)


def test_tabulator_trigger_value_update(page):
    # Checking that this issue is resolved:
    # https://github.com/holoviz/panel/issues/3695
    nrows = 25
    df = pd.DataFrame(np.random.rand(nrows, 2), columns=['a', 'b'])
    widget = Tabulator(df)

    serve_component(page, widget)

    expect(page.locator('.tabulator-row')).to_have_count(nrows)
    widget.param.trigger('value')
    page.wait_for_timeout(200)
    # This currently fails because of a Tabulator JS issue,
    # it only displays the first 20 rows.
    expect(page.locator('.tabulator-row')).to_have_count(nrows)


@pytest.mark.parametrize('pagination', ['remote', 'local'])
def test_tabulator_selection_header_filter_pagination_updated(page, df_mixed, pagination):
    widget = Tabulator(
        df_mixed,
        header_filters={'str': {'type': 'input', 'func': 'like'}},
        pagination=pagination,
        page_size=3,
    )

    serve_component(page, widget)

    page.locator('text="Last"').click()
    wait_until(lambda: widget.page == 2, page)

    str_header = page.locator('input[type="search"]')
    str_header.click()
    str_header.fill('D')
    str_header.press('Enter')

    wait_until(lambda: widget.page == 1, page)


def test_tabulator_sort_algorithm(page):
    df = pd.DataFrame({
        'vals': [
            'A',
            'i',
            'W',
            'g',
            'r',
            'l',
            'a',
            'n',
            'z',
            'N',
            'a',
            'l',
            's',
            'm',
            'J',
            'C',
            'w'
        ],
        'groups': [
            'A',
            'B',
            'C',
            'B',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'A',
            'A'
        ],
    })
    target_col = 'vals'

    widget = Tabulator(df, sorters=[{'field': 'groups', 'dir': 'asc'}])

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    # Click on the cell
    target_val = 'i'
    target_index = df.set_index(target_col).index.get_loc(target_val)
    cell = page.locator(f'text="{target_val}"')
    cell.click()

    wait_until(lambda: len(values) == 1, page)
    assert values[0] == (target_col, target_index, target_val)

    # Click on the cell
    target_val = 'W'
    target_index = df.set_index(target_col).index.get_loc(target_val)
    cell = page.locator(f'text="{target_val}"')
    cell.click()

    wait_until(lambda: len(values) == 2, page)
    assert values[1] == (target_col, target_index, target_val)


def test_tabulator_sort_algorithm_no_show_index(page):
    df = pd.DataFrame({
        'vals': [
            'A',
            'i',
            'W',
            'g',
            'r',
            'l',
            'a',
            'n',
            'z',
            'N',
            'a',
            'l',
            's',
            'm',
            'J',
            'C',
            'w'
        ],
        'groups': [
            'A',
            'B',
            'C',
            'B',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'C',
            'A',
            'A'
        ],
    }, index=np.random.choice(list(range(17)), size=17, replace=False))
    target_col = 'vals'

    widget = Tabulator(df, sorters=[{'field': 'groups', 'dir': 'asc'}], show_index=False)

    values = []
    widget.on_click(lambda e: values.append((e.column, e.row, e.value)))

    serve_component(page, widget)

    # Click on the cell
    target_val = 'i'
    target_index = df.set_index(target_col).index.get_loc(target_val)
    cell = page.locator(f'text="{target_val}"')
    cell.click()

    wait_until(lambda: len(values) == 1, page)
    assert values[0] == (target_col, target_index, target_val)

    # Click on the cell
    target_val = 'W'
    target_index = df.set_index(target_col).index.get_loc(target_val)
    cell = page.locator(f'text="{target_val}"')
    cell.click()

    wait_until(lambda: len(values) == 2, page)
    assert values[1] == (target_col, target_index, target_val)


@pytest.mark.parametrize(
    ('col', 'vals'),
    (
        ('string', [np.nan, '', 'B', 'a', '', np.nan]),
        ('number', [1.0, 1.0, 0.0, 0.0]),
        ('boolean', [True, True, False, False]),
        ('datetime', [dt.datetime(2019, 1, 1, 1), np.nan, dt.datetime(2019, 12, 1, 1), dt.datetime(2019, 12, 1, 1), np.nan, dt.datetime(2019, 6, 1, 1), np.nan])
    ),
)
def test_tabulator_sort_algorithm_by_type(page, col, vals):
    df = pd.DataFrame({
        col: vals,
    })

    widget = Tabulator(df, sorters=[{'field': col, 'dir': 'asc'}])

    serve_component(page, widget)

    # Attempt at making this test more robust.
    page.wait_for_timeout(200)

    def indexes_equal():
        assert tabulator_column_values(page, 'index') == [str(i) for i in widget.current_view.index]

    wait_until(indexes_equal, page)


def test_tabulator_python_filter_edit(page):
    df = pd.DataFrame({
        'values':  ['A', 'A', 'B', 'B'],
    }, index=['idx0', 'idx1', 'idx2', 'idx3'])

    widget = Tabulator(df)

    fltr, col = 'B', 'values'
    widget.add_filter(fltr, col)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    # Check the table has the right number of rows
    expect(page.locator('.tabulator-row')).to_have_count(2)

    cell = page.locator('text="B"').nth(1)
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("X")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 1, page)
    assert values[0] == ('values', len(df) - 1, 'B', 'X')
    assert df.at['idx3', 'values'] == 'X'

    cell = page.locator('text="X"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("Y")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) == 2, page)
    assert values[-1] == ('values', len(df) - 1, 'X', 'Y')
    assert df.at['idx3', 'values'] == 'Y'


def test_tabulator_sorter_default_number(page):
    df = pd.DataFrame({'x': []}).astype({'x': int})
    widget = Tabulator(df, sorters=[{"field": "x", "dir": "desc"}])

    serve_component(page, widget)
    expect(page.locator('.tabulator-cell')).to_have_count(0)
    page.wait_for_timeout(200)

    df2 = pd.DataFrame({'x': [0, 96, 116]})
    widget.value = df2

    def x_values():
        assert tabulator_column_values(page, 'x') == ['116', '96', '0']

    wait_until(x_values, page)


def test_tabulator_update_hidden_columns(page):
    df = pd.DataFrame({
        'a': [1, 2, 3],
        'b': [1, 2, 3]
    })

    widget = Tabulator(
        df, hidden_columns=['a', 'b'], sizing_mode='stretch_width'
    )

    serve_component(page, widget)

    col_a_cells = page.locator('text="3"')
    expect(col_a_cells.nth(0)).not_to_be_visible()
    expect(col_a_cells.nth(1)).not_to_be_visible()

    widget.hidden_columns = ['b']

    col_a_cells = page.locator('text="3"')

    expect(col_a_cells.nth(0)).to_be_visible()
    expect(col_a_cells.nth(1)).not_to_be_visible()

    title = page.locator('text="a"')
    cell = col_a_cells.first

    def aligned():
        title_box, cell_box = bounding_boxes(page, title, cell)
        assert title_box['x'] == cell_box['x']
        assert title_box['width'] == cell_box['width']
    wait_until(aligned, page)


@pytest.mark.parametrize('layout', ['fit_columns', 'fit_data_stretch'])
@pytest.mark.parametrize('start,target', [(['b'], []), ([], ['b'])])
def test_tabulator_update_hidden_columns_layout(page, layout, start, target):
    df = pd.DataFrame({'a': ['aaaa'] * 3, 'b': ['b' * 24] * 3, 'c': ['c'] * 3})
    updated = Tabulator(df, hidden_columns=start, layout=layout, width=600)
    fresh = Tabulator(df, hidden_columns=target, layout=layout, width=600)

    serve_component(page, Column(updated, fresh, width=800))

    tables = page.locator('.pnx-tabulator')
    expect(tables.locator('.tabulator-row')).to_have_count(6)

    updated.hidden_columns = target

    measure = """(t) => {
      const left = t.getBoundingClientRect().x;
      const out = {};
      for (const f of ['a', 'b', 'c']) {
        const h = t.querySelector(`.tabulator-col[tabulator-field="${f}"]`);
        const c = t.querySelector(`.tabulator-row .tabulator-cell[tabulator-field="${f}"]`);
        if (h.offsetParent === null) continue;
        out[f] = [
          Math.round(h.getBoundingClientRect().x - left), h.offsetWidth,
          Math.round(c.getBoundingClientRect().x - left), c.offsetWidth
        ];
      }
      return out
    }"""

    def same_layout():
        assert tables.nth(0).evaluate(measure) == tables.nth(1).evaluate(measure)
    wait_until(same_layout, page)


def test_tabulator_remote_pagination_auto_page_size_grow(page, df_mixed):
    nrows, ncols = df_mixed.shape
    widget = Tabulator(df_mixed, pagination='remote', initial_page_size=1, height=200)

    serve_component(page, widget)

    expect(page.locator('.tabulator-table')).to_have_count(1)

    wait_until(lambda: widget.page_size == 4, page)


def test_tabulator_remote_pagination_auto_page_size_shrink(page, df_mixed):
    nrows, ncols = df_mixed.shape
    widget = Tabulator(df_mixed, pagination='remote', initial_page_size=10, height=160)

    serve_component(page, widget)

    expect(page.locator('.tabulator-table')).to_have_count(1)

    wait_until(lambda: widget.page_size == 3, page)


def test_tabulator_local_pagination_page_size_preserved_on_value_none(page, df_mixed):
    widget = Tabulator(df_mixed, pagination='local')

    serve_component(page, widget)

    expect(page.locator('.tabulator-row')).to_have_count(4)

    widget.value = None
    page.wait_for_timeout(200)
    expect(page.locator('.tabulator-row')).to_have_count(0)

    widget.value = df_mixed
    page.wait_for_timeout(200)
    expect(page.locator('.tabulator-row')).to_have_count(4)


def test_tabulator_local_pagination_auto_page_size_last_button(page):
    # https://github.com/holoviz/panel/issues/8737
    df = pd.DataFrame({'value': range(6401)})
    widget = Tabulator(df, max_height=500, show_index=True)

    serve_component(page, widget)

    expect(page.locator('.tabulator-table')).to_have_count(1)

    wait_until(lambda: bool(widget.page_size), page)
    initial_page_size = t.cast("int", widget.page_size)
    counts = count_per_page(len(df), initial_page_size)
    last_page = len(counts)

    page.locator('text="Last"').click()
    page.wait_for_timeout(1000)

    assert widget.page_size == initial_page_size
    assert widget.page == last_page
    expect(page.locator('.tabulator-row')).to_have_count(counts[-1])
    expect(page.locator('.tabulator-row').last).to_contain_text(str(df['value'].iloc[-1]))


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_selection_indices_on_paginated_and_filtered_data(page, df_strings, pagination):
    tbl = Tabulator(
        df_strings,
        disabled=True,
        pagination=pagination,
        page_size=6,
    )

    descr_filter = TextInput(label='descr', value='cut')

    def contains_filter(df, pattern=None):
        if not pattern:
            return df
        return df[df.descr.str.contains(pattern, case=False)]

    filter_fn = param.bind(contains_filter, pattern=descr_filter)
    tbl.add_filter(filter_fn)

    serve_component(page, tbl)

    expect(page.locator('.tabulator-table')).to_have_count(1)

    row = page.locator('.tabulator-row').nth(1)
    row.click()

    wait_until(lambda: tbl.selection == [7], page)

    tbl.page_size = 2

    page.locator('.tabulator-row').nth(0).click()

    wait_until(lambda: tbl.selection == [3], page)

    if pagination:
        page.locator('.tabulator-pages > .tabulator-page').nth(1).click()
        expect(page.locator('.tabulator-row')).to_have_count(1)
        page.locator('.tabulator-row').nth(0).click()
    else:
        expect(page.locator('.tabulator-row')).to_have_count(3)
        page.locator('.tabulator-row').nth(2).click()

    wait_until(lambda: tbl.selection == [8], page)

    descr_filter.value = ''

    wait_until(lambda: tbl.selection == [8], page)


@pytest.mark.parametrize('pagination', ['local', 'remote', None])
def test_selection_indices_on_paginated_sorted_and_filtered_data(page, df_strings, pagination):
    tbl = Tabulator(
        df_strings,
        disabled=True,
        pagination=pagination,
        page_size=6,
    )

    descr_filter = TextInput(label='descr', value='cut')

    def contains_filter(df, pattern=None):
        if not pattern:
            return df
        return df[df.descr.str.contains(pattern, case=False)]

    filter_fn = param.bind(contains_filter, pattern=descr_filter)
    tbl.add_filter(filter_fn)

    serve_component(page, tbl)

    expect(page.locator('.tabulator-table')).to_have_count(1)

    page.locator('.tabulator-col-title-holder').nth(3).click()

    row = page.locator('.tabulator-row').nth(1)
    expect(row.locator('[tabulator-field="index"]')).to_have_text('8')
    row.click()

    wait_until(lambda: tbl.selection == [8], page)

    tbl.page_size = 2

    page.locator('.tabulator-col-title-holder').nth(3).click()

    row = page.locator('.tabulator-row').first
    expect(row.locator('[tabulator-field="index"]')).to_have_text('3')
    row.click()

    wait_until(lambda: tbl.selection == [3], page)

    if pagination:
        page.locator('.tabulator-pages > .tabulator-page').nth(1).click()
        expect(page.locator('.tabulator-row')).to_have_count(1)
        page.locator('.tabulator-row').nth(0).click()
    else:
        expect(page.locator('.tabulator-row')).to_have_count(3)
        page.locator('.tabulator-row').nth(2).click()

    wait_until(lambda: tbl.selection == [7], page)

    descr_filter.value = ''

    wait_until(lambda: tbl.selection == [7], page)


@pytest.mark.parametrize('pagination', ['remote', 'local', None])
def test_range_selection_on_sorted_data_downward(page, pagination):
    df = pd.DataFrame({'a': [1, 3, 2, 4, 5, 6, 7, 8, 9], 'b': [6, 5, 6, 7, 7, 7, 7, 7, 7]})
    table = Tabulator(df, disabled=True, pagination=pagination)

    serve_component(page, table)

    page.locator('.tabulator-col-title-holder').nth(2).click()

    page.wait_for_timeout(100)

    page.locator('.tabulator-row').nth(0).click()

    page.keyboard.down('Shift')

    page.locator('.tabulator-row').nth(1).click()

    wait_until(lambda: table.selection == [0, 2], page)


@pytest.mark.parametrize('pagination', ['remote', 'local', None])
def test_range_selection_on_sorted_data_upward(page, pagination):
    df = pd.DataFrame({'a': [1, 3, 2, 4, 5, 6, 7, 8, 9], 'b': [6, 5, 6, 7, 7, 7, 7, 7, 7]})
    table = Tabulator(df, disabled=True, pagination=pagination, page_size=3)

    serve_component(page, table)

    page.locator('.tabulator-col-title-holder').nth(2).click()

    page.wait_for_timeout(100)

    page.locator('.tabulator-row').nth(1).click()

    page.keyboard.down('Shift')

    page.locator('.tabulator-row').nth(0).click()

    wait_until(lambda: table.selection == [2, 0], page)


class Test_RemotePagination:

    @pytest.fixture(autouse=True)
    def setup_widget(self, page):
        self.widget = Tabulator(
            value=pd.DataFrame(np.arange(20) + 100),
            disabled=True,
            pagination="remote",
            page_size=10,
            selectable=self.selectable,
            header_filters=True,
        )
        serve_component(page, self.widget)
        expect(page.locator('.tabulator')).to_have_count(1)

    def check_selected(self, page, expected, ui_count=None):
        if ui_count is None:
            ui_count = len(expected)

        expect(page.locator('.tabulator-selected')).to_have_count(ui_count)

        wait_until(lambda: self.widget.selection == expected, page)

    @contextmanager
    def hold_down_ctrl(self, page):
        key = get_ctrl_modifier()
        page.keyboard.down(key)
        yield
        page.keyboard.up(key)

    @contextmanager
    def hold_down_shift(self, page):
        key = "Shift"
        page.keyboard.down(key)
        yield
        page.keyboard.up(key)

    def get_rows(self, page):
        return page.locator('.tabulator-row[role="row"]')

    def goto_page(self, page, page_number):
        page.locator(f'button.tabulator-page[data-page="{page_number}"]').click()
        first = (page_number - 1) * self.widget.page_size
        expect(self.get_rows(page).first.locator('[tabulator-field="index"]')).to_have_text(str(first))

    def click_sorting(self, page):
        header = page.locator('.tabulator-col[tabulator-field="index"]')
        direction = 'descending' if header.get_attribute('aria-sort') == 'ascending' else 'ascending'
        click_sorter(page, 'index', direction)

    def set_filtering(self, page, number):
        number_input = page.locator('input[type="number"]').first
        number_input.fill(str(number))
        number_input.press("Enter")


class Test_RemotePagination_Selection(Test_RemotePagination):
    selectable = True

    def test_one_item_first_page(self, page):
        rows = self.get_rows(page)

        rows.nth(0).click()
        self.check_selected(page, [0])

        with self.hold_down_ctrl(page):
            rows.nth(0).click()
        self.check_selected(page, [])

    def test_one_item_first_page_and_then_another(self, page):
        rows = self.get_rows(page)

        rows.nth(0).click()
        self.check_selected(page, [0])

        rows.nth(1).click()
        self.check_selected(page, [1])

    def test_two_items_first_page(self, page):
        rows = self.get_rows(page)

        rows.nth(0).click()
        self.check_selected(page, [0])

        with self.hold_down_ctrl(page):
            rows.nth(1).click()
        self.check_selected(page, [0, 1])

    def test_one_item_first_page_goto_second_page(self, page):
        rows = self.get_rows(page)

        rows.nth(0).click()
        self.check_selected(page, [0], 1)

        self.goto_page(page, 2)
        self.check_selected(page, [0], 0)

        self.goto_page(page, 1)
        self.check_selected(page, [0], 1)

    def test_one_item_both_pages_python(self, page):
        self.widget.selection = [0, 10]
        self.check_selected(page, [0, 10], 1)

        self.goto_page(page, 2)
        self.check_selected(page, [0, 10], 1)

    def test_one_item_both_pages(self, page):
        rows = self.get_rows(page)
        rows.nth(0).click()
        self.check_selected(page, [0], 1)

        self.goto_page(page, 2)
        rows = self.get_rows(page)
        with self.hold_down_ctrl(page):
            rows.nth(0).click()
        self.check_selected(page, [0, 10], 1)

    def test_one_item_and_then_second_page(self, page):
        rows = self.get_rows(page)
        rows.nth(0).click()
        self.check_selected(page, [0], 1)

        self.goto_page(page, 2)
        rows = self.get_rows(page)
        rows.nth(0).click()
        self.check_selected(page, [10], 1)

    @pytest.mark.parametrize("selection", (0, 10), ids=["page1", "page2"])
    def test_sorting(self, page, selection):
        self.widget.selection = [selection]
        self.check_selected(page, [selection], int(selection == 0))

        # First sort ascending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 0))

        # Then sort descending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 10))

        # Then back to ascending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 0))

    @pytest.mark.parametrize("selection", (0, 10), ids=["page1", "page2"])
    def test_filtering(self, page, selection):
        self.widget.selection = [selection]
        self.check_selected(page, [selection], int(selection == 0))

        self.set_filtering(page, selection)
        self.check_selected(page, [selection], 1)

        self.set_filtering(page, 1)
        self.check_selected(page, [selection], 0)

    def test_shift_select_page_1(self, page):
        rows = self.get_rows(page)
        with self.hold_down_shift(page):
            rows.nth(0).click()
            rows.nth(2).click()
        self.check_selected(page, [0, 1, 2])

        self.goto_page(page, 2)
        self.check_selected(page, [0, 1, 2], 0)

        self.goto_page(page, 1)
        self.check_selected(page, [0, 1, 2])

    def test_shift_select_page_2(self, page):
        self.check_selected(page, [])

        self.goto_page(page, 2)
        rows = self.get_rows(page)
        with self.hold_down_shift(page):
            rows.nth(0).click()
            rows.nth(2).click()
        self.check_selected(page, [10, 11, 12])

        self.goto_page(page, 1)
        self.check_selected(page, [10, 11, 12], 0)

    def test_shift_select_both_pages(self, page):
        rows = self.get_rows(page)
        with self.hold_down_shift(page):
            rows.nth(0).click()
            rows.nth(2).click()
        self.check_selected(page, [0, 1, 2])

        self.goto_page(page, 2)
        rows = self.get_rows(page)
        with self.hold_down_shift(page):
            rows.nth(0).click()
            rows.nth(2).click()
        self.check_selected(page, [0, 1, 2, 10, 11, 12], 3)

        self.goto_page(page, 1)
        self.check_selected(page, [0, 1, 2, 10, 11, 12], 3)


class Test_RemotePagination_NumberSelection(Test_RemotePagination):
    selectable = 2

    def test_selectable_integer_page_1(self, page):
        rows = self.get_rows(page)
        with self.hold_down_ctrl(page):
            rows.nth(0).click()
            rows.nth(1).click()
        self.check_selected(page, [0, 1])

        with self.hold_down_ctrl(page):
            rows.nth(2).click()
        self.check_selected(page, [1, 2])

        self.goto_page(page, 2)
        self.check_selected(page, [1, 2], 0)

        self.goto_page(page, 1)
        self.check_selected(page, [1, 2])

    def test_selectable_integer_page_2(self, page):
        self.goto_page(page, 2)
        rows = self.get_rows(page)
        with self.hold_down_ctrl(page):
            rows.nth(0).click()
            rows.nth(1).click()
        self.check_selected(page, [10, 11])

        with self.hold_down_ctrl(page):
            rows.nth(2).click()
        self.check_selected(page, [11, 12])

        self.goto_page(page, 1)
        self.check_selected(page, [11, 12], 0)

    def test_selectable_integer_both_pages(self, page):
        rows = self.get_rows(page)
        with self.hold_down_ctrl(page):
            rows.nth(0).click()
            rows.nth(1).click()
        self.check_selected(page, [0, 1])

        self.goto_page(page, 2)
        rows = self.get_rows(page)
        with self.hold_down_ctrl(page):
            rows.nth(0).click()
        self.check_selected(page, [1, 10], 1)

        self.goto_page(page, 1)
        self.check_selected(page, [1, 10], 1)


class Test_RemotePagination_CheckboxSelection(Test_RemotePagination):
    selectable="checkbox"

    def get_checkboxes(self, page):
        return page.locator('input[type="checkbox"]')

    def test_full_firstpage(self, page):
        checkboxes = self.get_checkboxes(page)

        # Select all items on page
        checkboxes.nth(0).click()
        self.check_selected(page, list(range(10)))

        # Deselect last one
        checkboxes.last.click()
        self.check_selected(page, list(range(9)))

    def test_one_item_first_page(self, page):
        checkboxes = self.get_checkboxes(page)

        checkboxes.nth(1).click()
        self.check_selected(page, [0])

        checkboxes.nth(1).click()
        self.check_selected(page, [])

    def test_one_item_first_page_goto_second_page(self, page):
        checkboxes = self.get_checkboxes(page)

        checkboxes.nth(1).click()
        self.check_selected(page, [0], 1)

        self.goto_page(page, 2)
        self.check_selected(page, [0], 0)

        self.goto_page(page, 1)
        self.check_selected(page, [0], 1)

    def test_one_item_both_pages_python(self, page):
        self.widget.selection = [0, 10]
        self.check_selected(page, [0, 10], 1)

        self.goto_page(page, 2)
        self.check_selected(page, [0, 10], 1)

    @pytest.mark.parametrize("selection", (0, 10), ids=["page1", "page2"])
    def test_sorting(self, page, selection):
        self.widget.selection = [selection]
        self.check_selected(page, [selection], int(selection == 0))

        # First sort ascending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 0))

        # Then sort descending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 10))

        # Then back to ascending
        self.click_sorting(page)
        self.check_selected(page, [selection], int(selection == 0))

    def test_sorting_all(self, page):
        checkboxes = self.get_checkboxes(page)

        # Select all items on page
        checkboxes.nth(0).click()

        # First sort ascending
        self.click_sorting(page)
        self.check_selected(page, list(range(10)), 10)

        # Then sort descending
        self.click_sorting(page)
        self.check_selected(page, list(range(10)), 0)

        # Then back to ascending
        self.click_sorting(page)
        self.check_selected(page, list(range(10)), 10)

    @pytest.mark.parametrize("selection", (0, 10), ids=["page1", "page2"])
    def test_filtering(self, page, selection):
        self.widget.selection = [selection]
        self.check_selected(page, [selection], int(selection == 0))

        self.set_filtering(page, selection)
        self.check_selected(page, [selection], 1)

        self.set_filtering(page, 1)
        self.check_selected(page, [selection], 0)

    def test_filtering_all(self, page):
        checkboxes = self.get_checkboxes(page)

        # Select all items on page
        checkboxes.nth(0).click()

        for n in range(10):
            self.set_filtering(page, n)
            self.check_selected(page, list(range(10)), 1)

        for n in range(10, 20):
            self.set_filtering(page, n)
            self.check_selected(page, list(range(10)), 0)
            expect(page.locator('.tabulator')).to_have_count(1)


def test_tabulator_header_tooltips(page):
    df = pd.DataFrame({"header": [True, False, True]})
    widget = Tabulator(df, header_tooltips={"header": "Test"})

    serve_component(page, widget)

    header = page.locator('.tabulator-col-title', has_text="header")
    expect(header).to_have_count(1)
    header.hover()

    page.wait_for_timeout(200)

    expect(page.locator('.tabulator-tooltip')).to_have_text("Test")


def test_tabulator_row_content_markup_wrap(page):
    # https://github.com/holoviz/panel/issues/7388

    df = pd.DataFrame({"col": ["foo"]})
    long_markdown = Markdown("xxxx " * 50)
    widget = Tabulator(df, row_content=lambda row: long_markdown, expanded=[0], width=200)

    serve_component(page, widget)

    md = page.locator('.row-content .bk-panel-models-markup-HTML')

    wait_until(lambda: (box := md.bounding_box()) is not None and box['height'] >= 130, page)


@pytest.fixture(scope='session')
def df_agg():
    data = {
        "employee_id": range(1, 6),
        "gender": ["Male", "Male", "Female", "Male", "Female"],
        "region": ["East", "North", "North", "North", "North"],
        "name": ["Charlie", "Bob", "Alice", "David", "Eve"],
        "salary": [75000.0, 82000.5, np.nan, 64000.0, 91000.0],
        "date_joined": [
            np.nan,  # Charlie
            dt.datetime(2019, 3, 15),  # Bob
            dt.datetime(2020, 1, 10),  # Alice
            dt.datetime(2021, 5, 20),  # David
            dt.datetime(2022, 7, 30),  # Eve
        ],
    }
    return pd.DataFrame(data)


@pytest.fixture(scope='session')
def df_agg_int_column_names(df_agg):
    return df_agg.rename(columns={"salary": 1, "date_joined": 2})


@pytest.mark.parametrize("df", ["df_agg", "df_agg_int_column_names"])
def test_tabulator_hierarchical_data_grouping(page, df, request):
    df_agg = request.getfixturevalue(df)
    widget = Tabulator(df_agg.set_index(["region", "gender", "employee_id"]), hierarchical=True)
    serve_component(page, widget)

    expanded_groups = page.locator('.tabulator-tree-level-0 .tabulator-data-tree-control-collapse')
    collapsed_groups = page.locator('.tabulator-tree-level-0 .tabulator-data-tree-control-expand')

    expect(collapsed_groups).to_have_count(2)
    expect(expanded_groups).to_have_count(0)
    group_east = collapsed_groups.nth(0)
    group_north = collapsed_groups.nth(1)

    # expand first group and see the data there
    group_east.click()
    expect(collapsed_groups).to_have_count(1)
    expect(expanded_groups).to_have_count(1)
    collapsed_genders = page.locator(".tabulator-tree-level-1 .tabulator-data-tree-control-expand")
    expanded_genders = page.locator(".tabulator-tree-level-1 .tabulator-data-tree-control-collapse")
    expect(collapsed_genders).to_have_count(1)
    expect(expanded_genders).to_have_count(0)
    # TODO: uncomment when showing indexes fixed
    # expect(collapsed_genders).to_contain_text("Male")
    collapsed_genders.click()
    employees = page.locator(".tabulator-tree-level-2")
    expect(employees).to_have_count(1)
    # TODO: assert employee id
    expect(employees).to_contain_text("Charlie")

    # collapse 1st group and expand 2nd group and see the data there
    expanded_groups.click()
    group_north.click()
    expect(collapsed_genders).to_have_count(2)
    # note: after clicking 1st gender group, `gender` now has count 1 as we queries for css class
    # .tabulator-data-tree-control-expand
    collapsed_genders.nth(0).click()
    expect(collapsed_genders).to_have_count(1)
    expect(expanded_genders).to_have_count(1)
    expect(employees).to_have_count(2)
    expect(employees.nth(0)).to_contain_text("Bob")
    expect(employees.nth(1)).to_contain_text("David")

    collapsed_genders.nth(0).click()
    expanded_genders.nth(0).click()
    expect(employees).to_have_count(2)
    expect(employees.nth(0)).to_contain_text("Alice")
    expect(employees.nth(1)).to_contain_text("Eve")


def test_tabulator_hierarchical_no_aggregators_leaves_groups_blank(page):
    df = pd.DataFrame(
        {"v": [1, 2, 3, 4], "label": ["x", "y", "z", "w"]},
        index=pd.MultiIndex.from_tuples(
            [("A", 1), ("A", 2), ("B", 1), ("B", 2)], names=["grp", "sub"]
        ),
    )
    widget = Tabulator(df, hierarchical=True)
    serve_component(page, widget)

    rows = page.locator(".tabulator-row.tabulator-tree-level-0")
    expect(rows).to_have_count(2)
    for i in range(2):
        expect(rows.nth(i).locator(".tabulator-cell[tabulator-field='v']")).to_have_text("-")
        expect(rows.nth(i).locator(".tabulator-cell[tabulator-field='label']")).to_have_text("")

    rows.nth(0).locator(".tabulator-data-tree-control").click()
    children = page.locator(".tabulator-row.tabulator-tree-level-1")
    expect(children).to_have_count(2)
    expect(children.nth(0).locator(".tabulator-cell[tabulator-field='v']")).to_have_text("1")
    expect(children.nth(1).locator(".tabulator-cell[tabulator-field='label']")).to_have_text("y")


def test_tabulator_hierarchical_styling(page):
    df = pd.DataFrame(
        {"v": [1, 2, 3, 4]},
        index=pd.MultiIndex.from_tuples(
            [("A", 1), ("A", 2), ("B", 1), ("B", 2)], names=["grp", "sub"]
        ),
    )
    widget = Tabulator(df, hierarchical=True)
    widget.style.map(lambda v: 'color: red' if v > 2 else '', subset=['v'])
    serve_component(page, widget)

    rows = page.locator(".tabulator-row.tabulator-tree-level-0")
    expect(rows).to_have_count(2)
    rows.nth(0).locator(".tabulator-data-tree-control").click()
    rows.nth(1).locator(".tabulator-data-tree-control").click()

    cells = page.locator(".tabulator-row.tabulator-tree-level-1 .tabulator-cell[tabulator-field='v']")
    expect(cells).to_have_count(4)
    expect(cells.nth(1)).to_have_text("2")
    expect(cells.nth(1)).not_to_have_css('color', _color_mapping['red'])
    expect(cells.nth(2)).to_have_text("3")
    expect(cells.nth(2)).to_have_css('color', _color_mapping['red'])
    expect(cells.nth(3)).to_have_css('color', _color_mapping['red'])


def test_tabulator_hierarchical_boolean_leaf_sort(page):
    index = pd.MultiIndex.from_product([['B', 'A'], [True, False]], names=['group', 'flag'])
    widget = Tabulator(pd.DataFrame({'value': range(4)}, index=index), hierarchical=True)
    serve_component(page, widget)

    labels = page.locator(".tabulator-tree-level-0 .tabulator-cell[tabulator-field='flag']")
    expect(labels).to_have_text(['B', 'A'])
    page.locator(".tabulator-col[tabulator-field='flag'] .tabulator-col-sorter").click()
    expect(labels).to_have_text(['A', 'B'])


def test_tabulator_hierarchical_mixed_index_labels(page):
    df = pd.DataFrame(
        {"v": [1, 2, 3, 4]},
        index=pd.MultiIndex.from_tuples(
            [("A", 1), ("A", 2), ("B", 1), ("B", 2)], names=["grp", "sub"]
        ),
    )
    widget = Tabulator(df, hierarchical=True)
    serve_component(page, widget)

    rows = page.locator(".tabulator-row.tabulator-tree-level-0")
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator(".tabulator-cell[tabulator-field='sub']")).to_have_text("A")
    expect(rows.nth(1).locator(".tabulator-cell[tabulator-field='sub']")).to_have_text("B")

    rows.nth(0).locator(".tabulator-data-tree-control").click()
    children = page.locator(".tabulator-row.tabulator-tree-level-1")
    expect(children.nth(0).locator(".tabulator-cell[tabulator-field='sub']")).to_have_text("1")
    expect(children.nth(1).locator(".tabulator-cell[tabulator-field='sub']")).to_have_text("2")


@pytest.mark.parametrize("aggs", [
    {"region": "min", "gender": "max"},
    {"region": "min", "gender": {"salary": "max", "date_joined": "max"}},
    {"region": {"salary": "min", "date_joined": "min"}, "gender": {"salary": "max", "date_joined": "max"}},
    {"region": {"salary": "min", "date_joined": "min"}, "gender": "max"},
])
def test_tabulator_aggregators_data_aggregation(page, df_agg, aggs):
    # TODO: parametrize agg_method, index level and column
    widget = Tabulator(df_agg.set_index(["region", "gender", "employee_id"]), hierarchical=True, aggregators=aggs)
    serve_component(page, widget)

    column_titles = page.locator('.tabulator-col-title')
    col_mapping = {"salary": 3, "date_joined": 4}
    for col in col_mapping:
        expect(column_titles.nth(col_mapping[col])).to_have_text(col)

    expected_results = {
        "region": {
            "region1": {"salary": "75,000.0", "date_joined": "-"},
            "region2": {"salary": "82,000.5", "date_joined": "2021-05-20 00:00:00"},
        },
        "gender": {
            "region1": {
                "Male": {"salary": "75,000.0", "date_joined": "-"},
                # "Female": {},  # no female in this region
            },
            "region2": {
                "Male": {"salary": "82,000.5", "date_joined": "2021-05-20 00:00:00"},
                "Female": {"salary": "-", "date_joined": "2022-07-30 00:00:00"},
            },
        }
    }

    # region level
    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(2)

    # The aggregated cells are filled in after the rows are rendered
    def check_region_agged():
        agged = {
            "region1": rows.nth(0).locator(".tabulator-cell").all_inner_texts(),
            "region2": rows.nth(1).locator(".tabulator-cell").all_inner_texts(),
        }
        region_agged = {
            region: {col: agged[region][col_mapping[col]] for col in col_mapping} for region in agged
        }
        assert region_agged == expected_results["region"]

    wait_until(check_region_agged, page)

    regions = page.locator('.tabulator-tree-level-0 .tabulator-data-tree-control-expand')
    # expand all region groups and see the data there
    regions.nth(0).click()
    regions.nth(0).click()
    rows = page.locator(".tabulator-row.tabulator-tree-level-1")
    expect(rows).to_have_count(3)

    def check_gender_agged():
        agged = {
            "region1": {"Male": rows.nth(0).locator(".tabulator-cell").all_inner_texts()},
            "region2": {
                "Male": rows.nth(1).locator(".tabulator-cell").all_inner_texts(),
                "Female": rows.nth(2).locator(".tabulator-cell").all_inner_texts(),
            },
        }
        gender_agged = {
            region: {
                gender: {col: agged[region][gender][col_mapping[col]] for col in col_mapping} for gender in agged[region]} for region in agged
        }
        assert gender_agged == expected_results["gender"]

    wait_until(check_gender_agged, page)


@pytest.mark.parametrize("aggs", [
    {"region": "min", "gender": "max"},
    {"region": "min", "gender": {1: "max", 2: "max"}},
    {"region": {1: "min", 2: "min"}, "gender": {1: "max", 2: "max"}},
    {"region": {1: "min", 2: "min"}, "gender": "max"},
])
def test_tabulator_aggregators_data_aggregation_numeric_column_names(page, df_agg_int_column_names, aggs):
    # TODO: parametrize agg_method, index level and column
    df_agg = df_agg_int_column_names
    widget = Tabulator(df_agg.set_index(["region", "gender", "employee_id"]), hierarchical=True, aggregators=aggs)
    serve_component(page, widget)

    column_titles = page.locator('.tabulator-col-title')
    col_mapping = {1: 3, 2: 4}
    for col in col_mapping:
        expect(column_titles.nth(col_mapping[col])).to_have_text(str(col))

    expected_results = {
        "region": {
            "region1": {1: "75,000.0", 2: "-"},
            "region2": {1: "82,000.5", 2: "2021-05-20 00:00:00"},
        },
        "gender": {
            "region1": {
                "Male": {1: "75,000.0", 2: "-"},
                # "Female": {},  # no female in this region
            },
            "region2": {
                "Male": {1: "82,000.5", 2: "2021-05-20 00:00:00"},
                "Female": {1: "-", 2: "2022-07-30 00:00:00"},
            },
        }
    }

    # region level
    rows = page.locator('.tabulator-row')
    expect(rows).to_have_count(2)

    # The aggregated cells are filled in after the rows are rendered
    def check_region_agged():
        agged = {
            "region1": rows.nth(0).locator(".tabulator-cell").all_inner_texts(),
            "region2": rows.nth(1).locator(".tabulator-cell").all_inner_texts(),
        }
        region_agged = {
            region: {col: agged[region][col_mapping[col]] for col in col_mapping} for region in agged
        }
        assert region_agged == expected_results["region"]

    wait_until(check_region_agged, page)

    regions = page.locator('.tabulator-tree-level-0 .tabulator-data-tree-control-expand')
    # expand all region groups and see the data there
    regions.nth(0).click()
    regions.nth(0).click()
    rows = page.locator(".tabulator-row.tabulator-tree-level-1")
    expect(rows).to_have_count(3)

    def check_gender_agged():
        agged = {
            "region1": {"Male": rows.nth(0).locator(".tabulator-cell").all_inner_texts()},
            "region2": {
                "Male": rows.nth(1).locator(".tabulator-cell").all_inner_texts(),
                "Female": rows.nth(2).locator(".tabulator-cell").all_inner_texts(),
            },
        }
        gender_agged = {
            region: {
                gender: {col: agged[region][gender][col_mapping[col]] for col in col_mapping} for gender in agged[region]} for region in agged
        }
        assert gender_agged == expected_results["gender"]

    wait_until(check_gender_agged, page)


@pytest.mark.parametrize('show_index', [True, False])
def test_tabulator_show_index_toggle(page, show_index):
    s = Switch(value=show_index)
    t = Tabulator(pd.DataFrame(range(10)), show_index=s)
    row = Column(s, t)
    serve_component(page, row)

    expect(page.locator('text="index"')).to_have_count(int(show_index))

    page.locator('.bk-knob').first.click()
    expect(page.locator('text="index"')).to_have_count(int(not show_index))

    page.locator('.bk-knob').first.click()
    expect(page.locator('text="index"')).to_have_count(int(show_index))


def test_tabulator_jscallback_selection_fires_on_row_click(page, df_mixed):
    widget = Tabulator(df_mixed)
    widget.jscallback(selection="document.title = 'selected'")

    serve_component(page, widget)

    page.locator('text="idx0"').click()

    wait_until(lambda: page.title() == 'selected', page)


def test_tabulator_stream_appends_rows_in_place(page):
    df = pd.DataFrame({'col': np.arange(30)})
    widget = Tabulator(df, height=200, selection=[2, 3])

    serve_component(page, widget)

    expect(page.locator('.tabulator-row.tabulator-selected')).to_have_count(2)

    # Tag a rendered row so a rebuild of the table can be detected
    page.locator('.tabulator-row').first.evaluate("el => el.setAttribute('data-kept', '1')")
    table = page.locator('.pnx-tabulator .tabulator-table')
    height_before = table.evaluate("el => el.offsetHeight")

    holder = page.locator('.pnx-tabulator .tabulator-tableholder')
    holder.evaluate("el => { el.scrollTop = 50 }")
    wait_until(lambda: holder.evaluate("el => el.scrollTop") > 0, page)
    scroll_top = holder.evaluate("el => el.scrollTop")

    widget.stream(pd.DataFrame({'col': np.arange(30, 35)}), follow=False)

    wait_until(lambda: table.evaluate("el => el.offsetHeight") > height_before, page)

    expect(page.locator('.tabulator-row[data-kept="1"]')).to_have_count(1)
    expect(page.locator('.tabulator-row.tabulator-selected')).to_have_count(2)
    assert widget.selection == [2, 3]
    assert holder.evaluate("el => el.scrollTop") == scroll_top


def test_tabulator_stream_pagination_appends_at_end(page):
    df = pd.DataFrame({'col': [f'v{i}' for i in range(30)]})
    widget = Tabulator(df, pagination='local', page_size=10)

    serve_component(page, widget)

    expect(page.locator('.tabulator-row')).to_have_count(10)

    widget.stream(pd.DataFrame({'col': [f'v{i}' for i in range(30, 35)]}))

    # The streamed rows are appended after the existing rows, not on the page shown
    expect(page.locator('.tabulator-page.active')).to_have_text('4')
    expect(page.locator('.tabulator-row')).to_have_count(5)
    expect(page.locator('.tabulator-row')).to_contain_text([f'v{i}' for i in range(30, 35)])

    widget.page = 1
    expect(page.locator('.tabulator-row')).to_contain_text([f'v{i}' for i in range(10)])


def _serve_paginated_stream_table(page, pagination, start_page):
    widget = Tabulator(
        pd.DataFrame({'col': [f'v{i}' for i in range(25)]}),
        pagination=pagination, page_size=10
    )
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    msgs, _ = serve_component(page, widget)
    widget.page = start_page
    expect(page.locator('.tabulator-page.active')).to_have_text(str(start_page))
    return widget, msgs, errors


def _assert_page(page, widget, number, values, msgs, errors):
    expect(page.locator('.tabulator-page.active')).to_have_text(str(number))
    expect(page.locator('[tabulator-field=col][role=gridcell]')).to_have_text(values)
    assert widget.page == number
    page.wait_for_timeout(200)
    assert errors == []
    assert [msg.text for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']] == []


@pytest.mark.parametrize('pagination', ['local', 'remote'])
@pytest.mark.parametrize('start_page', [1, 3])
def test_tabulator_stream_follow_pagination_to_new_page(page, pagination, start_page):
    widget, msgs, errors = _serve_paginated_stream_table(page, pagination, start_page)

    widget.stream(pd.DataFrame({'col': [f'v{i}' for i in range(25, 33)]}))

    _assert_page(page, widget, 4, ['v30', 'v31', 'v32'], msgs, errors)


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_stream_follow_pagination_onto_current_page(page, pagination):
    widget, msgs, errors = _serve_paginated_stream_table(page, pagination, 3)

    widget.stream(pd.DataFrame({'col': ['v25', 'v26', 'v27']}))

    _assert_page(page, widget, 3, [f'v{i}' for i in range(20, 28)], msgs, errors)


@pytest.mark.parametrize('pagination', ['local', 'remote'])
@pytest.mark.parametrize('as_dict', [False, True])
def test_tabulator_stream_no_follow_pagination_keeps_page(page, pagination, as_dict):
    widget, msgs, errors = _serve_paginated_stream_table(page, pagination, 1)

    value = {'col': [f'v{i}' for i in range(25, 33)]}
    widget.stream(value if as_dict else pd.DataFrame(value), follow=False)

    _assert_page(page, widget, 1, [f'v{i}' for i in range(10)], msgs, errors)

    widget.page = 4
    _assert_page(page, widget, 4, ['v30', 'v31', 'v32'], msgs, errors)


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_stream_no_follow_pagination_onto_current_page(page, pagination):
    widget, msgs, errors = _serve_paginated_stream_table(page, pagination, 3)

    widget.stream(pd.DataFrame({'col': [f'v{i}' for i in range(25, 33)]}), follow=False)

    _assert_page(page, widget, 3, [f'v{i}' for i in range(20, 30)], msgs, errors)


def test_tabulator_stream_rollover_rebuilds_rows(page):
    df = pd.DataFrame({'col': [f'v{i}' for i in range(10)]})
    widget = Tabulator(df, height=400)

    serve_component(page, widget)

    expect(page.locator('.tabulator-row')).to_have_count(10)

    widget.stream(pd.DataFrame({'col': [f'v{i}' for i in range(10, 15)]}), rollover=12)

    expect(page.locator('.tabulator-row')).to_have_count(12)
    expect(page.locator('text="v3"')).to_have_count(1)
    expect(page.locator('text="v2"')).to_have_count(0)
    expect(page.locator('text="v14"')).to_have_count(1)
    assert len(widget.value) == 12


def test_tabulator_patch_updates_cell_in_place(page):
    df = pd.DataFrame({'col': [f'v{i}' for i in range(30)]})
    widget = Tabulator(df, height=200)

    serve_component(page, widget)

    wait_for_table(page)
    cell = page.locator('.tabulator-cell', has=page.locator('text="v2"'))
    cell.evaluate("el => el.setAttribute('data-kept', '1')")

    widget.patch({'col': [(2, 'patched')]})

    expect(page.locator('text="patched"')).to_have_count(1)
    # The cell element was updated rather than the table rebuilt
    expect(page.locator('.tabulator-cell[data-kept="1"]')).to_have_text('patched')
    expect(page.locator('text="v2"')).to_have_count(0)


def _filter_header(page, value):
    header = page.locator('input[type="search"]')
    header.fill(value)
    header.press('Enter')


def test_tabulator_patch_with_sorter_resorts_rows(page):
    df = pd.DataFrame({'v': [3, 7, 1, 9, 5, 2, 8, 4, 6, 0]})
    widget = Tabulator(df, sorters=[{'field': 'v', 'dir': 'desc'}], show_index=False)

    serve_component(page, widget)

    cells = page.locator('.tabulator-row .tabulator-cell[tabulator-field="v"]')
    expect(cells).to_have_text([str(v) for v in range(9, -1, -1)])

    widget.patch({'v': [(2, 10), (3, -1)]})

    expect(cells).to_have_text(['10', '8', '7', '6', '5', '4', '3', '2', '0', '-1'])


def test_tabulator_stream_with_sorter_resorts_rows(page):
    df = pd.DataFrame({'v': [3, 7, 1, 9, 5]})
    widget = Tabulator(df, sorters=[{'field': 'v', 'dir': 'asc'}], show_index=False)

    serve_component(page, widget)

    cells = page.locator('.tabulator-row .tabulator-cell[tabulator-field="v"]')
    expect(cells).to_have_text(['1', '3', '5', '7', '9'])

    widget.stream(pd.DataFrame({'v': [4, 0, 8]}), follow=False)

    expect(cells).to_have_text(['0', '1', '3', '4', '5', '7', '8', '9'])


def test_tabulator_patch_with_header_filter_refilters_rows(page):
    df = pd.DataFrame({'s': [f'{"A" if i % 2 else "B"}{i}' for i in range(10)]})
    widget = Tabulator(df, header_filters={'s': {'type': 'input', 'func': 'like'}}, show_index=False)

    serve_component(page, widget)

    _filter_header(page, 'A')
    wait_until(lambda: len(widget.filters) == 1, page)

    cells = page.locator('.tabulator-row .tabulator-cell[tabulator-field="s"]')
    expect(cells).to_have_text(['A1', 'A3', 'A5', 'A7', 'A9'])

    widget.patch({'s': [(0, 'A0'), (3, 'B3')]})

    expect(cells).to_have_text(['A0', 'A1', 'A5', 'A7', 'A9'])


def test_tabulator_stream_with_header_filter_filters_rows(page):
    df = pd.DataFrame({'s': ['A0', 'B1', 'A2']})
    widget = Tabulator(df, header_filters={'s': {'type': 'input', 'func': 'like'}}, show_index=False)

    serve_component(page, widget)

    _filter_header(page, 'A')
    wait_until(lambda: len(widget.filters) == 1, page)

    cells = page.locator('.tabulator-row .tabulator-cell[tabulator-field="s"]')
    expect(cells).to_have_text(['A0', 'A2'])

    widget.stream(pd.DataFrame({'s': ['B3', 'A4', 'B5']}), follow=False)

    expect(cells).to_have_text(['A0', 'A2', 'A4'])


def test_tabulator_selection_many_rows_scrolls_once(page):
    df = pd.DataFrame({'col': np.arange(200)})
    widget = Tabulator(df, height=200)

    serve_component(page, widget)

    wait_for_table(page)

    page.evaluate("""() => {
      const view = Bokeh.index.query_one((view) => view.model.type.endsWith('DataTabulator'))
      const scrollToRow = view.tabulator.scrollToRow.bind(view.tabulator)
      window.__scroll_calls = 0
      view.tabulator.scrollToRow = (...args) => {
        window.__scroll_calls += 1
        return scrollToRow(...args)
      }
    }""")

    widget.selection = list(range(50, 150))

    # The last selected row is scrolled into view
    expect(page.locator('.tabulator-row.tabulator-selected', has_text='149')).to_have_count(1)
    assert page.evaluate("window.__scroll_calls") == 1


def test_tabulator_sorters_kept_across_rerender(page):
    df = pd.DataFrame({
        'col1': [1, 2, 3, 4],
        'col2': [1, 4, 3, 2],
    })
    sorters = [{'field': 'col1', 'dir': 'desc'}, {'field': 'col2', 'dir': 'asc'}]
    widget = Tabulator(df, sorters=sorters)

    serve_component(page, widget)

    first_cell = page.locator('.tabulator-cell:visible').first
    expect(first_cell).to_have_text('3')

    page.locator('.pnx-tabulator').evaluate("el => el.setAttribute('data-old', '1')")

    # Changing the layout re-renders the table, which must keep the sort order
    widget.layout = 'fit_data_fill'

    expect(page.locator('.pnx-tabulator[data-old="1"]')).to_have_count(0)
    expect(page.locator('.tabulator-cell:visible').first).to_have_text('3')
    assert widget.sorters == sorters


def test_tabulator_edit_after_value_trigger_is_processed(page, df_mixed):
    widget = Tabulator(df_mixed)

    values = []
    widget.on_edit(lambda e: values.append((e.column, e.row, e.old, e.value)))

    serve_component(page, widget)

    # Re-sending identical data must neither register as an edit nor
    # swallow the edit that follows it.
    with wait_for_data_update(page):
        widget.param.trigger('value')
    assert values == []

    cell = page.locator('text="A"')
    cell.click()
    editable_cell = page.locator('input[type="text"]')
    editable_cell.fill("AA")
    editable_cell.press('Enter')

    wait_until(lambda: len(values) >= 1, page)
    assert values == [('str', 0, 'A', 'AA')]
    assert df_mixed.at['idx0', 'str'] == 'AA'
    expect(page.locator('text="AA"')).to_have_count(1)

    with wait_for_data_update(page):
        widget.param.trigger('value')
    assert len(values) == 1
    expect(page.locator('text="AA"')).to_have_count(1)


def _header_width(page, field):
    return page.locator(f'.tabulator-col[tabulator-field="{field}"]').evaluate('el => el.getBoundingClientRect().width')


def test_tabulator_fit_data_fill_refits_on_cell_edit(page):
    widget = Tabulator(pd.DataFrame({'A': ['x', 'y'], 'B': ['1', '2']}), layout='fit_data_fill', width=600)

    serve_component(page, widget)

    wait_for_table(page)
    initial = _header_width(page, 'A')
    cell = page.locator('.tabulator-cell[tabulator-field="A"]').first
    cell.dblclick()
    editor = page.locator('input[type="text"]')
    editor.fill('a much much longer value in column A')
    editor.press('Enter')

    wait_until(lambda: widget.value.at[0, 'A'] == 'a much much longer value in column A', page)
    wait_until(lambda: _header_width(page, 'A') > initial + 50, page)


def test_tabulator_fit_data_fill_refits_on_value_replacement(page):
    df = pd.DataFrame({'A': ['x', 'y'], 'B': ['1', '2']})
    widget = Tabulator(df, layout='fit_data_fill', width=600)

    serve_component(page, widget)

    wait_for_table(page)
    initial = _header_width(page, 'A')
    widget.value = pd.DataFrame({'A': ['a much much longer value in column A', 'y'], 'B': ['1', '2']})

    wait_until(lambda: _header_width(page, 'A') > initial + 50, page)


def test_tabulator_fit_data_fill_keeps_manually_resized_columns(page):
    widget = Tabulator(pd.DataFrame({'A': ['x', 'y'], 'B': ['1', '2']}), layout='fit_data_fill', width=600)

    serve_component(page, widget)

    header = page.locator('.tabulator-col[tabulator-field="A"]')
    # The hidden table does not receive the mouse events of the drag.
    expect(header).to_be_visible()
    box = header.bounding_box()
    edge = box['x'] + box['width'] + 1
    y = box['y'] + box['height'] / 2
    page.mouse.move(edge, y)
    page.mouse.down()
    page.mouse.move(edge + 120, y, steps=5)
    page.mouse.up()
    resized = _header_width(page, 'A')
    assert resized > 100

    widget.value = pd.DataFrame({'A': ['z', 'y'], 'B': ['1', '2']})

    wait_until(lambda: widget.value.at[0, 'A'] == 'z', page)
    page.wait_for_timeout(300)
    assert _header_width(page, 'A') == resized


def test_tabulator_fit_data_fill_refits_other_columns_after_manual_resize(page):
    widget = Tabulator(pd.DataFrame({'A': ['x', 'y'], 'B': ['1', '2']}), layout='fit_data_fill', width=600)

    serve_component(page, widget)

    header = page.locator('.tabulator-col[tabulator-field="A"]')
    # The hidden table does not receive the mouse events of the drag.
    expect(header).to_be_visible()
    box = header.bounding_box()
    edge = box['x'] + box['width'] + 1
    y = box['y'] + box['height'] / 2
    page.mouse.move(edge, y)
    page.mouse.down()
    page.mouse.move(edge + 120, y, steps=5)
    page.mouse.up()
    resized = _header_width(page, 'A')
    initial_b = _header_width(page, 'B')

    widget.value = pd.DataFrame({'A': ['z', 'y'], 'B': ['a much much longer value in column B', '2']})

    wait_until(lambda: _header_width(page, 'B') > initial_b + 50, page)
    assert _header_width(page, 'A') == resized


def test_tabulator_bool_column_ticks(page):
    df = pd.DataFrame({'flag': [True, False]})
    widget = Tabulator(df, show_index=False)

    serve_component(page, widget)

    cells = page.locator('.tabulator-cell[tabulator-field="flag"]')
    expect(cells).to_have_count(2)
    expect(cells.nth(0).locator('svg')).to_have_count(1)
    expect(cells.nth(1).locator('svg')).to_have_count(0)
    expect(cells.nth(0)).to_have_css('text-align', 'center')


def test_tabulator_placeholder(page):
    widget = Tabulator(pd.DataFrame({'a': [1]}).iloc[:0], placeholder='No rows')

    serve_component(page, widget)

    expect(page.locator('.tabulator-placeholder')).to_have_text('No rows')

    widget.placeholder = 'Nothing here'

    expect(page.locator('.tabulator-placeholder')).to_have_text('Nothing here')


def test_tabulator_placeholder_is_text(page):
    markup = '<img src=x onerror="window.__xss=1"><b>bold</b>'
    widget = Tabulator(pd.DataFrame({'a': [1]}).iloc[:0], placeholder=markup)

    serve_component(page, widget)

    placeholder = page.locator('.tabulator-placeholder')
    expect(placeholder).to_have_text(markup)
    expect(placeholder.locator('img')).to_have_count(0)
    expect(placeholder.locator('b')).to_have_count(0)
    assert page.evaluate('window.__xss') is None


@pytest.mark.parametrize(('size', 'change', 'expected_page'), [
    (25, 'size_only', 2),
    (5, 'size_only', 5),
    (25, 'together', 1),
    (15, 'together', 2),
    (25, 'sequential', 1),
    (25, 'watcher', 1),
])
def test_tabulator_remote_page_size_on_last_page(page, size, change, expected_page):
    widget = Tabulator(pd.DataFrame({'a': range(41)}), pagination='remote', page_size=10)

    def change_page(event):
        if change == 'together':
            widget.param.update(page_size=size, page=expected_page)
        else:
            if change == 'watcher':
                widget.param.watch(lambda e: widget.param.update(page=expected_page), 'page')
            widget.page_size = size
            if change == 'sequential':
                widget.page = expected_page

    resize = Button(label='Resize')
    resize.on_click(change_page)
    serve_component(page, Column(resize, widget))
    counter = page.locator('.tabulator-page-counter')
    page.locator('.tabulator-page[data-page="last"]').click()
    expect(counter).to_have_text('41–41 of 41')
    wait_until(lambda: widget.page == 5, page)

    page.get_by_role('button', name='Resize').click()
    start = (expected_page - 1) * size
    stop = min(start + size, 41)
    expect(counter).to_have_text(f'{start + 1}–{stop} of 41')
    indices = page.locator('.tabulator-cell[tabulator-field="index"]')
    expect(indices).to_have_text([str(i) for i in range(start, stop)])

    indices.first.click()
    wait_until(lambda: widget.selection == [start], page)
    assert widget.page == expected_page
    expect(page.locator('.tabulator-page.active')).to_have_text(str(expected_page))


@pytest.mark.parametrize(('height', 'size'), [(None, 17), (200, 4)])
def test_tabulator_remote_page_size_reset(page, height, size):
    widget = Tabulator(
        pd.DataFrame({'a': range(41)}), pagination='remote', page_size=10, height=height,
        initial_page_size=17, page_size_options=[10, 25],
    )
    reset = Button(label='Reset size')
    reset.on_click(lambda event: widget.param.update(page_size=None))
    serve_component(page, Column(reset, widget))
    counter = page.locator('.tabulator-page-counter')
    page.locator('.tabulator-page[data-page="next"]').click()
    expect(counter).to_have_text('11–20 of 41')
    wait_until(lambda: widget.page == 2, page)

    # A pending resize can run after the size resets but before the new rows arrive.
    page.evaluate("""() => {
      const view = Bokeh.index.query_one(v => v.model.type.endsWith('DataTabulator'))
      view.model.properties.page_size.change.connect(() => {
        if (view.model.page_size === null) view.recompute_page_size()
      })
    }""")
    page.get_by_role('button', name='Reset size').click()
    indices = page.locator('.tabulator-cell[tabulator-field="index"]')
    expect(indices).to_have_text([str(i) for i in range(size, 2 * size)])
    expect(counter).to_have_text(f'{size + 1}–{2 * size} of 41')
    expect(page.locator('.tabulator-page-size')).to_have_value(str(size))
    wait_until(lambda: widget.page_size == size, page)
    indices.first.click()
    wait_until(lambda: widget.selection == [size], page)
    expect(page.locator('.tabulator-page.active')).to_have_text('2')
    assert widget.page == 2


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_page_size_options(page, pagination):
    df = pd.DataFrame({'a': range(30)})
    widget = Tabulator(df, pagination=pagination, page_size=10, page_size_options=[10, 25])

    serve_component(page, widget)

    counter = page.locator('.tabulator-page-counter')
    select = page.locator('.tabulator-page-size')
    expect(counter).to_have_text('1–10 of 30')
    expect(select.locator('option')).to_have_count(2)

    page.locator('.tabulator-page[data-page="last"]').click()
    expect(counter).to_have_text('21–30 of 30')
    wait_until(lambda: widget.page == 3, page)

    select.select_option('25')
    wait_until(lambda: widget.page_size == 25 and widget.page == 1, page)
    expect(counter).to_have_text('1–25 of 30')
    expect(page.locator('.tabulator-page.active')).to_have_text('1')
    indices = page.locator('.tabulator-cell[tabulator-field="index"]')
    expect(indices).to_have_text([str(i) for i in range(25)])

    widget.page_size = 10
    expect(select).to_have_value('10')
    expect(counter).to_have_text('1–10 of 30')

    widget.add_filter(lambda df: df[df.a < 12])
    expect(counter).to_have_text('1–10 of 12')


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_page_counter_without_page_size_options(page, pagination):
    df = pd.DataFrame({'a': range(25)})
    widget = Tabulator(df, pagination=pagination, page_size=10)

    serve_component(page, widget)

    counter = page.locator('.tabulator-page-counter')
    expect(counter).to_have_text('1–10 of 25')
    expect(page.locator('.tabulator-page-size')).to_have_count(0)

    page.locator('.tabulator-page[data-page="last"]').click()
    expect(counter).to_have_text('21–25 of 25')
    wait_until(lambda: widget.page == 3, page)


def test_tabulator_page_counter_configuration_override(page):
    df = pd.DataFrame({'a': range(25)})
    widget = Tabulator(df, pagination='local', page_size=10, configuration={'paginationCounter': 'pages'})

    serve_component(page, widget)

    expect(page.locator('.tabulator-page-counter')).to_contain_text('1 of 3')


@pytest.mark.parametrize('pagination', ['local', 'remote'])
def test_tabulator_page_size_options_list_only_the_current_size(page, pagination):
    df = pd.DataFrame({'a': range(100)})
    widget = Tabulator(df, pagination=pagination, height=300, page_size_options=[10, 25])

    serve_component(page, widget)

    options = page.locator('.tabulator-page-size option')
    wait_until(lambda: widget.page_size is not None, page)
    expected = sorted({10, 25, widget.page_size})
    expect(options).to_have_text([str(size) for size in expected])

    widget.page_size = 7
    expect(options).to_have_text(['7', '10', '25'])

    widget.page_size = 13
    expect(options).to_have_text(['10', '13', '25'])

    widget.page_size = 25
    expect(options).to_have_text(['10', '25'])


def test_tabulator_updates_before_render(page):
    widget = Tabulator(
        pd.DataFrame({'a': range(4), 'b': range(4)}), show_index=False, pagination='local', page_size=1,
        stylesheets=['.tall .tabulator-row .tabulator-cell { padding: 20px 4px; }'],
    )
    serve_component(page, widget)
    expect(page.locator('.tabulator-row')).to_be_visible()
    views = page.evaluate_handle("""async () => {
        const {build_view} = Bokeh.require('core/build_views')
        const model = Object.values(Bokeh.index)[0].model.clone()
        const pending = await build_view(model)
        const live = await build_view(model)
        live.el.id = 'live'
        pending.el.id = 'pending'
        live.render_to(document.body)
        return {live, pending}
    }""")
    row = page.locator('#live .tabulator-row')
    expect(row).to_be_visible()
    before = row.bounding_box()['height']
    views.evaluate("({live}) => { live.model.theme_classes = ['tall'] }")
    wait_until(lambda: row.bounding_box()['height'] >= before + 20, page)

    with page.expect_download():
        views.evaluate("({live}) => { live.model.download = true }")
    views.evaluate("""({live}) => {
        const model = live.model
        model.properties.children.change.emit()
        model.sorters = [{field: 'a', dir: 'desc'}]
        model.page_size = 2
        model.max_page = 2
        model.page = 2
    }""")
    expect(row.locator(".tabulator-cell[tabulator-field='a']")).to_have_text(['1', '0'])
    views.evaluate("""({live, pending}) => {
        const model = live.model
        model.frozen_rows = [0]
        const [a, b] = model.columns
        const column = a.clone()
        column.title = 'Updated'
        model.columns = [column, b]
        model.hidden_columns = ['b']
        pending.render_to(document.body)
    }""")
    for view in ['#live', '#pending']:
        table = page.locator(f'{view} .tabulator.tall')
        expect(table.get_by_text('Updated')).to_be_visible()
        expect(table.locator(".tabulator-cell[tabulator-field='b']").first).to_be_hidden()
        expect(table.locator('.tabulator-frozen-rows-holder .tabulator-row')).to_have_count(1)
    assert views.evaluate("""async ({live, pending}) => {
        const rendering = live.renderChildren()
        live.remove()
        pending.remove()
        await rendering
        return live.tabulator == null && pending.tabulator == null
    }""")


def test_tabulator_theme_classes_redraw_rows(page):
    df = pd.DataFrame({'a': range(3)})
    widget = Tabulator(df, stylesheets=['.tall .tabulator-row .tabulator-cell { padding: 20px 4px; }'])

    serve_component(page, widget)

    row = page.locator('.tabulator-row').first
    expect(row).to_be_visible()
    before = row.bounding_box()['height']

    widget.theme_classes = ['tall']

    wait_until(lambda: row.bounding_box()['height'] >= before + 20, page)


def test_tabulator_scrolled_x_class(page):
    df = pd.DataFrame({f'column_{i}': range(3) for i in range(20)})
    widget = Tabulator(df, width=300)

    serve_component(page, widget)
    wait_for_table(page)

    table = page.locator('.pnx-tabulator')
    expect(table).not_to_have_class(re.compile('pnx-scrolled-x'))

    holder = page.locator('.tabulator-tableholder')
    holder.evaluate('el => { el.scrollLeft = 200 }')
    expect(table).to_have_class(re.compile('pnx-scrolled-x'))

    widget.theme_classes = ['compact']
    expect(table).to_have_class(re.compile('compact'))
    wait_for_table(page)
    expect(holder).to_have_js_property('scrollLeft', 200)
    expect(table).to_have_class(re.compile('pnx-scrolled-x'))

    holder.evaluate('el => { el.scrollLeft = 0 }')
    expect(table).not_to_have_class(re.compile('pnx-scrolled-x'))
