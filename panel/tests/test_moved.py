import importlib
import sys
import types

import pytest

import panel as pn

from panel.config import panel_extension
from panel.util.warnings import PanelDeprecationWarning


@pytest.fixture
def panel_vtk(monkeypatch):
    module = types.ModuleType('panel_vtk')
    module.VTK = type('VTK', (), {})
    module.VTKVolume = type('VTKVolume', (), {})
    monkeypatch.setitem(sys.modules, 'panel_vtk', module)
    return module


@pytest.fixture
def no_panel_vtk(monkeypatch):
    monkeypatch.setitem(sys.modules, 'panel_vtk', None)


@pytest.mark.parametrize('name', ['VTK', 'VTKVolume'])
@pytest.mark.parametrize('namespace', ['panel.pane', 'panel.ui', 'panel.ui.pane'])
def test_vtk_alias_resolves_to_panel_vtk(panel_ui, panel_vtk, namespace, name):
    module = importlib.import_module(namespace)
    with pytest.warns(PanelDeprecationWarning, match=f"use 'panel_vtk.{name}' instead"):
        component = getattr(module, name)
    assert component is getattr(panel_vtk, name)


def test_vtk_alias_from_import(panel_vtk):
    with pytest.warns(PanelDeprecationWarning):
        from panel.pane import VTK
    assert VTK is panel_vtk.VTK


@pytest.mark.parametrize('name', ['VTK', 'VTKVolume'])
def test_vtk_alias_without_panel_vtk(no_panel_vtk, name):
    with pytest.raises(ImportError, match='pip install panel-vtk'):
        getattr(pn.pane, name)


def test_vtk_alias_from_import_without_panel_vtk(panel_ui, no_panel_vtk):
    with pytest.raises(ImportError, match=r'from panel_vtk import VTKVolume'):
        from panel.ui import VTKVolume  # noqa: F401


def test_vtk_not_exported(panel_ui):
    assert 'VTK' not in pn.pane.__all__
    assert 'VTKVolume' not in panel_ui.__all__


def test_unknown_pane_attribute_error(panel_ui):
    with pytest.raises(AttributeError):
        pn.pane.DoesNotExist  # noqa: B018
    assert not hasattr(panel_ui, 'DoesNotExist')


def test_vtk_extension_imports_panel_vtk(monkeypatch):
    module = types.ModuleType('panel_vtk')
    monkeypatch.setitem(sys.modules, 'panel_vtk', module)
    imported = []
    real_import = __import__

    def tracking_import(name, *args, **kwargs):
        imported.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', tracking_import)
    panel_extension('vtk')
    assert 'panel_vtk' in imported


def test_vtk_extension_without_panel_vtk(no_panel_vtk):
    with pytest.raises(ImportError, match='pip install panel-vtk'):
        panel_extension('vtk')
