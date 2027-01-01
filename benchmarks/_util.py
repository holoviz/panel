import asyncio

from importlib import import_module

from bokeh.document import Document
from bokeh.server.session import ServerSession

import panel as pn


def require(obj, name):
    # ASV imports the current suite against historical wheels before it can skip cases.
    try:
        if isinstance(obj, str):
            obj = import_module(obj)
        return getattr(obj, name)
    except (ImportError, AttributeError) as exc:
        raise NotImplementedError(name) from exc


def runner():
    loop = asyncio.Runner()
    loop.get_loop()  # Runner otherwise creates the loop on the first timed call.
    return loop


def chat_message(renderer):
    # Only the built-in renderer can reuse the previous Markdown pane.
    renderers = [require('panel.chat.message', '_render_text')] if renderer == 'explicit' else []
    return pn.chat.ChatMessage('start', renderers=renderers)


def queued_chat():
    cls = pn.chat.ChatInterface
    if 'when_busy' not in cls.param:
        raise NotImplementedError('Chat queue')
    require(cls, 'queue')
    return cls(when_busy='queue')


def mock_document():
    # A bare document processes frontend changes inline instead of scheduling callbacks.
    doc = Document()
    context = require('panel.io.document', 'MockSessionContext')(doc)
    doc._session_context = lambda: context
    return doc


def locked_session(doc):
    session = ServerSession('bench', doc)
    # Drain one-shot callbacks under Bokeh's lock without sleeping for debounce timers.
    doc.remove_on_change(session)
    return session


def location_destroy(location):
    # Unsyncing individual parameters bypasses bulk session cleanup.
    return require(location, '_server_destroy')


def callbacks():
    # Isolate link resolution from the cost of constructing the root model.
    return require('panel.links', 'Callback')


def process_callbacks():
    return require(callbacks(), '_process_callbacks')


def register_views(size):
    # Simulate unrelated live notebooks without constructing thousands of documents.
    registry = require(pn.state, '_views')
    other = Document()
    views = {f'other-{i}': (None, None, other, None) for i in range(size)}
    registry.update(views)
    return registry, views


def synced(doc):
    # The browser already knows these models before the first outgoing patch.
    require(doc.models, 'flush_synced')()


def render(view, doc=None):
    if doc is None:
        doc = Document()
    if hasattr(view, 'get_root'):
        doc.add_root(view.get_root(doc))
    else:
        view.server_doc(doc)
    return doc


def document_cleanup():
    # Document.clear() alone leaves Panel views and watchers registered.
    return require('panel.io.document', '_cleanup_doc')


def session_hooks(context):
    # Session creation alone does not dispatch browser readiness or session expiry.
    return require(pn.state, '_on_load'), require(context, '_shutdown_sessions')


def server_registry():
    # Reused sessions block expiry and keep the loopback server alive between samples.
    return tuple(require(pn.state, name) for name in ('_servers', '_sessions', '_session_key_funcs'))


def release_server(server, registry):
    servers, sessions, key_funcs = registry
    servers.pop('bench', None)
    for key, session in list(sessions.items()):
        if session in server.get_sessions():
            session.unblock_expiration()
            del sessions[key]
            key_funcs.pop(key[0], None)


def asgi_cleanup(app):
    configs = require(pn.state, '_server_config')
    stop = require(require(app, 'core'), 'stop')

    async def close():
        await stop()
        configs.pop(app, None)

    return close


def reset_gzip():
    # The static asset cache survives setup and teardown in the same process.
    compress = require('panel.io.asgi', '_gzip_static')
    require(compress, 'cache_clear')()


class SingleRun:
    # Mutating a document twice would measure a different starting state.
    number = 1
    warmup_time = 0


class DocumentRun(SingleRun):
    doc = None

    def teardown(self, *params):
        # ASV calls teardown even after a setup skip.
        if self.doc is not None:
            self.cleanup(self.doc)
