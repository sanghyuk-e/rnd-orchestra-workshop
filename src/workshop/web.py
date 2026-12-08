"""The page's server: the standard library's, on 127.0.0.1 only.

Three locks, because a server on a student's laptop is reachable by every web
page that student has open:

* it **binds 127.0.0.1**, never a public address;
* every request's ``Host`` must be this server's own address -- which is what
  stops another site's name being pointed at 127.0.0.1 (DNS rebinding);
* every request that *does* something (a ``POST``) must carry a token the page
  read from this server, in a header another site's script cannot set.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import secrets
import sys
import threading
import time
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import APP_ID, APP_TITLE, cli_find, idle, login, paths, procs, version

log = logging.getLogger("workshop")

#: Not 2024 or 3000 (the research edition's two servers), not 1455 (where
#: ``codex login`` listens for the browser coming back).
BASE_PORT = 4729
PORT_TRIES = 20

#: How long what the two programs said about themselves is believed.
STATUS_TTL_S = 60.0

MAX_BODY = 16 * 1024

_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.ico": ("icon.png", "image/png"),
    "/static/icon.png": ("icon.png", "image/png"),
}

_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class App:
    """Everything the server knows, apart from the sockets."""

    def __init__(
        self,
        app_home: Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        run: cli_find.Runner = cli_find.run_quiet,
        spawn: login.Spawn = login.spawn,
        env: Mapping[str, str] | None = None,
        user_home: Path | None = None,
    ):
        self.home = Path(app_home)
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self._clock = clock
        self._run = run
        self._env = env
        self._user_home = user_home
        self._tools: dict[str, dict] = {}
        self._tools_at: dict[str, float] = {}
        self._lock = threading.Lock()
        # A login that just ended is the one moment the cached answer is known
        # to be stale, so the program is asked again rather than believed.
        self.logins = login.LoginManager(spawn=spawn, clock=clock, env=env, on_end=self.forget)
        self.idle = idle.IdleWatch(clock, busy=self.busy)
        self._stop: Callable[[], None] | None = None
        self.stopping = False

    # -- settings: the one thing a student may type in -------------------------

    @property
    def _settings_path(self) -> Path:
        return paths.state_dir(self.home) / "settings.json"

    def settings(self) -> dict:
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_settings(self, data: dict) -> None:
        path = self._settings_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def manual_path(self, tool: str) -> str:
        value = (self.settings().get("tool_paths") or {}).get(tool)
        return value if isinstance(value, str) else ""

    def set_manual_path(self, tool: str, typed: str) -> str | None:
        """Remember a path typed by hand. Returns why not, or None when it was taken."""
        if tool not in cli_find.TOOLS:
            return "알 수 없는 프로그램입니다."
        typed = typed.strip()
        data = self.settings()
        table = dict(data.get("tool_paths") or {})
        if typed:
            problem = cli_find.manual_path_problem(tool, typed)
            if problem:
                return problem
            table[tool] = str(Path(typed).expanduser())
        else:
            table.pop(tool, None)
        data["tool_paths"] = table
        self._save_settings(data)
        self.forget(tool)
        return None

    # -- what the two programs say ----------------------------------------------

    def forget(self, tool: str | None = None) -> None:
        with self._lock:
            for name in [tool] if tool else list(cli_find.TOOLS):
                self._tools_at.pop(name, None)

    def tool(self, name: str) -> dict:
        with self._lock:
            at = self._tools_at.get(name)
            if at is not None and self._clock() - at < STATUS_TTL_S:
                return dict(self._tools[name])
        info = cli_find.describe(
            name,
            app_home=self.home,
            manual=self.manual_path(name) or None,
            run=self._run,
            env=self._env,
            home=self._user_home,
        )
        info["manual"] = self.manual_path(name)
        with self._lock:
            self._tools[name] = info
            self._tools_at[name] = self._clock()
        return dict(info)

    def busy(self) -> bool:
        return self.logins.busy()

    def install_record(self) -> dict:
        try:
            data = json.loads((self.home / paths.HOME_MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def status(self) -> dict:
        tools = {}
        for name in cli_find.TOOLS:
            info = self.tool(name)
            info["job"] = self.logins.snapshot(name)
            tools[name] = info
        record = self.install_record()
        return {
            "app": APP_ID,
            "title": APP_TITLE,
            "version": version(),
            "platform": sys.platform,
            "token": self.token,
            "tools": tools,
            "ready": any(info["login"]["usable"] for info in tools.values()),
            "busy": self.busy(),
            "home": str(self.home),
            "studies": str(paths.studies_dir(self.home)),
            "logs": str(paths.logs_dir(self.home)),
            "icons": [str(item) for item in record.get("icons", []) if isinstance(item, str)],
            "idle_minutes": int(idle.IDLE_TIMEOUT_S // 60),
        }

    # -- actions ----------------------------------------------------------------

    def start_login(self, tool: str) -> tuple[bool, str]:
        if tool not in cli_find.TOOLS:
            return False, "알 수 없는 프로그램입니다."
        info = self.tool(tool)
        if not info["found"]:
            return False, "프로그램을 찾지 못했습니다."
        try:
            self.logins.start(tool, info["path"])
        except OSError as exc:
            log.warning("login %s could not start: %s", tool, exc)
            return False, "로그인 프로그램을 시작하지 못했습니다."
        return True, ""

    def watch_tick(self) -> bool:
        """One look by the watch thread. True when the server should end."""
        for tool in self.logins.expire():
            log.info("login %s ended: nobody finished it", tool)
            self.forget(tool)
        return self.idle.should_stop()

    def shutdown(self, why: str) -> None:
        if self.stopping:
            return
        self.stopping = True
        log.info("stopping: %s", why)
        # Running logins are ended in `serve`'s `finally`, the one place every
        # way out of the server passes through.
        if self._stop is not None:
            threading.Thread(target=self._stop, name="stop", daemon=True).start()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second program bind a port somebody is
    # already listening on, and both then "have" it. Off there, so a port in
    # use is an error and the next one is tried.
    allow_reuse_address = not procs.IS_WINDOWS
    app: App

    def server_bind(self) -> None:
        # Not `HTTPServer.server_bind`: that one looks its own name up with
        # `socket.getfqdn`, a reverse DNS query that was measured taking 35
        # seconds on a Mac -- 35 seconds between a click on the icon and a page.
        # The name is never used; the address is always 127.0.0.1.
        import socketserver

        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


class Handler(BaseHTTPRequestHandler):
    server: _Server
    server_version = "workshop"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # quiet: the page polls
        return

    # -- plumbing ---------------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header("Content-Security-Policy", _CSP)
        if self.server.app.stopping or self.path.startswith("/api/shutdown") or getattr(self, "_drop", False):
            # A browser keeps its connection open and this thread would go on
            # answering on it after the server has stopped listening. (The
            # base class ends the connection when it sees this header go out.)
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _refuse(self, status: int, why: str) -> None:
        self._json({"ok": False, "error": why}, status)

    def _own_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _own_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin.lower() in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._drop = True
            return None
        if length < 0 or length > MAX_BODY:
            # Not read, so whatever follows on this connection is not a
            # request: end it with the answer.
            self._drop = True
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # -- GET --------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - the base class's name
        app = self.server.app
        if not self._own_host():
            return self._refuse(HTTPStatus.FORBIDDEN, "이 주소로는 열 수 없습니다.")
        path = self.path.split("?", 1)[0]
        if path == "/api/ping":
            # Asked by a second start of the app, to learn that one is running.
            return self._json({"app": APP_ID, "version": version(), "home": str(app.home)})
        app.idle.touch()
        if path == "/api/session":
            # The token alone, at once: `/api/status` waits for both programs
            # to answer, and a 끄기 pressed in that first second needs it.
            return self._json({"token": app.token, "version": version()})
        if path == "/api/status":
            return self._json(app.status())
        entry = _STATIC.get(path)
        if entry is None:
            return self._refuse(HTTPStatus.NOT_FOUND, "없는 주소입니다.")
        name, content_type = entry
        try:
            body = (paths.static_dir() / name).read_bytes()
        except OSError:
            return self._refuse(HTTPStatus.NOT_FOUND, "없는 파일입니다.")
        self._send(200, body, content_type or mimetypes.guess_type(name)[0] or "application/octet-stream")

    do_HEAD = do_GET  # noqa: N815

    # -- POST -------------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802
        app = self.server.app
        # Read before anything is refused. A browser reuses its connection, and
        # a body left unread is taken for the start of its next request: a
        # press refused for an old token was followed by "501 Unsupported
        # method ('{"tool":"codex"}GET')", so the page could not fetch the new
        # token either.
        data = self._body()
        if not self._own_host() or not self._own_origin():
            return self._refuse(HTTPStatus.FORBIDDEN, "이 주소로는 열 수 없습니다.")
        sent = self.headers.get("X-Workshop-Token") or ""
        if not secrets.compare_digest(sent, app.token):
            return self._refuse(HTTPStatus.FORBIDDEN, "화면을 새로 고친 뒤 다시 해 주십시오.")
        if data is None:
            return self._refuse(HTTPStatus.BAD_REQUEST, "요청을 읽지 못했습니다.")
        app.idle.touch()
        path = self.path.split("?", 1)[0]
        tool = str(data.get("tool") or "")

        if path == "/api/shutdown":
            self._json({"ok": True})
            return app.shutdown("the 끄기 button")
        if path == "/api/recheck":
            app.forget(tool or None)
            return self._json({"ok": True})
        if path == "/api/tool-path":
            problem = app.set_manual_path(tool, str(data.get("path") or ""))
            if problem:
                return self._refuse(HTTPStatus.BAD_REQUEST, problem)
            return self._json({"ok": True})
        if path == "/api/login":
            ok, why = app.start_login(tool)
            return self._json({"ok": True}) if ok else self._refuse(HTTPStatus.BAD_REQUEST, why)
        if path == "/api/login/code":
            if app.logins.send_code(tool, str(data.get("code") or "")):
                return self._json({"ok": True})
            return self._refuse(HTTPStatus.BAD_REQUEST, "지금은 코드를 받을 수 없습니다.")
        if path == "/api/login/cancel":
            app.logins.cancel(tool)
            app.forget(tool)
            return self._json({"ok": True})
        return self._refuse(HTTPStatus.NOT_FOUND, "없는 주소입니다.")


def bind(app: App, start: int = BASE_PORT, tries: int = PORT_TRIES) -> _Server:
    """A server on the first free port from ``start`` on. 127.0.0.1 only."""
    last: OSError | None = None
    for port in range(start, start + tries):
        if procs.port_busy(port):
            continue
        try:
            server = _Server(("127.0.0.1", port), Handler)
        except OSError as exc:
            last = exc
            continue
        server.app = app
        app.port = port
        app._stop = server.shutdown
        return server
    raise OSError(f"no free port from {start} to {start + tries - 1}") from last


def url_for(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def serve(server: _Server, tick_s: float = 20.0) -> None:
    """Serve until the 끄기 button, or until nobody has been here for a while."""
    app = server.app
    done = threading.Event()

    def watch() -> None:
        while not done.wait(tick_s):
            try:
                if app.watch_tick():
                    app.shutdown("nobody has had the page open")
                    return
            except Exception:  # pragma: no cover - the watch must not die quietly
                log.exception("watch tick failed")

    threading.Thread(target=watch, name="watch", daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        done.set()
        app.logins.stop_all()
        server.server_close()
