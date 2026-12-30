"""
Miscellaneous widgets which do not fit into the other main categories.
"""
from __future__ import annotations

import os
import sys
import typing as t

from base64 import b64encode
from pathlib import Path

import param

from param.parameterized import eval_function_with_deps, iscoroutinefunction
from pyviz_comms import JupyterComm

from ..io.notebook import push
from ..io.resources import CDN_DIST
from ..io.state import state
from ..models import (
    FileDownload as _BkFileDownload, VideoStream as _BkVideoStream,
)
from ..util import lazy_load
from .base import Widget
from .button import (
    BUTTON_STYLES, BUTTON_TYPES, IconMixin,
    _merge_button_appearance_aliases_in_param_change,
    _normalize_button_appearance_constructor_params,
    _register_button_appearance_sync_watchers,
    _sync_button_appearance_aliases_post_init,
)
from .indicators import Progress  # noqa

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.model import Model


class VideoStream(Widget):
    """
    The `VideoStream` displays a video from a local stream (for example from a webcam) and allows
    accessing the streamed video data from Python.

    Reference: https://panel.holoviz.org/reference/widgets/VideoStream.html

    :Example:

    >>> VideoStream(label='Video Stream', timeout=100)
    """

    format: t.Literal['png', 'jpeg'] = param.Selector(
        default='png', objects=['png', 'jpeg'],
        doc="""
        The file format as which the video is returned.""")  # type: ignore[assignment, ty:invalid-assignment]

    paused = param.Boolean(default=False, doc="""
        Whether the video is currently paused""")

    timeout = param.Number(default=None, doc="""
        Interval between snapshots in millisecons""")

    value = param.String(default='', doc="""
        A base64 representation of the video stream snapshot.""")

    _widget_type: t.ClassVar[type[Model]] = _BkVideoStream

    _rename: t.ClassVar[Mapping[str, str | None]] = {'label': None}

    def snapshot(self):
        """
        Triggers a snapshot of the current VideoStream state to sync
        the widget value.
        """
        for ref, (m, _) in self._models.copy().items():
            m.snapshot = not m.snapshot
            (self, root, doc, comm) = state._views[ref]
            if comm and 'embedded' not in root.tags:
                push(doc, comm)


class FileDownload(IconMixin):
    """
    The `FileDownload` widget allows a user to download a file.

    It works either by sending the file data to the browser on initialization
    (`embed`=True), or when the button is clicked.

    Reference: https://panel.holoviz.org/reference/widgets/FileDownload.html

    :Example:

    >>> FileDownload(file='IntroductionToPanel.ipynb', filename='intro.ipynb')
    """

    auto = param.Boolean(default=True, doc="""
        Whether to download on the initial click or allow for
        right-click save as.""")

    button_type: t.Literal[
        'default', 'primary', 'success', 'warning', 'danger', 'light'
    ] = param.Selector(default='default', objects=BUTTON_TYPES, doc="""
        A button theme; should be one of 'default' (white), 'primary'
        (blue), 'success' (green), 'info' (yellow), 'light' (light),
        or 'danger' (red). The same value is exposed as ``color``.""")  # type: ignore[assignment, ty:invalid-assignment]

    button_style: t.Literal['solid', 'outline'] = param.Selector(
        default='solid', objects=BUTTON_STYLES, doc="""
        A button style to switch between 'solid', 'outline'. The same value is
        exposed as ``variant``.""")  # type: ignore[assignment, ty:invalid-assignment]

    color: t.Literal[
        'default', 'primary', 'success', 'warning', 'danger', 'light'
    ] = param.Selector(default='default', objects=BUTTON_TYPES, doc="""
        Semantic color of the button; alias for ``button_type``.""")  # type: ignore[assignment, ty:invalid-assignment]

    variant: t.Literal['solid', 'outline'] = param.Selector(
        default='solid', objects=BUTTON_STYLES, doc="""
        Visual variant of the button; alias for ``button_style`` ('solid' or
        'outline').""")  # type: ignore[assignment, ty:invalid-assignment]

    callback = param.Callable(default=None, allow_refs=False, doc="""
        A callable that returns the file path or file-like object.""")

    data = param.String(default=None, doc="""
        The data being transferred.""")

    embed = param.Boolean(default=False, doc="""
        Whether to embed the file on initialization.""")  # type: ignore[assignment, ty:invalid-assignment]

    file: str | os.PathLike | t.IO | None = param.Parameter(default=None, doc="""
        The file, Path, file-like object or file contents to transfer.  If
        the file is not pointing to a file on disk a filename must
        also be provided.""")  # type: ignore[assignment, ty:invalid-assignment]

    filename = param.String(default=None, doc="""
        A filename which will also be the default name when downloading
        the file.""")

    label = param.String(default="Download file", doc="""
        The label of the download button""")

    description = param.String(default=None, doc="""
        An HTML string describing the function of this component.""")

    _clicks = param.Integer(default=0, doc="Internal counter for button clicks.")

    _file_bytes = param.Tuple(default=None, length=2)

    _transfers = param.Integer(default=0)

    # Declared by each class whose model reads _file_bytes. It is deliberately
    # not inherited: a subclass with its own frontend may only read data.
    _supports_bytes: t.ClassVar[bool] = True

    _location_unsyncable_params: t.ClassVar[frozenset[str]] = frozenset({
        'file', 'embed', 'callback', 'data', '_clicks', '_transfers'
    })

    _mime_types = {
        'application': {
            'pdf': 'pdf', 'zip': 'zip'
        },
        'audio': {
            'mp3': 'mp3', 'ogg': 'ogg', 'wav': 'wav', 'webm': 'webm'
        },
        'image': {
            'apng': 'apng', 'bmp': 'bmp', 'gif': 'gif', 'ico': 'x-icon',
            'cur': 'x-icon', 'jpg': 'jpeg', 'jpeg': 'jpeg',  'png': 'png',
            'svg': 'svg+xml', 'tif': 'tiff', 'tiff': 'tiff', 'webp': 'webp'
        },
        'text': {
            'css': 'css', 'csv': 'plain;charset=UTF-8', 'js': 'javascript',
            'html': 'html', 'txt': 'plain;charset=UTF-8'
        },
        'video': {
            'mp4': 'mp4', 'ogg': 'ogg', 'webm': 'webm'
        }
    }

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        **IconMixin._rename,
        '_clicks': 'clicks',
        'button_style': None,
        'callback': None,
        'color': None,
        'file': None,
        'label': 'label',
        'variant': None,
        'value': None
    }

    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/button.css']

    _widget_type: t.ClassVar[type[Model]] = _BkFileDownload

    def __init__(self, file=None, **params):
        self._default_filename = False
        self._default_label = 'label' not in params
        self._synced = False
        _normalize_button_appearance_constructor_params(params)
        super().__init__(file=file, **params)
        _register_button_appearance_sync_watchers(self)
        _sync_button_appearance_aliases_post_init(self)
        if self.embed:
            self._transfer()
        self._update_label()
        if "filename" not in params:
            self._update_filename()

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        # Neither is sent by the frontend model; both are only ever set from Python.
        props = dict(props)
        props.pop('embed', None)
        props.pop('disabled', None)
        return super()._process_property_change(props)

    def _process_param_change(self, params):
        params = dict(params)
        _merge_button_appearance_aliases_in_param_change(params)
        if 'button_style' in params or 'css_classes' in params:
            params['css_classes'] = [
                params.pop('button_style', self.button_style)
            ] + params.get('css_classes', self.css_classes)
        return super()._process_param_change(params)

    def _clone_params(self, overrides):
        params = super()._clone_params(overrides)
        if self._default_filename and self._is_file_path:
            params.pop('filename', None)
        if self._default_label:
            params.pop('label', None)
        else:
            params['label'] = self.label
        return params

    @param.depends('label', watch=True)
    def _update_default(self):
        self._default_label = False

    @param.depends('filename', watch=True)
    def _update_default_filename(self):
        self._default_filename = False

    @property
    def _is_file_path(self) -> bool:
        return isinstance(self.file, (str, os.PathLike))

    @property
    def _file_path(self) -> Path | None:
        if isinstance(self.file, (str, os.PathLike)):
            return Path(self.file)
        return None

    @param.depends('file', watch=True)
    def _update_filename(self):
        if self._is_file_path:
            self.filename = self._file_path.name
            self._default_filename = True

    @param.depends('auto', 'file', 'filename', watch=True)
    def _update_label(self):
        label = 'Download' if self._synced or self.auto else 'Transfer'
        if self._default_label:
            if self.file is None and self.callback is None:
                label = 'No file set'
            else:
                try:
                    filename = self.filename or self._file_path.name
                except (TypeError, AttributeError):
                    raise ValueError('Must provide filename if file-like '
                                     'object is provided.') from None
                label = f'{label} {filename}'
            self.label = label
            self._default_label = True

    @param.depends('embed', 'file', 'callback', watch=True)
    def _update_embed(self):
        if self.embed:
            self._transfer()

    def _sync_data(self, fileobj):
        filename = self.filename
        data: bytes | str
        if isinstance(fileobj, (str, os.PathLike)):
            fileobj = Path(fileobj)
            if not fileobj.exists():
                raise FileNotFoundError(f'File "{fileobj}" not found.')
            with open(fileobj, 'rb') as f:
                if (
                    type(self).__dict__.get('_supports_bytes', False)
                    and state._is_pyodide
                    and 'pyodide_kernel' not in sys.modules
                    and not self.embed
                ):
                    data = f.read()
                else:
                    data = b64encode(f.read()).decode("utf-8")
            if filename is None:
                filename = fileobj.name
        elif hasattr(fileobj, 'read'):
            if hasattr(fileobj, 'seek'):
                fileobj.seek(0)
            bdata = fileobj.read()
            if not isinstance(bdata, bytes):
                bdata = bdata.encode("utf-8")
            data = b64encode(bdata).decode("utf-8")
            if filename is None:
                raise ValueError('Must provide filename if file-like '
                                 'object is provided.')
        else:
            raise ValueError(f'Cannot transfer unknown object of type {type(fileobj).__name__}')

        ext = filename.split('.')[-1]
        stype, mtype = None, None
        for mime_type, subtypes in self._mime_types.items():
            if ext in subtypes:
                mtype = mime_type
                stype = subtypes[ext]
                break
        if stype is None:
            mime = 'application/octet-stream'
        else:
            mime = f'{mtype}/{stype}'

        self._synced = True
        if isinstance(data, bytes):
            self.param.update(data=None, _file_bytes=(data, mime.partition(';')[0]), filename=filename)
        else:
            self.param.update(data=f"data:{mime};base64,{data}", _file_bytes=None, filename=filename)
        self._update_label()
        self._transfers += 1

    async def _async_sync_data(self):
        fileobj = await eval_function_with_deps(self.callback)
        self._sync_data(fileobj)

    @param.depends('_clicks', watch=True)
    def _on_click(self):
        if not self.disabled:
            self._transfer()

    def _transfer(self):
        if self.file is None and self.callback is None:
            if self.embed:
                raise ValueError('Must provide a file or a callback '
                                 'if it is to be embedded.')
            return

        if self.callback is None:
            fileobj = self.file
        else:
            if iscoroutinefunction(self.callback):
                state.execute(self._async_sync_data)
                return
            else:
                fileobj = eval_function_with_deps(self.callback)
        self._sync_data(fileobj)



class JSONEditor(Widget):
    """
    The `JSONEditor` provides a visual editor for JSON-serializable
    datastructures, e.g. Python dictionaries and lists, with functionality for
    different editing modes, inserting objects and validation using JSON
    Schema.

    Reference: https://panel.holoviz.org/reference/widgets/JSONEditor.html

    :Example:

    >>> JSONEditor(value={
    ...     'dict'  : {'key': 'value'},
    ...     'float' : 3.14,
    ...     'int'   : 1,
    ...     'list'  : [1, 2, 3],
    ...     'string': 'A string',
    ... }, mode='code')
    """

    menu = param.Boolean(default=True, doc="""
        Adds main menu bar - Contains format, sort, transform, search
        etc. functionality. true by default. Applicable in all types
        of mode.""")

    mode: t.Literal[
        "tree", "view", "form", "text", "preview"
    ] = param.Selector(default='tree', objects=[
        "tree", "view", "form", "text", "preview"], doc="""
        Sets the editor mode. In 'view' mode, the data and
        datastructure is read-only. In 'form' mode, only the value can
        be changed, the data structure is read-only. Mode 'code'
        requires the Ace editor to be loaded on the page. Mode 'text'
        shows the data as plain text. The 'preview' mode can handle
        large JSON documents up to 500 MiB. It shows a preview of the
        data, and allows to transform, sort, filter, format, or
        compact the data.""")  # type: ignore[assignment, ty:invalid-assignment]

    search = param.Boolean(default=True, doc="""
        Enables a search box in the upper right corner of the
        JSONEditor. true by default. Only applicable when mode is
        'tree', 'view', or 'form'.""")

    selection: list[str] = param.List(default=[], item_type=str, doc="""
        Current selection.""")  # type: ignore[assignment, ty:invalid-assignment]

    schema = param.Dict(default=None, doc="""
        Validate the JSON object against a JSON schema. A JSON schema
        describes the structure that a JSON object must have, like
        required properties or the type that a value must have.

        See http://json-schema.org/ for more information.""")

    templates: list[dict[str, t.Any]] = param.List(item_type=dict, doc="""
        Array of templates that will appear in the context menu, Each
        template is a json object precreated that can be added as a
        object value to any node in your document.""")  # type: ignore[assignment, ty:invalid-assignment]

    value = param.Parameter(default={}, doc="""
        JSON data to be edited.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'label': None, 'value': 'data'
    }

    def _get_model(self, doc, root=None, parent=None, comm=None):
        JSONEditor._widget_type = lazy_load(
            "panel.models.jsoneditor", "JSONEditor", isinstance(comm, JupyterComm)
        )
        model = super()._get_model(doc, root, parent, comm)
        self._register_events('json_edit', model=model, doc=doc, comm=comm)
        return model

    def _process_event(self, event) -> None:
        if event.event_name == 'json_edit':
            self.value  = event.data
