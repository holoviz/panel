"""
Defines a FileSelector widget which allows selecting files and
directories on the server.
"""
from __future__ import annotations

import os
import pathlib
import posixpath
import re
import typing as t

from abc import abstractmethod
from fnmatch import fnmatch
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlparse

import param

from param.parameterized import Undefined

from ..io import PeriodicCallback
from ..layout import Column, Divider, Row
from ..viewable import Layoutable
from .base import CompositeWidget
from .button import Button
from .input import TextInput
from .select import CrossSelector

if t.TYPE_CHECKING:
    from fsspec import AbstractFileSystem

    from ..layout.base import ListLike, NamedListLike
    from ..models.widgets import DoubleClickEvent


_URL_PREFIX = re.compile(r'^[A-Za-z][A-Za-z0-9+.\-]*://')


def _normalize_url(path: str) -> str:
    prefix = match.group() if (match := _URL_PREFIX.match(path)) else ''
    path = path[len(prefix):]
    return prefix + (posixpath.normpath(path) if path else '')


def _normalize_file_patterns(file_pattern: str | list[str]) -> list[str]:
    if isinstance(file_pattern, str):
        return [file_pattern]
    if isinstance(file_pattern, list) and all(isinstance(p, str) for p in file_pattern):
        return file_pattern
    raise TypeError("file_pattern must be a str or a list of str")


def _scan_path(path: str, file_pattern: str | list[str] = '*') -> tuple[list[str], list[str]]:
    """
    Scans the supplied path for files and directories and optionally
    filters the files with the file keyword, returning a list of sorted
    paths of all directories and files.

    Parameters
    ----------
    path: str
        The path to search
    file_pattern: str | list[str]
        A glob-like pattern or list of patterns to filter the files

    Returns
    -------
    A sorted list of directory paths, A sorted list of files
    """
    patterns = _normalize_file_patterns(file_pattern)
    paths = [os.path.join(path, p) for p in os.listdir(path)]
    dirs = [p for p in paths if os.path.isdir(p)]
    files = [
        p for p in paths
        if os.path.isfile(p) and any(fnmatch(os.path.basename(p), pat) for pat in patterns)
    ]
    for p in paths:
        if not os.path.islink(p):
            continue
        path = os.path.realpath(p)
        if os.path.isdir(path):
            dirs.append(p)
        elif os.path.isfile(path):
            dirs.append(p)
        else:
            continue
    return dirs, files


class BaseFileProvider:

    fs = None

    @classmethod
    def from_filesystem(cls, fs):
        if fs is None:
            return LocalFileProvider()
        elif find_spec('fsspec'):
            from fsspec import AbstractFileSystem
            if isinstance(fs, AbstractFileSystem):
                return RemoteFileProvider(fs)
        raise ValueError(f"Unsupported filesystem type: {type(fs)}")

    @abstractmethod
    def ls(self, path):
        """
        Concrete classes must implement this method to list the content of a remote filesystem.

        Parameters
        ----------
        path: str
            The path to search

        Returns
        -------
        A tuple of two lists: the first one contains the directories, the second one contains the files.
        Each element of the lists is a string representing the *name* (not the full path) of the directory or file.
        """
        raise NotImplementedError()

    @staticmethod
    def normalize(path, root=None):
        return path

    def is_within(self, path, root):
        raise NotImplementedError()


class LocalFileProvider(BaseFileProvider):

    sep = os.path.sep

    def ls(self, path, file_pattern: str | list[str] = "[!.]*"):
        if not os.path.isdir(path):
            return [], []
        return _scan_path(path, file_pattern=file_pattern)

    def isdir(self, path):
        return os.path.isdir(path)

    @staticmethod
    def normalize(path, root=None):
        path = os.path.expanduser(os.path.normpath(path))
        path = Path(path)
        if not path.is_absolute():
            if root:
                path = Path(root).parent / path
            else:
                path = path.resolve()
        return str(path)

    @staticmethod
    def is_within(path, root):
        path = os.path.normcase(os.path.realpath(path))
        root = os.path.normcase(os.path.realpath(root))
        try:
            return os.path.commonpath([root, path]) == root
        except ValueError:
            return False


class RemoteFileProvider(BaseFileProvider):

    sep = '/'

    def __init__(self, fs: AbstractFileSystem):
        self.fs = fs

    @staticmethod
    def normalize(path, root=None):
        # Chained URLs (e.g. simplecache::s3://bucket) are normalized per link
        return '::'.join(_normalize_url(p) for p in str(path).split('::'))

    def is_within(self, path, root):
        # Compare the paths the filesystem actually resolves, so that
        # e.g. memory://root and memory:///root/sub are comparable.
        stripped_path, stripped_root = (
            posixpath.normpath(self.fs._strip_protocol(p)) for p in (path, root)
        )
        if stripped_root == '.':
            if stripped_path == '..' or stripped_path.startswith('../'):
                return False
            # A URL without a path (e.g. s3://) is the top of the filesystem,
            # while a bare relative root must not reach absolute paths.
            return bool(_URL_PREFIX.match(root.rsplit('::', 1)[-1])) or not stripped_path.startswith('/')
        try:
            return posixpath.commonpath([stripped_root, stripped_path]) == stripped_root
        except ValueError:
            return False

    def isdir(self, path):
        return self.fs.isdir(path)

    def ls(self, path: str, file_pattern: str | list[str] = "[!.]*"):
        if not path.endswith(self.sep):
            path += self.sep
        raw_ls = self.fs.ls(path, detail=True)
        prefix = ''
        if scheme:= urlparse(path).scheme:
            prefix = f'{scheme}://'
        dirs_fn = lambda x: f"{prefix}{x}{self.sep}" if ":" not in x else f"{x}{self.sep}"
        dirs = [dirs_fn(d['name']) for d in raw_ls if d['type'] == 'directory' ]
        files_fn = lambda x: f"{prefix}{x}" if ":" not in x else x
        patterns = _normalize_file_patterns(file_pattern)
        seen: dict[str, None] = {}
        for pattern in patterns:
            raw_glob = self.fs.glob(path + pattern, detail=True)
            for d in raw_glob.values():
                if d['type'] == 'file':
                    seen[files_fn(d['name'])] = None
        files = list(seen)
        return dirs, files


class BaseFileSelector(param.Parameterized):

    directory = param.String(default=os.getcwd(), doc="""
        The directory to explore.""")

    file_pattern = param.ClassSelector(default='*', class_=(str, list), doc="""
        A glob-like pattern or list of patterns to filter the files.""")

    only_files = param.Boolean(default=False, doc="""
        Whether to only allow selecting files.""")

    refresh_period = param.Integer(default=None, doc="""
        If set to non-None value indicates how frequently to refresh
        the directory contents in milliseconds.""")

    root_directory = param.String(default=None, doc="""
        If set, overrides directory parameter as the root directory
        beyond which users cannot navigate.""")

    value = param.List(default=[], item_type=(str, pathlib.Path), doc="""
        List of selected files.""")

    def __init__(
        self,
        directory: t.AnyStr | os.PathLike | None = None,
        fs: AbstractFileSystem | None = None,
        **params,
    ):
        self._provider = BaseFileProvider.from_filesystem(fs)
        if directory is not None:
            params["directory"] = self._provider.normalize(directory)
        if params.get('root_directory') is not None:
            params['root_directory'] = self._provider.normalize(params['root_directory'])
            params.setdefault('directory', params['root_directory'])
        elif directory is not None:
            params['root_directory'] = params['directory']
        super().__init__(**params)

        # Set up periodic callback
        self._periodic = PeriodicCallback(
            background=True, callback=self._refresh, period=self.refresh_period or 0
        )
        self.param.watch(self._update_periodic, 'refresh_period')
        if self.refresh_period:
            self._periodic.start()

    def _update_periodic(self, event: param.parameterized.Event):
        if event.new:
            self._periodic.period = event.new
            if not self._periodic.running:
                self._periodic.start()
        elif self._periodic.running:
            self._periodic.stop()

    @param.depends('file_pattern', watch=True)
    def _refresh(self):
        self._update_files(refresh=True)

    @property
    def _root_directory(self):
        return self.root_directory or self.directory

    @property
    def fs(self):
        return self._provider.fs

    def _within_root(self, path) -> bool:
        # Without an explicit root_directory (no directory was passed
        # either) navigation has never been restricted.
        if self.root_directory is None:
            return True
        return self._provider.is_within(
            self._provider.normalize(path), self._provider.normalize(self.root_directory)
        )

    def _is_root(self, path) -> bool:
        root = self._provider.normalize(self._root_directory)
        return self._provider.is_within(path, root) and self._provider.is_within(root, path)

    def _ls(self, path) -> tuple[list[t.Any], list[t.Any]]:
        dirs, files = self._provider.ls(path, self.file_pattern)
        if self.root_directory is None or not isinstance(self._provider, LocalFileProvider):
            return dirs, files
        # Symlinks resolving outside the root can't be opened, so don't offer them
        return (
            [p for p in dirs if self._within_root(p)],
            [p for p in files if self._within_root(p)],
        )


class BaseFileNavigator(BaseFileSelector, CompositeWidget):

    _composite_type: t.ClassVar[type[ListLike] | type[NamedListLike]] = Column

    def __init__(self, directory: t.AnyStr | os.PathLike | None = None, **params):
        super().__init__(directory=directory, **params)

        layout = {p: getattr(self, p) for p in Layoutable.param
                  if p not in ('name', 'height', 'margin', 'loading') and getattr(self, p) is not None}

        self._back = Button(
            label='◀', width=40, height=40, margin=(5, 10, 0, 0), disabled=True,
            align='end', on_click=self._go_back, sizing_mode=None
        )
        self._forward = Button(
            label='▶', width=40, height=40, margin=(5, 10, 0, 0), disabled=True,
            align='end', on_click=self._go_forward, sizing_mode=None
        )
        self._up = Button(
            label='⬆', width=40, height=40, margin=(5, 10, 0, 0), disabled=True,
            align='end', on_click=self._go_up, sizing_mode=None
        )
        self._directory = TextInput.from_param(
            self.param.directory, margin=(5, 10, 0, 0), width_policy='max', height_policy='max', sizing_mode=None
        )
        self._go = Button(
            label='⬇', disabled=True, width=40, height=40, margin=(5, 5, 0, 0),
            align='end', on_click=self._update_files, sizing_mode=None
        )
        self._reload = Button(
            label='↻', width=40, height=40, margin=(5, 0, 0, 10), align='end',
            on_click=self._update_files, sizing_mode=None
        )
        self._nav_bar = Row(
            self._back, self._forward, self._up, self._directory, self._go, self._reload,
            **dict(layout, width=None, margin=0, sizing_mode='stretch_width', visible=self.param.visible)
        )
        self._composite[:] = [self._nav_bar, Divider(margin=0, sizing_mode=None), self._selector]
        self._directory.param.watch(self._dir_change, 'value')
        self._directory.param.watch(self._update_files, 'enter_pressed')

        # Set up state
        self._stack: list[str] = []
        self._cwd = ""
        self._position = -1
        self._update_files(event=Undefined)  # type: ignore[arg-type]

    def _dir_change(self, event: param.parameterized.Event):
        path = self._provider.normalize(event.new)
        if not self._within_root(path):
            old = self._provider.normalize(event.old)
            self.directory = old if self._within_root(old) else self.root_directory
            return
        elif path != self.directory:
            self.directory = path
        self._go.disabled = path == self._cwd

    def _go_back(self, event: param.parameterized.Event):
        if self._position <= 0:
            return
        self._position -= 1
        self.directory = self._stack[self._position]
        self._update_files()
        self._forward.disabled = False
        if self._position == 0:
            self._back.disabled = True

    def _go_forward(self, event: param.parameterized.Event):
        if self._position >= len(self._stack) - 1:
            return
        self._position += 1
        self.directory = self._stack[self._position]
        self._update_files()

    def _go_up(self, event: param.parameterized.Event | None = None):
        path = self._cwd.split(self._provider.sep)
        parent = self._provider.sep.join(path[:-1]) or self._provider.sep
        if not self._within_root(parent):
            return
        self.directory = parent
        self._update_files(event=Undefined)  # type: ignore[arg-type]

    def _update_files(
        self, event: param.parameterized.Event | None = None, refresh: bool = False
    ) -> str | None:
        path = self._provider.normalize(self._directory.value)
        refresh = refresh or bool(event is not None and getattr(event, 'obj', None) is self._reload)
        if refresh:
            path = self._cwd
        elif not self._within_root(path):
            return None
        elif not self._provider.isdir(path):
            self._selector.options = ['Entered path is not valid']
            self._selector.disabled = True
            return None
        elif event is not None and (not self._stack or path != self._stack[-1]):
            self._stack.append(path)
            self._position += 1

        self._cwd = path
        if not refresh:
            self._go.disabled = True
        self._up.disabled = self._is_root(path)
        if self._position == len(self._stack)-1:
            self._forward.disabled = True
        if 0 <= self._position and len(self._stack) > 1:
            self._back.disabled = False
        return path


class FileSelector(BaseFileNavigator):
    """
    The `FileSelector` widget allows browsing the filesystem on the
    server and selecting one or more files in a directory.

    Reference: https://panel.holoviz.org/reference/widgets/FileSelector.html

    :Example:

    >>> FileSelector(directory='~', file_pattern='*.png')
    """

    show_hidden = param.Boolean(default=False, doc="""
        Whether to show hidden files and directories (starting with
        a period).""")

    size = param.Integer(default=10, doc="""
        The number of options shown at once (note this is the only
        way to control the height of this widget)""")

    _composite_type: t.ClassVar[type[ListLike] | type[NamedListLike]] = Column

    def __init__(
        self,
        directory: t.AnyStr | os.PathLike | None = None,
        fs: AbstractFileSystem | None = None,
        **params,
    ):
        from ..pane import Markdown
        if params.get('width') and params.get('height') and 'sizing_mode' not in params:
            params['sizing_mode'] = None

        layout = {p: getattr(self, p) for p in Layoutable.param
                  if p not in ('name', 'height', 'margin') and getattr(self, p) is not None}
        sel_layout = dict(layout, sizing_mode='stretch_width', height=300, margin=0)
        self._selector = CrossSelector(
            filter_fn=lambda p, f: fnmatch(f, p), size=self.param.size,
            **dict(sel_layout, visible=self.param.visible)
        )
        # Selected files outside the current listing must stay selected
        self._selector._restrict = False

        super().__init__(directory=directory, fs=fs, **params)

        style = 'h4 { margin-block-start: 0; margin-block-end: 0;}'
        self._selector._selected.insert(0, Markdown('#### Selected files', margin=0, sizing_mode=None, stylesheets=[style]))
        self._selector._unselected.insert(0, Markdown('#### File Browser', margin=0, sizing_mode=None, stylesheets=[style]))

        # Set up callback
        self._selector._lists[False].on_double_click(self._select_and_go)
        self._selector.param.watch(self._update_value, 'value')
        self._selector._lists[False].param.watch(self._select, 'value')
        self._selector._lists[False].param.watch(self._filter_denylist, 'options')

    def _select_and_go(self, event: DoubleClickEvent):
        relpath = event.option.replace('📁', '').replace('⬆ ', '')
        if relpath == '..':
            return self._go_up()
        sel = self._provider.normalize(os.path.join(self._cwd, relpath))
        if self._provider.isdir(sel):
            self._directory.value = sel
        else:
            self._directory.value = self._cwd
        self._update_files()

    def _update_value(self, event: param.parameterized.Event):
        value = [
            v for v in event.new if v != '..' and self._within_root(v) and
            (not self.only_files or os.path.isfile(v))
        ]
        self._selector.value = value
        self.value = value

    def _update_files(
        self, event: param.parameterized.Event | None = None, refresh: bool = False
    ):
        path = super()._update_files(event, refresh)
        if path is None:
            return None
        selected = t.cast('list[str | os.PathLike]', self.value)
        dirs, files = self._ls(path)
        for s in selected:
            check = os.path.realpath(s) if os.path.islink(s) else s
            if os.path.isdir(check):
                dirs.append(s)
            elif os.path.isfile(check):
                files.append(s)

        paths = [
            p for p in sorted(dirs)+sorted(files)
            if self.show_hidden or not os.path.basename(p).startswith('.')
        ]
        abbreviated = [
            ('📁' if f in dirs else '')+os.path.relpath(f, self._cwd)
            for f in paths
        ]
        if not self._up.disabled:
            paths.insert(0, '..')
            abbreviated.insert(0, '⬆ ..')

        options = dict(zip(abbreviated, paths))
        self._selector.options = options
        self._selector.value = selected
        return path

    def _filter_denylist(self, event: param.parameterized.Event):
        """
        Ensure that if unselecting a currently selected path and it
        is not in the current working directory then it is removed
        from the denylist.
        """
        dirs, files = self._ls(self._cwd)
        paths = [('📁' if p in dirs else '')+os.path.relpath(p, self._cwd) for p in dirs+files]
        denylist = self._selector._lists[False]
        options = dict(self._selector._items)
        self._selector.options.clear()
        prefix = [] if self._up.disabled else [('⬆ ..', '..')]
        self._selector.options.update(prefix+[
            (k, v) for k, v in options.items() if k in paths or v in self.value
        ])
        option_list = [o for o in denylist.options if o in paths]
        if not self._up.disabled:
            option_list.insert(0, '⬆ ..')
        denylist.options = option_list

    def _select(self, event: param.parameterized.Event):
        if len(event.new) != 1:
            self._directory.value = self._cwd
            return

        relpath = event.new[0].replace('📁', '').replace('⬆ ', '')
        sel = self._provider.normalize(os.path.join(self._cwd, relpath))
        if os.path.isdir(sel):
            self._directory.value = sel
        else:
            self._directory.value = self._cwd
