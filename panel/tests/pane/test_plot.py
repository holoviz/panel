import threading

from importlib.util import find_spec
from unittest.mock import Mock

import pytest

from bokeh.events import Tap
from bokeh.layouts import column as bk_column
from bokeh.models import ColumnDataSource, Div, Row as BkRow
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


def test_bokeh_pane_theme_survives_render_model(document, comm):
    fig = figure()
    custom_theme = Theme(json={'attrs': {'Plot': {'background_fill_color': 'red'}}})

    with config.set(theme='dark'):
        pane = pn.pane.Bokeh(fig, theme=custom_theme)
        pane._render_model(document, comm=comm)

    assert document.theme is custom_theme
    assert fig.background_fill_color == 'red'


def test_bokeh_pane_theme_survives_design_apply(document, comm):
    fig = figure()
    custom_theme = Theme(json={'attrs': {'Plot': {'background_fill_color': 'red'}}})

    with config.set(theme='dark'):
        pane = pn.pane.Bokeh(fig, theme=custom_theme)
        row = pn.Row(pane)
        root = row.get_root(document, comm=comm)
        document.add_root(root)
        row._design.apply(row, root)

    assert document.theme is custom_theme
    assert fig.background_fill_color == 'red'


def test_bokeh_pane_theme_survives_template_server_doc(document):
    from panel.template import VanillaTemplate

    fig = figure()
    custom_theme = Theme(json={'attrs': {'Plot': {'background_fill_color': 'red'}}})
    pane = pn.pane.Bokeh(fig, theme=custom_theme)

    tmpl = VanillaTemplate(main=[pane], theme='dark')
    tmpl.server_doc(document)

    assert document.theme is custom_theme
    assert fig.background_fill_color == 'red'


def test_template_applies_design_bokeh_theme_without_explicit_pane_theme(document):
    from panel.template import VanillaTemplate
    from panel.theme.base import BOKEH_DARK

    fig = figure()
    pane = pn.pane.Bokeh(fig)

    tmpl = VanillaTemplate(main=[pane], theme='dark')
    tmpl.server_doc(document)

    assert document.theme._json == BOKEH_DARK
    assert fig.background_fill_color == '#2b3035'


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
