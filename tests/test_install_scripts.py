"""install.sh and install.ps1, without installing anything.

The real thing -- an empty machine, the whole download -- is the `install`
job of `.github/workflows/ci.yml`, on a macOS and a Windows runner.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "install.sh"
PS1 = ROOT / "install.ps1"
REPO = "sanghyuk-e/rnd-orchestra-workshop"


def _tree(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


@pytest.mark.skipif(sys.platform != "darwin", reason="install.sh is the macOS installer")
def test_install_sh_dry_run_says_every_step_and_changes_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    done = subprocess.run(["/bin/bash", str(SH), "--dry-run"], env=env, capture_output=True,
                          text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert _tree(home) == [], "a dry run wrote into the home folder"
    out = done.stdout
    for step in ("[1/5]", "[2/5]", "[3/5]", "[4/5]", "[5/5]"):
        assert step in out
    assert str(home / "rnd-orchestra-workshop") in out
    assert "uv 0.13.13" in out
    assert f"https://github.com/{REPO}/archive/main.tar.gz" in out
    assert "studies" in out and "그대로 둡니다" in out
    assert "--frozen --no-dev" in out
    assert "workshop.installer" in out


@pytest.mark.skipif(sys.platform != "darwin", reason="install.sh is the macOS installer")
def test_install_sh_run_from_a_pipe_like_the_one_liner(tmp_path):
    """`curl ... | bash`: the script is standard input, not a file."""
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "WORKSHOP_DRY_RUN": "1", "WORKSHOP_REF": "abc123"}
    done = subprocess.run(["/bin/bash"], input=SH.read_text(encoding="utf-8"), env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert "archive/abc123.tar.gz" in done.stdout
    assert _tree(home) == []


@pytest.mark.skipif(sys.platform != "darwin", reason="install.sh is the macOS installer")
def test_install_sh_refuses_an_option_it_does_not_know(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    done = subprocess.run(["/bin/bash", str(SH), "--force"], env=env, capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 2 and _tree(home) == []


def test_install_sh_is_one_function_called_on_its_last_line():
    """A download cut off half way must run nothing."""
    text = SH.read_text(encoding="utf-8")
    assert "\r" not in text
    assert text.rstrip().endswith('main "$@"')
    body = text.split("main() {", 1)[1]
    assert body.count('\nmain "$@"') == 1
    top_level = [line for line in text.split("main() {", 1)[0].splitlines()
                 if line.strip() and not line.startswith("#")]
    assert top_level == ["set -euo pipefail"]


def test_install_sh_edits_no_shell_profile_and_needs_no_admin_or_node():
    text = SH.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in (".zshrc", ".zprofile", ".bash_profile", ".bashrc", "sudo ", "npm ", "brew ", "git clone",
                      "launchctl", "defaults write"):
        assert forbidden not in code, forbidden
    assert "UV_UNMANAGED_INSTALL" in code, "uv must be told not to touch the profile or PATH"
    assert 'export UV_PYTHON_INSTALL_DIR="$APP_HOME/python"' in code
    assert 'export UV_CACHE_DIR="$APP_HOME/cache"' in code
    assert "only-managed" in code, "never a python that happens to be on the machine"


def test_install_sh_never_removes_the_studies_folder():
    text = SH.read_text(encoding="utf-8")
    removed = re.findall(r"rm -rf ([^\n;]+)", text)
    assert removed, "the test no longer sees what is removed"
    assert 'local NEW="$APP_HOME/.app.new"' in text
    for target in removed:
        target = target.strip()
        assert target in ('"$NEW"', '"$APP_HOME/.app.old"'), f"only the staging copies of app/ are removed, not {target}"


#: What uv's own installer (astral.sh/uv/0.13.13/install.sh, `check_for_shadowed_bins`)
#: writes to stderr when another uv is earlier on the student's PATH -- with the
#: `tput` colour it uses on a terminal, and without.
SHADOW_LINES = (
    "WARN: The following commands are shadowed by other commands in your PATH: uv uvx",
    "\x1b[31mWARN\x1b(B\x1b[m: The following commands are shadowed by other commands in your PATH: uv uvx",
)
#: Lines the same installer may write that the student must still see.
KEPT_LINES = (
    "downloading uv 0.13.13 aarch64-apple-darwin",
    "WARN: something else entirely",
    "ERROR: could not find a release",
)


@pytest.mark.skipif(sys.platform == "win32", reason="runs the bash function")
def test_install_sh_drops_uvs_shadow_warning_and_nothing_else():
    """The app calls its own uv by full path, so "another uv is on your PATH"
    is about nothing it does -- and it frightens a student. That one line goes;
    every other line of uv's installer, a warning or an error, comes through."""
    text = SH.read_text(encoding="utf-8")
    found = re.search(r"^\s*(drop_shadow_note\(\) \{.*\})\s*$", text, flags=re.M)
    assert found, "install.sh has no drop_shadow_note"
    sample = "\n".join([KEPT_LINES[0], SHADOW_LINES[0], KEPT_LINES[1], SHADOW_LINES[1], KEPT_LINES[2]]) + "\n"
    done = subprocess.run(["/bin/bash", "-c", f"set -euo pipefail\n{found.group(1)}\ndrop_shadow_note"],
                          input=sample, capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""
    assert done.stderr.splitlines() == list(KEPT_LINES)
    # ...and with nothing left to say it is still a success, under `set -e`.
    quiet = subprocess.run(["/bin/bash", "-c", f"set -euo pipefail\n{found.group(1)}\ndrop_shadow_note"],
                           input=SHADOW_LINES[0] + "\n", capture_output=True, text=True, timeout=30, check=False)
    assert quiet.returncode == 0 and quiet.stderr == ""
    # It is what uv's installer's stderr goes through.
    assert re.search(r'/bin/sh >/dev/null 2>"\$uv_errs"', text)
    assert text.count('drop_shadow_note <"$uv_errs"') == 2, "both the success and the failure path"


def test_install_ps1_is_ascii_only():
    """PowerShell 5.1 reads a BOM-less file in the ANSI code page."""
    raw = PS1.read_bytes()
    bad = [(i, b) for i, b in enumerate(raw) if b > 0x7E or (b < 0x20 and b not in (0x0A, 0x0D, 0x09))]
    assert bad == [], f"non-ASCII byte at offset {bad[:1]}"
    assert not raw.startswith(b"\xef\xbb\xbf"), "a BOM would arrive as a character when piped to iex"


def test_install_ps1_changes_no_policy_and_no_user_path():
    text = PS1.read_text(encoding="ascii")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("Set-ExecutionPolicy", "SetEnvironmentVariable", "setx", "HKCU:", "HKLM:", "winget",
                      "npm ", "RunAs", "git clone"):
        assert forbidden not in code, forbidden
    assert "UV_UNMANAGED_INSTALL" in code
    assert "$env:UV_PYTHON_INSTALL_DIR = Join-Path $AppHome 'python'" in code
    assert "'only-managed'" in code
    assert "Tls12" in code, "5.1 on an older Windows 10 needs TLS 1.2 named"


def test_install_ps1_never_removes_the_studies_folder():
    text = PS1.read_text(encoding="ascii")
    removed = re.findall(r"Remove-Item -Recurse -Force (\S+)", text)
    assert removed
    for target in removed:
        assert target in ("$new", "$unpacked", "$old"), target
    assert "$new = Join-Path $AppHome '.app.new'" in text
    assert "$old = Join-Path $AppHome '.app.old'" in text
    assert "$unpacked = Join-Path $AppHome '.app.unpack'" in text


def test_both_scripts_agree_on_what_they_install():
    sh = SH.read_text(encoding="utf-8")
    ps1 = PS1.read_text(encoding="ascii")
    assert re.search(r'UV_VERSION="([\d.]+)"', sh).group(1) == re.search(r"\$UvVersion = '([\d.]+)'", ps1).group(1)
    assert f'REPO="{REPO}"' in sh and f"$Repo = '{REPO}'" in ps1
    for text in (sh, ps1):
        assert "--frozen --no-dev" in text
        assert "workshop.installer" in text
        assert "-m workshop --stop" in text, "an update stops the running app first"


def test_the_one_liners_in_the_readme_are_the_real_addresses():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"curl -fsSL https://raw.githubusercontent.com/{REPO}/main/install.sh | bash" in readme
    assert ('powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/'
            f'{REPO}/main/install.ps1 | iex"') in readme


def _powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(_powershell() is None, reason="no PowerShell on this machine")
def test_install_ps1_dry_run_says_every_step_and_changes_nothing(tmp_path):
    home = tmp_path / "apphome"
    env = {**os.environ, "WORKSHOP_DRY_RUN": "1", "WORKSHOP_HOME": str(home), "WORKSHOP_REF": "abc123"}
    done = subprocess.run([_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1)],
                          env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not home.exists(), "a dry run created the app folder"
    for step in ("[1/5]", "[2/5]", "[3/5]", "[4/5]", "[5/5]"):
        assert step in done.stdout
    assert "archive/abc123.zip" in done.stdout
    assert "uv 0.13.13" in done.stdout


@pytest.mark.skipif(_powershell() is None, reason="no PowerShell on this machine")
def test_install_ps1_piped_to_iex_like_the_one_liner(tmp_path):
    """`irm ... | iex`: the script is a string, not a file."""
    home = tmp_path / "apphome"
    env = {**os.environ, "WORKSHOP_DRY_RUN": "1", "WORKSHOP_HOME": str(home)}
    command = f"Get-Content -Raw -LiteralPath '{PS1}' | Invoke-Expression"
    done = subprocess.run([_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                          env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "[5/5]" in done.stdout and not home.exists()
