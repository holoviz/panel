import param
import pytest

from panel.config import config
from panel.layout import Column, Row
from panel.links import Callback
from panel.pane import HTML
from panel.param import ParamMethod
from panel.pipeline import Pipeline, PipelineError, find_route
from panel.widgets import Button, Select


class Stage1(param.Parameterized):

    a = param.Number(default=5, bounds=(0, 10))

    b = param.Number(default=5, bounds=(0, 10))

    ready = param.Boolean(default=False)

    next = param.String(default=None)

    @param.output(c=param.Number)
    def output(self):
        return self.a * self.b

    @param.depends('a', 'b')
    def view(self):
        return f'{self.a} * {self.b} = {self.output()}'

    def panel(self):
        return Row(self.param, self.view)


class Stage2(param.Parameterized):

    c = param.Number(default=5, precedence=-1, bounds=(0, None))

    exp = param.Number(default=0.1, bounds=(0, 3))

    @param.depends('c', 'exp')
    def view(self):
        return f'{self.c}^{self.exp}={self.c**self.exp:.3f}'

    def panel(self):
        return Row(self.param, self.view)


class Stage2b(param.Parameterized):

    c = param.Number(default=5, precedence=-1, bounds=(0, None))

    root: float = param.Parameter(default=0.1)  # type: ignore[assignment, ty:invalid-assignment]

    @param.depends('c', 'root')
    def view(self):
        return f'{self.c}^-{self.root}={self.c**(-self.root):.3f}'

    def panel(self):
        return Row(self.param, self.view)


class DummyStage(param.Parameterized):

    def panel(self):
        return 'foo'


class DummyReadyParameterStage(param.Parameterized):

    ready = param.Boolean(default=False)

    def panel(self):
        return 'foo'


class DummyResetReadyParameterStage(param.Parameterized):

    ready = param.Boolean(default=False)

    def panel(self):
        self.ready = False
        return 'foo'


def test_find_route():
    graph = {'A': ('B', 'C'), 'C': ('D',), 'D': ('E', 'F', 'G'), 'F': ('H',), 'G': ('I',)}

    assert find_route(graph, 'A', 'I') == ['C', 'D', 'G', 'I']
    assert find_route(graph, 'B', 'I') is None
    assert find_route(graph, 'D', 'H') == ['F', 'H']


def test_pipeline_from_classes():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    layout = pipeline.layout

    assert isinstance(layout, Column)
    assert isinstance(layout[0], Row)
    (title, error), progress, (prev_button, next_button) = layout[0].objects

    assert isinstance(error, Row)
    assert isinstance(prev_button, Button)
    assert isinstance(next_button, Button)
    assert progress is pipeline.network
    assert isinstance(progress, Row)
    assert [b.label for b in progress.select(Button)] == ['Stage 1', 'Stage 2']

    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'


def test_pipeline_from_instances():
    pipeline = Pipeline([('Stage 1', Stage1()), ('Stage 2', Stage2())])

    layout = pipeline.layout

    assert isinstance(layout, Column)
    assert isinstance(layout[0], Row)
    (title, error), progress, (prev_button, next_button) = layout[0].objects

    assert isinstance(error, Row)
    assert isinstance(prev_button, Button)
    assert isinstance(next_button, Button)
    assert progress is pipeline.network
    assert isinstance(progress, Row)
    assert [b.label for b in progress.select(Button)] == ['Stage 1', 'Stage 2']

    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'


def test_pipeline_from_add_stages():

    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    layout = pipeline.layout

    assert isinstance(layout, Column)
    assert isinstance(layout[0], Row)
    (title, error), progress, (prev_button, next_button) = layout[0].objects

    assert isinstance(error, Row)
    assert isinstance(prev_button, Button)
    assert isinstance(next_button, Button)
    assert progress is pipeline.network
    assert isinstance(progress, Row)
    assert [b.label for b in progress.select(Button)] == ['Stage 1', 'Stage 2']

    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = layout[1][0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'


def test_pipeline_define_graph_missing_node():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    with pytest.raises(ValueError):
        pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})


def test_pipeline_define_graph():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.add_stage('Stage 1', Stage1)

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    assert pipeline._stage == 'Stage 1'

    assert isinstance(pipeline.buttons, Row)
    (pselect, pbutton), (nselect, nbutton) = pipeline.buttons
    assert isinstance(pselect, Select)
    assert pselect.disabled
    assert isinstance(pbutton, Button)
    assert pbutton.disabled

    assert isinstance(nselect, Select)
    assert not nselect.disabled
    assert nselect.options == ['Stage 2', 'Stage 2b']
    assert nselect.value == 'Stage 2'
    assert isinstance(nbutton, Button)
    assert not nbutton.disabled

    pipeline._next()

    assert isinstance(pipeline._state, Stage2)

    pipeline._previous()

    nselect.value = 'Stage 2b'

    pipeline._next()

    assert isinstance(pipeline._state, Stage2b)


def _click_stage(pipeline, stage):
    pipeline._progress_buttons[stage].clicks += 1


def test_pipeline_network_click_jumps_to_stage():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Final', DummyStage())

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b'), 'Stage 2b': 'Final'})

    _click_stage(pipeline, 'Stage 2')

    assert pipeline._stage == 'Stage 2'

    _click_stage(pipeline, 'Stage 1')

    assert pipeline._stage == 'Stage 1'

    _click_stage(pipeline, 'Final')

    assert pipeline._stage == 'Final'
    assert pipeline._route == ['Stage 1', 'Stage 2b', 'Final']


def test_pipeline_network_click_back_to_intermediate_stage():
    pipeline = Pipeline([('A', DummyStage()), ('B', Stage1), ('C', Stage2), ('D', DummyStage())])

    _click_stage(pipeline, 'D')

    assert pipeline._route == ['A', 'B', 'C', 'D']

    _click_stage(pipeline, 'B')

    assert pipeline._stage == 'B'
    assert pipeline._route == ['A', 'B']


def test_pipeline_network_states_and_reachability():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    pipeline.param.trigger('next')

    assert pipeline._stage == 'Stage 2'
    buttons = pipeline._progress_buttons
    assert buttons['Stage 2'].variant == 'solid'
    assert not buttons['Stage 2'].disabled
    assert buttons['Stage 1'].variant == 'outline'
    assert buttons['Stage 1'].icon == 'check'
    assert not buttons['Stage 1'].disabled
    assert buttons['Stage 2b'].disabled


def test_pipeline_network_layers_branching_graph():
    pipeline = Pipeline([
        ('A', DummyStage()), ('B', DummyStage()), ('C', DummyStage()), ('D', DummyStage())
    ], graph={'A': ('B', 'C'), 'B': 'D', 'C': 'D'})

    labels = [
        [b.label for b in item.select(Button)]
        for item in pipeline.network if not isinstance(item, HTML)
    ]

    assert labels == [['A'], ['B', 'C'], ['D']]


def test_pipeline_network_unreachable_when_not_ready():
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert pipeline._progress_buttons['Stage 2'].disabled

    pipeline._state.ready = True

    assert not pipeline._progress_buttons['Stage 2'].disabled

    _click_stage(pipeline, 'Stage 2')

    assert pipeline._stage == 'Stage 2'


def test_pipeline_navigation_button_variants():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert pipeline.prev_button.variant == 'outline'
    assert pipeline.prev_button.color == 'primary'
    assert pipeline.prev_button.disabled
    assert pipeline.next_button.variant == 'solid'
    assert pipeline.next_button.color == 'primary'
    assert not pipeline.next_button.disabled


def test_pipeline_controls_follow_design(panel_ui):
    pmui = pytest.importorskip('panel_material_ui')

    with config.set(design=panel_ui.MaterialUIDesign):
        pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert isinstance(pipeline.next_button, pmui.Button)
    assert isinstance(pipeline.prev_selector, pmui.Select)
    assert all(isinstance(b, pmui.Button) for b in pipeline._progress_buttons.values())


def test_pipeline_controls_resolved_on_render(panel_ui):
    pmui = pytest.importorskip('panel_material_ui')

    with config.set(design=None):
        pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])
        pipeline.param.trigger('next')

    assert not isinstance(pipeline.next_button, pmui.Button)

    with config.set(design=panel_ui.MaterialUIDesign):
        layout = pipeline.__panel__()

    assert layout is pipeline.layout
    assert isinstance(pipeline.next_button, pmui.Button)
    assert list(pipeline.buttons) == [pipeline.prev_button, pipeline.next_button]
    assert not pipeline.prev_button.disabled
    assert pipeline.next_button.disabled

    pipeline.prev_button.param.trigger('value')

    assert pipeline._stage == 'Stage 1'


def test_pipeline_define_next_parameter_respected():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.add_stage('Stage 1', Stage1(next='Stage 2b'), next_parameter='next')

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    assert pipeline.next_selector.value == 'Stage 2b'

    pipeline._state.next = 'Stage 2'

    assert pipeline.next_selector.value == 'Stage 2'


def test_pipeline_error_condition():
    pipeline = Pipeline()
    stage2b = Stage2b(root='error')
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', stage2b)
    pipeline.add_stage('Stage 1', Stage1)

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    pipeline.next_selector.value = 'Stage 2b'
    pipeline._next()

    assert isinstance(pipeline.error[0], Button)

    stage2b.root = 2

    pipeline._next()

    assert len(pipeline.error) == 0


def test_pipeline_previous_follows_initial_path():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.add_stage('Stage 3', DummyStage)

    pipeline.define_graph({
        'Stage 1': ('Stage 2', 'Stage 2b'),
        'Stage 2': 'Stage 3',
        'Stage 2b': 'Stage 3'
    })

    assert pipeline._route == ['Stage 1']

    pipeline.next_selector.value = 'Stage 2b'
    pipeline._next()

    assert pipeline._route == ['Stage 1', 'Stage 2b']

    pipeline._next()

    assert pipeline._route == ['Stage 1', 'Stage 2b', 'Stage 3']

    pipeline._previous()

    assert pipeline._stage == 'Stage 2b'
    assert pipeline._route == ['Stage 1', 'Stage 2b']


def test_pipeline_ready_respected():
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert pipeline.next_button.disabled

    pipeline._state.ready = True

    assert not pipeline.next_button.disabled


def test_pipeline_auto_advance_respected():
    pipeline = Pipeline(ready_parameter='ready', auto_advance=True)
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert pipeline.next_button.disabled

    pipeline._state.ready = True

    assert isinstance(pipeline._state, Stage2)


def test_pipeline_network_diagram_states():
    pipeline = Pipeline(ready_parameter='ready', auto_advance=True)
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    assert pipeline._progress_states() == {
        'Stage 1': 'active', 'Stage 2': 'next', 'Stage 2b': 'inactive'
    }

    pipeline._next()

    assert pipeline._progress_states() == {
        'Stage 1': 'visited', 'Stage 2': 'active', 'Stage 2b': 'inactive'
    }

    pipeline._previous()

    assert pipeline._progress_states() == {
        'Stage 1': 'active', 'Stage 2': 'next', 'Stage 2b': 'inactive'
    }


def test_pipeline_add_stage_validate_wrong_type():
    pipeline = Pipeline()
    with pytest.raises(ValueError):
        pipeline.add_stage('Stage 1', 1)


def test_pipeline_add_stage_validate_add_twice():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    with pytest.raises(ValueError):
        pipeline.add_stage('Stage 1', Stage1)


def test_pipeline_getitem():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    assert pipeline['Stage 1'] == Stage1


def test_pipeline_repr():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)

    pipeline.add_stage('Stage 2', Stage2)
    assert repr(pipeline) == 'Pipeline:\n    [0] Stage 1: Stage1()\n    [1] Stage 2: Stage2()'


@pytest.mark.parametrize("stage1", [DummyReadyParameterStage(), DummyResetReadyParameterStage()])
@pytest.mark.parametrize("auto_advance", [True, False])
def test_pipeline_ready_parameter_preserved_on_back_navigation(stage1, auto_advance):
    """
    Regression test for https://github.com/holoviz/panel/issues/8378 and https://github.com/holoviz/panel/issues/8631

    On back navigation, ensure the ready parameter is preserved and the next button is
    enabled when ready parameter is True.
    """
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', stage1, auto_advance=auto_advance)
    pipeline.add_stage('Stage 2', DummyStage)

    pipeline._state.ready = True
    if not auto_advance:
        pipeline._next()
    assert pipeline._stage == 'Stage 2'
    pipeline._previous()
    assert pipeline._stage == 'Stage 1'
    assert pipeline._state.ready == isinstance(stage1, DummyReadyParameterStage)
    assert not pipeline.next_button.disabled == pipeline._state.ready
    pipeline._state.ready = True
    if not auto_advance:
        assert not pipeline.next_button.disabled
        pipeline._next()
    assert pipeline._stage == 'Stage 2'


def test_previous_sets_lower_stage():
    """
    Non regression test for https://github.com/holoviz/panel/issues/5687

    When navigating back from stage N to stage N-1, and then hitting previous once
    again, make sure current state is stage N-2 and not stage N.
    """
    pipeline = Pipeline()

    pipeline.add_stage("Stage 1", DummyStage())
    pipeline.add_stage("Stage 2", DummyStage())
    pipeline.add_stage("Stage 3", DummyStage())

    pipeline._next()
    pipeline._next()

    assert pipeline._stage == "Stage 3"
    assert pipeline._route == ["Stage 1", "Stage 2", "Stage 3"]

    pipeline._previous()
    assert pipeline._stage == "Stage 2"
    assert pipeline._route == ["Stage 1", "Stage 2"]
    pipeline._previous()

    assert pipeline._stage == "Stage 1"
    assert pipeline._route == ["Stage 1"]


def test_pipeline_branch_does_not_inherit_from_other_branch():
    class Base(param.Parameterized):
        def panel(self):
            return Column()

    class Input(Base):
        value = param.Integer(default=2)

    class Multiply(Base):
        value = param.Integer()
        operator = param.String('*')

        @param.output('result')
        def output(self):
            return self.value * 3

    class Add(Base):
        value = param.Integer()
        operator = param.String('+')

        @param.output('result')
        def output(self):
            return self.value + 3

    class Result(Base):
        value = param.Integer()
        operator = param.String('')
        result = param.Integer()

    pipeline = Pipeline(inherit_params=True)
    pipeline.add_stage('Input', Input)
    pipeline.add_stage('Multiply', Multiply)
    pipeline.add_stage('Add', Add)
    pipeline.add_stage('Result', Result)
    pipeline.define_graph({
        'Input': ('Multiply', 'Add'),
        'Multiply': 'Result',
        'Add': 'Result',
    })

    for branch, operator, result in [('Multiply', '*', 6), ('Add', '+', 5), ('Multiply', '*', 6)]:
        pipeline.next_selector.value = branch
        pipeline.param.trigger('next')
        pipeline.param.trigger('next')
        assert pipeline._state.operator == operator
        assert pipeline._state.result == result
        pipeline.param.trigger('previous')
        pipeline.param.trigger('previous')


def test_pipeline_previous_selecting_other_predecessor_updates_route():
    class Base(param.Parameterized):
        def panel(self):
            return Column()

    class Input(Base):
        value = param.Integer(default=2)

    class Multiply(Base):
        value = param.Integer()
        operator = param.String('*')

        @param.output('result')
        def output(self):
            return self.value * 3

    class Add(Base):
        value = param.Integer()
        operator = param.String('+')

        @param.output('result')
        def output(self):
            return self.value + 3

    class Result(Base):
        value = param.Integer()
        operator = param.String('')
        result = param.Integer()

    pipeline = Pipeline(inherit_params=True)
    pipeline.add_stage('Input', Input)
    pipeline.add_stage('Multiply', Multiply)
    pipeline.add_stage('Add', Add)
    pipeline.add_stage('Result', Result)
    pipeline.define_graph({
        'Input': ('Multiply', 'Add'),
        'Multiply': 'Result',
        'Add': 'Result',
    })

    pipeline.next_selector.value = 'Multiply'
    pipeline.param.trigger('next')
    pipeline.param.trigger('next')
    assert pipeline._route == ['Input', 'Multiply', 'Result']

    pipeline.prev_selector.value = 'Add'
    pipeline.param.trigger('previous')
    assert pipeline._stage == 'Add'
    assert pipeline._route == ['Input', 'Add']

    pipeline.param.trigger('next')
    assert pipeline._route == ['Input', 'Add', 'Result']
    assert pipeline._state.operator == '+'
    assert pipeline._state.result == 5


def _multi_input_pipeline():
    class Base(param.Parameterized):
        def panel(self):
            return Column()

    class A(Base):
        x = param.Integer(default=1)

    class B(Base):
        x = param.Integer()
        bout = param.Integer(default=8)

        @param.output('bout')
        def output(self):
            return self.bout

    class C(Base):
        x = param.Integer()
        bout = param.Integer()

    pipeline = Pipeline(inherit_params=True)
    pipeline.add_stage('A', A)
    pipeline.add_stage('B', B)
    pipeline.add_stage('C', C)
    pipeline.define_graph({'A': ('B', 'C'), 'B': 'C'})
    return pipeline


def test_pipeline_multi_input_stage_merges_all_stages_on_route():
    pipeline = _multi_input_pipeline()

    pipeline.next_selector.value = 'B'
    pipeline.param.trigger('next')
    pipeline.param.trigger('next')

    assert pipeline._route == ['A', 'B', 'C']
    assert pipeline._state.x == 1
    assert pipeline._state.bout == 8


def test_pipeline_multi_input_stage_ignores_abandoned_branch():
    pipeline = _multi_input_pipeline()

    pipeline.next_selector.value = 'B'
    pipeline.param.trigger('next')
    pipeline.param.trigger('next')
    pipeline.param.trigger('previous')
    pipeline.param.trigger('previous')
    assert pipeline._route == ['A']

    pipeline.next_selector.value = 'C'
    pipeline.param.trigger('next')

    assert pipeline._route == ['A', 'C']
    assert pipeline._state.x == 1
    assert pipeline._state.bout == 0


def test_pipeline_error_button_passes_message_as_argument():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])
    message = "`; document.title = 'XSS'; `${document.title}"

    button = pipeline._get_error_button(PipelineError(message))

    callback = Callback.registry[button][0]
    assert callback.code == {'event:button_click': 'alert(traceback)'}
    assert callback.args == {'traceback': message}
