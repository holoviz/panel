import param
import pytest

from panel.config import config
from panel.layout import Column, Modal, Row
from panel.pane import Alert, Str
from panel.param import ParamMethod
from panel.pipeline import (
    Pipeline, PipelineError, PipelineStepper, find_route, get_lanes,
    get_route_ahead,
)
from panel.widgets import Button, RadioBoxGroup, Select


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
    assert isinstance(layout[0], Column)
    assert layout[0][0] is pipeline.network.__panel__()
    assert isinstance(pipeline.network, PipelineStepper)
    assert isinstance(pipeline.error, Row)
    assert isinstance(pipeline.prev_button, Button)
    assert isinstance(pipeline.next_button, Button)
    assert [s['name'] for s in pipeline.network.steps] == ['Stage 1', 'Stage 2']

    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'


def test_pipeline_from_instances():
    pipeline = Pipeline([('Stage 1', Stage1()), ('Stage 2', Stage2())])

    layout = pipeline.layout

    assert isinstance(layout, Column)
    assert isinstance(layout[0], Column)
    assert layout[0][0] is pipeline.network.__panel__()
    assert isinstance(pipeline.network, PipelineStepper)
    assert isinstance(pipeline.error, Row)
    assert isinstance(pipeline.prev_button, Button)
    assert isinstance(pipeline.next_button, Button)
    assert [s['name'] for s in pipeline.network.steps] == ['Stage 1', 'Stage 2']

    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'


def test_pipeline_from_add_stages():

    pipeline = Pipeline()
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    layout = pipeline.layout

    assert isinstance(layout, Column)
    assert isinstance(layout[0], Column)
    assert layout[0][0] is pipeline.network.__panel__()
    assert isinstance(pipeline.network, PipelineStepper)
    assert isinstance(pipeline.error, Row)
    assert isinstance(pipeline.prev_button, Button)
    assert isinstance(pipeline.next_button, Button)
    assert [s['name'] for s in pipeline.network.steps] == ['Stage 1', 'Stage 2']

    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '5 * 5 = 25'

    pipeline.param.trigger('next')
    stage = pipeline.stage[0]
    assert isinstance(stage, Row)
    assert isinstance(stage[1], ParamMethod)
    assert stage[1].object() == '25^0.1=1.380'

    pipeline.param.trigger('previous')
    stage = pipeline.stage[0]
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
    pselect, pbutton = pipeline.prev_selector, pipeline.prev_button
    nselect, nbutton = pipeline.next_selector, pipeline.next_button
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


def _step_buttons(pipeline, kind='step'):
    container = pipeline.network._steps if kind == 'step' else pipeline.network._lanes
    return {
        b.label: b for b in container
        if f'pn-pipeline-{kind}' in b.css_classes
    }


def _click_stage(pipeline, stage, kind='step'):
    button = _step_buttons(pipeline, kind).get(stage)
    if button is None:
        pipeline.network.clicked = stage
    else:
        assert not button.disabled
        button.clicks += 1


def _steps(pipeline):
    return {s['name']: s for s in pipeline.network.steps}


def _states(pipeline):
    return [(s['name'], s['state']) for s in pipeline.network.steps]


def _branching(graph):
    names = []
    for src, tgts in graph.items():
        for name in (src, *([tgts] if isinstance(tgts, str) else tgts)):
            if name not in names:
                names.append(name)
    return Pipeline([(n, DummyStage()) for n in names], graph=graph)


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


def test_pipeline_network_is_stepper():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert isinstance(pipeline.network, PipelineStepper)
    assert pipeline.title.object == '## Stage 1'
    buttons = _step_buttons(pipeline)
    assert list(buttons) == ['Stage 1', 'Stage 2']
    assert 'pn-pipeline-active' in buttons['Stage 1'].css_classes
    assert buttons['Stage 1'].disabled
    assert 'pn-pipeline-next' in buttons['Stage 2'].css_classes
    assert buttons['Stage 2'].styles['--pn-pipeline-icon'] == '"2"'
    assert buttons['Stage 2'].styles['--pn-pipeline-caption'] == '"Up next"'


def test_pipeline_network_states_and_captions():
    pipeline = Pipeline([('A', DummyStage()), ('B', DummyStage()), ('C', DummyStage()), ('D', DummyStage())])

    pipeline.param.trigger('next')

    assert _states(pipeline) == [
        ('A', 'completed'), ('B', 'active'), ('C', 'upcoming'), ('D', 'upcoming')
    ]
    steps = _steps(pipeline)
    assert [steps[n]['caption'] for n in 'ABCD'] == ['Completed', 'In progress', 'Up next', '']
    assert [steps[n]['clickable'] for n in 'ABCD'] == [True, False, True, True]


def test_pipeline_network_unreachable_when_not_ready():
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert _steps(pipeline)['Stage 2']['state'] == 'disabled'
    assert not _steps(pipeline)['Stage 2']['clickable']

    pipeline._state.ready = True

    assert _steps(pipeline)['Stage 2']['state'] == 'upcoming'
    assert _steps(pipeline)['Stage 2']['clickable']

    _click_stage(pipeline, 'Stage 2')

    assert pipeline._stage == 'Stage 2'


def test_pipeline_network_shows_only_chosen_route_for_diverging_graph():
    pipeline = _branching({'A': ('B', 'D'), 'B': 'C', 'D': 'E'})

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'B', 'C']
    assert _steps(pipeline)['A']['routes'] == 2
    assert _steps(pipeline)['B']['routes'] == 1

    pipeline.next_selector.value = 'D'

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'D', 'E']
    assert _states(pipeline)[1] == ('D', 'upcoming')


def test_pipeline_network_route_with_uneven_branches():
    pipeline = _branching({'A': ('B', 'Q'), 'B': 'C', 'C': 'D'})

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'B', 'C', 'D']

    pipeline.next_selector.value = 'Q'

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'Q']

    pipeline.next_selector.value = 'B'
    pipeline.param.trigger('next')

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'B', 'C', 'D']
    assert _steps(pipeline)['A']['routes'] == 2
    assert _steps(pipeline)['A']['state'] == 'completed'


def test_pipeline_network_route_with_rejoining_branches():
    pipeline = _branching({'A': ('B', 'C'), 'B': 'D', 'C': 'D'})

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'B', 'D']

    pipeline.next_selector.value = 'C'

    assert [s['name'] for s in pipeline.network.steps] == ['A', 'C', 'D']

    pipeline.param.trigger('next')
    pipeline.param.trigger('next')

    assert _states(pipeline) == [('A', 'completed'), ('C', 'completed'), ('D', 'active')]


def test_get_route_ahead():
    graph = {'A': ('B', 'C'), 'B': ('D',), 'C': ('D',)}

    assert get_route_ahead(graph, 'B', ['A']) == ['B', 'D']
    assert get_route_ahead(graph, 'D', ['A']) == ['D']
    assert get_route_ahead(graph, None, []) == []
    assert get_route_ahead({'A': ('B',), 'B': ('A',)}, 'B', []) == ['B', 'A']


def test_get_lanes_linear():
    lanes = get_lanes('A', {'A': ('B',), 'B': ('C',)})

    assert lanes['n_lanes'] == 1
    assert lanes['nodes'] == {'A': (0, 0), 'B': (0, 1), 'C': (0, 2)}


def test_get_lanes_diverging():
    lanes = get_lanes('A', {'A': ('B', 'D'), 'B': ('C',), 'D': ('E',)})

    assert lanes['n_lanes'] == 2
    assert lanes['nodes'] == {'A': (0, 0), 'B': (0, 1), 'C': (0, 2), 'D': (1, 1), 'E': (1, 2)}
    assert ('B', 'E') not in lanes['edges']
    assert ('A', 'D') in lanes['edges']


def test_get_lanes_uneven():
    lanes = get_lanes('A', {'A': ('B', 'Q'), 'B': ('C',), 'C': ('D',)})

    assert lanes['n_lanes'] == 2
    assert lanes['nodes']['Q'] == (1, 1)
    assert lanes['nodes']['D'] == (0, 3)


def test_get_lanes_rejoining_merges_shared_stage():
    lanes = get_lanes('A', {'A': ('B', 'C'), 'B': ('D',), 'C': ('D',)})

    assert lanes['n_lanes'] == 2
    assert lanes['nodes'] == {'A': (0, 0), 'B': (0, 1), 'D': (0, 2), 'C': (1, 1)}
    assert ('C', 'D') in lanes['edges']


def test_get_lanes_column_is_longest_path():
    lanes = get_lanes('A', {'A': ('B', 'C'), 'B': ('C',)})

    assert lanes['nodes']['C'] == (0, 2)


def test_pipeline_network_lanes():
    pipeline = _branching({'A': ('B', 'Q'), 'B': 'C'})
    pipeline.param.trigger('next')

    lanes = pipeline.network.lanes
    nodes = {n['name']: n for n in lanes['nodes']}
    kinds = {(e['src'], e['dst']): e['kind'] for e in lanes['edges']}

    assert lanes['n_lanes'] == 2
    assert nodes['B']['state'] == 'active'
    assert nodes['Q']['state'] == 'other'
    assert nodes['Q']['end'] and nodes['Q']['dead']
    assert nodes['C']['end'] and not nodes['C']['dead']
    assert kinds == {('A', 'B'): 'taken', ('B', 'C'): 'ahead', ('A', 'Q'): 'dead'}


def test_pipeline_network_lanes_click_behaves_like_stepper():
    pipeline = _branching({'A': ('B', 'Q'), 'B': 'C'})

    nodes = {n['name']: n for n in pipeline.network.lanes['nodes']}
    assert nodes['C']['clickable']
    assert nodes['Q']['clickable']
    buttons = _step_buttons(pipeline, 'node')
    assert list(buttons) == ['A', 'B', 'C', 'Q']
    assert 'pn-pipeline-dead' in buttons['Q'].css_classes

    _click_stage(pipeline, 'Q', 'node')

    assert pipeline._stage == 'Q'
    assert pipeline._route == ['A', 'Q']


def test_pipeline_network_all_routes_opens_dialog():
    pipeline = _branching({'A': ('B', 'Q'), 'B': 'C'})
    pipeline.layout.get_root()

    routes = [b for b in pipeline.network._steps if 'pn-pipeline-all' in b.css_classes]
    assert len(routes) == 1
    assert isinstance(pipeline.network._dialog, Modal)
    assert not pipeline.network._dialog.open

    routes[0].clicks += 1

    assert pipeline.network._dialog.open

    _click_stage(pipeline, 'Q', 'node')

    assert not pipeline.network._dialog.open
    assert pipeline._stage == 'Q'


def test_pipeline_network_linear_has_no_all_routes():
    pipeline = Pipeline([('A', DummyStage()), ('B', DummyStage())])

    assert not [b for b in pipeline.network._steps if 'pn-pipeline-all' in b.css_classes]
    assert len(pipeline.network._lanes) == 0


def test_pipeline_network_lane_edges():
    pipeline = _branching({'A': ('B', 'Q'), 'B': 'C'})

    edges = pipeline.network._lanes[0].object

    assert edges.count('<path') == 3
    assert 'class="taken"' not in edges
    assert edges.count('class="ahead"') == 4
    assert edges.count('class="dead"') == 2
    assert edges.count('<line') == 2


def test_pipeline_network_phone_heading_and_dots():
    pipeline = _branching({'A': ('B', 'D'), 'B': 'C', 'D': 'E'})
    pipeline.param.trigger('next')

    heading = pipeline.network._heading.object
    assert 'Step 2 of 3' in heading
    assert '<h2>B</h2>' in heading
    assert 'Next: C' in heading
    assert pipeline.network.dots.object.count('<span') == 3
    assert 'pn-pipeline-active' in pipeline.network.dots.object
    assert pipeline.network.dots in pipeline.buttons


def test_pipeline_network_phone_heading_is_escaped():
    pipeline = Pipeline([('<b>A</b>', DummyStage()), ('B', DummyStage())])

    assert '<b>A</b>' not in pipeline.network._heading.object
    assert '&lt;b&gt;A&lt;/b&gt;' in pipeline.network._heading.object


def test_pipeline_network_refreshes_design(panel_ui):
    pmui = pytest.importorskip('panel_material_ui')

    with config.set(design=None):
        pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert not any(isinstance(b, pmui.Button) for b in pipeline.network._steps)

    with config.set(design=panel_ui.MaterialUIDesign):
        pipeline.__panel__()

    buttons = _step_buttons(pipeline)
    assert all(isinstance(b, pmui.Button) for b in buttons.values())
    assert list(buttons) == ['Stage 1', 'Stage 2']


def test_pipeline_network_click_ignores_unknown_stage():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    _click_stage(pipeline, 'Nope')

    assert pipeline._stage == 'Stage 1'


def test_pipeline_fork_routes_follow_selector():
    pipeline = _branching({'A': ('B', 'D'), 'B': 'C', 'D': 'E'})

    assert isinstance(pipeline.routes, RadioBoxGroup)
    assert pipeline.routes.visible
    assert pipeline._routes_heading.visible
    assert pipeline.routes.options == {'B › C': 'B', 'D › E': 'D'}
    assert pipeline.routes.value == 'B'
    assert pipeline.next_button.label == 'Next: B'

    pipeline.routes.value = 'D'

    assert pipeline.next_selector.value == 'D'
    assert pipeline.next_button.label == 'Next: D'
    assert [s['name'] for s in pipeline.network.steps] == ['A', 'D', 'E']

    pipeline.param.trigger('next')

    assert pipeline._stage == 'D'
    assert not pipeline.routes.visible
    assert not pipeline._routes_heading.visible
    assert pipeline.next_button.label == 'Next'


def test_pipeline_fork_routes_follow_next_parameter():
    pipeline = Pipeline()
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)
    pipeline.add_stage('Stage 1', Stage1, next_parameter='next')
    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    pipeline._state.next = 'Stage 2b'

    assert pipeline.routes.value == 'Stage 2b'
    assert pipeline.next_button.label == 'Next: Stage 2b'


def test_pipeline_linear_has_no_route_choice():
    pipeline = Pipeline([('A', DummyStage()), ('B', DummyStage())])

    assert not pipeline.routes.visible
    assert pipeline.next_button.label == 'Next'
    assert pipeline.network.lanes['n_lanes'] == 1


def test_pipeline_not_ready_reason_from_doc():
    class Documented(param.Parameterized):
        ready = param.Boolean(default=False, doc="Select a target\n        column to continue")

        def panel(self):
            return 'foo'

    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('A', Documented())
    pipeline.add_stage('B', DummyStage())

    assert pipeline.next_button.disabled
    assert 'Select a target column to continue' in pipeline._hint.object
    assert pipeline._hint.visible
    assert pipeline.network.caption == 'Select a target column to continue'

    pipeline._state.ready = True

    assert not pipeline._hint.visible
    assert pipeline.network.caption == 'Next: B'


def test_pipeline_not_ready_reason_from_label():
    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert pipeline._not_ready_reason() == 'Waiting for "Ready"'


def test_pipeline_not_ready_reason_fallback():
    pipeline = Pipeline(ready_parameter='missing')
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)

    assert not pipeline.next_button.disabled

    pipeline.next_button.disabled = True

    assert pipeline._not_ready_reason() == 'This step is not ready yet'


def test_pipeline_last_stage_has_no_reason():
    pipeline = Pipeline([('A', DummyStage()), ('B', DummyStage())])
    pipeline.param.trigger('next')

    assert pipeline.next_button.disabled
    assert pipeline._not_ready_reason() == ''
    assert not pipeline._hint.visible


def test_pipeline_not_ready_reason_is_escaped():
    class Evil(param.Parameterized):
        ready = param.Boolean(default=False, doc="<img src=x onerror=alert(1)>")

        def panel(self):
            return 'foo'

    pipeline = Pipeline(ready_parameter='ready')
    pipeline.add_stage('A', Evil())
    pipeline.add_stage('B', DummyStage())

    assert '<img' not in pipeline._hint.object


def test_pipeline_navigation_buttons():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert pipeline.prev_button.label == 'Back'
    assert pipeline.prev_button.variant == 'outline'
    assert pipeline.prev_button.color == 'primary'
    assert pipeline.prev_button.disabled
    assert pipeline.next_button.label == 'Next'
    assert pipeline.next_button.variant == 'solid'
    assert pipeline.next_button.color == 'primary'
    assert not pipeline.next_button.disabled


def test_pipeline_layout_structure():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert pipeline.layout[0] is pipeline.header
    assert pipeline.header[0] is pipeline.network.__panel__()
    assert pipeline.prev_button in pipeline.buttons
    assert pipeline.next_button in pipeline.buttons
    assert pipeline.next_selector not in pipeline.buttons


def test_pipeline_controls_follow_design(panel_ui):
    pmui = pytest.importorskip('panel_material_ui')

    with config.set(design=panel_ui.MaterialUIDesign):
        pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    assert isinstance(pipeline.next_button, pmui.Button)
    assert isinstance(pipeline.prev_button, pmui.Button)
    assert isinstance(pipeline.prev_selector, pmui.Select)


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
    assert pipeline.prev_button in pipeline.buttons
    assert pipeline.next_button in pipeline.buttons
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

    alert, _, details = _alert_parts(pipeline.error[0])
    assert alert.object.startswith('Could not start "Stage 2b"')
    assert details.object
    assert _steps(pipeline)['Stage 2b']['state'] == 'error'
    assert _steps(pipeline)['Stage 2b']['caption'] == 'Failed'
    assert _steps(pipeline)['Stage 1']['state'] == 'active'
    assert pipeline.network.caption == 'Stage 2b failed'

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


def test_pipeline_network_states_follow_navigation():
    pipeline = Pipeline(ready_parameter='ready', auto_advance=True)
    pipeline.add_stage('Stage 1', Stage1)
    pipeline.add_stage('Stage 2', Stage2)
    pipeline.add_stage('Stage 2b', Stage2b)

    pipeline.define_graph({'Stage 1': ('Stage 2', 'Stage 2b')})

    assert _states(pipeline) == [('Stage 1', 'active'), ('Stage 2', 'disabled')]

    pipeline._state.ready = True

    assert pipeline._stage == 'Stage 2'
    assert _states(pipeline) == [('Stage 1', 'completed'), ('Stage 2', 'active')]

    pipeline._previous()

    assert _states(pipeline) == [('Stage 1', 'active'), ('Stage 2', 'upcoming')]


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


def _alert_parts(component):
    (alert, toggle), details = component[0], component[1]
    assert isinstance(alert, Alert)
    assert isinstance(details, Str)
    return alert, toggle, details


def test_pipeline_error_alert_passes_message_as_text():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])
    message = "`; document.title = 'XSS'; `${document.title}"

    alert, _, details = _alert_parts(pipeline._get_error_alert('Stage 2', PipelineError(message)))

    assert alert.object == f'Could not start "Stage 2"\n{message}'
    assert alert.escape
    assert alert.alert_type == 'danger'
    assert details.object == message


def test_pipeline_error_alert_hides_unexpected_error_without_debug():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    alert, _, details = _alert_parts(pipeline._get_error_alert('Stage 2', ValueError('secret')))

    assert alert.object == 'Could not start "Stage 2"'
    assert details.object == 'Undefined error, enable debug mode.'


def test_pipeline_error_alert_shows_traceback_in_debug():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)], debug=True)

    try:
        raise ValueError('boom')
    except ValueError as e:
        _, _, details = _alert_parts(pipeline._get_error_alert('Stage 2', e))

    assert 'Traceback' in details.object
    assert 'boom' in details.object


def test_pipeline_error_alert_details_toggle():
    pipeline = Pipeline([('Stage 1', Stage1), ('Stage 2', Stage2)])

    alert, toggle, details = _alert_parts(pipeline._get_error_alert('Stage 2', PipelineError('bad')))

    assert not details.visible
    assert toggle.label == 'Details'

    toggle.clicks += 1

    assert details.visible
    assert toggle.label == 'Hide details'

    toggle.clicks += 1

    assert not details.visible
