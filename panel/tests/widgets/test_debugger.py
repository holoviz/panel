"""This module contains tests of the Debugger"""
import logging

from types import SimpleNamespace

import pytest

from bokeh.document import Document

import panel as pn

from panel.io.state import set_curdoc
from panel.widgets import Debugger


@pytest.fixture
def make_debugger(request):
    def make(**params):
        debugger = Debugger(**params)
        request.addfinalizer(debugger._cleanup)
        return debugger

    return make


@pytest.mark.xdist_group("debugger")
@pytest.mark.parametrize('params', [{}, {'only_last': False}, {'level': 20}])
def test_debugger_constructor(make_debugger, params):
    debugger = make_debugger(**params)
    assert repr(debugger).startswith("Debugger(")


@pytest.mark.xdist_group("debugger")
def test_debugger_clone(make_debugger, request):
    debugger = make_debugger(level=logging.WARNING)
    logging.getLogger('panel.callbacks').warning('first')
    clone = debugger.clone(visible=False)
    request.addfinalizer(clone._cleanup)

    assert not clone.visible
    assert clone.level == logging.WARNING
    assert len(clone) == 2
    assert clone.terminal is not debugger.terminal
    assert clone.terminal.output == ''
    logging.getLogger('panel.callbacks').warning('second')
    assert 'w: </span>1' in clone.title


@pytest.mark.xdist_group("debugger")
def test_debugger_logging(make_debugger):
    logger = logging.getLogger('panel.callbacks')
    debugger = make_debugger()

    logger.info('test')

    assert debugger.terminal.output == ''
    assert debugger.title == ''

    logger.error('error test')

    assert 'error test' in debugger.terminal.output
    assert 'errors: </span>1' in debugger.title

    debugger.terminal._clears += 1
    assert debugger.title == ''


@pytest.mark.xdist_group("debugger")
def test_debugger_logging_info(make_debugger):
    logger = logging.getLogger('panel.callbacks')
    debugger = make_debugger(level=logging.DEBUG)
    msg = 'debugger test message'
    logger.info(msg)

    assert msg in debugger.terminal.output
    assert debugger.title == 'i: 1'

    msg = 'debugger test warning'
    logger.warning(msg)

    assert msg in debugger.terminal.output
    assert 'w: </span>1' in debugger.title


@pytest.mark.xdist_group("debugger")
def test_debugger_in_template_session_filter():
    logger_name = 'panel.test_debugger_template'
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.DEBUG)

    debugger = Debugger(
        level=logging.DEBUG,
        logger_names=[logger_name],
    )
    template = pn.template.MaterialTemplate(title='Test', main=[debugger])

    req = SimpleNamespace(
        arguments={}, cookies={}, headers={}, protocol='http', host='localhost', uri='/'
    )
    doc1 = Document()
    ctx1 = SimpleNamespace(id='session-1', request=req, server_context=None)
    doc1._session_context = lambda: ctx1

    doc2 = Document()
    ctx2 = SimpleNamespace(id='session-2', request=req, server_context=None)
    doc2._session_context = lambda: ctx2

    try:
        template.server_doc(doc1)
        assert any(parent is None for _, parent in debugger._models.values())

        with set_curdoc(doc1):
            logger.debug('same session log')

        assert 'same session log' in debugger.terminal.output
        assert debugger._number_of_infos == 1

        with set_curdoc(doc2):
            logger.debug('other session log')

        assert 'other session log' not in debugger.terminal.output
        assert debugger._number_of_infos == 1
    finally:
        logger.removeHandler(debugger.stream_handler)


@pytest.mark.xdist_group("debugger")
def test_debugger_filter_ignores_detached_model():
    logger_name = 'panel.test_debugger_detached'
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.DEBUG)

    debugger = Debugger(
        level=logging.DEBUG,
        logger_names=[logger_name],
    )
    doc = Document()
    ctx = SimpleNamespace(id='session-1')
    doc._session_context = lambda: ctx

    debugger._models['detached'] = (SimpleNamespace(document=None), None)
    try:
        with set_curdoc(doc):
            logger.debug('should be filtered safely')

        assert debugger.terminal.output == ''
        assert debugger._number_of_infos == 0
    finally:
        logger.removeHandler(debugger.stream_handler)


def test_debugger_ignores_logs_during_session_destruction(make_debugger, document):
    logger = logging.getLogger('test.destroy')
    debugger = make_debugger(logger_names=[logger.name])
    root = debugger.get_root(document)
    document.add_root(root)
    events = []
    document.on_change(events.append)
    document.destroy(events.append)
    logger.error('destroy hook')
    assert debugger.terminal.output == ''
    assert not debugger._number_of_errors
    debugger._cleanup(root)


def test_debugger_logs_before_root_is_attached(make_debugger, document):
    logger = logging.getLogger('test.unattached')
    debugger = make_debugger(logger_names=[logger.name])
    with set_curdoc(document):
        root = debugger.get_root(document)
        logger.error('before add_root')
    assert 'before add_root' in debugger.terminal.output
    assert debugger._number_of_errors == 1
    debugger._cleanup(root)


def test_debugger_does_not_duplicate_transcript_on_buttons(make_debugger, document):
    debugger = make_debugger()
    debugger.terminal.write('first')
    first = debugger.get_root(document)
    debugger.terminal.write(' second')
    second = debugger.get_root(Document())
    for root in (first, second):
        assert debugger.terminal._models[root.id][0].data.history == 'first second'
        assert not debugger.btns._models[root.id][0].data.terminal_output
    assert not debugger.btns.terminal_output
    debugger._cleanup(first)
    debugger._cleanup(second)


def test_debugger_detaches_handler_on_cleanup(document, comm):
    logger = logging.getLogger('test.detached')
    debugger = Debugger(logger_names=[logger.name])
    root = debugger.get_root(document, comm=comm)
    assert logger.handlers.count(debugger.stream_handler) == 1
    debugger._cleanup(root)
    assert debugger.stream_handler not in logger.handlers
    root = debugger.get_root(document, comm=comm)
    assert debugger.stream_handler in logger.handlers
    debugger._cleanup(root)


@pytest.mark.parametrize('only_last', [True, False])
def test_debugger_traceback_and_stack(make_debugger, only_last):
    logger = logging.getLogger('test.traceback')
    debugger = make_debugger(only_last=only_last, logger_names=[logger.name])

    def fail():
        raise ValueError('bad input')

    try:
        fail()
    except ValueError:
        logger.exception('failed', stack_info=True)
    traceback, stack = debugger.terminal.output.split('Stack (most recent call last):')
    assert 'in fail' in traceback and 'ValueError: bad input' in traceback
    assert ('in test_debugger_traceback_and_stack' in traceback) == (not only_last)
    assert 'in test_debugger_traceback_and_stack' in stack


def test_debugger_changes_loggers_and_formatter():
    first, second = logging.getLogger('test.first'), logging.getLogger('test.second')
    debugger = Debugger(logger_names=[first.name])
    debugger.logger_names = [second.name]
    debugger.formatter_args = {'fmt': '%(message)s'}
    assert debugger.stream_handler not in first.handlers
    second.error('only second')
    assert debugger.terminal.output == 'only second  \n'
    debugger.level = logging.WARNING
    second.warning('new level')
    assert debugger.terminal.output.endswith('new level  \n')
    debugger._cleanup()
    assert debugger.stream_handler not in second.handlers
