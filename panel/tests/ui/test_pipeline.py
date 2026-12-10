import re

import param
import pytest

from panel.pipeline import Pipeline, PipelineError
from panel.tests.util import serve_component, wait_until

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui

TRANSPARENT = 'rgba(0, 0, 0, 0)'

BUTTON_STYLE = """(el, pseudo) => {
  const style = getComputedStyle(el, pseudo || null)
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

STYLE = """(el, pseudo) => {
  const style = getComputedStyle(el, pseudo || null)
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
    return page.locator('.pn-pipeline-steps .pn-pipeline-step button').all_inner_texts()


def step(page, name):
    return page.locator('.pn-pipeline-step', has_text=name).locator('button')


def icon_style(locator):
    return locator.evaluate(STYLE, '::before')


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
    assert 'MuiButton-root' in step(page, 'Stage 1').get_attribute('class')

    prev_button = back(page)
    next_button = nxt(page)
    assert 'MuiButton-outlined' in prev_button.get_attribute('class')
    assert 'MuiButton-contained' in next_button.get_attribute('class')
    expect(prev_button).to_be_disabled()
    expect(next_button).to_be_enabled()

    next_style = next_button.evaluate(BUTTON_STYLE)
    assert next_style['background'] not in (TRANSPARENT, 'rgb(255, 255, 255)')

    active = step(page, 'Stage 1')
    primary = active.evaluate(VAR_COLOR, '--panel-primary-color')
    surface = active.evaluate(VAR_COLOR, '--panel-surface-color')
    on_primary = active.evaluate(VAR_COLOR, '--panel-on-primary-color')
    active_icon = icon_style(active)
    assert active_icon['background'] == primary
    assert active_icon['color'] == on_primary
    assert active_icon['height'] == 24
    assert active.evaluate(STYLE)['background'] == TRANSPARENT
    upcoming = icon_style(step(page, 'Stage 2'))
    assert upcoming['borderColor'] == primary
    assert upcoming['background'] == TRANSPARENT
    connector = page.locator('.pn-pipeline-connector hr').first
    assert connector.evaluate(STYLE)['borderColor'] != TRANSPARENT

    card_style = page.locator('.pn-pipeline-card').evaluate(STYLE)
    assert card_style['background'] == surface
    assert card_style['borderWidth'] == 1
    assert card_style['borderColor'] != TRANSPARENT

    step(page, 'Stage 2').click()

    wait_until(lambda: pipelines[0]._stage == 'Stage 2', page)
    expect(prev_button).to_be_enabled()
    expect(next_button).to_be_disabled()
    expect(page.locator('.pn-pipeline-step.pn-pipeline-completed')).to_have_count(1)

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
    active = step(page, 'Stage 1')
    primary = active.evaluate(VAR_COLOR, '--panel-primary-color')
    assert icon_style(active)['background'] == primary
    assert active.evaluate(STYLE)['background'] == TRANSPARENT
    expect(back(page)).to_be_disabled()

    step(page, 'Stage 2').click()

    wait_until(lambda: pipeline._stage == 'Stage 2', page)
    expect(step(page, 'Stage 1')).to_be_enabled()
    expect(page.locator('.pn-pipeline-step.pn-pipeline-completed')).to_contain_text('Stage 1')

    step(page, 'Stage 1').click()

    wait_until(lambda: pipeline._stage == 'Stage 1', page)


def test_pipeline_stepper_shows_only_chosen_route(page):
    pipeline = branching_pipeline()

    serve_component(page, pipeline)

    assert step_names(page) == ['Load', 'Clean', 'Fit']
    caption = step(page, 'Load').evaluate("el => getComputedStyle(el, '::after').content")
    assert '2 routes' in caption
    expect(page.locator('.pn-pipeline-step', has_text='Sample')).to_have_count(0)


def test_pipeline_fork_cards_switch_route_and_next_label(page):
    pipeline = branching_pipeline()

    serve_component(page, pipeline)

    expect(page.locator('.pn-pipeline-routes-heading')).to_have_text('Choose a route')
    cards = page.locator('.pn-pipeline-routes label')
    expect(cards).to_have_count(2)
    expect(cards.nth(0)).to_contain_text('Clean › Fit')
    expect(cards.nth(1)).to_contain_text('Sample › Explore')
    expect(cards.nth(0).locator('input')).to_be_checked()
    next_button = nxt(page)
    expect(next_button).to_have_text('Next: Clean')

    cards.nth(1).click()

    wait_until(lambda: pipeline.next_selector.value == 'Sample', page)
    expect(page.locator('.pn-pipeline-steps .pn-pipeline-step')).to_have_count(3)
    expect(step(page, 'Sample')).to_have_count(1)
    assert step_names(page) == ['Load', 'Sample', 'Explore']
    expect(next_button).to_have_text('Next: Sample')
    expect(cards.nth(1).locator('input')).to_be_checked()

    next_button.click()

    wait_until(lambda: pipeline._stage == 'Sample', page)
    expect(page.locator('.pn-pipeline-routes')).not_to_be_visible()
    expect(page.locator('.pn-pipeline-step.pn-pipeline-active')).to_contain_text('Sample')


def test_pipeline_all_routes_lists_every_lane(page):
    pipeline = branching_pipeline({
        'Load': ('Clean', 'Quick'), 'Clean': 'Fit', 'Fit': 'Report'
    })

    serve_component(page, pipeline)

    lanes = page.locator('.pn-pipeline-lanes')
    expect(lanes).not_to_be_visible()
    page.locator('.pn-pipeline-all button').click()

    expect(lanes).to_be_visible()
    nodes = lanes.locator('.pn-pipeline-node')
    expect(nodes).to_have_count(5)
    tops = nodes.evaluate_all("els => [...new Set(els.map(e => e.style.top))]")
    assert len(tops) == 2
    expect(lanes.locator('.pn-pipeline-node.pn-pipeline-active')).to_contain_text('Load')
    expect(lanes.locator('.pn-pipeline-node.pn-pipeline-dead')).to_contain_text('Quick')
    assert lanes.locator('.pn-pipeline-edges path').count() == 4

    lanes.locator('.pn-pipeline-node', has_text='Quick').locator('button').click()

    wait_until(lambda: pipeline._stage == 'Quick', page)
    expect(lanes).not_to_be_visible()


def test_pipeline_linear_has_no_all_routes_button(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    serve_component(page, pipeline)

    expect(page.locator('.pn-pipeline-step')).to_have_count(2)
    expect(page.locator('.pn-pipeline-all')).to_have_count(0)
    expect(page.locator('.pn-pipeline-routes')).not_to_be_visible()


def test_pipeline_not_ready_shows_reason(page):
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Blocked())
    pipeline.add_stage('Stage 2', Stage2)

    serve_component(page, pipeline)

    expect(nxt(page)).to_be_disabled()
    hint = page.locator('.pn-pipeline-hint')
    expect(hint).to_have_text('Select a target column')
    expect(page.locator('.pn-pipeline-step.pn-pipeline-disabled')).to_have_count(1)

    pipeline._state.ready = True

    expect(page.locator('.pn-pipeline-hint')).not_to_be_visible()
    expect(nxt(page)).to_be_enabled()


# Clicking a Button added after the page loaded emits this warning, which
# pn.extension ignores in applications.
@pytest.mark.filterwarnings('ignore:reference already known:bokeh.util.warnings.BokehUserWarning')
def test_pipeline_error_alert_with_details(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Broken)])

    serve_component(page, pipeline)

    nxt(page).click()

    alert = page.locator('.pn-pipeline-alert')
    expect(alert).to_be_visible()
    expect(alert).to_contain_text('Could not start "Stage 2"')
    expect(alert).to_contain_text('Input contains NaN')
    expect(page.locator('.pn-pipeline-step.pn-pipeline-error')).to_have_count(1)
    traceback = page.locator('.pn-pipeline-traceback')
    expect(traceback).not_to_be_visible()

    details = page.locator('.pn-pipeline-details button')
    alert_box = alert.bounding_box()
    details_box = details.bounding_box()
    assert alert_box['x'] < details_box['x'] < alert_box['x'] + alert_box['width']
    details.click()

    expect(traceback).to_be_visible()
    expect(traceback).to_contain_text('Input contains NaN')
    expect(details).to_have_text('Hide details')


def test_pipeline_phone_layout(page):
    pipeline = branching_pipeline({
        'Load': ('Clean', 'Sample'), 'Clean': 'Fit', 'Sample': 'Explore'
    })
    page.set_viewport_size({'width': 390, 'height': 844})

    serve_component(page, pipeline)

    mobile = page.locator('.pn-pipeline-mobile')
    expect(mobile).to_be_visible()
    expect(mobile.locator('.pn-pipeline-overline span').first).to_have_text('Step 1 of 3')
    expect(mobile.locator('h2')).to_have_text('Load')
    expect(mobile.locator('.pn-pipeline-overline span').last).to_have_text('Next: Clean')
    expect(page.locator('.pn-pipeline-steps')).not_to_be_visible()
    expect(page.locator('.pn-pipeline-title')).not_to_be_visible()
    dots = page.locator('.pn-pipeline-dots')
    expect(dots).to_be_visible()
    expect(dots.locator('span')).to_have_count(3)
    expect(back(page)).to_be_visible()
    expect(nxt(page)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    nxt(page).click()

    wait_until(lambda: pipeline._stage == 'Clean', page)
    expect(mobile.locator('.pn-pipeline-overline span').first).to_have_text('Step 2 of 3')


def test_pipeline_desktop_hides_phone_elements(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])
    page.set_viewport_size({'width': 1200, 'height': 700})

    serve_component(page, pipeline)

    expect(page.locator('.pn-pipeline-mobile')).not_to_be_visible()
    expect(page.locator('.pn-pipeline-steps')).to_be_visible()
    expect(page.locator('.pn-pipeline-title')).to_be_visible()
    expect(page.locator('.pn-pipeline-dots')).not_to_be_visible()
