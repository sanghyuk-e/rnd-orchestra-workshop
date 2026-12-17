"""``python -m workshop``: start the page's server and open the browser.

Started by the icon the installer made -- a macOS ``.app`` whose executable is
a three-line ``/bin/sh`` script, or a Windows shortcut to ``pythonw.exe``. No
terminal is involved in either, so nothing here may rely on one: there may be
no stdout at all, and PATH is the operating system's bare default.

If the app is already running, this opens the browser on the running one and
ends. Two servers for one student is two sets of state behind one icon.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import logging.handlers
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import APP_ID, paths, procs, version, web

log = logging.getLogger("workshop")

STATE_FILE = "server.json"
START_LOCK = "start.lock"
#: A start lock older than this was left by a start that died.
STALE_LOCK_S = 30.0


def state_path(app_home: Path) -> Path:
    return paths.state_dir(app_home) / STATE_FILE


def read_state(app_home: Path) -> dict:
    try:
        data = json.loads(state_path(app_home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(app_home: Path, port: int, token: str) -> None:
    path = state_path(app_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # The token lets `--stop` (an update, the uninstall note) end the server.
    # It is this user's file in this user's folder; 0600 where that means
    # something.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"pid": os.getpid(), "port": port, "token": token, "version": version()}, handle)
    os.replace(tmp, path)


def _ping(port: int, timeout: float = 1.0) -> dict:
    """What is listening on ``port`` says it is, or {}. Never raises."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(request, timeout=timeout) as reply:
            data = json.loads(reply.read(4096).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return {}
    return data if isinstance(data, dict) else {}


def _same_home(reported: object, app_home: Path) -> bool:
    if not isinstance(reported, str) or not reported:
        return False
    with contextlib.suppress(OSError):
        return Path(reported).resolve() == Path(app_home).resolve()
    return False


def find_running(app_home: Path, ping: Callable[[int], dict] = _ping) -> int | None:
    """The port of *this install's* running server, or None.

    Decided by asking the port, not by the recorded pid: a pid number is
    reused after a restart, and a state file survives a crash. Another
    install's server (a second copy, a test) says a different home and is not
    ours.
    """
    recorded = read_state(app_home).get("port")
    candidates = [recorded] if isinstance(recorded, int) else []
    # A start that died before writing the file, or a file somebody deleted:
    # look where a server would have gone.
    candidates += [p for p in range(web.BASE_PORT, web.BASE_PORT + web.PORT_TRIES) if p != recorded]
    for port in candidates:
        if not procs.port_busy(port):
            continue
        said = ping(port)
        if said.get("app") == APP_ID and _same_home(said.get("home"), app_home):
            return port
    return None


def stop_running(app_home: Path) -> bool:
    """Ask this install's running server to end. True when none is left."""
    port = find_running(app_home)
    if port is None:
        return True
    token = read_state(app_home).get("token")
    if isinstance(token, str):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/shutdown",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json", "X-Workshop-Token": token},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with contextlib.suppress(OSError, urllib.error.URLError):
            opener.open(request, timeout=3).close()
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if not procs.port_busy(port):
            return True
        time.sleep(0.2)
    return False


@contextlib.contextmanager
def start_lock(app_home: Path):
    """Held while one start decides whether a server exists and binds one.

    A double click is two starts a few milliseconds apart: without this both
    look, both find nothing, and both bind. Yields False when another start
    holds it -- the caller then waits for that one's server instead.
    """
    path = paths.state_dir(app_home) / START_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if time.time() - path.stat().st_mtime > STALE_LOCK_S:
            path.unlink()
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    os.close(fd)
    try:
        yield True
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def setup_logging(app_home: Path) -> None:
    folder = paths.logs_dir(app_home)
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        folder / "workshop.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # `pythonw.exe` has no stdout or stderr at all; an uncaught traceback would
    # otherwise go nowhere.
    if sys.stderr is None or sys.stdout is None:
        stream = open(folder / "workshop.err.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


def run(
    app_home: Path,
    *,
    open_browser: Callable[[str], bool] = procs.open_browser,
    browser: bool = True,
    port: int = web.BASE_PORT,
    serve: Callable[[web._Server], None] = web.serve,
) -> str:
    """Start, or hand over to the one already running. Returns which happened."""
    for folder in (paths.state_dir(app_home), paths.logs_dir(app_home), paths.studies_dir(app_home)):
        folder.mkdir(parents=True, exist_ok=True)

    with start_lock(app_home) as mine:
        if not mine:
            # Another start is a few milliseconds ahead: wait for its server.
            deadline = time.monotonic() + 10
            running = None
            while time.monotonic() < deadline and running is None:
                running = find_running(app_home)
                if running is None:
                    time.sleep(0.2)
        else:
            running = find_running(app_home)
        if running is not None:
            log.info("already running on port %s: opening the browser only", running)
            if browser:
                open_browser(web.url_for(running))
            return "opened"
        app = web.App(app_home)
        server = web.bind(app, start=port)
        write_state(app_home, app.port, app.token)

    log.info("serving %s (version %s, home %s)", web.url_for(app.port), version(), app_home)
    if browser:
        open_browser(web.url_for(app.port))
    try:
        serve(server)
    finally:
        if read_state(app_home).get("pid") == os.getpid():
            with contextlib.suppress(OSError):
                state_path(app_home).unlink()
        log.info("stopped")
    return "served"


def main(argv: list[str] | None = None) -> int:
    procs.utf8_stdio()
    parser = argparse.ArgumentParser(prog="python -m workshop", description="RnD Orchestra workshop edition")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--stop", action="store_true", help="end the running app and exit")
    parser.add_argument("--where", action="store_true", help="print the running app's address, if any")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--fake", nargs="?", const="ok", metavar="SCENARIO",
                        help="studies use the pretend AI (rehearsing the page); a scenario of agents.fake optional")
    args = parser.parse_args(argv)
    if args.fake:
        # Read by `web.fake_scenario` when the server's App is made.
        os.environ["WORKSHOP_FAKE_AI"] = args.fake

    if args.version:
        print(version())
        return 0
    app_home = paths.home()
    if args.where:
        port = find_running(app_home)
        if port is None:
            return 1
        print(web.url_for(port))
        return 0
    if args.stop:
        return 0 if stop_running(app_home) else 1

    setup_logging(app_home)
    browser = not (args.no_browser or os.environ.get("WORKSHOP_NO_BROWSER"))
    try:
        run(app_home, browser=browser)
    except Exception:
        log.exception("the app could not start")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
