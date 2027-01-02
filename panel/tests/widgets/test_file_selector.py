import os

from pathlib import Path

import pytest

from param.parameterized import discard_events

from panel.models.widgets import DoubleClickEvent
from panel.widgets.file_selector import (
    FileSelector, LocalFileProvider, RemoteFileProvider,
)

FILE_PATH = Path(__file__)


@pytest.fixture
def test_dir(tmp_path):
    test_dir = tmp_path / 'test_dir'
    subdir1 = test_dir / 'subdir1'
    subdir2 = test_dir / 'subdir2'
    a = subdir1 / "a"
    b = subdir1 / "b"

    subdir1.mkdir(parents=True)
    subdir2.mkdir(parents=True)
    a.write_text("")
    b.write_text("")

    yield str(test_dir)

@pytest.fixture
async def fs():
    pytest.importorskip("fsspec")
    from fsspec.implementations.local import LocalFileSystem
    fs = LocalFileSystem()
    yield fs

def test_local_file_provider_is_dir():
    provider = LocalFileProvider()
    assert not provider.isdir(FILE_PATH)
    assert provider.isdir(FILE_PATH.parent)

def test_local_file_provider_ls():
    provider = LocalFileProvider()
    dirs, files = provider.ls(FILE_PATH.parent, '*test_file_selector*')
    assert files == [str(FILE_PATH)]

def test_remote_file_provider_is_dir(fs):
    provider = RemoteFileProvider(fs=fs)
    provider.sep = os.sep
    assert not provider.isdir(FILE_PATH)
    assert provider.isdir(FILE_PATH.parent)

def test_remote_file_provider_ls(fs):
    provider = RemoteFileProvider(fs=fs)
    provider.sep = os.sep
    dirs, files = provider.ls(os.fspath(FILE_PATH.parent), '*test_file_selector*')
    assert files == [os.fspath(FILE_PATH).replace(os.sep, "/")]

def test_file_selector_init(test_dir):
    selector = FileSelector(test_dir)

    assert selector._selector.options == {
        '\U0001f4c1subdir1': os.path.join(test_dir, 'subdir1'),
        '\U0001f4c1subdir2': os.path.join(test_dir, 'subdir2')
    }


def test_file_selector_address_bar(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')

    assert not selector._go.disabled

    selector._go.clicks = 1

    assert selector._cwd == os.path.join(test_dir, 'subdir1')
    assert selector._go.disabled
    assert selector._forward.disabled
    assert not selector._back.disabled
    assert selector._selector.options == {
        '⬆ ..': '..',
        'a': os.path.join(test_dir, 'subdir1', 'a'),
        'b': os.path.join(test_dir, 'subdir1', 'b'),
    }

    selector._up.clicks = 1

    selector._selector._lists[False].value = ['subdir1']

    assert selector._directory.value == os.path.join(test_dir, 'subdir1')

    selector._selector._lists[False].value = []

    assert selector._directory.value == test_dir


def test_file_selector_back_and_forward(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._cwd == os.path.join(test_dir, 'subdir1')
    assert not selector._back.disabled
    assert selector._forward.disabled

    selector._back.clicks = 1

    assert selector._cwd == test_dir
    assert selector._back.disabled
    assert not selector._forward.disabled

    selector._forward.clicks = 1

    assert selector._cwd == os.path.join(test_dir, 'subdir1')


def test_file_selector_up(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._cwd == os.path.join(test_dir, 'subdir1')

    selector._up.clicks = 1

    assert selector._cwd == test_dir


def test_file_selector_select_files(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    selector._selector._lists[False].value = ['a']
    selector._selector._buttons[True].clicks = 1

    assert selector.value == [os.path.join(test_dir, 'subdir1', 'a')]

    selector._selector._lists[False].value = ['b']
    selector._selector._buttons[True].clicks = 2

    assert selector.value == [
        os.path.join(test_dir, 'subdir1', 'a'),
        os.path.join(test_dir, 'subdir1', 'b')
    ]

    selector._selector._lists[True].value = ['a', 'b']
    selector._selector._buttons[False].clicks = 2

    assert selector.value == []


def test_file_selector_only_files(test_dir):
    selector = FileSelector(test_dir, only_files=True)

    selector._selector._lists[False].value = ['\U0001f4c1subdir1']
    selector._selector._buttons[True].clicks = 1

    assert selector.value == []
    assert selector._selector._lists[False].options == ['\U0001f4c1subdir1', '\U0001f4c1subdir2']


def test_file_selector_file_pattern(test_dir):
    selector = FileSelector(test_dir, file_pattern='a')

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._selector._lists[False].options == ['⬆ ..', 'a']

    selector.file_pattern = 'b'
    assert selector._selector._lists[False].options == ['⬆ ..', 'b']


def test_file_selector_file_pattern_list(test_dir):
    selector = FileSelector(test_dir, file_pattern=['a', 'b'])

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._selector._lists[False].options == ['⬆ ..', 'a', 'b']


def test_file_selector_file_pattern_list_empty(test_dir):
    selector = FileSelector(test_dir, file_pattern=[])

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._selector._lists[False].options == ['⬆ ..']


def test_local_file_provider_ls_multiple_patterns(test_dir):
    provider = LocalFileProvider()
    subdir1 = os.path.join(test_dir, 'subdir1')
    _, files = provider.ls(subdir1, ['a*', 'a', 'b'])
    assert sorted(files) == [
        os.path.join(subdir1, 'a'),
        os.path.join(subdir1, 'b'),
    ]
    _, empty = provider.ls(subdir1, [])
    assert empty == []
    with pytest.raises(TypeError, match='file_pattern must be a str or a list of str'):
        provider.ls(subdir1, ['a', 123])


def test_remote_file_provider_ls_multiple_patterns(fs, test_dir):
    provider = RemoteFileProvider(fs=fs)
    provider.sep = os.sep
    subdir1 = os.path.join(test_dir, 'subdir1')
    _, files = provider.ls(subdir1, ['a*', 'a', 'b'])
    assert sorted(files) == [
        os.path.join(subdir1, 'a').replace(os.sep, '/'),
        os.path.join(subdir1, 'b').replace(os.sep, '/'),
    ]
    _, empty = provider.ls(subdir1, [])
    assert empty == []


def test_file_selector_double_click_up(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    assert selector._directory.value == os.path.join(test_dir, 'subdir1')

    selector._select_and_go(DoubleClickEvent(option='⬆ ..', model=None))

    assert selector._directory.value == test_dir

def test_file_selector_cannot_select_up(test_dir):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    selector._selector._lists[False].value = ['⬆ ..']
    selector._selector._buttons[True].param.trigger('clicks')

    assert not selector._selector._lists[False].value
    assert not selector._selector._lists[True].options
    assert not selector.value


def test_file_selector_cannot_escape_root_directory(test_dir):
    selector = FileSelector(test_dir)
    assert selector.root_directory == test_dir
    sibling = os.path.join(os.path.dirname(test_dir), 'test_dir_sibling')
    os.makedirs(sibling, exist_ok=True)
    selector._directory.value = sibling
    assert selector.directory == test_dir


def test_file_selector_filesystem_root_directory(test_dir):
    root = Path(test_dir).anchor
    selector = FileSelector(root, root_directory=root)
    selector._directory.value = test_dir
    assert selector.directory == test_dir


def test_file_selector_multiple_across_dirs(test_dir):
    selector = FileSelector(test_dir)

    selector._selector._lists[False].value = ['\U0001f4c1subdir2']
    selector._selector._buttons[True].clicks = 1

    assert selector.value == [os.path.join(test_dir, 'subdir2')]

    selector._directory.value = os.path.join(test_dir, 'subdir1')
    selector._go.clicks = 1

    selector._selector._lists[False].value = ['a']
    selector._selector._buttons[True].clicks = 2

    assert selector.value == [os.path.join(test_dir, 'subdir2'),
                              os.path.join(test_dir, 'subdir1', 'a')]

    selector._selector._lists[True].value = ['\U0001f4c1'+os.path.join('..', 'subdir2')]
    selector._selector._buttons[False].clicks = 1

    assert selector._selector.options == {
        '⬆ ..': '..',
        'a': os.path.join(test_dir, 'subdir1', 'a'),
        'b': os.path.join(test_dir, 'subdir1', 'b'),
    }
    assert selector._selector._lists[False].options == ['⬆ ..', 'b']
    assert selector.value == [os.path.join(test_dir, 'subdir1', 'a')]


@pytest.fixture
def outside_dir(test_dir):
    outside = Path(test_dir).parent / 'test_dir2'
    outside.mkdir()
    (outside / 'secret.txt').write_text("")
    return str(outside)


@pytest.mark.parametrize('suffix', [
    'x://../..', 'x://../../test_dir2', '..', os.path.join('subdir1', '..', '..'),
    os.path.join('..', 'test_dir2'),
])
def test_file_selector_directory_cannot_escape_root(test_dir, outside_dir, suffix):
    selector = FileSelector(test_dir)

    selector._directory.value = os.path.join(test_dir, suffix)

    assert selector.directory == test_dir
    assert selector._directory.value == test_dir

    selector._go.clicks = 1

    assert selector._cwd == test_dir
    assert not any(outside_dir in str(p) for p in selector._selector.options.values())


def test_file_selector_sibling_with_root_prefix(test_dir, outside_dir):
    selector = FileSelector(test_dir, root_directory=test_dir)

    selector._directory.value = outside_dir

    assert selector.directory == test_dir


def test_file_selector_update_files_rejects_path_outside_root(test_dir, outside_dir):
    selector = FileSelector(test_dir)
    options = dict(selector._selector.options)

    with discard_events(selector._directory):
        selector._directory.value = os.path.join(test_dir, 'x://..', '..')
    selector._go.clicks = 1

    assert selector._cwd == test_dir
    assert selector._selector.options == options


def test_file_selector_navigation_cannot_escape_root(test_dir, outside_dir):
    selector = FileSelector(test_dir)

    selector._up.clicks = 1
    assert selector._cwd == test_dir

    selector._back.clicks = 1
    selector._forward.clicks = 1
    assert selector._cwd == test_dir

    selector._select_and_go(DoubleClickEvent(option='\U0001f4c1../test_dir2', model=None))
    assert selector._cwd == test_dir

    selector._selector._lists[False].value = ['\U0001f4c1../test_dir2']
    assert selector._directory.value == test_dir


def test_file_selector_value_outside_root_rejected(test_dir, outside_dir):
    selector = FileSelector(test_dir)
    inside = os.path.join(test_dir, 'subdir1', 'a')
    outside = os.path.join(outside_dir, 'secret.txt')

    selector._selector.value = [inside, outside, os.path.join(test_dir, 'x://..', '..', 'test_dir2', 'secret.txt')]

    assert selector.value == [inside]


@pytest.fixture
def memory_fs():
    pytest.importorskip("fsspec")
    from fsspec.implementations.memory import MemoryFileSystem
    fs = MemoryFileSystem()
    fs.pipe('/root/sub/a.txt', b'')
    fs.pipe('/root2/secret.txt', b'')
    yield fs
    fs.rm(['/root', '/root2'], recursive=True)


@pytest.mark.parametrize('root', ['/root', 'memory://root'])
@pytest.mark.parametrize('target', [
    '{root}/x://../..', '{root}/../root2', '{root}/sub/../..', 'memory:///root2', '/root2',
])
def test_remote_file_selector_cannot_escape_root(memory_fs, root, target):
    selector = FileSelector(root, fs=memory_fs)

    selector._directory.value = target.format(root=root)

    assert selector.directory == root

    selector._go.clicks = 1

    assert selector._cwd == root
    assert not any('root2' in str(p) for p in selector._selector.options.values())


def test_remote_file_selector_navigate_into_subdir(memory_fs):
    selector = FileSelector('memory://root', fs=memory_fs)

    selector._directory.value = selector._selector.options['\U0001f4c1sub']
    selector._go.clicks = 1

    assert selector._cwd == 'memory:///root/sub'
    assert 'memory:///root/sub/a.txt' in selector._selector.options.values()


def test_remote_file_selector_keeps_selection_when_navigating(memory_fs):
    selector = FileSelector('/root/sub', fs=memory_fs, root_directory='/root')
    selector._selector.value = ['/root/sub/a.txt']
    values = []
    selector.param.watch(lambda e: values.append(e.new), 'value')

    selector._directory.value = '/root'
    selector._go.clicks = 1

    assert '/root/sub/a.txt' not in selector._selector.options.values()
    assert selector.value == ['/root/sub/a.txt']
    assert values == []


def test_remote_file_selector_up_uses_provider_sep(memory_fs, monkeypatch):
    selector = FileSelector('memory://root', fs=memory_fs)
    selector._directory.value = selector._selector.options['\U0001f4c1sub']
    selector._go.clicks = 1

    with monkeypatch.context() as m:
        m.setattr(os.path, 'sep', '\\')
        selector._up.clicks = 1

    assert selector._cwd == 'memory:///root'


def test_remote_file_provider_relative_root_excludes_absolute_paths():
    pytest.importorskip("fsspec")
    from fsspec.spec import AbstractFileSystem
    provider = RemoteFileProvider(AbstractFileSystem())

    assert provider.is_within('sub', '.')
    assert not provider.is_within('/etc', '.')
    assert not provider.is_within('/etc', '')
    assert not provider.is_within('../etc', '.')


def test_remote_file_selector_url_without_path_is_filesystem_root(memory_fs):
    selector = FileSelector('memory://', fs=memory_fs)

    selector._directory.value = 'memory:///root2'
    selector._go.clicks = 1

    assert selector._cwd == 'memory:///root2'


def test_remote_file_selector_up_disabled_at_root(memory_fs):
    selector = FileSelector('memory://root', fs=memory_fs)

    selector._directory.value = selector._selector.options['\U0001f4c1sub']
    selector._go.clicks = 1
    selector._up.clicks = 1

    assert selector._up.disabled
    assert '⬆ ..' not in selector._selector.options


def test_remote_file_selector_explicit_none_root_directory(memory_fs):
    selector = FileSelector('/root', root_directory=None, fs=memory_fs)

    assert selector.root_directory == '/root'
    assert selector._cwd == '/root'

    selector._directory.value = '/root2'

    assert selector.directory == '/root'


@pytest.mark.parametrize('path', [
    'simplecache::s3://bucket/dir', 'zip://inner/dir::s3://bucket/a.zip'
])
def test_remote_file_provider_normalize_keeps_chained_urls(path):
    assert RemoteFileProvider.normalize(path) == path


def test_remote_file_provider_normalize_chained_url_parent():
    assert RemoteFileProvider.normalize('simplecache::s3://bucket/dir/../..') == 'simplecache::s3://.'


def test_file_selector_empty_directory_is_root(test_dir, outside_dir, monkeypatch):
    monkeypatch.chdir(test_dir)
    selector = FileSelector('')

    assert selector.root_directory == os.getcwd()

    selector._directory.value = outside_dir

    assert selector.directory == os.getcwd()


def test_file_selector_root_directory_without_directory(test_dir, outside_dir, monkeypatch):
    monkeypatch.chdir(outside_dir)
    selector = FileSelector(root_directory=test_dir)

    assert selector.directory == test_dir
    assert selector._cwd == test_dir
    assert selector._selector.options == {
        '\U0001f4c1subdir1': os.path.join(test_dir, 'subdir1'),
        '\U0001f4c1subdir2': os.path.join(test_dir, 'subdir2')
    }


def test_file_selector_rejected_directory_never_reverts_outside_root(test_dir, outside_dir):
    selector = FileSelector(os.path.dirname(test_dir))
    selector.root_directory = test_dir

    selector._directory.value = outside_dir

    assert selector.directory == test_dir


def test_local_file_provider_is_within_resolves_symlinks(test_dir, outside_dir):
    outside_file = Path(outside_dir) / 'other.txt'
    outside_file.write_text('')
    outside_link = os.path.join(test_dir, 'link_outside')
    inside_link = os.path.join(test_dir, 'link_inside')
    try:
        os.symlink(outside_dir, outside_link)
        os.symlink(os.path.join(test_dir, 'subdir1'), inside_link)
    except OSError:
        pytest.skip("symlinks not supported in this environment")

    provider = LocalFileProvider()
    assert not provider.is_within(outside_link, test_dir)
    assert not provider.is_within(os.path.join(outside_link, 'other.txt'), test_dir)
    assert provider.is_within(inside_link, test_dir)
    assert provider.is_within(os.path.join(inside_link, 'a'), test_dir)


def test_file_selector_symlink_target_must_be_within_root(test_dir, outside_dir):
    outside_file = Path(outside_dir) / 'other.txt'
    outside_file.write_text('')
    outside_dir_link = os.path.join(test_dir, 'link_outside')
    outside_file_link = os.path.join(test_dir, 'link_file_outside')
    inside_dir_link = os.path.join(test_dir, 'link_inside')
    try:
        os.symlink(outside_dir, outside_dir_link)
        os.symlink(str(outside_file), outside_file_link)
        os.symlink(os.path.join(test_dir, 'subdir1'), inside_dir_link)
    except OSError:
        pytest.skip("symlinks not supported in this environment")

    selector = FileSelector(test_dir)

    selector._directory.value = outside_dir_link
    assert selector.directory == test_dir
    selector._go.clicks = 1
    assert selector._cwd == test_dir

    inside_file = os.path.join(test_dir, 'subdir1', 'a')
    selector._selector.value = [inside_file, outside_file_link]
    assert selector.value == [inside_file]

    selector._directory.value = inside_dir_link
    selector._go.clicks = 1
    assert selector._cwd == inside_dir_link


def test_file_selector_lists_only_symlinks_resolving_within_root(test_dir, outside_dir):
    outside_file = Path(outside_dir) / 'other.txt'
    outside_file.write_text('')
    try:
        os.symlink(outside_dir, os.path.join(test_dir, 'link_outside'))
        os.symlink(str(outside_file), os.path.join(test_dir, 'link_file_outside'))
        os.symlink(os.path.join(test_dir, 'subdir1'), os.path.join(test_dir, 'link_inside'))
    except OSError:
        pytest.skip("symlinks not supported in this environment")

    selector = FileSelector(test_dir)

    listed = [os.path.basename(p) for p in selector._selector.options.values()]
    assert 'link_inside' in listed
    assert 'link_outside' not in listed
    assert 'link_file_outside' not in listed

    selector._selector._lists[False].options = list(selector._selector._lists[False].options)
    denylist = [o.replace('📁', '') for o in selector._selector._lists[False].options]
    assert 'link_outside' not in denylist
    assert 'link_file_outside' not in denylist
