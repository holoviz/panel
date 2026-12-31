import pytest

from panel.layout import FlexBox
from panel.widgets import Button


def test_flexbox_default_scroll(document):
    fb = FlexBox(Button(label='A'))
    model = fb.get_root(document)
    assert fb.scroll is False
    assert 'overflow-x' not in model.styles
    assert 'overflow-y' not in model.styles


@pytest.mark.parametrize(
    'flex_direction,scroll,expected_x,expected_y',
    [
        ('row', True, 'hidden', 'auto'),
        ('row-reverse', True, 'hidden', 'auto'),
        ('column', True, 'auto', 'hidden'),
        ('column-reverse', True, 'auto', 'hidden'),
        ('row', 'both-auto', 'auto', 'auto'),
        ('row', 'x-auto', 'auto', 'hidden'),
        ('row', 'y-auto', 'hidden', 'auto'),
        ('row', 'both', 'scroll', 'scroll'),
        ('row', 'x', 'scroll', 'hidden'),
        ('row', 'y', 'hidden', 'scroll'),
    ],
)
def test_flexbox_scroll_styles(document, flex_direction, scroll, expected_x, expected_y):
    fb = FlexBox(Button(label='A'), flex_direction=flex_direction, scroll=scroll)
    model = fb.get_root(document)
    assert model.styles['overflow-x'] == expected_x
    assert model.styles['overflow-y'] == expected_y
    assert fb.styles == {}


def test_flexbox_scroll_updates_with_flex_direction_and_disable(document):
    fb = FlexBox(Button(label='A'), flex_direction='row', scroll=True)
    model = fb.get_root(document)
    assert model.styles['overflow-x'] == 'hidden'
    assert model.styles['overflow-y'] == 'auto'

    fb.flex_direction = 'column'
    assert model.styles['overflow-x'] == 'auto'
    assert model.styles['overflow-y'] == 'hidden'

    fb.scroll = False
    assert 'overflow-x' not in model.styles
    assert 'overflow-y' not in model.styles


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
