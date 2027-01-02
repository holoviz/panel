"""
Implements the MCP Apps (SEP-1865) View side of the protocol, allowing a Panel
app embedded in an MCP host to receive tool input and results, expose tools back
to the host, and update the model's context.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import pathlib
import sys
import types
import typing as t
import uuid

from enum import Enum
from functools import partial

import param

from bokeh.core.templates import FILE

from ..config import config
from ..models.mcp import (
    MCPApp as _BkMCPApp, MCPMessageEvent, MCPReplyEvent, MCPSendEvent,
)
from ..reactive import Syncable
from ..util import edit_readonly
from ..util.warnings import warn
from .document import create_doc_if_none_exists, unlocked
from .resources import BASE_TEMPLATE, JS_VERSION, _env
from .state import set_curdoc, state

if sys.version_info >= (3, 14):
    from annotationlib import Format

if t.TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from pyviz_comms import Comm

__all__ = ('MCPApp', 'MCPError')

logger = logging.getLogger(__name__)

DisplayMode = t.Literal['inline', 'fullscreen', 'pip']

_BRIDGE_PATH = pathlib.Path(__file__).parent.parent / '_templates' / 'mcp_bridge.js'

MCP_BRIDGE_JS = _BRIDGE_PATH.read_text(encoding='utf-8')

MCP_TEMPLATE = _env.get_template('mcp_app.html')

# Seconds the template waits for the app to render before showing the error
# state with an open-in-browser link.
MCP_RENDER_TIMEOUT = 15

# Timeout for host round-trips. Hosts may gate requests on user consent, so this
# is generous; without it a lost reply would leak the future forever.
DEFAULT_TIMEOUT = 60


class MCPApp(Syncable):
    """
    Exposes the MCP Apps protocol to a Panel application running as a View
    inside an MCP host.

    Available as ``pn.state.mcp`` when the session was requested as an MCP
    App View, i.e. served with ``panel serve --mcp`` or requested with the
    ``?mcp=1`` query parameter, and ``None`` otherwise. When such a View is
    opened outside an MCP host, e.g. directly in a browser tab, the app still
    renders but ``connected`` stays False and requests to the host time out.
    """

    connected = param.Boolean(default=False, readonly=True, doc="""
        Whether the MCP handshake with the host completed.""")

    tool_input = param.Dict(default=None, allow_None=True, readonly=True, doc="""
        Arguments of the tool call that instantiated this View.""")

    tool_input_partial = param.Dict(default=None, allow_None=True, readonly=True, doc="""
        Best-effort partial arguments streamed while the agent is still
        generating the tool call. Never rely on these for critical operations.""")

    tool_result = param.Dict(default=None, allow_None=True, readonly=True, doc="""
        The full CallToolResult of the tool call that instantiated this View.""")

    tool_cancelled = param.String(default=None, allow_None=True, readonly=True, doc="""
        Reason the tool call was cancelled, if it was.""")

    theme: t.Literal['light', 'dark'] | None = param.Selector(
        default=None, allow_None=True, objects=['light', 'dark'],
        readonly=True, doc="""
        The host's current color theme preference.""")  # type: ignore[assignment, ty:invalid-assignment]

    display_mode: DisplayMode | None = param.Selector(
        default=None, allow_None=True, objects=['inline', 'fullscreen', 'pip'],
        readonly=True, doc="""
        How the View is currently displayed.""")  # type: ignore[assignment, ty:invalid-assignment]

    host_context = param.Dict(default={}, readonly=True, doc="""
        The full HostContext most recently reported by the host.""")

    host_capabilities = param.Dict(default={}, readonly=True, doc="""
        Capabilities advertised by the host.""")

    host_info = param.Dict(default=None, allow_None=True, readonly=True, doc="""
        Name and version of the host application.""")

    locale = param.String(default=None, allow_None=True, readonly=True, doc="""
        The user's language/region preference as a BCP 47 tag.""")

    time_zone = param.String(default=None, allow_None=True, readonly=True, doc="""
        The user's IANA timezone.""")

    platform: t.Literal['web', 'desktop', 'mobile'] | None = param.Selector(
        default=None, allow_None=True, objects=['web', 'desktop', 'mobile'],
        readonly=True, doc="""
        The host's platform type.""")  # type: ignore[assignment, ty:invalid-assignment]

    container_dimensions = param.Dict(default=None, allow_None=True, readonly=True, doc="""
        Dimensions of the container holding this View.""")

    _rename: t.ClassVar[Mapping[str, str | None]] = {
        'name': None, 'tool_input': None, 'tool_input_partial': None,
        'tool_result': None, 'tool_cancelled': None, 'theme': None,
        'display_mode': None, 'locale': None, 'time_zone': None,
        'platform': None, 'container_dimensions': None, 'host_context': None,
        'host_capabilities': None, 'host_info': None,
    }

    def __init__(self, **params):
        super().__init__(**params)
        self._replies: dict[str, asyncio.Future] = {}
        self._tools: dict[str, dict[str, t.Any]] = {}
        self._tool_callbacks: dict[str, Callable] = {}
        self._teardown_callbacks: list[Callable] = []
        self._message_callbacks: dict[str, list[Callable]] = {}

    # ------------------------------------------------------------------
    # Model wiring
    # ------------------------------------------------------------------

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = _BkMCPApp()
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        self._link_props(model, ['connected'], doc, root, comm)
        model.on_event(MCPMessageEvent, self._process_message)  # type: ignore[arg-type]
        model.on_event(MCPReplyEvent, self._process_reply_event)  # type: ignore[arg-type]
        return model

    def get_root(
        self, doc: Document | None = None, comm: Comm | None = None,
        preprocess: bool = True
    ) -> Model:
        doc = create_doc_if_none_exists(doc)
        root = self._get_model(doc, comm=comm)
        ref = root.ref['id']
        state._views[ref] = (self, root, doc, comm)
        self._documents[doc] = root
        return root

    def _cleanup(self, root: Model | None = None) -> None:
        super()._cleanup(root)
        if root is not None:
            state._views.pop(root.ref['id'], None)

    def _process_property_change(self, msg):
        msg = super()._process_property_change(msg)
        if 'connected' in msg:
            # Host context lands on the model at the same time as `connected`,
            # so read it off the model rather than waiting for a second sync.
            for model, _ in self._models.values():
                self._sync_host_context(model.host_context or {})
                with edit_readonly(self):
                    self.host_capabilities = dict(model.host_capabilities or {})
                    self.host_info = dict(model.host_info) if model.host_info else None
                break
        return msg

    def _sync_host_context(self, context: dict[str, t.Any]) -> None:
        merged = dict(self.host_context or {})
        merged.update(context)
        params: dict[str, t.Any] = {'host_context': merged}
        for key, name in (('theme', 'theme'), ('displayMode', 'display_mode'), ('platform', 'platform')):
            if key in context and (context[key] is None or context[key] in self.param[name].objects):
                params[name] = context[key]
        if 'locale' in context:
            params['locale'] = context['locale']
        if 'timeZone' in context:
            params['time_zone'] = context['timeZone']
        if 'containerDimensions' in context:
            params['container_dimensions'] = context['containerDimensions']
        with edit_readonly(self):
            self.param.update(**params)

    def _process_message(self, event: MCPMessageEvent) -> None:
        method, params = event.method, event.params or {}

        if method == 'ui/notifications/tool-input':
            with edit_readonly(self):
                self.tool_input = params.get('arguments', {})
        elif method == 'ui/notifications/tool-input-partial':
            with edit_readonly(self):
                self.tool_input_partial = params.get('arguments', {})
        elif method == 'ui/notifications/tool-result':
            with edit_readonly(self):
                self.tool_result = dict(params)
        elif method == 'ui/notifications/tool-cancelled':
            with edit_readonly(self):
                self.tool_cancelled = params.get('reason', '')
        elif method == 'ui/notifications/host-context-changed':
            self._sync_host_context(dict(params))
        elif method == 'ui/resource-teardown':
            self._handle_teardown(params, event.request_id)
            return
        elif method == 'tools/list':
            self._respond(event.request_id, {'tools': list(self._tools.values())})
            return
        elif method == 'tools/call':
            self._handle_tool_call(params, event.request_id)
            return

        for cb in self._message_callbacks.get(method, []):
            state.execute(partial(cb, params))
        for cb in self._message_callbacks.get('*', []):
            state.execute(partial(cb, method, params))

    # ------------------------------------------------------------------
    # Outbound
    # ------------------------------------------------------------------

    def _send(self, kind, method, params=None, msg_id=None) -> None:
        self._send_event(
            MCPSendEvent, kind=kind, method=method, params=params, msg_id=msg_id
        )

    def _notify(self, method: str, params: dict[str, t.Any] | None = None) -> None:
        self._send('notify', method, params or {})

    def _respond(self, request_id, result) -> None:
        if request_id is None:
            return
        self._send('respond', '', result or {}, msg_id=request_id)

    async def _request(
        self, method: str, params: dict[str, t.Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT
    ) -> t.Any:
        msg_id = uuid.uuid4().hex
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._replies[msg_id] = future
        self._send('request', method, params or {}, msg_id=msg_id)
        try:
            return await asyncio.wait_for(future, timeout)
        finally:
            self._replies.pop(msg_id, None)

    def _process_reply_event(self, event: MCPReplyEvent) -> None:
        self._process_reply(event.msg_id, event.result, event.error)

    def _process_reply(self, msg_id, result, error) -> None:
        future = self._replies.get(msg_id)
        if future is None or future.done():
            return
        if error is not None:
            message = error.get('message', str(error)) if isinstance(error, dict) else str(error)
            future.set_exception(MCPError(message))
        else:
            future.set_result(result)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def call_tool(
        self, name: str, arguments: dict[str, t.Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT
    ) -> dict[str, t.Any]:
        """
        Calls a tool on the MCP server via the host.

        Parameters
        ----------
        name: str
            Name of the tool to call.
        arguments: dict
            Arguments to invoke the tool with.
        timeout: float
            Seconds to wait for the host to reply.

        Returns
        -------
        The CallToolResult returned by the server.
        """
        return await self._request(
            'tools/call', {'name': name, 'arguments': arguments or {}}, timeout
        )

    async def read_resource(self, uri: str, timeout: float = DEFAULT_TIMEOUT) -> dict[str, t.Any]:
        """
        Reads a resource from the MCP server via the host.
        """
        return await self._request('resources/read', {'uri': uri}, timeout)

    async def request_display_mode(
        self, mode: DisplayMode, timeout: float = DEFAULT_TIMEOUT
    ) -> str:
        """
        Requests a change of display mode.

        The host may decline, so the mode it actually applied is returned.
        """
        available = (self.host_context or {}).get('availableDisplayModes')
        if available and mode not in available:
            raise ValueError(
                f'Host does not support the {mode!r} display mode, '
                f'available modes: {available}.'
            )
        result = await self._request('ui/request-display-mode', {'mode': mode}, timeout)
        return (result or {}).get('mode', mode)

    async def open_link(self, url: str, timeout: float = DEFAULT_TIMEOUT) -> bool:
        """
        Asks the host to open a URL in the user's browser.

        Hosts usually ask the user to confirm first.

        Returns
        -------
        Whether the link was opened, i.e. False if the user declined.
        """
        result = await self._request('ui/open-link', {'url': url}, timeout)
        return not (result or {}).get('isError', False)

    async def send_message(self, text: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        """
        Proposes a user message to the host's chat interface.

        Hosts differ in what they do with it: some send it, others ask the
        user to confirm and only pre-fill the chat input (e.g. Claude), so
        the user always stays in control of what is sent.
        """
        await self._request(
            'ui/message',
            {'role': 'user', 'content': [{'type': 'text', 'text': text}]},
            timeout
        )

    async def update_model_context(
        self, content: list[dict[str, t.Any]] | None = None,
        structured_content: dict[str, t.Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT
    ) -> None:
        """
        Tells the model what the user is currently looking at.

        Each call overwrites the context set by the previous one. Hosts differ
        in how the model receives it: some add it to future turns, others
        (e.g. Claude) store it and let the model read it on demand, so keep it
        a compact, self-contained summary.

        Parameters
        ----------
        content: list
            ContentBlocks describing the current view.
        structured_content: dict
            Structured representation of the current view.
        """
        params: dict[str, t.Any] = {}
        if content is not None:
            params['content'] = content
        supported = self.host_capabilities.get('updateModelContext')
        if self.connected and supported is None:
            self.param.warning('The host does not advertise updateModelContext support.')
        if structured_content is not None:
            if supported is not None and 'structuredContent' not in supported:
                self.param.warning(
                    'The host does not advertise structured content support '
                    'for update_model_context, so it may be dropped; include '
                    'the information in the text content as well.'
                )
            params['structuredContent'] = structured_content
        await self._request('ui/update-model-context', params, timeout)

    def log(self, level: str, data: t.Any, logger: str | None = None) -> None:
        """
        Sends a log message to the host.

        Parameters
        ----------
        level: str
            One of debug, info, notice, warning, error, critical, alert or
            emergency.
        data: any
            JSON-serializable payload to log.
        logger: str
            Optional name of the logger issuing the message.
        """
        params: dict[str, t.Any] = {'level': level, 'data': data}
        if logger is not None:
            params['logger'] = logger
        self._notify('notifications/message', params)

    def tool(
        self, func: Callable | None = None, /, *,
        name: str | None = None,
        description: str | None = None,
        input_schema: dict[str, t.Any] | None = None,
    ) -> Callable:
        """
        Registers a tool the host (and therefore the agent) can call on this
        running app, letting it drive the live view.

        Parameters
        ----------
        name: str
            Tool name; defaults to the function name.
        description: str
            Tool description; defaults to the function docstring.
        input_schema: dict
            JSON Schema advertised to the host. Panel uses the function's
            type hints to validate arguments and infer the default schema.
            An explicit schema still requires supported argument types.
            Check any additional constraints in the function.

        Examples
        --------
        >>> @pn.state.mcp.tool(description="Highlight a date range")
        ... def highlight(start: str, end: str) -> str:
        ...     plot.x_range = (start, end)
        ...     return f"Highlighted {start} to {end}"
        """
        def decorator(f: Callable) -> Callable:
            target = f.func if isinstance(f, partial) else f
            tool_name = name or getattr(target, '__name__', None) or type(target).__name__
            schema, callback = _tool_spec(f, target)
            self._tools[tool_name] = {
                'name': tool_name,
                'description': description or (inspect.getdoc(target) or ''),
                'inputSchema': schema if input_schema is None else input_schema,
            }
            self._tool_callbacks[tool_name] = callback
            self._notify_tools_changed()
            return f

        if func is not None:
            return decorator(func)
        return decorator

    def remove_tool(self, name: str) -> None:
        """
        Unregisters a previously registered tool.
        """
        self._tools.pop(name, None)
        self._tool_callbacks.pop(name, None)
        self._notify_tools_changed()

    def _notify_tools_changed(self) -> None:
        if self.connected:
            self._notify('notifications/tools/list_changed', {})

    def _handle_tool_call(self, params: dict[str, t.Any], request_id) -> None:
        name = params.get('name', '')
        arguments = params.get('arguments', {})
        callback = self._tool_callbacks.get(name) if isinstance(name, str) else None
        if callback is None:
            self._respond(request_id, {
                'content': [{'type': 'text', 'text': f'Unknown tool: {name}'}],
                'isError': True,
            })
            return

        # Host replies need the document lock while the callback awaits them.
        async def run():
            try:
                if not isinstance(arguments, dict):
                    raise TypeError('Tool arguments must be an object')
                with unlocked():
                    result = callback(**arguments)
                if inspect.isawaitable(result):
                    result = await result
            except Exception as e:
                self._respond(request_id, {
                    'content': [{'type': 'text', 'text': f'{type(e).__name__}: {e}'}],
                    'isError': True,
                })
                return
            if isinstance(result, dict) and 'content' in result:
                payload = result
            else:
                payload = {'content': [{'type': 'text', 'text': '' if result is None else str(result)}]}
            self._respond(request_id, payload)

        state.execute(run)

    def on_teardown(self, callback: Callable) -> None:
        """
        Registers a callback invoked before the host tears down this View.

        The host waits for the callbacks to complete, so this is the place to
        flush unsaved state.
        """
        self._teardown_callbacks.append(callback)

    def _handle_teardown(self, params: dict[str, t.Any], request_id) -> None:
        async def run():
            for cb in self._teardown_callbacks:
                try:
                    with unlocked():
                        result = cb(params.get('reason', ''))
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.exception('MCP teardown callback %r failed', cb)
            self._respond(request_id, {})
        state.execute(run)

    def on_message(self, method: str, callback: Callable) -> None:
        """
        Registers a callback for a raw inbound JSON-RPC method.

        Use ``'*'`` to receive every message, in which case the callback is
        passed both the method and the params.
        """
        self._message_callbacks.setdefault(method, []).append(callback)


class MCPError(Exception):
    """
    Raised when the host returns a JSON-RPC error.
    """


_JSON_TYPES = {
    str: 'string', int: 'integer', float: 'number', bool: 'boolean',
    list: 'array', dict: 'object', types.NoneType: 'null',
}


def _tool_type(hint: t.Any) -> tuple[dict[str, t.Any], Callable]:
    """Build the advertised schema and its Python converter together."""
    origin, args = t.get_origin(hint), t.get_args(hint)
    if hint is t.Any:
        return {}, lambda value: value
    if origin in (types.UnionType, t.Union):
        choices = [_tool_type(arg) for arg in args]

        def union(value):
            for _, convert in choices:
                try:
                    return convert(value)
                except ValueError:
                    continue
            raise ValueError(f'Expected {hint}')

        return {'anyOf': [schema for schema, _ in choices]}, union
    if origin is t.Literal or (isinstance(hint, type) and issubclass(hint, Enum)):
        items = args if origin is t.Literal else list(hint)
        values = [item.value if isinstance(item, Enum) else item for item in items]
        if any(type(value) not in (str, int, float, bool, types.NoneType) for value in values):
            raise TypeError('MCP tool choices must be JSON scalars')

        def choice(value):
            for option, item in zip(values, items, strict=True):
                if type(value) is type(option) and value == option:
                    return item
            raise ValueError(f'Expected one of {values}')

        return {'enum': values}, choice

    kind = origin or hint
    if kind not in _JSON_TYPES:
        raise TypeError(f'Unsupported MCP tool argument type: {hint}')
    schema: dict[str, t.Any] = {'type': _JSON_TYPES[kind]}
    if args and kind is list:
        schema['items'], convert_item = _tool_type(args[0])
    elif args and kind is dict:
        if args[0] not in (str, t.Any):
            raise TypeError('MCP tool object keys must be strings')
        schema['additionalProperties'], convert_item = _tool_type(args[1])

    def validate(value):
        if kind is float and type(value) is int:
            return float(value)
        if type(value) is not kind:
            raise ValueError(f'Expected {schema["type"]}')
        if args and kind is list:
            return [convert_item(item) for item in value]
        if args and kind is dict:
            return {key: convert_item(item) for key, item in value.items()}
        return value

    return schema, validate


def _tool_spec(func: Callable, target: Callable) -> tuple[dict[str, t.Any], Callable]:
    if sys.version_info >= (3, 14):
        signature = inspect.signature(func, annotation_format=Format.FORWARDREF)
    else:
        signature = inspect.signature(func)
    # Return types may only be imported under TYPE_CHECKING.
    annotations = {name: p.annotation for name, p in signature.parameters.items() if p.annotation is not p.empty}
    source = inspect.unwrap(target if inspect.isroutine(target) else type(target).__call__)
    hints = t.get_type_hints(
        types.SimpleNamespace(__annotations__=annotations), globalns=getattr(source, '__globals__', None)
    )
    properties: dict[str, t.Any] = {}
    converters: dict[str, Callable] = {}
    required = []
    for name, parameter in signature.parameters.items():
        if parameter.kind == parameter.POSITIONAL_ONLY:
            raise TypeError('MCP tools require named arguments')
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        properties[name], converters[name] = _tool_type(hints.get(name, t.Any))
        if parameter.default is parameter.empty:
            required.append(name)
    schema: dict[str, t.Any] = {'type': 'object', 'properties': properties}
    if required:
        schema['required'] = required

    def call(**kwargs):
        for name, convert in converters.items():
            if name in kwargs:
                try:
                    kwargs[name] = convert(kwargs[name])
                except ValueError as exc:
                    raise ValueError(f'Invalid argument {name!r}: {exc}') from exc
        return func(**kwargs)

    return schema, call


def init_mcp_doc(doc: Document) -> MCPApp | None:
    """
    Renders a session Document as an MCP App View if one was requested,
    adding the MCPApp root and switching the page to the MCP template.
    """
    with set_curdoc(doc):
        mcp = state.mcp
        if mcp is None:
            return None
        if not any(doc.template is tmpl for tmpl in (FILE, BASE_TEMPLATE, MCP_TEMPLATE)):
            warn(
                'Rendering a custom template, e.g. one of pn.template, as an '
                'MCP App View is not supported. The app is served as a regular '
                'page and pn.state.mcp will never connect.', UserWarning
            )
            return mcp
        # In-place edits to a list bypass Param's assignment validation.
        origins = config._mcp_allowed_origins_hook(config.mcp_allowed_origins.copy())
        if doc not in mcp._documents:
            model = mcp.get_root(doc)
            model.name = 'mcp'
            doc.add_root(model)
        doc.template = MCP_TEMPLATE
        doc.template_variables.update(
            mcp_bridge_js=MCP_BRIDGE_JS,
            mcp_allowed_origins=origins,
            mcp_version=JS_VERSION,
            mcp_timeout=MCP_RENDER_TIMEOUT * 1000,
        )
    return mcp
