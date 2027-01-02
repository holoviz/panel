import pytest

pytest.importorskip("playwright")

from panel.layout import FlexBox
from panel.pane import HTML
from panel.tests.util import serve_component, wait_until

pytestmark = pytest.mark.ui


@pytest.mark.parametrize('flex_wrap', ['wrap', 'nowrap'])
@pytest.mark.parametrize('flex_direction', ['row', 'column'])
def test_flexbox_scroll(page, flex_direction, flex_wrap):
    fb = FlexBox(
        *(HTML(str(i), width=80, height=80) for i in range(12)),
        flex_direction=flex_direction, flex_wrap=flex_wrap, width=300, height=200,
        css_classes=['flexbox']
    )
    serve_component(page, fb)

    fb_el = page.locator('.flexbox')
    bbox = fb_el.bounding_box()
    assert (bbox['width'], bbox['height']) == (300, 200)

    def scrolled():
        return fb_el.evaluate(
            'el => { el.scrollTo(1000, 1000); return el.scrollLeft + el.scrollTop }'
        ) > 0

    assert not scrolled()

    fb.scroll = True
    wait_until(scrolled, page)

    fb.scroll = False
    wait_until(lambda: not scrolled(), page)
