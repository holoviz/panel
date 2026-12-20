from bokeh.document import Document

import panel as pn

from panel.chat.message import _render_text
from panel.io.document import (
    MockSessionContext, _cleanup_doc, _recompute_with_refcounts,
)
from panel.links import Callback
from panel.template.base import BaseTemplate


def chat_message(renderer):
    renderers = [_render_text] if renderer == 'explicit' else []
    return pn.chat.ChatMessage('start', renderers=renderers)


def destroy_location(location, session):
    location._server_destroy(session)


def mock_document():
    doc = Document()
    context = MockSessionContext(doc)
    doc._session_context = lambda: context
    return doc


def prime_refcounts(doc):
    _recompute_with_refcounts(doc)


def process_callbacks(root, model):
    Callback._process_callbacks(root, model, changed=root)


def register_views(size):
    other = Document()
    views = {f'other-{i}': (None, None, other, None) for i in range(size)}
    pn.state._views.update(views)
    return views


def remove_views(views):
    for key in views:
        pn.state._views.pop(key)


def render(view):
    doc = Document()
    if isinstance(view, BaseTemplate):
        view.server_doc(doc)
    else:
        doc.add_root(view.get_root(doc))
    return doc


def cleanup(doc):
    _cleanup_doc(doc)


async def destroy_sessions(context):
    await context._shutdown_sessions()


async def run_onload(session):
    await session.with_document_locked(pn.state._on_load, session.document)


def release_server(server):
    pn.state._servers.pop('bench', None)
    for key, session in list(pn.state._sessions.items()):
        if session in server.get_sessions():
            session.unblock_expiration()
            del pn.state._sessions[key]
            pn.state._session_key_funcs.pop(key[0], None)


class SingleRun:
    # Mutating a document twice would measure a different starting state.
    number = 1
    warmup_time = 0
