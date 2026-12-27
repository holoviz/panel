import pytest

from panel.layout import Spacer, Swipe


def test_swipe_construct(document, comm):
    before = Spacer(styles={"background": "red"}, height=400, width=800)
    after = Spacer(styles={"background": "green"}, height=400, width=800)
    swipe = Swipe(
        before,
        after,
        value=20,
        height=800,
        slider_width=15,
        slider_color="lightgray"
    )

    model = swipe.get_root(document, comm)

    assert model.data.objects == [before._models[model.id][0], after._models[model.id][0]]
    assert model.data.value == 20
    assert model.data.slider_width == 15
    assert model.data.slider_color == 'lightgray'
    assert swipe.select(Spacer) == [before, after]
    assert 'objects' not in swipe._linkable_params


def test_swipe_replace_children(document, comm):
    first, second = Spacer(), Spacer()
    swipe = Swipe(first)
    model = swipe.get_root(document, comm)
    assert swipe.after is None
    swipe.after = second
    assert swipe.clone().objects == [first, second]
    assert model.data.objects == [first._models[model.id][0], second._models[model.id][0]]
    swipe.before = 'New'
    assert model.id not in first._models
    assert model.data.objects[1] is second._models[model.id][0]
    swipe.clear()
    assert model.data.objects == []
    swipe.after = second
    assert swipe.after is second


def test_swipe_bounds(document, comm):
    swipe = Swipe(start=60)
    model = swipe.get_root(document, comm)
    assert swipe.value == model.data.value == 60
    swipe.param.update(start=10, end=45)
    assert swipe.value == model.data.value == 45
    assert swipe.param.value.bounds == (10, 45)
    with pytest.raises(ValueError):
        swipe.value = 50
    assert Swipe().param.value.bounds == (0, 100)
