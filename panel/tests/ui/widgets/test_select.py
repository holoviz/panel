import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect

from panel.tests.util import serve_component, wait_until
from panel.widgets import (
    AutocompleteInput, ColorMap, MultiChoice, MultiSelect, NestedSelect,
    RadioBoxGroup, Select,
)

pytestmark = pytest.mark.ui


def test_select_with_size(page):
    select = Select(options=['A', 'B', 'C'], size=4)

    serve_component(page, select)

    page.locator('option').nth(1).click()

    wait_until(lambda: select.value == 'B')

def test_select_option(page):
    select = Select(value='B', options=['A', 'B', 'C'], size=4)

    serve_component(page, select)

    wait_until(lambda: page.locator('select').evaluate("(sel)=>sel.value") == 'B', page)

@pytest.mark.parametrize('groups', [
    {'First': ['A', 'B'], 'Second': ['C', 'D']},
    {'First': {'Alpha': 'A', 'Beta': 'B'}, 'Second': {'Gamma': 'C', 'Delta': 'D'}},
])
def test_select_disabled_group_options(page, groups):
    select = Select(groups=groups, value='A', disabled_options=['C'])
    serve_component(page, select)

    options = page.locator('option')
    expect(options.nth(2)).to_be_disabled()
    expect(options.nth(1)).to_be_enabled()

    select.disabled_options = ['B']
    expect(options.nth(1)).to_be_disabled()
    expect(options.nth(2)).to_be_enabled()

    select.groups = {'Updated': ['A', 'B', 'C', 'D']}
    expect(options.nth(1)).to_be_disabled()
    expect(options.nth(2)).to_be_enabled()

@pytest.mark.parametrize('choices', [
    ['A', 'B', 'C', 'D'],
    {'Alpha': 'A', 'Beta': 'B', 'Gamma': 'C', 'Delta': 'D'},
])
def test_select_disabled_options(page, choices):
    select = Select(options=choices, value='A', disabled_options=['C'])
    serve_component(page, select)

    options = page.locator('option')
    expect(options.nth(2)).to_be_disabled()
    expect(options.nth(1)).to_be_enabled()

    select.disabled_options = ['B']
    expect(options.nth(1)).to_be_disabled()
    expect(options.nth(2)).to_be_enabled()

def test_radio_reorder_options(page):
    radio = RadioBoxGroup(options=['a', 'b'], value='b')
    serve_component(page, radio)

    radio.options = ['b', 'a']

    expect(page.get_by_role('radio').first).to_be_checked()
    expect(page.get_by_role('radio', name='b')).to_be_checked()


@pytest.mark.parametrize(('widget', 'selected'), [
    (MultiSelect, 'option:checked'),
    (MultiChoice, '.choices__list--multiple .choices__item'),
])
def test_multi_select_relabel_options(page, widget, selected):
    select = widget(options=['a', 'b'], value=['b'])
    serve_component(page, select)

    select.options = {'Alpha': 'a', 'Beta': 'b'}

    expect(page.locator(selected)).to_contain_text('Beta')


def test_autocomplete_relabel_options(page):
    select = AutocompleteInput(options=['a', 'b'], value='b')
    serve_component(page, select)

    select.options = {'Alpha': 'a', 'Beta': 'b'}

    expect(page.locator('input')).to_have_value('Beta')


def test_multi_select_double_click(page):
    clicks = []
    select = MultiSelect(options=['A', 'B', 'C'], on_double_click=clicks.append)

    serve_component(page, select)

    page.locator('option').nth(1).dblclick()

    wait_until(lambda: bool(clicks) and clicks[0].option == 'B', page)


def test_colormap_change_options(page):
    color_map = ColorMap(options={'A': ['red'], 'B': ['blue']}, value_name='B')
    serve_component(page, color_map)

    color_map.options = {'A': ['red'], 'Blue': ['blue']}
    expect(page.get_by_text('Blue', exact=True)).to_be_visible()

    color_map.options = {'Green': ['green']}
    expect(page.get_by_text('Green', exact=True)).to_be_visible()


def test_nested_select_update_options(page):
    n = NestedSelect(options={"a": {"b": ["c", "d"]}})

    serve_component(page, n)

    expect(page.locator('option').first).to_have_text("a")

    n.options = {"c": {"d": ["e", "f"]}}
    expect(page.locator('option').first).to_have_text("c")


def test_autocomplete_max_completions(page):
    widget = AutocompleteInput(
        options=[f'Alpha{i:02d}' for i in range(20)],
        max_completions=3, min_characters=1,
    )
    serve_component(page, widget)

    field = page.locator('input')
    model_id = next(iter(widget._models.values()))[0].id
    field.press_sequentially('Al')
    matches = page.locator('.bk-menu > div')
    expect(matches).to_have_count(3)
    expect(matches.nth(2)).to_have_text('Alpha02')
    matches.nth(2).click()
    wait_until(lambda: widget.value == 'Alpha02', page)

    widget.max_completions = 5
    page.wait_for_function(
        f"Bokeh.documents[0].get_model_by_id('{model_id}').max_completions === 5"
    )
    field.fill('')
    field.press_sequentially('Al')
    expect(matches).to_have_count(5)

    widget.max_completions = None
    page.wait_for_function(
        f"Bokeh.documents[0].get_model_by_id('{model_id}').max_completions === null"
    )
    field.fill('')
    field.press_sequentially('Al')
    expect(matches).to_have_count(20)
