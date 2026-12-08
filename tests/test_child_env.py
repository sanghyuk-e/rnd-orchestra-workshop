"""A child gets an environment built by allow-list. No key can be in it."""

from __future__ import annotations

import os
from pathlib import Path

from workshop import cli_find

SECRETS = {
    "OPENAI_API_KEY": "sk-openai",
    "CODEX_API_KEY": "sk-codex",
    "ANTHROPIC_API_KEY": "sk-ant",
    "ANTHROPIC_AUTH_TOKEN": "tok",
    "CLAUDE_CODE_OAUTH_TOKEN": "oauth",
    "GITHUB_TOKEN": "gh",
    "AWS_SECRET_ACCESS_KEY": "aws",
    "MY_PASSWORD": "pw",
}


def test_no_api_key_reaches_a_child():
    env = {"HOME": "/Users/s", "PATH": "/evil:/usr/bin", "LANG": "ko_KR.UTF-8", **SECRETS}
    child = cli_find.child_env("/Users/s/.local/bin/codex", platform="darwin", env=env)
    assert not set(SECRETS) & set(child)
    assert not any(value in child.values() for value in SECRETS.values())
    assert child["HOME"] == "/Users/s" and child["LANG"] == "ko_KR.UTF-8"


def test_path_is_the_programs_folder_then_the_system_default():
    env = {"HOME": "/Users/s", "PATH": "/Users/s/.nvm/bin:/opt/somewhere:/usr/bin"}
    tool = Path("/Users/s/.local/bin/codex")
    child = cli_find.child_env(tool, platform="darwin", env=env)
    # `str(tool.parent)`: this test also runs on Windows, where the same path
    # is spelled with the other slash.
    assert child["PATH"].split(":") == [str(tool.parent), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def test_windows_path_and_the_names_windows_needs():
    env = {"SystemRoot": r"C:\Windows", "USERPROFILE": r"C:\Users\s", "LOCALAPPDATA": r"C:\Users\s\AppData\Local",
           "Path": r"C:\tools", "OPENAI_API_KEY": "sk"}
    tool = Path("C:/Users/s/.local/bin/claude.exe")
    child = cli_find.child_env(tool, platform="win32", env=env)
    assert "OPENAI_API_KEY" not in child
    assert child["SystemRoot"] == r"C:\Windows" and child["USERPROFILE"] == r"C:\Users\s"
    parts = child["PATH"].split(";")
    assert parts[0] == str(tool.parent)
    assert any(part.replace("/", "\\").lower().endswith(r"windows\system32") for part in parts)
    assert r"C:\tools" not in parts


def test_where_a_program_keeps_its_settings_and_a_proxy_pass_through():
    env = {"CODEX_HOME": "/tmp/ch", "CLAUDE_CONFIG_DIR": "/tmp/cc", "HTTPS_PROXY": "http://proxy:8080"}
    child = cli_find.child_env(None, platform="darwin", env=env)
    assert child["CODEX_HOME"] == "/tmp/ch" and child["CLAUDE_CONFIG_DIR"] == "/tmp/cc"
    assert child["HTTPS_PROXY"] == "http://proxy:8080"


def test_extra_cannot_smuggle_a_key_either():
    child = cli_find.child_env(None, platform="darwin", env={}, extra={"OPENAI_API_KEY": "sk", "FLAG": "1"})
    assert "OPENAI_API_KEY" not in child and child["FLAG"] == "1"


def test_the_real_spawn_carries_no_key(fake_tools, monkeypatch):
    """End to end: what the fake program was actually started with."""
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    fake_tools.set(codex="ok", claude="ok")
    for tool in cli_find.TOOLS:
        cli_find.describe(tool, home=fake_tools.user_home)
    calls = fake_tools.calls()
    assert len(calls) >= 4
    for call in calls:
        assert not set(SECRETS) & set(call["env"]), call
        assert call["path"].split(os.pathsep)[0] == str(fake_tools.bin)
