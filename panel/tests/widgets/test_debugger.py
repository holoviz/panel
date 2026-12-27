"""This module contains tests of the Debugger"""
import logging

from types import SimpleNamespace

import pytest

from bokeh.document import Document

import panel as pn

from panel.io.state import set_curdoc


@pytest.mark.xdist_group("debugger")
def test_debugger_constructor():
    debugger = pn.widgets.Debugger()

    assert repr(debugger).startswith("Debugger(")


    debugger = pn.widgets.Debugger(only_last=False)
    assert repr(debugger).startswith("Debugger(")

    debugger = pn.widgets.Debugger(level=20)
    assert repr(debugger).startswith("Debugger(")


@pytest.mark.xdist_group("debugger")
def test_debugger_logging():
    logger = logging.getLogger('panel.callbacks')
    debugger = pn.widgets.Debugger()

    logger.info('test')

    assert debugger.terminal.output == ''
    assert debugger.title == ''

    logger.error('error test')

    assert 'error test' in debugger.terminal.output
    assert 'errors: </span>1' in debugger.title

    debugger.terminal._clears+=1
    assert debugger.title == ''
    #TODO: test if debugger.terminal.output is cleared by JS callback.


@pytest.mark.xdist_group("debugger")
def test_debugger_logging_info():
    logger = logging.getLogger('panel.callbacks')
    debugger = pn.widgets.Debugger(level=logging.DEBUG)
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

    debugger = pn.widgets.Debugger(
        level=logging.DEBUG,
        logger_names=[logger_name],
    )
    template = pn.template.MaterialTemplate(title='Test', main=[debugger])

    req = SimpleNamespace(
        arguments={}, cookies={}, headers={}, protocol='http', host='localhost', uri='/'
    )
    doc1 = Document()
    ctx1 = SimpleNamespace(id='session-1', request=req)
    doc1._session_context = lambda: ctx1

    doc2 = Document()
    ctx2 = SimpleNamespace(id='session-2', request=req)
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

    debugger = pn.widgets.Debugger(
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
