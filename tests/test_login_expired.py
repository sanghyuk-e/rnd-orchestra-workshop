"""A login the program still has on record but can no longer use.

What a student met: 「준비」 said "Codex — ChatGPT 계정으로 로그인되어 있습니다 ·
준비되었습니다", the study stopped at its design with 「AI 프로그램에 로그인되어
있지 않습니다. 「준비」에서 로그인한 뒤 다시 시도해 주십시오」, and the real text was

    Your access token could not be refreshed because your refresh token has
    expired. Please log out and sign in again.

`codex login status` reads the stored login and never asks the server
(codex-rs/cli/src/login.rs, rust-v0.174.0), so it says "Logged in using
ChatGPT" for a login that is dead. The stand-in `codex` here does the same
(state ``expired``), answers `codex app-server`'s ``account/read`` with no
account, and prints that text from `codex exec`. No real program is started.
"""

from __future__ import annotations

import json

import pytest

from workshop import cli_find, flow, web
from workshop.agents import base
from workshop.agents.codex import CodexAgent

from conftest import Running, wait_until

QUESTION = "기본 정보로 심혈관 질환을 예측할 수 있습니까?"
CODEX_EXPIRED = ("Your access token could not be refreshed because your refresh token has expired. "
                 "Please log out and sign in again.")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _app(app_home, fake_tools, **kwargs) -> web.App:
    return web.App(app_home, env={"PATH": ""}, user_home=fake_tools.user_home, **kwargs)


def _app_server_runs(fake_tools) -> int:
    return sum(1 for c in fake_tools.calls() if c["tool"] == "codex" and c["args"] == ["app-server"])


# --- 「준비」 asks whether the login can be used, not whether there is one ------------


def test_an_expired_codex_login_is_not_called_ready(app_home, fake_tools):
    fake_tools.set(codex="expired")
    # What codex itself says, from its file: logged in.
    assert cli_find.describe("codex", home=fake_tools.user_home, env={})["login"]["usable"] is True
    info = _app(app_home, fake_tools).tool("codex")
    assert info["login"] == {"state": "expired", "text": "로그인이 만료되었습니다. 다시 로그인해 주십시오",
                             "plan": "", "usable": False}
    assert _app_server_runs(fake_tools) == 1


def test_a_working_codex_login_is_ready_and_asked_about_at_most_every_half_hour(app_home, fake_tools):
    fake_tools.set(codex="ok")
    clock = Clock()
    app = _app(app_home, fake_tools, clock=clock)
    assert app.tool("codex")["login"]["usable"] is True
    clock.now += web.STATUS_TTL_S + 1
    assert app.tool("codex")["login"]["usable"] is True
    assert _app_server_runs(fake_tools) == 1, "asking renews the login: not on every look at the page"
    clock.now += web.ACCOUNT_TTL_S
    app.tool("codex")
    assert _app_server_runs(fake_tools) == 2
    app.forget("codex")  # 「다시 확인」
    app.tool("codex")
    assert _app_server_runs(fake_tools) == 3


def test_the_account_reply_is_read_for_its_type_alone():
    ok = json.dumps({"id": 2, "result": {"account": {"type": "chatgpt", "email": "s@example.com"}}})
    assert cli_find.parse_account_reply(ok) == "ok"
    assert cli_find.parse_account_reply(json.dumps({"id": 2, "result": {"account": None}})) == "expired"
    # Anything else says nothing either way: the stored login's own answer stands.
    for line in (json.dumps({"id": 2, "error": {"message": "Not initialized"}}),
                 json.dumps({"id": 1, "result": {}}), "not json",
                 json.dumps({"id": 2, "result": {"account": {"type": "apiKey"}}})):
        assert cli_find.parse_account_reply(line) is None, line


def test_a_codex_that_cannot_answer_the_question_leaves_the_login_as_it_said(app_home, fake_tools, monkeypatch):
    fake_tools.set(codex="ok")
    app = _app(app_home, fake_tools, account_probe=lambda *_a, **_k: None)
    assert app.tool("codex")["login"]["usable"] is True


def test_no_question_is_asked_while_a_study_is_running(app_home, fake_tools, monkeypatch):
    fake_tools.set(codex="ok")
    asked = []
    app = _app(app_home, fake_tools, account_probe=lambda *_a, **_k: asked.append(1) or "ok")
    monkeypatch.setattr(app.desk, "running", lambda: True)
    assert app.tool("codex")["login"]["usable"] is True
    assert asked == []


# --- the call: worded as what it is, and not charged ----------------------------------


def test_the_expired_text_is_a_login_error_that_says_expired():
    problem = base.login_problem_in(CODEX_EXPIRED)
    assert isinstance(problem, base.LoginError) and problem.expired
    assert problem.text.startswith("로그인이 만료되었습니다. 다시 로그인해 주십시오.")
    assert "「준비」" not in problem.text
    plain = base.login_problem_in("Error: 401 Unauthorized. Please run `codex login`.")
    assert plain is not None and not plain.expired and "「준비」" not in plain.text


def test_a_call_the_login_stopped_is_written_down_and_not_charged(fake_tools, tmp_path):
    study = tmp_path / "study"
    fake_tools.set(codex="expired")
    agent = CodexAgent(fake_tools.paths["codex"])
    with pytest.raises(base.LoginError) as raised:
        base.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert raised.value.expired
    assert base.calls_made(study) == 1 and base.calls_used(study) == 0
    from test_agents import DESIGN

    fake_tools.set(codex="ok", reply=DESIGN)
    reply = base.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert reply.calls_used == 1
    rows = [json.loads(line) for line in (study / "logs" / base.LEDGER).read_text(encoding="utf-8").splitlines()]
    assert [(r["n"], r["outcome"]) for r in rows] == [(1, "LoginError"), (2, "ok")]
    assert flow.call_record(study, 1)["outcome"] == "LoginError", "each call keeps its own record"


# --- the study: stops on the login, says so, and offers it ------------------------------


def test_a_study_stopped_by_an_expired_login_offers_that_login_and_ready_says_so(app_home, fake_tools):
    # The check that would have caught it is made to miss, as it can (a check
    # that could not be asked): the study's own call is what finds it then.
    fake_tools.set(codex="expired")
    server = Running(app_home, fake_tools, account_probe=lambda *_a, **_k: "ok")
    try:
        assert server.app.tool("codex")["login"]["usable"] is True
        status, reply = server.request("/api/study/start", method="POST", body={"question": QUESTION})
        assert status == 200, reply
        study_id = reply["id"]
        assert wait_until(lambda: server.app.desk.view(study_id)["status"] == "stopped", timeout=30)
        study = server.app.desk.view(study_id)
        assert study["stopped"] == base.EXPIRED_TEXT
        assert study["login"] == {"tool": "codex", "expired": True}
        assert study["calls_used"] == 0, "「AI 호출 0 / 8회」: the login's failure is not the student's call"
        assert "Your access token could not be refreshed" in study["detail"]
        # 「준비」 now says what the call said, though codex's own status still reads logged in.
        ready = server.app.tool("codex")["login"]
        assert (ready["state"], ready["usable"]) == ("expired", False)
        # The login from the stop card; once it ends, 「준비」 asks again.
        status, _ = server.request("/api/login", method="POST", body={"tool": "codex"})
        assert status == 200
        fake_tools.finish_codex_login()
        assert wait_until(lambda: server.app.tool("codex")["login"]["usable"], timeout=30)
    finally:
        server.stop()
