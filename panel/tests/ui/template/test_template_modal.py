import pytest

try:
    from playwright.sync_api import expect
    pytestmark = [pytest.mark.ui]
except ImportError:
    pytestmark = [pytest.mark.skip('playwright not available')]

from panel.layout import Column, Spacer
from panel.template import (
    BootstrapTemplate, FastListTemplate, GoldenTemplate, MaterialTemplate,
    ReactTemplate, VanillaTemplate,
)
from panel.tests.util import serve_component, wait_until

TEMPLATES = [
    BootstrapTemplate, FastListTemplate, GoldenTemplate, MaterialTemplate,
    ReactTemplate, VanillaTemplate,
]


@pytest.mark.parametrize('template', TEMPLATES)
def test_template_modal_stretch_height_content_fills_modal(page, template):
    tmpl = template()
    tmpl.modal.append(Column(Spacer(sizing_mode='stretch_height', css_classes=['stretched'])))
    serve_component(page, tmpl)

    tmpl.open_modal()

    spacer = page.locator('.stretched')
    expect(spacer).to_be_attached()
    wait_until(lambda: (spacer.bounding_box() or {}).get('height', 0) > 200, page)


@pytest.mark.parametrize('template', TEMPLATES)
def test_template_modal_fixed_content_keeps_its_height(page, template):
    tmpl = template()
    tmpl.modal.append(Column(Spacer(height=50, width=50, css_classes=['fixed'])))
    serve_component(page, tmpl)

    tmpl.open_modal()

    spacer = page.locator('.fixed')
    wait_until(lambda: (spacer.bounding_box() or {}).get('height') == 50, page)


def test_template_modal_stretch_respects_user_css(page):
    tmpl = VanillaTemplate()
    tmpl.config.raw_css.append('.pn-modal-content { height: 400px; }')
    tmpl.modal.append(Spacer(sizing_mode='stretch_both', css_classes=['stretched']))
    serve_component(page, tmpl)

    tmpl.open_modal()

    content = page.locator('.pn-modal-content')
    wait_until(lambda: (content.bounding_box() or {}).get('height') == 400, page)


@pytest.mark.parametrize('template', [GoldenTemplate, ReactTemplate, VanillaTemplate])
def test_template_modal_stretch_scrolls_tall_content(page, template):
    tmpl = template()
    tmpl.modal.append(Column(Spacer(height=3000), sizing_mode='stretch_both'))
    serve_component(page, tmpl)

    tmpl.open_modal()

    content = page.locator('.pn-modal-content')
    wait_until(lambda: content.evaluate(
        "e => e.scrollHeight > e.clientHeight && getComputedStyle(e).overflowY === 'auto'"
    ), page)
