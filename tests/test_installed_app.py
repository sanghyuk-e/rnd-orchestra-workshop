"""An app an install script already put on this machine, started from its icon.

Run by CI after `install.sh` / `install.ps1` and after the icon has been opened:

    WORKSHOP_INSTALLED_HOME=~/rnd-orchestra-workshop uv run pytest -m installed -s

It reads the page in a real browser and ends by pressing 끄기 -- so afterwards
the app is off. It logs in to nothing.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

import pytest

from workshop import procs

pytestmark = pytest.mark.installed


def _get(url: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=60) as reply:
        return json.loads(reply.read().decode("utf-8"))


def test_the_installed_app_shows_the_ready_card_and_switches_off():
    home = Path(os.environ["WORKSHOP_INSTALLED_HOME"]).expanduser()
    expected = [name for name in os.environ.get("WORKSHOP_EXPECT_TOOLS", "codex,claude").split(",") if name]
    state_file = home / "state" / "server.json"
    deadline = time.monotonic() + 120
    while not state_file.exists() and time.monotonic() < deadline:
        time.sleep(0.5)
    logs = "\n".join(f"--- {p.name}\n{p.read_text(encoding='utf-8', errors='replace')[-2000:]}"
                     for p in sorted((home / "logs").glob("*")) if p.is_file()) if (home / "logs").is_dir() else ""
    assert state_file.exists(), f"the icon did not start a server\n{logs}"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    port = state["port"]
    assert procs.pid_alive(state["pid"])

    status = _get(f"http://127.0.0.1:{port}/api/status")
    print(json.dumps({name: {k: info[k] for k in ("found", "path", "version", "runs", "login")}
                      for name, info in status["tools"].items()}, ensure_ascii=False, indent=1))
    assert Path(status["home"]) == home
    assert status["icons"], "the installer recorded no icon"
    for icon in status["icons"]:
        assert Path(icon).exists(), icon
    for name in expected:
        info = status["tools"][name]
        assert info["found"], f"{name} was installed but not found"
        assert info["runs"] and info["version"], f"{name} was found but would not run"
        # Nobody logged in on this machine, and this test does not either.
        assert info["login"]["state"] == "out", info["login"]
    assert status["ready"] is False

    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(locale="ko-KR")
        page.goto(f"http://127.0.0.1:{port}/")
        page.get_by_test_id("ready-card").get_by_role("heading", name="준비").wait_for()
        for name in expected:
            page.get_by_test_id(f"badge-{name}").get_by_text("로그인이 필요합니다").wait_for(timeout=60000)
            assert page.get_by_test_id(f"login-{name}").is_visible()
        shot = os.environ.get("WORKSHOP_SHOT")
        if shot:
            page.screenshot(path=shot, full_page=True)
        page.get_by_test_id("shutdown").click()
        page.get_by_test_id("gone").get_by_text("앱을 껐습니다").wait_for()
        browser.close()

    deadline = time.monotonic() + 30
    while procs.port_busy(port) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not procs.port_busy(port), "끄기 left the server listening"
    deadline = time.monotonic() + 30
    while procs.pid_alive(state["pid"]) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not procs.pid_alive(state["pid"]), "끄기 left the process running"
    assert not state_file.exists()
