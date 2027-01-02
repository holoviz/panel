import pytest

from bokeh.models import Column as BkColumn, Div

import panel as pn

from panel.layout import Accordion
from panel.models import Card


@pytest.fixture
def accordion(document, comm):
    """Set up a accordion instance"""
    div1, div2 = Div(), Div()

    return Accordion(('Tab1', div1), ('Tab2', div2))


def assert_tab_is_similar(tab1, tab2):
    """Helper function to check tab match"""
    assert tab1.child is tab2.child
    assert tab1.name == tab2.name
    assert tab1.title == tab2.title


def test_accordion_basic_constructor(document, comm):
    accordion = Accordion('plain', 'text')

    model = accordion.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 2
    assert all(isinstance(c, Card) for c in model.children)
    card1, card2 = model.children

    assert 'plain' in card1.children[1].text
    assert 'text' in card2.children[1].text


def test_accordion_constructor(document, comm):
    div1 = Div()
    div2 = Div()
    accordion = Accordion(('Div1', div1), ('Div2', div2))
    p1, p2 = accordion.objects

    model = accordion.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 2
    assert all(isinstance(c, Card) for c in model.children)
    card1, card2 = model.children

    assert card1.children[0].children[0].text == '&lt;h3&gt;Div1&lt;/h3&gt;'
    assert card1.children[1] is div1
    assert card2.children[0].children[0].text == '&lt;h3&gt;Div2&lt;/h3&gt;'
    assert card2.children[1] is div2


def test_accordion_implicit_constructor(document, comm):
    div1, div2 = Div(), Div()
    p1 = pn.panel(div1, name='Div1')
    p2 = pn.panel(div2, name='Div2')
    accordion = Accordion(p1, p2)

    model = accordion.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 2
    assert all(isinstance(c, Card) for c in model.children)
    card1, card2 = model.children

    assert p1.name == 'Div1'
    assert card1.children[0].children[0].text == '&lt;h3&gt;Div1&lt;/h3&gt;'
    assert card1.children[1] is div1
    assert p2.name == 'Div2'
    assert card2.children[0].children[0].text == '&lt;h3&gt;Div2&lt;/h3&gt;'
    assert card2.children[1] is div2


def test_accordion_constructor_with_named_objects(document, comm):
    div1, div2 = Div(), Div()
    p1 = pn.panel(div1, name='Div1')
    p2 = pn.panel(div2, name='Div2')
    accordion = Accordion(('Tab1', p1), ('Tab2', p2))

    model = accordion.get_root(document, comm=comm)

    assert isinstance(model, BkColumn)
    assert len(model.children) == 2
    assert all(isinstance(c, Card) for c in model.children)
    card1, card2 = model.children

    assert card1.children[0].children[0].text == '&lt;h3&gt;Tab1&lt;/h3&gt;'
    assert card1.children[1] is div1
    assert card2.children[0].children[0].text == '&lt;h3&gt;Tab2&lt;/h3&gt;'
    assert card2.children[1] is div2


def test_accordion_cleanup_panels(document, comm, accordion):
    model = accordion.get_root(document, comm=comm)
    card1, card2 = accordion._panels.values()

    assert model.ref['id'] in card1._models
    assert model.ref['id'] in card2._models
    accordion._cleanup(model)
    assert model.ref['id'] not in card1._models
    assert model.ref['id'] not in card2._models


def test_accordion_index():
    p1, p2 = pn.panel('A'), pn.panel('B')
    accordion = Accordion(('Card1', p1), ('Card2', p2))

    assert accordion.index(p1) == 0
    assert accordion.index(p2) == 1
    with pytest.raises(ValueError):
        accordion.index(pn.panel('C'))


def test_accordion_setitem__panels_udated(document, comm, accordion):
    accordion.get_root(document, comm=comm)
    accordion[:] = [('Card1', '1'), ('Card2', '2'), ('Card3', '3')]

    assert len(accordion._panels) == 3


def test_accordion_active(document, comm, accordion):
    model = accordion.get_root(document, comm=comm)

    assert model.children[0].collapsed
    assert model.children[1].collapsed
    accordion.active = [1]
    assert model.children[0].collapsed
    assert not model.children[1].collapsed
    accordion.active = [0]
    assert not model.children[0].collapsed
    assert model.children[1].collapsed
    accordion.active = []
    assert model.children[0].collapsed
    assert model.children[1].collapsed
    accordion.active = [0, 1]
    assert not model.children[0].collapsed
    assert not model.children[1].collapsed


def test_accordion_set_card_collapsed(document, comm, accordion):
    accordion.get_root(document, comm=comm)

    events = []

    accordion.param.watch(lambda e: events.append(e), 'active')

    c1, c2 = accordion._panels.values()

    c1.collapsed = False
    assert accordion.active == [0]

    assert len(events) == 1

    c2.collapsed = False
    assert accordion.active == [0, 1]

    assert len(events) == 2

    c1.collapsed = True
    c2.collapsed = True
    assert accordion.active == []

    assert len(events) == 4


def test_accordion_set_card_collapsed_toggle(document, comm, accordion):
    accordion.toggle = True
    accordion.get_root(document, comm=comm)

    events = []

    accordion.param.watch(lambda e: events.append(e), 'active')

    c1, c2 = accordion._panels.values()

    c1.collapsed = False
    assert accordion.active == [0]

    assert len(events) == 1

    c2.collapsed = False
    assert accordion.active == [1]

    assert len(events) == 2


def test_accordion_active_on_init(document, comm):
    combinations = [[0], [1], [0, 1]]
    for combination in combinations:
        accordion = Accordion("1", "2", active=combination)
        accordion.get_root(document, comm=comm)
        assert accordion.active == combination


def test_accordion_clone_retains_params():
    accordion = Accordion(('A', "1"), ('B', "2"), active=[1], toggle=True, width=300)
    clone = accordion.clone()

    assert clone.active == [1]
    assert clone.toggle
    assert clone.width == 300
    assert clone._names == ['A', 'B']

    assert accordion.clone(width=400).width == 400


def test_accordion_clone_drops_out_of_range_active():
    accordion = Accordion(('A', 1), ('B', 2), ('C', 3), active=[0, 2])
    assert accordion.clone(('A', 1), ('B', 2)).active == [0]
    assert accordion.clone().active == [0, 2]
    assert accordion.clone(('A', 1), active=[0]).active == [0]


def test_accordion_replace_objects_with_repeated_child():
    child = pn.Spacer()
    others = [pn.Spacer() for _ in range(50)]
    accordion = Accordion(('', child), ('Other', child), *others, active=[1])

    accordion.objects = [child, pn.Spacer(name='New'), child, *others]

    assert accordion.labels[:3] == ('', 'New', '')
    assert accordion.active == [1]


def test_accordion_labels():
    accordion = Accordion(('A', Div()), ('B', Div()))
    assert accordion.labels == ('A', 'B')

    accordion[0] = ('C', Div())
    assert accordion.labels == ('C', 'B')


def test_accordion_relabel_bound_objects(document):
    toggle = pn.widgets.Checkbox()
    items = pn.bind(lambda checked: [('B', 'b'), ('C', 'c')] if checked else [('A', 'a')], toggle)
    accordion = Accordion(objects=items)
    model = accordion.get_root(document)
    card = model.children[0]
    accordion.labels = ['X']
    assert model.children[0] is card
    assert 'X' in card.children[0].children[0].text
    toggle.value = True
    assert accordion.labels == ('B', 'C')
    assert len(model.children) == 2
    for title, card in zip(accordion.labels, model.children, strict=True):
        assert title in card.children[0].children[0].text


def test_accordion_set_labels(document, comm):
    accordion = Accordion(('A', Div()), ('B', Div()))
    model = accordion.get_root(document, comm=comm)

    accordion.labels = ['X', 'Y']

    assert accordion.labels == ('X', 'Y')
    titles = [card.children[0].children[0].text for card in model.children]
    assert ['X' in titles[0], 'Y' in titles[1]] == [True, True]


def test_accordion_set_card_collapsed_toggle_after_replacing_object(document, comm, accordion):
    accordion.toggle = True
    accordion.get_root(document, comm=comm)

    accordion[0] = ('Tab1', Div())

    cards = {card.title: card for card in accordion._panels.values()}

    cards['Tab2'].collapsed = False
    assert accordion.active == [1]

    cards['Tab1'].collapsed = False
    assert accordion.active == [0]
