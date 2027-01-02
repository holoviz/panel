import asyncio
import datetime as dt
import gc
import pathlib
import pickle
import urllib.parse as urlparse

from types import SimpleNamespace

import numpy as np
import pandas as pd
import param
import pytest

from bokeh.document import Document
from bokeh.server.contexts import _RequestProxy
from tornado.httputil import HTTPHeaders, HTTPServerRequest, RequestStartLine

from panel._param import Margin
from panel.io.location import (
    Location, _deserialize, _get_location_params, _validate_softbounds,
)
from panel.io.state import set_curdoc, state
from panel.tests.util import serve_and_request, wait_until
from panel.util import edit_readonly, parse_query


def _request_proxy(uri, host='localhost'):
    request = HTTPServerRequest(
        start_line=RequestStartLine('GET', uri, 'HTTP/1.1'),
        headers=HTTPHeaders({'Host': host}),
    )
    return _RequestProxy(request)


@pytest.fixture
def location():
    loc = Location()
    with edit_readonly(loc):
        loc.href = "http://localhost:5006"
        loc.hostname = "localhost"
        loc.pathname = ""
        loc.protocol = 'http'
        loc.search = ""
        loc.hash = ""
    return loc


@pytest.fixture
def location_document(server_document):
    context = server_document.session_context
    context.server_context = None
    # Mock's own RLock lacks locked() before Python 3.14, unlike Bokeh's session lock.
    context.session._lock = asyncio.Lock()
    context.session._subscribed_connections = set()
    context.session._pending_writes = []
    return server_document


class SyncParameterized(param.Parameterized):

    integer = param.Integer(default=None)

    string = param.String(default=None)

    dataframe = param.DataFrame(default=None)


def test_location_update_query(location):
    location.update_query(a=1)
    assert location.search == "?a=1"
    location.update_query(b='c')
    assert location.search == "?a=1&b=c"

@pytest.mark.parametrize('search', ['?zip=02134', '?debug=true', '?x=1e3', '?price=1.50'])
def test_location_update_query_preserves_other_params(location, search):
    location.search = search
    location.update_query(page='2')
    assert location.search == f"{search}&page=2"

def test_location_sync_unsync_preserves_other_params(location):
    location.search = "?zip=02134"
    p = SyncParameterized(integer=1)
    location.sync(p, ['integer'])
    assert location.search == "?zip=02134&integer=1"
    p.integer = 2
    assert location.search == "?zip=02134&integer=2"
    location.unsync(p)
    assert location.search == "?zip=02134"

def test_location_sync_blank_query_value(location):
    obj = SyncParameterized(string='', integer=1)
    location.sync(obj, {'string': 'term'})
    location.sync(obj, ['integer'])
    assert location.search == '?term=&integer=1'
    obj.string = 'panel'
    location._process_events({'search': '?integer=1', 'navigation': 1})
    assert obj.string == 'panel'
    location._process_events({'search': '?term=&integer=1', 'navigation': 2})
    assert obj.string == ''
    location.unsync(obj, ['integer'])
    assert location.search == '?term='


def test_location_query_params_omits_blank_values(location):
    location.search = '?term=&integer=1'
    assert location.query_params == {'integer': 1}


@pytest.mark.parametrize('from_request, values', [(False, [2]), (True, [2]), (True, [2, 1])])
async def test_location_initial_query_does_not_overwrite_onload(location_document, location, from_request, values):
    """A delayed startup restore must not replace an onload push, even to the same URL."""
    if from_request:
        location_document.session_context.request = _request_proxy('/app')
        location = state.location
    obj = SyncParameterized()
    location.sync(obj, ['integer'])
    obj.integer = 1
    model = location.get_root(location_document)

    def onload():
        for value in values:
            obj.integer = value

    state.onload(onload)
    model.search = ''
    timeout, = location_document.session_callbacks
    await timeout.callback()
    pending = location_document.session_callbacks
    if from_request:
        assert pending
    state._on_load(location_document)
    expected = f'?integer={values[-1]}'
    assert model.search == expected
    for callback in pending:
        callback.callback()

    assert model.search == location.search == expected
    assert model.replace is False


@pytest.mark.parametrize('search', ['', '?integer=01'])
def test_location_initial_query_does_not_publish_defaults(search):
    location = Location.from_request(_request_proxy('/app' + search))
    obj = SyncParameterized(integer=1, string='abc')
    location.sync(obj)
    writes = []
    location.param.watch(lambda e: writes.append(e.new), 'search', onlychanged=False)
    location._process_events({'search': search})
    assert location.search == search
    assert writes == []


def test_location_initial_query_only_publishes_app_changes():
    location = Location.from_request(_request_proxy('/app?integer=01'))
    obj = SyncParameterized(integer=1, string='abc')
    location.sync(obj, ['string'])
    obj.string = 'changed'
    location.sync(obj, ['integer'])
    location._process_events({'search': '?integer=01'})
    assert location.search == '?integer=01&string=changed'


def test_location_initial_query_does_not_reload_construction_changes():
    location = Location.from_request(_request_proxy('/app?integer=1'))
    location.reload = True
    obj = SyncParameterized()
    location.sync(obj, ['integer'])
    obj.integer = 2
    location._process_events({'search': '?integer=1'})
    assert (location.search, obj.integer) == ('?integer=1', 1)


@pytest.mark.parametrize('onload', [False, True])
async def test_location_initial_query_keeps_construction_changes(location_document, onload):
    location_document.session_context.request = _request_proxy('/app?q=1&other=03')
    location = state.location
    obj = SyncParameterized()
    location.sync(obj, {'integer': 'q'})
    assert obj.integer == 1
    obj.integer = 2
    model = location.get_root(location_document)
    model.search = '?q=1&other=03'
    timeout, = location_document.session_callbacks
    if onload:
        state._on_load(location_document)
    await timeout.callback()
    for callback in location_document.session_callbacks:
        callback.callback()
    assert obj.integer == 2
    assert model.search == location.search == '?q=2&other=03'
    assert model.replace is True
    location._process_events({'search': '?q=1&other=03', 'navigation': 1})
    assert obj.integer == 1


def test_location_initial_query_keeps_unsynced_redirect():
    location = Location.from_request(_request_proxy('/app'))
    location.navigate('/login', query='reason=auth', replace=True)
    location._process_events({'search': ''})
    assert location.search == '?reason=auth'
    location._process_events({'search': '', 'navigation': 1})
    assert location.search == ''


def test_location_first_query_after_load_can_restore_request_value(location_document):
    """An exact match at startup sends no initial patch from the browser."""
    location_document.session_context.request = _request_proxy('/app?q=1')
    location = state.location
    obj = SyncParameterized()
    location.sync(obj, {'integer': 'q'})
    state._on_load(location_document)
    obj.integer = 2
    location._process_events({'search': '?q=1'})
    assert (obj.integer, location.search) == (1, '?q=1')


@pytest.mark.parametrize(('reported', 'expected'), [(True, 1), (False, 2)])
def test_location_first_report_without_search_ends_startup(reported, expected):
    location = Location.from_request(_request_proxy('/app?q=1'))
    obj = SyncParameterized()
    location.sync(obj, {'integer': 'q'})
    if reported:
        location._process_events({'href': 'http://localhost/app?q=1'})
    obj.integer = 2
    location._process_events({'search': '?q=1'})
    assert (obj.integer, location.search) == (expected, f'?q={expected}')


def test_location_first_client_query_applies_without_request(location):
    obj = SyncParameterized(integer=2)
    location.sync(obj, ['integer'])
    location._process_events({'search': '?integer=1'})
    assert obj.integer == 1


def test_location_sync_no_initial_values(location):
    obj = SyncParameterized()
    location.sync(obj, ['integer'])
    assert location.search == ''
    obj.integer = 1
    assert location.search == '?integer=1'


def test_location_sync_query_init(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p)
    assert location.search == "?integer=1&string=abc"
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

def test_location_unsync(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p)
    assert location.search == "?integer=1&string=abc"
    location.unsync(p)
    assert location.search == ""
    location.update_query(integer=2, string='def')
    assert p.integer == 1
    assert p.string == "abc"
    p.integer = 3
    p.string = "ghi"
    assert location.search == "?integer=2&string=def"

def test_location_unsync_partial(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p)
    assert location.search == "?integer=1&string=abc"
    location.unsync(p, ['string'])
    assert location.search == "?integer=1"
    location.update_query(integer=2, string='def')
    assert p.integer == 2
    assert p.string == "abc"
    p.integer = 3
    p.string = "ghi"
    assert location.search == "?integer=3&string=def"

def test_location_unsync_keeps_pending_search_changes(location):
    obj = SyncParameterized(integer=1, string='abc')
    location.sync(obj, ['integer', 'string'])
    with param.parameterized.batch_call_watchers(location):
        location.search = '?integer=2&string=abc'
        location.unsync(obj, ['string'])
    assert (location.search, obj.integer) == ('?integer=2', 2)


def test_location_unsync_keeps_updates_from_search_watchers(location):
    obj = SyncParameterized(integer=1, string='abc')
    location.sync(obj, ['integer', 'string'])
    location.param.watch(lambda e: setattr(obj, 'integer', 2), 'search')
    location.unsync(obj, ['string'])
    assert location.search == '?integer=2'


def test_location_sync_query_init_partial(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p, ['integer'])
    assert location.search == "?integer=1"
    location.unsync(p)
    assert location._synced == []

def test_location_sync_query_init_rename(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p, {'integer': 'int', 'string': 'str'})
    assert location.search == "?int=1&str=abc"
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

def test_location_sync_query_init_negative_integer(location):
    location.search = "?integer=-3"
    p = SyncParameterized()
    location.sync(p, ['integer'])
    assert p.integer == -3
    assert location.search == "?integer=-3"

@pytest.mark.parametrize('value', ['007', '-3', '1.5', 'true', '[1, 2]', '{"a": 1}'])
def test_location_sync_param_init_string_not_parsed(location, value):
    location.update_query(string=value)
    search = location.search
    p = SyncParameterized()
    location.sync(p, ['string'])
    assert p.string == value
    assert location.search == search

@pytest.mark.parametrize(('value', 'expected'), [('03', '03'), ('3', '3'), ('2', 2), ('[draft', '[draft')])
def test_location_sync_raw_strings_and_selector_options(value, expected):
    class Settings(param.Parameterized):
        view = param.Selector(default='01', objects=['01', '03', 3, '3', 2, '[draft'])
        q = param.String('a')

    obj = Settings()
    location = Location(search='?' + urlparse.urlencode({'q': '[draft', 'view': value}))
    location.sync(obj)
    assert (obj.q, obj.view) == ('[draft', expected)
    obj.q = '{notes'
    target = Settings()
    Location(search=location.search).sync(target)
    assert (target.q, target.view) == ('{notes', expected)


@pytest.mark.parametrize('path', [False, True])
def test_location_sync_selector_with_cleared_options(location, path):
    class Settings(param.Parameterized):
        view = param.Selector(default=1, objects=[1, 2])

    obj = Settings()
    obj.param.view.objects = None
    errors = []
    if path:
        location.sync_path(obj, '/{view}', on_error=errors.append)
        location.navigate('/2')
    else:
        location.sync(obj, ['view'], on_error=errors.append)
        location.navigate(query='view=2')
    assert errors == [{'view': 2}]
    assert obj.view == 1


def test_location_sync_string_is_not_a_collection_of_options(location):
    class Settings(param.Parameterized):
        value = param.Integer(default=1)
        values = '03'

    obj = Settings()
    location.search = '?value=0'
    location.sync(obj, ['value'])
    assert obj.value == 0


def test_location_sync_query(location):
    p = SyncParameterized()
    location.sync(p)
    p.integer = 2
    assert location.search == "?integer=2"
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

def test_location_sync_same_object_multiple_calls(location):
    p = SyncParameterized(integer=1, string='abc')
    location.sync(p, ['integer'])
    location.sync(p, ['string'])

    p.string = 'def'
    assert location.search == "?integer=1&string=def"
    p.integer = 2
    assert location.search == "?integer=2&string=def"

    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

def test_location_sync_param_init(location):
    p = SyncParameterized()
    location.search = "?integer=1&string=abc"
    location.sync(p)
    assert p.integer == 1
    assert p.string == "abc"
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

@pytest.mark.parametrize('query', ['x=b&kind=bad', 'kind=bad&x=b'])
@pytest.mark.parametrize('flag', ['constant', 'readonly'])
def test_location_sync_skips_implicit_constants(location, query, flag):
    class Settings(param.Parameterized):
        x = param.String('a')
        kind = param.String('fixed', **{flag: True})

    obj = Settings()
    changes = []
    obj.param.watch(changes.append, 'x')
    location.search = f'?{query}&other=1'
    location.sync(obj)
    assert (obj.x, obj.kind) == ('b', 'fixed')
    assert [e.new for e in changes] == ['b']
    assert location.query_params == {'x': 'b', 'kind': 'bad', 'other': 1}
    location.unsync(obj)
    assert location.query_params == {'kind': 'bad', 'other': 1}


@pytest.mark.parametrize('flag', ['constant', 'readonly'])
def test_location_sync_rejects_batch_when_parameter_becomes_constant(location, flag):
    obj = SyncParameterized(integer=1, string='a')
    errors, changes = [], []
    obj.param.watch(changes.append, 'integer')
    location.sync(obj, ['integer', 'string'], on_error=errors.append)
    setattr(obj.param.string, flag, True)
    location.search = '?integer=2&string=b'
    assert (obj.integer, obj.string) == (1, 'a')
    assert changes == []
    assert errors == [{'integer': 2, 'string': 'b'}]


def test_location_sync_readonly_set_before_registration(location):
    obj = SyncParameterized(integer=1, string='fixed')
    obj.param.string.readonly = True
    with pytest.raises(ValueError, match='string'):
        location.sync(obj, ['string'])
    with pytest.raises(ValueError, match='string'):
        location.sync_path(obj, '/{string}')
    location.search = '?integer=2&string=bad'
    location.sync(obj)
    assert (obj.integer, obj.string) == (2, 'fixed')
    assert location.search == '?integer=2&string=bad'


def test_location_sync_constant_parameter_raises(location):
    class Constant(param.Parameterized):
        fixed = param.Integer(default=1, constant=True)

    with pytest.raises(ValueError, match="constant"):
        location.sync(Constant(), {'fixed': 'fixed'})
    assert location._synced == []

def test_location_sync_unknown_parameter_keeps_param_error(location):
    p = SyncParameterized()
    with pytest.raises(ValueError, match="nope"):
        location.sync(p, {'nope': 'x'})

def test_location_noop_search_does_not_repeat_error(location):
    errors = []
    other = SyncParameterized()
    location.sync(other, ['string'])
    location.sync(SyncParameterized(), ['integer'], on_error=errors.append)
    location.search = '?integer=bad'
    location.update_query()
    location.unsync(other)
    assert errors == [{'integer': 'bad'}]


def test_location_registration_changes_do_not_retry_invalid_query(location):
    location.search = '?integer=bad'
    errors = []
    obj = SyncParameterized()
    location.sync(obj, ['integer'], on_error=errors.append)
    other = SyncParameterized(string='abc')
    model = location.get_root(Document())
    location.sync(other, {'string': 'q'})
    assert (model.search, model.replace) == ('?integer=bad&q=abc', True)
    location.unsync(other)
    assert (model.search, model.replace) == ('?integer=bad', False)
    assert errors == [{'integer': 'bad'}]
    location.search = '?integer=2'
    assert obj.integer == 2


def test_location_sync_new_registration_can_correct_existing_owner(location):
    location.search = '?string=beta'
    other = SyncParameterized(integer=1)
    location.sync(other, ['integer'])
    obj = SyncParameterized()
    obj.param.watch(lambda e: setattr(other, 'integer', 2), 'string')
    location.sync(obj, ['string'])
    assert (obj.string, other.integer) == ('beta', 2)
    assert location.search == '?string=beta&integer=2'


def test_location_sync_on_error(location):
    p = SyncParameterized(string='abc')
    changes = []
    def on_error(change):
        changes.append(change)
    location.sync(p, on_error=on_error)
    location.search = "?integer=a&string=abc"
    assert changes == [{'integer': 'a'}]
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

@pytest.mark.parametrize('value', ['-1', '11'])
@pytest.mark.parametrize('widget', ['IntSlider', 'EditableIntSlider'])
def test_location_sync_ignores_out_of_bounds_slider_value(location, widget, value):
    from panel.widgets import EditableIntSlider, IntSlider

    widget_type = {'IntSlider': IntSlider, 'EditableIntSlider': EditableIntSlider}[widget]
    slider = widget_type(start=0, end=10)
    location.search = f'?value={value}'
    location.sync(slider, {'value': 'value'})

    assert slider.value == 0
    assert parse_query(location.search) == {'value': 0}

    location.search = f'?value={value}'
    assert slider.value == 0


def test_validate_softbounds_ignores_incomparable_value():
    parameter = param.Number(softbounds=(0, 10))
    _validate_softbounds(parameter, 'not-a-number')


def test_location_sync_param_init_partial(location):
    p = SyncParameterized()
    location.search = "?integer=1&string=abc"
    location.sync(p, ['integer'])
    assert p.integer == 1
    assert p.string is None
    location.unsync(p)
    assert location._synced == []
    assert location.search == "?string=abc"

def test_location_sync_param_init_rename(location):
    p = SyncParameterized()
    location.search = "?int=1&str=abc"
    location.sync(p, {'integer': 'int', 'string': 'str'})
    assert p.integer == 1
    assert p.string == 'abc'
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

def test_location_sync_param_update(location):
    p = SyncParameterized()
    location.sync(p)
    location.search = "?integer=1&string=abc"
    assert p.integer == 1
    assert p.string == "abc"
    location.unsync(p)
    assert location._synced == []
    assert location.search == ""

@pytest.mark.parametrize(('host', 'hostname', 'port'), [
    ('[::1]', '[::1]', ''),
    ('[::1]:5006', '[::1]', '5006'),
    ('[2001:db8::1]:8080', '[2001:db8::1]', '8080'),
    ('localhost:5006', 'localhost', '5006'),
    ('::ffff:127.0.0.1', '127.0.0.1', ''),
    ('::1', 'localhost', ''),
])
def test_location_request_host(host, hostname, port):
    location = Location.from_request(_request_proxy('/app', host=host))
    assert (location.hostname, location.port) == (hostname, port)
    authority = f'{hostname}:{port}' if port else hostname
    assert location.href == location.url(absolute=True) == f'http://{authority}/app'


@pytest.mark.parametrize(('protocol', 'upgrade', 'uri', 'expected'), [
    ('http', False, '/app/ws?view=ws', 'http://localhost/app/ws?view=ws'),
    ('http', True, '/ws', 'http://localhost/'),
    ('https', True, '/prefix/app/a%2Fb/ws?next=/ws', 'https://localhost/prefix/app/a%2Fb?next=/ws'),
    ('ws', False, '/app/ws', 'http://localhost/app'),
    ('wss', False, '/app/ws/ws', 'https://localhost/app/ws'),
])
def test_location_uses_page_url_when_websocket_creates_session(protocol, upgrade, uri, expected):
    request = _request_proxy(uri)
    request._request.protocol = protocol
    if upgrade:
        request.headers['Upgrade'] = 'websocket'
    location = Location.from_request(request)
    assert location.href == expected


def test_server_location_populate_from_request():
    locs = []

    def app():
        loc = state.location
        locs.append(loc)
        return '# Location Test'

    request = serve_and_request(app, suffix='?foo=1')

    wait_until(lambda: len(locs) == 1)

    loc = locs[0]
    assert loc.href == request.url
    assert loc.protocol == 'http:'
    assert loc.hostname == '127.0.0.1'
    assert loc.pathname == '/'
    assert loc.search == '?foo=1'

def test_iframe_srcdoc_location():
    Location(pathname="srcdoc")

@pytest.fixture
def dataframe():
    return pd.DataFrame({"x": [1]})

def test_location_sync_from_dataframe(location, dataframe):
    p = SyncParameterized(dataframe=dataframe)
    location.sync(p)
    assert location.search == "?dataframe=%5B%7B%22x%22%3A+1%7D%5D"

def test_location_sync_to_dataframe(location, dataframe):
    p = SyncParameterized()
    location.search = "?dataframe=%5B%7B%22x%22%3A+1%7D%5D"
    location.sync(p)
    pd.testing.assert_frame_equal(p.dataframe, dataframe)

def test_location_sync_to_dataframe_with_initial_value(location, dataframe):
    p = SyncParameterized(dataframe=pd.DataFrame({"y": [2]}))
    location.search = "?dataframe=%5B%7B%22x%22%3A+1%7D%5D"
    location.sync(p)
    pd.testing.assert_frame_equal(p.dataframe, dataframe)


class _PickleMarker:

    def __init__(self, path):
        self.path = path

    def __reduce__(self):
        return (pathlib.Path.write_text, (self.path, 'unpickled'))


class PathParameterized(param.Parameterized):

    dataframe = param.DataFrame(default=pd.DataFrame({"x": [1]}))

    array = param.Array(default=np.array([1, 2]))

    if hasattr(param, 'DataFrameLike'):
        dataframe_like = param.DataFrameLike(default=pd.DataFrame({"x": [1]}))


@pytest.fixture
def data_files(tmp_path):
    pd.DataFrame({"secret": [42]}).to_csv(tmp_path / 'data.csv', index=False)
    np.save(tmp_path / 'data.npy', np.array([42, 43]))
    np.savetxt(tmp_path / 'data.txt', np.array([42, 43]))
    with open(tmp_path / 'data.pkl', 'wb') as f:
        pickle.dump(_PickleMarker(tmp_path / 'marker.txt'), f)
    return tmp_path

@pytest.mark.parametrize('pname,filename', [
    ('dataframe', 'data.csv'), ('dataframe', 'data.pkl'),
    ('array', 'data.npy'), ('array', 'data.txt'),
    pytest.param('dataframe_like', 'data.pkl', marks=pytest.mark.skipif(
        not hasattr(param, 'DataFrameLike'), reason='requires param.DataFrameLike'
    )),
])
@pytest.mark.parametrize('on_init', [True, False])
def test_location_sync_does_not_load_path(location, data_files, pname, filename, on_init):
    p = PathParameterized()
    original = getattr(p, pname)
    errors = []
    query = urlparse.urlencode({pname: str(data_files / filename)})
    if on_init:
        location.search = f'?{query}'
    location.sync(p, [pname], on_error=errors.append)
    if not on_init:
        location.search = f'?{query}'
    assert getattr(p, pname) is original
    assert errors == [{pname: str(data_files / filename)}]
    assert not (data_files / 'marker.txt').exists()

def test_location_sync_round_trip(location):
    class Values(param.Parameterized):
        integer = param.Integer(default=0)
        number = param.Number(default=0.0)
        string = param.String(default='')
        boolean = param.Boolean(default=False)
        items = param.List(default=[])
        selector = param.Selector(default='a', objects=['a', 'b'])
        range = param.Range(default=(0, 1))
        date = param.Date(default=dt.datetime(2020, 1, 1))
        cal_date = param.CalendarDate(default=dt.date(2020, 1, 1))
        date_range = param.DateRange(default=(dt.datetime(2020, 1, 1), dt.datetime(2020, 1, 2)))
        cal_date_range = param.CalendarDateRange(default=(dt.date(2020, 1, 1), dt.date(2020, 1, 2)))
        dataframe = param.DataFrame(default=pd.DataFrame({"x": [1]}))
        array = param.Array(default=np.array([1, 2]))

    source = Values()
    location.sync(source)
    source.param.update(
        integer=3, number=2.5, string='/etc/passwd', boolean=True,
        items=[1, 'b'], selector='b', range=(2, 5),
        date=dt.datetime(2021, 2, 3, 4, 5), cal_date=dt.date(2021, 2, 3),
        date_range=(dt.datetime(2021, 1, 1), dt.datetime(2021, 1, 2, 3)),
        cal_date_range=(dt.date(2021, 1, 1), dt.date(2021, 1, 2)),
        dataframe=pd.DataFrame({"x": [3, 4], "y": ['a', 'b']}),
        array=np.array([[1.5, 2.5]]),
    )

    target = Values()
    Location(search=location.search).sync(target)

    for pname in Values.param:
        if pname in ('name', 'dataframe', 'array'):
            continue
        assert getattr(target, pname) == getattr(source, pname), pname
    pd.testing.assert_frame_equal(target.dataframe, source.dataframe)
    np.testing.assert_array_equal(target.array, source.array)

def test_location_sync_none_round_trip(location):
    class Nullable(param.Parameterized):
        tuple = param.Tuple(default=(1, 2), allow_None=True)
        range = param.Range(default=(0, 1), allow_None=True)
        date = param.Date(default=dt.datetime(2020, 1, 1), allow_None=True)
        date_range = param.DateRange(
            default=(dt.datetime(2020, 1, 1), dt.datetime(2020, 1, 2)), allow_None=True
        )
        cal_date_range = param.CalendarDateRange(
            default=(dt.date(2020, 1, 1), dt.date(2020, 1, 2)), allow_None=True
        )
        dataframe = param.DataFrame(default=pd.DataFrame({"x": [1]}), allow_None=True)
        array = param.Array(default=np.array([1, 2]), allow_None=True)
        margin = Margin(default=5, allow_None=True)

    source = Nullable()
    location.sync(source)
    source.param.update(**{p: None for p in Nullable.param if p != 'name'})
    assert all(f'{p}=null' in location.search for p in Nullable.param if p != 'name')

    target = Nullable()
    errors = []
    Location(search=location.search).sync(target, on_error=errors.append)
    assert errors == []
    for pname in Nullable.param:
        if pname != 'name':
            assert getattr(target, pname) is None, pname

@pytest.mark.parametrize('value', ['null', '/etc/passwd', 'data.pkl'])
def test_location_sync_unknown_deserialize_not_called_with_string(location, value):
    calls = []

    class Classmethod(param.Parameter):
        @classmethod
        def deserialize(cls, value):
            calls.append(value)
            return value

    class Staticmethod(param.Parameter):
        @staticmethod
        def deserialize(value):
            calls.append(value)
            return value

    class Custom(param.Parameterized):
        cls_method = Classmethod(default=0)
        static_method = Staticmethod(default=0)

    p = Custom()
    location.search = '?' + urlparse.urlencode({'cls_method': value, 'static_method': value})
    location.sync(p)
    assert calls == []
    expected = None if value == 'null' else value
    assert p.cls_method == expected
    assert p.static_method == expected
    assert _deserialize(Custom.param.static_method, value) == expected


@pytest.mark.parametrize(("protocol", "host", "uri", "expected"), [
    # Started with the command fastapi dev script.py on local laptop
    (
        "http", "127.0.0.1", "/panel",
        {'protocol': 'http:', 'hostname': '127.0.0.1', 'pathname': '/panel', 'href': 'http://127.0.0.1/panel'}
    ),
    # Started with the command fastapi dev script.py --root-path /some/path in VS Code terminal on JupyterHub
    (
        "http", "::ffff:172.20.0.233", "https,http://sub.domain.dk/some/path/panel",
        # I believe the below should be the result. But do not know for sure
        {"protocol": "http:", "hostname": "172.20.0.233", "pathname": "/some/path/panel", 'href': 'http://172.20.0.233/some/path/panel'}
    )
])
def test_get_location_params(protocol, host, uri, expected):
    params = _get_location_params(protocol, host, uri)
    assert params==expected


@pytest.mark.parametrize(("uri", "pathname", "search", "hash"), [
    ('/app?a=1?b=2', '/app', '?a=1?b=2', None),
    ('/app?a=1#x?y', '/app', '?a=1', '#x?y'),
    ('/app#x#y', '/app', None, '#x#y'),
    ('/app?a=1#x#y', '/app', '?a=1', '#x#y'),
])
def test_get_location_params_splits_at_first_separator(uri, pathname, search, hash):
    params = _get_location_params('http', 'localhost:5006', uri)
    assert params['pathname'] == pathname
    assert params.get('search') == search
    assert params.get('hash') == hash
    assert params['href'] == f'http://localhost:5006{uri}'


@pytest.mark.parametrize('query,expected', [('02', '02'), ('007', '007'), ('2', 2)])
def test_location_sync_select_numeric_looking_option(location, query, expected):
    from panel.widgets import Select
    select = Select(options=['01', '02', '007', 2, 3])
    location.update_query(sel=query)
    location.sync(select, {'value': 'sel'})
    assert select.value == expected


@pytest.mark.parametrize('prefix,app_path,pathnames,expected', [
    ('', '/', ['/foo/bar', '/'], ''),
    ('', '/app', ['/foo/bar', '/app'], ''),
    ('/pfx', '/app/sub', ['/', '/pfx/a/b'], '..'),
], ids=['root', 'app', 'prefix'])
def test_location_pathname_keeps_rel_path_of_the_loaded_page(prefix, app_path, pathnames, expected):
    # The frontend resolves resource urls against the page it loaded, so
    # they stay relative to that page however the app changes the URL.
    rel_paths = []

    def app():
        for pathname in pathnames:
            state.location.pathname = pathname
            rel_paths.append(state.rel_path)
        return '# Location Test'

    serve_and_request({app_path: app}, prefix=prefix, suffix=f'{prefix}{app_path}')

    wait_until(lambda: len(rel_paths) == len(pathnames))
    assert rel_paths == [expected] * len(pathnames)


class RouteParameterized(param.Parameterized):

    project = param.String(default='alpha')

    view: param.Selector[str] = param.Selector(default='overview', objects=['overview', 'tasks', '02'])

    item = param.Integer(default=None, allow_None=True)

    path = param.String(default='')


@pytest.mark.parametrize('allow_blank', [False, True])
def test_location_sync_ignores_invalid_blanks(location, allow_blank):
    obj = RouteParameterized()
    if allow_blank:
        obj.param.view.objects = ['overview', '']
    errors = []
    location.search = '?item=&view=&project=beta'
    location.sync(obj, ['item', 'view', 'project'], on_error=errors.append)
    assert (obj.item, obj.view, obj.project) == (None, '' if allow_blank else 'overview', 'beta')
    assert errors == []


def test_location_sync_path_applies_and_renders_path(location):
    location.pathname = '/app/beta/tasks/3'
    obj = RouteParameterized()
    location.sync_path(obj, '/{project}/{view}/{item}')
    # Outside a server the path is relative to the pathname when synced
    assert location.root == '/app/beta/tasks/3'
    location.unsync_path()

    location = Location(pathname='/app')
    location.sync_path(obj, '/{project}/{view}/{item}')
    assert location.root == '/app'
    obj.view = 'tasks'
    assert location.pathname == '/app/alpha/tasks'
    obj.item = 3
    assert location.pathname == '/app/alpha/tasks/3'

    location.pathname = '/app/gamma/02'
    assert (obj.project, obj.view, obj.item) == ('gamma', '02', None)

    # Omitted segments take the values the parameters had when synced
    location.pathname = '/app'
    assert (obj.project, obj.view, obj.item) == ('alpha', 'overview', None)

    # Paths outside the route are ignored
    location.pathname = '/elsewhere/x'
    assert (obj.project, obj.view, obj.item) == ('alpha', 'overview', None)


def test_location_sync_path_literals_and_path_segment(location):
    location.pathname = '/'
    obj = RouteParameterized()
    location.sync_path(obj, '/project/{project}/files/{path:path}')
    obj.path = 'a b/c.txt'
    assert location.pathname == '/project/alpha/files/a%20b/c.txt'
    location.pathname = '/project/beta/files/x/y%2Fz'
    assert (obj.project, obj.path) == ('beta', 'x/y/z')
    location.pathname = '/other/beta'
    assert obj.project == 'beta'
    obj.project = ''
    assert location.pathname == '/'


def test_location_sync_path_replace_flag(location):
    obj = RouteParameterized()
    location.pathname = '/'
    location.sync_path(obj, '/{project}', replace=True)
    model = location.get_root(Document())
    obj.project = 'beta'
    assert (model.pathname, model.replace) == ('/beta', True)
    location.pathname = '/gamma'
    assert (model.pathname, model.replace) == ('/gamma', False)


def test_location_sync_path_validates_route(location):
    obj = RouteParameterized()
    with pytest.raises(ValueError, match='not a parameter'):
        location.sync_path(obj, '/{missing}')
    with pytest.raises(ValueError, match='last segment'):
        location.sync_path(obj, '/{path:path}/{view}')
    location.sync_path(obj, '/{view}')
    with pytest.raises(ValueError, match='already synced'):
        location.sync_path(obj, '/{view}')


@pytest.mark.parametrize('path_replace, query_replace', [(False, True), (True, False), (True, True), (False, False)])
@pytest.mark.parametrize('path_first', [True, False])
def test_location_sync_mixed_path_query_batch(path_replace, query_replace, path_first):
    obj = RouteParameterized(item=1)
    location = Location(pathname='/app')
    location.sync_path(obj, '/{project}', replace=path_replace)
    location.sync(obj, ['item'], replace=query_replace)
    model = location.get_root(Document())
    updates = []
    location.param.watch(lambda *events: updates.append({e.name for e in events}), ['pathname', 'search'])
    values = {'project': 'beta', 'item': 3}
    obj.param.update(**(values if path_first else dict(reversed(values.items()))))
    assert (model.pathname, model.search) == ('/app/beta', '?item=3')
    assert model.replace is (path_replace and query_replace)
    assert updates == [{'pathname', 'search'}]
    if path_first:
        location.unsync_path()
        obj.param.update(project='gamma', item=4)
        assert (model.pathname, model.search, model.replace) == ('/app/beta', '?item=4', query_replace)
    else:
        location.unsync(obj)
        obj.param.update(project='gamma', item=4)
        assert (model.pathname, model.search, model.replace) == ('/app/gamma', '', path_replace)


def test_location_destroy_detaches_owners_without_url_writes():
    class Settings(SyncParameterized):
        pass

    location = Location(pathname='/app')
    obj = RouteParameterized(item=2)
    location.sync_path(obj, '/{project}')
    location.sync(obj, ['item', 'view'])
    location.sync(Settings, {'string': 'q'})
    Settings.string = 'abc'
    location.unsync(obj, ['view'])
    assert location.search == '?item=2&q=abc'
    changes = []
    location.param.watch(changes.append, ['search', 'pathname'])
    context = SimpleNamespace(_document=Document())
    for _ in range(2):
        location._server_destroy(context)
    obj.param.update(item=3, project='beta')
    Settings.string = 'def'
    assert changes == []
    assert (location.pathname, location.search) == ('/app', '?item=2&q=abc')
    assert not location._synced
    assert not location._sync_watchers
    assert location._path_route is None


def test_location_sync_replace_flag(location):
    obj = SyncParameterized()
    location.sync(obj, ['string'], replace=True)
    other = SyncParameterized()
    location.sync(other, ['integer'])
    model = location.get_root(Document())
    obj.string = 'a'
    assert model.replace is True
    other.integer = 2
    assert model.replace is False
    assert parse_query(model.search) == {'string': 'a', 'integer': 2}


@pytest.mark.parametrize('unsync', [False, True])
def test_location_sync_replace_per_registration(location, unsync):
    obj = SyncParameterized(string='light', integer=1)
    location.sync(obj, {'string': 'theme'}, replace=True)
    location.sync(obj, ['integer'])
    model = location.get_root(Document())
    obj.string = 'dark'
    assert model.replace is True
    if unsync:
        location.unsync(obj, ['string'])
    obj.integer = 2
    assert model.replace is False
    assert location.query_params == ({'integer': 2} if unsync else {'theme': 'dark', 'integer': 2})


@pytest.mark.parametrize('unsync', [False, True])
@pytest.mark.parametrize('on_class', [False, True])
def test_location_sync_preserves_watcher_order(location, unsync, on_class):
    class Settings(param.Parameterized):
        integer = param.Integer(default=1)
        string = param.String(default='abc')

    obj = Settings if on_class else Settings()
    location.sync(obj, ['integer', 'string'] if unsync else ['integer'])
    searches = []
    obj.param.watch(lambda e: searches.append(location.search), 'integer')
    if unsync:
        location.unsync(obj, ['string'])
    else:
        location.sync(obj, ['string'])
    obj.integer = 2
    assert searches == ['?integer=2' if unsync else '?integer=2&string=abc']


@pytest.mark.parametrize('replace_first', [False, True])
def test_location_sync_mixed_batch_adds_one_history_entry(location, replace_first):
    obj = SyncParameterized(string='light', integer=1)
    location.sync(obj, ['string'], replace=replace_first)
    location.sync(obj, ['integer'], replace=not replace_first)
    model = location.get_root(Document())
    searches = []
    location.param.watch(lambda e: searches.append(e.new), 'search')
    obj.param.update(integer=2, string='dark')
    assert searches == ['?string=dark&integer=2']
    assert model.replace is False


@pytest.mark.parametrize('separate', [True, False])
@pytest.mark.parametrize('query_first', [True, False])
def test_location_sync_corrects_after_all_registrations(location, separate, query_first):
    obj = RouteParameterized(item=5)
    other = RouteParameterized(item=5) if separate else obj
    obj.param.watch(lambda e: setattr(other, 'item', 1), 'project')
    registrations = [(obj, 'project'), (other, 'item')]
    for owner, name in reversed(registrations) if query_first else registrations:
        location.sync(owner, [name])
    model = location.get_root(Document())
    location.navigate(query='project=beta&item=3')
    assert obj.project == 'beta'
    assert other.item == (1 if query_first else 3)
    assert parse_query(model.search) == location.query_params == {'project': 'beta', 'item': other.item}


@pytest.mark.parametrize(('search', 'expected'), [('', 1), ('?selected=', 1), ('?selected=3', 3)])
def test_location_sync_query_before_path_on_load(served_location, search, expected):
    location = served_location('/app/beta')
    location.search = search
    obj = RouteParameterized(item=5)
    obj.param.watch(lambda e: setattr(obj, 'item', 1), 'project')
    location.sync(obj, {'item': 'selected'})
    location.sync_path(obj, '/{project}')
    assert (obj.project, obj.item, location.search) == ('beta', expected, f'?selected={expected}')


@pytest.mark.parametrize(('search', 'expected'), [('', 1), ('?item=3', 3)])
def test_location_unsync_preserves_supplied_query_before_path(served_location, search, expected):
    location = served_location('/app/beta')
    location.search = search
    obj = RouteParameterized(item=5)
    obj.param.watch(lambda e: setattr(obj, 'item', 1), 'project')
    location.sync(obj, ['item', 'view'])
    location.unsync(obj, ['view'])
    location.sync_path(obj, '/{project}')
    assert (obj.item, location.search) == (expected, f'?item={expected}')


def test_location_sync_path_does_not_retry_unrelated_query_error(served_location):
    location = served_location('/app/beta')
    location.search = '?item=invalid'
    obj = RouteParameterized()
    errors = []
    location.sync(obj, ['item'], on_error=errors.append)
    location.sync_path(obj, '/{project}')
    assert errors == [{'item': 'invalid'}]


@pytest.mark.parametrize('search_first', [False, True])
@pytest.mark.parametrize('initial', [1, 3, 5])
def test_location_sync_applies_supplied_query_after_path(search_first, initial):
    obj = RouteParameterized(item=initial)
    obj.param.watch(lambda e: setattr(obj, 'item', 1), 'project')
    location = Location(pathname='/app')
    location.sync(obj, ['item'])
    location.sync_path(obj, '/{project}')
    events = {'pathname': '/app/beta', 'search': '?item=3'}
    if search_first:
        events = dict(reversed(events.items()))
    if initial == 3:
        del events['search']
    location._process_events(dict(events, navigation=1))
    assert (obj.project, obj.item, location.search) == ('beta', 3, '?item=3')
    location.navigate('/gamma', query='item=3')
    assert (obj.item, location.search) == (3, '?item=3')
    location.navigate('/alpha')
    assert (obj.item, location.search) == (1, '?item=1')


def test_location_sync_corrects_recovered_sibling_of_invalid_path():
    location = Location(pathname='/app')
    obj = RouteParameterized(item=2)
    location.sync_path(obj, '/{item}/{project}', on_error=lambda values: setattr(obj, 'project', 'detail'))
    location.navigate('/bad/detail')
    assert location.pathname == '/app/2/detail'


def test_location_sync_writes_back_values_corrected_while_applying_url(location):
    class Corrects(param.Parameterized):
        integer = param.Integer(default=None)
        string = param.String(default=None)

        @param.depends('string', watch=True)
        def _correct(self):
            self.integer = 7

    obj = Corrects()
    location.sync(obj, ['integer', 'string'])
    model = location.get_root(Document())
    model.replace = False

    # The browser reports the URL, e.g. after Back
    location._process_events({'search': '?string=a', 'navigation': 1})

    assert obj.integer == 7
    assert parse_query(location.search) == {'string': 'a', 'integer': 7}
    assert model.replace is True


def test_location_sync_does_not_write_back_applied_url(location):
    obj = SyncParameterized()
    location.sync(obj, ['integer', 'string'])
    model = location.get_root(Document())
    model.replace = False

    location.search = '?string=a&integer=2'

    assert (obj.string, obj.integer) == ('a', 2)
    assert location.search == '?string=a&integer=2'
    assert model.replace is False


@pytest.mark.parametrize('initial', [True, False])
def test_location_navigate_from_synced_watcher(initial):
    obj = RouteParameterized()
    location = Location(pathname='/app')
    location._anchor_path()
    if initial:
        location.pathname = '/app/admin'

    def guard(event):
        if event.new == 'admin':
            obj.item = 1
            location.navigate('/login', query='item=3', replace=True)

    obj.param.watch(guard, 'project')
    location.sync(obj, ['item'])
    doc = Document()
    model = location.get_root(doc)
    paths = []
    model.on_change('pathname', lambda attr, old, new: paths.append(new))
    with set_curdoc(doc):
        location.sync_path(obj, '/{project}')
        if not initial:
            location.navigate('/admin')
    assert (obj.project, obj.item) == ('login', 3)
    assert model.pathname == location.pathname == '/app/login'
    assert model.search == location.search == '?item=3'
    assert paths == ['/app/login']
    assert model.replace is initial
    obj.project = 'public'
    assert model.replace is False


@pytest.mark.parametrize('replace', [True, False])
def test_location_back_redirect_keeps_destination_query_reset(replace):
    obj = RouteParameterized(item=3)
    location = Location(pathname='/app')
    location.sync_path(obj, '/{project}')
    location.sync(obj, ['item'])
    model = location.get_root(Document())

    def guard(event):
        if event.new == 'admin':
            location.navigate('/login', replace=replace)
        elif event.new == 'login':
            obj.item = 1

    obj.param.watch(guard, 'project')
    location._process_events({'pathname': '/app/admin', 'navigation': 1})
    assert (obj.project, obj.item) == ('login', 1)
    assert (location.pathname, location.search) == ('/app/login', '?item=1')
    assert location.root == '/app'
    assert model.replace is replace


@pytest.mark.parametrize('source', ['pathname', 'parameter'])
def test_location_redirect_from_url_write(source):
    obj = RouteParameterized()
    location = Location(pathname='/app')
    location.sync_path(obj, '/{project}')
    model = location.get_root(Document())

    def guard(event):
        if location.pathname == '/app/admin':
            location.navigate('/login', replace=True)

    if source == 'pathname':
        obj.param.watch(guard, 'project')
        location.pathname = '/app/admin'
    else:
        location.param.watch(guard, 'pathname')
        obj.project = 'admin'
    assert obj.project == 'login'
    assert model.pathname == location.pathname == '/app/login'
    assert model.replace is False


def test_location_navigate_from_path_error():
    obj = RouteParameterized()
    location = Location(pathname='/app')
    location.sync_path(obj, '/{item}', on_error=lambda values: location.navigate('/8', replace=True))
    location.navigate('/bad')
    assert (obj.item, location.pathname) == (8, '/app/8')


def test_location_navigate_bounds_cyclic_redirects(monkeypatch):
    warnings = []
    monkeypatch.setattr('panel.io.location.log.warning', warnings.append)
    obj = RouteParameterized()
    location = Location(pathname='/app')
    location.sync_path(obj, '/{project}')
    watcher = obj.param.watch(lambda e: location.navigate('/b' if e.new == 'a' else '/a'), 'project')
    location.navigate('/a')
    assert len(warnings) == 1 and 'redirect' in warnings[0]
    assert location.path == f'/{obj.project}'
    obj.param.unwatch(watcher)
    location.navigate('/done')
    assert obj.project == 'done'


@pytest.mark.parametrize('start', ['', '/', '/app.html'])
def test_location_standalone_navigation_keeps_root(start):
    location = Location(pathname=start)
    root = start.rstrip('/')
    location.navigate('/a')
    location.navigate('/b')
    assert (location.root, location.path, location.pathname) == (root, '/b', f'{root}/b')
    assert location.url('/c') == f'{root}/c'


def test_location_rejected_navigation_does_not_anchor_path():
    location = Location()
    with pytest.raises(ValueError, match='segment'):
        location.navigate('..')
    location.pathname = '/prefix/app'
    location.navigate('/next')
    assert location.pathname == '/prefix/app/next'


def test_location_query_only_navigation_does_not_anchor_path():
    location = Location()
    location.navigate(query={'item': 1})
    location.pathname = '/prefix/app'
    location.navigate('/next')
    assert location.url('/other') == '/prefix/app/other'
    assert location.search == '?item=1'


def test_location_url_path_and_navigate():
    location = Location(pathname='/app')
    with edit_readonly(location):
        location.param.update(protocol='http:', hostname='localhost', port='5006')
    location._anchor_path()
    assert location.root == '/app'
    assert location.path == '/'
    assert location.url() == '/app'
    assert location.url('/dash/x', query={'edit': 'true'}, hash='top') == '/app/dash/x?edit=true#top'
    assert location.url('dash/x', absolute=True) == 'http://localhost:5006/app/dash/x'

    obj = RouteParameterized()
    location.sync_path(obj, '/{project}/{view}')
    model = location.get_root(Document())
    location.navigate('/beta/tasks', query={'edit': 'true'}, replace=True)
    assert (model.pathname, model.search, model.replace) == ('/app/beta/tasks', '?edit=true', True)
    assert location.path == '/beta/tasks'
    assert (obj.project, obj.view) == ('beta', 'tasks')
    location.navigate(query={})
    assert (location.pathname, location.search, model.replace) == ('/app/beta/tasks', '', False)


@pytest.mark.parametrize('path', [
    '/\\evil.com', '/a\\b', '/../other', '/a/../../other', '/./x', '/%2e%2E/x',
    '/a?b=1', '/a#top', '/a\tb', '/\t/evil.com',
])
def test_location_url_rejects_unsafe_path(path):
    location = Location(pathname='/app')
    location._anchor_path()
    with pytest.raises(ValueError):
        location.url(path)
    with pytest.raises(ValueError):
        location.navigate(path)
    assert location.pathname == '/app'


def test_location_url_keeps_double_slash_under_root():
    location = Location(pathname='/')
    assert location.url('//evil.com') == '/evil.com'
    assert location.url('/my project') == '/my project'


@pytest.mark.parametrize('pathname,subpath,depth', [
    ('/app/p%2Fq', 'p/q', 1),
    ('/app/%2F', '/', 1),
    ('/app/%2F%2F', '//', 1),
    ('/app/%2F/foo', '//foo', 2),
    ('/app/foo/%2F', 'foo//', 2),
    ('/app/foo/', 'foo/', 1),
    ('/app/p/q%2Fr', 'p/q/r', 2),
    ('/app/p/q', 'p/q', 2),
])
def test_location_root_with_encoded_slash_in_subpath(monkeypatch, pathname, subpath, depth):
    monkeypatch.setattr('panel.io.location._app_route', lambda: '/app/{subpath:path}')
    monkeypatch.setattr(type(state), 'route_params', property(lambda self: {'subpath': subpath}))
    location = Location(pathname=pathname)
    location._anchor_path()
    assert location._depth == depth
    assert location.root == '/app'
    assert location.path == pathname[len('/app'):]


def test_location_root_ignores_empty_segments(monkeypatch):
    monkeypatch.setattr('panel.io.location._app_route', lambda: '/app/{subpath:path}')
    monkeypatch.setattr(type(state), 'route_params', property(lambda self: {'subpath': 'x'}))
    location = Location(pathname='/app//x')
    location._anchor_path()
    assert location.root == '/app'


def test_location_sync_path_warns_for_reserved_segments(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/{path:path}')
    obj.path = 'tasks/ws'
    obj.path = 'tasks/ws'
    obj.path = 'static/x'
    obj.path = 'tasks'
    warnings = [w for w in warnings if 'handled by the server' in w]
    assert len(warnings) == 2
    assert "'/app/tasks/ws'" in warnings[0] and "'/app/static/x'" in warnings[1]


@pytest.fixture
def served_location(monkeypatch):
    def make(pathname):
        subpath = pathname[len('/app'):].strip('/')
        monkeypatch.setattr('panel.io.location._app_route', lambda: '/app/{subpath:path}')
        monkeypatch.setattr(type(state), 'route_params', property(lambda self: {'subpath': subpath}))
        location = Location(pathname=pathname)
        location._anchor_path()
        return location
    return make


@pytest.mark.parametrize('pathname,status', [
    ('/app', 200), ('/app/tasks', 200), ('/app/nonsense', 404), ('/app/tasks/extra', 404),
])
def test_location_sync_path_not_found_sets_status(served_location, pathname, status):
    doc = Document()
    with set_curdoc(doc):
        location = served_location(pathname)
        location.sync_path(RouteParameterized(), '/{view}')
    assert state._response_status.get(doc, 200) == status


def test_location_sync_path_invalid_value_without_on_error_keeps_values(served_location):
    doc = Document()
    obj = RouteParameterized()
    with set_curdoc(doc):
        location = served_location('/app/missing')
        location.sync_path(obj, '/{view}')
    assert state._response_status[doc] == 404
    assert obj.view == 'overview'


def test_location_sync_path_invalid_value_calls_on_error_and_sets_status(served_location):
    errors = []
    doc = Document()
    with set_curdoc(doc):
        location = served_location('/app/missing')
        location.sync_path(RouteParameterized(), '/{view}', on_error=errors.append)
    assert state._response_status[doc] == 404
    assert errors == [{'view': 'missing'}]


@pytest.mark.parametrize('handle_error', [False, True])
@pytest.mark.parametrize('source', ['path', 'query'])
def test_location_sync_rejects_all_values_together(source, handle_error):
    location = Location(pathname='/')
    obj = RouteParameterized()
    errors, changes = [], []
    obj.param.watch(changes.append, 'project')
    on_error = errors.append if handle_error else None
    if source == 'path':
        location.sync_path(obj, '/{project}/{view}', on_error=on_error)
        location.navigate('/beta/missing')
    else:
        location.sync(obj, ['project', 'view'], on_error=on_error)
        location.navigate(query='?project=beta&view=missing')
    assert (obj.project, obj.view) == ('alpha', 'overview')
    assert changes == []
    assert errors == ([{'project': 'beta', 'view': 'missing'}] if handle_error else [])

    if source == 'path':
        location.navigate('/gamma/tasks')
    else:
        location.navigate(query='?project=gamma&view=tasks')
    assert (obj.project, obj.view) == ('gamma', 'tasks')
    assert [(e.old, e.new) for e in changes] == [('alpha', 'gamma')]


def test_location_root_without_server_is_the_pathname():
    location = Location(pathname='/')
    assert (location.root, location.path, location.url('/x')) == ('', '/', '/x')


@pytest.mark.parametrize('pname,filename', [
    ('dataframe', 'data.csv'), ('dataframe', 'data.pkl'),
    ('array', 'data.npy'), ('array', 'data.txt'),
])
def test_location_sync_path_does_not_load_path(data_files, pname, filename):
    p = PathParameterized()
    original = getattr(p, pname)
    errors = []
    location = Location(pathname='/')
    location.sync_path(p, f'/{{{pname}:path}}', on_error=errors.append)
    location.pathname = '/' + urlparse.quote(str(data_files / filename), safe='')
    assert getattr(p, pname) is original
    assert errors == [{pname: str(data_files / filename)}]
    assert not (data_files / 'marker.txt').exists()


def test_location_sync_path_writes_back_values_corrected_while_applying_path():
    class Resets(param.Parameterized):
        project = param.String(default='')
        view = param.Selector(default='overview', objects=['overview', 'settings'])
        page = param.Integer(default=1)

        @param.depends('project', watch=True)
        def _reset(self):
            self.view = 'overview'
            self.page = 1

    obj = Resets()
    location = Location(pathname='/')
    location.sync_path(obj, '/{project}/{view}')
    location.sync(obj, ['page'])
    obj.project = 'alpha'
    obj.param.update(view='settings', page=5)
    assert (location.pathname, location.search) == ('/alpha/settings', '?page=5')
    model = location.get_root(Document())
    model.replace = False

    # A navigation of the app goes to the corrected URL
    location.navigate('/beta/settings')

    assert (obj.project, obj.view, obj.page) == ('beta', 'overview', 1)
    assert (location.pathname, location.search) == ('/beta/overview', '?page=1')
    assert model.replace is False

    # A URL the browser reports, e.g. after Back, is corrected in place
    location._process_events({'pathname': '/alpha/settings', 'search': '?page=5', 'navigation': 1})

    assert (obj.project, obj.view, obj.page) == ('alpha', 'overview', 5)
    assert (location.pathname, location.search) == ('/alpha/overview', '?page=5')
    assert model.replace is True


def test_location_sync_writes_back_path_corrected_while_applying_query():
    class Resets(param.Parameterized):
        view = param.Selector(default='overview', objects=['overview', 'settings'])
        page = param.Integer(default=1)

        @param.depends('page', watch=True)
        def _reset(self):
            self.view = 'overview'

    obj = Resets()
    location = Location(pathname='/')
    location.sync_path(obj, '/{view}')
    location.sync(obj, ['page'])
    location.pathname = '/settings'
    assert obj.view == 'settings'

    location.search = '?page=3'

    assert (obj.view, obj.page) == ('overview', 3)
    assert (location.pathname, location.search) == ('/overview', '?page=3')



@pytest.mark.parametrize('route,values', [
    ('/search/{project}', {'project': '..'}),
    ('/search/{project}', {'project': '.'}),
    ('/search/{path:path}', {'path': 'a/../../../evil'}),
    ('/search/{path:path}', {'path': './x'}),
    ('/search/{path:path}', {'path': '..'}),
])
def test_location_sync_path_does_not_render_dot_segments(monkeypatch, route, values):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, route)
    obj.param.update(project='ok', path='ok')
    assert location.pathname == '/app/search/ok'
    obj.param.update(**values)
    assert location.pathname == '/app/search/ok'
    assert any('"." or ".."' in w for w in warnings)


@pytest.mark.parametrize('pathname,values', [
    ('/app/search/%2e%2e/%2e%2e/etc/passwd', {'path': '../../etc/passwd'}),
    ('/app/search/..%2f..%2fetc/passwd', {'path': '../../etc/passwd'}),
    ('/app/search/a/%2E', {'path': 'a/.'}),
    ('/app/search/%2Fx/..', {'path': '/x/..'}),
])
def test_location_sync_path_rejects_incoming_dot_segments(served_location, pathname, values):
    errors = []
    doc = Document()
    obj = RouteParameterized(path='safe')
    with set_curdoc(doc):
        location = served_location(pathname)
        location.sync_path(obj, '/search/{path:path}', on_error=errors.append)
    assert state._response_status[doc] == 404
    assert errors == [values]
    assert obj.path == 'safe'


@pytest.mark.parametrize('pathname', ['/app/..%2fetc', '/app/%2E'])
def test_location_sync_path_rejects_incoming_dot_segments_in_segment(served_location, monkeypatch, pathname):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    doc = Document()
    obj = RouteParameterized()
    with set_curdoc(doc):
        location = served_location(pathname)
        location.sync_path(obj, '/{project}')
    assert state._response_status[doc] == 404
    assert obj.project == 'alpha'
    assert any('"." or ".."' in w for w in warnings)


def test_location_dot_segment_warning_identifies_rejected_path(monkeypatch):
    warnings = []
    monkeypatch.setattr('panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args))
    location = Location(pathname='/app')
    location.sync_path(RouteParameterized(), '/{project}')
    location._apply_url(pathname='/app/%2E')
    assert any("'/app/%2E'" in warning for warning in warnings)


def test_location_sync_path_rejects_dot_segments_set_by_frontend():
    location = Location(pathname='/app')
    location._anchor_path()
    errors = []
    obj = RouteParameterized()
    location.sync_path(obj, '/{path:path}', on_error=errors.append)
    obj.path = 'docs/readme'
    location.pathname = '/app/..%2F..%2Fetc/passwd'
    assert obj.path == 'docs/readme'
    assert errors == [{'path': '../../etc/passwd'}]


def test_location_sync_path_does_not_render_dot_segments_within_segment(monkeypatch):
    monkeypatch.setattr('panel.io.location.log.warning', lambda *args: None)
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/{project}')
    obj.project = 'ok'
    obj.project = '../etc'
    assert location.pathname == '/app/ok'


@pytest.mark.parametrize('value,encoded', [
    ('/home/user', '%2Fhome/user'),
    ('//host/x', '%2F%2Fhost/x'),
    ('/', '%2F'),
    ('a//b', 'a//b'),
    ('docs/', 'docs%2F'),
    ('docs//', 'docs%2F%2F'),
    ('//docs//', '%2F%2Fdocs%2F%2F'),
    ('//', '%2F%2F'),
])
def test_location_sync_path_on_root_encodes_leading_slashes(value, encoded):
    location = Location(pathname='/')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/{path:path}')
    obj.path = value
    assert location.root == ''
    assert location.pathname == f'/{encoded}'
    assert not location.pathname.startswith('//')
    obj.path = 'other'
    location.pathname = f'/{encoded}'
    assert obj.path == value


def test_location_sync_path_array_round_trip():
    class Settings(param.Parameterized):
        data = param.Array()

    obj = Settings()
    location = Location(pathname='/app')
    location.sync_path(obj, '/{data}')
    location.navigate('/%5B4%2C5%5D')
    np.testing.assert_array_equal(obj.data, [4, 5])
    obj.data = np.array([5, 6])
    encoded = location.pathname
    obj.data = None
    assert location.pathname == '/app'
    location.pathname = encoded
    np.testing.assert_array_equal(obj.data, [5, 6])


@pytest.mark.parametrize(('value', 'path'), [(0, '/0'), (False, '/false'), ('', '/'), (None, '/')])
def test_location_sync_path_omits_only_empty_values(value, path):
    class Settings(param.Parameterized):
        field = param.Parameter(default='initial', allow_None=True)

    obj = Settings()
    location = Location(pathname='/app')
    location.sync_path(obj, '/{field}')
    obj.field = value
    assert location.path == path


def test_location_sync_path_round_trips_leading_slash_on_reload(monkeypatch):
    monkeypatch.setattr('panel.io.location._app_route', lambda: '/{subpath:path}')
    monkeypatch.setattr(type(state), 'route_params', property(lambda self: {'subpath': '/home/user'}))
    location = Location(pathname='/%2Fhome/user')
    location._anchor_path()
    assert location.root == ''
    obj = RouteParameterized()
    location.sync_path(obj, '/{path:path}')
    assert obj.path == '/home/user'
    obj.path = '/srv/data'
    assert location.pathname == '/%2Fsrv/data'


def test_location_sync_path_under_root_encodes_leading_slashes():
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/files/{path:path}')
    obj.path = '/home/user'
    assert location.pathname == '/app/files/%2Fhome/user'
    obj.path = 'other'
    location.pathname = '/app/files/%2Fhome/user'
    assert obj.path == '/home/user'
    # Paths written before leading slashes were encoded still apply
    location.pathname = '/app/files//etc/hosts'
    assert obj.path == '/etc/hosts'


def test_location_sync_path_renders_dots_within_segments():
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/{project}/{path:path}')
    obj.param.update(project='...', path='a/..b/c.d')
    assert location.pathname == '/app/.../a/..b/c.d'
    location.pathname = '/app/x'
    location.pathname = '/app/.../a/..b/c.d'
    assert (obj.project, obj.path) == ('...', 'a/..b/c.d')


def test_location_sync_path_renders_trailing_literals():
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized(project='')
    location.sync_path(obj, '/user/{project}/settings')
    obj.project = 'bob'
    assert location.pathname == '/app/user/bob/settings'
    obj.project = ''
    assert location.pathname == '/app'
    location.pathname = '/app/user/carol/settings'
    assert obj.project == 'carol'
    location.pathname = '/app/user/dave'
    assert obj.project == 'dave'


def test_location_sync_path_warns_for_metadata_segment(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    location = Location(pathname='/app')
    location._anchor_path()
    obj = RouteParameterized()
    location.sync_path(obj, '/{path:path}')
    obj.path = 'projects/metadata'
    warnings = [w for w in warnings if 'handled by the server' in w]
    assert len(warnings) == 1
    assert "'/app/projects/metadata'" in warnings[0] and "'metadata'" in warnings[0]



@pytest.mark.parametrize('root,segment', [('/prefix/app', 'abcdefghi'), ('/a', 'a')])
def test_location_root_with_truncated_subpath(monkeypatch, root, segment):
    from panel.io.server import _MAX_ROUTE_PARAM_VALUE_CHARS
    subpath = '/'.join([segment] * 2000)
    app = root.split('/')[-1]
    monkeypatch.setattr('panel.io.location._app_route', lambda: f'/{app}/{{subpath:path}}')
    monkeypatch.setattr(
        type(state), 'route_params',
        property(lambda self: {'subpath': subpath[:_MAX_ROUTE_PARAM_VALUE_CHARS]})
    )
    location = Location(pathname=f'{root}/{subpath}')
    location._anchor_path()
    assert location.root == root
    assert location.path == f'/{subpath}'


def test_location_sync_path_warns_once_in_pyodide(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    monkeypatch.setattr('panel.io.location._WARNED', set())
    monkeypatch.setattr(type(state), '_is_pyodide', property(lambda self: True))
    for _ in range(2):
        Location(pathname='/app.html').sync_path(RouteParameterized(), '/{view}')
    assert len([w for w in warnings if 'not served by a Panel server' in w]) == 1


def test_location_sync_path_does_not_warn_outside_pyodide(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        'panel.io.location.log.warning', lambda msg, *args: warnings.append(msg % args)
    )
    monkeypatch.setattr('panel.io.location._WARNED', set())
    Location(pathname='/app').sync_path(RouteParameterized(), '/{view}')
    assert warnings == []


def _file_pane_factories(file_base_only=False):
    from panel.pane.image import (
        AVIF, GIF, ICO, JPG, PDF, PNG, SVG, Image, WebP,
    )
    from panel.pane.media import Audio, Video
    from panel.pane.vtk.vtk import VTK, VTKJS

    factories = [
        pytest.param(Image, id='Image'),
        pytest.param(PNG, id='PNG'),
        pytest.param(JPG, id='JPG'),
        pytest.param(GIF, id='GIF'),
        pytest.param(ICO, id='ICO'),
        pytest.param(WebP, id='WebP'),
        pytest.param(AVIF, id='AVIF'),
        pytest.param(SVG, id='SVG'),
        pytest.param(PDF, id='PDF'),
    ]
    if file_base_only:
        return factories
    return factories + [
        pytest.param(Audio, id='Audio'),
        pytest.param(Video, id='Video'),
        pytest.param(VTKJS, id='VTKJS'),
        pytest.param(lambda: VTK('https://example.com/scene.vtkjs'), id='VTK-vtkjs'),
    ]


@pytest.mark.parametrize('factory', _file_pane_factories())
@pytest.mark.parametrize('params', [['object'], {'object': 'src'}, ['width', 'object']])
def test_location_sync_explicit_file_pane_object_raises(location, factory, params):
    pane = factory()
    with pytest.raises(ValueError, match=r"'object'.*URL"):
        location.sync(pane, params)
    assert location._synced == []


@pytest.mark.parametrize('factory', _file_pane_factories(file_base_only=True))
def test_location_sync_explicit_file_pane_embed_raises(location, factory):
    with pytest.raises(ValueError, match=r"'embed'.*URL"):
        location.sync(factory(), ['embed'])
    assert location._synced == []


@pytest.mark.parametrize('pname', ['file', 'embed', 'callback', 'data', '_clicks', '_transfers'])
@pytest.mark.parametrize('as_dict', [False, True])
def test_location_sync_explicit_file_download_raises(location, pname, as_dict):
    from panel.widgets.misc import FileDownload

    fd = FileDownload()
    spec = {pname: 'target'} if as_dict else [pname]
    with pytest.raises(ValueError, match=rf"'{pname}'.*URL"):
        location.sync(fd, spec)
    assert location._synced == []


@pytest.mark.parametrize('factory', _file_pane_factories())
@pytest.mark.parametrize('on_init', [True, False])
def test_location_sync_wholesale_skips_file_pane_object(location, factory, on_init):
    pane = factory()
    original = pane.object
    errors = []
    query = '?' + urlparse.urlencode({'object': 'other.png', 'embed': 'true', 'width': 250})
    if on_init:
        location.search = query
    location.sync(pane, on_error=errors.append)
    if not on_init:
        assert 'object=' not in location.search
        assert 'embed=' not in location.search
        location.search = query
    assert pane.object == original
    assert 'embed' not in pane.param or pane.embed is False
    assert pane.width == 250
    assert errors == []
    assert 'object' not in location._synced[0][1]
    assert 'embed' not in location._synced[0][1]


@pytest.mark.parametrize('on_init', [True, False])
def test_location_sync_wholesale_skips_file_download_file_params(location, tmp_path, on_init):
    from panel.widgets.misc import FileDownload

    other = tmp_path / 'other.txt'
    other.write_text('other')
    initial = tmp_path / 'initial.txt'
    initial.write_text('initial')
    fd = FileDownload(file=str(initial), embed=False)
    errors = []
    query = '?' + urlparse.urlencode({
        'file': str(other),
        'embed': 'true',
        'data': 'data:text/plain;base64,aGk=',
        '_clicks': 1,
        '_transfers': 1,
        'filename': 'renamed.txt',
    })
    if on_init:
        location.search = query
    location.sync(fd, on_error=errors.append)
    if not on_init:
        for blocked in ('file', 'embed', 'callback', 'data', '_clicks', '_transfers'):
            assert f'{blocked}=' not in location.search
        location.search = query
    assert fd.file == str(initial)
    assert fd.embed is False
    assert fd._clicks == 0
    assert fd._transfers == 0
    assert fd.data is None
    assert fd.filename == 'renamed.txt'
    assert errors == []
    for blocked in ('file', 'embed', 'callback', 'data', '_clicks', '_transfers'):
        assert blocked not in location._synced[0][1]


def test_location_sync_wholesale_file_download_keeps_data_out_of_url(location, tmp_path):
    from panel.widgets.misc import FileDownload

    path = tmp_path / 'report.txt'
    path.write_text('report')
    fd = FileDownload(file=str(path), embed=False)
    location.sync(fd)
    fd._clicks += 1
    assert fd.data is not None
    assert fd._transfers == 1
    assert 'data=' not in location.search
    assert '_transfers=' not in location.search


def test_location_sync_wholesale_file_download_with_callback(location):
    from io import BytesIO

    from panel.widgets.misc import FileDownload

    called = []

    def make_file():
        called.append(True)
        return BytesIO(b'payload')

    fd = FileDownload(callback=make_file, filename='out.txt', embed=False)
    location.sync(fd)
    location.search = '?embed=true&_clicks=1&filename=changed.txt'
    assert called == []
    assert fd.data is None
    assert fd.filename == 'changed.txt'


def test_location_sync_wholesale_skips_params_the_url_cannot_represent(location):
    from panel.layout import Column
    from panel.pane import Markdown

    md = Markdown('a')
    location.sync(md)
    assert 'default_layout' not in location._synced[0][1]
    md.default_layout = Column
    assert 'default_layout=' not in location.search
    md.object = 'b'
    assert location.query_params['object'] == 'b'


def _unsyncable_route_cases():
    from panel.pane.image import PDF, PNG, SVG
    from panel.pane.media import Audio, Video
    from panel.pane.vtk.vtk import VTKJS
    from panel.widgets.misc import FileDownload

    return [
        pytest.param(PNG, '/{object}', 'object', id='PNG-segment'),
        pytest.param(PNG, '/view/{embed}', 'embed', id='PNG-embed'),
        pytest.param(PDF, '/view/{object:path}', 'object', id='PDF-path'),
        pytest.param(SVG, '/view/{object:path}', 'object', id='SVG-path'),
        pytest.param(Audio, '/media/{object:path}', 'object', id='Audio-path'),
        pytest.param(Video, '/media/{object:path}', 'object', id='Video-path'),
        pytest.param(VTKJS, '/vtk/{object:path}', 'object', id='VTKJS-path'),
        pytest.param(FileDownload, '/dl/{file:path}', 'file', id='FileDownload-file'),
        pytest.param(FileDownload, '/dl/{embed}', 'embed', id='FileDownload-embed'),
        pytest.param(FileDownload, '/dl/{callback}', 'callback', id='FileDownload-callback'),
        pytest.param(FileDownload, '/dl/{data:path}', 'data', id='FileDownload-data'),
        pytest.param(FileDownload, '/dl/{_clicks}', '_clicks', id='FileDownload-_clicks'),
        pytest.param(FileDownload, '/dl/{_transfers}', '_transfers', id='FileDownload-_transfers'),
    ]


@pytest.mark.parametrize('factory,route,pname', _unsyncable_route_cases())
def test_location_sync_path_refuses_unsyncable_params(factory, route, pname):
    location = Location(pathname='/app')
    location._anchor_path()
    with pytest.raises(ValueError, match=rf"'{pname}'.*URL"):
        location.sync_path(factory(), route)
    assert location._path_route is None


def test_location_sync_unsyncable_params_inherited_and_not_overridable(location):
    from panel.pane.image import PDF, PNG
    from panel.widgets.misc import FileDownload

    class CustomPNG(PNG):
        pass

    class ExtendedPDF(PDF):
        _location_unsyncable_params = frozenset({'start_page'})

    class CustomDownload(FileDownload):
        pass

    try:
        with pytest.raises(ValueError, match="'object'"):
            location.sync(CustomPNG(), ['object'])
        with pytest.raises(ValueError, match="'object'"):
            location.sync(ExtendedPDF(), ['object'])
        with pytest.raises(ValueError, match="'start_page'"):
            location.sync(ExtendedPDF(), ['start_page'])
        with pytest.raises(ValueError, match="'file'"):
            location.sync(CustomDownload(), ['file'])
    finally:
        # Pane dispatch holds subclasses until they are collected, so
        # CustomPNG and ExtendedPDF would otherwise claim PNG and PDF
        # objects in later tests.
        del CustomPNG, ExtendedPDF, CustomDownload
        gc.collect()
    with pytest.raises(ValueError, match="'object'"):
        location.sync(PNG, ['object'])

    pane = PNG()
    pane._location_unsyncable_params = frozenset()
    with pytest.raises(ValueError, match="'object'"):
        location.sync(pane, ['object'])


def test_location_sync_other_params_on_file_components(location):
    from panel.pane.image import PDF
    from panel.pane.media import Audio
    from panel.widgets.misc import FileDownload

    pdf = PDF(start_page=1)
    location.sync(pdf, ['start_page'])
    location.search = '?start_page=4'
    assert pdf.start_page == 4

    audio = Audio(paused=True)
    location.sync(audio, ['paused'])
    location.search = '?start_page=4&paused=false'
    assert audio.paused is False

    fd = FileDownload(filename='a.txt')
    location.sync(fd, ['filename'])
    location.search = '?start_page=4&paused=false&filename=b.txt'
    assert fd.filename == 'b.txt'

    route_loc = Location(pathname='/app')
    route_loc._anchor_path()
    pdf2 = PDF(start_page=1)
    route_loc.sync_path(pdf2, '/page/{start_page}')
    route_loc.pathname = '/app/page/7'
    assert pdf2.start_page == 7
