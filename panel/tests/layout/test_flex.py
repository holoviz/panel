import pytest

from panel.layout import FlexBox
from panel.layout.base import _SCROLL_MAPPING
from panel.widgets import Button


def test_flexbox_default_scroll(document):
    fb = FlexBox(Button(label='A'), css_classes=['foo'])
    model = fb.get_root(document)
    assert fb.scroll is False
    assert model.css_classes == ['foo']


@pytest.mark.parametrize('scroll', [True, *_SCROLL_MAPPING])
def test_flexbox_scroll_css_class(document, scroll):
    fb = FlexBox(Button(label='A'), scroll=scroll, css_classes=['foo'])
    model = fb.get_root(document)
    assert model.css_classes == ['foo', _SCROLL_MAPPING.get(scroll, 'scrollable')]
    assert fb.css_classes == ['foo']


def test_flexbox_scroll_update(document):
    fb = FlexBox(Button(label='A'), css_classes=['foo'])
    model = fb.get_root(document)

    fb.scroll = 'y-auto'
    assert model.css_classes == ['foo', 'scrollable-vertical']

    fb.css_classes = ['bar']
    assert model.css_classes == ['bar', 'scrollable-vertical']

    fb.param.update(scroll='x', css_classes=['baz'])
    assert model.css_classes == ['baz', 'scroll-horizontal']

    fb.scroll = False
    assert model.css_classes == ['baz']


def test_flexbox_respects_fixed_height_and_width(document):
    fb_col = FlexBox(Button(label='A'), flex_direction='column', height=200)
    m_col = fb_col.get_root(document)
    assert fb_col.sizing_mode is None
    assert m_col.height == 200

    fb_row = FlexBox(Button(label='A'), flex_direction='row', width=300, height=200)
    m_row = fb_row.get_root(document)
    assert fb_row.sizing_mode == 'fixed'
    assert m_row.width == 300
    assert m_row.height == 200
