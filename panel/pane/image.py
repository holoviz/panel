"""
Contains Image panes including renderers for PNG, SVG, GIF and JPG
file types.
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import re
import struct
import typing as t

from html import escape
from io import BytesIO
from pathlib import PurePath

import param

from ..models import PDF as _BkPDF
from ..util import _descendents, isfile, isurl
from .markup import HTMLBasePane

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from bokeh.model import Model

_tasks: set = set()

# Possessive quantifiers keep matching linear on text that isn't SVG
_SVG_PROLOG_RE = re.compile(
    r'(?:\s++|<!--.*?-->|<\?.*?\?>|<!DOCTYPE\s[^>\[]*+(?:\[.*?\])?\s*>)*+<svg(?=[\s/>:])',
    re.IGNORECASE | re.DOTALL,
)


def _svg_encoding(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return 'utf-32'
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return 'utf-16'
    if data.startswith(b'<\x00?\x00'):
        return 'utf-16-le'
    if data.startswith(b'\x00<\x00?'):
        return 'utf-16-be'
    declaration = re.match(rb'''<\?xml\s[^?>]*?\bencoding\s*=\s*["']([a-zA-Z][\w.-]*)["']''', data)
    return declaration[1].decode('ascii') if declaration else 'utf-8'


def _decode_svg(data: str | bytes) -> str | None:
    if isinstance(data, bytes):
        try:
            data = data.decode(_svg_encoding(data))
        except (LookupError, UnicodeError):
            return None
    if isinstance(data, str) and _SVG_PROLOG_RE.match(data.lstrip('\ufeff \t\r\n')):
        return data
    return None


class FileBase(HTMLBasePane):

    embed: bool = param.Boolean(default=False, doc="""
        Whether to embed the file as base64.""")  # type: ignore[assignment, ty:invalid-assignment]

    filetype: t.ClassVar[str]

    _extensions: t.ClassVar[None | tuple[str, ...]] = None

    _location_unsyncable_params: t.ClassVar[frozenset[str]] = frozenset({'object', 'embed'})

    _rename: t.ClassVar[Mapping[str, str | None]] = {'embed': None}

    _rerender_params: t.ClassVar[list[str]] = [
        'embed', 'object', 'styles', 'width', 'height'
    ]

    _validate_on_update: t.ClassVar[bool] = True

    __abstract = True

    def __init__(self, object=None, **params):
        if isinstance(object, PurePath):
            object = str(object)
        super().__init__(object=object, **params)

    def _type_error(self, object):
        if isinstance(object, PurePath):
            object = str(object)
        if isinstance(object, str):
            raise ValueError(
                f"{type(self).__name__} pane cannot parse string that "
                f"is not a filename or URL ({object!r})."
            )
        super()._type_error(object)

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        filetype = cls.filetype.split('+')[0]
        exts = cls._extensions or (filetype,)
        if hasattr(object, f'_repr_{filetype}_'):
            return 0.15
        if isinstance(object, PurePath):
            object = str(object.absolute())
        if isinstance(object, str):
            if isurl(object, exts):
                return True
            elif any(object.lower().endswith(f'.{ext}') for ext in exts):
                return True
            elif isurl(object, None):
                return 0.0
        elif isinstance(object, bytes):
            try:
                cls._imgshape(object)
                return True
            except Exception:
                return False
        if hasattr(object, 'read'):  # Check for file like object
            return True
        return False

    def _b64(self, data: str | bytes) -> str:
        if not isinstance(data, bytes):
            data = data.encode('utf-8')
        b64 = base64.b64encode(data).decode("utf-8")
        return f"data:image/{self.filetype};base64,{b64}"

    def _data(self, obj: t.Any) -> bytes | None:
        filetype = self.filetype.split('+')[0]
        if hasattr(obj, f'_repr_{filetype}_'):
            return getattr(obj, f'_repr_{filetype}_')()
        elif isinstance(obj, (str, PurePath)):
            if isfile(obj):
                with open(obj, 'rb') as f:
                    return f.read()
        elif isinstance(obj, bytes):
            return obj
        elif hasattr(obj, 'read'):
            if hasattr(obj, 'seek'):
                obj.seek(0)
            return obj.read()
        elif not isurl(obj, None):
            return None

        from ..io.state import state
        if state._is_pyodide:
            from ..io.pyodide import _IN_WORKER, fetch_binary
            if _IN_WORKER:
                return fetch_binary(obj).read()
            else:
                from pyodide.http import pyfetch
                async def replace_content():
                    self.object = await (await pyfetch(obj)).bytes()
                task = asyncio.create_task(replace_content())
                _tasks.add(task)
                task.add_done_callback(_tasks.discard)
        else:
            import requests
            r = requests.request(url=obj, method='GET')
            return r.content
        return None


class ImageBase(FileBase):
    """
    Encodes an image as base64 and wraps it in a Bokeh Div model.
    This is an abstract base class that needs the image type
    to be specified and specific code for determining the image shape.

    The filetype determines the filetype, extension, and MIME type for
    this image. Each image type (png,jpg,gif) has a base class that
    supports anything with a `_repr_X_` method (where X is `png`,
    `gif`, etc.), a local file with the given file extension, or a
    HTTP(S) url with the given extension.  Subclasses of each type can
    provide their own way of obtaining or generating a PNG.
    """

    alt_text = param.String(default=None, doc="""
        alt text to add to the image tag. The alt text is shown when a
        user cannot load or display the image.""")

    caption = param.String(default=None, doc="""
        Optional caption for the image.""")

    fixed_aspect = param.Boolean(default=True, doc="""
        Whether the aspect ratio of the image should be forced to be
        equal.""")

    link_url = param.String(default=None, doc="""
        A link URL to make the image clickable and link to some other
        website.""")

    target = param.String(default="_blank", doc="""
        The target attribute specifies where to open the linked document.
        It can be `_self` (default), `_blank`, etc.""")

    _rerender_params: t.ClassVar[list[str]] = [
        'alt_text', 'caption', 'fixed_aspect', 'link_url', 'embed',
        'object', 'styles', 'width', 'height', 'target'
    ]

    _rename: t.ClassVar[Mapping[str, str | None ]] = {
        'alt_text': None, 'fixed_aspect': None, 'link_url': None, 'caption': None, "target": None
    }

    _target_transforms: t.ClassVar[Mapping[str, str | None]] = {
        'object': """'<img src="' + value + '"></img>'"""
    }

    __abstract = True

    @classmethod
    def _imgshape(cls, data):
        """Calculate and return image width,height"""
        raise NotImplementedError

    def _format_html(
        self, src: str, width: str | None = None, height: str | None = None
    ):
        alt = f'alt={self.alt_text!r}' if self.alt_text else ''
        width = f' width: {width};' if width else ''
        height = f' height: {height};' if height else ''
        object_fit = "contain" if self.fixed_aspect else "fill"
        html = f'<img src="{src}" {alt} style="max-width: 100%; max-height: 100%; object-fit: {object_fit};{width}{height}"></img>'
        if self.link_url:
            html = f'<a href="{self.link_url}" target="{self.target}">{html}</a>'
        if self.caption:
            html = f'<figure>{html}<figcaption>{self.caption}</figcaption></figure>'
        return escape(html)

    def _img_dims(self, width, height):
        smode = self.sizing_mode
        if smode in ['fixed', None]:
            w, h = (
                (f'{width}px' if width else 'auto'),
                (f'{height}px' if height else 'auto')
            )
        elif smode == 'stretch_both' and not self.fixed_aspect:
            w, h = '100%', '100%'
        elif smode == 'stretch_width' and not self.fixed_aspect:
            w, h = '100%', (f'{height}px' if height else 'auto')
        elif smode == 'stretch_height' and not self.fixed_aspect:
            w, h = (f'{width}px' if width else 'auto'), '100%'
        elif smode in ('scale_height', 'stretch_height'):
            w, h = 'auto', '100%'
        else:
            w, h = '100%', 'auto'
        return w, h

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        if self.embed or (isfile(obj) or not isinstance(obj, (str, PurePath))):
            data = self._data(obj)
        elif isinstance(obj, PurePath):
            raise ValueError(f"Could not find {type(self).__name__}.object {obj}.")
        else:
            w, h = self._img_dims(self.width, self.height)
            return dict(object=self._format_html(obj, w, h))

        if data is None:
            return dict(object='<img></img>')
        if not isinstance(data, bytes):
            data = base64.b64decode(data)
        width, height = self._imgshape(data)
        if self.width is not None:
            if self.height is None:
                height = int((self.width/width)*height)
            else:
                height = self.height
            width = self.width
        elif self.height is not None:
            width = int((self.height/height)*width)
            height = self.height

        src = self._b64(data)

        w, h = self._img_dims(width, height)
        html = self._format_html(src, w, h)
        return dict(width=width, height=height, object=html)


class Image(ImageBase):
    """
    The `Image` pane embeds any known image format in a panel if
    provided a local path, bytes or remote image link.

    :Example:

    >>> Image(
    ...     'https://panel.holoviz.org/_static/logo_horizontal.png',
    ...     alt_text='The Panel Logo',
    ...     link_url='https://panel.holoviz.org/index.html',
    ...     width=500
    ... )
    """

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        precedences = []
        for img_cls in _descendents(ImageBase, concrete=True):
            if img_cls is Image:
                continue
            applies = img_cls.applies(object)
            if isinstance(applies, bool) and applies:
                return applies
            elif isinstance(applies, (float, int)):
                precedences.append(applies)
        if precedences:
            return sorted(precedences)[-1]
        return False

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        params = {
            k: v for k, v in self.param.values().items()
            if k not in ('name', 'object')
        }
        for img_cls in _descendents(ImageBase, concrete=True):
            if img_cls is not Image and img_cls.applies(obj):
                return img_cls(obj, **params)._transform_object(obj)
        return {'object': '<img></img>'}


class PNG(ImageBase):
    """
    The `PNG` pane embeds a .png image file in a panel if provided a local
    path, or will link to a remote image if provided a URL.

    Reference: https://panel.holoviz.org/reference/panes/PNG.html

    :Example:

    >>> PNG(
    ...     'https://panel.holoviz.org/_static/logo_horizontal.png',
    ...     alt_text='The Panel Logo',
    ...     link_url='https://panel.holoviz.org/index.html',
    ...     width=500
    ... )
    """

    filetype: t.ClassVar[str] = 'png'

    @classmethod
    def _imgshape(cls, data):
        import struct
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError("Data is not a valid PNG image")
        if len(data) < 24:
            raise ValueError("Could not determine dimensions of PNG image: insufficient data")
        w, h = struct.unpack('>LL', data[16:24])
        return int(w), int(h)


class GIF(ImageBase):
    """
    The `GIF` pane embeds a .gif image file in a panel if provided a local
    path, or will link to a remote image if provided a URL.

    Reference: https://panel.holoviz.org/reference/panes/GIF.html

    :Example:

    >>> GIF(
    ...     'https://upload.wikimedia.org/wikipedia/commons/b/b1/Loading_icon.gif',
    ...     alt_text='A loading spinner',
    ...     link_url='https://commons.wikimedia.org/wiki/File:Loading_icon.gif',
    ...     width=500
    ... )
    """

    filetype: t.ClassVar[str] = 'gif'

    @classmethod
    def _imgshape(cls, data):
        import struct
        if not data.startswith((b'GIF87a', b'GIF89a')):
            raise ValueError("Data is not a valid GIF image")
        if len(data) < 10:
            raise ValueError("Could not determine dimensions of GIF image: insufficient data")
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h)


class ICO(ImageBase):
    """
    The `ICO` pane embeds an .ico image file in a panel if provided a local
    path, or will link to a remote image if provided a URL.

    Reference: https://panel.holoviz.org/reference/panes/ICO.html

    :Example:

    >>> ICO(
    ...     'https://panel.holoviz.org/_static/icons/favicon.ico',
    ...     alt_text='An .ico file',
    ...     link_url='https://en.wikipedia.org/wiki/ICO_(file_format)',
    ...     width=50
    ... )
    """

    filetype: t.ClassVar[str] = 'ico'

    def _b64(self, data: str | bytes) -> str:
        if not isinstance(data, bytes):
            data = data.encode('utf-8')
        b64 = base64.b64encode(data).decode("utf-8")
        return f"data:image/x-icon;base64,{b64}"

    @classmethod
    def _imgshape(cls, data):
        import struct
        if not data.startswith(b'\x00\x00\x01\x00'):
            raise ValueError("Data is not a valid ICO image")
        if len(data) < 8:
            raise ValueError("Could not determine dimensions of ICO image: insufficient data")
        w, h = struct.unpack("<BB" , data[6:8])
        return int(w or 256), int(h or 256)


class JPG(ImageBase):
    """
    The `JPG` pane embeds a .jpg or .jpeg image file in a panel if
    provided a local path, or will link to a remote image if provided
    a URL.

    Reference: https://panel.holoviz.org/reference/panes/JPG.html

    :Example:

    >>> JPG(
    ...     'https://www.gstatic.com/webp/gallery/4.sm.jpg',
    ...     alt_text='A nice tree',
    ...     link_url='https://en.wikipedia.org/wiki/JPEG',
    ...     width=500
    ... )
    """

    filetype: t.ClassVar[str] = 'jpeg'

    _extensions: t.ClassVar[tuple[str, ...]] = ('jpeg', 'jpg')

    @classmethod
    def _imgshape(cls, data):
        import struct
        if not data.startswith(b'\xff\xd8'):
            raise ValueError("Data is not a valid JPEG image")
        b = BytesIO(data)
        b.read(2)
        c = b.read(1)
        while (c and ord(c) != 0xDA):
            while (c and ord(c) != 0xFF): c = b.read(1)
            while (c and ord(c) == 0xFF): c = b.read(1)
            if not c:
                break
            if (ord(c) >= 0xC0 and ord(c) <= 0xC3):
                b.read(3)
                h, w = struct.unpack(">HH", b.read(4))
                return int(w), int(h)
            else:
                b.read(int(struct.unpack(">H", b.read(2))[0])-2)
            c = b.read(1)
        raise ValueError("Could not determine dimensions of JPEG image: no SOF marker found")


class SVG(ImageBase):
    """
    The `SVG` pane embeds a .svg image file in a panel if provided a
    local path, or will link to a remote image if provided a URL.

    Reference: https://panel.holoviz.org/reference/panes/SVG.html

    :Example:

    >>> SVG(
    ...     'https://upload.wikimedia.org/wikipedia/commons/6/6b/Bitmap_VS_SVG.svg',
    ...     alt_text='A gif vs svg comparison',
    ...     link_url='https://en.wikipedia.org/wiki/SVG',
    ...     width=300, height=400
    ... )
    """

    encode = param.Boolean(default=True, doc="""
        Whether to enable base64 encoding of the SVG, base64 encoded
        SVGs do not support links.""")

    filetype: t.ClassVar[str] = 'svg+xml'

    _rename: t.ClassVar[Mapping[str, str | None]] = {'encode': None}

    _rerender_params: t.ClassVar[list[str]] = ImageBase._rerender_params + ['encode']

    @classmethod
    def applies(cls, object: t.Any) -> float | bool | None:
        return (super().applies(object) or
                (isinstance(object, (str, bytes)) and _decode_svg(object) is not None))

    def _type_error(self, object):
        if isinstance(object, (str, PurePath)):
            raise ValueError(f"{type(self).__name__} pane cannot parse string that is not a filename, "
                             "URL or a SVG XML contents.")
        super()._type_error(object)

    def _data(self, obj):
        if isinstance(obj, str) and _decode_svg(obj) is not None:
            return obj
        return super()._data(obj)

    def _imgshape(self, data):
        return (self.width, self.height)

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        width, height = self.width, self.height
        w, h = self._img_dims(width, height)
        if self.embed or (isfile(obj) or (isinstance(obj, str) and _decode_svg(obj) is not None)
                          or not isinstance(obj, (str, PurePath))):
            data = self._data(obj)
        elif isinstance(obj, PurePath):
            raise ValueError(f"Could not find {type(self).__name__}.object {obj}.")
        else:
            return dict(object=self._format_html(obj, w, h))

        if data is None:
            return dict(object='<img></img>')
        svg = _decode_svg(data)
        if svg is None:
            raise ValueError(f"{type(self).__name__} pane data is not valid SVG ({obj!r}).")
        if self.encode:
            ws = f' width: {w};' if w else ''
            hs = f' height: {h};' if h else ''
            object_fit = "contain" if self.fixed_aspect else "fill"
            svg = f'<img src="{self._b64(data)}" style="max-width: 100%; max-height: 100%; object-fit: {object_fit};{ws}{hs}"></img>'
        return dict(width=width, height=height, text=escape(svg))


class PDF(FileBase):
    """
    The `PDF` pane embeds a .pdf image file in a panel if provided a
    local path, or will link to a remote image if provided a URL.

    Reference: https://panel.holoviz.org/reference/panes/PDF.html

    :Example:

    >>> PDF(
    ...     'https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf',
    ...     width=300, height=410
    ... )
    """

    start_page = param.Integer(default=1, doc="""
        Start page of the pdf, by default the first page.""")

    filetype: t.ClassVar[str] = 'pdf'

    _bokeh_model: t.ClassVar[type[Model]] = _BkPDF

    _rename: t.ClassVar[Mapping[str, str | None]] = {'embed': 'embed'}

    _rerender_params: t.ClassVar[list[str]] = FileBase._rerender_params + ['start_page']

    @classmethod
    def _imgshape(cls, data):
        if not isinstance(data, bytes):
            data = data.encode('utf-8')
        if not data.startswith(b'%PDF-'):
            raise ValueError("Data is not a valid PDF document")
        return 0, 0

    def _process_property_change(self, props: dict[str, t.Any]) -> dict[str, t.Any]:
        # The model flag is derived from the object and must not overwrite the parameter.
        props.pop('embed', None)
        return super()._process_property_change(props)

    def _transform_object(self, obj: t.Any) -> dict[str, t.Any]:
        if obj is None:
            return dict(object='<embed></embed>')
        elif self.embed or not isurl(obj):
            # This is handled by the Typescript Bokeh model to be able to render large PDF files (>2MB).
            data = self._data(obj)
            if data is None:
                return dict(object='<embed></embed>')
            if not isinstance(data, bytes):
                data = data.encode('utf-8')
            if not data.startswith(b'%PDF-'):
                raise ValueError(f"{type(self).__name__} pane data is not a valid PDF document ({obj!r}).")
            # Chromium does not render PDFs from data: URLs so the client
            # has to convert local data to a blob: URL regardless of embed.
            return dict(text=base64.b64encode(data).decode("utf-8"), embed=True)

        w, h = self.width or '100%', self.height or '100%'
        page = f'#page={self.start_page}' if getattr(self, 'start_page', None) else ''
        html = f'<embed src="{obj}{page}" width={w!r} height={h!r} type="application/pdf">'
        return dict(text=escape(html), embed=False)

class WebP(ImageBase):
    """
    The `WebP` pane embeds a .webp image file in a panel if
    provided a local path, or will link to a remote image if provided
    a URL.

    Reference: https://panel.holoviz.org/reference/panes/WebP.html

    :Example:

    >>> WebP(
    ...     'https://assets.holoviz.org/panel/samples/webp_sample.webp',
    ...     alt_text='A nice tree',
    ...     link_url='https://en.wikipedia.org/wiki/WebP',
    ...     width=500,
    ...     caption='A nice tree'
    ... )
    """

    filetype: t.ClassVar[str] = 'webp'

    _extensions: t.ClassVar[tuple[str, ...]] = ('webp',)

    @classmethod
    def _imgshape(cls, data):
        if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
            raise ValueError("Data is not a valid WebP image")
        with BytesIO(data) as b:
            b.read(12)  # Skip RIFF header
            chunk_header = b.read(4).decode('utf-8')
            if chunk_header[:3] != 'VP8':
                raise ValueError("Invalid WebP file")
            wptype = chunk_header[3]
            b.read(4)
            if wptype == 'X':
                b.read(4)
                w = int.from_bytes(b.read(3), 'little') + 1
                h = int.from_bytes(b.read(3), 'little') + 1
            elif wptype == 'L':
                b.read(1)
                bits = struct.unpack("<I", b.read(4))[0]
                w = (bits & 0x3FFF) + 1
                h = ((bits >> 14) & 0x3FFF) + 1
            elif wptype == ' ':
                # Skip the frame tag and start code, the top two bits
                # of each dimension encode the upscaling factor
                b.read(6)
                w = int.from_bytes(b.read(2), 'little') & 0x3FFF
                h = int.from_bytes(b.read(2), 'little') & 0x3FFF
        return int(w), int(h)

class AVIF(ImageBase):
    """
    The `AVIF` pane embeds a .avif image file in a panel if
    provided a local path, or will link to a remote image if provided
    a URL.

    Reference: https://panel.holoviz.org/reference/panes/AVIF.html

    :Example:

    >>> AVIF(
    ...     'https://assets.holoviz.org/panel/samples/avif_sample.avif',
    ...     alt_text='A nice tree',
    ...     link_url='https://en.wikipedia.org/wiki/AVIF',
    ...     width=500
    ... )
    """

    filetype: t.ClassVar[str] = "avif"

    _extensions: t.ClassVar[tuple[str, ...]] = ("avif",)

    @classmethod
    def _imgshape(cls, data: bytes) -> tuple[int, int]:
        # The width and height position are stored within the ispe box, its format is:
        # ispe + 4 bytes + 4 bytes for width + 4 bytes for height

        if data[4:8] != b"ftyp":
            raise ValueError("Data is not a valid AVIF image")
        ftyp = data[8:int.from_bytes(data[:4], byteorder="big")]
        if b"avif" not in ftyp and b"avis" not in ftyp:
            raise ValueError("Data is not a valid AVIF image")
        ispe = data.find(b"ispe")
        if ispe == -1:
            raise ValueError("Could not determine dimensions of AVIF image: no 'ispe' box found")
        if len(data) < ispe + 16:
            raise ValueError("Could not determine dimensions of AVIF image: 'ispe' box is truncated or incomplete")
        w = int.from_bytes(data[ispe + 8 : ispe + 12], byteorder="big", signed=False)
        h = int.from_bytes(data[ispe + 12 : ispe + 16], byteorder="big", signed=False)

        return w, h
