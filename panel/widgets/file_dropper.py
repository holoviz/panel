from __future__ import annotations

import typing as t

from base64 import b64decode
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

import param

from ..config import config
from ..custom import _BundledJSComponent
from ..io.resources import CDN_DIST, DIST_DIR
from ..io.state import state
from .base import Widget

FILEPOND_PACKAGES = {
    'filepond': '4.32.16',
    'filepond-plugin-file-validate-size': '2.2.8',
    'filepond-plugin-file-validate-type': '1.2.9',
    'filepond-plugin-image-preview': '4.6.12',
    'filepond-plugin-pdf-preview': '1.0.4',
}
_CSS_PACKAGES = ('filepond', 'filepond-plugin-image-preview', 'filepond-plugin-pdf-preview')
_SIZE_PATTERN = r'(?i)^\s*[0-9]+\s*(?:KB|MB|B)?\s*$'


def _size_limit(size: str) -> int:
    size = size.strip().upper()
    for unit, factor in (('MB', 1_000_000), ('KB', 1000), ('B', 1)):
        if size.endswith(unit):
            return int(size.removesuffix(unit)) * factor
    return int(size)


@dataclass
class _Upload:
    name: str
    mime: str
    total: int
    document: t.Any = field(default_factory=lambda: state.curdoc)
    buffer: BytesIO = field(default_factory=BytesIO)
    next_chunk: int = 1


class FileDropper(_BundledJSComponent, Widget):
    """
    The `FileDropper` allows the user to upload one or more files to the server.

    Unlike `FileInput`, `FileDropper` uploads large files in chunks and
    can preview images and PDFs. It stores the contents in a dictionary
    keyed by filename.

    Reference: https://panel.holoviz.org/reference/widgets/FileDropper.html

    :Example:

    >>> FileDropper(accepted_filetypes=['image/*'], multiple=True)
    """

    accepted_filetypes: list[str] = param.List(default=[], item_type=str, doc="""
        List of accepted file types. Can be mime types, file extensions
        or wildcards. For instance ['image/*'] will accept all images.
        ['.png', 'image/jpeg'] will only accept PNGs and JPEGs.""")  # type: ignore[assignment, ty:invalid-assignment]

    chunk_size = param.Integer(default=10_000_000, bounds=(1, None), doc="""
        Size in bytes per chunk transferred across the WebSocket.""")

    layout: t.Literal["circle", "compact", "integrated"] | None = param.Selector(
        default=None, objects=["circle", "compact", "integrated"], doc="""
        Compact mode removes padding. Integrated mode renders FilePond as part
        of a bigger element. Circle mode keeps FilePond's per-file action
        buttons and upload progress indicator inside the circular drop
        area.""")  # type: ignore[assignment, ty:invalid-assignment]

    max_file_size = param.String(default=None, regex=_SIZE_PATTERN, doc="""
        Maximum size of a file as a string with units given in KB or MB,
        e.g. 5MB or 750KB.""")

    max_files = param.Integer(default=None, doc="""
        Maximum number of files that can be uploaded if multiple=True.""")

    max_total_file_size = param.String(default=None, regex=_SIZE_PATTERN, doc="""
        Maximum size of all uploaded files, as a string with units given
        in KB or MB, e.g. 5MB or 750KB.""")

    mime_type = param.Dict(default={}, doc="""
        A dictionary containing the mimetypes for each of the uploaded
        files indexed by their filename.""")

    multiple = param.Boolean(default=False, doc="""
        Whether to allow uploading multiple files.""")

    name = param.String(default='', constant=False, doc="""
        Alias for label.""")

    previews = param.ListSelector(default=["image", "pdf"],
        objects=["image", "pdf"], doc="""
        List of previews to enable in the FileDropper.
        The following previews are available:
        - image: Adds support for image previews.
        - pdf: Adds support for PDF previews.""")

    value = param.Dict(default={}, doc="""
        A dictionary containing the uploaded file(s) as bytes or string
        objects indexed by the filename. Files that have a text/* mimetype
        will automatically be decoded as utf-8.""")

    width = param.Integer(default=300, allow_None=True, doc="""
      Width of this component. If sizing_mode is set to stretch
      or scale mode this will merely be used as a suggestion.""")

    _bundle = DIST_DIR / 'filedropper.bundle.js'
    _esm = Path(__file__).with_suffix('.js')
    _esm_css = tuple(f'{pkg}/dist/{pkg}.css' for pkg in _CSS_PACKAGES)
    _importmap = {'imports': {
        pkg: f'https://esm.sh/{pkg}@{version}' for pkg, version in FILEPOND_PACKAGES.items()
    }}
    _model_props = ('disabled', 'width')
    _rename = {'value': None}
    _stylesheets: t.ClassVar[list[str]] = [f'{CDN_DIST}css/filedropper.css']

    def __init__(self, **params):
        super().__init__(**params)
        self._uploads: dict[str, _Upload] = {}
        self._files: dict[str, tuple[str, int]] = {}
        self._upload_queues = {}
        self._internal_callbacks.append(self.param.watch(self._reset_files, 'value', onlychanged=False))

    @property
    def _linked_properties(self):
        # Browser changes must not raise server limits or enable a disabled widget.
        return ('accepted_filetypes', 'layout', 'previews', 'title')

    def _get_properties(self, doc):
        props = super()._get_properties(doc)
        props['data'].title = props.pop('title', '')
        props['_data_aliases'] = [
            'accepted_filetypes', 'chunk_size', 'layout', 'max_file_size',
            'max_files', 'max_total_file_size', 'mime_type', 'multiple', 'previews', 'title',
        ]
        if not self._bundle_path:
            props['css_bundle'] = '\n'.join(
                f'@import url("{config.npm_cdn}/{pkg}@{FILEPOND_PACKAGES[pkg]}/dist/{pkg}.css");'
                for pkg in _CSS_PACKAGES
            )
        return props

    def _event_queues(self, event):
        return self._upload_queues

    def _cleanup(self, root=None):
        super()._cleanup(root)
        docs = {model.document for model, _ in self._models.values()}
        self._uploads = {k: v for k, v in self._uploads.items() if v.document in docs}

    def _reset_files(self, event):
        if event.type == 'triggered':
            return
        self._files.clear()
        if not event.new:
            self._uploads.clear()
            self.mime_type = {}
            self._send_msg({'clear': True})

    def _handle_msg(self, data):
        if not isinstance(data, dict) or not isinstance(uid := data.get('id'), str):
            return
        if data.get('remove'):
            self._uploads.pop(uid, None)
            if self.disabled:
                return
            name = data.get('name')
            if isinstance(name, str) and name in self._files and self._files[name][0] == uid:
                del self._files[name]
                self.mime_type.pop(name, None)
                self.value.pop(name, None)
                self.param.trigger('mime_type', 'value')
            return

        error = self._receive_chunk(uid, data)
        if error:
            self._uploads.pop(uid, None)
        self._send_msg({'id': uid, 'error': error})

    def _receive_chunk(self, uid, data):
        chunk, total = data.get('chunk'), data.get('total_chunks')
        name, mime, payload = data.get('name'), data.get('type'), data.get('data')
        if isinstance(payload, str):
            try:
                payload = b64decode(payload, validate=True)
            except ValueError:
                return 'Upload failed.'
        if (
            self.disabled or not isinstance(name, str) or not isinstance(mime, str)
            or not isinstance(chunk, int) or not isinstance(total, int) or not 1 <= chunk <= total
            or not isinstance(payload, bytes) or len(payload) > self.chunk_size
        ):
            return 'Upload failed.'
        if chunk == 1 and uid not in self._uploads:
            self._uploads[uid] = _Upload(name, mime, total)
        upload = self._uploads.get(uid)
        if (
            upload is None or upload.next_chunk != chunk or upload.total != total
            or upload.name != name or upload.mime != mime
        ):
            return 'Upload failed.'

        count = len(self.value) + len(self._uploads)
        if (not self.multiple and count > 1) or (self.max_files is not None and count > self.max_files):
            return 'Maximum number of files exceeded'

        size = upload.buffer.tell() + len(payload)
        if self.max_file_size is not None and size > _size_limit(self.max_file_size):
            return 'File is too large'
        if self.max_total_file_size is not None:
            used = sum(u.buffer.tell() for u in self._uploads.values())
            for key, value in self.value.items():
                if key in self._files:
                    used += self._files[key][1]
                else:
                    used += len(value.encode() if isinstance(value, str) else value)
            if used + len(payload) > _size_limit(self.max_total_file_size):
                return 'Maximum total size exceeded'

        upload.buffer.write(payload)
        upload.next_chunk += 1
        if chunk != total:
            return None

        del self._uploads[uid]
        contents: bytes | str = upload.buffer.getvalue()
        if mime.startswith('text/'):
            try:
                contents = contents.decode('utf-8')
            except UnicodeDecodeError:
                pass
        self._files[name] = (uid, size)
        self.value[name] = contents
        self.mime_type[name] = mime
        self.param.trigger('mime_type', 'value')
        return None
