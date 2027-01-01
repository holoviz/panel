"""Acquire the controlling terminal in a fresh interpreter, then exec the command."""

import fcntl
import os
import signal
import sys
import termios

if __name__ == '__main__':
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
        os.execvp(sys.argv[1], sys.argv[2:])
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
