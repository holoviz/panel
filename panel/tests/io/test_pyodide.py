import asyncio
import importlib
import sys

from types import ModuleType, SimpleNamespace

import param
import pytest

from bokeh.document import Document

import panel.io

from panel.io import resources
from panel.io.document import MockSessionContext
from panel.io.state import set_curdoc
from panel.layout import Column
from panel.pane import Markdown


@pytest.fixture
def pyodide_io(monkeypatch):
    """
    Imports panel.io.pyodide against stand-ins for the modules Pyodide
    provides and undoes the global changes the import makes.
    """
    js = ModuleType('js')
    js.JSON = js.XMLHttpRequest = js.document = SimpleNamespace()
    js.Map = SimpleNamespace(new=lambda entries: entries)
    js.Object = SimpleNamespace(entries=lambda obj: obj)
    pyodide = ModuleType('pyodide')
    pyodide.ffi = SimpleNamespace(
        to_js=lambda obj, **kwargs: SimpleNamespace(buffer=obj) if isinstance(obj, bytes) else obj,
        create_proxy=lambda fn: fn
    )
    pyodide.code = SimpleNamespace(run_js=lambda code: dict)
    pyodide.http = SimpleNamespace()
    for name, module in (('js', js), ('pyodide', pyodide), ('_pyodide', ModuleType('_pyodide'))):
        monkeypatch.setitem(sys.modules, name, module)

    monkeypatch.setattr(param.parameterized, 'async_executor', param.parameterized.async_executor)
    monkeypatch.setattr(resources, 'RESOURCE_MODE', resources.RESOURCE_MODE)
    monkeypatch.setenv('BOKEH_RESOURCES', 'cdn')
    try:
        import pandas
    except ImportError:
        pass
    else:
        monkeypatch.setattr(pandas, 'read_csv', pandas.read_csv)
        monkeypatch.setattr(pandas, 'read_json', pandas.read_json)
    monkeypatch.setitem(sys.modules, 'panel.io.pyodide', None)
    monkeypatch.setattr(panel.io, 'pyodide', None, raising=False)
    del sys.modules['panel.io.pyodide']
    return importlib.import_module('panel.io.pyodide')


def _converted_doc():
    """
    A Document in the state a converted app leaves it in before it is
    linked to the frontend, see init_doc and write_doc.
    """
    doc = Document()
    doc.hold()
    doc._session_context = lambda: MockSessionContext(document=doc)
    md = Markdown('Initial')
    md.server_doc(doc)
    return doc, md


async def test_link_docs_worker_runs_session_callbacks(pyodide_io):
    doc, md = _converted_doc()
    calls = []
    doc.add_next_tick_callback(lambda: calls.append('next_tick'))
    doc.add_timeout_callback(lambda: calls.append('timeout'), 10)
    removed = doc.add_timeout_callback(lambda: calls.append('removed'), 10)
    doc.remove_timeout_callback(removed)
    doc._session_context = None

    patches = []
    pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: patches.append(patch), setter='js')
    await asyncio.sleep(0.05)

    assert calls == ['next_tick', 'timeout']
    assert not doc.session_callbacks
    assert all(
        event['kind'] not in ('SessionCallbackAdded', 'SessionCallbackRemoved')
        for patch in patches for event in patch['events']
    )

    patches.clear()
    md.object = 'Updated'
    assert [event['kind'] for patch in patches for event in patch['events']] == ['ModelChanged']


async def test_link_docs_worker_runs_periodic_session_callback(pyodide_io):
    doc, _ = _converted_doc()
    calls = []
    callback = doc.add_periodic_callback(lambda: calls.append(1), 10)
    doc._session_context = None

    pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: None, setter='js')
    await asyncio.sleep(0.1)
    doc.remove_periodic_callback(callback)
    count = len(calls)
    await asyncio.sleep(0.05)

    assert count > 1
    assert len(calls) == count


async def test_link_docs_worker_periodic_session_callback_continues_after_error(pyodide_io):
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: None)
    doc, _ = _converted_doc()
    calls = []

    def fail():
        calls.append(1)
        raise ValueError('periodic')

    callback = doc.add_periodic_callback(fail, 10)
    doc._session_context = None

    pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: None, setter='js')
    await asyncio.sleep(0.1)
    doc.remove_periodic_callback(callback)

    assert len(calls) > 1


async def test_link_docs_worker_periodic_session_callback_removes_itself(pyodide_io):
    doc, _ = _converted_doc()
    calls = []

    async def once():
        doc.remove_periodic_callback(callback)
        calls.append('removed')
        await asyncio.sleep(0)
        calls.append('finished')

    callback = doc.add_periodic_callback(once, 10)
    doc._session_context = None

    pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: None, setter='js')
    await asyncio.sleep(0.1)

    assert calls == ['removed', 'finished']


@pytest.mark.parametrize('kind', ['periodic', 'timeout'])
async def test_link_docs_worker_skips_session_callback_removed_before_its_task_runs(pyodide_io, kind):
    doc, _ = _converted_doc()
    calls = []
    callback = getattr(doc, f'add_{kind}_callback')(lambda: calls.append(1), 10_000)
    doc._session_context = None

    pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: None, setter='js')
    task = pyodide_io._start_session_callback(callback)
    getattr(doc, f'remove_{kind}_callback')(callback)
    await task

    assert not calls


async def test_link_docs_runs_session_callbacks(pyodide_io):
    doc, md = _converted_doc()
    calls = []

    async def async_callback():
        calls.append('async')

    doc.add_next_tick_callback(async_callback)
    doc._session_context = None

    patches = []
    jsdoc = SimpleNamespace(
        on_change=lambda *args: None,
        apply_json_patch=lambda patch, buffers: patches.append(patch)
    )
    pyodide_io._link_docs(doc, jsdoc)
    await asyncio.sleep(0.05)

    assert calls == ['async']
    assert not doc.session_callbacks

    patches.clear()
    md.object = 'Updated'
    assert [event['kind'] for patch in patches for event in patch['events']] == ['ModelChanged']


@pytest.mark.parametrize('worker', [False, True])
async def test_link_docs_drops_changes_to_models_removed_before_linking(pyodide_io, worker):
    doc = Document()
    doc.hold()
    doc._session_context = lambda: MockSessionContext(document=doc)
    kept, removed = Markdown('Initial'), Markdown('Initial')
    layout = Column(kept, removed)
    layout.server_doc(doc)
    kept_model, removed_model = doc.roots[0].children
    with set_curdoc(doc):
        removed.object = 'Removed'
        layout.objects = [kept]
        kept.object = 'Kept'
    # Serializing the Document marks all its models as sent
    doc.to_json()
    doc._session_context = None

    patches, ready = [], []
    doc.on_event('document_ready', lambda event: ready.append(event))
    if worker:
        pyodide_io._link_docs_worker(doc, lambda patch, buffers, msg_id: patches.append(patch), setter='js')
    else:
        pyodide_io._link_docs(doc, SimpleNamespace(
            on_change=lambda *args: None,
            apply_json_patch=lambda patch, buffers: patches.append(patch)
        ))

    changed = [
        event['model']['id'] for patch in patches for event in patch['events']
        if event['kind'] == 'ModelChanged'
    ]
    assert kept_model.id in changed
    assert removed_model.id not in changed
    assert len(ready) == 1
