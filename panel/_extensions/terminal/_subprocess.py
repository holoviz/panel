from __future__ import annotations

import codecs
import errno
import os
import signal
import subprocess
import sys
import threading
import weakref

from collections import deque
from contextlib import suppress
from pathlib import Path
from selectors import EVENT_READ, DefaultSelector

import param

from panel.io.state import state
from panel.util.warnings import deprecated


class _Run:
    """Resources owned by one pump, even after the next command starts."""

    def __init__(self, controller, process, fd):
        self.controller = controller
        self.process = process
        self.fd = fd
        self.pending: deque[bytes] = deque()
        self.stopping = threading.Event()
        self.size = (controller._terminal.nrows, controller._terminal.ncols)
        self.session = None

    def session_destroyed(self, session_context):
        if not self.controller._terminal._models:
            self.controller._stop(self)

    def reap(self):
        os.close(self.fd)
        with suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout=0.5)
        # A descendant may outlive the group leader or ignore SIGTERM.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()


class TerminalSubprocess(param.Parameterized):
    """Connect one server-selected command to a Terminal on Unix.

    Input goes directly to the program. Only expose interactive programs to
    users you trust with the privileges of the server account.
    """

    args = param.ClassSelector(class_=(str, list), doc="""
        Executable name or list of program arguments used by run() by default.
        A string cannot contain spaces.""")

    kill = param.Action(constant=True, doc="""
        Stop the current process group and close the pseudo-terminal.""")

    kwargs = param.Dict(doc="""
        Defaults for cwd, env, executable and shell, as in subprocess.Popen.
        Other keywords emit a deprecation warning and are ignored.""")

    running = param.Boolean(default=False, constant=True, doc="""
        Whether a command is active. kill() resets this immediately, while
        a command that exits on its own stays active until its output drains.""")

    _period = param.Integer(default=50, bounds=(1, None))

    _exec_kwargs = frozenset({"cwd", "env", "executable", "shell"})

    def __init__(self, terminal, **kwargs):
        super().__init__(kill=self._kill, **kwargs)
        self._terminal = terminal
        self._run: _Run | None = None
        self._thread = None
        self._run_lock = threading.RLock()
        self._validate_args()

    @property
    def _child_pid(self):
        run = self._run
        return run.process.pid if run else 0

    @property
    def _fd(self):
        run = self._run
        return run.fd if run else 0

    def __repr__(self, depth=None):
        return f"TerminalSubprocess(args={self.args}, running={self.running})"

    @param.depends("args", watch=True)
    def _validate_args(self):
        if isinstance(self.args, str) and " " in self.args:
            raise ValueError(f"The args '{self.args}' provided contains spaces. Use the list {self.args.split()} instead.")

    def run(self, *args, **kwargs):
        """Start a command with the terminal as stdin, stdout and stderr.

        Pass arguments separately, for example run('ls', '-l'). No shell is
        involved unless explicitly requested by the Python caller.
        """
        if sys.platform == "win32":
            raise NotImplementedError("Terminal.subprocess is not supported on Windows. It requires a Unix pseudo-terminal.")
        if not hasattr(os, 'openpty'):
            raise NotImplementedError('Terminal.subprocess requires a Unix pseudo-terminal.')
        thread = None
        try:
            with self._run_lock:
                if self.running:
                    raise ValueError("Error. A child process is already running. Cannot start another.")
                run = self._spawn(args, kwargs)
                if run is None:
                    return
                self._run = run
                self._thread = thread = threading.Thread(target=self._pump, args=(run,), name=f"terminal-{run.process.pid}", daemon=True)
                # A bound Param watcher would copy the live process with the terminal.
                self._terminal._processes.add(self)
                doc = state.curdoc
                if doc and doc.session_context:
                    run.session = weakref.ref(doc)
                    doc.on_session_destroyed(run.session_destroyed)
                with param.edit_constant(self):
                    self.running = True
        finally:
            # A running watcher can raise, kill or restart the command.
            if thread is not None:
                thread.start()

    def _spawn(self, args, kwargs):
        cmd = args[0] if len(args) == 1 and isinstance(args[0], list) else args or self.args
        kwargs = {**(self.kwargs or {}), **kwargs}
        shell = kwargs.pop('shell', False)
        if not cmd or (not shell and not cmd[0]):
            raise ValueError("Error. No args provided")
        for key in sorted(kwargs.keys() - self._exec_kwargs):
            deprecated('2.0', f'TerminalSubprocess kwarg {key}', extra=(
                f"The command is now executed directly, so {key!r} is ignored. Only {sorted(self._exec_kwargs)} are supported."
            ))
            del kwargs[key]

        argv = [cmd] if isinstance(cmd, str) else list(cmd)
        executable = kwargs.pop('executable', None)
        if shell:
            argv = [executable or '/bin/sh', '-c', *argv]
        # preexec_fn can deadlock after forking a multithreaded Panel server.
        helper = Path(__file__).with_name('_pty.py')
        command = [sys.executable, '-IS', helper, executable or argv[0], *argv]
        master, slave = os.openpty()
        try:
            os.set_blocking(master, False)
            self._set_winsize(master)
            process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True, **kwargs)
        except OSError as exc:  # cleanup: ignore[silent-except] Panel reports exec failures in the terminal.
            os.close(master)
            self._terminal.write(f"{exc}\n")
            return
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)

        return _Run(self, process, master)

    def _set_winsize(self, fd):
        import termios  # cleanup: ignore[deferred-stdlib-import] Unix PTYs only.

        rows, cols = self._terminal.nrows, self._terminal.ncols
        if 0 < rows <= 65535 and 0 < cols <= 65535:
            termios.tcsetwinsize(fd, (rows, cols))

    def _send_input(self, key):
        # Only the pump accesses the descriptor, including on partial writes.
        if (run := self._run) is not None:
            run.pending.append(key.encode())

    def _flush_input(self, run):
        size = self._terminal.nrows, self._terminal.ncols
        if run.size != size:
            import termios  # cleanup: ignore[deferred-stdlib-import] Unix PTYs only.

            run.size = size
            with suppress(termios.error):  # The slave may already have closed.
                self._set_winsize(run.fd)
        while run.pending and not run.stopping.is_set():
            data = run.pending[0]
            try:
                written = os.write(run.fd, data)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno not in (errno.EIO, errno.EPIPE, errno.ENXIO):
                    raise
                break
            if written < len(data):
                run.pending[0] = data[written:]
                break
            run.pending.popleft()

    def _pump(self, run):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        try:
            with DefaultSelector() as selector:
                selector.register(run.fd, EVENT_READ)
                while not run.stopping.wait(self._period / 1000):
                    exited = run.process.poll() is not None
                    if not exited:
                        self._flush_input(run)
                    chunks = bytearray()
                    while len(chunks) < 256 * 1024 and selector.select(0):
                        try:
                            data = os.read(run.fd, 65536)
                        except BlockingIOError:
                            exited = False  # Retry even if the child has just exited.
                            break
                        except OSError as exc:
                            if exc.errno != errno.EIO:  # Linux signals PTY EOF with EIO.
                                raise
                            data = b""
                        if not data:
                            break
                        chunks.extend(data)
                    done = exited and not chunks
                    text = decoder.decode(chunks, final=done)
                    if text and not run.stopping.is_set():
                        self._terminal.write(text)
                    if done:
                        break
        finally:
            try:
                self._stop(run)
            finally:
                run.reap()

    def _stop(self, run=None):
        with self._run_lock:
            if self._run is None or (run is not None and run is not self._run):
                return None
            run, self._run = self._run, None
            run.stopping.set()
            pid = run.process.pid
            # macOS can return EPERM when the group leader is already a zombie.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGTERM)
            if run.session is not None and (doc := run.session()) is not None:
                doc.session_destroyed_callbacks.discard(run.session_destroyed)
            self._terminal._processes.discard(self)
            with param.edit_constant(self):
                self.running = False
            return pid

    def _kill(self, *events):
        if pid := self._stop():
            self._terminal.write(f"\nThe process {pid} was killed\n")
        elif not self.running:
            self._terminal.write("\nNo running process to kill\n")
