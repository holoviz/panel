"""This module contains tests of the Terminal"""
import errno
import os
import subprocess as sp
import sys
import threading
import time

from copy import deepcopy
from io import StringIO
from unittest.mock import Mock, call, patch

import pytest

from bokeh.document import Document

import panel as pn

from panel._extensions.terminal._subprocess import _Run
from panel.io.state import set_curdoc
from panel.tests.util import not_windows, wait_until
from panel.util import edit_readonly
from panel.widgets import Terminal

_SCRIPT = """
import ast, atexit, os, sys, time, warnings
from panel.widgets import Terminal

marker = sys.argv[1]
atexit.register(lambda: open(marker, 'a').write(f'{os.getpid()}\\n'))

terminal = Terminal()
sub = terminal.subprocess
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter('always')
    sub.run(*ast.literal_eval(sys.argv[2]), **ast.literal_eval(sys.argv[3]))
print('WARNINGS', [str(w.message) for w in caught])
for _ in range(100):
    if not sub.running:
        break
    time.sleep(0.05)
print('RUNNING' if sub.running else 'DONE', repr(terminal.output))
"""

_IGNORE_TERMINATION = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
print('ready')
time.sleep(30)
"""


def test_terminal_constructor():
    terminal = Terminal()
    terminal.write("Hello")

    assert repr(terminal).startswith("Terminal(")

def test_name_aliases_label():
    terminal = Terminal()
    terminal.name = 'Logs'
    assert terminal.name == terminal.label == 'Logs'
    terminal.label = 'Output'
    assert terminal.name == terminal.label == 'Output'


def test_terminal(document, comm):
    terminal = Terminal("Hello")
    terminal.write(" World!")

    model = terminal.get_root(document, comm)

    assert model.data.history == "Hello World!"

    terminal.clear()

    assert terminal._clears == model.data._clears == 1
    assert model.data._output[-2:] == (True, '')
    assert terminal.output == ""

    model2 = terminal.get_root(document, comm)

    assert model2.data.history == ""


@not_windows
@pytest.mark.subprocess
async def test_subprocess():
    args = "bash"
    terminal = Terminal()

    subprocess = terminal.subprocess
    subprocess.args = args

    assert subprocess._terminal == terminal
    assert subprocess.args == args
    assert not subprocess.running
    assert repr(subprocess).startswith("TerminalSubprocess(")

    subprocess.run()
    assert subprocess.running
    assert subprocess._child_pid
    assert subprocess._fd  # file descriptor

    subprocess.kill()
    assert not subprocess.running
    assert subprocess._child_pid == 0
    assert subprocess._fd == 0


@not_windows
@pytest.mark.subprocess
async def test_run_list_args():
    terminal = Terminal()
    subprocess = terminal.subprocess
    subprocess.args = ["ls", "-l"]
    subprocess.run()
    count = 0
    while not subprocess.running and count < 10:
        time.sleep(0.1)
        count += 1
    assert subprocess.running
    subprocess.kill()
    assert not subprocess.running


def _run_script(tmp_path, args, kwargs=None):
    marker = tmp_path / 'marker'
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(sys.path)}
    proc = sp.run(
        [sys.executable, '-c', _SCRIPT, str(marker), repr(args), repr(kwargs or {})],
        capture_output=True, text=True, timeout=60, env=env
    )
    assert proc.returncode == 0, proc.stderr
    pids = marker.read_text().split() if marker.exists() else []
    return proc.stdout.strip(), pids


@not_windows
@pytest.mark.subprocess
def test_subprocess_child_does_not_run_parent_atexit_handlers(tmp_path):
    out, pids = _run_script(tmp_path, [sys.executable, '-c', 'print("hello")'])
    assert "DONE" in out
    assert 'hello' in out
    assert len(pids) == 1


@not_windows
@pytest.mark.subprocess
def test_subprocess_failed_exec_does_not_run_parent_code(tmp_path):
    out, pids = _run_script(tmp_path, ['this-command-does-not-exist'])
    assert "DONE" in out
    assert 'this-command-does-not-exist' in out or 'No such file' in out
    assert len(pids) == 1


@not_windows
@pytest.mark.subprocess
def test_subprocess_cwd_env_and_shell(tmp_path):
    out, pids = _run_script(
        tmp_path, ['echo $PWD-$FOO'],
        {'shell': True, 'cwd': str(tmp_path), 'env': {'FOO': 'bar', 'PATH': '/bin:/usr/bin'}}
    )
    assert "DONE" in out
    assert f'{tmp_path.resolve()}-bar' in out.replace('\\r', '').replace(str(tmp_path), str(tmp_path.resolve()))
    assert len(pids) == 1


@not_windows
@pytest.mark.subprocess
@pytest.mark.parametrize('shell', [False, True])
def test_subprocess_executable(shell):
    terminal = Terminal()
    args = ['print(42)'] if shell else ['unused', '-c', 'print(42)']
    terminal.subprocess.run(*args, executable=sys.executable, shell=shell)
    wait_until(lambda: not terminal.subprocess.running)
    assert terminal.output.strip() == '42'


@not_windows
@pytest.mark.subprocess
def test_subprocess_unsupported_kwargs_warn(tmp_path):
    out, pids = _run_script(tmp_path, [sys.executable, '-c', 'print("hello")'], {'timeout': 1})
    assert 'timeout' in out.splitlines()[0]
    assert 'DONE' in out
    assert 'hello' in out
    assert len(pids) == 1


def test_cannot_assign_string_args_with_spaces():
    terminal = Terminal()
    subprocess = terminal.subprocess
    with pytest.raises(ValueError):
        subprocess.args = "ls -l"


def test_incremental_output_patches(document):
    terminal = Terminal('long history' * 1000)
    model = terminal.get_root(document)
    document.add_root(model)
    model.data._ready = True
    events = []
    document.on_change(events.append)
    for _ in range(2):
        events.clear()
        terminal.write('abc')
        assert len(events) == 1
        assert events[0].attr == '_output'
        assert events[0].new[-2:] == (False, 'abc')
        assert model.data.history == terminal.output
    terminal.output = 'hi'
    assert model.data._output[-2:] == (True, 'hi')
    assert model.data.history == 'hi'


def test_writes_do_not_rescan_history(document):
    class History(str):
        def __add__(self, value):
            return History(super().__add__(value))

        def startswith(self, *args):
            raise AssertionError('scanned the transcript on append')

    terminal = Terminal(History('history'))
    model = terminal.get_root(document)
    document.add_root(model)
    model.data._ready = True
    for _ in range(3):
        terminal.write(' more')
        assert model.data._output[-2:] == (False, ' more')


def test_assignment_resets_queued_append(document):
    """Replacing history must reset xterm even if the old text is a prefix."""
    terminal = Terminal('old')
    model = terminal.get_root(document)
    document.add_root(model)
    model.data._ready = True
    with patch.object(terminal, '_update_model') as queued:
        terminal.output = 'old prefix'
    terminal.write(' more')
    assert model.data._output[-2:] == (True, 'old prefix more')
    terminal._update_model(*queued.call_args.args)
    assert model.data.history == 'old prefix more'
    assert model.data._output[-2:] == (False, '')


def test_subclass_constants(document):
    class CustomTerminal(Terminal):
        _constants = {'title': 'custom'}

    terminal = CustomTerminal(options={'rows': 10})
    data = terminal.get_root(document).data
    assert data.esm_constants == {'title': 'custom'}
    assert data.options == {'rows': 10}
    assert CustomTerminal._constants == {'title': 'custom'}


def test_private_parameters_hidden_from_controls():
    terminal = Terminal()
    private = {terminal.param[name].label for name in ('_clears', '_output', '_ready')}
    for controls in (terminal.controls()[0], pn.Param(terminal).layout):
        labels = {widget.name for widget in controls}
        assert 'Output' in labels
        assert not private.intersection(labels)


def test_copy_terminal():
    terminal = Terminal('original')
    controller = terminal.subprocess
    other = deepcopy(terminal)
    assert other.subprocess is not controller
    assert other.subprocess._terminal is other
    assert not other.subprocess.running
    other.write(' copy')
    assert other.output == 'original copy'
    assert terminal.output == 'original'


@not_windows
@pytest.mark.subprocess
def test_copy_does_not_forward_input_to_running_process():
    terminal = Terminal()
    sub = terminal.subprocess
    sub.run(sys.executable, '-uc', "print('received:', input())")
    try:
        other = deepcopy(terminal)
        assert not other.subprocess.running
        other._handle_msg({'key': 'copy\r'})
        terminal._handle_msg({'key': 'original\r'})
        sub._thread.join(5)
        assert 'received: original' in terminal.output
        assert not other.output
    finally:
        sub._stop()


def test_clear_during_write():
    started, cleared = threading.Event(), threading.Event()

    class History(str):
        def __add__(self, value):
            # Give clear() a chance to run between reading and replacing output.
            started.set()
            cleared.wait(0.2)
            return super().__add__(value)

    terminal = Terminal(History('old'))
    writer = threading.Thread(target=terminal.write, args=(' new',))
    writer.start()
    assert started.wait(5)
    terminal.clear()
    cleared.set()
    writer.join(5)
    assert terminal.output == ''


def test_delayed_write_after_clear(document):
    """A pump write can reach the document loop after a synchronous clear."""
    terminal = Terminal('history')
    model = terminal.get_root(document)
    document.add_root(model)
    model.data._ready = True
    with patch.object(terminal, '_update_model') as queued:
        terminal.write(' before clear')
    terminal.clear()
    terminal.write('after clear')
    terminal._update_model(*queued.call_args.args)
    assert model.data.history == terminal.output == 'after clear'
    assert 'history' not in model.data._output[-1]


def test_write_to_console(monkeypatch):
    stream = StringIO()
    monkeypatch.setattr(sys, '__stdout__', stream)
    terminal = Terminal('history', write_to_console=True)
    terminal.write(b'new')
    assert stream.getvalue() == 'new'


def test_clear_counter_resets_history(document):
    terminal = Terminal('message')
    model = terminal.get_root(document)
    terminal._clears += 1
    assert terminal.output == model.data.history == ''
    assert model.data._output[-2:] == (True, '')


def test_client_clear_only_notifies_other_sessions(document):
    terminal = Terminal('message')
    other = Document()
    first, second = terminal.get_root(document), terminal.get_root(other)
    document.add_root(first)
    other.add_root(second)
    first.data._ready = second.data._ready = True
    events = []
    document.on_change(events.append)
    with set_curdoc(document):
        first.data._clears += 1
    assert terminal.output == first.data.history == second.data.history == ''
    assert [event.attr for event in events] == ['_clears']
    assert second.data._output[-2:] == (True, '')
    terminal.write('next')
    assert first.data._output[-2:] == second.data._output[-2:] == (False, 'next')


def test_terminal_writes_are_not_combined_away_by_a_hold(document):
    terminal = Terminal()
    model = terminal.get_root(document)
    document.add_root(model)

    model.data._ready = True
    document.hold('combine')
    terminal.write('first ')
    terminal.write('second')
    assert model.data._output[-1] == 'first second'
    document.unhold()

    terminal.write('third')
    assert model.data._output[-1] == 'third'
    assert terminal.output == 'first secondthird'


def test_terminal_history_is_separate_from_incremental_output(document):
    terminal = Terminal('initial\n')
    terminal.write('before model\n')
    model = terminal.get_root(document)

    assert model.data.history == 'initial\nbefore model\n'

    document.add_root(model)
    model.data._ready = True
    for _ in range(2):
        terminal.write('next\n')
        assert model.data._output[-1] == 'next\n'
        assert model.data.history == terminal.output
    assert model.data.history == 'initial\nbefore model\nnext\nnext\n'

    terminal.clear()
    assert model.data.history == ''

    terminal.write('after clear\n')
    assert model.data.history == model.data._output[-1] == 'after clear\n'


def test_terminal_held_output_check_while_other_sessions_render():
    terminal = Terminal()
    stop, errors = threading.Event(), []

    def render():
        while not stop.is_set():
            root = terminal.get_root(Document())
            terminal._cleanup(root)

    def check():
        while not stop.is_set():
            try:
                terminal._has_held_output()
            except Exception as e:
                errors.append(e)
                stop.set()

    threads = [threading.Thread(target=render), threading.Thread(target=check)]
    for thread in threads:
        thread.start()
    stop.wait(2)
    stop.set()
    for thread in threads:
        thread.join(5)
    assert not errors


def test_stream_and_repeated_input(document):
    terminal = Terminal()
    terminal.write(b'first')
    terminal.writelines(['\n', 42])
    assert terminal.getvalue() == terminal.read() == 'first\n42'
    assert terminal.readlines() == ['first', '42']
    assert terminal.read(2) == 'fi'
    assert not terminal.closed and not terminal.seekable()
    assert terminal.readable() and terminal.writable() and terminal.fileno() == -1
    keys = []
    terminal.param.watch(lambda e: keys.append(e.new), 'value')
    for _ in range(2):
        terminal._handle_msg({'key': 'a'})
    terminal._handle_msg({'run': 'unused', 'shell': True})
    assert keys == ['a', 'a']
    assert terminal.value == ''
    assert terminal._subprocess is None


def test_hold_is_local_to_each_document():
    terminal = Terminal()
    held, live = Document(), Document()
    first, second = terminal.get_root(held), terminal.get_root(live)
    held.add_root(first)
    live.add_root(second)
    first.data._ready = second.data._ready = True
    held.hold('combine')
    terminal.write('one')
    terminal.write('two')
    assert first.data._output[-1] == 'onetwo'
    assert second.data._output[-1] == 'two'
    held.unhold()


def test_windows_error_without_importing_pty(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setitem(sys.modules, 'pty', None)
    terminal = Terminal('message')
    with pytest.raises(NotImplementedError, match='not supported on Windows'):
        terminal.subprocess.run('python', '--version')
    assert terminal.output == 'message'


def test_no_pty_support(monkeypatch):
    monkeypatch.delattr(os, 'openpty', raising=False)
    terminal = Terminal('message')
    with pytest.raises(NotImplementedError, match='Unix pseudo-terminal'):
        terminal.subprocess.run('python', '--version')
    assert terminal.output == 'message'


def test_kill_when_idle():
    terminal = Terminal()
    terminal.subprocess.kill()
    assert 'No running process' in terminal.output


@not_windows
@pytest.mark.subprocess
def test_repeated_kill_while_stopping():
    terminal = Terminal()
    sub = terminal.subprocess
    sub.run(sys.executable, '-uc', _IGNORE_TERMINATION)
    try:
        wait_until(lambda: 'ready' in terminal.output)
        with pytest.raises(ValueError, match='already running'):
            sub.run('true')
        pid = sub._child_pid
        sub.kill()
        sub.kill()
        assert not sub.running
        assert terminal.output.count(f'The process {pid} was killed') == 1
    finally:
        sub._stop()
        sub._thread.join(5)


@not_windows
@pytest.mark.subprocess
def test_concurrent_starts_cannot_replace_the_active_process(monkeypatch):
    sub = Terminal().subprocess
    starting, second = threading.Event(), threading.Event()
    popen = sp.Popen

    def spawn(*args, **kwargs):
        if starting.is_set():
            second.set()
        starting.set()
        second.wait(0.2)
        return popen(*args, **kwargs)

    monkeypatch.setattr(sp, 'Popen', spawn)
    thread = threading.Thread(target=sub.run, args=('sleep', '5'))
    thread.start()
    try:
        assert starting.wait(5)
        with pytest.raises(ValueError, match='already running'):
            sub.run('true')
    finally:
        thread.join(5)
        sub._stop()
        sub._thread.join(5)


@not_windows
@pytest.mark.subprocess
def test_restart_in_running_watcher():
    """Both pumps must start even if a watcher replaces the first command."""
    terminal = Terminal()
    sub = terminal.subprocess
    threads = []

    def restart(event):
        if event.new:
            threads.append(sub._thread)
            if len(threads) == 1:
                sub.kill()
                sub.run('echo', 'replacement')

    sub.param.watch(restart, 'running')
    sub.run('true')
    assert len(threads) == 2
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert not sub.running
    assert 'replacement' in terminal.output


@not_windows
@pytest.mark.subprocess
def test_restart_while_reaping(document):
    """The old pump and its session callback must not stop a replacement."""
    terminal = Terminal()
    sub = terminal.subprocess
    document._session_context = Mock()
    initial = document.session_destroyed_callbacks.copy()
    with set_curdoc(document):
        sub.run(sys.executable, '-uc', _IGNORE_TERMINATION)
    old_thread, old_pid = sub._thread, sub._child_pid
    try:
        wait_until(lambda: 'ready' in terminal.output)
        old_callback, = document.session_destroyed_callbacks - initial
        sub.kill()
        assert old_thread.is_alive()
        with set_curdoc(document):
            sub.run(sys.executable, '-uc', "print('received:', input())")
        pid, fd = sub._child_pid, sub._fd
        old_callback(document.session_context)
        old_thread.join(5)
        assert not old_thread.is_alive()
        with pytest.raises(ChildProcessError):
            os.waitpid(old_pid, os.WNOHANG)
        assert sub.running and sub._child_pid == pid and sub._fd == fd
        assert len(document.session_destroyed_callbacks - initial) == 1
        terminal._handle_msg({'key': 'new command\r'})
        sub._thread.join(5)
        assert not sub.running
        assert 'received: new command' in terminal.output
        assert document.session_destroyed_callbacks == initial
    finally:
        sub._stop()
        sub._thread.join(5)


@not_windows
def test_invalid_cwd(tmp_path):
    terminal = Terminal()
    terminal.subprocess.run('true', cwd=tmp_path / 'missing')
    assert 'missing' in terminal.output
    assert not terminal.subprocess.running


@not_windows
@pytest.mark.parametrize('command', [[], '', [''], b''])
def test_empty_command(command):
    terminal = Terminal()
    with pytest.raises(ValueError, match='No args provided'):
        terminal.subprocess.run(command)
    assert not terminal.subprocess.running
    assert not terminal.output


@not_windows
def test_pty_exec_value_error():
    """The helper must not print its own traceback to the terminal."""
    from panel._extensions.terminal import _pty

    master, slave = os.openpty()
    try:
        result = sp.run([sys.executable, '-IS', _pty.__file__, 'true', ''], stdin=slave,
                        capture_output=True, start_new_session=True, timeout=5)
    finally:
        os.close(slave)
        os.close(master)
    assert result.returncode and result.stderr
    assert b'Traceback' not in result.stderr


@not_windows
@pytest.mark.subprocess
def test_controlling_terminal():
    terminal = Terminal()
    sub = terminal.subprocess
    sub.run(sys.executable, '-uc', """
import os, signal, time
signal.signal(signal.SIGWINCH, lambda *_: print('resize', *os.get_terminal_size(0)))
print('ready')
try:
    time.sleep(30)
except KeyboardInterrupt:
    print('interrupted')
    with open('/dev/tty', 'w') as tty:
        tty.write('tty ok')
""")
    try:
        wait_until(lambda: 'ready' in terminal.output)
        with edit_readonly(terminal):
            terminal.param.update(ncols=90, nrows=30)
        wait_until(lambda: 'resize 90 30' in terminal.output)
        terminal._handle_msg({'key': '\x03'})
        wait_until(lambda: not sub.running)
        assert 'interrupted' in terminal.output
        assert 'tty ok' in terminal.output
    finally:
        sub._stop()


@not_windows
@pytest.mark.subprocess
def test_transient_pty_read():
    terminal = Terminal()
    sub = terminal.subprocess
    with patch('panel._extensions.terminal._subprocess.os', wraps=os) as pty_os:
        def read(fd, count):
            if pty_os.read.call_count == 1:
                raise BlockingIOError(errno.EAGAIN, 'not ready')
            return os.read(fd, count)

        pty_os.read.side_effect = read
        sub.run(sys.executable, '-c', "print('done')")
        sub._thread.join(5)
        assert not sub.running
        assert 'done' in terminal.output


@not_windows
@pytest.mark.subprocess
def test_pty_read_eio_ends_output():
    terminal = Terminal()
    sub = terminal.subprocess
    with patch('panel._extensions.terminal._subprocess.os', wraps=os) as pty_os:
        pty_os.read.side_effect = OSError(errno.EIO, 'slave closed')
        sub.run(sys.executable, '-c', "print('unread')")
        sub._thread.join(5)
        assert pty_os.read.called
        assert not sub.running
        assert not terminal.output


@not_windows
def test_partial_pty_input_retries_in_order():
    sub = Terminal().subprocess
    run = _Run(sub, Mock(), 0)
    run.pending.extend([b'abc', b'd'])
    with patch('panel._extensions.terminal._subprocess.os.write', side_effect=[1, BlockingIOError(), 2, 1]) as write:
        for _ in range(3):
            sub._flush_input(run)
    assert write.call_args_list == [call(0, b'abc'), call(0, b'bc'), call(0, b'bc'), call(0, b'd')]
    assert not run.pending


@not_windows
@pytest.mark.parametrize('error', [errno.EPIPE, errno.ENXIO])
def test_write_to_closed_slave(error):
    sub = Terminal().subprocess
    run = _Run(sub, Mock(), 0)
    run.pending.append(b'x')
    with patch('panel._extensions.terminal._subprocess.os.write', side_effect=OSError(error, 'slave closed')):
        sub._flush_input(run)


@not_windows
@pytest.mark.subprocess
@pytest.mark.parametrize('stop_immediately', [False, True])
def test_fast_process_running_events(monkeypatch, stop_immediately):
    """The output thread can finish before Thread.start returns."""
    sub = Terminal().subprocess
    events = []

    def on_running(event):
        events.append(event.new)
        if event.new and stop_immediately:
            sub.kill()

    sub.param.watch(on_running, 'running')
    start = threading.Thread.start

    def start_and_wait(thread):
        start(thread)
        if thread is sub._thread:
            thread.join(5)

    monkeypatch.setattr(threading.Thread, 'start', start_and_wait)
    sub.run('true')
    assert not sub.running
    assert events == [True, False]


@not_windows
@pytest.mark.subprocess
def test_fast_process_batches_and_reaps():
    terminal = Terminal()
    sub = terminal.subprocess
    chunks = []
    terminal.param.watch(lambda event: chunks.append(event.new), 'output', onlychanged=False)
    sub.run(sys.executable, '-c', "import os; [os.write(1, '🐍'.encode()) for _ in range(10000)]")
    thread, pid = sub._thread, sub._child_pid
    thread.join(10)
    assert not thread.is_alive() and not sub.running
    assert terminal.output == '🐍' * 10000
    assert 0 < len(chunks) < 100
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


@not_windows
@pytest.mark.subprocess
def test_last_view_stops_process_and_input(document):
    terminal = Terminal()
    first = terminal.get_root(document)
    second = terminal.get_root(Document())
    sub = terminal.subprocess
    sub.run(sys.executable, '-uc', "import time; print('input:', input()); time.sleep(120)")
    run = sub._run
    try:
        terminal._cleanup(first)
        assert sub.running
        terminal._handle_msg({'key': 'héllo\r'})
        wait_until(lambda: 'input: héllo' in terminal.output)
    finally:
        terminal._cleanup(second)
    sub._thread.join(5)
    assert not sub.running and not sub._thread.is_alive()
    assert not sub._fd and not sub._child_pid
    terminal._handle_msg({'key': 'x'})
    assert sub not in terminal._processes
    assert not run.pending


@not_windows
@pytest.mark.subprocess
def test_session_destroyed_before_display(document):
    document._session_context = Mock()
    with set_curdoc(document):
        sub = Terminal().subprocess
        sub.run(sys.executable, '-c', 'import time; time.sleep(120)')
    for callback in list(document.session_destroyed_callbacks):
        callback(document.session_context)
    sub._thread.join(5)
    assert not sub.running
    assert not sub._thread.is_alive()


@not_windows
@pytest.mark.subprocess
def test_finished_process_detaches_session_callback(document):
    document._session_context = Mock()
    initial = document.session_destroyed_callbacks.copy()
    with set_curdoc(document):
        sub = Terminal().subprocess
        sub.run('true')
    sub._thread.join(5)
    assert not sub.running
    assert document.session_destroyed_callbacks == initial


@not_windows
@pytest.mark.subprocess
def test_starting_session_expires_before_last_view(document):
    terminal = Terminal()
    first = terminal.get_root(document)
    second = terminal.get_root(Document())
    document._session_context = Mock()
    sub = terminal.subprocess
    with set_curdoc(document):
        sub.run(sys.executable, '-uc', "print('input:', input())")
    try:
        terminal._cleanup(first)
        for callback in document.session_destroyed_callbacks.copy():
            callback(document.session_context)
        terminal._handle_msg({'key': 'still here\r'})
        sub._thread.join(5)
        assert 'input: still here' in terminal.output
    finally:
        terminal._cleanup(second)


@not_windows
@pytest.mark.subprocess
def test_cleanup_does_not_wait_for_output_watcher(document):
    terminal = Terminal()
    root = terminal.get_root(document)
    sub = terminal.subprocess
    entered, released = threading.Event(), threading.Event()

    def wait_for_cleanup(event):
        entered.set()
        released.wait(3)

    terminal.param.watch(wait_for_cleanup, 'output')
    sub.run(sys.executable, '-uc', "import time; print('started'); time.sleep(30)")
    try:
        assert entered.wait(5)
        terminal._cleanup(root)
        assert sub._thread.is_alive()
    finally:
        released.set()
        sub._stop()
        sub._thread.join(5)
    assert not sub.running
