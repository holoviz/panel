import pandas as pd
import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

from panel.config import config
from panel.layout import Column, Row
from panel.models.perspective import PERSPECTIVE_VERSION
from panel.pane import Perspective
from panel.tests.util import serve_component, wait_until
from panel.widgets import Button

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
    return page.locator('perspective-viewer').nth(nth).evaluate("""async (viewer) => {
      const view = await viewer.getView()
      return await view.to_columns()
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

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.param.update(
        group_by=['B'],
        split_by=['C'],
        columns=['A', 'expr'],
        aggregates={'A': 'avg'},
        filters=[['A', '>', 0]],
        sort=[['A', 'desc']],
        expressions={'expr': '"A" * 2'},
        title='Sales',
    )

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

    perspective.param.update(group_by=None, split_by=None, filters=None, sort=None, columns=None)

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


def test_perspective_plugin_from_python(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.plugin = 'd3_y_bar'

    wait_until(lambda: _save(page)['plugin'] == 'Y Bar', page)
    expect(page.locator('perspective-viewer-charts-y-bar')).to_have_count(1)

    perspective.plugin = 'box'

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

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.stream({
        'A': [5.0], 'B': [1.0], 'C': ['foo6'], 'D': [pd.Timestamp('2009-01-08')]
    })

    wait_until(lambda: _num_rows(page) == 6, page)
    expect(page.locator('perspective-viewer td', has_text='foo6')).to_have_count(1)

    perspective.stream({
        'A': [6.0], 'B': [0.0], 'C': ['foo7'], 'D': [pd.Timestamp('2009-01-09')]
    }, rollover=3)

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
        wait_until(lambda: _view_data(page)['A'][0] == expected['A'][0], page)
        assert _view_data(page) == expected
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

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.patch({'A': [(0, 10.0)], 'C': [(4, 'bar')]})

    wait_until(lambda: _view_data(page)['A'][0] == 10, page)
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


def test_perspective_update_object_new_schema(page, perspective_data):
    perspective = Perspective(perspective_data)

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.object = pd.DataFrame({'X': [1, 2], 'Y': ['a', 'b']})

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

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.editable = True

    wait_until(lambda: _save(page)['plugin_config']['edit_mode'] == 'EDIT', page)

    perspective.param.update(editable=False, selectable=True)

    wait_until(lambda: _save(page)['plugin_config']['edit_mode'] == 'SELECT_ROW', page)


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


def _background(page):
    return page.locator('perspective-viewer').evaluate(
        "viewer => getComputedStyle(viewer).getPropertyValue('--psp--background-color')"
    )


def _is_dark(color):
    rgb = [float(c) for c in color[color.index('(')+1:color.index(')')].split(',')[:3]]
    return sum(rgb) / 3 < 128


def test_perspective_theme_light_and_dark(page, perspective_data):
    perspective = Perspective(perspective_data, theme='pro-dark')

    serve_component(page, perspective)

    wait_for_viewer(page)

    assert _save(page)['theme'] == 'Pro Dark'
    wait_until(lambda: _is_dark(_background(page)), page)

    perspective.theme = 'pro'

    wait_until(lambda: _save(page)['theme'] == 'Pro Light', page)
    wait_until(lambda: not _is_dark(_background(page)), page)

    perspective.theme = 'material-dark'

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

    serve_component(page, perspective)

    wait_for_viewer(page)

    assert _save(page)['settings'] is False

    perspective.settings = True

    wait_until(lambda: _save(page)['settings'] is True, page)

    _restore(page, {'settings': False})

    wait_until(lambda: perspective.settings is False, page)


def test_perspective_multiple_viewers(page, perspective_data):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data.iloc[:2], plugin='d3_y_line', height=300)

    msgs, _ = serve_component(page, Row(p1, p2))

    wait_for_viewer(page, count=2)

    assert _num_rows(page, 0) == 5
    assert _num_rows(page, 1) == 2
    assert _save(page, 1)['plugin'] == 'Y Line'
    assert _save(page, 0)['table'] != _save(page, 1)['table']

    p1.stream({
        'A': [5.0], 'B': [1.0], 'C': ['foo6'], 'D': [pd.Timestamp('2009-01-08')]
    })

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

    serve_component(page, perspective)

    wait_for_viewer(page)

    perspective.columns_config = columns_config

    wait_until(lambda: _save(page)['columns_config'] == columns_config, page)

    perspective.columns_config = {'C': {'string_color_mode': 'foreground', 'format': 'bold'}}

    def updated():
        config = _save(page)['columns_config']
        return 'A' not in config and config.get('C', {}).get('bold') is True

    wait_until(updated, page)


@pytest.fixture
def perspective_view(page, perspective_data):
    pane = Perspective(perspective_data)
    serve_component(page, pane)
    wait_for_viewer(page)
    model, _ = next(iter(pane._models.values()))
    view = page.evaluate_handle('id => Bokeh.index.find_one_by_id(id)', model.id)
    wait_until(lambda: view.evaluate('v => v._loaded'), page)
    return view


def test_perspective_queued_work_after_teardown(perspective_view):
    calls = perspective_view.evaluate("""async view => {
      let release
      const gate = new Promise(resolve => { release = resolve })
      view.enqueue(() => gate)
      view.replace()
      view.queue_restore({title: 'old'})
      await Promise.resolve()
      const queued = view._restoring
      view.queue_restore({settings: true})
      view.teardown()

      const calls = []
      view.perspective_element = {restore: async config => calls.push(config)}
      view.table = {replace: async () => calls.push('replace')}
      view.queue_restore({title: 'new'})
      release()
      await queued
      await view._restoring
      return calls
    }""")
    assert calls == [{'title': 'new'}]


def test_perspective_remove_during_initial_save(perspective_view):
    loaded = perspective_view.evaluate("""async view => {
      view.teardown()
      const viewer = view.perspective_element = Object.assign(new EventTarget(), {
        resetThemes: async () => {}, load: async () => {}, restore: async () => {},
        delete: async () => {}, save: async () => {
          view.remove()
          return {plugin: 'Datagrid'}
        },
      })
      await view._initialize(viewer)
      return view._loaded
    }""")
    assert not loaded


def test_perspective_stale_config_and_click(perspective_view):
    result = perspective_view.evaluate("""async view => {
      const viewer = view.perspective_element
      let clicks = 0
      view.model.trigger_event = () => clicks++
      view.teardown()
      viewer.dispatchEvent(new CustomEvent('perspective-click', {detail: {}}))
      view.perspective_element = {save: async () => ({...view._current_config, title: 'old'})}
      view.sync_config()
      view.perspective_element = null
      await Promise.resolve()
      return [view.model.title, clicks]
    }""")
    assert result == [None, 0]


def test_perspective_teardown_during_restore(perspective_view):
    calls = perspective_view.evaluate("""async view => {
      view.teardown()
      const calls = []
      view.styles = async () => ({migrated: true, columns_config: {}, plugin_config: {}})
      view.perspective_element = {
        save: async () => ({}), delete: async () => {},
        restore: async () => {
          calls.push('restore')
          view.teardown()
          view.perspective_element = {save: async () => { calls.push('save'); return {} }}
        },
      }
      view.queue_restore({__styles__: true})
      await Promise.resolve()
      await view._restoring
      return calls
    }""")
    assert calls == ['restore']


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


def test_perspective_initial_update_failure(perspective_view):
    deletes = perspective_view.evaluate("""async view => {
      view.teardown()
      let deletes = 0
      view.worker.table = async () => ({
        update: async () => { throw Error('update') },
        delete: async () => { deletes++ },
      })
      const viewer = view.perspective_element = {delete: async () => {}}
      await view._initialize(viewer).catch(e => {
        if (e.message !== 'update') throw e
      })
      view.teardown()
      await Promise.resolve()
      return deletes
    }""")
    assert deletes == 1


@pytest.mark.parametrize('failure', ['update', 'styles', 'restore', 'attached', 'remove', 'remove_error'])
def test_perspective_reload_table_ownership(page, perspective_view, failure):
    result = perspective_view.evaluate_handle("""async (view, failure) => {
      const viewer = view.perspective_element
      const client = view.worker
      const original = view.table
      const oldName = await original.get_name()
      const deletes = []
      const track = (table, name) => ({
        get_name: () => table.get_name(),
        update: data => table.update(data),
        delete: () => { deletes.push(name); return table.delete() },
      })
      view.table = track(original, 'old')
      const old = view.table
      let retry = false
      view.worker = {table: async schema => {
        const table = track(await client.table(schema), retry ? 'retry' : 'candidate')
        if (!retry && failure === 'update') table.update = async () => { throw Error(failure) }
        return table
      }}
      const styles = view.styles.bind(view)
      view.styles = async () => {
        if (!retry && failure === 'styles') throw Error(failure)
        return styles()
      }
      view.perspective_element = {
        delete: () => viewer.delete(), save: () => viewer.save(),
        restore: async config => {
          if (retry || config.table === oldName) return viewer.restore(config)
          if (failure === 'restore') throw Error(failure)
          await viewer.restore(config)
          if (failure.startsWith('remove')) view.teardown()
          if (failure !== 'remove') throw Error(failure)
        },
      }
      await view.reload().catch(e => {
        if (e.message !== failure) throw e
      })
      if (!failure.startsWith('remove')) {
        if (view.table !== old || (await viewer.save()).table !== oldName) throw Error('lost original')
        retry = true
        await view.reload()
        if ((await viewer.save()).table !== await view.table.get_name()) throw Error('retry failed')
        view.teardown()
      }
      return {deletes, client}
    }""", failure)
    expected = ['candidate', 'old']
    if not failure.startswith('remove'):
        expected.append('retry')
    wait_until(lambda: result.evaluate('async r => (await r.client.get_hosted_table_names()).length') == 0, page)
    assert result.evaluate('r => r.deletes.sort()') == expected


def test_perspective_remove_frees_table(page, perspective_data):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data, height=300)
    col = Column(p1, p2)

    msgs, _ = serve_component(page, col)

    wait_for_viewer(page, count=2)

    def hosted_tables():
        return page.locator('perspective-viewer').first.evaluate("""async (viewer) => {
          const client = await viewer.getClient()
          return await client.get_hosted_table_names()
        }""")

    assert len(hosted_tables()) == 2

    col.remove(p2)

    expect(page.locator('perspective-viewer')).to_have_count(1)
    wait_until(lambda: len(hosted_tables()) == 1, page)

    col.append(p2)

    wait_for_viewer(page, count=2)
    assert _num_rows(page, 1) == 5
    assert _console_errors(msgs) == []


def _hosted_tables(page):
    return page.locator('perspective-viewer').first.evaluate("""async (viewer) => {
      const client = await viewer.getClient()
      return await client.get_hosted_table_names()
    }""")


def test_perspective_reload_during_removal_frees_table(page, perspective_data):
    p1 = Perspective(perspective_data, height=300)
    p2 = Perspective(perspective_data, height=300)
    col = Column(p1, p2)

    serve_component(page, col)

    wait_for_viewer(page, count=2)
    assert len(_hosted_tables(page)) == 2

    # Delay creating tables, so that the pane is removed while its viewer
    # waits for the table of the new schema.
    page.locator('perspective-viewer').first.evaluate("""async (viewer) => {
      const proto = Object.getPrototypeOf(await viewer.getClient())
      const table = proto.table
      window.__tables_requested = 0
      window.__tables_created = 0
      proto.table = async function(...args) {
        window.__tables_requested++
        await new Promise((resolve) => setTimeout(resolve, 500))
        const created = await table.apply(this, args)
        window.__tables_created++
        return created
      }
    }""")

    p2.object = pd.DataFrame({'X': [1, 2], 'Y': ['a', 'b']})
    wait_until(lambda: page.evaluate('() => window.__tables_requested') == 1, page)
    col.remove(p2)

    expect(page.locator('perspective-viewer')).to_have_count(1)
    wait_until(lambda: page.evaluate('() => window.__tables_created') == 1, page)
    wait_until(lambda: len(_hosted_tables(page)) == 1, page)
