"""Finding the two AI command-line programs, and reading whether they are logged in.

`known_bin_dirs` grew out of rnd-orchestra `scripts/setup.py` (`known_bin_dirs`,
`_user_path_entries`) @ 2a489fc. There it completes an install; here it is the
*only* lookup, because this app is started from an icon and an icon-started
program does not get the PATH a terminal has -- on macOS it gets
``/usr/bin:/bin:/usr/sbin:/sbin`` and nothing a shell profile added.

Three rules:

* **A program is found by looking for the file**, in the folders its own
  installers are known to write into, and it is always run by its full path.
* **A child gets an environment built by allow-list**: that program's folder,
  the system's own default PATH, and a short list of names. No API key can
  reach a child because no key is ever put in -- the subscription login the
  student did in the program itself is the only credential there is.
* **The app never reads a credential.** It asks the program (`codex login
  status`, `claude auth status`) and keeps the answer's shape only: logged in
  or not, by which method, on which plan. No e-mail address, no token.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import procs

TOOLS = ("codex", "claude")

#: What the page calls each program.
LABELS = {"codex": "Codex", "claude": "Claude Code"}

#: Whose account each one signs in with.
ACCOUNTS = {"codex": "ChatGPT 계정", "claude": "Claude 계정 (Pro 이상)"}

QUERY_TIMEOUT_S = 15.0


# --- where to look ----------------------------------------------------------


def suffixes(platform: str = sys.platform) -> tuple[str, ...]:
    """The file endings a program may have on this platform.

    Windows will not run an extensionless file, and npm leaves exactly such a
    placeholder beside the real ``codex.cmd`` -- so only real endings count
    there, ``.exe`` before a ``.cmd`` shim.
    """
    return (".exe", ".cmd", ".bat") if platform == "win32" else ("",)


def system_path(platform: str = sys.platform, env: Mapping[str, str] | None = None) -> list[str]:
    """The PATH the operating system itself would give a program."""
    if platform == "win32":
        env = os.environ if env is None else env
        root = env.get("SystemRoot") or env.get("SYSTEMROOT") or r"C:\Windows"
        return [
            str(Path(root) / "System32"),
            str(Path(root)),
            str(Path(root) / "System32" / "Wbem"),
            str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0"),
        ]
    return ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def user_path_entries() -> list[str]:  # pragma: no cover - runs on Windows
    """The user's own ``Path`` on Windows, read out of the registry.

    Read, never written. An installer the student ran earlier put its folder
    there; a program started from an icon may or may not have inherited it.
    """
    if sys.platform != "win32":
        return []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, "Path")
    except OSError:
        return []
    expanded = os.path.expandvars(str(value))
    return [part.strip() for part in expanded.split(";") if part.strip()]


def _version_key(name: str) -> tuple:
    return tuple(int(part) if part.isdigit() else -1 for part in re.split(r"[.\-]", name))


def app_tool_dirs(app_home: Path | None) -> list[Path]:
    """``<app home>/tools/<tool>/<version>/bin``, newest version first.

    Where the installer puts a Codex it downloaded itself.
    """
    if app_home is None:
        return []
    out: list[Path] = []
    for tool in TOOLS:
        base = Path(app_home) / "tools" / tool
        try:
            versions = [child for child in base.iterdir() if child.is_dir()]
        except OSError:
            continue
        for version in sorted(versions, key=lambda child: _version_key(child.name), reverse=True):
            out.append(version / "bin")
    return out


def known_bin_dirs(
    platform: str = sys.platform,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    app_home: Path | None = None,
    user_path: Callable[[], list[str]] | None = None,
) -> list[Path]:
    """Every folder one of the two programs is known to be installed into.

    Deliberately a short list of places their own installers write to -- this
    is finding a program the student installed, not a search of the disk. A
    program anywhere else is named by hand on the page.
    """
    home = Path.home() if home is None else Path(home)
    env = os.environ if env is None else env
    dirs: list[Path] = list(app_tool_dirs(app_home))
    dirs.append(home / ".local" / "bin")  # both vendors' own installers
    if platform == "win32":
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        roaming = Path(env.get("APPDATA") or home / "AppData" / "Roaming")
        dirs += [
            local / "Programs" / "OpenAI" / "Codex" / "bin",  # Codex's own installer
            local / "Microsoft" / "WinGet" / "Links",  # winget
            roaming / "npm",  # npm install -g
        ]
        entries = (user_path or user_path_entries)()
        dirs += [Path(part) for part in entries]
    else:
        dirs += [
            Path("/opt/homebrew/bin"),  # Homebrew on Apple silicon
            Path("/usr/local/bin"),  # Homebrew on Intel, and npm's default prefix
        ]
        nvm = home / ".nvm" / "versions" / "node"
        try:
            nodes = sorted(
                (child for child in nvm.iterdir() if child.is_dir()),
                key=lambda child: _version_key(child.name.lstrip("v")),
                reverse=True,
            )
        except OSError:
            nodes = []
        dirs += [node / "bin" for node in nodes]
    out: list[Path] = []
    for path in dirs:
        if path not in out:
            out.append(path)
    return out


@dataclass(frozen=True)
class Found:
    tool: str
    path: Path
    #: "manual" when the student typed the path, else "known".
    source: str


def _is_program(path: Path, platform: str) -> bool:
    if not path.is_file():
        return False
    if platform == "win32":
        return path.suffix.lower() in suffixes(platform)
    return os.access(path, os.X_OK)


def find(
    tool: str,
    *,
    platform: str = sys.platform,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    app_home: Path | None = None,
    manual: str | os.PathLike | None = None,
    user_path: Callable[[], list[str]] | None = None,
) -> Found | None:
    """``tool`` as a full path, or None. PATH is never consulted."""
    if tool not in TOOLS:
        raise ValueError(f"unknown tool: {tool}")
    if manual:
        typed = Path(manual).expanduser()
        if _is_program(typed, platform):
            return Found(tool, typed, "manual")
    for folder in known_bin_dirs(platform, home, env, app_home, user_path):
        for suffix in suffixes(platform):
            candidate = folder / f"{tool}{suffix}"
            if _is_program(candidate, platform):
                return Found(tool, candidate, "known")
    return None


def manual_path_problem(tool: str, typed: str, platform: str = sys.platform) -> str | None:
    """Why a hand-typed path cannot be used, in the student's words, or None."""
    if not typed.strip():
        return "경로를 입력해 주십시오."
    path = Path(typed.strip()).expanduser()
    if not path.is_absolute():
        return "전체 경로를 입력해 주십시오."
    if not path.exists():
        return "그 경로에 파일이 없습니다."
    if not path.is_file():
        return "폴더가 아니라 프로그램 파일의 경로를 입력해 주십시오."
    stem = path.stem if platform == "win32" else path.name
    if stem.lower() != tool:
        return f"파일 이름이 {tool} 이어야 합니다."
    if not _is_program(path, platform):
        return "실행할 수 있는 파일이 아닙니다."
    return None


# --- the child's environment -------------------------------------------------

#: Names a child may inherit, compared upper-case (Windows names are
#: case-insensitive). Everything else in this process's environment stays here.
_INHERIT = {
    # who and where
    "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR",
    # Windows cannot start a program without these
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "ALLUSERSPROFILE", "PUBLIC", "TEMP", "TMP", "OS",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    # where each program keeps its own settings, when the student moved them
    "CODEX_HOME", "CLAUDE_CONFIG_DIR",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
    # a school network's proxy and its certificate
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
}

#: The second lock: a name that looks like a credential is dropped even if a
#: later edit adds it to the list above.
_CREDENTIAL = re.compile(r"(API_?KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)


def child_env(
    tool_path: str | os.PathLike | None = None,
    *,
    platform: str = sys.platform,
    env: Mapping[str, str] | None = None,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The whole environment of a child: an allow-list, and a PATH we built.

    PATH is the program's own folder followed by the system default -- not the
    PATH this process happened to be started with.
    """
    env = os.environ if env is None else env
    out = {
        key: value
        for key, value in env.items()
        if key.upper() in _INHERIT and not _CREDENTIAL.search(key)
    }
    path = list(system_path(platform, env))
    if tool_path is not None:
        folder = str(Path(tool_path).parent)
        path = [folder, *[part for part in path if part != folder]]
        if platform == "win32" and Path(tool_path).suffix.lower() in (".cmd", ".bat"):
            # An npm shim runs `node`, which a system-wide Node keeps here.
            for base in (out.get("ProgramFiles") or out.get("PROGRAMFILES"), r"C:\Program Files"):
                node = Path(base) / "nodejs" if base else None
                if node and str(node) not in path and (node / "node.exe").is_file():
                    path.append(str(node))
    out["PATH"] = (";" if platform == "win32" else ":").join(path)
    if extra:
        for key, value in extra.items():
            if not _CREDENTIAL.search(key):
                out[key] = value
    return out


# --- asking the program -------------------------------------------------------

Runner = Callable[[list[str], dict[str, str]], tuple[int | None, str, str]]


def run_quiet(argv: list[str], env: dict[str, str], timeout: float = QUERY_TIMEOUT_S) -> tuple[int | None, str, str]:
    """Run ``argv`` and return ``(exit code, stdout, stderr)``; code None when it could not run."""
    try:
        done = subprocess.run(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
            **procs.TEXT_IO,
            **procs.child_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", f"{type(exc).__name__}: {exc}"
    return done.returncode, done.stdout or "", done.stderr or ""


_VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-.][0-9A-Za-z.]+)?")


def parse_version(text: str) -> str | None:
    """``codex-cli 0.154.0`` and ``2.1.333 (Claude Code)`` -> the number."""
    match = _VERSION.search(text or "")
    return match.group(0) if match else None


@dataclass(frozen=True)
class Login:
    """What a program said about its own login. Never an address, never a token."""

    #: "ok" (a subscription login this app can use), "out", "other" (logged in
    #: some other way -- an API key, a token) or "unknown" (could not be asked).
    state: str
    #: A few words for the page.
    text: str
    #: The plan's name when the program reports one ("pro", "max").
    plan: str = ""

    @property
    def usable(self) -> bool:
        return self.state == "ok"


def parse_codex_login(code: int | None, stdout: str, stderr: str) -> Login:
    """`codex login status`.

    It writes to **stderr**, and it exits 0 for an API-key login as well as for
    a ChatGPT one -- so the exit code alone would call a student's leftover API
    key "ready". The word ChatGPT is what says which.
    """
    if code is None:
        return Login("unknown", "확인하지 못했습니다")
    text = f"{stdout}\n{stderr}"
    if code == 0 and "chatgpt" in text.lower():
        return Login("ok", "ChatGPT 계정으로 로그인되어 있습니다")
    if code == 0:
        return Login("other", "API 키로 설정되어 있습니다. 실습은 ChatGPT 계정 로그인을 사용합니다")
    return Login("out", "로그인되어 있지 않습니다")


#: `authMethod` values that are not a subscription login.
_CLAUDE_OTHER = {
    "api_key": "API 키",
    "api_key_helper": "API 키",
    "oauth_token": "토큰",
    "third_party": "다른 서비스",
    "console": "Console(API 과금)",
}


def parse_claude_login(code: int | None, stdout: str, stderr: str) -> Login:
    """`claude auth status` -- JSON on stdout, exit 0 when logged in."""
    if code is None:
        return Login("unknown", "확인하지 못했습니다")
    data: dict = {}
    start = (stdout or "").find("{")
    if start >= 0:
        try:
            parsed = json.loads(stdout[start:])
            if isinstance(parsed, dict):
                data = parsed
        except ValueError:
            data = {}
    if not data:
        if code == 0:
            return Login("unknown", "로그인 상태를 읽지 못했습니다")
        return Login("out", "로그인되어 있지 않습니다")
    logged_in = bool(data.get("loggedIn", code == 0))
    method = str(data.get("authMethod") or "")
    if not logged_in or method == "none":
        return Login("out", "로그인되어 있지 않습니다")
    if method and method != "claude.ai":
        label = _CLAUDE_OTHER.get(method, method)
        return Login("other", f"{label}(으)로 설정되어 있습니다. 실습은 Claude 계정 로그인을 사용합니다")
    plan = str(data.get("subscriptionType") or "")
    return Login("ok", "Claude 계정으로 로그인되어 있습니다", plan)


def status_argv(tool: str, path: str | os.PathLike) -> list[str]:
    if tool == "codex":
        return [str(path), "login", "status"]
    return [str(path), "auth", "status", "--json"]


def login_argv(tool: str, path: str | os.PathLike) -> list[str]:
    if tool == "codex":
        return [str(path), "login"]
    return [str(path), "auth", "login"]


def login_state(tool: str, path: str | os.PathLike, run: Runner = run_quiet,
                env: Mapping[str, str] | None = None) -> Login:
    code, out, err = run(status_argv(tool, path), child_env(path, env=env))
    if tool == "codex":
        return parse_codex_login(code, out, err)
    return parse_claude_login(code, out, err)


# --- whether a Codex login can still be used ------------------------------------

#: The words 「준비」 shows for a login the program still has on record but can no longer use.
EXPIRED_TEXT = "로그인이 만료되었습니다. 다시 로그인해 주십시오"

ACCOUNT_PROBE_TIMEOUT_S = 20.0

#: ``codex app-server`` speaks newline-delimited JSON over stdin/stdout (no
#: ``"jsonrpc"`` field). ``account/read`` with ``refreshToken`` makes it refresh
#: the stored login with OpenAI's sign-in server -- no model, no prompt -- and
#: then report the account, or none when the refresh was refused for good
#: (expired, used, revoked). Read from codex-rs at rust-v0.174.0:
#: app-server-protocol/src/protocol/v2/account.rs (GetAccountParams) and the
#: test get_account_omits_chatgpt_after_permanent_refresh_failure.
_PROBE = (
    {"id": 1, "method": "initialize",
     "params": {"clientInfo": {"name": "rnd-orchestra-workshop", "title": None, "version": "0.1"}}},
    {"method": "initialized"},
    {"id": 2, "method": "account/read", "params": {"refreshToken": True}},
)


def parse_account_reply(line: str) -> str | None:
    """One stdout line of ``codex app-server``: "ok", "expired", or None when it says nothing about it.

    Only the account's *type* is read. The reply also carries the address the
    student signed in with, which is not kept.
    """
    try:
        message = json.loads(line)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("id") != 2:
        return None
    result = message.get("result")
    if not isinstance(result, dict):
        return None  # an error reply: the probe could not say
    account = result.get("account")
    if account is None:
        return "expired"
    if isinstance(account, dict) and account.get("type") == "chatgpt":
        return "ok"
    return None


def codex_account(path: str | os.PathLike, env: Mapping[str, str] | None = None,
                  timeout: float = ACCOUNT_PROBE_TIMEOUT_S) -> str | None:
    """Ask Codex whether its ChatGPT login can still be used: "ok", "expired" or None (could not tell).

    Asked only after `codex login status` has said "Logged in using ChatGPT" --
    which it says from the stored file alone, so an expired login reads as
    ready there and fails on the first real call. A refresh that succeeds
    writes the renewed login back to Codex's own file, as Codex does on its own
    every few days; this app reads none of it.
    """
    import queue
    import threading

    try:
        proc = subprocess.Popen([str(path), "app-server"], env=child_env(path, env=env), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **procs.child_kwargs())
    except OSError:
        return None
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            lines.put(raw.decode("utf-8", "replace"))
        lines.put(None)

    threading.Thread(target=read, name="codex-account", daemon=True).start()
    answer = None
    try:
        assert proc.stdin is not None
        proc.stdin.write("".join(json.dumps(m) + "\n" for m in _PROBE).encode("utf-8"))
        proc.stdin.flush()
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = lines.get(timeout=left)
            except queue.Empty:
                break
            if line is None:
                break
            if '"id":2' in line.replace(" ", ""):
                answer = parse_account_reply(line)
                break
    except (OSError, ValueError):
        answer = None
    finally:
        procs.kill_tree(proc, grace=2)
    return answer


def tool_version(path: str | os.PathLike, run: Runner = run_quiet,
                 env: Mapping[str, str] | None = None) -> str | None:
    code, out, err = run([str(path), "--version"], child_env(path, env=env))
    if code != 0:
        return None
    return parse_version(out) or parse_version(err)


def describe(
    tool: str,
    *,
    app_home: Path | None = None,
    manual: str | None = None,
    run: Runner = run_quiet,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> dict:
    """Everything the page's 준비 card shows about one program."""
    found = find(tool, app_home=app_home, manual=manual, env=env, home=home)
    info: dict = {
        "tool": tool,
        "label": LABELS[tool],
        "account": ACCOUNTS[tool],
        "found": found is not None,
        "path": "",
        "source": "",
        "version": "",
        "runs": False,
        "login": {"state": "unknown", "text": "", "plan": "", "usable": False},
    }
    if found is None:
        return info
    info["path"] = str(found.path)
    info["source"] = found.source
    version = tool_version(found.path, run, env)
    info["version"] = version or ""
    info["runs"] = version is not None
    if version is None:
        info["login"]["text"] = "프로그램을 찾았지만 실행하지 못했습니다"
        return info
    login = login_state(tool, found.path, run, env)
    info["login"] = {"state": login.state, "text": login.text, "plan": login.plan, "usable": login.usable}
    return info
