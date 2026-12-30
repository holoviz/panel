import gc
import threading
import weakref

from importlib.util import find_spec
from unittest.mock import Mock

import pytest

from bokeh.events import Tap
from bokeh.layouts import column as bk_column
from bokeh.models import (
    ColumnDataSource, Div, InlineStyleSheet, Row as BkRow, Styles,
)
from bokeh.plotting import figure
from bokeh.themes import Theme

import panel as pn

from panel.config import config
from panel.io.browser import BrowserInfo
from panel.io.state import set_curdoc, state
from panel.pane import (
    PNG, Bokeh, Matplotlib, PaneBase,
)
from panel.tests.util import mpl_available, mpl_figure
from panel.theme import Fast, Material


def test_get_bokeh_pane_type():
    div = Div()
    assert PaneBase.get_pane_type(div) is Bokeh


def test_bokeh_pane(document, comm):
    div = Div()
    pane = pn.panel(div)

    # Create pane
    row = pane.get_root(document, comm=comm)
    assert isinstance(row, BkRow)
    assert len(row.children) == 1
    model = row.children[0]
    assert model is div
    assert pane._models[row.ref['id']][0] is model

    # Replace Pane.object
    div2 = Div()
    pane.object = div2
    new_model = row.children[0]
    assert new_model is div2
    assert pane._models[row.ref['id']][0] is new_model

    # Cleanup
    pane._cleanup(row)
    assert pane._models == {}


@pytest.mark.parametrize('update', ['objects', 'pop', 'replace'])
def test_bokeh_callbacks_survive_layout_updates(document, update):
    plots = [figure() for _ in range(3)]
    taps, names = [], []

    def on_tap(event):
        taps.append(event.model)

    def on_name_change(attr, old, new):
        names.append(new)

    for plot in plots:
        plot.on_event(Tap, on_tap)
        plot.on_change('name', on_name_change)

    row = pn.Row(plots[0])
    outer = pn.Column(row)
    document.add_root(outer.get_root(document))

    for n in range(2, len(plots) + 1):
        plot = plots[n - 1]
        layout = pn.Row if n == 2 else pn.Column
        if update == 'objects':
            row.objects = plots[:n]
        elif update == 'pop':
            outer.append(layout(outer.pop(), plot))
        else:
            outer[-1] = layout(outer[-1], plot)

        taps.clear()
        names.clear()
        expected_names = [f'{n}-{i}' for i in range(n)]
        for current, name in zip(plots[:n], expected_names):
            assert current.document is document
            current._trigger_event(Tap(model=current))
            current.name = name

        assert taps == plots[:n]
        assert names == expected_names


@pytest.mark.parametrize('replace', [False, True], ids=['remove-pane', 'replace-object'])
def test_bokeh_notebook_cleanup_restores_callbacks(document, comm, replace):
    plot = figure()

    def on_tap(event):
        pass

    def on_name_change(attr, old, new):
        pass

    plot.on_event(Tap, on_tap)
    plot.on_change('name', on_name_change)
    pane = pn.pane.Bokeh(bk_column(plot))
    row = pn.Row(pane)
    document.add_root(row.get_root(document, comm=comm))

    assert len(plot._event_callbacks['tap']) == 1
    assert plot._event_callbacks['tap'][0] is not on_tap
    assert len(plot._callbacks['name']) == 1
    assert plot._callbacks['name'][0] is not on_name_change

    if replace:
        pane.object = Div()
    else:
        row.clear()

    assert plot._event_callbacks['tap'] == [on_tap]
    assert plot._callbacks['name'] == [on_name_change]


def test_bokeh_notebook_shared_model_keeps_single_callback_wrapper(document, comm):
    source = ColumnDataSource(data={'x': [0, 1], 'y': [0, 1]})

    def on_data_change(attr, old, new):
        pass

    source.on_change('data', on_data_change)
    plots = [figure(), figure()]
    for plot in plots:
        plot.line('x', 'y', source=source)

    row = pn.Row(plots[0])
    document.add_root(row.get_root(document, comm=comm))
    wrapped, = source._callbacks['data']
    assert wrapped is not on_data_change

    row.append(plots[1])
    assert source._callbacks['data'] == [wrapped]
    row.pop(0)
    assert source._callbacks['data'] == [wrapped]
    row.clear()
    assert source._callbacks['data'] == [on_data_change]


def test_bokeh_notebook_callback_can_remove_own_pane(document, comm, monkeypatch):
    monkeypatch.setattr(comm, '_comm', Mock())
    plot = figure()
    row = pn.Row(plot)

    def on_tap():
        row.clear()

    plot.on_event(Tap, on_tap)
    document.add_root(row.get_root(document, comm=comm))
    document.hold()

    plot._trigger_event(Tap(model=plot))

    assert len(row) == 0
    assert plot._event_callbacks['tap'] == [on_tap]


def test_bokeh_notebook_callback_releases_hold(document, comm, monkeypatch):
    monkeypatch.setattr(comm, '_comm', Mock())
    plot = figure()
    plot.on_event(Tap, lambda: None)
    document.add_root(pn.Row(plot).get_root(document, comm=comm))

    plot._trigger_event(Tap(model=plot))

    assert document.callbacks.hold_value is None


def test_bokeh_notebook_callback_keeps_existing_hold(document, comm, monkeypatch):
    monkeypatch.setattr(comm, '_comm', Mock())
    plot = figure()
    plot.on_event(Tap, lambda: None)
    document.add_root(pn.Row(plot).get_root(document, comm=comm))
    document.hold('collect')

    plot._trigger_event(Tap(model=plot))

    assert document.callbacks.hold_value == 'collect'


@pytest.mark.parametrize('policy', [None, 'collect'])
def test_bokeh_notebook_callback_restores_hold_after_send_error(document, comm, monkeypatch, policy):
    monkeypatch.setattr(comm, '_comm', Mock())
    monkeypatch.setattr(comm, 'send', Mock(side_effect=OSError('send failed')))
    plot = figure()

    def on_tap():
        plot.title.text += '!'

    plot.on_event(Tap, on_tap)
    document.add_root(pn.Row(plot).get_root(document, comm=comm))
    if policy:
        document.hold(policy)

    with pytest.raises(OSError, match='send failed'):
        plot._trigger_event(Tap(model=plot))
    assert document.callbacks.hold_value == policy

    comm.send.reset_mock(side_effect=True)
    plot._trigger_event(Tap(model=plot))
    assert plot.title.text == '!!'
    assert comm.send.called
    assert document.callbacks.hold_value == policy


def test_bokeh_notebook_callback_error_pushes_and_releases_hold(document, comm, monkeypatch):
    monkeypatch.setattr(comm, '_comm', Mock())
    plot = figure()

    def on_tap():
        plot.title.text = 'Updated'
        raise ValueError('Callback failed')

    monkeypatch.setattr(comm, 'send', Mock())
    plot.on_event(Tap, on_tap)
    document.add_root(pn.Row(plot).get_root(document, comm=comm))

    with pytest.raises(ValueError):
        plot._trigger_event(Tap(model=plot))

    assert document.callbacks.hold_value is None
    assert comm.send.called
    assert plot._event_callbacks['tap'][0] is not on_tap


def test_bokeh_pane_theme_survives_attach(document, comm):
    fig = figure()
    pane = pn.pane.Bokeh(fig, theme='dark_minimal')

    root = pane.get_root(document, comm=comm)
    document.add_root(root)

    assert fig.background_fill_color == '#2b3035'


def test_bokeh_pane_theme_update_after_render(document, comm):
    fig = figure()
    pane = pn.pane.Bokeh(fig, theme='dark_minimal')
    root = pane.get_root(document, comm=comm)
    document.add_root(root)

    pane.theme = Theme(json={'attrs': {'Plot': {'background_fill_color': 'red'}}})

    assert fig.background_fill_color == 'red'


def test_bokeh_pane_design_not_synced_to_model(document):
    fig = figure()
    pane = pn.pane.Bokeh(fig, design=Fast)
    pane.get_root(document)

    pane.design = Material
    pane.width = 300

    assert fig.width == 300
    assert 'design' not in pane._overrides


def test_bokeh_pane_servable_with_global_template(document):
    fig = figure()
    pane = pn.pane.Bokeh(fig)
    session_context = Mock()
    session_context.request.arguments = {}
    document._session_context = lambda: session_context

    with config.set(template='fast'), set_curdoc(document):
        pane.servable()
        assert pane in state.template.main.objects

    assert pane.design is Fast


def test_bokeh_pane_override_from_other_thread_while_syncing_properties(document, comm):
    pane = Bokeh(figure())
    pane.get_root(document, comm)
    entered, release = threading.Event(), threading.Event()

    def block(event):
        if event.new == 123:
            entered.set()
            release.wait(5)

    pane.param.watch(block, 'height')
    thread = threading.Thread(target=pane.param.update, kwargs={'object': figure(height=123)})
    thread.start()
    try:
        assert entered.wait(5)
        pane.width = 321
    finally:
        release.set()
        thread.join(5)

    assert 'width' in pane._overrides
    assert pane.object.width == 321


@pytest.mark.parametrize(('model_kwargs', 'kwargs', 'attr', 'expected'), [
    ({}, {'visible': False}, 'visible', False),
    ({}, {'width': 200}, 'width', 200),
    ({}, {'css_classes': ['probe']}, 'css_classes', ['probe']),
    ({'visible': False}, {}, 'visible', False),
    ({'visible': False}, {'visible': True}, 'visible', True),
    ({'css_classes': ['red']}, {}, 'css_classes', ['red']),
    ({'css_classes': ['red']}, {'css_classes': []}, 'css_classes', []),
])
def test_bokeh_pane_applies_initial_layout_overrides(document, comm, model_kwargs, kwargs, attr, expected):
    div = Div(text='hi', **model_kwargs)
    pane = Bokeh(div, **kwargs)
    row = pn.Row(pane).get_root(document, comm=comm)

    assert getattr(row.children[0], attr) == expected
    assert getattr(div, attr) == expected


@pytest.mark.parametrize(('kwargs', 'size_attr', 'min_attr', 'mode'), [
    ({'width': 200, 'sizing_mode': 'stretch_width'}, 'width', 'min_width', 'stretch_width'),
    ({'height': 150, 'sizing_mode': 'stretch_height'}, 'height', 'min_height', 'stretch_height'),
])
def test_bokeh_pane_applies_normalized_initial_size_overrides(document, comm, kwargs, size_attr, min_attr, mode):
    div = Div(text='hi')
    with config.set(layout_compatibility='warn'):
        pane = Bokeh(div, **kwargs)
    row = pn.Row(pane).get_root(document, comm=comm)

    model = row.children[0]
    assert model.sizing_mode == mode
    assert getattr(model, size_attr) is None
    assert getattr(model, min_attr) == kwargs[size_attr]


def test_bokeh_pane_preserves_model_name_in_tabs(document, comm):
    div = Div(text='hi', name='original')
    tabs = pn.Tabs(('Details', div))

    assert div.name == 'original'
    root = tabs.get_root(document, comm=comm)
    assert div.name == 'original'
    assert root.select_one({'name': 'original'}) is div


@pytest.mark.parametrize(('model_kwargs', 'pane_kwargs', 'min_attr', 'expected_min'), [
    ({'min_width': 10}, {'width': 200}, 'min_width', 10),
    ({'min_width': 10}, {'sizing_mode': 'stretch_width'}, 'min_width', 10),
    ({'min_height': 10}, {'height': 200}, 'min_height', 10),
    ({'min_height': 10}, {'sizing_mode': 'stretch_height'}, 'min_height', 10),
])
def test_bokeh_pane_respects_existing_model_minima(document, comm, model_kwargs, pane_kwargs, min_attr, expected_min):
    div = Div(text='hi', **model_kwargs)
    pane = Bokeh(div, **pane_kwargs)
    row = pn.Row(pane).get_root(document, comm=comm)

    model = row.children[0]
    assert getattr(model, min_attr) == expected_min
    for k, v in pane_kwargs.items():
        assert getattr(model, k) == v


def test_bokeh_pane_override_set_replace_reset_and_unrelated_change(document, comm):
    div = Div(text='hi', stylesheets=[':host { font-weight: bold; }'])
    pane = Bokeh(div)
    pn.Row(pane).get_root(document, comm=comm)

    rule1 = ':host { color: red !important; }'
    rule2 = ':host { color: blue !important; }'
    pane.stylesheets = [rule1]
    assert rule1 in div.stylesheets
    assert pane._overrides.count('stylesheets') == 1
    urls = lambda: [s.url.split('/')[-1] for s in div.stylesheets if hasattr(s, 'url')]
    assert 'default.css' in urls()
    assert 'native.css' in urls()

    pane.visible = False
    assert div.visible is False
    assert rule1 in div.stylesheets
    assert 'default.css' in urls()
    assert 'native.css' in urls()

    pane.stylesheets = [rule2]
    assert rule2 in div.stylesheets
    assert rule1 not in div.stylesheets
    assert pane._overrides.count('stylesheets') == 1

    pane.stylesheets = []
    assert 'stylesheets' not in pane._overrides
    assert div.stylesheets == [':host { font-weight: bold; }']


@pytest.mark.parametrize('n_roots', [1, 2])
def test_bokeh_pane_reset_width_and_preserve_reverse_sync(document, comm, n_roots):
    div = Div(text='hi')
    pane = Bokeh(div, width=220)
    for _ in range(n_roots):
        pn.Row(pane).get_root(document, comm=comm)
    assert div.width == 220
    assert div.min_width == 220

    pane.width = None
    assert div.width is None
    assert div.min_width is None

    orig_css = ':host { opacity: 0.75; }'
    pre = Div(text='pre', width=320, stylesheets=[orig_css])
    pre_pane = Bokeh(pre)
    for _ in range(n_roots):
        pn.Row(pre_pane).get_root(document, comm=comm)
    pre_pane.visible = False
    assert pre_pane.width == 320
    assert pre.width == 320

    pre_pane.param.update(width=220, stylesheets=[':host { color: red; }'])
    assert pre.width == 220
    assert pre.min_width == 220
    assert ':host { color: red; }' in pre.stylesheets

    pre_pane.param.update(width=None, stylesheets=[])
    assert pre.width == 320
    assert pre.min_width is None
    assert pre.stylesheets == [orig_css]

    # Snapshots are retired after all roots apply the reset, so a subsequent cycle picks up external edits.
    pre.width = 480
    pre_pane.width = 210
    assert pre.width == 210
    pre_pane.width = None
    assert pre.width == 480
    assert pre.min_width is None


def test_bound_function_preserves_bokeh_model_layout_and_updates(document, comm):
    slider = pn.widgets.IntSlider(start=1, end=3, value=1)

    def make_div(v):
        if v == 2:
            return 'plain text'
        return Div(
            text=f'val-{v}',
            visible=False,
            width=320,
            height=120,
            min_width=100,
            min_height=50,
            css_classes=['keep-cls'],
            tags=['keep-tag'],
            styles={'color': 'red'},
            stylesheets=[':host { font-weight: bold; }'],
        )

    rp = pn.panel(pn.bind(make_div, slider))
    root = rp.get_root(document, comm=comm)
    div1 = rp._pane.object
    assert div1.visible is False
    assert div1.width == 320
    assert div1.height == 120
    assert div1.min_width == 100
    assert div1.min_height == 50
    assert div1.css_classes == ['keep-cls']
    assert div1.tags == ['keep-tag']
    assert div1.styles == {'color': 'red'}
    assert div1.stylesheets == [':host { font-weight: bold; }']

    # Switch to a non-Bokeh pane and back to force a fresh Bokeh pane.
    slider.value = 2
    slider.value = 3
    div3 = rp._pane.object
    assert div3.text == 'val-3'
    assert div3.visible is False
    assert div3.width == 320
    assert div3.height == 120
    assert div3.min_width == 100
    assert div3.min_height == 50
    assert div3.css_classes == ['keep-cls']
    assert div3.tags == ['keep-tag']
    assert div3.styles == {'color': 'red'}
    assert div3.stylesheets == [':host { font-weight: bold; }']
    rp._cleanup(root)

    # Intentional default-valued arguments on the bound pane still override.
    slider2 = pn.widgets.IntSlider(start=1, end=2, value=1)
    rp_explicit = pn.panel(
        pn.bind(lambda v: Div(text=str(v), visible=False, css_classes=['keep']), slider2),
        visible=True,
        css_classes=[],
    )
    root2 = rp_explicit.get_root(document, comm=comm)
    assert rp_explicit._pane.object.visible is True
    assert rp_explicit._pane.object.css_classes == []
    slider2.value = 2
    assert rp_explicit._pane.object.text == '2'
    assert rp_explicit._pane.object.visible is True
    assert rp_explicit._pane.object.css_classes == []
    rp_explicit._cleanup(root2)


def test_bokeh_pane_clone_preserves_model_defaults_and_overrides(document, comm):
    div = Div(
        text='hi',
        width=320,
        tags=['t1'],
        css_classes=['c1'],
        styles={'color': 'red'},
        stylesheets=[':host { font-weight: bold; }'],
    )
    pane = Bokeh(div)
    pn.Row(pane).get_root(document, comm=comm)
    # Trigger reverse sync so pane.width reflects div.width without becoming an override.
    pane.visible = False
    pane.visible = True

    cloned = pane.clone()
    pn.Row(cloned).get_root(document, comm=comm)
    assert div.width == 320
    assert div.tags == ['t1']
    assert div.css_classes == ['c1']
    assert div.styles == {'color': 'red'}
    assert div.stylesheets == [':host { font-weight: bold; }']

    # Explicit overrides (including defaults) and explicit clone kwargs carry over.
    div2 = Div(text='other', visible=False, css_classes=['keep'], styles={'color': 'green'})
    pane2 = Bokeh(div2, visible=True, css_classes=[], styles={'color': 'blue'})
    cloned2 = pane2.clone(width=250)
    assert cloned2.styles is not pane2.styles
    pn.Row(cloned2).get_root(document, comm=comm)
    assert div2.visible is True
    assert div2.css_classes == []
    assert div2.styles == {'color': 'blue'}
    assert div2.width == 250


def test_replacement_pane_clone_preserves_bound_defaults_and_overrides(document, comm):
    slider = pn.widgets.IntSlider(start=1, end=2, value=1)

    def make_div(v):
        return Div(
            text=f'bound-{v}',
            visible=False,
            width=320,
            css_classes=['keep-cls'],
            tags=['keep-tag'],
            styles={'color': 'red'},
            stylesheets=[':host { font-weight: bold; }'],
        )

    rp = pn.panel(pn.bind(make_div, slider))
    cloned = rp.clone()
    root = cloned.get_root(document, comm=comm)
    div = cloned._pane.object
    assert div.visible is False
    assert div.width == 320
    assert div.css_classes == ['keep-cls']
    assert div.tags == ['keep-tag']
    assert div.styles == {'color': 'red'}
    assert div.stylesheets == [':host { font-weight: bold; }']
    cloned._cleanup(root)

    rp_explicit = pn.panel(
        pn.bind(make_div, slider),
        visible=True,
        css_classes=[],
        styles={'color': 'blue'},
    )
    cloned_explicit = rp_explicit.clone(width=250)
    assert cloned_explicit.styles is not rp_explicit.styles
    root2 = cloned_explicit.get_root(document, comm=comm)
    div2 = cloned_explicit._pane.object
    assert div2.visible is True
    assert div2.css_classes == []
    assert div2.styles == {'color': 'blue'}
    assert div2.width == 250
    assert div2.tags == ['keep-tag']
    slider.value = 2
    assert cloned_explicit._pane.object.text == 'bound-2'
    assert cloned_explicit._pane.object.visible is True
    assert cloned_explicit._pane.object.css_classes == []
    assert cloned_explicit._pane.object.width == 250
    cloned_explicit._cleanup(root2)


def test_bokeh_pane_preserves_bokeh_styles_and_stylesheet_objects(document, comm):
    orig_styles = Styles(color='red')
    div = Div(text='hi', styles=orig_styles)
    pane = Bokeh(div)
    pn.Row(pane).get_root(document, comm=comm)

    rule = ':host { opacity: 0.5; }'
    pane.stylesheets = [rule]
    assert rule in div.stylesheets
    assert div.styles is orig_styles
    assert div.styles.color == 'red'

    pane.styles = {'color': 'blue'}
    assert div.styles == {'color': 'blue'}
    pane.styles = {}
    assert div.styles is orig_styles

    orig_sheet = InlineStyleSheet(css=':host { font-weight: bold; }')
    div2 = Div(text='hi', stylesheets=[orig_sheet])
    pane2 = Bokeh(div2)
    pn.Row(pane2).get_root(document, comm=comm)

    pane2.visible = False
    assert div2.visible is False
    assert div2.stylesheets == [orig_sheet]


@pytest.mark.parametrize('pane_kwargs', [{}, {'width': 300}])
@pytest.mark.parametrize('replacement', [None, 'div'])
def test_bokeh_pane_clearing_object_releases_old_figure(document, comm, pane_kwargs, replacement):
    fig = figure()
    fig.line([1, 2, 3], [4, 5, 6])
    fig_ref = weakref.ref(fig)

    pane = Bokeh(fig, **pane_kwargs)
    row = pn.Row(pane)
    root = row.get_root(document, comm=comm)

    pane.object = None if replacement is None else Div(text='replacement')
    del fig
    gc.collect()

    assert fig_ref() is None
    row._cleanup(root)


def test_bokeh_pane_retires_override_snapshots_across_cycles(document, comm):
    div = Div(text='hi', width=320)
    pane = Bokeh(div)
    pn.Row(pane).get_root(document, comm=comm)

    pane.width = 220
    assert div.width == 220
    pane.width = None
    assert div.width == 320

    div.width = 480
    pane.visible = False
    assert pane.width == 480

    pane.width = 220
    assert div.width == 220
    pane.width = None
    assert div.width == 480
    assert div.min_width is None


def test_bokeh_pane_recomputes_derived_minima_on_reset_and_mode_change(document, comm):
    div = Div(text='hi')
    pane = Bokeh(div, width=200)
    pn.Row(pane).get_root(document, comm=comm)
    assert div.min_width == 200

    pane.min_width = 10
    assert div.min_width == 10
    pane.min_width = None
    assert div.min_width == 200

    pane.width = None
    assert div.width is None
    assert div.min_width is None

    div2 = Div(text='mode')
    pane2 = Bokeh(div2)
    pn.Row(pane2).get_root(document, comm=comm)

    pane2.sizing_mode = 'stretch_width'
    assert div2.min_width == 0
    assert div2.min_height is None

    pane2.sizing_mode = 'stretch_height'
    assert div2.min_width is None
    assert div2.min_height == 0

    pane2.sizing_mode = 'stretch_both'
    assert div2.min_width == 0
    assert div2.min_height == 0

    pane2.sizing_mode = 'fixed'
    assert div2.min_width is None
    assert div2.min_height is None

    pane2.sizing_mode = None
    assert div2.sizing_mode is None
    assert div2.min_width is None
    assert div2.min_height is None


@pytest.mark.parametrize('before_render', [True, False])
def test_bokeh_pane_explicit_default_overrides_before_and_after_render(document, comm, before_render):
    div = Div(text='hi', visible=False, css_classes=['red'])
    pane = Bokeh(div, visible=False, css_classes=['green'])
    row = pn.Row(pane)

    if not before_render:
        row.get_root(document, comm=comm)
        assert div.visible is False
        assert div.css_classes == ['green']

    pane.visible = True
    pane.css_classes = []

    if before_render:
        row.get_root(document, comm=comm)

    assert div.visible is True
    assert div.css_classes == []

    # Same behavior when overrides are toggled before an object is attached.
    delayed = Bokeh(None, visible=False, css_classes=['green'])
    delayed.visible = True
    delayed.css_classes = []
    div2 = Div(text='later', visible=False, css_classes=['red'])
    delayed.object = div2
    pn.Row(delayed).get_root(document, comm=comm)
    assert div2.visible is True
    assert div2.css_classes == []


@pytest.mark.parametrize('object_first', [True, False])
def test_bokeh_pane_batch_object_and_layout_update(document, comm, object_first):
    div1 = Div(text='one')
    pane = Bokeh(div1)
    row = pn.Row(pane)
    row.get_root(document, comm=comm)

    div2 = Div(text='two', width=400)
    updates = (
        {'object': div2, 'visible': False, 'width': 200}
        if object_first else
        {'visible': False, 'width': 200, 'object': div2}
    )
    pane.param.update(**updates)

    assert div1.visible is True
    assert div1.width is None
    assert pane.visible is False
    assert div2.visible is False
    assert pane.width == 200
    assert div2.width == 200
    assert div2.min_width == 200

    row.clear()
    row.append(pane)
    assert pane.visible is False
    assert div2.visible is False
    assert pane.width == 200
    assert div2.width == 200
    assert div2.min_width == 200

    pane.width = None
    assert div2.width == 400
    assert div2.min_width is None


def test_bokeh_pane_detached_reset_restores_on_reattach(document, comm):
    orig_css = ':host { opacity: 0.75; }'
    div = Div(text='detached', stylesheets=[orig_css])
    pane = Bokeh(div)
    row = pn.Row(pane)
    row.get_root(document, comm=comm)

    pane.param.update(
        stylesheets=[':host { color: red !important; }'],
        width=200,
    )
    assert ':host { color: red !important; }' in div.stylesheets
    assert div.width == 200
    assert div.min_width == 200

    row.clear()
    pane.stylesheets = []
    pane.width = None
    # Unrelated updates while still detached must not reverse-sync stale values back.
    pane.visible = False
    assert pane.stylesheets == []
    assert pane.width is None

    row.append(pane)
    assert div.stylesheets == [orig_css]
    assert div.width is None
    assert div.min_width is None
    assert div.visible is False

    # Retired snapshots pick up subsequent external model edits.
    div.width = 360
    pane.width = 210
    assert div.width == 210
    pane.width = None
    assert div.width == 360
    assert div.min_width is None


@mpl_available
def test_get_matplotlib_pane_type():
    assert PaneBase.get_pane_type(mpl_figure()) is Matplotlib


@mpl_available
def test_matplotlib_pane_initially_empty(document, comm):
    pane = pn.pane.Matplotlib()
    assert pane.object is None

    model = pane.get_root(document, comm=comm)
    assert model.text == '<img></img>'

    pane.object = mpl_figure()
    assert model.text.startswith('&lt;img src=&quot;data:image/png;base64,')
    assert pane._models[model.ref['id']][0] is model


@mpl_available
def test_matplotlib_pane(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure())

    # Create pane
    model = pane.get_root(document, comm=comm)
    assert model.text.startswith('&lt;img src=&quot;data:image/png;base64,')
    text = model.text
    assert pane._models[model.ref['id']][0] is model

    # Replace Pane.object
    pane.object = mpl_figure()
    assert model.text != text
    assert pane._models[model.ref['id']][0] is model

    # Cleanup
    pane._cleanup(model)
    assert pane._models == {}
    assert pane._managers == {}


@mpl_available
def test_matplotlib_interactive_cleanup_per_root(monkeypatch):
    pane = Matplotlib(mpl_figure(), interactive=True)

    def get_widget(fig):
        return Mock(canvas=Mock(figure=fig, device_pixel_ratio=1, _size=(640, 480)))

    monkeypatch.setattr(pane, '_get_widget', get_widget)
    monkeypatch.setattr(pane, '_get_ipywidget', lambda *args, **kwargs: Div())
    live = pane.get_root()
    manager = pane._managers[live.id]
    for _ in range(2):
        other = pane.get_root()
        pane._cleanup(other)
        pane._cleanup(other)
        assert pane._managers == {live.id: manager}
        assert list(pane._models) == [live.id]

    pane.object = mpl_figure()
    assert manager.canvas.figure is pane.object
    manager.canvas.draw_idle.assert_called_once()
    pane._cleanup(live)
    assert pane._managers == {}
    assert pane._models == {}
    manager.destroy.assert_not_called()


@mpl_available
# Importing ipympl switches the pyplot backend, so only look it up here.
@pytest.mark.skipif(find_spec('ipympl') is None, reason="requires ipympl")
@pytest.mark.filterwarnings(  # raised inside ipympl's Toolbar
    r"ignore:Passing unrecognized arguments to super\(Toolbar\):DeprecationWarning"
)
@pytest.mark.parametrize('ratio', [None, 1, 1.5, 2])
def test_matplotlib_pane_interactive_canvas_size(document, comm, monkeypatch, ratio):
    pytest.importorskip('ipywidgets_bokeh')
    browser = BrowserInfo(device_pixel_ratio=ratio)
    monkeypatch.setattr(type(state), 'browser_info', property(lambda self: browser))
    fig = mpl_figure()
    pane = pn.pane.Matplotlib(fig, interactive=True, dpi=100)
    model = pane.get_root(document, comm=comm)
    canvas = pane._managers[model.ref['id']].canvas
    pane._initialize_canvas(canvas)

    # The canvas has the size the dpi gives the figure, and the figure is
    # drawn at the browser's device pixel ratio times that dpi.
    w, h = fig.get_size_inches()
    assert canvas.get_width_height() == (int(w * 100), int(h * 100))
    assert fig.dpi == 100 * (ratio or 1)
    pane._cleanup(model)
    assert pane._managers == {}


@mpl_available
def test_matplotlib_pane_svg_render(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure(), format='svg', encode=True)
    model = pane.get_root(document, comm=comm)
    assert model.text.startswith('&lt;img src=&quot;data:image/svg+xml;base64,')

@mpl_available
def test_matplotlib_pane_svg_render_responsive(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure(), format='svg', encode=False)
    model = pane.get_root(document, comm=comm)
    # We should only replace width and height once
    assert model.text.count('width=&quot;100%&quot;')==1
    assert model.text.count('height=&quot;100%&quot;')==1

@mpl_available
def test_matplotlib_pane_svg_render_not_fixed_aspect(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure(), format='svg', encode=False, fixed_aspect=False)
    model = pane.get_root(document, comm=comm)
    assert model.text.count('width=&quot;100%&quot;')==1
    assert model.text.count('height=&quot;100%&quot;')==1
    assert model.text.count('preserveAspectRatio=&quot;none&quot;')==1



@mpl_available
def test_matplotlib_pane_high_dpi_png_rendered_at_twice_dpi(document, comm):
    fig = mpl_figure()
    hidpi = pn.pane.Matplotlib(fig, dpi=144)
    lodpi = pn.pane.Matplotlib(fig, dpi=144, high_dpi=False)
    hidpi_width, _ = PNG._imgshape(hidpi._data(fig))
    lodpi_width, _ = PNG._imgshape(lodpi._data(fig))
    assert abs(hidpi_width - 2 * lodpi_width) <= 1


@mpl_available
def test_matplotlib_pane_high_dpi_png_displayed_at_dpi_size(document, comm):
    fig = mpl_figure()
    hidpi = pn.pane.Matplotlib(fig, dpi=144).get_root(document, comm=comm)
    lodpi = pn.pane.Matplotlib(fig, dpi=144, high_dpi=False).get_root(document, comm=comm)
    assert (hidpi.width, hidpi.height) == (lodpi.width, lodpi.height)


@mpl_available
def test_matplotlib_pane_high_dpi_disabled(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure(), dpi=144, high_dpi=False)
    model = pane.get_root(document, comm=comm)
    assert (model.width, model.height) == PNG._imgshape(pane._data(pane.object))


@mpl_available
def test_matplotlib_pane_high_dpi_explicit_width(document, comm):
    pane = pn.pane.Matplotlib(mpl_figure(), dpi=144, width=300)
    model = pane.get_root(document, comm=comm)
    assert model.width == 300


def test_bokeh_pane_theme_update_from_other_session_scheduled_on_its_document():
    from bokeh.document import Document
    from bokeh.themes import built_in_themes

    from panel.io.document import MockSessionContext, _apply_scheduled_updates

    doc, other = Document(), Document()
    doc._session_context = lambda: MockSessionContext(doc)
    pane = pn.pane.Bokeh(figure())
    doc.add_root(pane.get_root(doc))

    # A callback of another session must not write this session's Document
    with set_curdoc(other):
        pane.theme = 'dark_minimal'

    assert doc.theme is not built_in_themes['dark_minimal']
    _apply_scheduled_updates(doc)
    assert doc.theme is built_in_themes['dark_minimal']
