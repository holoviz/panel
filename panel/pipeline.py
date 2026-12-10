from __future__ import annotations

import html
import sys
import traceback as tb
import typing as t

from collections import defaultdict
from functools import partial

import param

from .io.resources import CDN_DIST
from .layout import (
    Column, Divider, Modal, Row, Spacer,
)
from .pane import (
    HTML, Alert, Markdown, Str,
)
from .theme.base import resolve_component
from .util import param_reprs
from .viewable import Viewer
from .widgets import (
    Button, Progress, RadioBoxGroup, Select,
)

if t.TYPE_CHECKING:
    from .viewable import Viewable

_STYLESHEET = f'{CDN_DIST}css/pipeline.css'


class PipelineError(RuntimeError):
    """
    Custom error type which can be raised to display custom error
    message in a Pipeline.
    """


def traverse(graph, v, visited):
    """
    Traverse the graph from a node and mark visited vertices.
    """
    visited[v] = True
    # Recur for all the vertices adjacent to this vertex
    for i in graph.get(v, []):
        if visited[i] == False:
            traverse(graph, i, visited)


def find_route(graph, current, target):
    """
    Find a route to the target node from the current node.
    """
    next_nodes = graph.get(current)
    if next_nodes is None:
        return None
    elif target in next_nodes:
        return [target]
    else:
        for n in next_nodes:
            route = find_route(graph, n, target)
            if route is None:
                continue
            return [n]+route
        return None


def get_root(graph):
    """
    Search for the root node by finding nodes without inputs.
    """
    # Find root node
    roots = []
    targets = [t for ts in graph.values() for t in ts]
    for src in graph:
        if src not in targets:
            roots.append(src)

    if len(roots) > 1:
        raise ValueError("Graph has more than one node with no "
                         "incoming edges. Ensure that the graph "
                         "only has a single source node.")
    elif len(roots) == 0:
        raise ValueError("Graph has no source node. Ensure that the "
                         "graph is not cyclic and has a single "
                         "starting point.")
    return roots[0]


def is_traversable(root, graph, stages):
    """
    Check if the graph is fully traversable from the root node.
    """
    # Ensure graph is traverable from root
    int_graph = {stages.index(s): tuple(stages.index(t) for t in tgts)
                 for s, tgts in graph.items()}
    visited = [False]*len(stages)
    traverse(int_graph, stages.index(root), visited)
    return all(visited)


def get_depth(node, graph, depth=0):
    depths = []
    for sub in graph.get(node, []):
        depths.append(get_depth(sub, graph, depth+1))
    return max(depths) if depths else depth+1


def get_breadths(node, graph, depth=0, breadths=None):
    if breadths is None:
        breadths = defaultdict(list)
        breadths[depth].append(node)
    for sub in graph.get(node, []):
        if sub not in breadths[depth+1]:
            breadths[depth+1].append(sub)
        get_breadths(sub, graph, depth+1, breadths)
    return breadths


def get_lanes(root, graph) -> dict[str, t.Any]:
    """
    Arranges the nodes reachable from the root into lanes, one per
    route through the graph. A node belongs to the lane of the first
    route that reaches it, so shared stages appear once, and its
    column is its longest distance from the root so that every edge
    points to a later column.

    Returns the `nodes` as (lane, column) tuples by name, the
    `edges` and the number of lanes.
    """
    depths = {root: 0}
    for depth, nodes in sorted(get_breadths(root, graph).items()):
        for node in nodes:
            depths[node] = depth
    lanes: dict[str, int] = {}
    n_lanes = 0

    def visit(node, lane):
        nonlocal n_lanes
        lanes[node] = lane
        n_lanes = max(n_lanes, lane + 1)
        continued = False
        for child in graph.get(node, ()):
            if child in lanes:
                continue
            if continued:
                visit(child, n_lanes)
            else:
                continued = True
                visit(child, lane)

    visit(root, 0)
    return {
        'nodes': {node: (lanes[node], depths[node]) for node in lanes},
        'edges': [(src, dst) for src in lanes for dst in graph.get(src, ())],
        'n_lanes': n_lanes,
    }


def get_route_ahead(graph, start, taken) -> list[str]:
    """
    Follows the first successor of every stage from the start until a
    stage without successors is reached.
    """
    ahead = []
    node = start
    while node is not None and node not in taken and node not in ahead:
        ahead.append(node)
        successors = graph.get(node)
        node = successors[0] if successors else None
    return ahead


def _css_string(text: str) -> str:
    """
    Quotes text as a CSS string, e.g. for use in a `content` rule.
    """
    escaped = text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\A ')
    return f'"{escaped}"'


class PipelineStepper(Viewer):
    """
    A horizontal stepper of the route through a Pipeline, built from
    Buttons separated by connectors. For graphs that branch it offers
    a dialog with every route laid out in lanes, and at 600px or less
    it turns into a step counter with a progress bar and step dots.
    """

    steps = param.List(default=[], doc="""
        The steps along the route, each a dictionary with the stage
        `name`, its `state` (one of 'completed', 'active', 'error',
        'upcoming' or 'disabled'), a `caption`, the number of `routes`
        leaving the stage, whether it is the `next` stage and whether
        it is `clickable`.""")

    lanes = param.Dict(default={}, doc="""
        The whole graph arranged in lanes as `nodes`, `edges` and the
        number of lanes (`n_lanes`), shown in the All routes dialog.""")

    caption = param.String(default='', doc="""
        Text shown opposite the step counter in the phone layout.""")

    warn = param.Boolean(default=False, doc="""
        Whether the caption is shown as a warning.""")

    clicked = param.String(default=None, allow_None=True, doc="""
        The stage that was clicked last. It is set on every click, so
        watch it with onlychanged=False to see repeated clicks.""")

    # Geometry of the lanes in the All routes dialog, in pixels
    _node_height: t.ClassVar[int] = 32
    _lane_height: t.ClassVar[int] = 52
    _gutter: t.ClassVar[int] = 44
    _padding: t.ClassVar[int] = 8

    def __init__(self, **params):
        super().__init__(**params)
        styled = dict(margin=0, stylesheets=[_STYLESHEET])
        self._steps = Row(css_classes=['pn-pipeline-steps'], sizing_mode='stretch_width', **styled)
        self._heading = HTML(css_classes=['pn-pipeline-mobile-heading'], sizing_mode='stretch_width', **styled)
        self._mobile = Column(css_classes=['pn-pipeline-mobile'], sizing_mode='stretch_width', **styled)
        self.dots = HTML(css_classes=['pn-pipeline-dots'], align='center', **styled)
        self._lanes = Column(css_classes=['pn-pipeline-lanes'], **styled)
        self._edges = HTML(
            css_classes=['pn-pipeline-edges'], styles={'position': 'absolute', 'left': '0', 'top': '0'},
            **styled
        )
        self._dialog = Modal(
            HTML('<h3>All routes</h3>', css_classes=['pn-pipeline-dialog-title'], **styled),
            self._lanes, css_classes=['pn-pipeline-dialog'], **styled
        )
        self._layout = Column(
            self._mobile, self._steps, self._dialog, css_classes=['pn-pipeline-network'],
            sizing_mode='stretch_width', margin=(5, 0)
        )
        self._create_controls()
        self.param.watch(self._update, ['steps', 'lanes', 'caption', 'warn'])
        self._update()

    def __panel__(self) -> Viewable:
        self._refresh_design()
        return self._layout

    def _refresh_design(self):
        """
        Rebuilds the steps if the design changed since they were built,
        e.g. for a Pipeline created before a Material UI Page.
        """
        if resolve_component(Button) is not self._button_type:
            self._create_controls()
            self._update()

    def _create_controls(self):
        # Steps, nodes and connectors are reused across updates, so
        # that navigating only updates their properties.
        self._button_type = resolve_component(Button)
        self._buttons: dict[tuple[str, str], t.Any] = {}
        self._connectors: list[Divider] = []
        self._all_routes = self._button_type(
            label='All routes', css_classes=['pn-pipeline-all'], align='center',
            margin=(0, 0, 0, 16), stylesheets=[_STYLESHEET]
        )
        self._all_routes.on_click(self._show_routes)
        progress_type = resolve_component(Progress)
        color = {'bar_color': 'primary'} if 'bar_color' in progress_type.param else {'color': 'primary'}
        self._progress = progress_type(max=100, sizing_mode='stretch_width', margin=0, **color)
        self._mobile[:] = [self._heading, self._progress]

    def _click(self, stage: str, event=None):
        if self._dialog.open:
            self._dialog.open = False
        self.clicked = stage

    def _show_routes(self, event=None):
        self._dialog.open = True

    def _step_button(self, step: dict[str, t.Any], number: int, kind: str, **params):
        state = step['state']
        css_classes = [f'pn-pipeline-{kind}', f'pn-pipeline-{state}']
        if step.get('next'):
            css_classes.append('pn-pipeline-next')
        if step.get('dead'):
            css_classes.append('pn-pipeline-dead')
        icon = {'completed': '\u2713', 'error': '!'}.get(state, str(number))
        caption = step.get('caption', '')
        if step.get('routes', 0) > 1:
            caption = f"{caption}\n{step['routes']} routes".lstrip()
        params.update(
            label=step['name'], disabled=not step['clickable'], css_classes=css_classes,
            styles={
                **params.pop('styles', {}),
                '--pn-pipeline-icon': _css_string(icon),
                '--pn-pipeline-caption': _css_string(caption),
            }
        )
        key = (kind, step['name'])
        button = self._buttons.get(key)
        if button is None:
            button = self._buttons[key] = self._button_type(stylesheets=[_STYLESHEET], **params)
            button.on_click(partial(self._click, step['name']))
        else:
            button.param.update(**params)
        return button

    def _update(self, *events):
        steps = self.steps
        objects: list[t.Any] = []
        for i, step in enumerate(steps):
            if i:
                if len(self._connectors) < i:
                    self._connectors.append(Divider(
                        sizing_mode='stretch_width', align='center', margin=(0, 8),
                        stylesheets=[_STYLESHEET]
                    ))
                connector = self._connectors[i - 1]
                done = step['state'] in ('completed', 'active')
                connector.css_classes = ['pn-pipeline-connector'] + (['pn-pipeline-connector-done'] if done else [])
                objects.append(connector)
            objects.append(self._step_button(step, i + 1, 'step', margin=0, align='center'))
        if self.lanes.get('n_lanes', 0) > 1:
            objects.append(self._all_routes)
        self._steps[:] = objects
        self._update_mobile()
        self._update_lanes()

    def _update_mobile(self):
        steps = self.steps
        index = next((i for i, s in enumerate(steps) if s['state'] == 'active'), 0)
        name = steps[index]['name'] if steps else ''
        caption_class = 'pn-pipeline-warn' if self.warn else ''
        self._heading.object = (
            f'<div class="pn-pipeline-overline"><span>Step {index + 1} of {len(steps)}</span>'
            f'<span class="{caption_class}">{html.escape(self.caption)}</span></div>'
            f'<h2>{html.escape(name)}</h2>'
        )
        self._progress.value = round(100 * (index + 0.5) / len(steps)) if steps else 0
        self.dots.object = '<div class="pn-pipeline-dot-list">{}</div>'.format(''.join(
            f'<span class="pn-pipeline-{step["state"]}"></span>' for step in steps
        ))

    def _update_lanes(self):
        lanes = self.lanes
        if lanes.get('n_lanes', 0) < 2:
            self._lanes[:] = []
            return
        node_h, row, gutter, pad = self._node_height, self._lane_height, self._gutter, self._padding
        nodes = {node['name']: node for node in lanes['nodes']}
        widths: dict[int, int] = {}
        first_col: dict[int, int] = {}
        for node in nodes.values():
            # Approximates the width of the label, so that every node in a column is equally wide
            widths[node['col']] = max(widths.get(node['col'], 0), min(240, 58 + 7 * len(node['name'])))
            first_col[node['lane']] = min(first_col.get(node['lane'], node['col']), node['col'])
        xs, x = {}, pad
        for col in sorted(widths):
            xs[col] = x
            x += widths[col] + gutter
        width = x - gutter + pad + 16
        height = (lanes['n_lanes'] - 1) * row + node_h + 2 * pad

        def top(node):
            return pad + node['lane'] * row

        def mid(node):
            return top(node) + node_h // 2

        order = {'other': 0, 'dead': 0, 'ahead': 1, 'taken': 2}
        shapes = []
        for edge in sorted(lanes['edges'], key=lambda e: order[e['kind']]):
            src, dst = nodes[edge['src']], nodes[edge['dst']]
            sx, sy = xs[src['col']] + widths[src['col']], mid(src)
            dx, dy = xs[dst['col']], mid(dst)
            path = f'M{sx},{sy}'
            if src['lane'] == dst['lane']:
                path += f' H{dx}'
            else:
                # The vertical segment sits in the gutter after the source
                # when the edge starts a lane, else before the target.
                vx = sx + gutter // 2 if dst['col'] == first_col[dst['lane']] else dx - gutter // 2
                path += f' H{vx} V{dy} H{dx}'
            kind = edge['kind']
            shapes.append(f'<path d="{path}" class="{kind}"/>')
            shapes.append(f'<polygon points="{dx},{dy} {dx - 7},{dy - 4} {dx - 7},{dy + 4}" class="{kind}"/>')
        for node in nodes.values():
            if node['end']:
                ex = xs[node['col']] + widths[node['col']] + 8
                shapes.append(f'<line x1="{ex}" x2="{ex}" y1="{mid(node) - 8}" y2="{mid(node) + 8}"/>')
        self._edges.param.update(
            object=f'<svg width="{width}" height="{height}">{"".join(shapes)}</svg>',
            width=width, height=height
        )
        buttons = [
            self._step_button(
                node, node['col'] + 1, 'node', width=widths[node['col']], height=node_h, margin=0,
                styles={'position': 'absolute', 'left': f"{xs[node['col']]}px", 'top': f'{top(node)}px'}
            )
            for node in nodes.values()
        ]
        self._lanes.param.update(objects=[self._edges, *buttons], width=width, height=height)


class Pipeline(Viewer):
    """
    A Pipeline represents a directed graph of stages, which each
    return a panel object to render. A pipeline therefore represents
    a UI workflow of multiple linear or branching stages.

    The Pipeline layout consists of a number of sub-components:

    * header:

      * network: A stepper showing the route through the pipeline,
        i.e. the stages visited so far and the stages ahead along the
        selected branch. It allows jumping to any reachable stage and
        opens a view of all routes if the graph branches.

    * card, which contains:

      * error: An alert displayed if a stage failed to initialize.
      * title: The name of the current stage.
      * stage: The contents of the current pipeline stage.
      * routes: A RadioBoxGroup to choose the route at a stage that
        branches, kept in sync with next_selector.
      * buttons: The navigation buttons and the reason why the
        next stage is not available.
      * prev_button: The button to go to the previous stage.
      * next_button: The button to go to the next stage.

    The selectors prev_selector and next_selector hold the previous
    and next stage and can be set programmatically.

    By default any outputs of one stage annotated with the
    param.output decorator are fed into the next stage. Additionally,
    if the inherit_params parameter is set any parameters which are
    declared on both the previous and next stage are also inherited.

    The stages are declared using the add_stage method and must each
    be given a unique name. By default any stages will simply be
    connected linearly, but an explicit graph can be declared using
    the define_graph method.
    """

    auto_advance = param.Boolean(default=False, doc="""
        Whether to automatically advance if the ready parameter is True.""")

    debug = param.Boolean(default=False, doc="""
        Whether to raise errors, useful for debugging while building
        an application.""")

    inherit_params = param.Boolean(default=True, doc="""
        Whether parameters should be inherited between pipeline
        stages.""")

    next_parameter = param.String(default=None, allow_refs=False, doc="""
        Parameter name to watch to switch between different branching
        stages""")

    ready_parameter = param.String(default=None, allow_refs=False, doc="""
        Parameter name to watch to check whether a stage is ready.""")

    show_header = param.Boolean(default=True, doc="""
        Whether to show the header with the title, network diagram,
        and buttons.""")

    next = param.Event()

    previous = param.Event()

    _ignored_refs: t.ClassVar[tuple[str, ...]] = ('next_parameter', 'ready_parameter')

    def __init__(self, stages=[], graph={}, **params):
        super().__init__(**params)

        # Initialize internal state
        self._stage = None
        self._stages = {}
        self._states = {}
        self._state = None
        self._linear = True
        self._error = None
        self._graph = {}
        self._route = []

        # Declare UI components
        styled = dict(margin=0, stylesheets=[_STYLESHEET])
        self.network = PipelineStepper()
        self.network.param.watch(self._on_stage_click, 'clicked', onlychanged=False)
        self.title = Markdown('## Header', css_classes=['pn-pipeline-title'], **styled)
        self.error = Row(sizing_mode='stretch_width', margin=0)
        self._routes_heading = HTML(
            'Choose a route', css_classes=['pn-pipeline-routes-heading'], visible=False, **styled
        )
        self._hint = HTML(
            css_classes=['pn-pipeline-hint'], align='center', margin=(0, 12, 0, 0),
            stylesheets=[_STYLESHEET]
        )
        self._spacer = Spacer(css_classes=['pn-pipeline-spacer'], sizing_mode='stretch_width', **styled)
        self._dots = self.network.dots
        self.buttons = Row(
            sizing_mode='stretch_width', align='center', css_classes=['pn-pipeline-footer'], **styled
        )
        self._body = Column(sizing_mode='stretch_width', margin=(16, 24))
        self.header = Column(self.network, sizing_mode='stretch_width', margin=0)
        self.stage = Row(sizing_mode='stretch_width', margin=0)
        self._create_controls()
        self.card = Column(
            self._body, self.buttons, sizing_mode='stretch_width',
            css_classes=['pn-pipeline-card'], **styled
        )
        self.layout = Column(
            self.header, self.card, sizing_mode='stretch_width', margin=(10, 20)
        )

        # Initialize stages and the graph
        for stage in stages:
            kwargs = {}
            if len(stage) == 2:
                name, stage = stage
            elif len(stage) == 3:
                name, stage, kwargs = stage
            self.add_stage(name, stage, **kwargs)
        self.define_graph(graph)

    def __panel__(self) -> Viewable:
        # The controls are resolved against the design active at
        # construction, which may predate the selection of a design
        # system, e.g. a Pipeline created before a Material UI Page.
        if type(self.next_button) is not resolve_component(Button):
            self._create_controls()
            if self._stages:
                self._update_button()
                self._update_progress()
        self.network._refresh_design()
        return self.layout

    def _create_controls(self):
        button_type = resolve_component(Button)
        select_type = resolve_component(Select)
        self.prev_button = button_type.from_param(
            self.param.previous, label='Back', color='primary', variant='outline',
            disabled=True, margin=0
        )
        self.next_button = button_type.from_param(
            self.param.next, label='Next', color='primary', variant='solid', margin=0
        )
        self.prev_selector = select_type(width=125)
        self.next_selector = select_type(width=125)
        self.next_selector.param.watch(self._update_progress, 'value')
        self.routes = resolve_component(RadioBoxGroup)(
            inline=True, visible=False, css_classes=['pn-pipeline-routes'],
            sizing_mode='stretch_width', margin=0, stylesheets=[_STYLESHEET]
        )
        self.routes.param.watch(self._on_route_choice, 'value')
        self._body[:] = [self.error, self.title, self.stage, self._routes_heading, self.routes]
        self._layout_buttons()

    def _layout_buttons(self):
        self.buttons[:] = [self.prev_button, self._spacer, self._dots, self._hint, self.next_button]

    def _on_route_choice(self, event):
        if event.new is not None and self.next_selector.value != event.new:
            self.next_selector.value = event.new

    def _validate(self, stage):
        if any(stage is s for n, (s, kw) in self._stages.items()):
            raise ValueError(f'Stage {stage} is already in pipeline')
        elif not ((isinstance(stage, type) and issubclass(stage, param.Parameterized))
                  or isinstance(stage, param.Parameterized)):
            raise ValueError('Pipeline stages must be Parameterized classes or instances.')

    def __repr__(self):
        repr_str = 'Pipeline:'
        for i, (name, (stage, _)) in enumerate(self._stages.items()):
            if isinstance(stage, param.Parameterized):
                cls_name = type(stage).__name__
            else:
                cls_name = stage.__name__
            params = ', '.join(param_reprs(stage))
            repr_str += f'\n    [{i}] {name}: {cls_name}({params})'
        return repr_str

    def __str__(self):
        return self.__repr__()

    def __getitem__(self, index):
        return self._stages[index][0]

    def _unblock(self, event):
        self.next_button.disabled = not event.new
        self._update_progress()
        if not event.new:
            return

        stage_kwargs = self._stages[self._stage][-1]
        if stage_kwargs.get('auto_advance', self.auto_advance):
            self._next()

    def _select_next(self, event):
        if self._state is not event.obj:
            return
        self.next_selector.value = event.new
        self._update_progress()

    def _init_stage(self):
        stage, stage_kwargs = self._stages[self._stage]

        # Only stages on the current route feed this stage, so that states
        # left over from other branches cannot override the branch taken.
        previous = [
            src for src in self._route
            if self._stage in self._graph.get(src, ())
        ]
        prev_states = [self._states[prev] for prev in previous if prev in self._states]

        outputs = []
        kwargs, results = {}, {}
        for state in prev_states:
            for name, (_, method, index) in state.param.outputs().items():
                if name not in stage.param:
                    continue
                if method not in results:
                    results[method] = method()
                result = results[method]
                if index is not None:
                    result = result[index]
                kwargs[name] = result
                outputs.append(name)
            if stage_kwargs.get('inherit_params', self.inherit_params):
                ignored = [stage_kwargs.get(p) or getattr(self, p, None)
                           for p in ('ready_parameter', 'next_parameter')]
                params = [k for k, v in state.param.objects('existing').items()
                          if k not in ignored]
                kwargs.update({k: v for k, v in state.param.values().items()
                               if k in stage.param and k != 'name' and k in params})

        if isinstance(stage, param.Parameterized):
            stage.param.update(**kwargs)
            self._state = stage
        else:
            self._state = stage(**kwargs)

        # Hide widgets for parameters that are supplied by the previous stage
        for output in outputs:
            self._state.param[output].precedence = -1

        ready_param = stage_kwargs.get('ready_parameter', self.ready_parameter)
        if ready_param and ready_param in stage.param:
            self._state.param.watch(self._unblock, ready_param, onlychanged=False)

        next_param = stage_kwargs.get('next_parameter', self.next_parameter)
        if next_param and next_param in stage.param:
            self._state.param.watch(self._select_next, next_param, onlychanged=False)

        self._states[self._stage] = self._state
        return self._state.panel()

    def _reachable(self, stage: str) -> bool:
        if stage in self._route or stage in self.prev_selector.options:
            return True
        return (
            not self.next_button.disabled and
            find_route(self._graph, self._stage, stage) is not None
        )

    def _on_stage_click(self, event):
        if event.new in self._stages:
            self._jump_to(event.new)

    def _jump_to(self, stage: str):
        if stage == self._stage:
            return
        elif stage in self.next_selector.options:
            self.next_selector.value = stage
            self.param.trigger('next')
        elif stage in self.prev_selector.options:
            self.prev_selector.value = stage
            self.param.trigger('previous')
        elif stage in self._route:
            while self._stage != stage and len(self._route) > 1:
                current = self._stage
                self.param.trigger('previous')
                if self._stage == current:
                    break
        else:
            # Try currently selected route
            route = find_route(self._graph, self._next_stage, stage)
            if route is None:
                # Try alternate route
                route = find_route(self._graph, self._stage, stage)
                if route is None:
                    raise ValueError('Could not find route to target node.')
            else:
                route = [self._next_stage] + route
            for r in route:
                if r not in self.next_selector.options or self.next_button.disabled:
                    break
                current = self._stage
                self.next_selector.value = r
                self.param.trigger('next')
                if self._stage == current:
                    break

    @property
    def _next_stage(self):
        return self.next_selector.value

    @property
    def _prev_stage(self):
        return self.prev_selector.value

    def _update_button(self):
        stage, kwargs = self._stages[self._stage]
        next_options = list(self._graph.get(self._stage, []))
        next_param = kwargs.get('next_parameter', self.next_parameter)
        next_option = getattr(self._state, next_param) if next_param and next_param in stage.param else None
        if next_option is None:
            next_option = next_options[0] if next_options else None
        self.next_selector.options = next_options
        self.next_selector.value = next_option
        self.next_selector.disabled = not bool(next_options)
        previous_options = []
        previous_option = None
        for src, tgts in self._graph.items():
            if self._stage in tgts:
                previous_options.append(src)
                if src in self._route:
                    previous_option = src
        self.prev_selector.options = previous_options
        self.prev_selector.value = previous_option
        self.prev_selector.disabled = not bool(previous_options)

        # Disable previous button
        if self._prev_stage is None:
            self.prev_button.disabled = True
        else:
            self.prev_button.disabled = False

        # Disable next button
        if self._next_stage is None:
            self.next_button.disabled = True
        else:
            ready = kwargs.get('ready_parameter', self.ready_parameter)
            disabled = (not getattr(self._state, ready)) if ready in self._state.param else False
            self.next_button.disabled = disabled

    def _get_error_alert(self, stage, e):
        msg = str(e) if isinstance(e, PipelineError) else ""
        if self.debug:
            type, value, trb = sys.exc_info()
            tb_list = tb.format_tb(trb, None) + tb.format_exception_only(type, value)
            traceback = (("%s\n\nTraceback (innermost last):\n" + "%-20s %s") %
                         (msg, ''.join(tb_list[-5:-1]), tb_list[-1]))
        else:
            traceback = msg or "Undefined error, enable debug mode."
        text = f'Could not start "{stage}"' + (f'\n{msg}' if msg else '')
        alert = Alert(
            text, alert_type='danger', escape=True, css_classes=['pn-pipeline-alert'],
            sizing_mode='stretch_width', margin=0, stylesheets=[_STYLESHEET]
        )
        details = Str(
            traceback, visible=False, css_classes=['pn-pipeline-traceback'],
            sizing_mode='stretch_width', margin=(8, 0, 0, 0), stylesheets=[_STYLESHEET]
        )
        toggle = resolve_component(Button)(
            label='Details', color='danger', variant='outline', align='center',
            css_classes=['pn-pipeline-details'], margin=0, stylesheets=[_STYLESHEET]
        )

        def toggle_details(event):
            details.visible = not details.visible
            toggle.label = 'Hide details' if details.visible else 'Details'

        toggle.on_click(toggle_details)
        return Column(
            Row(
                alert, toggle, css_classes=['pn-pipeline-error'], sizing_mode='stretch_width',
                margin=0, stylesheets=[_STYLESHEET]
            ),
            details,
            sizing_mode='stretch_width', margin=(0, 0, 16, 0)
        )

    @param.depends('next', watch=True)
    def _next(self):
        prev_state, prev_stage = self._state, self._stage
        self._stage = self._next_stage
        self.stage.loading = True
        try:
            if self._stage is not None:
                self.stage[0] = self._init_stage()
        except Exception as e:
            self._error = self._stage
            self._stage = prev_stage
            self._state = prev_state
            self.stage[0] = prev_state.panel()
            self.error[:] = [self._get_error_alert(self._error, e)]
            if self.debug:
                raise e
            return e
        else:
            self.error[:] = []
            self._error = None
            self._update_button()
            self._route.append(self._stage)
            stage_kwargs = self._stages[self._stage][-1]
            ready_param = stage_kwargs.get('ready_parameter', self.ready_parameter)
            if (ready_param and getattr(self._state, ready_param, False) and
                stage_kwargs.get('auto_advance', self.auto_advance)):
                self._next()
        finally:
            self._update_progress()
            self.stage.loading = False

    @param.depends('previous', watch=True)
    def _previous(self):
        prev_state, prev_stage = self._state, self._stage
        self._stage = self._prev_stage
        try:
            if self._stage in self._states:
                self._state = self._states[self._stage]
                self.stage[0] = self._state.panel()
            else:
                self.stage[0] = self._init_stage()
        except Exception as e:
            self._error = self._stage
            self.error[:] = [self._get_error_alert(self._error, e)]
            self._stage = prev_stage
            self._state = prev_state
            if self.debug:
                raise e
        else:
            self.error[:] = []
            self._error = None
            self._update_button()
            self._route.pop()
            if self._stage in self._route:
                del self._route[self._route.index(self._stage)+1:]
            else:
                # A predecessor off the current route was selected, so the
                # abandoned branch must not stay on the route.
                path = find_route(self._graph, self._route[0], self._stage)
                self._route[1:] = path or [self._stage]
        finally:
            self._update_progress()

    def _update_progress(self, *args):
        if self._stage is None:
            return
        self.title.object = '## ' + self._stage
        steps = self._make_steps()
        self.network.param.update(
            steps=steps, lanes=self._make_lanes(steps), **self._mobile_caption()
        )
        self._update_routes()
        self._update_hint()
        self._update_next_label()

    def _chosen_route(self) -> list[str]:
        """
        The stages visited so far followed by the stages ahead along
        the selected branch.
        """
        route = list(self._route)
        if self._next_stage is not None:
            route += get_route_ahead(self._graph, self._next_stage, route)
        return route

    def _make_steps(self) -> list[dict[str, t.Any]]:
        blocked = self.next_button.disabled
        steps: list[dict[str, t.Any]] = []
        for stage in self._chosen_route():
            if stage == self._error:
                state = 'error'
            elif stage == self._stage:
                state = 'active'
            elif stage in self._route:
                state = 'completed'
            else:
                state = 'disabled' if blocked else 'upcoming'
            caption = {
                'completed': 'Completed', 'active': 'In progress', 'error': 'Failed'
            }.get(state, '')
            up_next = (
                state == 'upcoming' and bool(steps) and steps[-1]['state'] == 'active'
            )
            if up_next:
                caption = 'Up next'
            steps.append({
                'name': stage,
                'state': state,
                'caption': caption,
                'next': up_next,
                'routes': len(self._graph.get(stage, ())),
                'clickable': state != 'active' and state != 'disabled' and (
                    state == 'completed' or self._reachable(stage)
                ),
            })
        return steps

    def _make_lanes(self, steps) -> dict[str, t.Any]:
        if not self._graph:
            return {}
        layout = get_lanes(get_root(self._graph), self._graph)
        states = {step['name']: step for step in steps}
        chosen = list(states)
        leaves = [n for n in layout['nodes'] if not self._graph.get(n)]
        branching = len(leaves) > 1
        nodes = []
        for name, (lane, col) in layout['nodes'].items():
            step = states.get(name)
            end = branching and name in leaves
            nodes.append({
                'name': name, 'lane': lane, 'col': col,
                'state': step['state'] if step else 'other',
                'next': bool(step and step['next']),
                'end': end,
                'dead': end and step is None,
                'clickable': name != self._stage and (
                    step['clickable'] if step else self._reachable(name)
                ),
            })
        edges = []
        for src, dst in layout['edges']:
            if (src in self._route and dst in self._route
                and self._route.index(dst) == self._route.index(src) + 1):
                kind = 'taken'
            elif (src in chosen and dst in chosen
                  and chosen.index(dst) == chosen.index(src) + 1):
                kind = 'ahead'
            elif branching and dst in leaves and dst not in chosen:
                kind = 'dead'
            else:
                kind = 'other'
            edges.append({'src': src, 'dst': dst, 'kind': kind})
        return {'nodes': nodes, 'edges': edges, 'n_lanes': layout['n_lanes']}

    def _update_routes(self):
        options = {}
        for stage in self.next_selector.options:
            route = [stage] + get_route_ahead(self._graph, (self._graph.get(stage) or (None,))[0], [stage])
            options[' \u203a '.join(route)] = stage
        branching = len(options) > 1
        self.routes.param.update(
            options=options if branching else {},
            value=self.next_selector.value if branching else None,
            visible=branching
        )
        self._routes_heading.visible = branching

    def _not_ready_reason(self) -> str:
        if self._next_stage is None or not self.next_button.disabled:
            return ''
        stage, kwargs = self._stages[self._stage]
        ready = kwargs.get('ready_parameter', self.ready_parameter)
        if ready and ready in stage.param:
            parameter = stage.param[ready]
            if parameter.doc:
                return ' '.join(parameter.doc.split())
            if parameter.label:
                return f'Waiting for "{parameter.label}"'
        return 'This step is not ready yet'

    def _update_hint(self):
        reason = self._not_ready_reason()
        self._hint.object = (
            f'<span class="pn-pipeline-hint-text">{html.escape(reason)}</span>' if reason else ''
        )
        self._hint.visible = bool(reason)

    def _mobile_caption(self) -> dict[str, t.Any]:
        if self._error is not None:
            return {'caption': f'{self._error} failed', 'warn': True}
        reason = self._not_ready_reason()
        if reason:
            return {'caption': reason, 'warn': False}
        if self._next_stage is not None:
            return {'caption': f'Next: {self._next_stage}', 'warn': False}
        return {'caption': '', 'warn': False}

    def _update_next_label(self):
        if self._next_stage is not None and len(self.next_selector.options) > 1:
            self.next_button.label = f'Next: {self._next_stage}'
        else:
            self.next_button.label = 'Next'

    #----------------------------------------------------------------
    # Public API
    #----------------------------------------------------------------

    def add_stage(self, name, stage, **kwargs):
        """
        Adds a new, named stage to the Pipeline.

        Parameters
        ----------
        name: str
          A string name for the Pipeline stage
        stage: param.Parameterized
          A Parameterized object which represents the Pipeline stage.
        **kwargs: dict
          Additional arguments declaring the behavior of the stage.
        """
        self._validate(stage)
        for k in kwargs:
            if k not in self.param:
                raise ValueError(f"Keyword argument {k} is not a valid parameter.")

        if not self._linear and self._graph:
            raise RuntimeError("Cannot add stage after graph has been defined.")

        self._stages[name] = (stage, kwargs)
        if len(self._stages) == 1:
            self._stage = name
            self._route = [name]
            self._graph = {}
            self.stage[:] = [self._init_stage()]
        else:
            previous = [s for s in self._stages if s not in self._graph][0]
            self._graph[previous] = (name,)
        self._update_button()
        self._update_progress()

    def define_graph(self, graph, force=False):
        """
        Declares a custom graph structure for the Pipeline overriding
        the default linear flow. The graph should be defined as an
        adjacency mapping.

        Parameters
        ----------
        graph: dict
          Dictionary declaring the relationship between different
          pipeline stages. Should map from a single stage name to
          one or more stage names.
        """
        stages = list(self._stages)
        if not stages:
            self._graph = {}
            return

        graph = {k: v if isinstance(v, tuple) else (v,) for k, v in graph.items()}

        not_found = []
        for source, targets in graph.items():
            if source not in stages:
                not_found.append(source)
            not_found += [tgt for tgt in targets if tgt not in stages]
        if not_found:
            raise ValueError(
                'Pipeline stage(s) %s not found, ensure all stages '
                'referenced in the graph have been added.' %
                (not_found[0] if len(not_found) == 1 else not_found)
            )

        if graph:
            if not (self._linear or force):
                raise ValueError("Graph has already been defined, "
                                 "cannot override existing graph.")
            self._linear = False
        else:
            graph = {s: (t,) for s, t in zip(stages[:-1], stages[1:])}

        root = get_root(graph)
        if not is_traversable(root, graph, stages):
            raise ValueError(f'Graph is not fully traversable from stage: {root}.')

        reinit = root is not self._stage
        self._stage = root
        self._graph = graph
        self._route = [root]
        self._layout_buttons()
        if reinit:
            self.stage[:] = [self._init_stage()]
        self._update_button()
        self._update_progress()


__all__ = (
    "Pipeline",
)
