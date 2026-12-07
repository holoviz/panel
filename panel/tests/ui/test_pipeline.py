import re

import param
import pytest

from panel.pipeline import Pipeline, PipelineError
from panel.tests.util import serve_component, wait_until

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui

TRANSPARENT = 'rgba(0, 0, 0, 0)'

BUTTON_STYLE = """el => {
  const style = getComputedStyle(el)
  return {
    background: style.backgroundColor,
    borderStyle: style.borderTopStyle,
    borderWidth: parseFloat(style.borderTopWidth),
    borderColor: style.borderTopColor,
  }
}"""

# Resolves a theme variable to the computed color it produces
VAR_COLOR = """(el, name) => {
  const probe = document.createElement('span')
  probe.style.color = `var(${name})`
  el.appendChild(probe)
  const color = getComputedStyle(probe).color
  probe.remove()
  return color
}"""

STYLE = """el => {
  const style = getComputedStyle(el)
  return {
    background: style.backgroundColor,
    color: style.color,
    borderColor: style.borderTopColor,
    borderWidth: parseFloat(style.borderTopWidth),
    height: parseFloat(style.height),
  }
}"""


class Stage1(param.Parameterized):

    a = param.Integer(default=2, bounds=(0, 10))

    @param.output(('c', param.Integer))
    def output(self):
        return self.a * 2

    def panel(self):
        return self.param


class Stage2(param.Parameterized):

    c = param.Integer(default=6)

    def panel(self):
        return self.param


class Broken(param.Parameterized):

    def panel(self):
        raise PipelineError('Input contains NaN')


class Blocked(param.Parameterized):

    ready = param.Boolean(default=False, doc="Select a target column")

    def panel(self):
        return self.param


class Plain(param.Parameterized):

    x = param.Integer(default=1)

    def panel(self):
        return self.param


def branching_pipeline(graph=None):
    graph = graph or {'Load': ('Clean', 'Sample'), 'Clean': 'Fit', 'Sample': 'Explore'}
    names = []
    for src, tgts in graph.items():
        for name in (src, *([tgts] if isinstance(tgts, str) else tgts)):
            if name not in names:
                names.append(name)
    return Pipeline([(n, Plain()) for n in names], graph=graph)


def back(page):
    return page.get_by_role('button', name=re.compile('^Back'))


def nxt(page):
    return page.get_by_role('button', name=re.compile('^Next'))


def step_names(page):
    return page.locator('.pn-pipeline-network .step .lbl').evaluate_all(
        "els => els.map(e => e.firstChild.textContent)"
    )


@pytest.mark.parametrize('dark', [False, True])
def test_pipeline_in_page_follows_theme(page, panel_ui, dark):
    pipelines = []

    def app():
        # Created before the Page selects the Material design, as in an app
        pipeline = Pipeline()
        pipeline.add_stage('Stage 1', Stage1)
        pipeline.add_stage('Stage 2', Stage2)
        pipelines.append(pipeline)
        return panel_ui.Page(main=[pipeline], dark_theme=dark)

    serve_component(page, app)

    network = page.locator('.pn-pipeline-network')
    expect(network).to_have_count(1)
    assert network.evaluate("el => getComputedStyle(el).backgroundColor") == TRANSPARENT
    expect(network.locator('canvas')).to_have_count(0)
    assert step_names(page) == ['Stage 1', 'Stage 2']

    prev_button = back(page)
    next_button = nxt(page)
    assert 'MuiButton-outlined' in prev_button.get_attribute('class')
    assert 'MuiButton-contained' in next_button.get_attribute('class')
    expect(prev_button).to_be_disabled()
    expect(next_button).to_be_enabled()

    next_style = next_button.evaluate(BUTTON_STYLE)
    assert next_style['background'] not in (TRANSPARENT, 'rgb(255, 255, 255)')

    icon = network.locator('.step.s-active .icon')
    primary = icon.evaluate(VAR_COLOR, '--panel-primary-color')
    surface = icon.evaluate(VAR_COLOR, '--panel-surface-color')
    on_primary = icon.evaluate(VAR_COLOR, '--panel-on-primary-color')
    active_icon = network.locator('.step.s-active .icon').evaluate(STYLE)
    assert active_icon['background'] == primary
    assert active_icon['color'] == on_primary
    assert active_icon['height'] == 24
    upcoming = network.locator('.step.s-upcoming .icon').evaluate(STYLE)
    assert upcoming['borderColor'] == primary
    assert upcoming['background'] == TRANSPARENT
    assert network.locator('.conn').first.evaluate(STYLE)['background'] != TRANSPARENT

    card_style = page.locator('.pn-pipeline-card').evaluate(STYLE)
    assert card_style['background'] == surface
    assert card_style['borderWidth'] == 1
    assert card_style['borderColor'] != TRANSPARENT

    network.locator('.step', has_text='Stage 2').click()

    wait_until(lambda: pipelines[0]._stage == 'Stage 2', page)
    expect(prev_button).to_be_enabled()
    expect(next_button).to_be_disabled()
    expect(network.locator('.step.s-completed')).to_have_count(1)

    prev_style = prev_button.evaluate(BUTTON_STYLE)
    assert prev_style['background'] == TRANSPARENT
    assert prev_style['borderStyle'] == 'solid'
    assert prev_style['borderWidth'] > 0
    assert prev_style['borderColor'] != TRANSPARENT

    prev_button.click()
    wait_until(lambda: pipelines[0]._stage == 'Stage 1', page)


def test_pipeline_classic_stepper(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    serve_component(page, pipeline)

    network = page.locator('.pn-pipeline-network')
    assert network.evaluate("el => getComputedStyle(el).backgroundColor") == TRANSPARENT
    assert step_names(page) == ['Stage 1', 'Stage 2']
    icon = network.locator('.step.s-active .icon')
    primary = icon.evaluate(VAR_COLOR, '--panel-primary-color')
    assert network.locator('.step.s-active .icon').evaluate(STYLE)['background'] == primary
    expect(back(page)).to_be_disabled()

    network.locator('.step', has_text='Stage 2').click()

    wait_until(lambda: pipeline._stage == 'Stage 2', page)
    expect(network.locator('.step.s-completed', has_text='Stage 1')).to_be_enabled()


def test_pipeline_stepper_shows_only_chosen_route(page):
    pipeline = branching_pipeline()

    serve_component(page, pipeline)

    assert step_names(page) == ['Load', 'Clean', 'Fit']
    expect(page.locator('.pn-pipeline-network .forkb')).to_have_text('2 routes')
    expect(page.locator('.pn-pipeline-network .step', has_text='Sample')).to_have_count(0)


def test_pipeline_fork_cards_switch_route_and_next_label(page):
    pipeline = branching_pipeline()

    serve_component(page, pipeline)

    cards = page.locator('.choice')
    expect(cards).to_have_count(2)
    expect(cards.nth(0)).to_contain_text('Clean › Fit')
    expect(cards.nth(1)).to_contain_text('Sample › Explore')
    expect(cards.nth(0)).to_have_class('choice sel')
    next_button = nxt(page)
    expect(next_button).to_have_text('Next: Clean')

    cards.nth(1).click()

    wait_until(lambda: pipeline.next_selector.value == 'Sample', page)
    assert step_names(page) == ['Load', 'Sample', 'Explore']
    expect(next_button).to_have_text('Next: Sample')
    expect(cards.nth(1)).to_have_class('choice sel')

    next_button.click()

    wait_until(lambda: pipeline._stage == 'Sample', page)
    expect(page.locator('.choice')).to_have_count(0)
    expect(page.locator('.pn-pipeline-network .step.s-active')).to_contain_text('Sample')


def test_pipeline_all_routes_lists_every_lane(page):
    pipeline = branching_pipeline({
        'Load': ('Clean', 'Quick'), 'Clean': 'Fit', 'Fit': 'Report'
    })

    serve_component(page, pipeline)

    expect(page.locator('dialog')).not_to_be_visible()
    page.locator('.pn-pipeline-network .all').click()

    dialog = page.locator('.pn-pipeline-network dialog')
    expect(dialog).to_be_visible()
    nodes = dialog.locator('.node')
    expect(nodes).to_have_count(5)
    tops = dialog.locator('.node').evaluate_all("els => [...new Set(els.map(e => e.style.top))]")
    assert len(tops) == 2
    expect(dialog.locator('.node.s-active')).to_contain_text('Load')
    expect(dialog.locator('.node.dead')).to_contain_text('Quick')
    assert dialog.locator('svg.edges path').count() == 4

    dialog.locator('.node', has_text='Quick').click()

    wait_until(lambda: pipeline._stage == 'Quick', page)
    expect(dialog).not_to_be_visible()


def test_pipeline_linear_has_no_all_routes_button(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    serve_component(page, pipeline)

    expect(page.locator('.pn-pipeline-network .all')).to_have_count(0)
    expect(page.locator('.choice')).to_have_count(0)


def test_pipeline_not_ready_shows_reason(page):
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Blocked())
    pipeline.add_stage('Stage 2', Stage2)

    serve_component(page, pipeline)

    expect(nxt(page)).to_be_disabled()
    expect(page.locator('.pn-pipeline-hint')).to_have_text('Select a target column')
    expect(page.locator('.pn-pipeline-network .step.s-disabled')).to_have_count(1)

    pipeline._state.ready = True

    expect(page.locator('.pn-pipeline-hint')).to_have_count(0)
    expect(nxt(page)).to_be_enabled()


def test_pipeline_error_alert_with_details(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Broken)])

    serve_component(page, pipeline)

    nxt(page).click()

    alert = page.locator('.alert')
    expect(alert).to_be_visible()
    expect(alert).to_contain_text('Could not start "Stage 2"')
    expect(alert).to_contain_text('Input contains NaN')
    expect(page.locator('.pn-pipeline-network .step.s-error')).to_have_count(1)
    expect(alert.locator('pre')).to_have_count(0)

    alert.locator('button', has_text='Details').click()

    expect(alert.locator('pre')).to_contain_text('Input contains NaN')


def test_pipeline_phone_layout(page):
    pipeline = branching_pipeline({
        'Load': ('Clean', 'Sample'), 'Clean': 'Fit', 'Sample': 'Explore'
    })
    page.set_viewport_size({'width': 390, 'height': 844})

    serve_component(page, pipeline)

    network = page.locator('.pn-pipeline-network')
    expect(network.locator('.mhead')).to_be_visible()
    expect(network.locator('.mhead .over')).to_have_text('Step 1 of 3')
    expect(network.locator('.mhead h2')).to_have_text('Load')
    expect(network.locator('.mhead .bar')).to_be_visible()
    expect(network.locator('.ps-steps')).not_to_be_visible()
    expect(page.locator('.dots')).to_be_visible()
    expect(page.locator('.dots span')).to_have_count(3)
    expect(back(page)).to_be_visible()
    expect(nxt(page)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    nxt(page).click()

    wait_until(lambda: pipeline._stage == 'Clean', page)
    expect(network.locator('.mhead .over')).to_have_text('Step 2 of 3')


def test_pipeline_desktop_hides_phone_elements(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])
    page.set_viewport_size({'width': 1200, 'height': 700})

    serve_component(page, pipeline)

    expect(page.locator('.pn-pipeline-network .mhead')).not_to_be_visible()
    expect(page.locator('.pn-pipeline-network .ps-steps')).to_be_visible()
    expect(page.locator('.dots')).not_to_be_visible()
