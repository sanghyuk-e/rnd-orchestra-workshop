"""install.sh, run for real -- into a temporary HOME, never the real one.

    uv run pytest -m install -s                 # the app only (about 150 MB)
    INSTALL_AI=codex uv run pytest -m install -s   # ...and Codex's package (170 MB more)

Deselected by default: it downloads uv, Python and every library. The same
walk on an empty machine, both operating systems and both AI programs, is the
`install` job of `.github/workflows/ci.yml`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = "rnd-orchestra-workshop"

pytestmark = [pytest.mark.install, pytest.mark.skipif(sys.platform != "darwin", reason="install.sh is macOS's")]


def _du_mb(path: Path) -> float:
    out = subprocess.run(["/usr/bin/du", "-sk", str(path)], capture_output=True, text=True, check=False).stdout
    return int(out.split()[0]) / 1024 if out.split() else 0.0


def _decoy_uv(home: Path) -> Path:
    """Another uv, earlier on the PATH -- what a student who already uses uv has.
    uv's own installer then warns that the commands are shadowed."""
    folder = home.parent / "another-uv"
    folder.mkdir(exist_ok=True)
    for name in ("uv", "uvx"):
        (folder / name).write_text("#!/bin/sh\necho 'uv 0.0.1'\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    return folder


def _install(home: Path, ai: str) -> str:
    env = {
        "HOME": str(home),
        # What a machine with nothing installed has. No node, no python, no
        # git, no brew -- and, first, another uv.
        "PATH": f"{_decoy_uv(home)}:/usr/bin:/bin:/usr/sbin:/sbin",
        "WORKSHOP_SOURCE_DIR": str(ROOT),
        "WORKSHOP_AI": ai,
        "WORKSHOP_NO_LAUNCH": "1",
        "LANG": "ko_KR.UTF-8",
    }
    done = subprocess.run(["/bin/bash"], input=(ROOT / "install.sh").read_text(encoding="utf-8"), env=env,
                          capture_output=True, text=True, timeout=1800, check=False)
    print(done.stdout)
    print(done.stderr)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert "shadowed" not in done.stdout + done.stderr, "uv's warning about another uv reached the student"
    return done.stdout


def _get(url: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=30) as reply:
        return json.loads(reply.read().decode("utf-8"))


def test_install_start_stop_update_remove(tmp_path):
    ai = os.environ.get("INSTALL_AI", "none")
    home = tmp_path / "home"
    home.mkdir()
    app_home = home / APP
    bundle = home / "Applications" / f"{APP}.app"
    on_desktop = home / "Desktop" / f"{APP}.app"

    # ---- install ------------------------------------------------------------
    out = _install(home, ai)
    assert "설치를 마쳤습니다." in out
    times = dict(re.findall(r"\[time\] (\w+) ([\d.]+)s", out))
    print("times (s):", times)
    sizes = {name: round(_du_mb(app_home / name), 1) for name in ("bin", "python", ".venv", "cache", "app", "tools")
             if (app_home / name).exists()}
    print("sizes (MB):", sizes, "total", round(_du_mb(app_home), 1))

    # Nothing outside the one folder and the one icon -- except the folder
    # Codex makes for its own settings the first time it is run at all (here,
    # to ask its version), which the README names.
    own = [".codex"] if ai in ("codex", "both") else []
    assert sorted(p.name for p in home.iterdir()) == sorted(["Applications", "Desktop", APP, *own])
    assert sorted(p.name for p in (home / "Applications").iterdir()) == [f"{APP}.app"]
    assert sorted(p.name for p in (home / "Desktop").iterdir()) == [f"{APP}.app"]
    assert "켜기: 바탕화면의 rnd-orchestra-workshop 을 엽니다." in out
    for profile in (".zshrc", ".zprofile", ".bash_profile", ".bashrc", ".profile"):
        assert not (home / profile).exists(), profile
    python = app_home / ".venv" / "bin" / "python"
    assert python.is_file() and (app_home / "bin" / "uv").is_file()
    assert str(python.resolve()).startswith(str((app_home / "python").resolve())), "python came from outside the app folder"
    assert (app_home / "studies").is_dir() and (app_home / ".workshop-home").is_file()
    assert not (app_home / "app" / ".git").exists() and not (app_home / "app" / ".venv").exists()
    record = json.loads((app_home / ".workshop-home").read_text(encoding="utf-8"))
    assert record["icons"] == [str(bundle), str(on_desktop)]

    # No dev tool reached a student's environment.
    listed = subprocess.run([str(app_home / "bin" / "uv"), "pip", "list", "--python", str(python)],
                            capture_output=True, text=True, check=False).stdout.lower()
    names = {line.split()[0] for line in listed.splitlines() if line.strip()}
    assert {"pandas", "lifelines", "pydantic", "rnd-orchestra-workshop"} <= names
    for dev in ("pytest", "playwright", "lxml", "cffi"):
        assert dev not in names, dev

    # Made on this machine, not downloaded by a browser: no quarantine mark.
    for icon in (bundle, on_desktop):
        xattrs = subprocess.run(["/usr/bin/xattr", "-r", str(icon)], capture_output=True, text=True, check=False).stdout
        assert "com.apple.quarantine" not in xattrs

    # ---- one study with the fake AI, through the installed python --------------
    # The command-line entrance: design, code, the script run under the guard
    # and the seatbelt, review, write-up. The real install failed here while
    # every other test passed (tests/test_installed_layout.py).
    study = subprocess.run([str(python), "-m", "workshop.agents"], capture_output=True, text=True, timeout=600,
                           check=False, env={"HOME": str(home), "PATH": "/usr/bin:/bin", "WORKSHOP_HOME": str(app_home)})
    print(study.stdout[-1500:])
    assert study.returncode == 0, study.stdout[-3000:] + study.stderr[-3000:]
    assert list((app_home / "studies").glob("*/results/metrics.json"))
    assert list((app_home / "studies").glob("*/results/figures/*.png"))

    # ---- start, the way the icon does ---------------------------------------
    launch_env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "WORKSHOP_NO_BROWSER": "1"}
    started = time.monotonic()
    done = subprocess.run([str(on_desktop / "Contents" / "MacOS" / "launch")], env=launch_env,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
    assert done.returncode == 0
    state_file = app_home / "state" / "server.json"
    deadline = time.monotonic() + 60
    while not state_file.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert state_file.exists(), (app_home / "logs" / "launch.log").read_text(encoding="utf-8", errors="replace")
    port = json.loads(state_file.read_text(encoding="utf-8"))["port"]
    status = _get(f"http://127.0.0.1:{port}/api/status")
    print(f"page up {time.monotonic() - started:.1f}s after the launcher, port {port}")
    assert status["home"] == str(app_home)
    assert status["icons"] == [str(bundle), str(on_desktop)]
    page = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/", timeout=10)
    assert "준비".encode() in page.read()
    if ai in ("codex", "both"):
        codex = status["tools"]["codex"]
        print("codex:", codex["path"], codex["version"], codex["login"])
        assert codex["found"] and codex["runs"]
        assert codex["path"].startswith(str(app_home / "tools" / "codex"))
        # A temporary HOME has no login in it -- and the real one was not asked.
        assert codex["login"]["state"] == "out"
    else:
        assert status["tools"]["codex"]["found"] is False
    assert status["tools"]["claude"]["found"] is False

    # A second click on the icon starts nothing new.
    subprocess.run([str(bundle / "Contents" / "MacOS" / "launch")], env=launch_env, stdin=subprocess.DEVNULL,
                   capture_output=True, timeout=30, check=False)
    time.sleep(2)
    assert json.loads(state_file.read_text(encoding="utf-8"))["port"] == port
    log = (app_home / "logs" / "workshop.log").read_text(encoding="utf-8")
    assert "already running" in log

    # ---- update: the same command again, with the app still running -----------
    (app_home / "studies" / "mine.txt").write_text("a student's work", encoding="utf-8")
    (app_home / "app" / "STALE").write_text("from an older version", encoding="utf-8")
    out = _install(home, ai)
    assert "이미 있습니다." in out, "uv was downloaded again"
    assert (app_home / "studies" / "mine.txt").read_text(encoding="utf-8") == "a student's work"
    assert not (app_home / "app" / "STALE").exists()
    assert not state_file.exists(), "the update did not stop the running app"
    again = dict(re.findall(r"\[time\] (\w+) ([\d.]+)s", out))
    print("update times (s):", again)
    with pytest.raises(OSError):
        _get(f"http://127.0.0.1:{port}/api/ping")

    # ---- remove: the folder and the icon, as the README says -------------------
    subprocess.run(["/bin/rm", "-rf", str(app_home), str(bundle), str(on_desktop)], check=True)
    assert sorted(p.name for p in home.iterdir()) == sorted(["Applications", "Desktop", *own])
    assert list((home / "Applications").iterdir()) == []
    assert list((home / "Desktop").iterdir()) == []
