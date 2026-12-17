"""The second half of an install: the AI program, the icon, the record.

``install.sh`` and ``install.ps1`` do only what cannot be done in python --
fetch uv, fetch this repository, run ``uv sync`` -- and then run this module
with the interpreter they have just made. Everything a student is *asked* or
*told* is here, in one language-neutral place that the tests can run on both
operating systems.

What it will not do: need an administrator, need Node, edit a shell profile,
or edit the user's PATH. Two consequences worth knowing:

* **Codex is downloaded as its official package**, checksum verified, into
  this app's own folder -- not installed with its official script. That script
  appends to ``~/.zprofile`` and, on Windows, rewrites the user's ``Path``
  (read 2026-12: ``add_to_path`` and ``SetEnvironmentVariable("Path", ...,
  "User")``), with no switch to turn either off. A Codex that is already on the
  machine is used as it is and nothing is downloaded.
* **Claude Code is installed with its official script**, which puts it in
  ``~/.local/bin`` and, by its documentation, reports a missing PATH entry
  rather than adding one.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import platform as platform_module
import plistlib
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import APP_ID, APP_TITLE, cli_find, paths, procs, version

#: The Codex release a fresh install gets. Pinned, so that every student in a
#: room has the same one and a release on the morning of the class changes
#: nothing.
CODEX_VERSION = "0.174.0"
CODEX_RELEASES = "https://github.com/openai/codex/releases/download"
CODEX_SUMS = "codex-package_SHA256SUMS"

CLAUDE_INSTALL_SH = "https://claude.ai/install.sh"
CLAUDE_INSTALL_PS1 = "https://claude.ai/install.ps1"

AI_CHOICES = ("codex", "claude", "both", "none")

BUNDLE_ID = "org.rnd-orchestra.workshop"
ICON_NAME = APP_ID  # the .app and the .lnk carry the same name as the folder


def say(text: str = "") -> None:
    print(text, flush=True)


# --- which AI -----------------------------------------------------------------


def tools_for(choice: str) -> list[str]:
    return {"codex": ["codex"], "claude": ["claude"], "both": ["codex", "claude"], "none": []}[choice]


def ask_ai(read: Callable[[str], str] = input) -> str:
    say("실습에 사용할 AI 를 골라 주십시오.")
    say("  1) Codex        — ChatGPT 계정으로 사용합니다 (무료 계정도 됩니다)")
    say("  2) Claude Code  — Claude Pro 이상 요금제 계정으로 사용합니다")
    say("  3) 둘 다")
    say("  4) 지금은 설치하지 않음")
    table = {"1": "codex", "2": "claude", "3": "both", "4": "none", "": "codex"}
    for _ in range(3):
        try:
            answer = read("번호를 입력하고 Enter 를 눌러 주십시오 [1]: ").strip()
        except EOFError:
            return "none"
        if answer in table:
            return table[answer]
        say("1, 2, 3, 4 중 하나를 입력해 주십시오.")
    return "none"


def choose_ai(flag: str | None, env: dict[str, str], interactive: bool,
              read: Callable[[str], str] = input) -> str:
    """The flag, else ``WORKSHOP_AI``, else a question -- and never a hang.

    With nobody to ask (a pipe, a CI runner) the answer is "none": the app
    still installs, and the page says which program is missing.
    """
    named = (flag or env.get("WORKSHOP_AI") or "").strip().lower()
    if named:
        if named not in AI_CHOICES:
            raise SystemExit(f"WORKSHOP_AI 는 {', '.join(AI_CHOICES)} 중 하나여야 합니다: {named}")
        return named
    if not interactive:
        return "none"
    return ask_ai(read)


# --- Codex: the official package, into our own folder --------------------------


def codex_target(system: str | None = None, machine: str | None = None) -> str:
    """The release's name for this machine."""
    system = (system or platform_module.system()).lower()
    machine = (machine or platform_module.machine()).lower()
    arm = machine in ("arm64", "aarch64")
    if system == "darwin":
        return "aarch64-apple-darwin" if arm else "x86_64-apple-darwin"
    if system == "windows":
        return "aarch64-pc-windows-msvc" if arm else "x86_64-pc-windows-msvc"
    raise RuntimeError(f"지원하지 않는 운영체제입니다: {system}")


def expected_digest(sums_text: str, asset: str) -> str | None:
    """The SHA-256 the release publishes for ``asset``."""
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset and len(parts[0]) == 64:
            return parts[0].lower()
    return None


def download(url: str, dest: Path, progress: Callable[[int, int], None] | None = None) -> int:
    """Fetch ``url`` into ``dest``. Returns the number of bytes."""
    request = urllib.request.Request(url, headers={"User-Agent": "workshop-installer"})
    done = 0
    with urllib.request.urlopen(request, timeout=60) as reply, open(dest, "wb") as out:  # noqa: S310
        total = int(reply.headers.get("Content-Length") or 0)
        while True:
            chunk = reply.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return done


def _progress_printer() -> Callable[[int, int], None]:
    shown = {"tenth": -1}

    def show(done: int, total: int) -> None:
        if total <= 0:
            return
        tenth = done * 10 // total
        if tenth != shown["tenth"]:
            shown["tenth"] = tenth
            say(f"    {tenth * 10:3d}%  ({done // (1 << 20)} / {total // (1 << 20)} MB)")

    return show


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install_codex(
    app_home: Path,
    *,
    release: str = CODEX_VERSION,
    base_url: str = CODEX_RELEASES,
    target: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Put Codex ``release`` under ``<app home>/tools/codex/<release>/``.

    The archive is only unpacked once its SHA-256 matches the one the release
    publishes, and it is unpacked into a staging folder that is renamed at the
    end -- so a download that was cut off leaves nothing a later start could
    mistake for a program.
    """
    target = target or codex_target()
    asset = f"codex-package-{target}.tar.gz"
    root = paths.tools_dir(app_home) / "codex"
    final = root / release
    exe = final / "bin" / ("codex.exe" if "windows" in target else "codex")
    if exe.is_file():
        return exe
    root.mkdir(parents=True, exist_ok=True)
    stage = root / f".{release}.partial"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    archive = root / f".{asset}.download"
    try:
        sums = stage / CODEX_SUMS
        download(f"{base_url}/rust-v{release}/{CODEX_SUMS}", sums)
        wanted = expected_digest(sums.read_text(encoding="utf-8", errors="replace"), asset)
        if not wanted:
            raise RuntimeError(f"{CODEX_SUMS} 에 {asset} 의 확인값이 없습니다.")
        sums.unlink()
        download(f"{base_url}/rust-v{release}/{asset}", archive, progress)
        got = sha256_of(archive)
        if got != wanted:
            raise RuntimeError("받은 Codex 파일의 확인값이 공식 값과 다릅니다. 설치하지 않았습니다.")
        with tarfile.open(archive, "r:gz") as tar:
            # "data": no absolute paths, no `..`, no links out of the folder,
            # no device files.
            tar.extractall(stage, filter="data")
        staged_exe = stage / "bin" / exe.name
        if not staged_exe.is_file():
            raise RuntimeError("받은 Codex 꾸러미에 실행 파일이 없습니다.")
        if os.name != "nt":
            for name in ("bin/codex", "bin/codex-code-mode-host", "bin/codex-exec-server", "codex-path/rg"):
                item = stage / name
                if item.is_file():
                    item.chmod(item.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        shutil.rmtree(final, ignore_errors=True)
        stage.rename(final)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        with contextlib.suppress(OSError):
            archive.unlink()
    return exe


# --- Claude Code: its own installer ---------------------------------------------


def claude_install_argv(platform: str = sys.platform) -> list[str]:
    if platform == "win32":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                f"irm {CLAUDE_INSTALL_PS1} | iex"]
    return ["/bin/bash", "-c", f"/usr/bin/curl -fsSL {CLAUDE_INSTALL_SH} | /bin/bash"]


def install_claude(user_home: Path | None = None, platform: str = sys.platform) -> int:
    """Run Claude Code's official installer. Returns its exit code.

    Its target folder goes on the child's PATH first, so the installer has no
    "not on your PATH" note to print about a PATH this app never uses.
    """
    user_home = user_home or Path.home()
    env = cli_find.child_env(user_home / ".local" / "bin" / "claude", platform=platform)
    try:
        done = subprocess.run(claude_install_argv(platform), env=env, stdin=subprocess.DEVNULL,
                              check=False, timeout=15 * 60)
    except (OSError, subprocess.SubprocessError) as exc:
        say(f"    Claude Code 설치 프로그램을 실행하지 못했습니다: {exc}")
        return 1
    return done.returncode


def ensure_tool(tool: str, app_home: Path, *, dry_run: bool = False) -> str:
    """Find ``tool`` or install it. Returns one line for the summary."""
    label = cli_find.LABELS[tool]
    found = cli_find.find(tool, app_home=app_home)
    if found is not None:
        ver = cli_find.tool_version(found.path) or "버전 확인 못 함"
        say(f"  {label}: 이미 설치되어 있습니다 ({ver}). 그대로 사용합니다.")
        return f"{label} {ver} (이미 있던 것)"
    if dry_run:
        say(f"  {label}: 설치합니다 (지금은 미리 보기라 받지 않습니다).")
        return f"{label} (미리 보기)"
    started = time.monotonic()
    try:
        if tool == "codex":
            say(f"  {label} {CODEX_VERSION} 을(를) 받습니다. 약 170~200 MB 입니다.")
            install_codex(app_home, progress=_progress_printer())
        else:
            say(f"  {label} 을(를) 공식 설치 프로그램으로 설치합니다.")
            code = install_claude()
            if code != 0:
                raise RuntimeError(f"공식 설치 프로그램이 {code} 로 끝났습니다.")
    except Exception as exc:  # the app is still usable; the page says what is missing
        say(f"  {label}: 설치하지 못했습니다 — {exc}")
        say("    앱은 그대로 설치됩니다. 설치 명령을 다시 실행하면 이 단계만 다시 시도합니다.")
        return f"{label} 설치 실패"
    found = cli_find.find(tool, app_home=app_home)
    took = time.monotonic() - started
    say(f"[time] cli_{tool} {took:.1f}s")
    if found is None:
        say(f"  {label}: 설치는 끝났지만 프로그램을 찾지 못했습니다. 앱 화면의 「자세히」에서 위치를 지정할 수 있습니다.")
        return f"{label} 설치 뒤 찾지 못함"
    ver = cli_find.tool_version(found.path) or "버전 확인 못 함"
    say(f"  {label}: 설치했습니다 ({ver}).")
    return f"{label} {ver}"


# --- the analysis libraries, loaded once ------------------------------------------

#: What an analysis script imports, loaded once at the end of an install.
#: Measured on a Mac, in a fresh install: the first import of these took 27.5 s
#: and the second 2.1 s -- the system looks at every new binary the first time
#: it is loaded. Paid by a student's first script, that is a quarter of its
#: 120 seconds; paid here, nobody waits on it in class.
WARM_MODULES = ("numpy", "pandas", "scipy.stats", "sklearn.linear_model", "sklearn.metrics",
                "sklearn.model_selection", "statsmodels.api", "lifelines", "matplotlib.pyplot")


def warm_libraries(scratch: Path, python: str | Path | None = None) -> tuple[bool, float]:
    """Import `WARM_MODULES` once in a child. Returns whether it worked and how long it took.

    matplotlib writes a settings folder on its first import, by default in the
    home folder (``~/.matplotlib``): ``scratch`` -- inside the app folder --
    takes it instead, so the install still leaves nothing outside its folder.
    """
    started = time.monotonic()
    code = "import matplotlib; matplotlib.use('Agg')\n" + "".join(f"import {m}\n" for m in WARM_MODULES)
    scratch.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "MPLCONFIGDIR": str(scratch), "MPLBACKEND": "Agg"}
    try:
        done = subprocess.run([str(python or sys.executable), "-B", "-c", code], stdin=subprocess.DEVNULL, env=env,
                              capture_output=True, check=False, timeout=15 * 60)
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return ok, round(time.monotonic() - started, 1)


# --- the icon -------------------------------------------------------------------


def assets_dir() -> Path:
    return Path(__file__).resolve().parent / "assets"


def launch_script(app_home: Path) -> str:
    """The ``.app``'s executable: a ``/bin/sh`` script, and why it is one.

    Finder runs it directly -- no Terminal window, no interactive shell -- so
    nothing in a student's ``.zshrc`` is read, and the one-key question a shell
    framework asks at start-up cannot swallow the command (which is what broke
    the research edition's launcher). It starts the server in the background
    and ends; the server opens the browser.
    """
    quoted = "'" + str(app_home).replace("'", "'\\''") + "'"
    return f"""#!/bin/sh
# {APP_ID}: written by the installer. Started by Finder, not by a terminal.
APP_HOME={quoted}
PY="$APP_HOME/.venv/bin/python"
/bin/mkdir -p "$APP_HOME/logs"
if [ ! -x "$PY" ]; then
  /usr/bin/osascript -e 'display dialog "앱을 찾지 못했습니다. 설치 명령을 다시 실행해 주십시오." buttons {{"확인"}} default button 1 with title "{APP_TITLE}"' >/dev/null 2>&1
  exit 1
fi
cd "$APP_HOME" || exit 1
WORKSHOP_HOME="$APP_HOME" PYTHONUTF8=1 PYTHONIOENCODING=utf-8 \\
  /usr/bin/nohup "$PY" -m workshop >>"$APP_HOME/logs/launch.log" 2>&1 </dev/null &
exit 0
"""


def make_mac_app(app_home: Path, dest_dir: Path) -> Path:
    """Write ``<dest_dir>/rnd-orchestra-workshop.app``. Replaces an older one."""
    bundle = dest_dir / f"{ICON_NAME}.app"
    contents = bundle / "Contents"
    shutil.rmtree(bundle, ignore_errors=True)
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    launcher = contents / "MacOS" / "launch"
    launcher.write_text(launch_script(app_home), encoding="utf-8", newline="\n")
    launcher.chmod(0o755)
    icon = assets_dir() / "icon.icns"
    if icon.is_file():
        shutil.copyfile(icon, contents / "Resources" / "icon.icns")
    info = {
        "CFBundleName": ICON_NAME,
        "CFBundleDisplayName": APP_TITLE,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "launch",
        "CFBundleIconFile": "icon",
        "CFBundlePackageType": "APPL",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version(),
        "CFBundleVersion": version(),
        "LSMinimumSystemVersion": "11.0",
        # The script ends at once and the server is a background process: an
        # icon that bounces in the Dock and then vanishes would look like a
        # crash.
        "LSUIElement": True,
    }
    with open(contents / "Info.plist", "wb") as handle:
        plistlib.dump(info, handle)
    (contents / "PkgInfo").write_text("APPL????", encoding="ascii")
    return bundle


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


#: C# for the shortcut, compiled by PowerShell's Add-Type. `IShellLinkW` is
#: the Unicode interface; the scripting object everybody reaches for first
#: (`WScript.Shell`) converts every path to the machine's ANSI code page and
#: fails -- "Value does not fall within the expected range" -- on a path it
#: cannot spell there. Measured on an English Windows runner with the app
#: under a folder named in Korean: no shortcut, so no way in.
_SHELL_LINK_CS = r"""
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
public static class WorkshopLink {
  [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
  class ShellLink {}
  [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
  interface IShellLinkW {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int cch, IntPtr pfd, int flags);
    void GetIDList(out IntPtr ppidl);
    void SetIDList(IntPtr pidl);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int cch);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int cch);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int cch);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
    void GetHotkey(out short hotkey);
    void SetHotkey(short hotkey);
    void GetShowCmd(out int show);
    void SetShowCmd(int show);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder icon, int cch, out int index);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string icon, int index);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string rel, int reserved);
    void Resolve(IntPtr hwnd, int flags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
  }
  public static void Write(string link, string target, string args, string dir, string icon, string desc) {
    IShellLinkW shortcut = (IShellLinkW)new ShellLink();
    shortcut.SetPath(target);
    shortcut.SetArguments(args);
    shortcut.SetWorkingDirectory(dir);
    shortcut.SetIconLocation(icon, 0);
    shortcut.SetDescription(desc);
    ((IPersistFile)shortcut).Save(link, true);
  }
}
"""


def windows_shortcut_script(app_home: Path) -> str:
    """PowerShell that writes the desktop and Start-menu shortcuts.

    The target is ``pythonw.exe``, which opens no console window. The desktop
    is *asked for*: on a machine signed into a Microsoft account it is usually
    inside OneDrive, not ``%USERPROFILE%\\Desktop``. The link is written
    through ``IShellLinkW`` so that a home folder named in Korean works
    whatever the machine's code page; ``WScript.Shell`` is only the fallback
    for a machine that will not compile the few lines of C#.
    """
    target = paths.venv_python(app_home, "win32", windowed=True)
    icon = app_home / "app" / "src" / "workshop" / "assets" / "icon.ico"
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
        f"$target = {_ps_quote(str(target))}",
        "$arguments = '-m workshop'",
        f"$folder = {_ps_quote(str(app_home))}",
        f"$icon = {_ps_quote(str(icon))}",
        "$description = 'RnD Orchestra workshop'",
        "$unicode = $true",
        "try { Add-Type -TypeDefinition @'" + _SHELL_LINK_CS + "'@ } catch { $unicode = $false }",
        "try {",
        "  foreach ($place in @('Desktop','Programs')) {",
        "    $dir = [Environment]::GetFolderPath($place)",
        "    if (-not $dir) { throw ('no ' + $place + ' folder') }",
        "    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }",
        f"    $link = Join-Path $dir {_ps_quote(ICON_NAME + '.lnk')}",
        "    if ($unicode) {",
        "      [WorkshopLink]::Write($link, $target, $arguments, $folder, $icon, $description)",
        "    } else {",
        "      $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)",
        "      $s.TargetPath = $target",
        "      $s.Arguments = $arguments",
        "      $s.WorkingDirectory = $folder",
        "      $s.IconLocation = ($icon + ',0')",
        "      $s.Description = $description",
        "      $s.Save()",
        "    }",
        "    if (-not (Test-Path -LiteralPath $link)) { throw ('not written: ' + $link) }",
        "    Write-Output ('LINK=' + $link)",
        "  }",
        "} catch { Write-Output ('ERR=' + $_.Exception.Message); exit 1 }",
        "",
    ])


def make_windows_shortcuts(app_home: Path) -> tuple[list[str], str]:  # pragma: no cover - runs on Windows
    # A file rather than `-Command`: the script holds C# with quotes of its
    # own. With a byte-order mark, which is what makes Windows PowerShell 5.1
    # read it as UTF-8 -- the paths in it may be Korean.
    script = paths.state_dir(app_home) / "make-shortcuts.ps1"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(windows_shortcut_script(app_home), encoding="utf-8-sig", newline="\r\n")
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True, check=False, timeout=120, **procs.TEXT_IO,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], str(exc)
    finally:
        with contextlib.suppress(OSError):
            script.unlink()
    links = [line[5:].strip() for line in done.stdout.splitlines() if line.startswith("LINK=")]
    errors = [line[4:].strip() for line in done.stdout.splitlines() if line.startswith("ERR=")]
    if done.returncode != 0 or not links:
        return [], "; ".join(errors) or done.stderr.strip() or f"powershell ended with {done.returncode}"
    return links, ""


def make_icons(app_home: Path, platform: str = sys.platform, user_home: Path | None = None) -> tuple[list[str], str]:
    """The way in. Returns the paths made, and why not when there are none.

    On a Mac, two copies of the same small bundle: ``~/Applications`` (where
    Spotlight and Launchpad look) and the **desktop**, which is where a student
    looks. Finder's sidebar 「응용 프로그램」 is ``/Applications``, not the one
    in the home folder, and a student told to open the latter did not find it.
    The desktop copy is a whole bundle rather than a link, so it carries its
    icon without an arrow on it. A desktop that cannot be written to (the
    system asks the student first, and they may say no) leaves the other one.
    """
    user_home = user_home or Path.home()
    if platform == "darwin":
        dest = user_home / "Applications"
        dest.mkdir(parents=True, exist_ok=True)
        made = [str(make_mac_app(app_home, dest))]
        try:
            desktop = user_home / "Desktop"
            desktop.mkdir(exist_ok=True)
            made.append(str(make_mac_app(app_home, desktop)))
        except OSError as exc:
            say(f"  바탕화면에 아이콘을 만들지 못했습니다({exc.strerror or exc}). 응용 프로그램 폴더의 것을 씁니다.")
        return made, ""
    if platform == "win32":  # pragma: no cover - runs on Windows
        return make_windows_shortcuts(app_home)
    return [], "이 운영체제에서는 아이콘을 만들지 않습니다."


# --- the record -----------------------------------------------------------------


def desktop_icon(icons: list[str], user_home: Path | None = None) -> str | None:
    """The icon made on the desktop, when there is one."""
    desktop = (user_home or Path.home()) / "Desktop"
    return next((item for item in icons if Path(item).parent == desktop), None)


def reveal(path: str) -> bool:  # pragma: no cover - opens a Finder window
    """Open a Finder window with ``path`` selected."""
    try:
        return subprocess.run(["/usr/bin/open", "-R", path], stdin=subprocess.DEVNULL, capture_output=True,
                              check=False, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def write_record(app_home: Path, icons: list[str], ai: str) -> None:
    """``.workshop-home``: marks the folder as an install, and remembers the icons.

    The page reads it to tell a student exactly what to delete.
    """
    record = {
        "app": APP_ID,
        "version": version(),
        "installed_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "icons": icons,
        "ai": ai,
    }
    path = app_home / paths.HOME_MARKER
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def previous_icons(app_home: Path) -> list[str]:
    try:
        data = json.loads((app_home / paths.HOME_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    icons = data.get("icons") if isinstance(data, dict) else None
    return [item for item in icons or [] if isinstance(item, str)]


def main(argv: list[str] | None = None) -> int:
    procs.utf8_stdio()
    parser = argparse.ArgumentParser(prog="python -m workshop.installer")
    parser.add_argument("--ai", choices=AI_CHOICES, help="which AI program to install")
    parser.add_argument("--dry-run", action="store_true", help="say what would happen; change nothing")
    parser.add_argument("--no-icons", action="store_true")
    args = parser.parse_args(argv)

    app_home = paths.home()
    interactive = bool(sys.stdin and sys.stdin.isatty())
    choice = choose_ai(args.ai, dict(os.environ), interactive)

    say()
    say("AI 프로그램을 확인합니다.")
    summary = [ensure_tool(tool, app_home, dry_run=args.dry_run) for tool in tools_for(choice)]
    if not summary:
        say("  지금은 설치하지 않습니다. 설치 명령을 다시 실행하면 고를 수 있습니다.")

    warm_ok = True
    if not args.dry_run:
        say("분석 부품을 한 번 불러 둡니다. 첫 연구가 이 시간을 기다리지 않게 합니다.")
        warm_ok, took = warm_libraries(app_home / "cache" / "matplotlib")
        say(f"[time] warm {took}s")

    icons: list[str] = previous_icons(app_home)
    icon_problem = ""
    if args.dry_run:
        say("아이콘을 만듭니다 (지금은 미리 보기라 만들지 않습니다).")
    elif not args.no_icons:
        say("아이콘을 만듭니다.")
        made, why = make_icons(app_home)
        if made:
            icons = made
            for item in made:
                say(f"  {item}")
        else:
            icon_problem = why or "알 수 없는 까닭"
            say(f"  아이콘을 만들지 못했습니다: {icon_problem}")
    if not args.dry_run:
        app_home.mkdir(parents=True, exist_ok=True)
        paths.studies_dir(app_home).mkdir(exist_ok=True)
        write_record(app_home, icons, choice)

    say()
    if not warm_ok:
        # An analysis script imports these; without them no study can run.
        say("앱은 설치했지만 분석 부품을 불러오지 못했습니다. 설치 명령을 다시 실행해 주십시오.")
        return 1
    if icon_problem:
        # Without an icon a student has no way in, and "설치를 마쳤습니다" over
        # that would send them looking for something that is not there.
        say("앱은 설치했지만 아이콘을 만들지 못했습니다. 이 화면을 진행자에게 보여 주십시오.")
        say(f"  아이콘 없이 켜기: {paths.venv_python(app_home, sys.platform, windowed=True)} -m workshop")
        return 1
    say("설치를 마쳤습니다." if not args.dry_run else "미리 보기를 마쳤습니다. 아무것도 바꾸지 않았습니다.")
    if sys.platform == "darwin":
        on_desktop = desktop_icon(icons)
        if on_desktop:
            say(f"  켜기: 바탕화면의 {ICON_NAME} 을 엽니다.")
            # Shown rather than described: a Finder window with the icon
            # selected. Not when the install was told not to open anything.
            if not args.dry_run and not os.environ.get("WORKSHOP_NO_LAUNCH") and reveal(on_desktop):
                say("  Finder 창에 그 아이콘을 보여 드렸습니다.")
        else:
            say(f"  켜기: Spotlight(⌘ + 스페이스)에 {ICON_NAME} 을 적어 찾고 엽니다.")
    elif sys.platform == "win32":
        say(f"  켜기: 바탕 화면이나 시작 메뉴의 {ICON_NAME} 을 엽니다.")
    say("  끄기: 화면 오른쪽 위의 「끄기」를 누릅니다.")
    say(f"  지우기: 앱 폴더({app_home})와 아이콘을 지웁니다.")
    for item in icons:
        say(f"    아이콘: {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
