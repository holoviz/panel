import param
import pytest

from panel.pipeline import Pipeline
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

    prev_button = page.locator('button', has_text='Previous')
    next_button = page.locator('button', has_text='Next')
    assert 'MuiButton-outlined' in prev_button.get_attribute('class')
    assert 'MuiButton-contained' in next_button.get_attribute('class')
    expect(prev_button).to_be_disabled()
    expect(next_button).to_be_enabled()

    next_style = next_button.evaluate(BUTTON_STYLE)
    assert next_style['background'] not in (TRANSPARENT, 'rgb(255, 255, 255)')

    page.locator('.pn-pipeline-network button', has_text='Stage 2').click()

    wait_until(lambda: pipelines[0]._stage == 'Stage 2', page)
    expect(prev_button).to_be_enabled()
    expect(next_button).to_be_disabled()

    prev_style = prev_button.evaluate(BUTTON_STYLE)
    assert prev_style['background'] == TRANSPARENT
    assert prev_style['borderStyle'] == 'solid'
    assert prev_style['borderWidth'] > 0
    assert prev_style['borderColor'] != TRANSPARENT


def test_pipeline_classic_network_is_transparent(page):
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    serve_component(page, pipeline)

    network = page.locator('.pn-pipeline-network')
    assert network.evaluate("el => getComputedStyle(el).backgroundColor") == TRANSPARENT
    expect(network.locator('button')).to_have_count(2)

    page.locator('.pn-pipeline-network button', has_text='Stage 2').click()

    wait_until(lambda: pipeline._stage == 'Stage 2', page)
    expect(page.locator('.pn-pipeline-network button', has_text='Stage 1')).to_be_enabled()
