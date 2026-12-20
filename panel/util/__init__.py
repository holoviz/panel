"""
Various general utilities used in the panel codebase.
"""
from __future__ import annotations

import ast
import asyncio
import base64
import datetime as dt
import inspect
import json
import logging
import numbers
import os
import pathlib
import re
import sys
import threading
import typing as t
import urllib.parse as urlparse
import weakref

from collections import OrderedDict, defaultdict
from collections.abc import MutableMapping, MutableSequence
from datetime import datetime
from functools import lru_cache, partial
from html import escape  # noqa
from importlib import import_module

import bokeh
import bokeh.util.callback_manager
import numpy as np
import param

from bokeh.core import properties as bokeh_properties
from bokeh.core.has_props import _default_resolver
from bokeh.core.property.bases import Property
from bokeh.model import Model
from packaging.version import Version

from .checks import (  # noqa
    datetime_types, is_dataframe, is_holoviews, is_number, is_parameterized,
    is_series, isdatetime, isfile, isIn, isurl,
)
from .parameters import (  # noqa
    edit_readonly, extract_dependencies, get_method_owner,
    recursive_parameterized,
)

log = logging.getLogger('panel.util')

bokeh_version = Version(Version(bokeh.__version__).base_version)

PARAM_NAME_PATTERN = re.compile(r'^.*\d{5}$')

class LazyHTMLSanitizer:
    """
    Wraps nh3.clean lazily importing it on the first call to clean.
    """

    def __init__(self, **kwargs):
        self._sanitize = None
        kwargs.pop("strip", None)
        self._kwargs = kwargs

    def clean(self, text):
        if self._sanitize is None:
            import nh3
            self._sanitize = partial(nh3.clean, **self._kwargs)
        return self._sanitize(text)

HTML_SANITIZER = LazyHTMLSanitizer(strip=True)


def hashable(x):
    if isinstance(x, MutableSequence):
        return tuple(x)
    elif isinstance(x, MutableMapping):
        return tuple([(k,v) for k,v in x.items()])
    else:
        return x

def indexOf(obj, objs):
    """
    Returns the index of an object in a list of objects. Unlike the
    list.index method this function only checks for identity not
    equality.
    """
    for i, o in enumerate(objs):
        if o is obj:
            return i
        try:
            if o == obj:
                return i
        except Exception:
            pass
    raise ValueError(f'{obj} not in list')


def param_name(name: str) -> str:
    """
    Removes the integer id from a Parameterized class name.
    """
    match = re.findall(r'\D+(\d{5,})', name)
    return name[:name.index(match[0])] if match else name


def abbreviated_repr(value, max_length=25, natural_breaks=(',', ' ')):
    """
    Returns an abbreviated repr for the supplied object. Attempts to
    find a natural break point while adhering to the maximum length.
    """
    if isinstance(value, list):
        vrepr = '[' + ', '.join([abbreviated_repr(v) for v in value]) + ']'
    elif isinstance(value, param.Parameterized):
        vrepr = type(value).__name__
    else:
        vrepr = repr(value)
    if len(vrepr) > max_length:
        # Attempt to find natural cutoff point
        abbrev = vrepr[max_length//2:]
        natural_break = None
        for brk in natural_breaks:
            if brk in abbrev:
                natural_break = abbrev.index(brk) + max_length//2
                break
        if natural_break and natural_break < max_length:
            max_length = natural_break + 1

        end_char = ''
        if isinstance(value, list):
            end_char = ']'
        elif isinstance(value, OrderedDict):
            end_char = '])'
        elif isinstance(value, (dict, set)):
            end_char = '}'
        return vrepr[:max_length+1] + '...' + end_char
    return vrepr


def param_reprs(parameterized, skip=None):
    """
    Returns a list of reprs for parameters on the parameterized object.
    Skips default and empty values.
    """
    cls = type(parameterized).__name__
    param_reprs = []
    for p in sorted(parameterized.param):
        default = parameterized.param[p].default
        v = getattr(parameterized, p)
        equal = v is default
        if not equal:
            if isinstance(v, np.ndarray):
                if isinstance(default, np.ndarray):
                    equal = np.array_equal(v, default, equal_nan=True)
                else:
                    equal = False
            else:
                try:
                    equal = bool(v==default)
                except Exception:
                    equal = False

        if equal: continue
        elif v is None: continue
        elif isinstance(v, str) and v == '': continue
        elif isinstance(v, list) and v == []: continue
        elif isinstance(v, dict) and v == {}: continue
        elif (skip and p in skip) or (p == 'name' and v.startswith(cls)): continue
        else: v = abbreviated_repr(v)
        param_reprs.append(f'{p}={v}')
    return param_reprs


def full_groupby(l, key=lambda x: x):
    """
    Groupby implementation which does not require a prior sort
    """
    d = defaultdict(list)
    for item in l:
        d[key(item)].append(item)
    return d.items()


def value_as_datetime(value):
    """
    Retrieve the value tuple as a tuple of datetime objects.
    """
    if isinstance(value, numbers.Number):
        value = datetime.fromtimestamp(value / 1000, tz=dt.timezone.utc).replace(tzinfo=None)
    return value


def value_as_date(value):
    if isinstance(value, numbers.Number):
        value = datetime.fromtimestamp(value / 1000, tz=dt.timezone.utc).replace(tzinfo=None).date()
    elif isinstance(value, datetime):
        value = value.date()
    return value


def datetime_as_utctimestamp(value):
    """
    Converts a datetime to a UTC timestamp used by Bokeh internally.
    """
    return value.replace(tzinfo=dt.timezone.utc).timestamp() * 1000


_FLOAT_RE = re.compile(r'-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?')


def parse_query(query: str, *, keep_blank_values: bool = False) -> dict[str, t.Any]:
    """
    Parses a url query string, e.g. ?a=1&b=2.1&c=string, converting
    numeric strings to int or float types. Set keep_blank_values to
    retain empty values such as ?term= as empty strings.
    """
    query_dict = dict(urlparse.parse_qsl(query[1:], keep_blank_values=keep_blank_values))
    parsed_query: dict[str, t.Any] = {}
    for k, v in query_dict.items():
        if re.fullmatch(r'-?[0-9]+', v):
            parsed_query[k] = int(v)
        elif _FLOAT_RE.fullmatch(v):
            # Only plain decimal numbers, float() also accepts strings
            # such as 'nan', 'inf', '1_000' and ' 1 '
            parsed_query[k] = float(v)
        elif v.startswith(('[', '{')):
            try:
                parsed_query[k] = json.loads(v)
            except Exception:
                try:
                    parsed_query[k] = ast.literal_eval(v)
                except Exception:
                    log.warning(
                        f'Could not parse value {v!r} of query parameter {k}. '
                        'Parameter will be ignored.'
                    )
        elif v.lower() in ("true", "false"):
            parsed_query[k] = v.lower() == "true"
        else:
            parsed_query[k] = v
    return parsed_query


def base64url_encode(input):
    if isinstance(input, str):
        input = input.encode("utf-8")
    encoded = base64.urlsafe_b64encode(input).decode('ascii')
    # remove padding '=' chars that cause trouble
    return str(encoded.rstrip('='))


def base64url_decode(input):
    if isinstance(input, str):
        input = input.encode("ascii")

    rem = len(input) % 4

    if rem > 0:
        input += b"=" * (4 - rem)

    return base64.urlsafe_b64decode(input)


def decode_token(token: str, signed: bool = True) -> dict[str, t.Any]:
    """
    Decodes a signed or unsigned JWT token.
    """
    if signed and "." in token:
        signing_input, _ = token.encode('utf-8').rsplit(b".", 1)
        _, payload_segment = signing_input.split(b".", 1)
    else:
        payload_segment = token.encode('ascii')
    return json.loads(base64url_decode(payload_segment).decode('utf-8'))


class classproperty:

    def __init__(self, f):
        self.f = f

    def __get__(self, obj, owner):
        return self.f(owner)


def url_path(url: str) -> str:
    """
    Strips the protocol and domain from a URL returning just the path.
    """
    subpaths = url.split('//')[1:]
    return '/'.join('/'.join(subpaths).split('/')[1:])


def lazy_load(module, model, notebook=False, root=None, ext=None):
    from ..config import panel_extension as extension
    from ..io.state import state
    external_modules = {
        module: ext for ext, module in extension._imports.items()
    }
    ext = ext or module.split('.')[-1]
    ext_name = external_modules[module]
    loaded_extensions = state._extensions
    loaded = loaded_extensions is None or ext_name in loaded_extensions
    if module in sys.modules and loaded:
        # import_module waits for another thread still importing it,
        # unlike sys.modules which holds it before its body has run
        model_cls = getattr(import_module(module), model)
        if f'{model_cls.__module__}.{model}' not in Model.model_class_reverse_map:
            _default_resolver.add(model_cls)
        return model_cls

    from ..io.resource_spec import lazy_load_available

    # With lazy resource loading the component fetches what it needs at render
    # time, so a missing extension is no longer a rendering failure. It still
    # costs a round trip, hence the debug message. The extension is
    # deliberately *not* registered after the fact: doing so would put the
    # library in the page for every subsequent render and make the page
    # contents depend on when the component happened to be created.
    if lazy_load_available(notebook=notebook):
        param.main.param.log(
            param.DEBUG,
            f'{model} was not imported on instantiation and will load the '
            'resources it needs on demand. To load them up front pass the '
            'extension explicitly:'
            f'\n\npn.extension({ext!r})\n'
        )
        return getattr(import_module(module), model)

    # Only reached when on-demand loading is unavailable, so these really are
    # warnings about a component that may not render.
    if notebook:
        param.main.param.warning(
            f'{model} was not imported on instantiation and may not '
            'render in a notebook. Restart the notebook kernel and '
            'ensure you load it as part of the extension using:'
            f'\n\npn.extension(\'{ext}\')\n'
        )
    elif not loaded and state._is_launching:
        # If we are still launching the application it is not too late
        # to automatically load the extension and therefore ensure it
        # is included in the resources added to the served page
        param.main.param.warning(
            f'pn.extension was initialized but {ext!r} extension was not '
            'loaded. Since the application is still launching the extension '
            'was loaded automatically but we strongly recommend you load '
            'the extension explicitly with the following argument(s):'
            f'\n\npn.extension({ext!r})\n'
        )
        if loaded_extensions is None:
            state._extensions_[state.curdoc] = [ext_name]
        else:
            loaded_extensions.append(ext_name)
    elif not loaded:
        param.main.param.warning(
            f'pn.extension was initialized but {ext!r} extension was not '
            'loaded. In order for the required resources to be initialized '
            'ensure the extension is loaded with the following argument(s):'
            f'\n\npn.extension({ext!r})\n'
        )
    elif root is not None and root.ref['id'] in state._views:
        param.main.param.warning(
            f'{model} was not imported on instantiation and may not '
            'render in the served application. Ensure you add the '
            'following to the top of your application:'
            f'\n\npn.extension(\'{ext}\')\n'
        )
    return getattr(import_module(module), model)


_thread_flags = threading.local()


class thread_local_flag:
    """
    Instance attribute only visible to the thread that set it.

    Used for re-entrancy guards that mean "the current call stack is
    updating this component", so that a guard set while one thread
    updates a component, e.g. one shared between sessions, does not
    suppress updates made concurrently from another thread.
    """

    __slots__ = ('default', 'name')

    def __init__(self, default: t.Any = False):
        self.default = default

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    def __get__(self, obj: t.Any, objtype: type | None = None) -> t.Any:
        if obj is None:
            return self
        flags = getattr(_thread_flags, 'flags', None)
        if not flags:
            return self.default
        return flags.get((id(obj), self.name), self.default)

    def __set__(self, obj: t.Any, value: t.Any) -> None:
        try:
            flags = _thread_flags.flags
        except AttributeError:
            flags = _thread_flags.flags = {}
        # Keyed by id, which is safe since guards are reset before their
        # object can be collected and unset guards hold no entry
        if value == self.default:
            flags.pop((id(obj), self.name), None)
        else:
            flags[(id(obj), self.name)] = value


class _UpdateLock:
    def __init__(self) -> None:
        self._lock = threading.RLock()

    def __enter__(self) -> None:
        self._lock.acquire()

    def __exit__(self, *exc: t.Any) -> None:
        self._lock.release()

    # Copied components need independent locks, not the original lock's state.
    def __reduce__(self):
        return type(self), ()


def cancel_task(task: asyncio.Task) -> None:
    """
    Cancels a task from any thread. Task.cancel is not thread-safe, so a
    task whose event loop is running in another thread is cancelled on
    that loop.
    """
    loop = task.get_loop()
    if loop.is_running() and not on_loop(loop):
        loop.call_soon_threadsafe(task.cancel)
    else:
        task.cancel()


def on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    """
    Whether the current thread is running the supplied event loop.
    """
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def updating(fn):
    def wrapped(self, *args, **kwargs):
        updating = self._updating
        self._updating = True
        try:
            fn(self, *args, **kwargs)
        finally:
            self._updating = updating
    return wrapped


def clone_model(bokeh_model, include_defaults=False, include_undefined=False):
    properties = bokeh_model.properties_with_values(
        include_defaults=include_defaults, include_undefined=include_undefined
    )
    return type(bokeh_model)(**properties)


def function_name(func) -> str:
    """
    Returns the name of a function (or its string repr)
    """
    while isinstance(func, partial):
        func = func.func
    if hasattr(func, '__name__'):
        return func.__name__
    return str(func)


_period_regex = re.compile(
    r'((?P<weeks>\d+(\.\d+)?)w)?((?P<days>\d+(\.\d+)?)d)?((?P<hours>\d+(\.\d+)?)h)?'
    r'((?P<minutes>\d+(\.\d+)?)m)?((?P<seconds>\d+(\.\d+)?)s)?'
)

def parse_timedelta(time_str: str) -> dt.timedelta | None:
    parts = _period_regex.fullmatch(time_str)
    if not parts or not time_str:
        return None
    parts_dict = parts.groupdict()
    time_params = {}
    for (name, p) in parts_dict.items():
        if p:
            time_params[name] = float(p)
    return dt.timedelta(**time_params)


def fullpath(path: t.AnyStr | os.PathLike) -> str:
    """
    Expanduser and then abspath for a given path.
    """
    if '://' in str(path):
        return str(path)
    return str(os.path.abspath(os.path.expanduser(path)))


def base_version(version: str) -> str:
    """Extract the final release and if available pre-release (alpha, beta,
    release candidate) segments of a PEP440 version, defined with three
    components (major.minor.micro).

    Useful to avoid nbsite/sphinx to display the documentation HTML title
    with a not so informative and rather ugly long version (e.g.
    ``0.13.0a19.post4+g0695e214``). Use it in ``conf.py``::

        version = release = base_version(package.__version__)

    Return the version passed as input if no match is found with the pattern.
    """
    # look at the start for e.g. 0.13.0, 0.13.0rc1, 0.13.0a19, 0.13.0b10
    pattern = r"([\d]+\.[\d]+\.[\d]+(?:a|rc|b)?[\d]*)"
    match = re.match(pattern, version)
    if match:
        return match.group()
    else:
        return version


@lru_cache(maxsize=128)
def relative_to(path, other_path):
    try:
        pathlib.Path(path).relative_to(other_path)
        return True
    except Exception:
        return False


def flatten(line):
    """
    Flatten an arbitrarily nested sequence.

    Inspired by: pd.core.common.flatten

    Parameters
    ----------
    line : sequence
        The sequence to flatten

    Notes
    -----
    This only flattens list, tuple, and dict sequences.

    Returns
    -------
    flattened : generator
    """
    for element in line:
        if any(isinstance(element, tp) for tp in (list, tuple, dict)):
            yield from flatten(element)
        else:
            yield element


def styler_update(styler, new_df):
    """
    Updates the todo items on a pandas Styler object to apply to a new
    DataFrame.

    Parameters
    ----------
    styler: pandas.io.formats.style.Styler
      Styler objects
    new_df: pd.DataFrame
      New DataFrame to update the styler to do items

    Returns
    -------
    todos: list
    """
    todos = []
    for todo in styler._todo:
        if not isinstance(todo, tuple):
            todos.append(todo)
            continue
        ops = []
        for op in todo:
            if not isinstance(op, tuple):
                ops.append(op)
                continue
            op_fn = str(op[0])
            if ('_background_gradient' in op_fn or '_bar' in op_fn) and op[1] in (0, 1):
                if isinstance(op[2], list):
                    applies = op[2]
                else:
                    applies = np.array([
                        new_df[col].dtype.kind in 'uif' for col in new_df.columns
                    ])
                    if len(op[2]) == len(applies):
                        applies = np.logical_and(applies, op[2])
                op = (op[0], op[1], applies)
            ops.append(op)
        todo = tuple(ops)
        todos.append(todo)
    return todos


def try_datetime64_to_datetime(value):
    if isinstance(value, np.datetime64):
        value = value.astype('datetime64[ms]').astype(datetime)
    return value


async def to_async_gen(sync_gen):
    done = object()

    def safe_next():
        # Converts StopIteration to a sentinel value to avoid:
        # TypeError: StopIteration interacts badly with generators and cannot be raised into a Future
        try:
            return next(sync_gen)
        except StopIteration:
            return done

    while True:
        value = await asyncio.to_thread(safe_next)
        if value is done:
            break
        yield value

def unique_iterator(seq):
    """
    Returns an iterator containing all non-duplicate elements
    in the input sequence.
    """
    seen = set()
    for item in seq:
        if item not in seen:
            seen.add(item)
            yield item

def prefix_length(a: str, b: str) -> int:
    """
    Searches for the length of overlap in the starting
    characters of string b in a. Uses binary search
    if b is not already a prefix of a.
    """
    if a.startswith(b):
        return len(b)
    left, right = 0, min(len(a), len(b))
    while left < right:
        mid = (left + right + 1) // 2
        if a.startswith(b[:mid]):
            left = mid
        else:
            right = mid - 1
    return left


def suffix_length(a: str, b: str, limit: int | None = None) -> int:
    """
    Searches for the length of the common suffix of strings a and b,
    optionally capped at limit characters, using binary search.
    """
    la, lb = len(a), len(b)
    right = min(la, lb)
    if limit is not None:
        right = min(right, limit)
    # Common suffixes are usually short (closing tags), so gallop up
    # from a small window to avoid slicing large parts of the strings.
    left, probe = 0, 64
    while probe < right and a[la-probe:] == b[lb-probe:]:
        left, probe = probe, probe * 2
    right = min(right, probe)
    while left < right:
        mid = (left + right + 1) // 2
        if a[la-mid:] == b[lb-mid:]:
            left = mid
        else:
            right = mid - 1
    return left


_ASTRAL = re.compile('[\U00010000-\U0010FFFF]')

def utf16_offset(text: str, index: int) -> int:
    """
    Converts a code point index into text to the UTF-16 code unit
    index JavaScript uses, where astral characters (e.g. emoji) take
    up two units.
    """
    if text.isascii():
        return index
    return index + len(_ASTRAL.findall(text, 0, index))


def splice_diff(old: str, new: str) -> tuple[int, int, str]:
    """
    Computes a single splice transforming old into new, such that
    `new == old[:start] + patch + old[end:]`.

    Returns
    -------
    start: int
        Length of the common prefix.
    end: int
        Index in old where the common suffix begins.
    patch: str
        The replacement for old[start:end].
    """
    start = prefix_length(new, old)
    suffix = suffix_length(new, old, min(len(old), len(new)) - start)
    return start, len(old) - suffix, new[start:len(new)-suffix]


def camel_to_kebab(name):
    # Use regular expressions to insert a hyphen before each uppercase letter not at the start,
    # and between a lowercase and uppercase letter.
    kebab_case = re.sub(r'([a-z0-9])([A-Z])', r'\1-\2', name)
    kebab_case = re.sub(r'([A-Z]+)([A-Z][a-z0-9])', r'\1-\2', kebab_case)
    return kebab_case.lower()


def _is_abstract(class_: type) -> bool:
    """Added from Param."""
    if inspect.isabstract(class_):
        return True
    try:
        return class_.abstract
    except AttributeError:
        return False


def _subclass_count(class_: type) -> int:
    """
    Fingerprints the subclass hierarchy of class_, defining a new subclass
    or collecting one changes it (__subclasses__ only holds weak references).
    """
    count = 0
    stack = [class_]
    while stack:
        cls = stack.pop()
        count += 1
        try:
            stack.extend(cls.__subclasses__())
        except TypeError:
            continue
    return count


_descendents_cache: dict[tuple[type, bool], tuple[int, list[weakref.ReferenceType[type]]]] = {}


def _descendents(class_: type, concrete: bool = False) -> list[type]:
    """Added from Param to be used instead of concrete_descendents that clobber
    class names."""
    if not isinstance(class_, type):
        raise TypeError(f"descendents expected a class object, not {type(class_).__name__}")
    # The walk is cached because pane type resolution calls this for every
    # pn.panel() call. Weak references keep the cache from pinning classes
    # (e.g. ones defined in a notebook cell) that would otherwise be collected.
    count = _subclass_count(class_)
    cached = _descendents_cache.get((class_, concrete))
    if cached is not None and cached[0] == count:
        resolved = [ref() for ref in cached[1]]
        if all(kls is not None for kls in resolved):
            return t.cast('list[type]', resolved)
    out = _walk_descendents(class_, concrete)
    _descendents_cache[(class_, concrete)] = (count, [weakref.ref(kls) for kls in out])
    return out


def _walk_descendents(class_: type, concrete: bool = False) -> list[type]:
    q = [class_]
    out: list[type] = []
    while len(q):
        x = q.pop(0)
        out.insert(0, x)
        try:
            subclasses: list[type] = x.__subclasses__()
        except TypeError:
            # TypeError raised when __subclasses__ is called on unbound methods,
            # on `type` for example.
            continue
        for b in subclasses:
            if b not in q and b not in out:
                q.append(b)
    return [kls for kls in out if not (concrete and _is_abstract(kls))][::-1]


_orig_check_callback = bokeh.util.callback_manager._check_callback
_orig_nargs = bokeh.util.callback_manager._nargs

def set_bokeh_validation(validate: bool):
    """
    Sets the bokeh validation mode for properties and callbacks.

    Parameters
    ----------
    validate: bool
        Whether to enable validation.
    """
    # `Property._should_validate` is for Bokeh 3.10.1 or lower
    # https://github.com/bokeh/bokeh/pull/15548
    set_default = getattr(bokeh_properties, "set_validation_default", None)
    if set_default is None:
        Property._should_validate = validate
    else:
        set_default(validate)
    if validate:
        bokeh.util.callback_manager._check_callback = _orig_check_callback
        bokeh.util.callback_manager._nargs = _orig_nargs
    else:
        def _check_callback(callback, fargs, what=None): return
        def _nargs(fn): return 1
        bokeh.util.callback_manager._check_callback = _check_callback
        bokeh.util.callback_manager._nargs = _nargs
