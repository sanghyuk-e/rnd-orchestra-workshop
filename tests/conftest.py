"""Every test gets an app home of its own, and none can reach a real one.

`WORKSHOP_HOME` is set for the whole session before any test module is
imported, and again per test: `paths.home()` reads it first, so a test that
forgets to pass a folder writes into a temporary one rather than into
`~/rnd-orchestra-workshop`. The real `codex` and `claude` on this machine are
never started -- tests use `tests/fake_cli.py`, which calls no AI.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

FAKE_CLI = Path(__file__).resolve().parent / "fake_cli.py"

_SESSION_HOME = tempfile.mkdtemp(prefix="workshop-tests-")
os.environ["WORKSHOP_HOME"] = _SESSION_HOME
os.environ["WORKSHOP_NO_BROWSER"] = "1"
# The installer opens a Finder window on the icon it made; never from a test.
os.environ["WORKSHOP_NO_LAUNCH"] = "1"


@pytest.fixture(autouse=True)
def app_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "app-home"
    home.mkdir()
    monkeypatch.setenv("WORKSHOP_HOME", str(home))
    monkeypatch.setenv("WORKSHOP_NO_BROWSER", "1")
    monkeypatch.setenv("WORKSHOP_NO_LAUNCH", "1")
    return home


def write_fake_tool(folder: Path, tool: str, platform: str = sys.platform) -> Path:
    """A runnable `codex` or `claude` in ``folder`` that is really fake_cli.py.

    A wrapper rather than a copy, and with python named by its full path: the
    app gives a child a PATH of its own, on which the test's python is not.
    """
    folder.mkdir(parents=True, exist_ok=True)
    if platform == "win32":
        path = folder / f"{tool}.cmd"
        path.write_text(f'@"{sys.executable}" "{FAKE_CLI}" "{folder}" {tool} %*\r\n', encoding="utf-8")
    else:
        path = folder / tool
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLI}" "{folder}" {tool} "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


class FakeTools:
    """A pretend user home with both programs installed where their installers put them."""

    def __init__(self, user_home: Path):
        self.user_home = user_home
        self.bin = user_home / ".local" / "bin"
        self.paths = {tool: write_fake_tool(self.bin, tool) for tool in ("codex", "claude")}

    def set(self, **states: str) -> None:
        path = self.bin / "fake_state.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.update(states)
        path.write_text(json.dumps(data), encoding="utf-8")

    def calls(self) -> list[dict]:
        try:
            lines = (self.bin / "fake_calls.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return [json.loads(line) for line in lines if line.strip()]

    def finish_codex_login(self) -> None:
        (self.bin / "finish_codex").write_text("", encoding="utf-8")

    def code_received(self) -> str:
        try:
            return (self.bin / "claude_code_received").read_text(encoding="utf-8")
        except OSError:
            return ""


@pytest.fixture
def fake_tools(tmp_path) -> FakeTools:
    return FakeTools(tmp_path / "user-home")


class Running:
    """A real server on a real port, with the two fake programs behind it."""

    def __init__(self, app_home: Path, tools: FakeTools, start: int = 0, **app_kwargs):
        import threading

        from workshop import web

        self.opened: list[Path] = []
        app_kwargs.setdefault("open_folder", lambda folder: self.opened.append(folder) or True)
        self.app = web.App(app_home, env={"PATH": ""}, user_home=tools.user_home, **app_kwargs)
        self.server = web.bind(self.app, start=start or web.BASE_PORT)
        self.url = web.url_for(self.app.port)
        self.thread = threading.Thread(target=web.serve, args=(self.server, 0.05), daemon=True)
        self.thread.start()

    def request(self, path: str, *, method: str = "GET", body: dict | None = None,
                headers: dict | None = None, token: bool = True) -> tuple[int, dict | bytes]:
        import urllib.error
        import urllib.request

        send = dict(headers or {})
        data = None
        if method == "POST":
            data = json.dumps(body or {}).encode("utf-8")
            send.setdefault("Content-Type", "application/json")
            if token:
                send.setdefault("X-Workshop-Token", self.app.token)
        request = urllib.request.Request(self.url.rstrip("/") + path, data=data, method=method, headers=send)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as reply:
                raw, status, kind = reply.read(), reply.status, reply.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raw, status, kind = exc.read(), exc.code, exc.headers.get("Content-Type", "")
        if "json" in kind:
            return status, json.loads(raw.decode("utf-8"))
        return status, raw

    def stop(self) -> None:
        self.app.shutdown("test over")
        self.thread.join(timeout=10)


@pytest.fixture
def running(app_home, fake_tools):
    run = Running(app_home, fake_tools)
    yield run
    run.stop()


def wait_until(check, timeout: float = 10.0, tick: float = 0.05) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(tick)
    return bool(check())
