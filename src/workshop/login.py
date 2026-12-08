"""The 로그인 button: start the program's own login, and show what it prints.

The app does nothing with a credential. It starts ``codex login`` or ``claude
auth login`` -- the program opens the browser, the student signs in on the
vendor's own page, and the program stores its own login. All this module holds
is the process and the last lines it printed.

Two things it does for a student who has no terminal:

* **The address.** Both programs print the sign-in address in case the browser
  did not open. A line the student cannot see is no help, so the page shows it
  as a link -- and only an address on the vendor's own site, never whatever a
  program happened to print.
* **The code.** ``claude auth login`` waits at ``Paste code here if prompted >``
  when the browser shows a code instead of coming back by itself (measured on
  2.1.333 with no terminal attached: it prints the address and that prompt and
  keeps waiting). The page has a box for it; what is typed there is written to
  the program's standard input and kept nowhere.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

from . import cli_find, procs

#: A login nobody finished is ended after this long, so it cannot keep the app
#: from switching itself off for ever.
LOGIN_TIMEOUT_S = 10 * 60

#: Sites a sign-in address may be on. Anything else a program prints is not
#: shown as a link.
_VENDOR_HOSTS = ("openai.com", "chatgpt.com", "claude.ai", "claude.com", "anthropic.com")

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_URL = re.compile(r"https?://[^\s\"'<>]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SECRET = re.compile(r"\b(sk-[A-Za-z0-9_\-]{6,}|[A-Za-z0-9_\-]{40,})\b")

#: What a program prints when it wants a code typed in.
_CODE_PROMPT = re.compile(r"paste code|enter (the )?code|code here", re.IGNORECASE)


def vendor_url(url: str) -> bool:
    """Whether ``url`` is a sign-in page on one of the two vendors' own sites."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    return any(host == site or host.endswith("." + site) for site in _VENDOR_HOSTS)


def clean_line(line: str) -> str:
    """A printed line as the page may show it: no colour codes, no address, no key."""
    text = _ANSI.sub("", line).replace("\r", "").rstrip()
    text = _URL.sub("(주소)", text)
    text = _EMAIL.sub("(이메일)", text)
    return _SECRET.sub("(가림)", text)


class LoginJob:
    """One running (or finished) login of one program."""

    def __init__(self, tool: str, proc: subprocess.Popen, clock: Callable[[], float]):
        self.tool = tool
        self.proc = proc
        self.started = clock()
        self.state = "running"  # running | done | failed | cancelled | timeout
        self.returncode: int | None = None
        self.url = ""
        self.wants_code = False
        self.lines: deque[str] = deque(maxlen=12)
        self._lock = threading.Lock()

    def feed(self, chunk: str) -> None:
        """Take in what the program printed -- a prompt has no newline after it."""
        plain = _ANSI.sub("", chunk)
        with self._lock:
            for url in _URL.findall(plain):
                url = url.rstrip(".,)")
                if vendor_url(url):
                    self.url = url
            if _CODE_PROMPT.search(plain):
                self.wants_code = True
            for line in plain.splitlines():
                shown = clean_line(line)
                if shown.strip():
                    self.lines.append(shown)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "tool": self.tool,
                "state": self.state,
                "running": self.state == "running",
                "url": self.url,
                "wants_code": self.wants_code,
                "lines": list(self.lines),
            }


Spawn = Callable[[list[str], dict[str, str]], subprocess.Popen]


def spawn(argv: list[str], env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        **procs.child_kwargs(),
    )


class LoginManager:
    """At most one login per program at a time."""

    def __init__(
        self,
        spawn: Spawn = spawn,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = LOGIN_TIMEOUT_S,
        env: Mapping[str, str] | None = None,
        on_end: Callable[[str], None] | None = None,
    ):
        self._on_end = on_end
        self._spawn = spawn
        self._clock = clock
        self._timeout_s = timeout_s
        self._env = env
        self._jobs: dict[str, LoginJob] = {}
        self._lock = threading.Lock()

    def start(self, tool: str, path: str | os.PathLike) -> LoginJob:
        with self._lock:
            current = self._jobs.get(tool)
            if current is not None and current.state == "running":
                return current
            env = cli_find.child_env(
                path,
                env=self._env,
                # Claude Code prints the whole sign-in address rather than a
                # shortened one when asked to (2.1.330 and later; older
                # versions ignore the name).
                extra={"CLAUDE_CODE_FULL_SIGN_IN_LINK": "1"},
            )
            proc = self._spawn(cli_find.login_argv(tool, path), env)
            job = LoginJob(tool, proc, self._clock)
            self._jobs[tool] = job
        threading.Thread(target=self._read, args=(job,), name=f"login-{tool}", daemon=True).start()
        return job

    def _read(self, job: LoginJob) -> None:
        stream = job.proc.stdout
        try:
            while stream is not None:
                # Unbuffered, so this returns as soon as the program has printed
                # anything -- a prompt is not followed by a newline.
                chunk = stream.read(4096)
                if not chunk:
                    break
                job.feed(chunk.decode("utf-8", "replace") if isinstance(chunk, bytes) else chunk)
        except (OSError, ValueError):
            pass
        code = job.proc.wait()
        with job._lock:
            job.returncode = code
            if job.state == "running":
                job.state = "done" if code == 0 else "failed"
        if self._on_end is not None:
            self._on_end(job.tool)

    def send_code(self, tool: str, code: str) -> bool:
        """Hand a pasted code to the program. It is kept nowhere."""
        job = self._jobs.get(tool)
        text = code.strip()
        if job is None or job.state != "running" or not text or "\n" in text or len(text) > 2000:
            return False
        try:
            assert job.proc.stdin is not None
            job.proc.stdin.write((text + "\n").encode("utf-8"))
            job.proc.stdin.flush()
        except (OSError, ValueError, AssertionError):
            return False
        return True

    def cancel(self, tool: str, state: str = "cancelled") -> bool:
        job = self._jobs.get(tool)
        if job is None or job.state != "running":
            return False
        with job._lock:
            job.state = state
        procs.kill_tree(job.proc, grace=2)
        return True

    def expire(self) -> list[str]:
        """End logins nobody finished. Called from the server's watch thread."""
        ended = []
        for tool, job in list(self._jobs.items()):
            if job.state == "running" and self._clock() - job.started >= self._timeout_s:
                if self.cancel(tool, "timeout"):
                    ended.append(tool)
        return ended

    def snapshot(self, tool: str) -> dict | None:
        job = self._jobs.get(tool)
        return job.snapshot() if job is not None else None

    def busy(self) -> bool:
        return any(job.state == "running" for job in self._jobs.values())

    def stop_all(self) -> None:
        for tool in list(self._jobs):
            self.cancel(tool)
