"""
Panes that render VTK render windows, vtk.js scenes and volumes with vtk.js.
"""
from __future__ import annotations

import base64
import json
import sys
import typing as t
import zipfile

from abc import abstractmethod
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

import numpy as np
import param

from bokeh.models import (
    ColorBar, FixedTicker, LinearColorMapper, Plot,
)
from bokeh.util.serialization import make_globally_unique_id

from panel.custom import _BundledJSComponent
from panel.io.resources import DIST_DIR
from panel.pane.base import Pane
from panel.pane.plot import Bokeh
from panel.param import ParamMethod
from panel.util import isfile

from .enums import PRESET_CMAPS

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

VTK_JS_VERSION = "30.1.0"

MODELS_PATH = Path(__file__).parent / "models"
VTK_BUNDLE = DIST_DIR / "vtk.bundle.js"

_SLICE_PARAMS = ('slice_i', 'slice_j', 'slice_k')

_STRETCH_WIDTH = ('stretch_width', 'stretch_both', 'scale_width', 'scale_both')
_STRETCH_HEIGHT = ('stretch_height', 'stretch_both', 'scale_height', 'scale_both')


def _to_json_compatible(value: t.Any) -> t.Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    elif isinstance(value, np.generic):
        return value.item()
    elif isinstance(value, dict):
        return {k: _to_json_compatible(v) for k, v in value.items()}
    elif isinstance(value, (list, tuple)):
        return [_to_json_compatible(v) for v in value]
    return value


def _serialize_color_mapper(cmapper: t.Any) -> dict[str, t.Any]:
    if isinstance(cmapper, dict):
        return cmapper
    return {
        'name': cmapper.name,
        'low': cmapper.low,
        'high': cmapper.high,
        'palette': list(cmapper.palette),
    }


def _vtkjs_source(obj: t.Any) -> tuple[str | None, str | None]:
    """
    Classifies a string as a local path or an http(s) URL pointing to
    a .vtkjs file, returning a (path, url) tuple (at most one is set).

    The extension is checked on the parsed path so that query strings
    and fragments cannot be used to satisfy it. Strings that look like
    URLs with any other scheme raise a ValueError.
    """
    if not isinstance(obj, str):
        return None, None
    # Existing files take precedence, which also covers Windows paths
    # such as C:/x/a.vtkjs that urlparse reads as having scheme 'c'.
    if '://' not in obj or isfile(obj):
        return (obj, None) if obj.endswith('.vtkjs') else (None, None)
    parsed = urlparse(obj)
    if parsed.scheme.lower() not in ('http', 'https'):
        raise ValueError(
            f'VTKJS only supports http and https URLs or local file paths, '
            f'got URL with scheme {parsed.scheme!r}.'
        )
    if parsed.path.endswith('.vtkjs'):
        return None, obj
    return None, None


class AbstractVTK(_BundledJSComponent, Pane):
    """Shared parameters and bundle for the vtk.js views."""

    axes = param.Dict(default={}, nested_refs=True, doc="""
        Axes in scene coordinates. Specify an `origin` and an `xticker`,
        `yticker` and `zticker` dict, each with a `ticks` array and optional
        `labels`. Set `digits` for generated labels, `fontsize` in pixels,
        `show_grid`, `grid_opacity` and `axes_opacity` on the axes dict.""")

    camera = param.Dict(nested_refs=True, doc="""
        Camera state, updated when the user finishes interacting with the scene.""")

    color_mappers: list[t.Any] = param.List(nested_refs=True, doc="""
        Color mappers used to draw the scene's colorbars.""")  # type: ignore[assignment]

    interactive_orientation_widget = param.Boolean(default=True, constant=True, doc="""
        Allow clicks on the orientation widget to align the camera with an axis.""")

    orientation_widget = param.Boolean(default=False, doc="""
        Show the orientation widget in the lower right corner.""")

    _esm_shared = {"vtk_base": MODELS_PATH / "vtk_base.js"}

    _importmap = {
        "imports": {
            "@kitware/vtk.js/": f"https://esm.sh/@kitware/vtk.js@{VTK_JS_VERSION}/",
        }
    }

    _rename: t.ClassVar[Mapping[str, str | None]] = {'object': None}

    _updates = True

    __abstract = True

    @property
    def _synced_params(self) -> list[str]:
        # Private parameters carry the serialized scene to the frontend, so
        # unlike other panes they must be synced.
        ignored = {'name', 'default_layout', 'loading', 'background', 'object', *self._rename}
        return [p for p in self.param if p not in ignored]

    @property
    def _linkable_params(self) -> list[str]:
        return [p for p in super()._linkable_params if not p.startswith('_')]

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        props = super()._get_properties(doc)
        props['_data_aliases'] = [
            name for name in type(self)._esm_spec().data if name != 'name' and not name.startswith('_')
        ]
        sizing_mode = props.get('sizing_mode') or self.sizing_mode
        if props.get('width') is None and sizing_mode not in _STRETCH_WIDTH:
            props['width'] = 300
        if props.get('height') is None and sizing_mode not in _STRETCH_HEIGHT:
            props['height'] = 300
        return props

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        props = super()._process_param_change(params)
        if props.get('axes') is not None:
            props['axes'] = _to_json_compatible(props['axes'])
        if props.get('color_mappers') is not None:
            props['color_mappers'] = [_serialize_color_mapper(cm) for cm in props['color_mappers']]
        return props

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        raise NotImplementedError

    def _update_pane(self, *events) -> None:
        self._update()


class SyncHelpers:
    """Manage actors and the camera on a synchronized render window."""

    def make_ren_win(self):
        import vtk
        ren = vtk.vtkRenderer()
        ren_win = vtk.vtkRenderWindow()
        ren_win.AddRenderer(ren)
        return ren_win

    def set_background(self, r, g, b):
        self.get_renderer().SetBackground(r, g, b)
        self.synchronize()

    def add_actors(self, actors):
        """Add actors to the renderer. Call synchronize() to update the view."""
        for actor in actors:
            self.get_renderer().AddActor(actor)

    def remove_actors(self, actors):
        """Remove actors from the renderer. Call synchronize() to update the view."""
        for actor in actors:
            self.get_renderer().RemoveActor(actor)

    def remove_all_actors(self):
        self.remove_actors(self.actors)

    @property
    def vtk_camera(self):
        return self.get_renderer().GetActiveCamera()

    @vtk_camera.setter
    def vtk_camera(self, camera):
        self.get_renderer().SetActiveCamera(camera)

    @property
    def actors(self):
        return list(self.get_renderer().GetActors())

    @abstractmethod
    def synchronize(self):
        """Send the current render window state to the browser."""

    @abstractmethod
    def reset_camera(self):
        """Fit the camera to the visible actors."""


class VTK:
    """
    The VTK pane renders a VTK scene inside a panel, making it possible to
    interact with complex geometries in 3D.

    :Example:

    >>> from panel.pane import VTK
    >>> VTK(some_vtk_object, width=500, height=500)

    This is a Class factory and allows to switch between VTKJS,
    VTKRenderWindow, and VTKRenderWindowSynchronized pane as a function of the
    object type and when the serialisation of the vtkRenderWindow occurs.

    Once a pane is returned by this class (inst = VTK(object)), one can
    use pn.help(inst) to see parameters available for the current pane
    """

    def __new__(self, obj, **params):
        if BaseVTKRenderWindow.applies(obj):
            if VTKRenderWindow.applies(obj, **params):
                return VTKRenderWindow(obj, **params)
            else:
                if params.get('interactive_orientation_widget', False):
                    param.main.param.warning("""Setting interactive_orientation_widget=True will break synchronization capabilities of the pane""")
                return VTKRenderWindowSynchronized(obj, **params)
        elif VTKJS.applies(obj):
            return VTKJS(obj, **params)

    @staticmethod
    def import_scene(filename, synchronizable=True):
        from .synchronizable_deserializer import import_synch_file
        if synchronizable:
            return VTKRenderWindowSynchronized(
                import_synch_file(filename=filename),
                serialize_on_instantiation=False
            )
        else:
            return VTKRenderWindow(
                import_synch_file(filename=filename),
                serialize_on_instantiation=True
            )


class BaseVTKRenderWindow(AbstractVTK):

    enable_keybindings = param.Boolean(default=False, doc="""
        Enable vtk.js keyboard shortcuts while the pointer is over the pane.
        Notebook shortcuts may take precedence.""")

    serialize_all_data_arrays = param.Boolean(default=False, constant=True, doc="""
        Include all point, cell and field data arrays instead of just those
        required to render the scene. This increases the transfer size but
        makes the other arrays available to JavaScript callbacks.""")

    serialize_on_instantiation = param.Boolean(default=False, constant=True, doc="""
        Capture a snapshot when VTK constructs the pane. Otherwise the pane
        serializes the scene on display and supports synchronize().""")

    _annotations = param.List(default=[], doc="Corner annotations in the scene.")

    _arrays = param.Dict(default={}, doc="Data arrays referenced by the scene, keyed by hash.")

    _one_time_reset = param.Boolean(default=False, doc="""
        Toggled to make the frontend reapply one time updates, e.g. the camera.""")

    _scene = param.Dict(default={}, doc="The serialized vtk.js scene.")

    _applies_kw = True

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'serialize_on_instantiation': None, 'serialize_all_data_arrays': None
    }

    __abstract = True

    def __init__(self, object, **params):
        self._debug_serializer = params.pop('debug_serializer', False)
        super().__init__(object=object, **params)
        from . import synchronizable_serializer as rws
        rws.initializeSerializers()

    @classmethod
    def applies(cls, object, **kwargs):
        if 'vtk' not in sys.modules and 'vtkmodules' not in sys.modules:
            return False
        else:
            import vtk
            return isinstance(object, vtk.vtkRenderWindow)

    def get_renderer(self):
        """
        Get the vtk Renderer associated to this pane
        """
        return list(self.object.GetRenderers())[0]

    def _vtklut2bkcmap(self, lut, name):
        table = lut.GetTable()
        low, high = lut.GetTableRange()
        rgba = np.frombuffer(memoryview(table), dtype=np.uint8).reshape((-1, 4))
        palette = [f"#{r:02x}{g:02x}{b:02x}" for r, g, b in rgba[:, :3]]
        return LinearColorMapper(low=low, high=high, name=name, palette=palette)

    def get_color_mappers(self, infer=False):
        if not infer:
            cmaps = []
            for view_prop in self.get_renderer().GetViewProps():
                if view_prop.IsA('vtkScalarBarActor'):
                    name = view_prop.GetTitle()
                    lut = view_prop.GetLookupTable()
                    cmaps.append(self._vtklut2bkcmap(lut, name))
        else:
            infered_cmaps = {}
            for actor in self.get_renderer().GetActors():
                mapper = actor.GetMapper()
                cmap_name = mapper.GetArrayName()
                if cmap_name and cmap_name not in infered_cmaps:
                    lut = mapper.GetLookupTable()
                    infered_cmaps[cmap_name] = self._vtklut2bkcmap(lut, cmap_name)
            cmaps = infered_cmaps.values()
        return cmaps

    @param.depends('color_mappers')
    def _construct_colorbars(self, color_mappers=None):
        if not color_mappers:
            color_mappers = self.color_mappers
        cbs = []
        for color_mapper in color_mappers:
            ticks = np.linspace(color_mapper.low, color_mapper.high, 5)
            cbs.append(ColorBar(
                color_mapper=color_mapper,
                title=color_mapper.name,
                ticker=FixedTicker(ticks=ticks),
                label_standoff=5, background_fill_alpha=0, orientation='horizontal', location=(0, 0)
            ))
        plot = Plot(toolbar_location=None, frame_height=0, sizing_mode='stretch_width',
                    outline_line_width=0)
        for cb in cbs:
            plot.add_layout(cb, 'below')
        return plot

    def construct_colorbars(self, infer=True):
        if infer:
            color_mappers = self.get_color_mappers(infer=True)
            model = self._construct_colorbars(color_mappers)
            return Bokeh(model)
        else:
            return ParamMethod(self._construct_colorbars)

    def export_scene(self, filename='vtk_scene', all_data_arrays=False):
        if '.' not in filename:
            filename += '.synch'
        from . import synchronizable_serializer as rws
        context = rws.SynchronizationContext(serialize_all_data_arrays=all_data_arrays, debug=self._debug_serializer)
        scene, arrays, annotations = self._serialize_ren_win(self.object, context)

        with zipfile.ZipFile(filename, mode='w') as zf:
            zf.writestr('index.json', json.dumps(scene))
            for name, data in arrays.items():
                zf.writestr(f'data/{name}', data, zipfile.ZIP_DEFLATED)
            zf.writestr('annotations.json', json.dumps(annotations))
        return filename

    def _update_color_mappers(self):
        color_mappers = self.get_color_mappers()
        if self.color_mappers != color_mappers:
            self.color_mappers = color_mappers

    def _serialize_ren_win(self, ren_win, context):
        from . import synchronizable_serializer as rws
        ren_win.OffScreenRenderingOn()
        ren_win.Modified()
        ren_win.Render()
        # Server callbacks may run on a different thread than the previous
        # render, and an OpenGL context can only be current on one thread.
        ren_win.ReleaseCurrent()
        scene = rws.serializeInstance(None, ren_win, context.getReferenceId(ren_win), context, 0)
        scene['properties']['numberOfLayers'] = 2  # The orientation widget uses the second layer.
        context.checkForArraysToRelease()
        arrays = {
            name: context.getCachedDataArray(name, binary=True, compression=False)
            for name in context.dataArrayCache
        }
        annotations = context.getAnnotations()
        return scene, arrays, annotations

    def _new_context(self, id_root=None):
        from . import synchronizable_serializer as rws
        return rws.SynchronizationContext(
            id_root=id_root or make_globally_unique_id(),
            serialize_all_data_arrays=self.serialize_all_data_arrays,
            debug=self._debug_serializer
        )


class VTKRenderWindow(BaseVTKRenderWindow):
    """
    VTK panes allow rendering vtkRenderWindow objects.
    Capture the scene of the vtkRenderWindow passed at instantiation
    To update the display a new vtkRenderWindow must be passed as object
    """

    _bundle = VTK_BUNDLE
    _esm = MODELS_PATH / "vtksynchronized.js"

    @classmethod
    def applies(cls, object, **kwargs):
        serialize_on_instantiation = kwargs.get('serialize_on_instantiation', False)
        return (super().applies(object, **kwargs) and
                serialize_on_instantiation)

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        if object is not None:
            self.color_mappers = self.get_color_mappers()
            self._update()

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        if self.object is None:
            return
        scene, arrays, annotations = self._serialize_ren_win(self.object, self._new_context())
        self.param.update(_scene=scene, _arrays=arrays, _annotations=annotations)


class VTKRenderWindowSynchronized(BaseVTKRenderWindow, SyncHelpers):
    """
    Synchronize a Python vtkRenderWindow with the scene rendered in vtk.js.
    """

    interactive_orientation_widget = param.Boolean(default=False, constant=True, doc="""
        Allow clicks on the orientation widget to align the camera with an axis.
        Disabled by default because this can interfere with synchronization.""")

    _bundle = VTK_BUNDLE
    _esm = MODELS_PATH / "vtksynchronized.js"

    @classmethod
    def applies(cls, object, **kwargs):
        serialize_on_instantiation = kwargs.get('serialize_on_instantiation', False)
        return super().applies(object, **kwargs) and not serialize_on_instantiation

    def __init__(self, object=None, **params):
        if object is None:
            object = self.make_ren_win()
        self._context = None
        super().__init__(object=object, **params)

    def _get_properties(self, doc: Document | None) -> dict[str, t.Any]:
        self._update_color_mappers()
        if not self._models:
            # synchronize() may have run before the first view existed.
            self._context = self._new_context()
            self._update()
            return super()._get_properties(doc)

        # New views need the same IDs but must not consume pending changes for other views.
        context = self._new_context(id_root=self._context.idRoot)
        scene, arrays, annotations = self._serialize_ren_win(self.object, context)
        props = super()._get_properties(doc)
        props['data'].update(_scene=scene, _arrays=arrays, _annotations=annotations)
        return props

    def _cleanup(self, root: Model | None = None) -> None:
        super()._cleanup(root)
        if not self._models:
            self._context = None

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        if self._context is None:
            self._context = self._new_context()
        scene, arrays, annotations = self._serialize_ren_win(self.object, self._context)
        self.param.update(_scene=scene, _arrays=arrays, _annotations=annotations)

    def synchronize(self):
        self.param.trigger('object')

    def link_camera(self, other):
        """
        Associate the camera of an other VTKSynchronized pane to this renderer
        """
        if not isinstance(other, VTKRenderWindowSynchronized):
            raise TypeError('Only instance of VTKRenderWindow class can be linked')
        else:
            self.vtk_camera = other.vtk_camera

    def reset_camera(self):
        self.get_renderer().ResetCamera()
        self._one_time_reset = not self._one_time_reset

    def unlink_camera(self):
        """
        Create a fresh vtkCamera instance and set it to the renderer
        """
        import vtk
        old_camera = self.vtk_camera
        new_camera = vtk.vtkCamera()
        self.vtk_camera = new_camera
        exclude_properties = [
            'mtime',
            'projectionMatrix',
            'viewMatrix',
            'physicalTranslation',
            'physicalScale',
            'physicalViewUp',
            'physicalViewNorth',
            'remoteId',
        ]
        if self.camera is not None:
            for k, v in self.camera.items():
                if k not in exclude_properties:
                    if isinstance(v, list):
                        getattr(new_camera, 'Set' + k[0].capitalize() + k[1:])(*v)
                    else:
                        getattr(new_camera, 'Set' + k[0].capitalize() + k[1:])(v)
        else:
            new_camera.DeepCopy(old_camera)


class VTKVolume(AbstractVTK):
    """
    The `VTKVolume` pane renders 3d volumetric data defined on regular grids.
    It accepts a 3D NumPy array or vtkImageData.

    :Example:

    >>> from panel.pane import VTKVolume
    >>> VTKVolume(
    ...    data_matrix, spacing=(3,2,1), interpolation='nearest',
    ...    edge_gradient=0, sampling=0,
    ...    sizing_mode='stretch_width', height=400,
    ... )
    """

    ambient = param.Number(default=0.2, step=1e-2, doc="""
        Strength of the ambient light, independent of surface orientation.""")

    controller_expanded = param.Boolean(default=True, doc="""
        Expand the volume controller to show its settings.""")

    colormap: str = param.Selector(
        default='erdc_rainbow_bright', objects=PRESET_CMAPS, doc="""
        Colormap used to map voxel values to colors.""")  # type: ignore[assignment]

    diffuse = param.Number(default=0.7, step=1e-2, doc="""
        Strength of diffuse reflection, which depends on the light direction and surface normal.""")

    display_volume = param.Boolean(default=True, doc="""
        Show the volume using ray casting.""")

    display_slices = param.Boolean(default=False, doc="""
        Show three orthogonal slices at slice_i, slice_j and slice_k.""")

    edge_gradient = param.Number(default=0.4, bounds=(0, 1), step=1e-2, doc="""
        Adjust opacity based on the gradient between voxels.""")

    interpolation: t.Literal['fast_linear', 'linear', 'nearest'] = param.Selector(
        default='fast_linear', objects=['fast_linear','linear','nearest'], doc="""
        interpolation type for sampling a volume. `nearest`
        interpolation will snap to the closest voxel, `linear` will
        perform trilinear interpolation to compute a scalar value from
        surrounding voxels.  `fast_linear` under WebGL 1 will perform
        bilinear interpolation on X and Y but use nearest for Z. This
        is slightly faster than full linear at the cost of no Z axis
        linear interpolation.""")  # type: ignore[assignment]

    mapper = param.Dict(doc="""
        Lookup table reported by the volume controller, with low, high and palette keys.""")

    max_data_size = param.Number(default=(256 ** 3) * 2 / 1e6, doc="""
        Maximum array size in MB before subsampling.""")

    nan_opacity = param.Number(default=1., bounds=(0., 1.), doc="""
        Opacity of NaN values in slices.""")

    origin = param.Tuple(default=None, length=3, allow_None=True, doc="""
        Volume origin in scene coordinates. For arrays, None uses half the
        rendered dimensions. vtkImageData supplies its own origin.""")

    render_background = param.Color(default='#52576e', doc="""
        Background color of the 3D view as a hexadecimal string.""")

    rescale = param.Boolean(default=False, doc="""
        Scale the colormap to the range of nontransparent voxels instead of the full data range.""")

    shadow = param.Boolean(default=True, doc="""
        Apply lighting and shading to the volume.""")

    sampling = param.Number(default=0.4, bounds=(0, 1), step=1e-2, doc="""
        Distance between ray samples. Lower values improve precision but take longer to render.""")

    spacing = param.Tuple(default=(1, 1, 1), length=3, doc="""
        Distance between adjacent voxels along each axis.""")

    specular = param.Number(default=0.3, step=1e-2, doc="""
        Strength of specular highlights.""")

    specular_power = param.Number(default=8., doc="""
        Higher values produce narrower specular highlights.""")

    slice_i = param.Integer(per_instance=True, doc="""
        Index of the slice perpendicular to the X axis.""")

    slice_j = param.Integer(per_instance=True, doc="""
        Index of the slice perpendicular to the Y axis.""")

    slice_k = param.Integer(per_instance=True, doc="""
        Index of the slice perpendicular to the Z axis.""")

    _volume_data = param.Dict(default=None, allow_None=True, doc="""
        The subsampled volume, base64 encoded, with its dimensions,
        spacing, origin and data range.""")

    _bundle = VTK_BUNDLE
    _esm = MODELS_PATH / "vtkvolume.js"

    _serializers: dict[type, t.Any] = {}

    _rename: t.ClassVar[Mapping[str, str | None]] = {'max_data_size': None, 'spacing': None, 'origin': None}

    def __init__(self, object=None, **params):
        super().__init__(object=object, **params)
        self._sub_spacing = self.spacing
        self._update()

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        if ((isinstance(object, np.ndarray) and object.ndim == 3) or
            isinstance(object, tuple(cls._serializers))):
            return True
        elif 'vtk' not in sys.modules and 'vtkmodules' not in sys.modules:
            return False
        else:
            import vtk
            return isinstance(object, vtk.vtkImageData)

    def _get_object_dimensions(self):
        if isinstance(self.object, np.ndarray):
            return self.object.shape
        else:
            return self.object.GetDimensions()

    def _rescale_slices(self, values, *, to_browser):
        if self.object is None:
            return values
        for index, name in enumerate(_SLICE_PARAMS):
            if name in values:
                original = self._original_dimensions[index]
                rendered = self._subsample_dimensions[index]
                source, target = (original, rendered) if to_browser else (rendered, original)
                values[name] = int(np.round(values[name] * target / source))
        return values

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        return self._rescale_slices(super()._process_param_change(params), to_browser=True)

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        return self._rescale_slices(super()._process_property_change(props), to_browser=False)

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        volume_data = self._get_volume_data()
        if volume_data is not None:
            self._original_dimensions = self._get_object_dimensions()
            self._subsample_dimensions = volume_data['dims']
            for name, size in zip(_SLICE_PARAMS, self._original_dimensions):
                self.param[name].bounds = (0, size - 1)
                setattr(self, name, (size - 1) // 2)
        self._volume_data = volume_data

    @classmethod
    def register_serializer(cls, class_type, serializer):
        """
        Register a serializer for a given type of class.
        A serializer is a function which take an instance of `class_type`
        (like a vtk.vtkImageData) as input and return a numpy array of the data
        """
        cls._serializers.update({class_type: serializer})

    def _volume_from_array(self, sub_array):
        return dict(
            buffer=base64.b64encode(sub_array.ravel(order='F')).decode('ascii'),
            dims=list(sub_array.shape),
            spacing=list(self._sub_spacing),
            origin=None if self.origin is None else list(self.origin),
            data_range=(np.nanmin(sub_array).item(), np.nanmax(sub_array).item()),
            dtype=sub_array.dtype.name
        )

    def _get_volume_data(self):
        if self.object is None:
            return None
        elif isinstance(self.object, np.ndarray):
            return self._volume_from_array(self._subsample_array(self.object))
        else:
            available_serializer = [v for k, v in VTKVolume._serializers.items() if isinstance(self.object, k)]
            if not available_serializer:
                import vtk

                from vtk.util import numpy_support

                def volume_serializer(inst):
                    imageData = inst.object
                    array = numpy_support.vtk_to_numpy(imageData.GetPointData().GetScalars())
                    dims = imageData.GetDimensions()
                    inst.spacing = imageData.GetSpacing()
                    inst.origin = imageData.GetOrigin()
                    return inst._volume_from_array(inst._subsample_array(array.reshape(dims, order='F')))

                VTKVolume.register_serializer(vtk.vtkImageData, volume_serializer)
                serializer = volume_serializer
            else:
                serializer = available_serializer[0]
            return serializer(self)

    def _subsample_array(self, array):
        original_shape = array.shape
        spacing = self.spacing
        extent = tuple((o_s - 1) * s for o_s, s in zip(original_shape, spacing))
        dim_ratio = np.cbrt((array.nbytes / 1e6) / self.max_data_size)
        max_shape = tuple(int(o_s / dim_ratio) for o_s in original_shape)
        downscale_factor = [max(o_s, m_s) / m_s for m_s, o_s in zip(max_shape, original_shape)]

        if any(d_f > 1 for d_f in downscale_factor):
            try:
                from scipy.ndimage import zoom
                sub_array = zoom(array, zoom=[1 / d_f for d_f in downscale_factor], order=0, mode="nearest")
            except ImportError:
                sub_array = array[::int(np.ceil(downscale_factor[0])),
                                  ::int(np.ceil(downscale_factor[1])),
                                  ::int(np.ceil(downscale_factor[2]))]
            self._sub_spacing = tuple(e / (s - 1) for e, s in zip(extent, sub_array.shape))
        else:
            sub_array = array
            self._sub_spacing = self.spacing
        return sub_array


class VTKJS(AbstractVTK):
    """
    Render a .vtkjs scene from a local path, a binary stream or an HTTP(S) URL.

    :Example:

    >>> from panel.pane import VTK
    >>> VTK(
    ...    'https://raw.githubusercontent.com/Kitware/vtk-js/master/Data/StanfordDragon.vtkjs',
    ...     sizing_mode='stretch_width', height=400, enable_keybindings=True,
    ...     orientation_widget=True
    ... )
    """

    enable_keybindings = param.Boolean(default=False, doc="""
        Enable vtk.js keyboard shortcuts while the pointer is over the pane.
        Notebook shortcuts may take precedence.""")

    _data = param.Bytes(default=None, allow_None=True, doc="""
        The contents of the .vtkjs file, when it is not loaded from a URL.""")

    _data_url = param.String(default=None, allow_None=True, doc="""
        The URL the frontend loads the .vtkjs file from.""")

    _bundle = VTK_BUNDLE
    _esm = MODELS_PATH / "vtkjs.js"

    _location_unsyncable_params: t.ClassVar[frozenset[str]] = frozenset({'object'})

    def __init__(self, object=None, **params):
        self._vtkjs = None
        self._vtkjs_loaded = False
        super().__init__(object=object, **params)

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        try:
            path, url = _vtkjs_source(object)
        except ValueError:
            return None
        return True if (path or url) else None

    def _get_vtkjs(self, fetch=True):
        data_path, data_url = _vtkjs_source(self.object)
        if isinstance(self.object, str) and not (data_path or data_url):
            raise ValueError(f'VTKJS expects a path or http(s) URL ending in .vtkjs, got {self.object!r}.')
        if self._vtkjs is None and self.object is not None:
            vtkjs = None
            if data_url and fetch:
                vtkjs = urlopen(data_url).read()
            elif data_path:
                with open(data_path, 'rb') as f:
                    vtkjs = f.read()
            elif hasattr(self.object, 'read'):
                vtkjs = self.object.read()
            self._vtkjs = vtkjs
        return data_url, self._vtkjs

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        if not self._vtkjs_loaded:
            self._update()
        return super()._get_model(doc, root, parent, comm)

    def _update(self, ref: str | None = None, model: Model | None = None) -> None:
        self._vtkjs = None
        self._vtkjs_loaded = False
        # The frontend fetches URLs itself, so the file is only read
        # server-side when it is a local path or file-like object.
        data_url, vtkjs = self._get_vtkjs(fetch=False)
        self.param.update(_data_url=data_url, _data=vtkjs)
        self._vtkjs_loaded = True

    def export_vtkjs(self, filename: str | t.IO ='vtk_panel.vtkjs'):
        """
        Exports current VTK data to .vtkjs file.

        Arguments
        ---------
        filename: str | IO
        """
        _, vtkjs = self._get_vtkjs()
        if hasattr(filename, 'write'):
            filename.write(vtkjs)
        else:
            with open(filename, 'wb') as f:
                f.write(vtkjs)
