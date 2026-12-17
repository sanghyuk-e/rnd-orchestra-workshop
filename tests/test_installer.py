"""The second half of an install: choosing an AI, Codex's package, the icon."""

from __future__ import annotations

import hashlib
import io
import json
import os
import plistlib
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from workshop import installer, paths


# --- which AI -----------------------------------------------------------------


def test_the_flag_then_the_variable_then_a_question():
    assert installer.choose_ai("claude", {"WORKSHOP_AI": "codex"}, True) == "claude"
    assert installer.choose_ai(None, {"WORKSHOP_AI": "both"}, True) == "both"
    assert installer.choose_ai(None, {}, True, read=lambda _prompt: "2") == "claude"
    assert installer.choose_ai(None, {}, True, read=lambda _prompt: "") == "codex"


def test_with_nobody_to_ask_nothing_is_installed_and_nothing_hangs():
    def never(_prompt):
        raise AssertionError("asked a question with no terminal")

    assert installer.choose_ai(None, {}, False, read=never) == "none"


def test_a_wrong_answer_is_asked_again_and_a_closed_terminal_is_none():
    answers = iter(["9", "x", "3"])
    assert installer.ask_ai(lambda _prompt: next(answers)) == "both"

    def closed(_prompt):
        raise EOFError

    assert installer.ask_ai(closed) == "none"


def test_an_unknown_ai_name_stops_the_install():
    with pytest.raises(SystemExit):
        installer.choose_ai(None, {"WORKSHOP_AI": "gemini"}, False)


# --- Codex ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("system", "machine", "target"),
    [
        ("Darwin", "arm64", "aarch64-apple-darwin"),
        ("Darwin", "x86_64", "x86_64-apple-darwin"),
        ("Windows", "AMD64", "x86_64-pc-windows-msvc"),
        ("Windows", "ARM64", "aarch64-pc-windows-msvc"),
    ],
)
def test_the_release_name_for_each_machine(system, machine, target):
    assert installer.codex_target(system, machine) == target


def _fake_release(folder: Path, release: str, target: str, *, digest: str | None = None,
                  members: dict[str, bytes] | None = None) -> str:
    """A release folder laid out like GitHub's, served over file://."""
    exe = "codex.exe" if "windows" in target else "codex"
    members = members if members is not None else {
        f"bin/{exe}": b"#!/bin/sh\necho codex-cli 0.0.1\n",
        "codex-path/rg": b"rg",
        "codex-package.json": b"{}",
    }
    out = folder / f"rust-v{release}"
    out.mkdir(parents=True)
    asset = f"codex-package-{target}.tar.gz"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    (out / asset).write_bytes(buffer.getvalue())
    real = hashlib.sha256(buffer.getvalue()).hexdigest()
    (out / installer.CODEX_SUMS).write_text(
        f"{'0' * 64}  codex-package-other.tar.gz\n{digest or real}  {asset}\n", encoding="utf-8")
    return folder.as_uri()


def test_codex_is_unpacked_into_the_apps_own_folder(app_home, tmp_path):
    base = _fake_release(tmp_path / "rel", "9.9.9", "aarch64-apple-darwin")
    exe = installer.install_codex(app_home, release="9.9.9", base_url=base, target="aarch64-apple-darwin")
    assert exe == app_home / "tools" / "codex" / "9.9.9" / "bin" / "codex"
    assert exe.is_file()
    if os.name != "nt":
        assert os.access(exe, os.X_OK)
    leftovers = [p.name for p in (app_home / "tools" / "codex").iterdir() if p.name != "9.9.9"]
    assert leftovers == []
    from workshop import cli_find

    assert cli_find.find("codex", platform="darwin", home=tmp_path / "nobody", env={}, app_home=app_home).path == exe


def test_a_wrong_checksum_installs_nothing(app_home, tmp_path):
    base = _fake_release(tmp_path / "rel", "9.9.9", "aarch64-apple-darwin", digest="f" * 64)
    with pytest.raises(RuntimeError, match="확인값"):
        installer.install_codex(app_home, release="9.9.9", base_url=base, target="aarch64-apple-darwin")
    root = app_home / "tools" / "codex"
    assert not root.exists() or list(root.iterdir()) == []


def test_an_archive_that_reaches_out_of_its_folder_is_refused(app_home, tmp_path):
    base = _fake_release(tmp_path / "rel", "9.9.9", "aarch64-apple-darwin",
                         members={"bin/codex": b"x", "../../escaped.txt": b"x"})
    with pytest.raises(Exception):  # noqa: B017, PT011 - tarfile's own refusal
        installer.install_codex(app_home, release="9.9.9", base_url=base, target="aarch64-apple-darwin")
    assert not (app_home / "escaped.txt").exists() and not (app_home / "tools" / "escaped.txt").exists()
    assert not (app_home / "tools" / "codex" / "9.9.9").exists()


def test_a_release_without_our_asset_installs_nothing(app_home, tmp_path):
    base = _fake_release(tmp_path / "rel", "9.9.9", "x86_64-apple-darwin")
    with pytest.raises(Exception):  # noqa: B017, PT011
        installer.install_codex(app_home, release="9.9.9", base_url=base, target="aarch64-apple-darwin")
    assert not (app_home / "tools" / "codex" / "9.9.9").exists()


def test_the_checksum_line_is_matched_by_whole_name():
    sums = f"{'a' * 64}  codex-app-server-package-x.tar.gz\n{'b' * 64}  codex-package-x.tar.gz\n"
    assert installer.expected_digest(sums, "codex-package-x.tar.gz") == "b" * 64
    assert installer.expected_digest(sums, "codex-package-y.tar.gz") is None


def test_the_pinned_codex_is_downloaded_from_the_official_release_host():
    assert installer.CODEX_RELEASES == "https://github.com/openai/codex/releases/download"
    assert installer.CODEX_VERSION.count(".") == 2


def test_an_ai_program_already_on_the_machine_is_used_not_downloaded(app_home, fake_tools, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: fake_tools.user_home)

    def never(*_a, **_k):
        raise AssertionError("downloaded a program that was already there")

    monkeypatch.setattr(installer, "install_codex", never)
    monkeypatch.setattr(installer, "install_claude", never)
    for tool in ("codex", "claude"):
        line = installer.ensure_tool(tool, app_home)
        assert "이미 있던 것" in line


def test_claude_goes_through_its_own_installer_and_no_shell_profile_is_named():
    mac = installer.claude_install_argv("darwin")
    win = installer.claude_install_argv("win32")
    assert "https://claude.ai/install.sh" in mac[-1] and mac[0] == "/bin/bash"
    assert "https://claude.ai/install.ps1" in win[-1] and "Bypass" in win
    for text in (" ".join(mac), " ".join(win)):
        assert "zshrc" not in text and "profile" not in text.lower().replace("-noprofile", "")


# --- the macOS .app --------------------------------------------------------------


def test_the_mac_app_is_a_bundle_whose_executable_is_a_sh_script(app_home, tmp_path):
    bundle = installer.make_mac_app(app_home, tmp_path / "Applications-dir")
    assert bundle.name == "rnd-orchestra-workshop.app"
    launcher = bundle / "Contents" / "MacOS" / "launch"
    text = launcher.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh\n")
    assert "Terminal" not in text.replace("not by a terminal", "") and "osascript -e 'tell" not in text
    assert f"APP_HOME='{app_home}'" in text
    assert '"$APP_HOME/.venv/bin/python"' in text and "-m workshop" in text
    assert "\r" not in text
    with open(bundle / "Contents" / "Info.plist", "rb") as handle:
        info = plistlib.load(handle)
    assert info["CFBundleExecutable"] == "launch"
    assert info["CFBundlePackageType"] == "APPL"
    assert info["LSUIElement"] is True
    assert (bundle / "Contents" / "Resources" / "icon.icns").stat().st_size > 1000


@pytest.mark.skipif(os.name == "nt", reason="a /bin/sh script")
def test_the_launcher_starts_python_in_the_background_and_ends_at_once(tmp_path):
    """Run for real, with a python that only writes down how it was started."""
    home = tmp_path / "it's a home"  # a quote and spaces in the path, on purpose
    fake_python = home / ".venv" / "bin" / "python"
    fake_python.parent.mkdir(parents=True)
    fake_python.write_text(
        '#!/bin/sh\nsleep 1\nprintf "%s|%s|%s\\n" "$*" "$WORKSHOP_HOME" "$PWD" > "$WORKSHOP_HOME/started.txt"\n',
        encoding="utf-8")
    fake_python.chmod(0o755)
    bundle = installer.make_mac_app(home, tmp_path / "Applications")
    launcher = bundle / "Contents" / "MacOS" / "launch"
    assert os.access(launcher, os.X_OK)
    assert subprocess.run(["/bin/sh", "-n", str(launcher)], check=False).returncode == 0
    started = time.monotonic()
    # The environment Finder gives: almost nothing, and no shell profile read.
    done = subprocess.run([str(launcher)], env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False)
    assert done.returncode == 0
    assert time.monotonic() - started < 0.9, "the launcher waited for the server"
    record = home / "started.txt"
    deadline = time.monotonic() + 10
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    args, seen_home, cwd = record.read_text(encoding="utf-8").strip().split("|")
    assert args == "-m workshop"
    assert seen_home == str(home)
    assert Path(cwd).resolve() == home.resolve()
    assert (home / "logs" / "launch.log").exists()


@pytest.mark.skipif(os.name == "nt", reason="a /bin/sh script")
def test_the_launcher_without_an_install_fails_instead_of_doing_nothing(tmp_path):
    bundle = installer.make_mac_app(tmp_path / "no-install", tmp_path / "Applications")
    text = (bundle / "Contents" / "MacOS" / "launch").read_text(encoding="utf-8")
    assert 'if [ ! -x "$PY" ]' in text and "exit 1" in text


@pytest.mark.skipif(sys.platform != "darwin", reason="extended attributes are macOS's")
def test_an_app_made_here_carries_no_quarantine_mark(app_home, tmp_path):
    """Gatekeeper asks about a file a browser downloaded. This one was never downloaded."""
    bundle = installer.make_mac_app(app_home, tmp_path / "Applications")
    out = subprocess.run(["/usr/bin/xattr", "-r", str(bundle)], capture_output=True, text=True, check=False)
    assert "com.apple.quarantine" not in out.stdout


def test_remaking_the_app_replaces_the_old_one(app_home, tmp_path):
    dest = tmp_path / "Applications"
    bundle = installer.make_mac_app(app_home, dest)
    stale = bundle / "Contents" / "MacOS" / "old-file"
    stale.write_text("x", encoding="utf-8")
    again = installer.make_mac_app(app_home, dest)
    assert again == bundle and not stale.exists()


# --- the Windows shortcuts ---------------------------------------------------------


def test_the_windows_shortcut_starts_pythonw_with_no_console(tmp_path):
    home = Path("C:/Users/student/rnd-orchestra-workshop")
    script = installer.windows_shortcut_script(home)
    assert f"$target = '{paths.venv_python(home, 'win32', windowed=True)}'" in script
    assert "pythonw.exe'" in script and "python.exe'" not in script
    assert "$arguments = '-m workshop'" in script
    assert "@('Desktop','Programs')" in script, "desktop and Start menu"
    assert "GetFolderPath" in script, "the desktop is asked for (OneDrive), not assumed"
    assert "rnd-orchestra-workshop.lnk" in script
    for forbidden in ("cmd.exe", ".bat", "Set-ExecutionPolicy", "SetEnvironmentVariable", "setx"):
        assert forbidden not in script, forbidden


def test_the_windows_shortcut_is_written_through_the_unicode_interface():
    """`WScript.Shell` cannot spell a Korean home folder on an English Windows."""
    script = installer.windows_shortcut_script(Path("C:/Users/s/rnd-orchestra-workshop"))
    assert "IShellLinkW" in script and "000214F9-0000-0000-C000-000000000046" in script
    assert "[WorkshopLink]::Write($link, $target, $arguments, $folder, $icon, $description)" in script
    # The interface's methods, in the order Windows declares them: a COM
    # interface is called by position, so one out of place writes garbage.
    order = ["GetPath", "GetIDList", "SetIDList", "GetDescription", "SetDescription", "GetWorkingDirectory",
             "SetWorkingDirectory", "GetArguments", "SetArguments", "GetHotkey", "SetHotkey", "GetShowCmd",
             "SetShowCmd", "GetIconLocation", "SetIconLocation", "SetRelativePath", "Resolve", "SetPath"]
    body = script.split("interface IShellLinkW {", 1)[1].split("}", 1)[0]
    found = [line.split("void ", 1)[1].split("(", 1)[0] for line in body.splitlines() if "void " in line]
    assert found == order
    # Used first; the old way is only what is left when C# will not compile.
    assert script.index("if ($unicode) {") < script.index("WScript.Shell")


def test_a_quote_in_a_windows_path_cannot_end_the_string():
    script = installer.windows_shortcut_script(Path("C:/Users/o'brien/rnd-orchestra-workshop"))
    assert "o''brien" in script and "o'brien" not in script.replace("o''brien", "")


def test_an_install_that_could_not_make_its_icon_does_not_say_it_finished(app_home, monkeypatch, capsys):
    monkeypatch.setattr(installer, "make_icons", lambda *_a, **_k: ([], "Value does not fall within the expected range."))
    assert installer.main(["--ai", "none"]) == 1
    out = capsys.readouterr().out
    assert "설치를 마쳤습니다." not in out
    assert "아이콘을 만들지 못했습니다: Value does not fall within the expected range." in out
    assert "-m workshop" in out, "the way in without an icon"
    assert (app_home / paths.HOME_MARKER).is_file(), "the folder is still marked as an install"


# --- the record ---------------------------------------------------------------------


def test_the_record_marks_the_folder_and_remembers_the_icons(app_home):
    installer.write_record(app_home, ["/Users/s/Applications/rnd-orchestra-workshop.app"], "codex")
    data = json.loads((app_home / paths.HOME_MARKER).read_text(encoding="utf-8"))
    assert data["icons"] == ["/Users/s/Applications/rnd-orchestra-workshop.app"]
    assert data["ai"] == "codex" and data["app"] == "rnd-orchestra-workshop"
    assert installer.previous_icons(app_home) == data["icons"]


def test_a_dry_run_of_the_setup_step_changes_nothing(app_home, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-user-home")
    assert installer.main(["--ai", "both", "--dry-run"]) == 0
    assert list(app_home.iterdir()) == []
    assert not (tmp_path / "empty-user-home").exists()
    out = capsys.readouterr().out
    assert "미리 보기" in out and "아무것도 바꾸지 않았습니다" in out


def test_an_installed_venvs_parent_is_the_home_when_the_marker_is_there(tmp_path, monkeypatch):
    """What the Windows shortcut relies on: a .lnk cannot set a variable."""
    install = tmp_path / "somewhere" / "rnd-orchestra-workshop"
    (install / ".venv").mkdir(parents=True)
    installer.write_record(install, [], "none")
    monkeypatch.delenv("WORKSHOP_HOME")
    monkeypatch.setattr(sys, "prefix", str(install / ".venv"))
    assert paths.home() == install


def test_an_install_whose_analysis_libraries_do_not_load_does_not_say_it_finished(app_home, monkeypatch, capsys):
    monkeypatch.setattr(installer, "make_icons", lambda *_a, **_k: (["icon"], ""))
    monkeypatch.setattr(installer, "warm_libraries", lambda *_a, **_k: (False, 0.1))
    assert installer.main(["--ai", "none"]) == 1
    out = capsys.readouterr().out
    assert "분석 부품을 불러오지 못했습니다" in out
    assert "설치를 마쳤습니다" not in out


def test_the_libraries_are_loaded_once_the_way_a_script_loads_them(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    ok, took = installer.warm_libraries(tmp_path / "app" / "cache" / "matplotlib")
    assert ok and took >= 0
    # matplotlib's first-import folder went into the app folder, not the home folder.
    assert list((tmp_path / "home").iterdir()) == []
    # Every library an analysis script may import is in the list.
    assert {m.split(".")[0] for m in installer.WARM_MODULES} >= {
        "numpy", "pandas", "scipy", "sklearn", "statsmodels", "lifelines", "matplotlib"}


# --- the Mac's two icons -------------------------------------------------------------


def test_a_mac_gets_its_icon_on_the_desktop_as_well(app_home, tmp_path):
    user = tmp_path / "user"
    (user / "Desktop").mkdir(parents=True)
    made, why = installer.make_icons(app_home, platform="darwin", user_home=user)
    assert why == ""
    assert made == [str(user / "Applications" / "rnd-orchestra-workshop.app"),
                    str(user / "Desktop" / "rnd-orchestra-workshop.app")]
    for item in made:
        launcher = Path(item) / "Contents" / "MacOS" / "launch"
        assert os.access(launcher, os.X_OK) and str(app_home) in launcher.read_text(encoding="utf-8")
        # A whole bundle, not a link: it carries its own icon.
        assert not Path(item).is_symlink() and (Path(item) / "Contents" / "Resources" / "icon.icns").is_file()
    assert installer.desktop_icon(made, user) == made[1]


def test_a_desktop_that_cannot_be_written_leaves_the_applications_icon(app_home, tmp_path, capsys):
    user = tmp_path / "user"
    user.mkdir()
    (user / "Desktop").write_text("not a folder", encoding="utf-8")  # what a refused folder looks like here
    made, why = installer.make_icons(app_home, platform="darwin", user_home=user)
    assert why == "" and made == [str(user / "Applications" / "rnd-orchestra-workshop.app")]
    assert "바탕화면에 아이콘을 만들지 못했습니다" in capsys.readouterr().out
    assert installer.desktop_icon(made, user) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's closing lines")
def test_the_mac_install_ends_on_the_desktop_icon_and_shows_it_in_finder(app_home, tmp_path, monkeypatch, capsys):
    desktop_app = str(Path.home() / "Desktop" / "rnd-orchestra-workshop.app")
    monkeypatch.setattr(installer, "make_icons", lambda *_a, **_k: (["/x/Applications/a.app", desktop_app], ""))
    monkeypatch.setattr(installer, "warm_libraries", lambda *_a, **_k: (True, 0.0))
    shown = []
    monkeypatch.setattr(installer, "reveal", lambda path: shown.append(path) or True)
    monkeypatch.delenv("WORKSHOP_NO_LAUNCH")
    assert installer.main(["--ai", "none"]) == 0
    out = capsys.readouterr().out
    assert "켜기: 바탕화면의 rnd-orchestra-workshop 을 엽니다." in out
    assert "홈 폴더 안" not in out and "「응용 프로그램」" not in out
    assert shown == [desktop_app] and "Finder 창에 그 아이콘을 보여 드렸습니다." in out
    # Both icons are in the record, so both are named for removing.
    assert installer.previous_icons(app_home) == ["/x/Applications/a.app", desktop_app]
    assert f"아이콘: {desktop_app}" in out


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's closing lines")
def test_no_finder_window_when_the_install_is_told_not_to_open_anything(app_home, monkeypatch, capsys):
    desktop_app = str(Path.home() / "Desktop" / "rnd-orchestra-workshop.app")
    monkeypatch.setattr(installer, "make_icons", lambda *_a, **_k: ([desktop_app], ""))
    monkeypatch.setattr(installer, "warm_libraries", lambda *_a, **_k: (True, 0.0))
    monkeypatch.setattr(installer, "reveal", lambda path: pytest.fail("a Finder window was opened"))
    assert installer.main(["--ai", "none"]) == 0
