import asyncio
import datetime as dt
import subprocess
import sys
import threading
import urllib.parse as urlparse

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from textwrap import dedent
from types import SimpleNamespace

import numpy as np
import pandas as pd
import param
import pytest

from bokeh.models import Div

from panel import util
from panel.config import panel_extension
from panel.depends import bind
from panel.io.notebook import render_mimebundle
from panel.models.markup import HTML
from panel.pane import PaneBase
from panel.reactive import Reactive
from panel.tests.util import mpl_available
from panel.util import (
    abbreviated_repr, edit_readonly, extract_dependencies, get_method_owner,
    isdatetime, lazy_load, parse_query, parse_timedelta, splice_diff,
    styler_update, suffix_length, utf16_offset,
)


def test_lazy_load_waits_for_concurrent_import(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    module = '_panel_slow_model'
    monkeypatch.setitem(panel_extension._imports, 'slow', module)
    monkeypatch.setitem(sys.modules, '_panel_import_events', SimpleNamespace(started=started, release=release))
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / f'{module}.py').write_text(
        'from _panel_import_events import started, release\n'
        'started.set()\n'
        'assert release.wait(5)\n'
        'from panel.models.markup import HTML\n'
    )

    def finish_import(name):
        release.set()
        return import_module(name)

    monkeypatch.setattr('panel.util.import_module', finish_import)
    with ThreadPoolExecutor(max_workers=1) as pool:
        importing = pool.submit(import_module, module)
        try:
            assert started.wait(5)
            assert lazy_load(module, 'HTML') is HTML
        finally:
            release.set()
            importing.result(timeout=5)
            sys.modules.pop(module)


def test_get_method_owner_class():
    assert get_method_owner(PaneBase.get_pane_type) is PaneBase


def test_get_method_owner_instance():
    div = Div()
    assert get_method_owner(div.update) is div


def test_get_function_dependencies():
    class Test(param.Parameterized):
        a = param.Parameter()

    assert extract_dependencies(bind(lambda a: a, Test.param.a)) == [Test.param.a]


def test_get_parameterized_dependencies():
    class Test(param.Parameterized):

        a = param.Parameter()
        b = param.Parameter()

        @param.depends('a')
        def dep_a(self):
            return

        @param.depends('dep_a', 'b')
        def dep_ab(self):
            return

    test = Test()

    assert extract_dependencies(test.dep_a) == [test.param.a]
    assert extract_dependencies(test.dep_ab) == [test.param.a, test.param.b]


def test_get_parameterized_subobject_dependencies():
    class A(param.Parameterized):

        value = param.Parameter()

    class B(param.Parameterized):

        a = param.ClassSelector(default=A(), class_=A)

        @param.depends('a.value')
        def dep_a_value(self):
            return

    test = B()

    assert extract_dependencies(test.dep_a_value) == [test.a.param.value]

def test_render_mimebundle(document, comm):
    div = Div()
    data, metadata = render_mimebundle(div, document, comm)

    assert metadata == {'application/vnd.holoviews_exec.v0+json': {'id': div.ref['id']}}
    assert 'application/vnd.holoviews_exec.v0+json' in data
    assert 'text/html' in data
    assert data['application/vnd.holoviews_exec.v0+json'] == ''


def test_abbreviated_repr_dict():
    assert abbreviated_repr({'key': 'some really, really long string'}) == "{'key': 'some really, ...}"


def test_abbreviated_repr_list():
    assert abbreviated_repr(['some really, really long string']) == "['some really, ...]"

def test_abbreviated_repr_list_of_parameterized():
    class Foo(param.Parameterized):
        pass

    foo = Foo()
    assert abbreviated_repr(foo) == 'Foo'
    assert abbreviated_repr([foo, foo]) == '[Foo, Foo]'

def test_abbreviated_repr_ordereddict():
    result = abbreviated_repr(OrderedDict([('key', 'some really, really long string')]))
    assert result == "OrderedDict({'key': 'some ...])"


def test_parse_query():
    query = '?bool=true&int=2&float=3.0&json=["a"%2C+"b"]'
    expected_results = {
        "bool": True,
        "int": 2,
        "float": 3.0,
        "json": ["a", "b"],
    }
    results = parse_query(query)
    assert expected_results == results


def test_parse_query_singe_quoted():
    query = "?str=abc&json=%5B%27def%27%5D"
    expected_results = {
        "str": 'abc',
        "json": ['def'],
    }
    results = parse_query(query)
    assert expected_results == results


def test_parse_query_negative_int():
    assert parse_query('?neg=-5&pos=5') == {'neg': -5, 'pos': 5}
    assert type(parse_query('?neg=-5')['neg']) is int


def test_parse_query_non_ascii_digits_stay_strings():
    assert parse_query('?sup=%C2%B2') == {'sup': '\u00b2'}


def test_parse_query_floats():
    assert parse_query('?a=1.5&b=-2.&c=.5&d=1e3&e=-1.5E-2') == {
        'a': 1.5, 'b': -2.0, 'c': 0.5, 'd': 1000.0, 'e': -0.015
    }


@pytest.mark.parametrize('value', ['+1.5', '+.5', '+5', '+1e+3', '-1.5e+2'])
def test_parse_query_signed_float_round_trip(value):
    query = urlparse.urlencode({'v': value})
    assert parse_query(f'?{query}') == {'v': float(value)}


@pytest.mark.parametrize('value', [
    'nan', 'NaN', 'inf', '-inf', 'Infinity', '1_000', '%201%20', '+1.5', '1e', '.', '-'
])
def test_parse_query_float_like_strings_stay_strings(value):
    assert parse_query(f'?v={value}') == {'v': urlparse.unquote_plus(value)}


@mpl_available
def test_styler_update(dataframe):
    styler = dataframe.style.background_gradient('Reds')
    new_df = dataframe.iloc[:, :2]
    new_style = new_df.style
    new_style._todo = styler_update(styler, new_df)
    new_style._compute()
    assert dict(new_style.ctx) == {
        (0, 0): [('background-color', '#fff5f0'), ('color', '#000000')],
        (0, 1): [('background-color', '#fff5f0'), ('color', '#000000')],
        (1, 0): [('background-color', '#fb694a'), ('color', '#f1f1f1')],
        (1, 1): [('background-color', '#fb694a'), ('color', '#f1f1f1')],
        (2, 0): [('background-color', '#67000d'), ('color', '#f1f1f1')],
        (2, 1): [('background-color', '#67000d'), ('color', '#f1f1f1')]
    }


@pytest.mark.parametrize('a, b, expected', [
    ('', '', 0),
    ('abc', '', 0),
    ('abc', 'xbc', 2),
    ('abc', 'abc', 3),
    ('x' * 200 + 'abc', 'y' * 300 + 'abc', 3),
    ('x' * 200, 'y' + 'x' * 150, 150),
])
def test_suffix_length(a, b, expected):
    assert suffix_length(a, b) == expected


def test_suffix_length_limit():
    assert suffix_length('aaaa', 'aaaa', 2) == 2


@pytest.mark.parametrize('old, new', [
    ('', 'abc'),
    ('abc', ''),
    ('<p>Hello</p>', '<p>Hello world</p>'),
    ('<p>a</p>', '<p>a</p><p>b</p>'),
    ('aaaa', 'aaaaaa'),
    ('abcabc', 'abc'),
    ('same', 'same'),
    ('<ul><li>a</li></ul>', '<ul><li>a</li><li>b</li></ul>'),
])
def test_splice_diff(old, new):
    start, end, patch = splice_diff(old, new)
    assert old[:start] + patch + old[end:] == new
    assert start <= end <= len(old)
    assert len(patch) == len(new) - (len(old) - (end - start))


def test_splice_diff_minimal_patch_before_closing_tags():
    assert splice_diff('<p>Hello</p>\n', '<p>Hello world</p>\n') == (8, 8, ' world')


@pytest.mark.parametrize('text, index, expected', [
    ('abc', 2, 2),
    ('é😀a', 1, 1),
    ('é😀a', 2, 3),
    ('😀😀a', 3, 5),
])
def test_utf16_offset(text, index, expected):
    assert utf16_offset(text, index) == expected
    assert len(text[:index].encode('utf-16-le')) // 2 == expected


@pytest.mark.parametrize(('time_str', 'expected'), [
    ('1w', dt.timedelta(weeks=1)),
    ('2d3h', dt.timedelta(days=2, hours=3)),
    ('30m', dt.timedelta(minutes=30)),
    ('0.5s', dt.timedelta(seconds=0.5)),
    ('1.5h', dt.timedelta(hours=1.5)),
    ('1h30m', dt.timedelta(hours=1, minutes=30)),
])
def test_parse_timedelta(time_str, expected):
    assert parse_timedelta(time_str) == expected


@pytest.mark.parametrize('time_str', ['', '90', 'abc', '1h30', '5 m'])
def test_parse_timedelta_invalid(time_str):
    assert parse_timedelta(time_str) is None


def test_descendents_tracks_new_and_collected_subclasses():
    import gc
    import weakref

    from panel.util import _descendents, _walk_descendents

    class Root:
        pass

    class Child(Root):
        pass

    assert _descendents(Root) == _walk_descendents(Root) == [Root, Child]
    assert _descendents(Root, concrete=True) == [Root, Child]

    class Late(Child):
        pass

    assert _descendents(Root) == [Root, Child, Late]

    ref = weakref.ref(Late)
    del Late
    gc.collect()
    assert ref() is None, 'the cache must not keep classes alive'
    assert _descendents(Root) == [Root, Child]


class _Locked(param.Parameterized):

    plain = param.Integer(default=0)

    frozen = param.Integer(default=1, constant=True)

    fixed = param.Integer(default=2, readonly=True)


def test_edit_readonly_class():
    class Locked(param.Parameterized):
        fixed = param.Integer(default=1, readonly=True)

    with edit_readonly(Locked):
        Locked.fixed = 2
    assert Locked().fixed == 2
    assert Locked.param.fixed.readonly and Locked.param.fixed.constant


def test_edit_readonly_before_super():
    class Locked(_Locked):
        def __init__(self):
            with edit_readonly(self):
                assert type(self).param.fixed.readonly
                assert type(self).param.frozen.constant
                super().__init__(fixed=3)
                self.frozen = 4

    obj = Locked()
    assert (obj.fixed, obj.frozen) == (3, 4)
    assert obj.param.fixed.readonly and obj.param.frozen.constant


def test_edit_readonly_unlocks_and_restores_locked_parameters():
    obj = _Locked()
    with edit_readonly(obj):
        obj.frozen = 10
        obj.fixed = 20
    assert (obj.frozen, obj.fixed) == (10, 20)
    assert obj.param.frozen.constant and not obj.param.frozen.readonly
    assert obj.param.fixed.readonly and obj.param.fixed.constant


def test_edit_readonly_restores_locked_parameters_on_error():
    obj = _Locked()
    with pytest.raises(ValueError):
        with edit_readonly(obj):
            raise ValueError
    assert obj.param.frozen.constant
    assert obj.param.fixed.readonly


def test_edit_readonly_metadata_watcher_can_update_another_slider():
    script = dedent('''
        from concurrent.futures import ThreadPoolExecutor

        from panel.widgets import IntSlider

        a, b = IntSlider(), IntSlider()

        def update(event):
            pool.submit(setattr, b, 'value', b.value + 1).result()

        with ThreadPoolExecutor(max_workers=1) as pool:
            a.param.watch(update, 'value_throttled', what='constant')
            a.value = 7
        assert (a.value, a.value_throttled, b.value, b.value_throttled) == (7, 7, 2, 2)
    ''')
    subprocess.run([sys.executable, '-c', script], check=True, timeout=20)


@pytest.mark.parametrize('on_entry', [True, False])
def test_edit_readonly_restores_after_watcher_error(on_entry):
    obj = _Locked()
    entered = False
    states = []

    def fail(event):
        states.append((event.new, obj.param.fixed.readonly, obj.param.fixed.constant))
        if not event.new and on_entry and event.name == 'fixed':
            raise RuntimeError('unlock')
        if event.new and event.name == 'frozen':
            raise RuntimeError('restore')

    watcher = obj.param.watch(fail, ['frozen', 'fixed'], what='constant')
    with pytest.raises(RuntimeError, match='unlock' if on_entry else 'restore'):
        with edit_readonly(obj):
            entered = True
    assert entered is not on_entry
    assert obj.param.frozen.constant
    assert obj.param.fixed.readonly and obj.param.fixed.constant
    assert states == [(False, False, False)] * 2 + [(True, True, True)] * 2

    obj.param.unwatch(watcher)
    with edit_readonly(obj):
        obj.fixed = 10
    assert obj.fixed == 10
    assert obj.param.fixed.readonly and obj.param.fixed.constant


@pytest.mark.parametrize('on_entry', [True, False])
def test_edit_readonly_restores_after_flag_setter_error(monkeypatch, on_entry):
    obj = _Locked()
    fixed = obj.param.fixed
    readonly = param.Integer.readonly

    def set_readonly(p, value):
        readonly.__set__(p, value)
        if p is fixed and value is not on_entry:
            raise RuntimeError('setter')

    monkeypatch.setattr(param.Integer, 'readonly', property(readonly.__get__, set_readonly))
    with pytest.raises(RuntimeError, match='setter'):
        with edit_readonly(obj):
            assert not on_entry
    assert obj.param.frozen.constant
    assert fixed.readonly and fixed.constant


def test_edit_readonly_does_not_write_unlocked_parameters(monkeypatch):
    obj = _Locked()
    plain = obj.param.plain
    writes = []
    original = type(plain).__setattr__

    def record(self, name, value):
        if self is plain and name in ('readonly', 'constant'):
            writes.append(name)
        return original(self, name, value)

    monkeypatch.setattr(type(plain), '__setattr__', record)
    with edit_readonly(obj):
        obj.plain = 5
    assert writes == []
    assert obj.plain == 5


@pytest.mark.parametrize('base', [param.Parameterized, Reactive])
def test_edit_readonly_reference_keeps_syncing(base):
    # Mirrors how panel-material-ui<0.17 links Page.busy to state.busy
    class Linked(base):
        source = param.Boolean(default=False)
        busy = param.Boolean(default=False, readonly=True, allow_refs=True)

    source = Linked()
    obj = Linked()
    with edit_readonly(obj):
        obj.busy = source.param.source
    source.source = True
    assert obj.busy is True


def test_edit_readonly_does_not_unlock_other_instances():
    obj, other = _Locked(), _Locked()
    with edit_readonly(obj):
        # Another session's instance of the same class
        with pytest.raises(TypeError):
            other.frozen = 10
        with pytest.raises(TypeError):
            other.fixed = 20
        obj.frozen = 10
    assert other.param.frozen.constant
    assert type(obj).param.frozen.constant
    assert obj.param.frozen.constant


def test_edit_readonly_overlapping_blocks_exit_out_of_order():
    obj = _Locked()
    started, release = threading.Event(), threading.Event()

    def edit():
        with edit_readonly(obj):
            started.set()
            assert release.wait(5)
            obj.frozen = 10
            obj.fixed = 20

    with ThreadPoolExecutor(max_workers=1) as pool:
        with edit_readonly(obj), edit_readonly(obj):
            future = pool.submit(edit)
            assert started.wait(5)
        release.set()
        future.result()
    assert (obj.frozen, obj.fixed) == (10, 20)
    assert obj.param.frozen.constant
    assert obj.param.fixed.readonly


def test_cancel_task_from_other_thread_cancels_on_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    try:
        task = asyncio.run_coroutine_threadsafe(_create_sleeping_task(), loop).result(5)
        cancelling_threads = []
        original_cancel = task.cancel

        def cancel(*args, **kwargs):
            cancelling_threads.append(threading.current_thread())
            return original_cancel(*args, **kwargs)

        task.cancel = cancel
        util.cancel_task(task)
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.01), loop).result(5)
        assert cancelling_threads == [thread]
        assert task.cancelled()
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()


async def _create_sleeping_task():
    return asyncio.get_running_loop().create_task(asyncio.sleep(10))


def test_isdatetime_empty_and_nonempty_lists():
    assert isdatetime([]) is False
    assert isdatetime(pd.Series([], dtype=object)) is False
    assert isdatetime(np.array([], dtype=object)) is False
    assert isdatetime([dt.date(2026, 1, 1)]) is True
    assert isdatetime([dt.datetime(2026, 1, 1), np.datetime64('2026-01-02')]) is True
    assert isdatetime([dt.date(2026, 1, 1), '2026-01-02']) is False
