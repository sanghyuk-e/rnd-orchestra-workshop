"""What macOS and Windows do differently to a process, written once.

Copied and trimmed from rnd-orchestra `src/research_orchestrator/procs.py` @ 2a489fc
(process groups, killing a tree, pid liveness, the browser, UTF-8), and
`INHERITED_ENV` @ 53b76e5. `run_tree` is new: the research edition's runner
used `subprocess.run(timeout=...)`, which kills the direct child alone. The two
repositories do not import each other; this copy is changed here on its own.

The branch lives in one file because the Windows failures are the silent kind:
``start_new_session=True`` is accepted and ignored there, ``signal.SIGKILL``
does not exist, and ``os.kill(pid, 0)`` -- the usual POSIX liveness probe --
sends Ctrl-C to (or terminates) the process it was asking about.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

#: How long a signalled process is given before the next, harder signal.
KILL_GRACE_S = 5

#: `subprocess.CREATE_NEW_PROCESS_GROUP` and `CREATE_NO_WINDOW`, spelled out
#: because the constants are only defined on Windows and this file is read on
#: both.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

#: What `subprocess.run(text=True)` needs said out loud. Without it the parent
#: decodes a child in the *locale's* encoding -- cp949 on a Korean Windows --
#: so a child printing UTF-8 comes back mangled or raises.
TEXT_IO: dict = {"encoding": "utf-8", "errors": "replace"}

#: What every python child of ours is started with.
UTF8_ENV: dict = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


def runnable_suffixes(pathext: str | None = None) -> tuple[str, ...]:
    """What Windows itself will execute, from ``PATHEXT``, in its own order.

    `;` and not `os.pathsep`: PATHEXT is a Windows variable and uses `;`
    whatever platform this happens to be read on (a test, for one).
    """
    raw = pathext if pathext is not None else os.environ.get("PATHEXT")
    raw = raw or ".COM;.EXE;.BAT;.CMD"
    out: list[str] = []
    for ext in raw.split(";"):
        ext = ext.strip().lower()
        if ext and ext not in out:
            out.append(ext)
    return tuple(out)


def child_kwargs(platform: str = sys.platform) -> dict:
    """`subprocess` keyword arguments for a child we may have to kill whole.

    Its own process group, so its grandchildren go with it -- and on Windows
    no console window. The app is started by ``pythonw.exe``, which has no
    console of its own, so without ``CREATE_NO_WINDOW`` every console program
    it starts flashes a black window over the student's browser.
    """
    if platform == "win32":
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen, grace: float = KILL_GRACE_S) -> None:
    """End ``proc`` and everything it started.

    POSIX: signal the process group, then the process, escalating SIGTERM ->
    SIGKILL. Windows: ``taskkill /T /F``, which is the only thing that reaches
    a grandchild -- `Popen.terminate` is `TerminateProcess`, which does not.
    """
    if proc.poll() is not None:
        return
    if IS_WINDOWS:  # pragma: no cover - runs on Windows
        _taskkill(proc.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace)
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
        return

    for sig in (signal.SIGTERM, signal.SIGKILL):
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), sig)
        except (OSError, AttributeError):  # no group, or already gone
            try:
                proc.send_signal(sig)
            except OSError:
                return
        try:
            proc.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            continue


#: What an analysis script inherits from this process -- nothing else reaches
#: it (`runner.child_env`). Copied from rnd-orchestra `procs.INHERITED_ENV` @
#: 53b76e5. Without ``SYSTEMROOT`` python does not start at all on Windows
#: (sockets and ssl fail to initialise), which is why that list is longer.
INHERITED_ENV: tuple[str, ...] = (
    ("PATH", "PATHEXT", "SYSTEMROOT", "SystemRoot", "SystemDrive", "COMSPEC", "USERPROFILE",
     "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG")
    if IS_WINDOWS
    else ("PATH", "HOME", "LANG")
)


@dataclass
class Finished:
    """One child, run to its end or to its time limit."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float


#: The exit code a child gets when its time ran out (what `timeout(1)` uses).
TIMED_OUT = 124


#: Every process `run_tree` is waiting on right now. The clock that ends one
#: is the waiting thread's, so when the app itself is turned off that clock
#: goes with it -- `end_children` is what ends them then.
_LIVE: set[subprocess.Popen] = set()
_LIVE_LOCK = threading.Lock()


def end_children(grace: float = 2) -> int:
    """End every process tree `run_tree` started and is still waiting on. Returns how many."""
    with _LIVE_LOCK:
        live = list(_LIVE)
    for proc in live:
        if proc.poll() is None:
            kill_tree(proc, grace=grace)
    return len(live)


def run_tree(argv: Sequence[str], *, cwd: str | os.PathLike, env: dict[str, str],
             timeout: float) -> Finished:
    """Run ``argv`` and wait at most ``timeout`` seconds for it.

    The child gets its own process group (`child_kwargs`), and at the limit the
    *group* is ended with `kill_tree` -- `subprocess.run(timeout=...)` kills the
    direct child alone, and a grandchild it left behind would keep running on a
    student's laptop with nothing watching it.
    """
    started = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - argv is built by the caller, never a shell string
        list(argv), cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, **TEXT_IO, **child_kwargs(),
    )
    with _LIVE_LOCK:
        _LIVE.add(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        kill_tree(proc, grace=2)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - a pipe held open by a survivor
            out, err = "", ""
        timed_out = True
    finally:
        with _LIVE_LOCK:
            _LIVE.discard(proc)
    code = TIMED_OUT if timed_out else proc.returncode
    return Finished(code, out or "", err or "", timed_out, round(time.monotonic() - started, 2))


def _taskkill(pid: int) -> None:  # pragma: no cover - runs on Windows
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            check=False,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )


def pid_alive(pid: object) -> bool:
    """Whether ``pid`` is a running process.

    Never `os.kill(pid, 0)` on Windows: signal 0 there is ``CTRL_C_EVENT``.
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if IS_WINDOWS:  # pragma: no cover - runs on Windows
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def port_busy(port: int, host: str = "127.0.0.1") -> bool:
    """Whether something is already listening on ``port``.

    macOS refuses a connection to a closed port at once. Windows does not: it
    tries again for about two seconds, so the question costs the whole timeout
    for every port nobody is on -- and every start of the app asks twenty.
    Measured on a Windows runner: 8 seconds to learn that nothing was running.
    There the question is asked the other way round, by trying to *take* the
    port exclusively, which is answered at once.
    """
    if IS_WINDOWS:  # pragma: no cover - runs on Windows
        with socket.socket() as sock:
            # Exclusive, so another program's SO_REUSEADDR cannot let this bind
            # succeed on a port that is in use.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((host, port))
            except OSError:
                return True
            return False
    with socket.socket() as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def open_folder(path: str | os.PathLike) -> bool:
    """Show ``path`` in Finder or Explorer. False when nothing could."""
    target = str(path)
    if not os.path.isdir(target):
        return False
    if IS_WINDOWS:  # pragma: no cover - Windows
        with contextlib.suppress(OSError):
            os.startfile(target)  # noqa: S606 - a folder, opened by Explorer
            return True
        return False
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        done = subprocess.run(["/usr/bin/open", target], check=False, capture_output=True, timeout=10)
        return done.returncode == 0
    return False


def open_browser(url: str) -> bool:
    """Open ``url`` in the student's browser. False when nothing could."""
    import webbrowser

    if IS_MACOS:
        # By full path: an app started from an icon has no shell PATH to find
        # `open` on, and python's own macOS opener goes through `osascript`.
        opener: Sequence[str] = ["/usr/bin/open", url]
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            done = subprocess.run(list(opener), check=False, capture_output=True, timeout=10)
            if done.returncode == 0:
                return True
    with contextlib.suppress(Exception):
        if webbrowser.open(url):
            return True
    return False


def utf8_stdio() -> None:
    """Make *this* process's stdout and stderr UTF-8, where it has any.

    On a Korean Windows the console is cp949 and on an English one cp437, so
    the first Korean word (or the first ``✓``) a script prints is a
    ``UnicodeEncodeError``. ``errors="replace"`` because a program that dies
    while reporting is worse than one that reports a ``?``. Under
    ``pythonw.exe`` the streams are ``None`` and there is nothing to do.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):  # pragma: no cover - a closed stream
            pass
