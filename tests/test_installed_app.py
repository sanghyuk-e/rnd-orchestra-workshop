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


# --- a study, in the installed app ---------------------------------------------------

#: The page's first example: what a student asked on the day nothing ran.
QUESTION = ("나이·성별·혈압·콜레스테롤 같은 기본 정보로 심혈관 질환을 얼마나 예측할 수 있습니까? "
            "혈중 단백질을 더하면 예측이 나아집니까?")


def _post(port: int, path: str, token: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "X-Workshop-Token": token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=60) as reply:
        return json.loads(reply.read().decode("utf-8"))


def _wait_study(port: int, study_id: str, until: tuple[str, ...], seconds: float = 600) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        study = _get(f"http://127.0.0.1:{port}/api/study?id={study_id}")["study"]
        if study and study["status"] in until:
            return study
        assert time.monotonic() < deadline, json.dumps(study, ensure_ascii=False)[-3000:]
        time.sleep(1)


def test_a_study_runs_in_the_installed_app_with_the_fake_ai():
    """설치 한 줄 -> 앱 -> 질문 하나 -> 설계 · 코드 · 실행 · 검토 · 정리, in the folder the installer made.

    The fake AI stands in for the model; everything else is the install's own:
    its python (through uv's links, inside the home folder), its guard, its
    seatbelt on a Mac, its data. This is the walk that a real install failed
    on -- ``sandbox-exec: execvp() of 'python' failed`` -- while every other
    test passed.
    """
    import subprocess
    import sys

    from workshop import paths

    home = Path(os.environ["WORKSHOP_INSTALLED_HOME"]).expanduser()
    state_file = home / "state" / "server.json"
    assert not state_file.exists(), "the app is still running from an earlier step"
    # What the icon starts (pythonw on Windows), with the pretend AI.
    python = paths.venv_python(home, sys.platform, windowed=True)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "LANG", "TEMP", "TMP", "HOME",
                                                     "USERPROFILE", "LOCALAPPDATA", "APPDATA")}
    server = subprocess.Popen([str(python), "-m", "workshop", "--fake", "--no-browser"], cwd=str(home), env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120
        while not state_file.exists() and time.monotonic() < deadline:
            time.sleep(0.5)
        assert state_file.exists(), "the app did not start"
        port = json.loads(state_file.read_text(encoding="utf-8"))["port"]
        token = _get(f"http://127.0.0.1:{port}/api/session")["token"]

        started = time.monotonic()
        study_id = _post(port, "/api/study/start", token, {"question": QUESTION})["id"]
        study = _wait_study(port, study_id, ("gate", "done", "stopped"))
        assert study["status"] == "gate", study.get("stopped") or study
        _post(port, "/api/study/decide", token, {"id": study_id, "choice": "write_up"})
        study = _wait_study(port, study_id, ("done", "stopped"))
        took = round(time.monotonic() - started, 1)

        runs = study["stages"]["code"]["runs"]
        for run in runs:
            print(f"run {run['n']}: {run['outcome']} · {run['seconds']}s · guards {'+'.join(run['guards'])} · "
                  f"{' / '.join(run['error'])}")
        print(f"study {study_id}: {study['status']} in {took}s, AI calls {study['calls_used']}")
        assert study["status"] == "done", study.get("stopped")
        assert [run["outcome"] for run in runs] == ["ok"], runs
        assert runs[0]["guards"] == (["hook", "seatbelt"] if sys.platform == "darwin" else ["hook"])
        folder = home / "studies" / study_id
        metrics = json.loads((folder / "results" / "metrics.json").read_text(encoding="utf-8"))
        assert {"auroc_clinical", "auroc_with_proteins"} <= set(metrics), metrics
        figures = list((folder / "results" / "figures").glob("*.png"))
        assert figures and figures[0].read_bytes().startswith(b"\x89PNG"), figures
        summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
        assert summary["summary"] and summary["missing_numbers"] == []
        # The figure is served to the page, too.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/study/figure?id={study_id}&name={figures[0].name}",
                         timeout=30) as reply:
            assert reply.read(8) == b"\x89PNG\r\n\x1a\n"
    finally:
        try:
            port = json.loads(state_file.read_text(encoding="utf-8"))["port"]
            token = _get(f"http://127.0.0.1:{port}/api/session")["token"]
            _post(port, "/api/shutdown", token, {})
        except Exception:  # noqa: BLE001 - the server is ended below either way
            pass
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
    deadline = time.monotonic() + 30
    while state_file.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not state_file.exists()
