"""
Tests the shape of the panel.ui namespace: that it is complete with respect to
the classic namespaces, that the flat and structured forms agree, and that
importing it has no side effect other than selecting the design.

panel.ui is imported through a fixture rather than at module scope. Importing it
imports panel-material-ui, which unconditionally patches Panel and assigns
config.design, and doing that during collection would change what the rest of
the suite collects. The fixture undoes both, see panel.tests.util.import_panel_ui.
"""
import inspect
import sys

from subprocess import check_output
from textwrap import dedent

import param
import pytest

import panel as pn

from panel.tests.util import import_panel_ui

pytestmark = pytest.mark.panel_ui

CLASSIC_MODULES = {
    'widgets': pn.widgets,
    'layout': pn.layout,
    'pane': pn.pane,
    'chat': pn.chat,
    'indicators': pn.indicators,
}

SUBMODULES = (
    'base', 'chat', 'indicators', 'layout', 'notifications', 'pane', 'template',
    'theme', 'widgets', 'wrappers'
)

COMPONENT_SUBMODULES = (
    'chat', 'indicators', 'layout', 'pane', 'template', 'widgets', 'wrappers'
)

# Classic names panel.ui deliberately does not re-export, keyed by the classic
# module they come from. Adding to this list is an API decision, which is why
# the test asserts against it.
OMITTED = {
    'widgets.Spinner': 'deprecated alias of NumberInput',
    'widgets.DataFrame': 'deprecated in favour of Tabulator',
    'pane.Alert': 'superseded by the Material panel.ui.Alert',
}

# Reachable through the submodules but kept out of the flat namespace, matching
# panel's own flat namespace which exports neither bases nor helper classes.
NOT_FLAT = {
    'Widget', 'WidgetBase', 'CompositeWidget', 'Panel', 'ListLike', 'ListPanel',
    'Pane', 'PaneBase', 'BooleanIndicator', 'ValueIndicator',
    'MaterialComponent', 'MaterialUIComponent', 'MaterialWidget',
    'MaterialLayout', 'MaterialListLike', 'MaterialNamedListLike',
    'MaterialPaneBase', 'MaterialWrapper',
    'Grammar', 'GrammarList', 'Utterance', 'Voice',
}


@pytest.fixture(scope='module')
def ui():
    return import_panel_ui()


@pytest.fixture(scope='module')
def pmui(ui):
    import panel_material_ui
    return panel_material_ui


def material_components(module):
    """The public components panel_material_ui itself defines in a module."""
    return {
        name: obj for name in dir(module)
        if not name.startswith('_')
        and inspect.isclass(obj := getattr(module, name))
        and issubclass(obj, param.Parameterized)
        and obj.__module__.startswith('panel_material_ui')
    }


def run_check(check):
    return check_output([sys.executable, '-c', dedent(check)]).decode().strip()


def test_theme_exports_palette_helpers(ui, pmui):
    assert ui.theme.generate_palette is pmui.theme.generate_palette
    assert ui.theme.linear_gradient is pmui.theme.linear_gradient
    assert 'generate_palette' not in ui.__all__
    assert 'linear_gradient' not in ui.__all__


@pytest.mark.parametrize('module', CLASSIC_MODULES)
def test_classic_components_reachable_from_submodule(ui, module):
    classic, ui_module = CLASSIC_MODULES[module], getattr(ui, module)
    missing = [
        name for name in classic.__all__
        if f'{module}.{name}' not in OMITTED and not hasattr(ui_module, name)
    ]
    assert not missing, f'panel.ui.{module} is missing {missing}'


@pytest.mark.parametrize('module', CLASSIC_MODULES)
def test_classic_components_reachable_flat(ui, module):
    classic = CLASSIC_MODULES[module]
    missing = [
        name for name in classic.__all__
        if f'{module}.{name}' not in OMITTED and name not in NOT_FLAT
        and name not in ui.__all__
    ]
    assert not missing, f'panel.ui does not export {missing} flat'


@pytest.mark.parametrize('module', COMPONENT_SUBMODULES)
def test_material_components_reachable_flat(ui, pmui, module):
    missing = [
        name for name in material_components(getattr(pmui, module))
        if name not in NOT_FLAT and name not in ui.__all__
    ]
    assert not missing, f'panel.ui does not export {missing} flat'


def test_classic_components_are_not_wrapped(ui):
    assert ui.Tabulator is pn.widgets.Tabulator
    assert ui.widgets.Tabulator is pn.widgets.Tabulator
    assert ui.Matplotlib is pn.pane.Matplotlib
    assert ui.Folium is ui.pane.Folium is pn.pane.Folium
    assert ui.Image is ui.pane.Image is pn.pane.Image
    assert ui.WebP is ui.pane.WebP is pn.pane.WebP
    assert ui.GridStack is pn.layout.GridStack


def test_panel_and_param_exported(ui):
    assert ui.panel is ui.pane.panel
    assert ui.Param is ui.pane.Param
    assert issubclass(ui.Param, pn.Param)
    assert issubclass(ui.HoloViews, pn.pane.HoloViews)
    assert 'panel' in ui.__all__ and 'Param' in ui.__all__


def test_material_components_come_from_panel_material_ui(ui, pmui):
    # True only while panel.ui is a composition layer over the dependency; when
    # the implementation is vendored the identity flips.
    assert ui.Button is pmui.Button
    assert ui.widgets.Button is pmui.Button
    for name in ('ArrayInput', 'ColorMap', 'DatetimeRangeInput', 'DiscretePlayer', 'FileSelector', 'Player'):
        assert getattr(ui, name) is getattr(ui.widgets, name) is getattr(pmui, name)
    assert ui.WidgetBox is ui.layout.WidgetBox
    assert issubclass(ui.WidgetBox, pmui.Paper)
    assert ui.Paper is pmui.Paper


def test_material_tqdm_uses_material_progress(ui):
    indicator = ui.Tqdm()
    assert isinstance(indicator, pn.widgets.Tqdm)
    assert indicator.progress is not pn.widgets.indicators.Progress
    assert isinstance(indicator.progress, ui.Progress)
    assert ui.widgets.Tqdm is ui.indicators.Tqdm is ui.Tqdm
    for _ in indicator(range(2)):
        pass
    assert indicator.progress.value == indicator.value == 2
    assert indicator.progress.max == indicator.max == 2
    assert isinstance(pn.widgets.Tqdm().progress, pn.widgets.indicators.Progress)


@pytest.mark.parametrize('module', (None, *SUBMODULES))
def test_all_names_resolve(ui, module):
    obj = ui if module is None else getattr(ui, module)
    assert not [name for name in obj.__all__ if not hasattr(obj, name)]


@pytest.mark.parametrize('module', (None, *SUBMODULES))
def test_all_is_sorted_and_unique(ui, module):
    obj = ui if module is None else getattr(ui, module)
    assert len(set(obj.__all__)) == len(obj.__all__)
    assert list(obj.__all__) == sorted(obj.__all__, key=str.lower)


@pytest.mark.parametrize('module', (None, *SUBMODULES))
def test_exports_are_real_imports(ui, module):
    # Every export is a real import, so that type checkers and language
    # servers resolve them. A module __getattr__ may only serve components
    # that installed packages register through entry points.
    obj = ui if module is None else getattr(ui, module)
    assert not [name for name in obj.__all__ if name not in vars(obj)]


def test_flat_names_are_the_submodule_components(ui):
    submodules = [getattr(ui, module) for module in SUBMODULES]
    mismatched = [
        name for name in ui.__all__
        if not any(getattr(sub, name, None) is getattr(ui, name) for sub in submodules)
    ]
    assert not mismatched


def test_flat_namespace_exports_only_components(ui):
    assert not [name for name in ui.__all__ if inspect.ismodule(getattr(ui, name))]


def test_submodules_are_not_exported_flat(ui):
    # Otherwise `from panel.ui import *` rebinds names like `widgets`.
    assert not [name for name in SUBMODULES if name in ui.__all__]


def test_no_ambiguous_flat_names(ui):
    # A flat name that resolves to different classes in different submodules
    # cannot be exported flat; one of them has to be omitted instead.
    submodules = [getattr(ui, module) for module in SUBMODULES]
    ambiguous = [
        name for name in ui.__all__
        if len({
            id(getattr(sub, name)) for sub in submodules if hasattr(sub, name)
        }) > 1
    ]
    assert not ambiguous


def test_deprecated_dataframe_widget_is_not_exported(ui):
    # panel.widgets.DataFrame is deprecated in favour of Tabulator, so only the
    # rendering pane claims the name in panel.ui.
    assert ui.DataFrame is pn.pane.DataFrame
    assert ui.pane.DataFrame is pn.pane.DataFrame
    assert not hasattr(ui.widgets, 'DataFrame')


def test_design_alias_resolves(ui):
    from panel.theme import resolve_design
    from panel.theme.base import DESIGN_ALIASES

    assert 'material-ui' in DESIGN_ALIASES
    assert resolve_design('material-ui') is ui.MaterialUIDesign
    assert resolve_design('Material-UI') is ui.MaterialUIDesign


def test_command_palette_exported(ui, pmui):
    if not hasattr(pmui.widgets, 'CommandPalette'):
        pytest.skip('panel-material-ui does not provide CommandPalette')
    assert ui.CommandPalette is ui.widgets.CommandPalette is pmui.widgets.CommandPalette
    assert 'CommandPalette' in ui.__all__
    assert 'CommandPalette' in ui.widgets.__all__


def test_importing_panel_ui_without_command_palette():
    output = run_check("""\
    import panel_material_ui as pmui
    import panel_material_ui.widgets as pmui_widgets

    if hasattr(pmui_widgets, 'CommandPalette'):
        delattr(pmui_widgets, 'CommandPalette')
    if hasattr(pmui, 'CommandPalette'):
        delattr(pmui, 'CommandPalette')

    import panel.ui as ui

    print(
        hasattr(ui, 'CommandPalette'),
        hasattr(ui.widgets, 'CommandPalette'),
        'CommandPalette' in ui.__all__,
        'CommandPalette' in ui.widgets.__all__,
        end='',
    )
    """)
    assert output == 'False False False False'


def test_material_design_renders_tracebacks_with_material_component(ui, pmui):
    if not hasattr(pmui, 'Traceback'):
        pytest.skip('panel-material-ui does not provide a Traceback')
    from panel.theme.base import resolve_role

    try:
        raise ValueError('bad')
    except ValueError as e:
        error = resolve_role('traceback', ui.MaterialUIDesign)(e, title='Failed', margin=5)
    assert isinstance(error, ui.Traceback)
    assert error.title == 'Failed'
    assert error.margin == 5


def test_material_dataframe_stylesheet_uses_dist(ui):
    from panel.io.resources import CDN_DIST, stylesheet_url

    pane = ui.DataFrame()
    stylesheets = ui.MaterialUIDesign().params(pane)[0]['stylesheets']

    assert pane._stylesheets == [f'{CDN_DIST}css/dataframe.css']
    assert stylesheet_url(stylesheets[-1]) == f'{CDN_DIST}css/dataframe_mui.css'


def test_importing_panel_ui_selects_the_material_design():
    output = run_check("""\
    import panel as pn

    import panel.ui

    print(pn.config.design is pn.ui.MaterialUIDesign, end='')
    """)
    assert output == 'True'


def test_importing_panel_ui_replaces_dependency_default():
    output = run_check("""\
    import panel as pn
    import panel_material_ui

    import panel.ui

    print(pn.config.design is pn.ui.MaterialUIDesign, end='')
    """)
    assert output == 'True'


def test_importing_panel_ui_in_a_session_only_switches_that_session():
    output = run_check("""\
    import param
    from bokeh.document import Document

    import panel as pn
    from panel.io.state import set_curdoc

    with set_curdoc(Document()):
        import panel.ui
        material = pn.config.design is pn.ui.MaterialUIDesign
    with set_curdoc(Document()):
        classic = pn.config.design is None
    global_design = param.Parameterized.__getattribute__(pn.config, 'design')

    print(material, classic, global_design is None, end='')
    """)
    assert output == 'True True True'


def test_later_sessions_accessing_panel_ui_switch():
    output = run_check("""\
    from bokeh.document import Document

    import panel as pn
    from panel.io.state import set_curdoc

    with set_curdoc(Document()):
        import panel.ui
    with set_curdoc(Document()):
        from panel.ui import Button
        from_import = pn.config.design is pn.ui.MaterialUIDesign
    with set_curdoc(Document()):
        pn.extension(design='fast')
        pn.ui.Button
        explicit = pn.config.design.__name__

    print(from_import, explicit, end='')
    """)
    assert output == 'True Fast'


def test_classic_component_created_before_using_panel_ui_follows_session():
    output = run_check("""\
    from bokeh.document import Document

    import panel as pn
    from panel.io.state import set_curdoc

    with set_curdoc(Document()):
        import panel.ui
    with set_curdoc(Document()):
        widget = pn.widgets.TextInput()
        pn.ui.Button
        print(type(widget._design).__name__, end='')
    """)
    assert output == 'MaterialUIDesign'


def test_explicit_design_survives_importing_panel_ui():
    # panel-material-ui assigns config.design unconditionally at import time;
    # panel.ui has to undo that.
    output = run_check("""\
    import panel as pn

    pn.extension(design='fast')

    import panel.ui

    print(pn.config.design.__name__, end='')
    """)
    assert output == 'Fast'


def test_importing_panel_ui_does_not_patch_core():
    # Runs in a subprocess so the result does not depend on whether an earlier
    # test on this worker already imported panel.ui.
    output = run_check("""\
    from panel.tests.util import restore_classic_globals

    import panel.ui
    import panel_material_ui.theme

    patched = restore_classic_globals()
    print(hasattr(panel_material_ui.theme, 'PANEL_DESIGN_HOOKS'), patched, end='')
    """)
    guarded, patched = output.split(' ', 1)
    if guarded == 'False':
        pytest.xfail('panel-material-ui predates the Design hooks')
    assert patched == '[]'


def test_panel_ui_has_no_config_side_effects():
    output = run_check("""\
    import panel as pn
    from panel.config import _config

    before = {p: getattr(pn.config, p) for p in _config.param if p != 'design'}

    import panel.ui

    after = {p: getattr(pn.config, p) for p in _config.param if p != 'design'}
    print(sorted(p for p in before if before[p] is not after[p]), end='')
    """)
    assert output == '[]'
