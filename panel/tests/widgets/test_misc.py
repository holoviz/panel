import asyncio
import os

from io import StringIO
from pathlib import Path

import pytest

from panel.io.state import state
from panel.widgets import FileDownload, Progress, __file__ as wfile


def test_progress_bounds():
    progress = Progress()
    progress.max = 200
    assert progress.param.value.bounds == (-1, 200)
    progress.value = 120
    assert progress.value == 120
    progress.value = -1
    assert progress.value == -1


def test_file_download_label():
    file_download = FileDownload()

    assert file_download.label == 'No file set'

    file_download = FileDownload(StringIO("data"), filename="abc.py")

    assert file_download.label == "Download abc.py"

    file_download = FileDownload(__file__)

    assert file_download.label == 'Download test_misc.py'

    file_download.auto = False

    assert file_download.label == 'Transfer test_misc.py'

    file_download.embed = True

    assert file_download.label == 'Download test_misc.py'

    file_download.filename = 'abc.py'

    assert file_download.label == 'Download abc.py'


def test_file_download_clone_label():
    download = FileDownload('sample.pdf')
    clone = download.clone(filename='other.pdf')
    assert clone.label == 'Download other.pdf'
    clone.auto = False
    assert clone.label == 'Transfer other.pdf'
    assert download.clone(auto=False).label == 'Transfer sample.pdf'
    assert download.clone(label='Save').label == 'Save'

    download.label = 'Save'
    assert download.clone(filename='other.pdf').label == 'Save'


def test_file_download_clone_file():
    download = FileDownload('sample.pdf')
    clone = download.clone(file=Path('reports/other.pdf'))
    assert clone.filename == 'other.pdf'
    assert clone.label == 'Download other.pdf'
    assert download.clone().clone(file='new.pdf').filename == 'new.pdf'
    assert download.filename == 'sample.pdf'

    download.filename = 'custom.pdf'
    assert download.clone(file='new.pdf').filename == 'custom.pdf'
    download.file = 'next.pdf'
    assert download.clone(file='new.pdf').filename == 'new.pdf'

    explicit = FileDownload('sample.pdf', filename='sample.pdf')
    assert explicit.clone(file='new.pdf').filename == 'sample.pdf'


def test_file_download_clone_embedded_file(tmp_path):
    first, second = tmp_path / 'first.txt', tmp_path / 'second.txt'
    first.write_text('first')
    second.write_text('second')
    clone = FileDownload(first, embed=True).clone(file=second)
    assert clone.filename == 'second.txt'
    assert clone.label == 'Download second.txt'


def test_file_download_filename(tmpdir):
    file_download = FileDownload()

    filepath = tmpdir.join("foo.txt")
    filepath.write("content")
    file_download.file = str(filepath)

    assert file_download.filename == "foo.txt"

    file_download._clicks += 1
    file_download.file = __file__

    assert file_download.filename == "test_misc.py"

    file_download.file = StringIO("data")
    assert file_download.filename == "test_misc.py"


def test_file_download_file():
    with pytest.raises(ValueError):
        FileDownload(StringIO("data"))

    with pytest.raises(ValueError):
        FileDownload(embed=True)

    with pytest.raises(FileNotFoundError):
        FileDownload("nofile", embed=True)

    with pytest.raises(ValueError):
        FileDownload(666, embed=True)

    file_download = FileDownload("nofile")
    with pytest.raises(FileNotFoundError):
        file_download._clicks += 1


def test_file_download_callback():
    with pytest.raises(ValueError):
        FileDownload(callback=lambda: StringIO("data"))

    file_download = FileDownload(callback=lambda: StringIO("data"), filename="abc.py")

    assert file_download.data is None

    file_download._clicks += 1
    assert file_download.data is not None

    file_download.data = None

    def cb():
        file_download.filename = "cba.py"
        return StringIO("data")

    file_download.callback = cb
    file_download._clicks += 1

    assert file_download.data is not None
    assert file_download.filename == "cba.py"
    assert file_download.label == "Download cba.py"

async def test_file_download_async_callback():
    async def cb():
        return StringIO("data")

    file_download = FileDownload(callback=cb, filename="abc.py")

    assert file_download.data is None

    file_download._clicks += 1

    await asyncio.sleep(0.1)

    assert file_download.data == "data:application/octet-stream;base64,ZGF0YQ=="

def test_file_download_transfers():
    file_download = FileDownload(__file__, embed=True)
    assert file_download._transfers == 1

    file_download = FileDownload(__file__)
    assert file_download._transfers == 0
    file_download._clicks += 1
    assert file_download._transfers == 1

def test_file_download_data():
    file_download = FileDownload(__file__, embed=True)

    tfile_data = file_download.data
    assert tfile_data is not None

    file_download.file = wfile
    assert tfile_data != file_download.data

    file_download.data = None
    file_download.embed = False
    file_download.embed = True
    assert file_download.data is not None

    file_download.data = None
    file_download._clicks += 1
    assert file_download.data is not None

def test_file_path_download():
    path = Path(__file__)

    file_download = FileDownload(path)

    assert file_download.filename == "test_misc.py"
    assert file_download.label == "Download test_misc.py"
    file_download._clicks += 1
    assert file_download.data
    assert file_download._transfers == 1


@pytest.mark.parametrize('auto', [True, False])
def test_ui_file_download_pyodide(tmp_path, monkeypatch, auto, panel_ui):
    payload = b'\x00\xff\x80'
    path = tmp_path / 'example.zip'
    path.write_bytes(payload)
    download = panel_ui.FileDownload(file=path, auto=auto)
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))

    download._clicks += 1
    if type(download).__dict__.get('_supports_bytes', False):
        assert download._file_bytes == (payload, 'application/zip')
        assert download.data is None
    else:
        assert download.data == 'data:application/zip;base64,AP+A'
        assert download._file_bytes is None
    assert download._transfers == 1


def test_file_download_pyodide_bytes_is_opt_in(tmp_path, monkeypatch):
    class Inherits(FileDownload):
        pass

    class OptsIn(FileDownload):
        _supports_bytes = True

    path = tmp_path / 'example.txt'
    path.write_bytes(b'one')
    inherits, opts_in = Inherits(file=path), OptsIn(file=path)
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))

    inherits._clicks += 1
    opts_in._clicks += 1

    assert inherits.data == 'data:text/plain;charset=UTF-8;base64,b25l'
    assert inherits._file_bytes is None
    assert opts_in._file_bytes == (b'one', 'text/plain')
    assert opts_in.data is None


def test_file_download_pyodide_empty_file(tmp_path, monkeypatch):
    path = tmp_path / 'empty.zip'
    path.write_bytes(b'')
    download = FileDownload(file=path)
    model = download.get_root()
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))

    download._clicks += 1
    assert model._file_bytes == (b'', 'application/zip')
    assert model.data is None
    assert model._transfers == 1


def test_file_download_pyodide_repeated_downloads(tmp_path, monkeypatch):
    first = tmp_path / 'first.bin'
    second = tmp_path / 'second.bin'
    first.write_bytes(b'one')
    second.write_bytes(b'two')
    download = FileDownload(file=first)
    model = download.get_root()
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))

    download._clicks += 1
    assert model._file_bytes == (b'one', 'application/octet-stream')
    assert model.data is None

    download.file = second
    download._clicks += 1
    assert model._file_bytes == (b'two', 'application/octet-stream')
    assert model.data is None
    assert model._transfers == 2


def test_file_download_pyodide_bytes_and_embed_fallback(tmp_path, monkeypatch):
    payload = b'\x00\xff\x80'
    path = tmp_path / 'example.txt'
    path.write_bytes(payload)
    download = FileDownload(file=path)
    model = download.get_root()
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda _: True))

    download._clicks += 1
    assert model._file_bytes == (payload, 'text/plain')
    assert model.data is None
    assert model._transfers == 1

    download.embed = True
    assert model._file_bytes is None
    assert model.data == 'data:text/plain;charset=UTF-8;base64,AP+A'

    download.embed = False
    download._clicks += 1
    assert model._file_bytes == (payload, 'text/plain')
    assert model.data is None
    assert model._transfers == 3


def test_file_pathlike_download(tmp_path):
    test_file = tmp_path / "report.txt"
    test_file.write_text("data", encoding="utf-8")

    class CustomPathLike:
        def __init__(self, path):
            self._path = str(path)

        def __fspath__(self):
            return self._path

    custom_path = CustomPathLike(test_file)
    file_download = FileDownload(custom_path)

    assert file_download.filename == "report.txt"
    assert file_download.label == "Download report.txt"
    file_download._clicks += 1
    assert file_download.data.startswith("data:text/plain;charset=UTF-8;base64,")
    assert file_download._transfers == 1

    with os.scandir(tmp_path) as entries:
        entry = next(entries)
        entry_download = FileDownload(entry, embed=True)

    assert entry_download.filename == "report.txt"
    assert entry_download.label == "Download report.txt"
    assert entry_download.data.startswith("data:text/plain;charset=UTF-8;base64,")
    assert entry_download._transfers == 1


def test_file_download_disabled_ignores_clicks(tmp_path):
    test_file = tmp_path / "sample.txt"
    test_file.write_text("hello", encoding="utf-8")
    calls = []

    file_download = FileDownload(test_file, disabled=True)
    file_download._clicks += 1
    assert file_download.data is None
    assert file_download._transfers == 0

    cb_download = FileDownload(
        callback=lambda: (calls.append(1), StringIO("hello"))[1],
        filename="sample.txt",
        disabled=True,
    )
    cb_download._clicks += 1
    assert calls == []
    assert cb_download.data is None

    file_download.disabled = False
    file_download._clicks += 1
    assert file_download.data is not None
    assert file_download._transfers == 1


def test_file_download_disabled_embed_still_embeds(tmp_path):
    test_file = tmp_path / "sample.txt"
    test_file.write_text("hello", encoding="utf-8")

    file_download = FileDownload(test_file, embed=True, disabled=True)
    assert file_download.data.startswith("data:text/plain;charset=UTF-8;base64,")
    assert file_download._transfers == 1

    later = FileDownload(test_file, disabled=True)
    later.embed = True
    assert later.data is not None
    assert later._transfers == 1


def test_file_download_ignores_frontend_embed_and_disabled(tmp_path):
    test_file = tmp_path / "sample.txt"
    test_file.write_text("hello", encoding="utf-8")

    file_download = FileDownload(test_file, embed=False, disabled=True)
    file_download._process_events({'embed': True, 'disabled': False, 'clicks': 1})

    assert file_download.embed is False
    assert file_download.disabled is True
    assert file_download.data is None
    assert file_download._transfers == 0
