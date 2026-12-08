"""Finding codex and claude by looking for the file -- never by PATH."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from workshop import cli_find

from conftest import write_fake_tool


def _touch_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_finds_both_programs_in_a_fake_home_with_an_empty_path(tmp_path):
    home = tmp_path / "home"
    codex = _touch_exe(home / ".local" / "bin" / "codex")
    claude = _touch_exe(home / ".local" / "bin" / "claude")
    env = {"PATH": ""}
    assert cli_find.find("codex", platform="darwin", home=home, env=env).path == codex
    assert cli_find.find("claude", platform="darwin", home=home, env=env).path == claude


def test_a_program_that_is_only_on_path_is_not_found(tmp_path):
    """PATH is whatever started us. An icon gives the bare system default."""
    home = tmp_path / "home"
    elsewhere = tmp_path / "somewhere-on-path"
    _touch_exe(elsewhere / "codex")
    env = {"PATH": str(elsewhere)}
    assert cli_find.find("codex", platform="darwin", home=home, env=env) is None


def test_mac_known_folders_are_the_installers_own(tmp_path):
    home = tmp_path / "home"
    dirs = cli_find.known_bin_dirs("darwin", home, {}, None)
    assert dirs[:3] == [home / ".local" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]


def test_windows_layout_codex_installer_folder(tmp_path):
    home = tmp_path / "Users" / "student"
    local = home / "AppData" / "Local"
    exe = _touch_exe(local / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")
    env = {"LOCALAPPDATA": str(local), "APPDATA": str(home / "AppData" / "Roaming")}
    found = cli_find.find("codex", platform="win32", home=home, env=env, user_path=lambda: [])
    assert found is not None and found.path == exe


def test_windows_layout_claude_in_dot_local_and_npm_shim(tmp_path):
    home = tmp_path / "Users" / "student"
    roaming = home / "AppData" / "Roaming"
    claude = _touch_exe(home / ".local" / "bin" / "claude.exe")
    shim = _touch_exe(roaming / "npm" / "codex.cmd")
    # npm also leaves an extensionless placeholder; Windows cannot run it.
    _touch_exe(roaming / "npm" / "codex")
    env = {"LOCALAPPDATA": str(home / "AppData" / "Local"), "APPDATA": str(roaming)}
    assert cli_find.find("claude", platform="win32", home=home, env=env, user_path=lambda: []).path == claude
    assert cli_find.find("codex", platform="win32", home=home, env=env, user_path=lambda: []).path == shim


def test_windows_an_extensionless_file_alone_is_not_a_program(tmp_path):
    home = tmp_path / "Users" / "student"
    _touch_exe(home / ".local" / "bin" / "codex")
    env = {"LOCALAPPDATA": str(home / "L"), "APPDATA": str(home / "R")}
    assert cli_find.find("codex", platform="win32", home=home, env=env, user_path=lambda: []) is None


def test_windows_user_path_from_the_registry_is_searched(tmp_path):
    home = tmp_path / "Users" / "student"
    custom = tmp_path / "Tools" / "codex-bin"
    exe = _touch_exe(custom / "codex.exe")
    env = {"LOCALAPPDATA": str(home / "L"), "APPDATA": str(home / "R")}
    found = cli_find.find("codex", platform="win32", home=home, env=env, user_path=lambda: [str(custom)])
    assert found.path == exe


def test_windows_known_folders_include_every_documented_place(tmp_path):
    home = tmp_path / "u"
    env = {"LOCALAPPDATA": str(home / "L"), "APPDATA": str(home / "R")}
    dirs = [str(d) for d in cli_find.known_bin_dirs("win32", home, env, None, lambda: [])]
    assert dirs == [
        str(home / ".local" / "bin"),
        str(home / "L" / "Programs" / "OpenAI" / "Codex" / "bin"),
        str(home / "L" / "Microsoft" / "WinGet" / "Links"),
        str(home / "R" / "npm"),
    ]


def test_the_apps_own_codex_wins_and_the_newest_version_first(tmp_path):
    home = tmp_path / "home"
    app_home = tmp_path / "app-home"
    _touch_exe(home / ".local" / "bin" / "codex")
    _touch_exe(app_home / "tools" / "codex" / "0.154.0" / "bin" / "codex")
    newest = _touch_exe(app_home / "tools" / "codex" / "0.174.0" / "bin" / "codex")
    _touch_exe(app_home / "tools" / "codex" / "0.99.0" / "bin" / "codex")
    assert cli_find.find("codex", platform="darwin", home=home, env={}, app_home=app_home).path == newest


def test_a_path_typed_by_hand_comes_first_and_a_bad_one_is_ignored(tmp_path):
    home = tmp_path / "home"
    known = _touch_exe(home / ".local" / "bin" / "codex")
    typed = _touch_exe(tmp_path / "odd place" / "codex")
    found = cli_find.find("codex", platform="darwin", home=home, env={}, manual=str(typed))
    assert (found.path, found.source) == (typed, "manual")
    gone = cli_find.find("codex", platform="darwin", home=home, env={}, manual=str(tmp_path / "nope" / "codex"))
    assert (gone.path, gone.source) == (known, "known")


def test_manual_path_problems_are_said_in_words(tmp_path):
    assert "입력" in cli_find.manual_path_problem("codex", "", platform="darwin")
    assert "전체 경로" in cli_find.manual_path_problem("codex", "codex", platform="darwin")
    missing = str(tmp_path / "no" / "such" / "codex")
    assert "파일이 없습니다" in cli_find.manual_path_problem("codex", missing, platform="darwin")


def test_manual_path_must_be_the_named_program(tmp_path):
    other = _touch_exe(tmp_path / "bin" / "python")
    assert "codex" in cli_find.manual_path_problem("codex", str(other), platform="darwin")
    folder = tmp_path / "bin"
    assert "폴더" in cli_find.manual_path_problem("codex", str(folder), platform="darwin")
    good = _touch_exe(tmp_path / "bin" / "codex")
    assert cli_find.manual_path_problem("codex", str(good), platform="darwin") is None


@pytest.mark.parametrize(
    ("text", "want"),
    [("codex-cli 0.154.0", "0.154.0"), ("2.1.333 (Claude Code)", "2.1.333"), ("nothing here", None)],
)
def test_version_is_read_out_of_what_each_program_prints(text, want):
    assert cli_find.parse_version(text) == want


def test_describe_runs_the_found_program_by_full_path(fake_tools):
    fake_tools.set(codex="ok")
    info = cli_find.describe("codex", home=fake_tools.user_home, env={"PATH": ""})
    assert info["found"] and info["runs"]
    assert info["version"] == "0.154.0"
    assert info["path"] == str(fake_tools.paths["codex"])
    assert info["login"]["usable"]


def test_a_found_program_that_will_not_run_says_so(tmp_path):
    home = tmp_path / "home"
    write_fake_tool(home / ".local" / "bin", "codex")
    broken = home / ".local" / "bin" / ("codex.cmd" if sys.platform == "win32" else "codex")
    broken.write_text("@exit /b 3\r\n" if sys.platform == "win32" else "#!/bin/sh\nexit 3\n", encoding="utf-8")
    info = cli_find.describe("codex", home=home, env={})
    assert info["found"] and not info["runs"]
    assert "실행하지 못했습니다" in info["login"]["text"]
