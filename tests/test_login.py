"""What the 로그인 button shows of a program's output, and what it will pass on."""

from __future__ import annotations

from workshop import login


def test_only_a_vendors_own_https_address_becomes_a_link():
    assert login.vendor_url("https://auth.openai.com/oauth/authorize?x=1")
    assert login.vendor_url("https://chatgpt.com/codex/device")
    assert login.vendor_url("https://claude.com/cai/oauth/authorize?code=true")
    assert login.vendor_url("https://claude.ai/login")
    assert not login.vendor_url("https://evil.example/claude.ai")
    assert not login.vendor_url("https://claude.ai.evil.example/")
    assert not login.vendor_url("https://notopenai.com/")
    assert not login.vendor_url("http://claude.ai/login"), "not over plain http"
    assert not login.vendor_url("http://localhost:1455/auth/callback"), "the callback is the program's, not a page to open"
    assert not login.vendor_url("javascript:alert(1)")


class _NoProc:
    stdin = None
    stdout = None


def test_a_printed_address_elsewhere_is_never_offered(monkeypatch):
    job = login.LoginJob("codex", _NoProc(), lambda: 0.0)
    job.feed("Visit https://evil.example/steal?x=1 to continue\n")
    assert job.snapshot()["url"] == ""
    job.feed("navigate to this URL to authenticate:\n\nhttps://auth.openai.com/oauth/authorize?state=abc.\n")
    assert job.snapshot()["url"] == "https://auth.openai.com/oauth/authorize?state=abc"


def test_shown_lines_carry_no_address_no_email_and_no_key():
    job = login.LoginJob("claude", _NoProc(), lambda: 0.0)
    job.feed("\x1b[32mLogged in as student@example.com\x1b[0m\n")
    job.feed("API key configured - sk-proj-abcdefghijklmnop\n")
    job.feed("open https://claude.com/cai/oauth/authorize?code=true&state=SECRETSTATE\n")
    text = "\n".join(job.snapshot()["lines"])
    assert "example.com" not in text and "sk-proj" not in text and "SECRETSTATE" not in text
    assert "\x1b" not in text
    assert "Logged in as (이메일)" in text


def test_a_prompt_with_no_newline_after_it_is_still_seen():
    job = login.LoginJob("claude", _NoProc(), lambda: 0.0)
    assert not job.snapshot()["wants_code"]
    job.feed("Paste code here if prompted > ")
    assert job.snapshot()["wants_code"]


def test_only_one_line_of_reasonable_length_is_passed_on_as_a_code(running, fake_tools):
    running.app.start_login("claude")
    manager = running.app.logins
    assert not manager.send_code("claude", "")
    assert not manager.send_code("claude", "two\nlines")
    assert not manager.send_code("claude", "x" * 5000)
    assert not manager.send_code("codex", "nothing running for codex")
    assert manager.send_code("claude", "  good-code  ")
    from conftest import wait_until

    assert wait_until(lambda: fake_tools.code_received() == "good-code")


def test_a_second_press_does_not_start_a_second_login(running):
    running.app.start_login("codex")
    first = running.app.logins._jobs["codex"]
    running.app.start_login("codex")
    assert running.app.logins._jobs["codex"] is first
