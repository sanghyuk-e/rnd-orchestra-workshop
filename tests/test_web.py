"""The local server: where it listens, who may talk to it, what it will do."""

from __future__ import annotations

import json
import socket

import pytest

from workshop import paths, procs, web

from conftest import wait_until


def test_the_server_listens_on_loopback_only(running):
    assert running.server.server_address[0] == "127.0.0.1"


def test_the_base_port_is_not_one_the_research_edition_or_a_login_uses():
    span = range(web.BASE_PORT, web.BASE_PORT + web.PORT_TRIES)
    for taken in (2024, 3000, 1455, 1457):
        assert taken not in span


def test_a_busy_port_is_skipped_for_the_next_free_one(app_home):
    """Three in a row are held by somebody else: the fourth is ours."""
    held = []
    start = None
    for candidate in range(47300, 47900, 10):
        if not any(procs.port_busy(candidate + i) for i in range(5)):
            start = candidate
            break
    assert start is not None
    try:
        for offset in range(3):
            sock = socket.socket()
            sock.bind(("127.0.0.1", start + offset))
            sock.listen(1)
            held.append(sock)
        server = web.bind(web.App(app_home), start=start, tries=5)
        try:
            assert server.server_address[1] == start + 3
        finally:
            server.server_close()
    finally:
        for sock in held:
            sock.close()


def test_no_free_port_is_an_error_not_a_second_server_on_a_taken_one(app_home):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        try:
            web.bind(web.App(app_home), start=port, tries=1)
        except OSError:
            pass
        else:
            raise AssertionError("bound a port that was in use")
    finally:
        sock.close()


def test_the_page_and_its_files_are_served(running):
    status, body = running.request("/")
    assert status == 200 and "준비".encode() in body
    for path in ("/static/app.js", "/static/style.css", "/static/icon.png"):
        assert running.request(path)[0] == 200, path
    assert running.request("/static/../web.py")[0] == 404
    assert running.request("/nope")[0] == 404


def test_another_sites_name_pointed_at_us_is_refused(running):
    """DNS rebinding: the request reaches 127.0.0.1 with somebody else's Host."""
    status, _ = running.request("/api/status", headers={"Host": "evil.example:4729"})
    assert status == 403
    status, _ = running.request("/", headers={"Host": "evil.example"})
    assert status == 403


def test_a_post_needs_the_token_the_page_read(running):
    status, _ = running.request("/api/recheck", method="POST", token=False)
    assert status == 403
    status, _ = running.request("/api/recheck", method="POST", headers={"X-Workshop-Token": "guess"})
    assert status == 403
    assert running.request("/api/recheck", method="POST")[0] == 200


def test_a_post_from_another_origin_is_refused_even_with_the_token(running):
    status, _ = running.request("/api/recheck", method="POST", headers={"Origin": "https://evil.example"})
    assert status == 403


def test_status_shows_both_programs_and_nothing_private(running, fake_tools):
    fake_tools.set(codex="ok", claude="out")
    status, data = running.request("/api/status")
    assert status == 200
    assert data["tools"]["codex"]["login"]["usable"] is True
    assert data["tools"]["codex"]["version"] == "0.154.0"
    assert data["tools"]["claude"]["login"]["state"] == "out"
    assert data["tools"]["claude"]["version"] == "2.1.333"
    assert data["ready"] is True
    text = json.dumps(data, ensure_ascii=False)
    assert "example.com" not in text and "sk-" not in text


def test_a_path_typed_by_hand_is_checked_then_remembered(running, fake_tools, tmp_path):
    missing = str(tmp_path / "no" / "such" / "codex")
    status, data = running.request("/api/tool-path", method="POST", body={"tool": "codex", "path": missing})
    assert status == 400 and "파일이 없습니다" in data["error"]
    other = tmp_path / "elsewhere"
    from conftest import write_fake_tool

    typed = write_fake_tool(other, "codex")
    assert running.request("/api/tool-path", method="POST", body={"tool": "codex", "path": str(typed)})[0] == 200
    _, data = running.request("/api/status")
    assert data["tools"]["codex"]["path"] == str(typed)
    assert data["tools"]["codex"]["source"] == "manual"
    saved = json.loads((paths.state_dir(running.app.home) / "settings.json").read_text(encoding="utf-8"))
    assert saved["tool_paths"]["codex"] == str(typed)
    # Saved empty: back to finding it.
    assert running.request("/api/tool-path", method="POST", body={"tool": "codex", "path": ""})[0] == 200
    _, data = running.request("/api/status")
    assert data["tools"]["codex"]["path"] == str(fake_tools.paths["codex"])


def test_codex_login_shows_the_vendor_address_and_ends_by_itself(running, fake_tools):
    assert running.request("/api/login", method="POST", body={"tool": "codex"})[0] == 200

    def job():
        return running.request("/api/status")[1]["tools"]["codex"]["job"]

    assert wait_until(lambda: (job() or {}).get("url", "").startswith("https://auth.openai.com/"))
    assert job()["running"] and running.app.busy()
    fake_tools.finish_codex_login()
    assert wait_until(lambda: job()["state"] == "done")
    _, data = running.request("/api/status")
    assert data["tools"]["codex"]["login"]["usable"], "the cached 'logged out' must not outlive the login"
    assert not running.app.busy()


def test_claude_login_takes_a_pasted_code_and_keeps_it_nowhere(running, fake_tools):
    assert running.request("/api/login", method="POST", body={"tool": "claude"})[0] == 200

    def job():
        return running.request("/api/status")[1]["tools"]["claude"]["job"]

    assert wait_until(lambda: (job() or {}).get("wants_code"))
    assert job()["url"].startswith("https://claude.com/")
    code = "PASTED-CODE-123#state"
    assert running.request("/api/login/code", method="POST", body={"tool": "claude", "code": code})[0] == 200
    assert wait_until(lambda: job()["state"] == "done")
    assert fake_tools.code_received() == code
    _, data = running.request("/api/status")
    assert data["tools"]["claude"]["login"]["usable"]
    assert code not in json.dumps(data, ensure_ascii=False)
    for item in paths.state_dir(running.app.home).glob("*"):
        assert code not in item.read_text(encoding="utf-8", errors="replace")


def test_a_login_can_be_cancelled_and_its_process_is_gone(running, fake_tools):
    running.request("/api/login", method="POST", body={"tool": "codex"})
    assert wait_until(lambda: running.app.busy())
    proc = running.app.logins._jobs["codex"].proc
    assert running.request("/api/login/cancel", method="POST", body={"tool": "codex"})[0] == 200
    assert wait_until(lambda: proc.poll() is not None)
    assert not running.app.busy()


def test_a_code_with_nothing_waiting_for_it_is_refused(running):
    status, _ = running.request("/api/login/code", method="POST", body={"tool": "claude", "code": "x"})
    assert status == 400


def test_the_shutdown_button_ends_the_server_and_any_login(running, fake_tools):
    running.request("/api/login", method="POST", body={"tool": "codex"})
    assert wait_until(lambda: running.app.busy())
    proc = running.app.logins._jobs["codex"].proc
    port = running.app.port
    assert running.request("/api/shutdown", method="POST")[0] == 200
    assert wait_until(lambda: not procs.port_busy(port))
    assert wait_until(lambda: proc.poll() is not None)
    running.thread.join(timeout=10)
    assert not running.thread.is_alive()


def test_the_watch_thread_switches_the_app_off_when_idle(app_home, fake_tools):
    """The same rule as test_idle, wired to a real server with a clock we move."""
    import threading

    now = {"t": 0.0}
    app = web.App(app_home, clock=lambda: now["t"], env={"PATH": ""}, user_home=fake_tools.user_home)
    server = web.bind(app)
    port = app.port
    thread = threading.Thread(target=web.serve, args=(server, 0.02), daemon=True)
    thread.start()
    try:
        assert procs.port_busy(port)
        now["t"] = 31 * 60.0
        assert wait_until(lambda: app.idle._overdue_since is not None)
        assert procs.port_busy(port), "seen overdue once is not enough"
        now["t"] += 121.0
        assert wait_until(lambda: not procs.port_busy(port))
    finally:
        app.shutdown("test over")
        thread.join(timeout=10)


def test_a_login_nobody_finishes_is_ended_so_the_app_can_switch_off(app_home, fake_tools):
    now = {"t": 0.0}
    app = web.App(app_home, clock=lambda: now["t"], env={"PATH": ""}, user_home=fake_tools.user_home)
    ok, _ = app.start_login("codex")
    assert ok and app.busy()
    proc = app.logins._jobs["codex"].proc
    try:
        assert app.watch_tick() is False
        now["t"] = 10 * 60.0 + 1
        app.watch_tick()
        assert wait_until(lambda: proc.poll() is not None)
        assert app.logins.snapshot("codex")["state"] == "timeout"
        assert not app.busy()
    finally:
        app.logins.stop_all()


def test_binding_does_not_look_its_own_name_up(app_home, monkeypatch):
    """`HTTPServer.server_bind` calls `socket.getfqdn`; on a Mac that took 35 s."""
    def slow(*_args, **_kwargs):
        raise AssertionError("the server asked DNS for its own name")

    monkeypatch.setattr(socket, "getfqdn", slow)
    server = web.bind(web.App(app_home))
    try:
        assert server.server_name == "127.0.0.1"
    finally:
        server.server_close()


def test_the_token_can_be_had_without_waiting_for_the_programs(running):
    status, data = running.request("/api/session")
    assert status == 200 and data["token"] == running.app.token


def test_a_stopped_server_does_not_go_on_answering_an_open_connection(running):
    """A browser keeps its connection open; the handler thread must let go of it."""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", running.app.port, timeout=5)
    conn.request("GET", "/api/ping")
    assert conn.getresponse().read()
    conn.request("POST", "/api/shutdown", body=b"{}",
                 headers={"Content-Type": "application/json", "X-Workshop-Token": running.app.token})
    reply = conn.getresponse()
    reply.read()
    assert reply.getheader("Connection") == "close"
    try:
        conn.request("GET", "/api/ping")
        answered = conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        answered = False
    assert not answered


def test_a_refused_post_does_not_poison_the_connection_it_came_on(running):
    """Its unread body used to be parsed as the next request: 501, on a GET."""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", running.app.port, timeout=5)
    conn.request("POST", "/api/recheck", body=b'{"tool":"codex"}',
                 headers={"Content-Type": "application/json", "X-Workshop-Token": "an-old-token"})
    reply = conn.getresponse()
    reply.read()
    assert reply.status == 403
    conn.request("GET", "/api/session")
    reply = conn.getresponse()
    assert reply.status == 200 and b"token" in reply.read()
    conn.close()


def test_a_body_too_large_to_read_ends_the_connection(running):
    status, _ = running.request("/api/recheck", method="POST", body={"pad": "x" * (web.MAX_BODY + 10)})
    assert status == 400


# --- a study through the server ---------------------------------------------------------


def _fake_running(app_home, fake_tools, scenario="ok", **kwargs):
    from conftest import Running

    return Running(app_home, fake_tools, fake=scenario, **kwargs)


def _wait_status(run, study_id, status):
    def check():
        code, body = run.request(f"/api/study?id={study_id}")
        return code == 200 and body["study"] and body["study"]["status"] == status
    assert wait_until(check, timeout=90), run.request(f"/api/study?id={study_id}")[1]


def test_a_study_is_started_read_back_and_answered_at_its_gate(app_home, fake_tools):
    run = _fake_running(app_home, fake_tools)
    try:
        assert run.request("/api/study")[1] == {"study": None}
        code, body = run.request("/api/study/start", method="POST", body={"question": "심혈관 질환 예측"})
        assert code == 200 and body["id"].startswith("study-")
        study_id = body["id"]
        _wait_status(run, study_id, "gate")
        code, call = run.request(f"/api/study/call?id={study_id}&n=1")
        assert code == 200 and call["stage"] == "design" and "심혈관 질환 예측" in call["prompt"]
        code, png = run.request(f"/api/study/figure?id={study_id}&name=roc_curve.png")
        assert code == 200 and png.startswith(b"\x89PNG")
        assert run.request("/api/study/decide", method="POST", body={"id": study_id, "choice": "write_up"})[0] == 200
        _wait_status(run, study_id, "done")
        assert run.request("/api/study")[1]["study"]["id"] == study_id
        code, again = run.request("/api/study/decide", method="POST", body={"id": study_id, "choice": "write_up"})
        assert code == 400 and "기다리고 있지 않습니다" in again["error"]
        assert run.request("/api/study/open", method="POST", body={"id": study_id})[0] == 200
        assert run.opened == [app_home / "studies" / study_id]
    finally:
        run.stop()


@pytest.mark.parametrize("query", [
    "/api/study/call?id=../x&n=1", "/api/study/call?id=nope&n=1",
    "/api/study/figure?id=nope&name=roc_curve.png",
])
def test_a_study_route_names_nothing_outside_a_study(running, query):
    assert running.request(query)[0] == 404


def test_a_figure_or_a_call_is_named_by_rule_not_by_path(app_home, fake_tools):
    folder = app_home / "studies" / "study-x"
    (folder / "results" / "figures").mkdir(parents=True)
    (folder / "study.json").write_text(json.dumps({"schema": 1, "status": "done", "stages": {}}), encoding="utf-8")
    (folder / "results" / "figures" / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    (folder / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\nsecret")
    (folder / "results" / "figures" / "notpng.png").write_bytes(b"GIF89a")
    run = _fake_running(app_home, fake_tools)
    try:
        assert run.request("/api/study/figure?id=study-x&name=fig.png")[0] == 200
        for name in ("../../secret.png", "..%2F..%2Fsecret.png", "notpng.png", "fig.PNG", "fig.png%00", ""):
            assert run.request(f"/api/study/figure?id=study-x&name={name}")[0] == 404, name
        for n in ("0", "-1", "abc", "1000", ""):
            assert run.request(f"/api/study/call?id=study-x&n={n}")[0] == 404, n
    finally:
        run.stop()


def test_a_study_cannot_start_without_the_token_or_from_another_site(app_home, fake_tools):
    run = _fake_running(app_home, fake_tools)
    try:
        assert run.request("/api/study/start", method="POST", body={"question": "q"}, token=False)[0] == 403
        assert run.request("/api/study/start", method="POST", body={"question": "q"},
                           headers={"Origin": "http://evil.example"})[0] == 403
        assert not (app_home / "studies").exists() or not any((app_home / "studies").iterdir())
    finally:
        run.stop()


def test_with_no_ai_ready_a_study_does_not_start_and_says_why(running):
    code, body = running.request("/api/study/start", method="POST", body={"question": "운동과 당뇨"})
    assert code == 400 and body["error"] == "「준비」에서 AI 를 하나 준비해 주십시오."


def test_the_ai_settings_are_checked_before_they_are_written(running):
    from workshop.agents import base

    for bad in ({"use": "gpt"}, {"codex_model": "a b"}, {"claude_model": "x;y"}, {"claude_effort": "huge"},
                {"codex_model": "m" * 65}):
        code, body = running.request("/api/ai-settings", method="POST", body=bad)
        assert code == 400, bad
    assert not (running.app.home / "state" / base.SETTINGS_FILE).exists()
    code, body = running.request("/api/ai-settings", method="POST",
                                 body={"use": "codex", "codex_model": "gpt-6-luna", "claude_effort": "max"})
    assert code == 200 and body["ai"]["use"] == "codex" and body["ai"]["codex_model"] == "gpt-6-luna"
    assert base.load_settings(running.app.home) == {"codex": {"model": "gpt-6-luna"},
                                                    "claude": {"model": "", "effort": "max"}}


def test_the_examples_on_the_page_are_the_readmes_five():
    readme = (paths.data_dir() / "README.md").read_text(encoding="utf-8")
    topics = web.example_topics()
    assert len(topics) == 5
    for topic in topics:
        assert f"**{topic['title']}** — {topic['question']}" in readme


def test_the_windows_line_is_the_readmes_and_only_on_windows(app_home, fake_tools):
    from pathlib import Path

    from workshop import runner

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert runner.WINDOWS_NOTE in readme.replace("**", "").replace("`", "")
    for platform, shown in (("win32", runner.WINDOWS_NOTE), ("darwin", "")):
        assert web.App(app_home, env={"PATH": ""}, user_home=fake_tools.user_home,
                       platform=platform).status()["guard"]["windows"] == shown


def test_the_fake_ai_is_chosen_by_its_variable_alone():
    assert web.fake_scenario({}) is None
    assert web.fake_scenario({"WORKSHOP_FAKE_AI": "1"}) == "ok"
    assert web.fake_scenario({"WORKSHOP_FAKE_AI": "code_broken"}) == "code_broken"


def test_a_running_study_keeps_the_app_from_its_idle_stop(app_home, fake_tools):
    from workshop.agents.fake import FakeAgent

    app = web.App(app_home, env={"PATH": ""}, user_home=fake_tools.user_home, fake="ok")
    app.desk.make_agent = lambda tool: FakeAgent(delay=0.5)
    app.desk.start("심혈관 질환 예측", "fake")
    try:
        assert app.busy()
    finally:
        app.desk.stop_all(wait=30)
    assert not app.busy()
