"""Starting the app: once. A second start opens the browser on the first."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

from workshop import __main__ as entry
from workshop import paths, procs, web

from conftest import wait_until


def _start(app_home, opened):
    thread = threading.Thread(
        target=entry.run, args=(app_home,),
        kwargs={"open_browser": lambda url: opened.append(url) or True,
                "serve": lambda server: web.serve(server, 0.05)},
        daemon=True,
    )
    thread.start()
    assert wait_until(lambda: entry.read_state(app_home).get("port"))
    return thread


def test_a_second_start_opens_the_browser_and_starts_nothing(app_home):
    opened: list[str] = []
    first = _start(app_home, opened)
    try:
        port = entry.read_state(app_home)["port"]
        assert opened == [web.url_for(port)]
        again: list[str] = []
        result = entry.run(app_home, open_browser=lambda url: again.append(url) or True)
        assert result == "opened"
        assert again == [web.url_for(port)]
        assert entry.read_state(app_home)["port"] == port
        assert not procs.port_busy(port + 1), "a second server was started"
    finally:
        assert entry.stop_running(app_home)
        first.join(timeout=10)
    assert not first.is_alive()
    assert not entry.state_path(app_home).exists(), "the state file outlived the server"


def test_another_installs_server_is_not_ours(app_home, tmp_path):
    """Two installs on one machine (a test, a second copy) each get their own."""
    other_home = tmp_path / "other-install"
    other_home.mkdir()
    opened: list[str] = []
    theirs = _start(other_home, opened)
    try:
        assert entry.find_running(app_home) is None
        assert entry.find_running(other_home) == entry.read_state(other_home)["port"]
    finally:
        entry.stop_running(other_home)
        theirs.join(timeout=10)


def test_a_state_file_left_by_a_crash_is_not_believed(app_home):
    paths.state_dir(app_home).mkdir(parents=True)
    entry.state_path(app_home).write_text(
        json.dumps({"pid": os.getpid(), "port": 47999, "token": "x"}), encoding="utf-8")
    assert entry.find_running(app_home) is None


def test_a_running_server_is_found_even_without_its_state_file(app_home):
    opened: list[str] = []
    first = _start(app_home, opened)
    try:
        port = entry.read_state(app_home)["port"]
        token = entry.read_state(app_home)["token"]
        entry.state_path(app_home).unlink()
        assert entry.find_running(app_home) == port
        entry.write_state(app_home, port, token)
    finally:
        entry.stop_running(app_home)
        first.join(timeout=10)


def test_two_starts_at_once_make_one_server(app_home):
    """A double click."""
    opened: list[str] = []
    results: list[str] = []

    def go():
        results.append(entry.run(app_home, open_browser=lambda url: opened.append(url) or True,
                                 serve=lambda server: web.serve(server, 0.05)))

    threads = [threading.Thread(target=go, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    try:
        assert wait_until(lambda: "opened" in results, timeout=15)
        port = entry.read_state(app_home)["port"]
        assert len(opened) == 2 and set(opened) == {web.url_for(port)}
    finally:
        entry.stop_running(app_home)
        for thread in threads:
            thread.join(timeout=10)
    assert sorted(results) == ["opened", "served"]


def test_the_module_starts_as_a_program_and_stops_on_request(app_home):
    """`python -m workshop`, the way the icon runs it -- then `--stop`."""
    env = {**os.environ, "WORKSHOP_HOME": str(app_home), "WORKSHOP_NO_BROWSER": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "workshop"], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert wait_until(lambda: entry.find_running(app_home) is not None, timeout=20)
        where = subprocess.run([sys.executable, "-m", "workshop", "--where"], env=env,
                               capture_output=True, text=True, timeout=20)
        assert where.returncode == 0 and where.stdout.strip().startswith("http://127.0.0.1:")
        stop = subprocess.run([sys.executable, "-m", "workshop", "--stop"], env=env, timeout=30)
        assert stop.returncode == 0
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
    assert (paths.logs_dir(app_home) / "workshop.log").is_file()


def test_looking_for_a_running_app_is_quick_when_there_is_none(app_home):
    """Every start asks twenty ports. That must not be seconds of the student's wait."""
    import time

    started = time.monotonic()
    assert entry.find_running(app_home) is None
    assert time.monotonic() - started < 2.0
