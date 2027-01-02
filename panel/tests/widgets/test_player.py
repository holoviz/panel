from panel.config import config
from panel.models import Player as BkPlayer
from panel.widgets import DiscretePlayer, Player


def test_discrete_player(document, comm):
    discrete_player = DiscretePlayer(label='DiscretePlayer', value=1.5,
                                     options=[0.1, 1.5, 10, 100])

    widget = discrete_player.get_root(document, comm=comm)

    assert isinstance(widget, BkPlayer)
    assert widget.value == 1
    assert widget.value_throttled == 1
    assert widget.start == 0
    assert widget.end == 3
    assert widget.step == 1

    widget.value = 2
    discrete_player._process_events({'value': 2})
    assert discrete_player.value == 10

    discrete_player.value = 100
    assert widget.value == 3


def test_discrete_player_throttled():
    player = DiscretePlayer(options=['A', 'B', 'C'], value='A')
    with config.set(throttled=True):
        player._process_events({'value': 1})
        assert player.value == 'A'

        player._process_events({'value_throttled': 2})
        assert player.value == player.value_throttled == 'C'


def test_player_loop_policy_not_in_loop_options(document, comm):
    player = DiscretePlayer(label='Player', loop_policy='once', visible_loop_options=['loop', 'reflect'])
    assert player.loop_policy == 'loop'
    assert player.visible_loop_options == ['loop', 'reflect']


def test_player_loop_policy_with_no_loop_options(document, comm):
    player = DiscretePlayer(label='Player', loop_policy='loop', visible_loop_options=[])
    assert player.loop_policy == 'loop'
    assert player.visible_loop_options == []


def test_player_value_defaults_within_negative_range():
    player = Player(start=-10, end=-5)
    assert player.value == -10
    assert player.value_throttled == -10

    # A range containing the default value keeps it.
    assert Player(start=-5, end=5).value == 0
    assert Player(start=5, end=10).value == 5
    assert Player(start=-10, end=-5, value=-7).value == -7


def test_player_embed_state_includes_end(document, comm):
    player = Player(start=0, end=3)
    model = player.get_root(document, comm=comm)
    _, _, values, *_ = player._get_embed_state(model)
    assert values == [0, 1, 2, 3]
