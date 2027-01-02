"""
Defines the Location  widget which allows changing the href of the window.
"""
from __future__ import annotations

import json
import logging
import re
import typing as t
import urllib.parse as urlparse

from contextlib import ExitStack, contextmanager
from functools import partial

import param

from .._param import Margin
from ..models.location import Location as _BkLocation
from ..reactive import Syncable
from ..util import edit_readonly, isIn as is_in, parse_query
from .cache import is_equal
from .document import create_doc_if_none_exists
from .proxy import normalize_root_path
from .routes import subpath_param
from .state import set_curdoc, state

if t.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from bokeh.document import Document
    from bokeh.model import Model
    from bokeh.server.contexts import BokehSessionContext
    from pyviz_comms import Comm

def _get_location_params(protocol: str|None, host: str| None, uri: str| None)->dict:
    params = {}
    href = ''
    if protocol:
        params['protocol'] = href = f'{protocol}:'
    if host:
        if host.startswith('::ffff:'):
            host = host.replace('::ffff:', '')
        elif host == '::1':
            host = host.replace('::1', 'localhost')

        href += f'//{host}'
        if ':' in host and not host.endswith(']'):
            params['hostname'], params['port'] = host.rsplit(':', 1)
        else:
            params['hostname'] = host
    if uri:
        search = fragment = None

        if uri.startswith("https,"):
            uri = uri.replace("https,", "")

        if uri.startswith("http"):
            parsed = urlparse.urlparse(uri)
            uri = parsed.path
            search = parsed.query
            fragment = parsed.fragment

        href += uri
        uri, _, uri_fragment = uri.partition('#')
        params['pathname'], _, uri_search = uri.partition('?')
        search = search or uri_search
        fragment = fragment or uri_fragment
        if search:
            params['search'] = f'?{search}'
        if fragment:
            params['hash'] = f'#{fragment}'
    params['href'] = href
    return params

# Some Parameter types deserialize a string as a path and load the file
# (e.g. param.DataFrame reads .csv or .pkl files), so a string from the
# URL is only deserialized by implementations known to parse it inline.
_STR_DESERIALIZERS = {
    param.Parameter.deserialize.__func__,
    param.Date.deserialize.__func__,
    param.CalendarDate.deserialize.__func__,
    Margin.deserialize.__func__,
}

def _deserialize(parameter: param.Parameter, value: t.Any) -> t.Any:
    deserialize = parameter.deserialize
    if isinstance(value, str) and getattr(deserialize, '__func__', None) not in _STR_DESERIALIZERS:
        # A None value is written to the URL as 'null'
        return None if value == 'null' else value
    return deserialize(value)

log = logging.getLogger(__name__)

_SEGMENT = re.compile(r'^\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::(?P<converter>path))?\}$')


def _unsyncable_params(cls: type[param.Parameterized]) -> frozenset[str]:
    # Read from each class's own __dict__ so an instance or subclass
    # can add names but never drop inherited ones
    return frozenset().union(*(
        base.__dict__.get('_location_unsyncable_params', ()) for base in cls.__mro__
    ))


def _check_syncable(
    parameterized: param.Parameterized | type[param.Parameterized],
    names: Iterable[str],
) -> None:
    cls = parameterized.param.cls
    unsyncable = _unsyncable_params(cls)
    if blocked := [p for p in names if p in unsyncable]:
        joined = ', '.join(repr(p) for p in blocked)
        raise ValueError(
            f"Cannot sync parameter(s) {joined} of {cls.__name__} with the URL: "
            "they hold or control file-backed objects, which are not "
            "URL-addressable state."
        )


def _writable(parameter: param.Parameter) -> bool:
    return not (parameter.constant or parameter.readonly)


def _apply_url_params(obj: param.Parameterized, values: dict[str, t.Any]) -> None:
    # Param batches notifications but assigns values one at a time.
    for name, value in values.items():
        parameter = obj.param[name]
        if not _writable(parameter):
            raise ValueError(f"Cannot sync constant parameter {name!r} with the URL.")
        parameter._validate(value)
        _validate_softbounds(parameter, value)
    obj.param.update(**values)


def _validate_softbounds(parameter: param.Parameter, value: t.Any) -> None:
    # Soft bounds only restrict URL input when there are no hard bounds;
    # hard bounds are validated by the parameter itself.
    softbounds = getattr(parameter, 'softbounds', None)
    if softbounds is None or value is None:
        return
    bounds = getattr(parameter, 'bounds', None)
    if bounds is not None and any(bound is not None for bound in bounds):
        return
    low, high = softbounds
    try:
        out_of_bounds = (
            (low is not None and value < low) or
            (high is not None and value > high)
        )
    except TypeError:
        return
    if out_of_bounds:
        raise ValueError(
            f"Parameter {parameter.name!r} value {value!r} is outside its soft bounds {softbounds}."
        )


class _QuerySync(t.NamedTuple):
    parameterized: param.Parameterized
    parameters: dict[str, str]
    replace: bool
    on_error: Callable[[dict[str, t.Any]], None] | None


class _PathRoute(t.NamedTuple):
    parameterized: param.Parameterized
    # (name, is_parameter, is_path) for each segment of the route
    segments: list[tuple[str, bool, bool]]
    # The values of the parameters when the URL omits them
    defaults: dict[str, t.Any]
    on_error: Callable[[dict[str, t.Any]], None] | None
    replace: bool


def _parse_route(route: str, parameterized: param.Parameterized) -> list[tuple[str, bool, bool]]:
    parts = [part for part in route.strip('/').split('/') if part]
    segments = []
    for i, part in enumerate(parts):
        match = _SEGMENT.fullmatch(part)
        if match is None:
            if '{' in part or '}' in part:
                raise ValueError(f"Invalid segment {part!r} in route {route!r}.")
            segments.append((part, False, False))
            continue
        name, is_path = match.group('name'), bool(match.group('converter'))
        if name not in parameterized.param:
            raise ValueError(
                f"Route {route!r} refers to {name!r}, which is not a parameter "
                f"of {type(parameterized).__name__}."
            )
        if not _writable(parameterized.param[name]):
            raise ValueError(f"Cannot sync constant parameter {name!r} with the URL.")
        _check_syncable(parameterized, (name,))
        if is_path and i != len(parts) - 1:
            raise ValueError(f"Only the last segment of route {route!r} can be a path.")
        segments.append((name, True, is_path))
    return segments


def _matches_string(parameter: param.Parameter, raw: str) -> bool:
    if not isinstance(parameter, param.Selector):
        return isinstance(parameter, param.String)
    try:
        options = parameter.objects
    except TypeError:
        # Param's list proxy cannot wrap a cleared (None) option list.
        return False
    return options is not None and is_in(raw, options)


def _path_value(parameter: param.Parameter, raw: str) -> t.Any:
    if _matches_string(parameter, raw):
        return raw
    try:
        value = json.loads(raw)
    except Exception:
        value = raw
    try:
        return _deserialize(parameter, value)
    except Exception:
        return value


def _path_segment(parameter: param.Parameter, value: t.Any) -> str:
    if isinstance(value, str):
        return value
    try:
        value = parameter.serialize(value)
    except Exception:
        pass
    return value if isinstance(value, str) else json.dumps(value)


def _app_route() -> str | None:
    doc = state.curdoc
    try:
        return doc.session_context.server_context.application_context.url  # type: ignore[union-attr]
    except Exception:
        return None


def _proxy_root_path() -> str:
    """
    The path a proxy serves the server on, as the server handling the
    request of the current session resolved it.
    """
    try:
        request = state.curdoc.session_context.request  # type: ignore[union-attr]
    except Exception:
        request = None
    root = getattr(request, 'proxy_root_path', None)
    return state._base_url if root is None else root


# Paths below an app that the server handles itself, e.g. the websocket
_RESERVED_LAST_SEGMENTS = ('ws', 'metadata', 'autoload.js')
_RESERVED_FIRST_SEGMENT = 'static'
_RESERVED_DOC = 'its websocket, metadata, autoload script and static files'

# Warnings logged once per process
_WARNED: set[str] = set()

_UNSAFE_PATH_CHARS = re.compile(r'[\\?#\x00-\x1f\x7f]')


def _has_dot_segment(value: str) -> bool:
    return any(piece in ('.', '..') for piece in value.split('/'))


def _collect_names(names: list[str], *events: param.parameterized.Event) -> None:
    names.extend(e.name for e in events)


def _validate_path(path: str) -> None:
    """
    Rejects a path that could leave the root of the app or that a browser
    would read differently than it is written: backslashes and control
    characters, which browsers turn into slashes or drop, ``.`` and ``..``
    segments, including encoded ones, and ``?`` or ``#``, which would end
    the path.
    """
    if _UNSAFE_PATH_CHARS.search(path):
        raise ValueError(
            f'The path {path!r} contains a backslash, a control '
            'character, "?" or "#". Pass the query and fragment as the '
            'query and hash arguments.'
        )
    for segment in path.split('/'):
        if urlparse.unquote(segment) in ('.', '..'):
            raise ValueError(
                f'The path {path!r} contains a "." or ".." segment, which '
                'could leave the root of the app.'
            )


class Location(Syncable):
    """
    The Location component can be made available in a server context
    to provide read and write access to the URL components in the
    browser.
    """

    href = param.String(readonly=True, doc="""
        The full url, e.g. 'https://localhost:80?color=blue#interact'""")

    hostname = param.String(readonly=True, doc="""
        hostname in window.location e.g. 'panel.holoviz.org'""")

    pathname = param.String(regex=r"^$|[\/]|srcdoc$", doc="""
        pathname in window.location e.g. '/user_guide/Interact.html'""")

    protocol = param.String(readonly=True, doc="""
        protocol in window.location e.g. 'http:' or 'https:'""")

    port = param.String(readonly=True, doc="""
        port in window.location e.g. '80'""")

    search = param.String(regex=r"^$|\?", doc="""
        search in window.location e.g. '?color=blue'""")

    hash = param.String(regex=r"^$|#", doc="""
        hash in window.location e.g. '#interact'""")

    reload = param.Boolean(default=False, doc="""
        Reload the page when the location is updated. For multipage
        apps this should be set to True, For single page apps this
        should be set to False""")

    # Mapping from parameter name to bokeh model property name
    _rename: t.ClassVar[Mapping[str, str | None]] = {"name": None}

    @classmethod
    def from_request(cls, request):
        try:
            from bokeh.server.contexts import _RequestProxy
            if not isinstance(request, _RequestProxy) or request._request is None:
                return cls()
        except ImportError:
            return cls()

        from .auth import _is_websocket
        protocol, uri = request.protocol, request.uri
        if _is_websocket(request):
            # The page's session can expire before BokehJS connects.
            from .server import _app_route_path
            path, separator, query = uri.partition('?')
            uri = _app_route_path(path, '/ws') + separator + query
            protocol = {'ws': 'http', 'wss': 'https'}.get(protocol, protocol)
        # The path a proxy serves the server on, which a Tornado request
        # lacks, is part of the URL the browser loaded.
        root = normalize_root_path(getattr(request, 'proxy_root_path', None))
        if root and uri and uri.startswith('/') and not (
            uri == root or uri.startswith((f'{root}/', f'{root}?', f'{root}#'))
        ):
            uri = root + uri
        params = _get_location_params(protocol, request.host, uri)
        loc = cls()
        with edit_readonly(loc):
            loc.param.update(params)
        loc._request_search = loc.search
        loc._anchor_path()
        return loc

    def __init__(self, **params):
        super().__init__(**params)
        self._synced: list[_QuerySync] = []
        self._sync_watchers: dict[int, param.parameterized.Watcher] = {}
        self._redirects: list[Callable[[], None]] | None = None
        self._url_events: dict[str, param.parameterized.Event] = {}
        self._syncing = False
        # None outside a URL write, False for a push and True for a replacement.
        self._replace: bool | None = None
        # Whether the URL change being processed is a browser navigation
        self._navigating = False
        self._path_route: _PathRoute | None = None
        # The pathname of the page as loaded, before the frontend reports it
        self._path_anchor: str | None = None
        # The number of segments of that pathname below the root
        self._depth = 0
        self._reserved_warned: set[str] = set()
        # The pathname of the page as the browser loaded it
        self._loaded_pathname: str | None = None
        self._request_search: str | None = None
        self._unsync_search: str | None = None
        self._supplied_query = set(self._raw_query())

    def _link_params(self) -> None:
        # An explicit query still applies after path watchers, even if it didn't change.
        watcher = self.param.watch(self._param_change, self._synced_params, onlychanged=False)
        self._internal_callbacks.append(watcher)

    def _update_properties(self, *events: param.parameterized.Event, doc: Document) -> dict[str, t.Any]:
        # A queued echo of the page's initial URL can run after onload has changed it.
        if not state._connected.get(doc):
            reported = self._in_process__events.get(doc, {})
            events = tuple(e for e in events if e.name not in reported or e.new is not reported[e.name])
        msg = super()._update_properties(*events, doc=doc)
        if self._replace and len(events) == 1 and events[0].name == 'search' and events[0].type == 'triggered':
            msg['_restore_version'] = self._sync_versions['search']
        return msg

    def _update_model(
        self, events: dict[str, param.parameterized.Event], msg: dict[str, t.Any],
        root: Model, model: Model, doc: Document, comm: Comm | None
    ) -> None:
        # Onload can push a newer query before the queued startup replacement runs.
        version = msg.pop('_restore_version', None)
        if version is not None and version != self._sync_versions['search']:
            return
        super()._update_model(events, msg, root, model, doc, comm)

    def _process_param_change(self, params: dict[str, t.Any]) -> dict[str, t.Any]:
        msg = super()._process_param_change(params)
        if any(p in msg for p in ('pathname', 'search', 'hash')):
            msg['replace'] = bool(self._replace)
        return msg

    @contextmanager
    def _writing_url(self, replace: bool):
        with self._url_transaction(replace):
            previous, self._syncing = self._syncing, True
            try:
                yield
            finally:
                self._syncing = previous

    @property
    def _linked_properties(self) -> tuple[str, ...]:
        return (*super()._linked_properties, 'navigation')

    def _process_events(self, events: dict[str, t.Any]) -> None:
        # The frontend counts the navigations in the browser history and
        # sends the count along with the URL they lead to.
        navigated = events.pop('navigation', None) is not None
        request_search, self._request_search = self._request_search, None
        if not events:
            return
        # The app may have changed the query since reading the request.
        restore_query = False
        if (
            not self.reload and not navigated and 'search' in events and
            events['search'] == request_search and (state.curdoc is None or not state.loaded)
        ):
            restore_query = events.pop('search') != self.search
        self._navigating = navigated
        try:
            if events:
                super()._process_events(events)
            if restore_query:
                with self._writing_url(True):
                    self.param.trigger('search')
        finally:
            self._navigating = False

    def _reporting_loaded_path(self) -> bool:
        # A synchronous redirect can run while the browser's pathname is still syncing.
        return self._replace is None and not self.navigating and 'pathname' in self._param__private.syncing

    def _get_model(
        self, doc: Document, root: Model | None = None,
        parent: Model | None = None, comm: Comm | None = None
    ) -> Model:
        model = _BkLocation(**self._process_param_change(self._init_params()))
        root = root or model
        self._models[root.ref['id']] = (model, parent)
        self._link_props(model, self._linked_properties, doc, root, comm)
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

    def _server_destroy(self, session_context: BokehSessionContext) -> None:
        for watcher in self._sync_watchers.values():
            owner = watcher.cls if watcher.inst is None else watcher.inst
            owner.param.unwatch(watcher)
        self._sync_watchers.clear()
        self._synced.clear()
        self._path_route = None
        super()._server_destroy(session_context)

    def _cleanup(self, root: Model | None = None) -> None:
        if root:
            if root.document in self._documents:
                del self._documents[root.document]
            ref = root.ref['id']
        else:
            ref = None
        super()._cleanup(root)
        if ref is not None:
            state._views.pop(ref, None)

    def _param_change(self, *events: param.parameterized.Event) -> None:
        changed = {e.name for e in events if e.old != e.new or e.type == 'triggered'}
        if not changed:
            return
        if changed.isdisjoint(('pathname', 'search', 'hash')):
            super()._param_change(*events)
            return
        replace = self._replace
        if replace is None and not self._param__private.syncing:
            replace = False
        with self._url_transaction(replace):
            # Only batch Location writes so watchers can display progress while they run.
            self._url_events.update((e.name, e) for e in events)
            if self._syncing or changed.isdisjoint(('pathname', 'search')):
                return
            # A deferred unsync event can include other edits. Skip only the immediate echo.
            if (
                len(events) == 1 and events[0].name == 'search' and
                events[0].new is self._unsync_search and events[0].type != 'triggered'
            ):
                return
            changes = {e.name: e.new for e in events if e.name in ('pathname', 'search')}
            if 'pathname' in changes and self._reporting_loaded_path():
                self._loaded_pathname = changes['pathname']
            if self.navigating and 'pathname' in changes:
                # Bokeh only sends the fields that changed on Back or Forward.
                changes.setdefault('search', self.search)
            if 'search' in changes:
                self._supplied_query = set(self._raw_query(changes['search']))
            self._apply_url(**changes)

    @contextmanager
    def _url_transaction(self, replace: bool | None):
        if self._redirects is not None:
            # A redirect can replace the destination, not the page we came from.
            if self._replace is not False:
                self._replace = replace
            yield
            return
        self._replace = replace
        self._redirects = []
        try:
            yield
            for _ in range(10):
                if not self._redirects:
                    break
                redirect = self._redirects.pop(0)
                redirect()
            if self._redirects:
                log.warning("Stopped after 10 consecutive URL redirects.")
        finally:
            self._redirects = None
            events, self._url_events = self._url_events, {}
            try:
                if events:
                    super()._param_change(*events.values())
            finally:
                self._replace = None

    def _apply_url(
        self, pathname: str | None = None, search: str | None = None, *,
        initial_path: bool = False, registration: _QuerySync | None = None
    ) -> None:
        applied: dict[int, dict[str, t.Any]] = {}
        touched = None
        with ExitStack() as stack:
            if pathname is not None and (route := self._path_route) is not None:
                touched = stack.enter_context(self._applying_url())
                mapped = self._apply_path(pathname, route)
                if mapped:
                    applied[id(route.parameterized)] = mapped
            if search is not None:
                registrations = self._synced if registration is None else (registration,)
                for obj, mapped, on_error in self._query_updates(search, registrations, touched if initial_path else None):
                    if touched is None:
                        touched = stack.enter_context(self._applying_url())
                    try:
                        _apply_url_params(obj, mapped)
                    except Exception:
                        if on_error:
                            on_error(mapped)
                    else:
                        applied.setdefault(id(obj), {}).update(mapped)
        if touched is not None:
            self._write_corrections(touched, applied)

    def _query_updates(
        self, search: str, registrations: Iterable[_QuerySync], touched: Mapping[int, list[str]] | None
    ):
        raw_params = self._raw_query(search)
        for p, parameters, _, on_error in registrations:
            mapping = {v: k for k, v in parameters.items()}
            mapped = {}
            for k, raw in raw_params.items():
                if k not in mapping:
                    continue
                pname = mapping[k]
                # Defaults written by sync() must not undo a path watcher's reset.
                if touched is not None and (k not in self._supplied_query or pname not in touched.get(id(p), [])):
                    continue
                parameter = p.param[pname]
                v = raw
                if raw == '':
                    # Empty form fields are missing unless the parameter accepts ''.
                    try:
                        parameter._validate('')
                    except (TypeError, ValueError):
                        self._supplied_query.discard(k)
                        continue
                elif not _matches_string(parameter, raw) and not (
                    pname == 'value' and isinstance(options := getattr(p, 'values', None), t.Iterable)
                    and not isinstance(options, (str, bytes)) and is_in(raw, options)
                ):
                    parsed = parse_query('?' + urlparse.urlencode({k: raw}))
                    if k not in parsed:
                        continue
                    v = parsed[k]
                try:
                    v = _deserialize(parameter, v)
                except Exception:
                    pass
                try:
                    equal = is_equal(v, getattr(p, pname))
                except Exception:
                    equal = False

                if not equal:
                    mapped[pname] = v
            if mapped:
                yield p, mapped, on_error

    def _set_syncs(self, owner: param.Parameterized, synced: list[_QuerySync]) -> None:
        # One watcher sees the whole batch even when it spans several sync calls.
        mapping: dict[str, tuple[str, bool]] = {}
        for registration in synced:
            if registration.parameterized is owner:
                for name, key in registration.parameters.items():
                    mapping.setdefault(name, (key, registration.replace))
        route = self._path_route
        path_names = list(route.defaults) if route is not None and route.parameterized is owner else []
        names = [*mapping, *(name for name in path_names if name not in mapping)]
        callback = partial(self._update_url, owner, mapping, path_names)
        watcher = owner.param.watch(callback, names) if names else None
        if previous := self._sync_watchers.pop(id(owner), None):
            # Keep the URL update ahead of callbacks registered after sync.
            for name in set(names).intersection(previous.parameter_names):
                if isinstance(owner, type):
                    watchers = owner.param[name].watchers['value']
                else:
                    watchers = owner.param.watchers[name]['value']
                if previous in watchers:
                    watchers.remove(watcher)
                    watchers.insert(watchers.index(previous), watcher)
            owner.param.unwatch(previous)
        if watcher is not None:
            self._sync_watchers[id(owner)] = watcher
        self._synced = synced

    def _update_url(
        self, owner: param.Parameterized, mapping: dict[str, tuple[str, bool]],
        path_names: list[str], *events: param.parameterized.Event
    ) -> None:
        if self._syncing:
            return
        changes = {}
        replace = True
        if (route := self._path_route) is not None and any(e.name in path_names for e in events):
            if (pathname := self._render_path()) is not None:
                self._warn_reserved(pathname)
                if pathname != self.pathname:
                    changes['pathname'] = pathname
                    replace = route.replace
        query = {}
        for event in events:
            if event.name in mapping:
                key, policy = mapping[event.name]
                query[key] = self._serialize_query_value(owner, event.name, event.new)
                replace = replace and policy
        if query:
            changes['search'] = self._updated_search(query)
        if changes:
            with self._writing_url(replace):
                self.param.update(**changes)

    @contextmanager
    def _applying_url(self):
        """
        Applies values from the URL to the synced parameters without
        writing them back, e.g. as a new history entry after the user
        navigated Back, and collects the names of the synced parameters
        that change meanwhile, keyed by the id of their owner, so that
        values a watcher changes in response still reach the URL.
        """
        watched: dict[int, tuple[param.Parameterized, set[str]]] = {}
        for p, parameters, _, _ in self._synced:
            watched.setdefault(id(p), (p, set()))[1].update(parameters)
        if (route := self._path_route) is not None:
            names = {name for name, is_param, _ in route.segments if is_param}
            watched.setdefault(id(route.parameterized), (route.parameterized, set()))[1].update(names)
        touched: dict[int, list[str]] = {key: [] for key in watched}
        watchers = [
            (obj, obj.param.watch(partial(_collect_names, touched[key]), list(names)))
            for key, (obj, names) in watched.items()
        ]
        self._syncing = True
        try:
            yield touched
        finally:
            self._syncing = False
            for obj, watcher in watchers:
                obj.param.unwatch(watcher)

    def _write_corrections(
        self, touched: Mapping[int, list[str]], applied: Mapping[int, Mapping[str, t.Any]]
    ) -> None:
        """
        Write watcher corrections to the same history entry as the URL
        that triggered them.
        """
        def corrected(owner: param.Parameterized, names: Iterable[str]) -> list[str]:
            done = applied.get(id(owner), {})
            changed = []
            for name in dict.fromkeys(touched.get(id(owner), [])):
                if name not in names:
                    continue
                try:
                    if name in done and is_equal(getattr(owner, name), done[name]):
                        continue
                except Exception:
                    pass
                changed.append(name)
            return changed

        query = {}
        for owner, parameters, _, _ in self._synced:
            for name in corrected(owner, parameters):
                query[parameters[name]] = self._serialize_query_value(owner, name, getattr(owner, name))
        reported = self._replace is None and any(
            p in self._param__private.syncing for p in ('pathname', 'search', 'hash')
        )
        changes = {'search': self._updated_search(query)} if query else {}
        route = self._path_route
        if route is not None and corrected(route.parameterized, route.defaults):
            if reported:
                self._schedule_path_write()
            elif (pathname := self._render_path()) is not None and pathname != self.pathname:
                changes['pathname'] = pathname
        if not changes:
            return
        with self._writing_url(reported or bool(self._replace)):
            self.param.update(**changes)

    @staticmethod
    def _serialize_query_value(owner: param.Parameterized, name: str, value: t.Any) -> t.Any:
        try:
            val = owner.param[name].serialize(value)
        except Exception:
            val = value
        if not isinstance(val, str):
            val = json.dumps(val)
        return val

    @classmethod
    def _url_serializable(cls, owner: param.Parameterized, name: str) -> bool:
        value = getattr(owner, name)
        if value is None:
            return True
        try:
            cls._serialize_query_value(owner, name, value)
        except (TypeError, ValueError):
            return False
        return True

    @property
    def query_params(self) -> dict[str, t.Any]:
        return parse_query(self.search)

    def _raw_query(self, search: str | None = None) -> dict[str, str]:
        if search is None:
            search = self.search
        return dict(urlparse.parse_qsl(search[1:], keep_blank_values=True))

    def _updated_search(self, values: Mapping[str, t.Any]) -> str:
        # query_params holds parsed values, encoding those again would
        # rewrite parameters this call does not touch (e.g. 02134 -> 2134)
        query: dict[str, t.Any] = self._raw_query()
        query.update(values)
        return '?' + urlparse.urlencode(query)

    def update_query(self, **kwargs: Mapping[str, t.Any]) -> None:
        self.search = self._updated_search(kwargs)

    def sync(
        self, parameterized: param.Parameterized, parameters: list[str] | dict[str, str] | None = None,
        on_error: Callable[[dict[str, t.Any]], None] | None = None, replace: bool = False
    ) -> None:
        """
        Syncs the parameters of a Parameterized object with the query
        parameters in the URL. If no parameters are supplied all
        writable parameters except the name (and parameters that cannot be synced
        with the URL) are synced.

        Parameters
        ----------
        parameterized (param.Parameterized):
          The Parameterized object to sync query parameters with
        parameters (list or dict):
          A list or dictionary specifying parameters to sync.
          If a dictionary is supplied it should define a mapping from
          the Parameterized's parameters to the names of the query
          parameters.
        on_error: (callable):
          Callback when syncing Parameterized with URL parameters
          fails. The callback is passed a dictionary of parameter
          values, which could not be applied.
        replace: (bool):
          Whether changes to the parameters replace the current entry
          in the browser history instead of adding one, e.g. for
          settings such as a theme, which Back should not step through.
          A batched update on one object adds a history entry unless all
          changed synced parameters use ``replace=True``.
        """
        explicit = bool(parameters)
        unsyncable = _unsyncable_params(parameterized.param.cls)
        # Values the URL can't represent (e.g. a pane's default_layout
        # class) would make the initial write and every update fail
        parameters = parameters or [
            p for p in parameterized.param
            if p != 'name' and p not in unsyncable
            and _writable(parameterized.param[p])
            and self._url_serializable(parameterized, p)
        ]
        if not isinstance(parameters, dict):
            parameters = dict(zip(parameters, parameters))
        if explicit:
            constant = [
                p for p in parameters
                if p in parameterized.param and not _writable(parameterized.param[p])
            ]
            if constant:
                raise ValueError(
                    f"Cannot sync constant parameter(s) {constant} of "
                    f"{type(parameterized).__name__} with the URL."
                )
            _check_syncable(parameterized, parameters)
        registration = _QuerySync(parameterized, parameters, replace, on_error)
        self._set_syncs(parameterized, [*self._synced, registration])
        if self._syncing:
            return
        with self._url_transaction(True):
            self._apply_url(search=self.search, registration=registration)
        # Publishing defaults here would make them look like app edits on the first browser report.
        if self._request_search is not None and not self._models:
            return
        query = {
            key: self._serialize_query_value(parameterized, name, value)
            for name, key in parameters.items()
            if (value := getattr(parameterized, name)) is not None
        }
        if query:
            with self._writing_url(True):
                self.update_query(**query)

    def unsync(self, parameterized: param.Parameterized, parameters: list[str] | None = None) -> None:
        """
        Unsyncs the parameters of the Parameterized with the query
        params in the URL. If no parameters are supplied all
        parameters except the name are unsynced.

        Parameters
        ----------
        parameterized (param.Parameterized):
          The Parameterized object to unsync query parameters with
        parameters (list):
          A list of parameters to unsync.
        """
        matches = [s for s in self._synced if s[0] is parameterized]
        if not matches:
            ptype = type(parameterized)
            raise ValueError(f"Cannot unsync {ptype} object since it "
                             "was never synced in the first place.")
        synced, unsynced = [], []
        for registration in self._synced:
            if registration.parameterized is not parameterized:
                synced.append(registration)
                continue
            remaining = {}
            for name, key in registration.parameters.items():
                if parameters is None or name in parameters:
                    unsynced.append(key)
                else:
                    remaining[name] = key
            if remaining:
                synced.append(registration._replace(parameters=remaining))
        self._set_syncs(parameterized, synced)
        query = {
            k: v for k, v in self._raw_query().items()
            if k not in unsynced
        }
        self._supplied_query.difference_update(unsynced)
        self._unsync_search = '?' + urlparse.urlencode(query) if query else ''
        try:
            self.search = self._unsync_search
        finally:
            self._unsync_search = None

    #----------------------------------------------------------------
    # Path routing
    #----------------------------------------------------------------

    def _anchor_path(self) -> None:
        pathname = self.pathname
        # Until the frontend reports it, the pathname is the one the
        # server received, which lacks the root path of a proxy.
        root = normalize_root_path(_proxy_root_path())
        if root and pathname != root and not pathname.startswith(f'{root}/'):
            pathname = f'{root}{pathname}'
        self._path_anchor = pathname
        self._depth = self._subpath_depth(pathname)

    @property
    def root(self) -> str:
        """
        The pathname the app is served on, without a trailing slash, e.g.
        ``/app``, or ``''`` for an app served on the root of the server.
        For an app served on its subpaths it excludes the subpath the page
        was loaded on, and it includes the prefix the server or a proxy
        serves the app under.
        """
        pathname = self._loaded_pathname
        if pathname is None:
            pathname = self.pathname if self._path_anchor is None else self._path_anchor
        parts = pathname.rstrip('/').split('/')
        removed = 0
        while len(parts) > 1 and removed < self._depth:
            removed += bool(parts.pop())
        while len(parts) > 1 and not parts[-1]:
            parts.pop()
        return '/'.join(parts)

    @property
    def path(self) -> str:
        """
        The pathname relative to the ``root`` the app is served on, e.g.
        ``/projects/alpha`` for ``/app/projects/alpha``, or ``/`` on the
        root itself.
        """
        root, pathname = self.root, self.pathname
        if root and (pathname == root or pathname.startswith(f'{root}/')):
            pathname = pathname[len(root):]
        return pathname or '/'

    @property
    def navigating(self) -> bool:
        """
        Whether the URL change being applied is a navigation the user
        made with the Back or Forward buttons of the browser, e.g. for a
        watcher of a synced parameter to tell it apart from a change the
        app made itself. The browser reports a click on a link to an
        anchor of the page the same way, so it counts as one.
        """
        return self._navigating

    def url(
        self, path: str = '/', query: Mapping[str, t.Any] | str | None = None,
        hash: str = '', absolute: bool = False
    ) -> str:
        """
        The URL of a page of the app, i.e. the path relative to the ``root``
        the app is served on, for links to the app that respect a prefix
        or proxy the app is served under.

        Parameters
        ----------
        path (str):
          The path relative to the root of the app, e.g. ``/projects/alpha``.
          It may not contain ``.`` or ``..`` segments, backslashes, control
          characters, ``?`` or ``#``, so that it cannot leave the root of
          the app; use ``query`` and ``hash`` for the latter two.
        query (dict or str):
          The query parameters, as a dictionary or an encoded string.
        hash (str):
          The fragment, with or without the leading ``#``.
        absolute (bool):
          Whether to include the protocol, host and port, e.g. for a link
          to share.
        """
        _validate_path(path)
        url = self.root + '/' + path.lstrip('/')
        if url != '/' and path in ('', '/'):
            url = url.rstrip('/')
        if query:
            query = query if isinstance(query, str) else urlparse.urlencode(query)
            url += '?' + query.lstrip('?')
        if hash:
            url += '#' + hash.lstrip('#')
        if absolute:
            host = self.hostname + (f':{self.port}' if self.port else '')
            url = f'{self.protocol}//{host}{url}'
        return url

    def navigate(
        self, path: str | None = None, query: Mapping[str, t.Any] | str | None = None,
        hash: str | None = None, replace: bool = False
    ) -> None:
        """
        Navigates to a page of the app in a single step of the browser
        history, updating the parameters synced with the path and query.

        Parameters
        ----------
        path (str):
          The path relative to the ``root`` the app is served on, e.g.
          ``/projects/alpha``. The current path if None. See ``url`` for
          the characters it may not contain.
        query (dict or str):
          The query parameters, replacing the current ones. The current
          query if None and none if empty.
        hash (str):
          The fragment, with or without the leading ``#``. The current
          one if None.
        replace (bool):
          Whether to replace the current entry in the browser history
          instead of adding one, e.g. to redirect.
        """
        changes = {}
        if path is not None:
            if self._loaded_pathname is None and self._path_anchor is None:
                _validate_path(path)
                self._anchor_path()
            changes['pathname'] = self.url(path)
        if query is not None:
            query = query if isinstance(query, str) else urlparse.urlencode(query)
            changes['search'] = '?' + query.lstrip('?') if query.lstrip('?') else ''
        if hash is not None:
            changes['hash'] = '#' + hash.lstrip('#') if hash.lstrip('#') else ''

        if self._syncing and self._redirects is not None:
            self._redirects.append(partial(self._navigate, changes, replace))
            return
        self._navigate(changes, replace)

    def _navigate(self, changes: dict[str, str], replace: bool) -> None:
        def update():
            with self._url_transaction(replace):
                navigating, self._navigating = self._navigating, False
                try:
                    self.param.update(**changes)
                finally:
                    self._navigating = navigating

        doc = state.curdoc
        syncing = self._param__private.syncing
        if doc is not None and doc.session_context and any(p in syncing for p in changes):
            # Changes made while a change from the frontend is applied,
            # e.g. undoing a Back navigation, are not sent back to it.
            doc.add_next_tick_callback(update)
            return
        session_docs = {
            model.document for model, _ in self._models.values()
            if model.document is not None and model.document.session_context
        }
        if len(session_docs) == 1:
            session_doc = session_docs.pop()
            if not state._unblocked(session_doc):
                # Called outside the session, e.g. from a thread, the
                # navigation and the corrections synced parameters make to
                # it have to reach the browser in one message, which writes
                # them as a single history entry.
                with set_curdoc(session_doc):
                    state.execute(update, schedule=True)
                return
        update()

    def _subpath_depth(self, pathname: str) -> int:
        """
        The number of segments of the pathname the route captured as its
        subpath. The route parameters are decoded, so an encoded slash
        in the pathname, e.g. ``/app/a%2Fb``, is one segment there but two
        in the parameter. The server truncates long route parameters, so
        that the subpath then only starts with the parameter and the
        deepest match below the route of the app is taken.
        """
        from .server import _MAX_ROUTE_PARAM_VALUE_CHARS, display_route
        app_route = _app_route()
        name = subpath_param(app_route)
        if app_route is None or name is None:
            return 0
        value = state.route_params.get(name, '')
        if not value:
            return 0
        parts = [urlparse.unquote(part) for part in pathname.split('/')]
        # Match before dropping empty pieces: a segment can decode entirely to slashes.
        if len(value) < _MAX_ROUTE_PARAM_VALUE_CHARS:
            remaining = len(value)
            for i in reversed(range(len(parts))):
                remaining -= len(parts[i])
                if remaining <= 0:
                    if '/'.join(parts[i:]) == value:
                        return sum(bool(part) for part in parts[i:])
                    break
                remaining -= 1
        decoded = [part for part in value.split('/') if part]
        if not decoded:
            return 0
        pieces = [[piece for piece in part.split('/') if piece] for part in parts if part]

        def tail(depth: int) -> list[str]:
            return [piece for part in pieces[len(pieces)-depth:] for piece in part]

        if len(value) >= _MAX_ROUTE_PARAM_VALUE_CHARS:
            *head, last = decoded
            route_depth = len([part for part in display_route(app_route).split('/') if part])
            for depth in reversed(range(1, len(pieces) - route_depth + 1)):
                candidate = tail(depth)
                if (
                    len(candidate) >= len(decoded) and candidate[:len(head)] == head
                    and candidate[len(head)].startswith(last)
                ):
                    return depth
        count = 0
        for depth in range(1, len(pieces) + 1):
            count += len(pieces[-depth])
            if count == len(decoded) and tail(depth) == decoded:
                return depth
            elif count > len(decoded):
                break
        return len(decoded)

    def _route_values(self, pathname: str) -> dict[str, str] | None:
        """
        The raw values of the parameters a pathname encodes, or None if it
        is not a path of the synced route.
        """
        route = self._path_route
        assert route is not None
        root = self.root
        prefix = root.split('/') if root else ['']
        parts = pathname.split('/')
        if parts[:len(prefix)] != prefix:
            return None
        rel = [urlparse.unquote(part) for part in parts[len(prefix):]]
        while rel and not rel[-1]:
            rel.pop()
        values = {}
        for i, (name, is_param, is_path) in enumerate(route.segments):
            if i >= len(rel):
                break
            if not is_param:
                if rel[i] != name:
                    return None
            elif is_path:
                values[name] = '/'.join(rel[i:])
                break
            else:
                values[name] = rel[i]
        else:
            if len(rel) > len(route.segments):
                return None
        return values

    def _render_path(self) -> str | None:
        """
        The pathname the synced parameters encode, or None if a value
        has a ``.`` or ``..`` segment, which a browser removes from the
        path, so that it could leave the root of the app.
        """
        route = self._path_route
        assert route is not None
        obj = route.parameterized
        parts: list[str] = []
        literals: list[str] = []
        for name, is_param, is_path in route.segments:
            if not is_param:
                literals.append(urlparse.quote(name, safe=''))
                continue
            value = getattr(obj, name)
            if value is None or (isinstance(value, str) and value == ''):
                break
            segment = _path_segment(obj.param[name], value)
            if _has_dot_segment(segment):
                log.warning(
                    "The value %r of %r is not written to the path because it "
                    'contains a "." or ".." segment, which could leave the root of '
                    "the app.", value, name
                )
                return None
            encoded = urlparse.quote(segment, safe='/' if is_path else '')
            if is_path:
                # A leading slash would add an empty segment, and on an app
                # served on the root of the server make the pathname start
                # with "//", which a browser reads as the host of another
                # origin. An encoded slash is decoded to the same value.
                stripped = encoded.lstrip('/')
                encoded = '%2F' * (len(encoded) - len(stripped)) + stripped
                stripped = encoded.rstrip('/')
                encoded = stripped + '%2F' * (len(encoded) - len(stripped))
            parts += literals + [encoded]
            literals = []
        else:
            parts += literals
        root = self.root
        pathname = f"{root}/{'/'.join(parts)}" if parts else (root or '/')
        if pathname.startswith('//'):
            log.warning(
                "The path %r is not written to the URL because a browser "
                "reads a path starting with '//' as another host.", pathname
            )
            return None
        return pathname

    def _warn_reserved(self, pathname: str) -> None:
        segments = [seg for seg in pathname[len(self.root):].split('/') if seg]
        if not segments or pathname in self._reserved_warned:
            return
        if segments[-1] in _RESERVED_LAST_SEGMENTS or segments[0] == _RESERVED_FIRST_SEGMENT:
            self._reserved_warned.add(pathname)
            log.warning(
                "The path %r is handled by the server rather than the app, "
                "which serves %s, so reloading it does not show the app. "
                "Avoid a path that ends in %s or starts with %r.",
                pathname, _RESERVED_DOC, ' or '.join(map(repr, _RESERVED_LAST_SEGMENTS)),
                _RESERVED_FIRST_SEGMENT
            )

    def _apply_path(self, pathname: str, route: _PathRoute) -> dict[str, t.Any] | None:
        values = self._route_values(pathname)
        if values is None:
            self._not_found()
            return None
        if unsafe := {name: value for name, value in values.items() if _has_dot_segment(value)}:
            self._not_found()
            if route.on_error:
                route.on_error(unsafe)
            else:
                log.warning(
                    'The path %r is not applied because it contains a "." or ".." '
                    "segment, which could leave the root of the app.", pathname
                )
            return None
        obj = route.parameterized
        mapped = {}
        for name, is_param, _ in route.segments:
            if not is_param:
                continue
            if name in values:
                value = _path_value(obj.param[name], values[name])
            else:
                value = route.defaults[name]
            try:
                equal = is_equal(value, getattr(obj, name))
            except Exception:
                equal = False
            if not equal:
                mapped[name] = value
        if not mapped:
            return None
        if self._reporting_loaded_path():
            # The frontend reports the URL it loaded, which the path was
            # already applied from, so the parameters differ because the
            # app changed them since and the URL has to follow them.
            self._schedule_path_write()
            return None
        try:
            _apply_url_params(obj, mapped)
        except Exception as e:
            self._not_found()
            if route.on_error:
                route.on_error(mapped)
            else:
                log.warning("The path %r does not map to the parameters: %s", pathname, e)
            return None
        return mapped

    def _not_found(self) -> None:
        try:
            state.set_response_status(404)
        except RuntimeError:
            pass

    def _schedule_path_write(self) -> None:
        def write():
            if self._path_route is None:
                return
            pathname = self._render_path()
            if pathname is not None and pathname != self.pathname:
                with self._writing_url(True):
                    self.pathname = pathname
        doc = state.curdoc
        if doc is not None and doc.session_context:
            # Changes made while the frontend change is applied are not
            # sent back to it.
            doc.add_next_tick_callback(write)
        else:
            write()

    def sync_path(
        self, parameterized: param.Parameterized, route: str,
        on_error: Callable[[dict[str, t.Any]], None] | None = None, replace: bool = False
    ) -> None:
        """
        Syncs parameters of a Parameterized object with the path of the
        URL below the path the app is served on, so that e.g. the page
        an app shows can be bookmarked, reloaded and navigated with the
        Back and Forward buttons of the browser.

        The route lists the segments of the path, where ``{name}`` stands
        for the value of a parameter and other segments are literal, e.g.
        ``'/{project}/{view}'`` or ``'/user/{user}'``. A final segment
        ``{name:path}`` takes the remainder of the path, slashes included,
        where leading and trailing slashes are encoded as ``%2F`` so the
        path cannot start with ``//`` or lose trailing slashes on reload.
        The path ends before the first parameter that is None or empty,
        and literal segments after the last parameter are only included
        when every parameter is set. Parameters a path omits take the
        values they had when synced. A value with a ``.`` or ``..``
        segment, which browsers remove from a path, is not written to the
        URL, and a path with one is not applied but treated like a value
        the parameter rejects.

        For a reload to find the app again, serve it on the paths below
        its route with ``panel serve app.py --subpaths`` or
        ``pn.serve(app, subpaths=True)``.

        Parameters
        ----------
        parameterized (param.Parameterized):
          The Parameterized object to sync the path with.
        route (str):
          The segments of the path relative to the app.
        on_error: (callable):
          Callback when applying a path to the parameters fails. The
          callback is passed a dictionary of the values that could not be
          applied. Without it the parameters keep their values and a
          warning is logged.
        replace: (bool):
          Whether changes to the parameters replace the current entry in
          the browser history instead of adding one.

        A path the route does not match, e.g. ``/app/projects/alpha/extra``,
        or that holds a value a parameter rejects, e.g. a project that is
        not one of the objects of a ``Selector``, sets the status of the
        response serving the page to 404 with
        ``pn.state.set_response_status``. The app is still rendered, so it
        can show its own not-found page.
        """
        if self._path_route is not None:
            raise ValueError(
                "The location is already synced with a path, call unsync_path "
                "before syncing another one."
            )
        segments = _parse_route(route, parameterized)
        names = [name for name, is_param, _ in segments if is_param]
        if self._loaded_pathname is None and self._path_anchor is None:
            self._anchor_path()
        app_route = _app_route()
        if app_route is not None and subpath_param(app_route) is None:
            log.warning(
                "The app served on %r syncs its URL path, but is not served on the "
                "paths below its route, so reloading a page it navigated to will "
                "not find it. Serve it with `panel serve --subpaths`, "
                "`pn.serve(..., subpaths=True)` or on a route ending in "
                "'{subpath:path}'.", app_route
            )
        elif app_route is None and state._is_pyodide and 'pyodide' not in _WARNED:
            _WARNED.add('pyodide')
            log.warning(
                "The app syncs its URL path in the browser, where it is not "
                "served by a Panel server, so the path is appended to the URL of "
                "the page, e.g. /app.html/projects/alpha, which the web server "
                "will not find on a reload. Sync the state with the query instead "
                "using pn.state.location.sync."
            )
        self._path_route = _PathRoute(
            parameterized, segments, {name: getattr(parameterized, name) for name in names},
            on_error, replace
        )
        self._set_syncs(parameterized, self._synced)
        if not self._syncing:
            with self._url_transaction(True):
                self._apply_url(pathname=self.pathname, search=self.search, initial_path=True)

    def unsync_path(self) -> None:
        """
        Stops syncing the path of the URL with the parameters it was
        synced with by ``sync_path``.
        """
        route = self._path_route
        if route is None:
            raise ValueError("The location is not synced with a path.")
        self._path_route = None
        self._set_syncs(route.parameterized, self._synced)
