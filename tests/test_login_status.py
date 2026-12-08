"""Reading what each program says about its own login."""

from __future__ import annotations

import json

from workshop import cli_find


def test_codex_chatgpt_login_is_on_stderr():
    login = cli_find.parse_codex_login(0, "", "Logged in using ChatGPT\n")
    assert (login.state, login.usable) == ("ok", True)


def test_codex_api_key_exits_zero_and_is_not_a_subscription_login():
    """The exit code alone would call this ready."""
    login = cli_find.parse_codex_login(
        0, "", "API key configured - sk-proj-*****abcd\nAuthentication is checked when you send a request.\n"
    )
    assert (login.state, login.usable) == ("other", False)
    assert "sk-" not in login.text


def test_codex_logged_out_and_could_not_ask():
    assert cli_find.parse_codex_login(1, "", "Not logged in\n").state == "out"
    assert cli_find.parse_codex_login(None, "", "FileNotFoundError").state == "unknown"


def test_claude_subscription_login_keeps_the_plan_and_drops_the_address():
    out = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "student@example.com",
                      "orgName": "Example Org", "subscriptionType": "max"})
    login = cli_find.parse_claude_login(0, out, "")
    assert (login.state, login.usable, login.plan) == ("ok", True, "max")
    assert "example" not in repr(login)


def test_claude_api_key_or_token_is_not_a_subscription_login():
    for method in ("api_key", "oauth_token", "third_party", "api_key_helper"):
        login = cli_find.parse_claude_login(0, json.dumps({"loggedIn": True, "authMethod": method}), "")
        assert (login.state, login.usable) == ("other", False), method


def test_claude_logged_out():
    out = json.dumps({"loggedIn": False, "authMethod": "none"})
    assert cli_find.parse_claude_login(1, out, "").state == "out"
    assert cli_find.parse_claude_login(1, "", "").state == "out"


def test_claude_unreadable_answer_is_unknown_not_ready():
    assert cli_find.parse_claude_login(0, "not json at all", "").state == "unknown"
    assert cli_find.parse_claude_login(None, "", "").state == "unknown"


def test_claude_json_after_a_warning_line_is_still_read():
    out = "warning: something\n" + json.dumps({"loggedIn": True, "authMethod": "claude.ai"})
    assert cli_find.parse_claude_login(0, out, "").usable


def test_both_programs_are_asked_through_the_fake_and_no_address_comes_back(fake_tools):
    fake_tools.set(codex="ok", claude="ok")
    for tool in cli_find.TOOLS:
        info = cli_find.describe(tool, home=fake_tools.user_home, env={})
        assert info["login"]["usable"], tool
        assert "example.com" not in json.dumps(info, ensure_ascii=False)
    fake_tools.set(codex="api", claude="api")
    for tool in cli_find.TOOLS:
        info = cli_find.describe(tool, home=fake_tools.user_home, env={})
        assert info["login"]["state"] == "other", tool
    fake_tools.set(codex="out", claude="out")
    for tool in cli_find.TOOLS:
        assert cli_find.describe(tool, home=fake_tools.user_home, env={})["login"]["state"] == "out", tool
