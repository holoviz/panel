import base64

from panel._extensions.vtk.panes import (
    PRESET_CMAPS, VTK, VTKJS, AbstractVTK, BaseVTKRenderWindow, SyncHelpers,
    VTKRenderWindow, VTKRenderWindowSynchronized, VTKVolume, _vtkjs_source,
)


def base64encode(x):
    return base64.b64encode(x).decode('utf-8')


__all__ = (
    "AbstractVTK",
    "BaseVTKRenderWindow",
    "PRESET_CMAPS",
    "SyncHelpers",
    "VTK",
    "VTKJS",
    "VTKRenderWindow",
    "VTKRenderWindowSynchronized",
    "VTKVolume",
    "_vtkjs_source",
    "base64encode",
)
