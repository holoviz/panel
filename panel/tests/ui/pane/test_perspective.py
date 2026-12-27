from pathlib import Path
from urllib.parse import urlparse

import bokeh
import pandas as pd
import pytest

pytest.importorskip("playwright")

from bokeh.util.paths import bokehjs_path
from playwright.sync_api import expect

from panel.config import config
from panel.layout import Column, Row
from panel.pane.perspective import PERSPECTIVE_VERSION, Perspective
from panel.tests.util import (
    CDN_DIST_PATTERN, serve_component, serve_local_dist, wait_until,
)
from panel.widgets import Button, Checkbox

pytestmark = pytest.mark.ui


@pytest.fixture
def perspective_data():
    data = {
        "A": [0.0, 1.0, 2.0, 3.0, 4.0],
        "B": [0.0, 1.0, 0.0, 1.0, 0.0],
        "C": ["foo1", "foo2", "foo3", "foo4", "foo5"],
        "D": pd.bdate_range("1/1/2009", periods=5),
    }
    return pd.DataFrame(data)


def _save(page, nth=0):
    return page.locator('perspective-viewer').nth(nth).evaluate("""async (viewer) => {
      try { return await viewer.save() } catch (e) { return null }
    }""")


def _restore(page, config, nth=0):
    page.locator('perspective-viewer').nth(nth).evaluate(
        "async (viewer, config) => await viewer.restore(config)", config
    )


def _view_data(page, nth=0):
    # The viewer has no view for a moment while it switches tables
    return page.locator('perspective-viewer').nth(nth).evaluate("""async (viewer) => {
      try {
        const view = await viewer.getView()
        return await view.to_columns()
      } catch (e) {
        if (String(e).includes('No View')) { return null }
        throw e
      }
    }""")


def _num_rows(page, nth=0):
    return page.locator('perspective-viewer').nth(nth).evaluate("""async (viewer) => {
      const table = await viewer.getTable()
      return await table.size()
    }""")


def wait_for_viewer(page, count=1):
    expect(page.locator('perspective-viewer')).to_have_count(count, timeout=20000)
    for i in range(count):
        wait_until(lambda i=i: (_save(page, i) or {}).get('table') is not None, page, timeout=20000)


def _console_errors(msgs):
    return [msg for msg in msgs if msg.type == 'error' and 'favicon' not in msg.location['url']]


def test_perspective_no_console_errors(page, perspective_data):
    perspective = Perspective(perspective_data)

    msgs, _ = serve_component(page, perspective)

    wait_for_viewer(page)

    assert _console_errors(msgs) == []


def test_perspective_no_console_errors_with_nested_path(page, perspective_data):
    perspective = Perspective(perspective_data)

    msgs, _ = serve_component(page, {'/foo/perspective': perspective}, suffix='/foo/perspective')

    wait_for_viewer(page)

    assert _console_errors(msgs) == []


def test_perspective_offline_table_and_chart(page, perspective_data):
    # Block every external network request to verify local static serving works offline.
    page.route(
        "**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(("http://localhost", "http://127.0.0.1", "ws://", "blob:", "data:"))
            else route.abort()
        ),
    )
    table = Perspective(perspective_data, height=300)
    chart = Perspective(perspective_data, plugin="d3_y_bar", columns=["A"], group_by=["C"], height=300)

    msgs, _ = serve_component(page, Row(table, chart))

    wait_for_viewer(page, count=2)
    expect(page.locator("perspective-viewer td", has_text="foo3")).to_have_count(1)
    expect(page.locator("perspective-viewer-charts-y-bar")).to_have_count(1)
    assert _console_errors(msgs) == []


def test_perspective_save_cdn(page, tmp_path):
    """Even static notebook exports load wasm next to the versioned module."""
    out = tmp_path / "perspective.html"
    Perspective({"A": [1]}, columns_config={"A": {"fixed": 1}}).save(str(out), resources="cdn")
    requested = set()
    blocked = []

    def serve_asset(route):
        name = Path(urlparse(route.request.url).path).name
        if name.startswith("perspective"):
            requested.add(name)
        serve_local_dist(route)

    def serve_bokeh(route):
        name = Path(urlparse(route.request.url).path).name.replace(f"-{bokeh.__version__}", "")
        route.fulfill(path=bokehjs_path() / "js" / name)

    def block(route):
        blocked.append(route.request.url)
        route.abort()

    page.add_init_script("window.__panel_live_notebook__ = false")
    page.route("https://**", block)
    page.route(CDN_DIST_PATTERN, serve_asset)
    page.route("https://cdn.bokeh.org/**", serve_bokeh)
    page.goto(out.as_uri())
    wait_for_viewer(page)
    assert _view_data(page) == {"A": [1]}
    assert blocked == []
    assert requested == {
        "perspective.bundle.js", "perspective.bundle.css", "perspective-viewer.wasm",
        "perspective-server.wasm", "perspective-migrate.wasm",
    }


def test_perspective_save_inline_offline(page, perspective_data, tmp_path):
    out = tmp_path / "perspective_inline.html"
    perspective = Perspective(perspective_data, height=350, width=700)
    Row(perspective, Perspective({"A": [1]})).save(str(out), resources="inline")

    page.route(
        "**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(("file://", "blob:", "data:"))
            else route.abort()
        ),
    )
    msgs = []
    page.on("console", lambda msg: msgs.append(msg))
    page.goto(out.as_uri())

    wait_for_viewer(page, count=2)
    assert _view_data(page, 1) == {"A": [1]}
    expect(page.locator("perspective-viewer td", has_text="foo3")).to_have_count(1)
    assert _view_data(page)["C"] == ["foo1", "foo2", "foo3", "foo4", "foo5"]
    assert _console_errors(msgs) == []


def _serve_with_updates(page, pane, *updates):
    button = Button(label='Update')
    button.on_click(lambda event: pane.param.update(**updates[button.clicks-1]))
    serve_component(page, Column(button, pane))
    wait_for_viewer(page)
    return page.get_by_role('button', name='Update', exact=True)


def test_perspective_stylesheets(page):
    pane = Perspective({'A': [1]}, stylesheets=['.pnx-perspective-viewer { border: 7px solid red; }'])
    update = _serve_with_updates(page, pane, {'stylesheets': []})
    viewer = page.locator('.pnx-perspective-viewer')
    expect(viewer).to_have_css('border-top-width', '7px')
    update.click()
    expect(viewer).to_have_css('border-top-width', '0px')


def test_perspective_renders_version_and_data(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    saved = _save(page)
    assert saved['version'] == PERSPECTIVE_VERSION
    assert saved['plugin'] == 'Datagrid'
    assert saved['theme'] == 'Pro Light'
    assert saved['columns'] == ['index', 'A', 'B', 'C', 'D']
    expect(page.locator('perspective-viewer td', has_text='foo3')).to_have_count(1)
    assert _view_data(page)['C'] == ['foo1', 'foo2', 'foo3', 'foo4', 'foo5']


def test_perspective_click_event(page, perspective_data):
    perspective = Perspective(perspective_data)

    events = []
    perspective.on_click(lambda e: events.append(e))

    serve_component(page, perspective)

    wait_for_viewer(page)

    page.locator('perspective-viewer td', has_text='foo3').click(force=True)

    wait_until(lambda: len(events) == 1, page)

    event = events[0]

    assert event.config == {'filter': []}
    assert event.column_names == ['C']
    assert event.row == {'index': 2, 'A': 2, 'B': 0, 'C': 'foo3', 'D': 1231113600000}


def test_perspective_click_event_grouped(page, perspective_data):
    perspective = Perspective(perspective_data, group_by=['C'], columns=['A'])

    events = []
    perspective.on_click(lambda e: events.append(e))

    serve_component(page, perspective)

    wait_for_viewer(page)

    page.locator('perspective-viewer td').filter(has_text='3').last.click(force=True)

    wait_until(lambda: len(events) == 1, page)

    assert events[0].config == {'filter': [['C', '==', 'foo4']]}
    assert events[0].column_names == ['A']


def test_perspective_config_from_python(page, perspective_data):
    perspective = Perspective(perspective_data)

    config = dict(
        group_by=['B'],
        split_by=['C'],
        columns=['A', 'expr'],
        aggregates={'A': 'avg'},
        filters=[['A', '>', 0]],
        sort=[['A', 'desc']],
        expressions={'expr': '"A" * 2'},
        title='Sales',
    )

    reset = dict(group_by=None, split_by=None, filters=None, sort=None, columns=None)
    update = _serve_with_updates(page, perspective, config, reset)
    update.click()

    def config_applied():
        saved = _save(page)
        assert saved['group_by'] == ['B']
        assert saved['split_by'] == ['C']
        assert saved['columns'] == ['A', 'expr']
        assert saved['aggregates']['A'] == 'avg'
        assert saved['filter'] == [['A', '>', 0]]
        assert saved['sort'] == [['A', 'desc']]
        assert saved['expressions'] == {'expr': '"A" * 2'}
        assert saved['title'] == 'Sales'

    wait_until(config_applied, page)

    update.click()

    def config_reset():
        saved = _save(page)
        assert saved['group_by'] == []
        assert saved['split_by'] == []
        assert saved['filter'] == []
        assert saved['sort'] == []
        assert saved['columns'] == ['index', 'A', 'B', 'C', 'D']

    wait_until(config_reset, page)


def test_perspective_config_from_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    _restore(page, {
        'group_by': ['B'],
        'split_by': ['C'],
        'columns': ['A', 'expr'],
        'aggregates': {'A': 'avg'},
        'filter': [['A', '>', 0]],
        'sort': [['A', 'desc']],
        'expressions': {'expr': '"A" * 2'},
    })

    def synced():
        assert perspective.group_by == ['B']
        assert perspective.split_by == ['C']
        assert perspective.columns == ['A', 'expr']
        assert perspective.aggregates['A'] == 'avg'
        assert perspective.filters == [['A', '>', 0]]
        assert perspective.sort == [['A', 'desc']]
        assert perspective.expressions == {'expr': '"A" * 2'}

    wait_until(synced, page)


def test_perspective_model_aliases(page):
    pane = Perspective({'A': [1, 2]}, settings=False)
    toggle = Checkbox(label='Settings')
    toggle.jslink(pane, code={'value': """
        target.setv({settings: source.active, title: target.schema.A + ':' + target.source.data.A.length})
    """})
    pane.jscallback(settings="cb_obj.columns = Object.keys(cb_obj.schema)")
    serve_component(page, Column(toggle, pane))
    wait_for_viewer(page)
    page.get_by_role('checkbox').first.click()
    wait_until(lambda: _save(page)['title'] == 'integer:2', page)
    wait_until(lambda: pane.settings and pane.columns == ['A'], page)


def test_perspective_plugin_from_python(page, perspective_data):
    perspective = Perspective(perspective_data)

    update = _serve_with_updates(page, perspective, {'plugin': 'd3_y_bar'}, {'plugin': 'box'})

    update.click()

    wait_until(lambda: _save(page)['plugin'] == 'Y Bar', page)
    expect(page.locator('perspective-viewer-charts-y-bar')).to_have_count(1)

    update.click()

    wait_until(lambda: _save(page)['plugin'] == 'Box', page)


def test_perspective_plugin_from_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    _restore(page, {'plugin': 'X/Y Scatter'})

    wait_until(lambda: perspective.plugin == 'd3_xy_scatter', page)

    _restore(page, {'plugin': 'Datagrid'})

    wait_until(lambda: perspective.plugin == 'datagrid', page)


def test_perspective_stream(page, perspective_data):
    perspective = Perspective(perspective_data)

    stream = Button(label='Stream')
    def append(event):
        if stream.clicks == 1:
            perspective.stream({
                'A': [5.0], 'B': [1.0], 'C': ['foo6'], 'D': [pd.Timestamp('2009-01-08')]
            })
        else:
            perspective.stream({
                'A': [6.0], 'B': [0.0], 'C': ['foo7'], 'D': [pd.Timestamp('2009-01-09')]
            }, rollover=3)

    stream.on_click(append)
    serve_component(page, Column(stream, perspective))
    wait_for_viewer(page)
    page.get_by_role('button', name='Stream').click()
    wait_until(lambda: _num_rows(page) == 6, page)
    expect(page.locator('perspective-viewer td', has_text='foo6')).to_have_count(1)

    page.get_by_role('button', name='Stream').click()

    wait_until(lambda: _view_data(page)['C'] == ['foo5', 'foo6', 'foo7'], page)


@pytest.mark.parametrize('mixed', [False, True])
def test_perspective_shrinking_rollover(page, mixed):
    def data(rows):
        columns = {'A': list(map(float, rows))}
        if mixed:
            columns['B'] = list(map(str, rows))
        return columns

    perspective = Perspective(pd.DataFrame(data(range(5))))
    stream = Button(label='Stream')
    stream.on_click(lambda event: perspective.stream(data([4 + stream.clicks]), rollover=3))
    patch = Button(label='Patch')
    patch.on_click(lambda event: perspective.patch({'A': [(0, 10.0)]}))
    serve_component(page, Column(stream, patch, perspective))
    wait_for_viewer(page)

    def check(expected):
        # table.replace() clears the view before inserting the new rows.
        wait_until(lambda: _view_data(page) == expected, page)
        assert page.evaluate("""() => {
          const source = [...Bokeh.documents[0]._all_models.values()].find(m => m.type === 'ColumnDataSource')
          return Object.fromEntries(source.columns().map(col => [col, Array.from(source.get_array(col))]))
        }""") == expected

    for start in [3, 4]:
        page.get_by_role('button', name='Stream').click()
        rows = list(range(start, start+3))
        check({'index': rows, **data(rows)})
    page.get_by_role('button', name='Patch').click()
    check({'index': rows, **data(rows), 'A': [10, 5, 6]})


def test_perspective_patch(page, perspective_data):
    perspective = Perspective(perspective_data)

    patch = Button(label='Patch')
    patch.on_click(lambda _: perspective.patch({'A': [(0, 10.0)], 'C': [(4, 'bar')]}))
    serve_component(page, Column(patch, perspective))
    wait_for_viewer(page)
    page.get_by_role('button', name='Patch').click()

    wait_until(lambda: _view_data(page)['A'] == [10, 1, 2, 3, 4], page)
    assert _view_data(page)['C'][4] == 'bar'


def test_perspective_update_object_keeps_config(page, perspective_data):
    perspective = Perspective(perspective_data, group_by=['B'])
    replace = Button(label='Replace data')
    replace.on_click(lambda event: perspective.param.update(object=perspective_data.iloc[:3]))
    serve_component(page, Column(replace, perspective))

    wait_for_viewer(page)
    page.get_by_role('button', name='Replace data').click()

    wait_until(lambda: _num_rows(page) == 3, page, timeout=20000)
    wait_until(lambda: _save(page)['group_by'] == ['B'], page, timeout=20000)


def test_perspective_update_column_type(page):
    pane = Perspective({'A': [1, 2]})
    msgs = []
    page.on('console', lambda msg: msgs.append(msg))
    update = _serve_with_updates(page, pane, {'object': {'A': ['hello', 'world']}})
    update.click()
    expect(page.locator('perspective-viewer td')).to_have_text(['hello', 'world'])
    assert not [msg.text for msg in msgs if 'Abort' in msg.text]


def test_perspective_update_object_new_schema(page, perspective_data):
    perspective = Perspective(perspective_data)

    update = _serve_with_updates(page, perspective, {'object': pd.DataFrame({'X': [1, 2], 'Y': ['a', 'b']})})

    update.click()

    wait_until(lambda: _save(page)['columns'] == ['index', 'X', 'Y'], page)
    assert _view_data(page)['Y'] == ['a', 'b']


@pytest.mark.parametrize('editable, selectable, mode', [
    (True, True, 'EDIT'),
    (False, True, 'SELECT_ROW'),
    (False, False, 'READ_ONLY'),
])
def test_perspective_edit_mode(page, perspective_data, editable, selectable, mode):
    perspective = Perspective(perspective_data, editable=editable, selectable=selectable)

    serve_component(page, perspective)

    wait_for_viewer(page)

    assert _save(page)['plugin_config'].get('edit_mode', 'READ_ONLY') == mode


def test_perspective_editable_from_python(page, perspective_data):
    perspective = Perspective(perspective_data, editable=False, selectable=False)

    update = _serve_with_updates(page, perspective, {'editable': True}, {'editable': False, 'selectable': True})

    update.click()

    wait_until(lambda: _save(page)['plugin_config'].get('edit_mode') == 'EDIT', page)

    update.click()

    wait_until(lambda: _save(page)['plugin_config'].get('edit_mode') == 'SELECT_ROW', page)


def test_perspective_edit_mode_from_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    _restore(page, {'plugin_config': {'edit_mode': 'SELECT_REGION'}})

    wait_until(lambda: not perspective.editable and perspective.selectable, page)

    _restore(page, {'plugin_config': {'edit_mode': 'READ_ONLY'}})

    wait_until(lambda: not perspective.editable and not perspective.selectable, page)


def test_perspective_edit_cell(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    page.locator('perspective-viewer td', has_text='foo3').click()
    page.keyboard.press('ControlOrMeta+a')
    page.keyboard.type('edited')
    page.keyboard.press('Enter')

    wait_until(lambda: _view_data(page)['C'][2] == 'edited', page)
    assert perspective.object['C'].iloc[2] == 'foo3'


def _background(page):
    return page.locator('perspective-viewer').evaluate(
        "viewer => getComputedStyle(viewer).getPropertyValue('--psp--background-color')"
    )


def _is_dark(color):
    rgb = [float(c) for c in color[color.index('(')+1:color.index(')')].split(',')[:3]]
    return sum(rgb) / 3 < 128


def test_perspective_theme_light_and_dark(page, perspective_data):
    perspective = Perspective(perspective_data, theme='pro-dark')

    update = _serve_with_updates(page, perspective, {'theme': 'pro'}, {'theme': 'material-dark'})

    assert _save(page)['theme'] == 'Pro Dark'
    wait_until(lambda: _is_dark(_background(page)), page)

    update.click()

    wait_until(lambda: _save(page)['theme'] == 'Pro Light', page)
    wait_until(lambda: not _is_dark(_background(page)), page)

    update.click()

    wait_until(lambda: _save(page)['theme'] == 'Pro Dark', page)


def test_perspective_theme_from_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    _restore(page, {'theme': 'Nord'})

    wait_until(lambda: perspective.theme == 'nord', page)


def test_perspective_theme_follows_config(page, perspective_data):
    with config.set(theme='dark'):
        perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    assert _save(page)['theme'] == 'Pro Dark'


def test_perspective_settings(page, perspective_data):
    perspective = Perspective(perspective_data, settings=False)

    update = _serve_with_updates(page, perspective, {'settings': True})

    assert _save(page)['settings'] is False

    update.click()

    wait_until(lambda: _save(page)['settings'] is True, page)

    _restore(page, {'settings': False})

    wait_until(lambda: perspective.settings is False, page)


def test_perspective_multiple_viewers(page, perspective_data):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data.iloc[:2], plugin='d3_y_line', height=300)

    stream = Button(label='Stream')
    stream.on_click(lambda _: p1.stream({
        'A': [5.0], 'B': [1.0], 'C': ['foo6'], 'D': [pd.Timestamp('2009-01-08')]
    }))
    msgs, _ = serve_component(page, Column(stream, Row(p1, p2)))

    wait_for_viewer(page, count=2)

    assert _num_rows(page, 0) == 5
    assert _num_rows(page, 1) == 2
    assert _save(page, 1)['plugin'] == 'Y Line'
    assert _save(page, 0)['table'] != _save(page, 1)['table']

    page.get_by_role('button', name='Stream').click()

    wait_until(lambda: _num_rows(page, 0) == 6, page)
    assert _num_rows(page, 1) == 2
    assert _console_errors(msgs) == []


def test_perspective_plugin_select_in_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    page.locator('perspective-viewer #plugin_selector_container').click()
    page.locator('perspective-viewer .plugin-select-item[data-plugin="Treemap"]').click()

    wait_until(lambda: perspective.plugin == 'd3_treemap', page)


def test_perspective_group_by_in_ui(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    page.locator('perspective-viewer #group_by input').fill('C')
    page.keyboard.press('Enter')

    wait_until(lambda: perspective.group_by == ['C'], page)


def test_perspective_legacy_columns_config(page, perspective_data):
    perspective = Perspective(perspective_data, columns_config={
        'A': {'number_fg_mode': 'bar', 'neg_fg_color': '#880808', 'pos_fg_color': '#008000'},
        'B': {'fixed': 0},
        'C': {'string_color_mode': 'series', 'format': 'italics'},
        'D': {'dateStyle': 'long', 'timeZone': 'UTC'},
    })

    serve_component(page, perspective)

    wait_for_viewer(page)

    columns_config = _save(page)['columns_config']
    assert columns_config['A']['fg_mode'] == 'bar'
    assert columns_config['A']['fg_color'] == 'linear-gradient(to right, #880808 0%, #008000 100%)'
    assert columns_config['B'] == {'number_format': {'minimumFractionDigits': 0, 'maximumFractionDigits': 0}}
    assert columns_config['C'] == {'bg_mode': 'series', 'italic': True}
    assert columns_config['D']['date_format']['dateStyle'] == 'long'
    assert columns_config['D']['date_format']['timeZone'] == 'UTC'
    wait_until(lambda: perspective.columns_config == columns_config, page)


def test_perspective_columns_config(page, perspective_data):
    columns_config = {
        'A': {'fg_mode': 'bar', 'fg_color': 'linear-gradient(to right, #ff0000 0%, #0000ff 100%)'},
        'C': {'bold': True},
    }
    perspective = Perspective(perspective_data)

    update = _serve_with_updates(page, perspective,
        {'columns_config': columns_config},
        {'columns_config': {'C': {'string_color_mode': 'foreground', 'format': 'bold'}}},
    )

    update.click()

    wait_until(lambda: _save(page)['columns_config'] == columns_config, page)

    update.click()

    def updated():
        config = _save(page)['columns_config']
        return 'A' not in config and config.get('C', {}).get('bold') is True

    wait_until(updated, page)


def test_perspective_patch_during_schema_change(page, perspective_data):
    pane = Perspective(perspective_data)
    change = Button(label='Change')

    def update(event):
        pane.object = pd.DataFrame({'X': [1, 2]})
        pane.patch({'X': [(1, 10)]})

    change.on_click(update)
    serve_component(page, Column(change, pane))
    wait_for_viewer(page)
    page.get_by_role('button', name='Change').click()
    wait_until(lambda: _save(page)['columns'] == ['index', 'X'], page)
    wait_until(lambda: _view_data(page)['X'] == [1, 10], page)


def _hosted_tables(page):
    return page.locator("perspective-viewer").first.evaluate("""async (viewer) => {
      const client = await viewer.getClient()
      return await client.get_hosted_table_names()
    }""")


def test_perspective_unavailable_themes_still_loads_data(page):
    page.add_init_script("""document.createElement = function(name, ...args) {
      const el = Document.prototype.createElement.call(this, name, ...args)
      if (name === 'perspective-viewer') {
        delete document.createElement
        Object.defineProperty(el, 'resetThemes', {value: async () => {
          window.themeFailed = true
          throw Error('Stylesheet unavailable')
        }})
      }
      return el
    }""")
    msgs, _ = serve_component(page, Perspective({"A": [1]}))
    page.wait_for_function("window.themeFailed", timeout=10000)
    wait_for_viewer(page)
    assert _view_data(page) == {"A": [1]}
    assert _console_errors(msgs) == []


def test_perspective_theme_request_failure(page):
    page.route('**/perspective.bundle.css', lambda route: route.abort(), times=1)
    add = Button(label='Add')
    col = Column(add, Perspective({'A': [1]}))
    add.on_click(lambda _: col.append(Perspective({'B': [2]})))
    serve_component(page, col)
    wait_for_viewer(page)
    assert _view_data(page) == {'A': [1]}

    page.get_by_role('button', name='Add').click()
    wait_for_viewer(page, count=2)
    assert page.locator('.pnx-perspective-viewer > style').nth(1).text_content()


def test_perspective_remove_during_initial_save(page):
    pane = Perspective({'A': [1]})
    remove = Button(label='Remove')
    col = Column(remove, pane)
    remove.on_click(lambda _: col.remove(pane))
    page.add_init_script("""document.createElement = function(name, ...args) {
      const el = Document.prototype.createElement.call(this, name, ...args)
      if (name === 'perspective-viewer') {
        delete document.createElement
        Object.defineProperty(el, 'save', {value: () => new Promise(resolve => {
          window.resume = () => {
            el.addEventListener = type => { if (type === 'perspective-click') window.listening = true }
            resolve({plugin: 'Datagrid'})
          }
        })})
      }
      return el
    }""")
    serve_component(page, col)
    page.wait_for_function('!!window.resume')
    page.get_by_role('button', name='Remove').click()
    expect(page.locator('perspective-viewer')).to_have_count(0)
    page.evaluate('window.resume()')
    assert not page.evaluate('window.listening')


def test_perspective_teardown_during_restore_discards_queued_work(page):
    pane = Perspective({'A': [1]})
    update = Button(label='Update')
    remove = Button(label='Remove')
    col = Column(update, remove, pane)
    update.on_click(lambda _: pane.param.update(columns_config={'A': {'fixed': 1}}))
    remove.on_click(lambda _: col.remove(pane))
    serve_component(page, col)
    wait_for_viewer(page)
    model, _ = next(iter(pane._models.values()))
    page.locator('perspective-viewer').evaluate("""(viewer, id) => {
      const model = Bokeh.documents[0].get_model_by_id(id)
      window.calls = []
      Object.defineProperty(viewer, 'restore', {value: async () => {
        window.calls.push('restore')
        Object.defineProperty(viewer, 'save', {value: async () => { window.calls.push('save'); return {} }})
        model.title = 'queued'
        await new Promise(resolve => { window.resume = resolve })
      }})
    }""", model.id)
    page.get_by_role('button', name='Update').click()
    page.wait_for_function('!!window.resume')
    page.get_by_role('button', name='Remove').click()
    expect(page.locator('perspective-viewer')).to_have_count(0)
    page.evaluate('window.resume()')
    assert page.evaluate('window.calls') == ['restore']


def test_perspective_initial_update_failure(page):
    first = Perspective({'A': [1]})
    add = Button(label='Add')
    col = Column(add, first)
    add.on_click(lambda _: col.append(Perspective({'B': [2]})))
    serve_component(page, col)
    wait_for_viewer(page)
    original = _save(page)['table']
    page.locator('perspective-viewer').evaluate("""async viewer => {
      const client = Object.getPrototypeOf(await viewer.getClient())
      const create = client.table
      client.table = async function(...args) {
        client.table = create
        const table = await create.apply(this, args)
        table.update = () => { throw Error('Simulated update failure') }
        const drop = table.delete.bind(table)
        table.delete = async () => { await drop(); window.deleted = true }
        return table
      }
    }""")
    page.get_by_role('button', name='Add').click()
    page.wait_for_function('window.deleted')
    assert _hosted_tables(page) == [original]


@pytest.mark.parametrize("failure", ["update", "save", "restore", "attached"])
def test_perspective_failed_reload_keeps_previous_table(page, failure):
    pane = Perspective({"A": [1]})
    change = Button(label="Change")
    change.on_click(lambda event: pane.param.update(object={f"B{change.clicks}": [2]}))
    msgs, _ = serve_component(page, Column(change, pane))
    wait_for_viewer(page)
    original = _save(page)["table"]
    page.locator("perspective-viewer").evaluate("""async (viewer, failure) => {
      const fail = () => {
        window.failed = true
        throw Error('Simulated ' + failure)
      }
      if (failure === 'update') {
        const client = Object.getPrototypeOf(await viewer.getClient())
        const create = client.table
        client.table = async function(...args) {
          client.table = create
          const table = await create.apply(this, args)
          table.update = fail
          const drop = table.delete.bind(table)
          table.delete = async () => {
            await drop()
            throw Error('Simulated cleanup failure')
          }
          return table
        }
      } else if (failure === 'save') {
        Object.defineProperty(viewer, 'save', {configurable: true, value: () => {
          delete viewer.save
          fail()
        }})
      } else {
        const restore = viewer.restore.bind(viewer)
        Object.defineProperty(viewer, 'restore', {configurable: true, value: async config => {
          delete viewer.restore
          if (failure === 'attached') await restore(config)
          fail()
        }})
      }
    }""", failure)

    page.get_by_role("button", name="Change").click()
    page.wait_for_function("window.failed", timeout=5000)
    wait_until(lambda: _hosted_tables(page) == [original], page)
    wait_until(lambda: any(f"Simulated {failure}" in msg.text for msg in msgs), page)
    assert _view_data(page) == {"A": [1]}
    page.get_by_role("button", name="Change").click()
    wait_until(lambda: _view_data(page) == {"B2": [2]}, page)
    wait_until(lambda: len(_hosted_tables(page)) == 1, page)


@pytest.mark.parametrize("method", ["render_esm", "render"])
def test_perspective_rerender_discards_previous_viewer(page, perspective_data, method):
    clicks = []
    pane = Perspective(perspective_data, on_click=clicks.append)
    serve_component(page, pane)
    wait_for_viewer(page)
    model, _ = next(iter(pane._models.values()))
    previous = _save(page)["table"]
    page.locator("perspective-viewer").evaluate("""async (viewer, [id, method]) => {
      const view = Bokeh.index.find_one_by_id(id)
      const saved = await viewer.save()
      let resume
      const gate = new Promise(resolve => { resume = resolve })
      Object.defineProperty(viewer, 'save', {value: async () => {
        await gate
        return {...saved, title: 'stale'}
      }})
      viewer.dispatchEvent(new CustomEvent('perspective-config-update'))
      view[method]()
      viewer.dispatchEvent(new CustomEvent('perspective-click', {detail: {row: {A: -1}}}))
      resume()
    }""", [model.id, method])
    wait_for_viewer(page)
    wait_until(lambda: previous not in _hosted_tables(page), page)
    assert _view_data(page)["A"] == list(range(5))
    page.locator('perspective-viewer td', has_text='foo3').click(force=True)
    wait_until(lambda: any(event.row.get('C') == 'foo3' for event in clicks), page)
    assert len(clicks) == 1
    assert pane.title is None


def test_perspective_last_viewer_releases_worker(page, perspective_data):
    pane = Perspective(perspective_data)
    toggle = Button(label="Toggle")
    col = Column(toggle, pane)
    toggle.on_click(lambda event: col.remove(pane) if pane in col else col.append(pane))
    serve_component(page, col)
    wait_for_viewer(page)
    page.locator("perspective-viewer").evaluate("""async viewer => {
      const client = Object.getPrototypeOf(await viewer.getClient())
      const terminate = client.terminate
      client.terminate = function() {
        window.terminated = true
        return terminate.call(this)
      }
    }""")
    page.get_by_role("button", name="Toggle").click()
    page.wait_for_function("window.terminated", timeout=5000)
    page.get_by_role("button", name="Toggle").click()
    wait_for_viewer(page)
    assert _num_rows(page) == 5


def test_perspective_remount_during_worker_release(page):
    pane = Perspective({"A": [1]})
    toggle = Button(label="Toggle")
    col = Column(toggle, pane)
    toggle.on_click(lambda event: col.remove(pane) if pane in col else col.append(pane))
    serve_component(page, col)
    wait_for_viewer(page)
    page.locator("perspective-viewer").evaluate("""async viewer => {
      const client = Object.getPrototypeOf(await viewer.getClient())
      client.terminate = () => { window.terminated = true }
      const table = Object.getPrototypeOf(await viewer.getTable())
      const drop = table.delete
      table.delete = function() {
        table.delete = drop
        return new Promise(resolve => {
          drop.call(this).then(() => { window.finishDelete = resolve })
        })
      }
    }""")
    page.get_by_role("button", name="Toggle").click()
    page.wait_for_function("!!window.finishDelete", timeout=5000)
    # Queue the last table's deletion just before the new viewer acquires
    # the worker, so teardown resumes before the client promise resolves.
    page.evaluate("""() => {
      customElements.whenDefined = name => {
        const defined = CustomElementRegistry.prototype.whenDefined.call(customElements, name)
        if (name === 'perspective-viewer') {
          delete customElements.whenDefined
          window.finishDelete()
        }
        return defined
      }
    }""")
    page.get_by_role("button", name="Toggle").click()
    wait_for_viewer(page)
    assert not page.evaluate("window.terminated")
    assert _view_data(page) == {"A": [1]}
    page.get_by_role("button", name="Toggle").click()
    page.wait_for_function("window.terminated", timeout=5000)


def test_perspective_remove_frees_table(page, perspective_data):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data, height=300)
    toggle = Button(label="Toggle")
    col = Column(toggle, p1, p2)
    toggle.on_click(lambda event: col.remove(p2) if p2 in col else col.append(p2))
    msgs, _ = serve_component(page, col)

    wait_for_viewer(page, count=2)

    assert len(_hosted_tables(page)) == 2

    page.get_by_role("button", name="Toggle").click()
    expect(page.locator("perspective-viewer")).to_have_count(1)
    wait_until(lambda: len(_hosted_tables(page)) == 1, page)

    page.get_by_role("button", name="Toggle").click()

    wait_for_viewer(page, count=2)
    assert _num_rows(page, 1) == 5
    assert _console_errors(msgs) == []


@pytest.mark.parametrize("stage", ["create", "restore", "attached", "recover"])
def test_perspective_reload_during_removal_frees_table(page, perspective_data, stage):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data, height=300)
    change = Button(label="Change")
    remove = Button(label="Remove")
    col = Column(change, remove, p1, p2)
    change.on_click(lambda event: p2.param.update(object=pd.DataFrame({"X": [1, 2], "Y": ["a", "b"]})))
    remove.on_click(lambda event: col.remove(p2))
    msgs, _ = serve_component(page, col)

    wait_for_viewer(page, count=2)
    assert len(_hosted_tables(page)) == 2

    page.locator("perspective-viewer").last.evaluate("""async (viewer, stage) => {
      const pause = () => new Promise(resolve => { window.resume = resolve })
      if (stage === 'create') {
        const proto = Object.getPrototypeOf(await viewer.getClient())
        const table = proto.table
        proto.table = async function(...args) {
          await pause()
          const created = await table.apply(this, args)
          window.finished = true
          return created
        }
      } else {
        const restore = viewer.restore.bind(viewer)
        let first = true
        Object.defineProperty(viewer, 'restore', {value: async config => {
          if (stage === 'recover' && first) {
            first = false
            await restore(config)
            throw Error('Simulated reload failure')
          }
          if (stage === 'attached') await restore(config)
          await pause()
          window.finished = true
          if (stage !== 'attached') throw Error('Simulated removal during restore')
        }})
      }
    }""", stage)

    page.get_by_role("button", name="Change").click()
    page.wait_for_function("!!window.resume", timeout=5000)
    page.get_by_role("button", name="Remove").click()
    expect(page.locator("perspective-viewer")).to_have_count(1)
    page.evaluate("window.resume()")
    page.wait_for_function("window.finished")
    wait_until(lambda: len(_hosted_tables(page)) == 1, page)
    assert not [msg.text for msg in msgs if "Simulated" in msg.text]


def test_perspective_changes_while_loading_are_applied(page, perspective_data):
    perspective = Perspective(perspective_data, height=300)
    update = Button(label='Update')

    def change(event):
        perspective.param.update(theme='nord', group_by=['B'])
        perspective.stream({
            'A': [5.0], 'B': [1.0], 'C': ['foo6'], 'D': [pd.Timestamp('2009-01-08')]
        })

    update.on_click(change)
    pending = []
    page.route('**/perspective-server.wasm', lambda route: pending.append(route))
    msgs, _ = serve_component(page, Column(update, perspective))
    wait_until(lambda: bool(pending), page)
    page.get_by_role('button', name='Update').click()
    wait_until(lambda: len(perspective.object) == 6, page)
    pending[0].continue_()
    wait_for_viewer(page)
    wait_until(lambda: _save(page)['theme'] == 'Nord', page)
    wait_until(lambda: _save(page)['group_by'] == ['B'], page)
    wait_until(lambda: _num_rows(page) == 6, page)
    assert _console_errors(msgs) == []
