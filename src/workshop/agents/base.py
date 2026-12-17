"""The one way a study asks an AI something: a prompt and a schema in, a checked reply out.

Trimmed from rnd-orchestra `src/research_orchestrator/workers/base.py` @ b86d511
(`parse_output`, `strip_code_fence`, the one reformat retry) and `workers/limits.py`
(how a usage limit reads). Waiting, budgets in dollars, network recovery and
the per-node bookkeeping are gone; the two repositories do not import each other.

What `call` does, in order:

1. **Counts.** A study may start the AI ``MAX_CALLS`` (8) times, every attempt
   counted -- a retry spends the student's allowance like any other call. The
   count is the study's own ``logs/ai_calls.jsonl``, so it survives a restart.
   At the cap nothing is started.
2. **Asks once**, through a backend (`codex.py`, `claude.py`, `fake.py`), with
   ``CALL_TIMEOUT_S`` (5 minutes) on the whole program.
3. **Writes down** every attempt, whatever happened: a line in
   ``logs/ai_calls.jsonl`` (stage, seconds, tokens, exit code, outcome) and the
   prompt and reply in ``logs/ai/`` -- what the page's 「AI 에게 보낸 것 보기」 reads.
4. **Checks the reply** against the stage's schema, and reads back a tail of
   fields written as tags (`leak.py`).
5. **Asks once more** when the reply could not be read, saying why. Not after a
   usage limit, a login problem, a timeout or a program that would not start:
   none of those is a reply in the wrong shape, and asking again costs the
   student another call for the same answer.
6. A tail that still cannot be read is **cut off** and the rest handed on with a
   notice -- the raw tags never reach a screen.

A usage limit is never waited out: the student is told at once.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from .. import procs
from . import leak
from .schemas import STAGES

#: One AI program run, start to finish.
CALL_TIMEOUT_S = 300.0

#: Every attempt a study may make, retries included.
MAX_CALLS = 8

#: One call, plus one "the reply was not in the required shape" retry.
MAX_ATTEMPTS = 2

LEDGER = "ai_calls.jsonl"

# --- what can go wrong, in the student's words ------------------------------------


class AgentError(RuntimeError):
    """A call that produced no usable reply.

    ``text`` is what the page shows (one or two sentences, 「~합니다」);
    ``detail`` goes behind 「자세히」.
    """

    text = "AI 의 답을 받지 못했습니다. 다시 시도해 주십시오."
    #: Whether asking again could come out differently.
    retryable = False
    #: What the program did give back, for the call's record.
    raw: "RawReply | None" = None

    def __init__(self, detail: str = "", *, text: str | None = None) -> None:
        super().__init__(detail or self.text)
        self.detail = detail
        if text is not None:
            self.text = text

    def as_dict(self) -> dict[str, Any]:
        return {"kind": type(self).__name__, "text": self.text, "detail": self.detail}


class ReplyUnreadable(AgentError):
    """The reply came back, but not in the required shape. Retried once."""

    text = "AI 의 답이 정해진 형식에 맞지 않아 읽지 못했습니다. 다시 시도해 주십시오."
    retryable = True

    def __init__(self, detail: str = "", *, stripped: BaseModel | None = None) -> None:
        super().__init__(detail)
        self.stripped = stripped


class StartError(AgentError):
    text = "AI 프로그램을 시작하지 못했습니다. 「준비」에서 프로그램이 설치되어 있는지 확인해 주십시오."


class LoginError(AgentError):
    """The program is not logged in, or its login can no longer be used.

    ``expired`` when the program said the login has run out -- Codex's
    "Your access token could not be refreshed because your refresh token has
    expired. Please log out and sign in again." -- which `codex login status`
    does not notice: it reads the stored login and never asks the server.
    """

    text = "AI 프로그램에 로그인되어 있지 않습니다. 아래 「로그인」을 눌러 로그인한 뒤 연구를 다시 시작해 주십시오."

    def __init__(self, detail: str = "", *, expired: bool = False) -> None:
        super().__init__(detail)
        self.expired = expired
        if expired:
            self.text = EXPIRED_TEXT


EXPIRED_TEXT = "로그인이 만료되었습니다. 다시 로그인해 주십시오. 아래 「로그인」을 누른 뒤 연구를 다시 시작하면 됩니다."


class LimitError(AgentError):
    """The account's usage limit. Never waited out."""

    text = "AI 사용 한도에 닿아 멈췄습니다. 한도가 풀린 뒤 다시 시도해 주십시오."

    def __init__(self, detail: str = "", *, resets: str = "") -> None:
        super().__init__(detail)
        self.resets = resets
        if resets:
            self.text = f"AI 사용 한도에 닿아 멈췄습니다. 프로그램이 알려 준 때({resets}) 이후에 다시 시도해 주십시오."


class CallTimeout(AgentError):
    text = "AI 가 5분 안에 답하지 않아 멈췄습니다. 다시 시도해 주십시오."


class BudgetExceeded(AgentError):
    text = f"이 연구에서 AI 를 부를 수 있는 횟수({MAX_CALLS}회)를 모두 썼습니다. 새 연구로 시작해 주십시오."


class ForbiddenAction(AgentError):
    """The AI tried to run a command or change a file. Its reply is thrown away."""

    text = "AI 가 허용되지 않은 동작(명령 실행이나 파일 변경)을 시도해 그 답을 버렸습니다. 다시 시도해 주십시오."


# --- reading a failure's text -----------------------------------------------------

_CLAUDE_LIMIT = re.compile(
    r"hit your (session|weekly|opus|sonnet|fable|usage credit|monthly spend|org's monthly spend) limit",
    re.IGNORECASE,
)
_CODEX_LIMIT = re.compile(r"hit your usage limit|usage limit reached|usage_limit_reached", re.IGNORECASE)
_RESETS = re.compile(r"(resets\s+[^.\n]{1,60}|try again at\s+[^.\n]{1,60}|try again in\s+[^.\n]{1,40})", re.IGNORECASE)

#: What an AI program prints when the login it was meant to use is not there --
#: among others what Claude Code says under `--bare`, which reads an API key and
#: never the subscription login (see `claude.py`).
_LOGIN = re.compile(
    r"not logged in|please run /login|invalid api key|run `?(codex|claude) login|"
    r"authentication_error|oauth token has expired|login required|401 unauthorized|"
    r"could not be refreshed|refresh token|sign in again",
    re.IGNORECASE,
)

#: A login that was there and has run out (or been revoked): the words of
#: Codex's refresh failures (codex-rs/login/src/auth/manager.rs, rust-v0.174.0)
#: and Claude Code's expired OAuth token.
_EXPIRED = re.compile(
    r"could not be refreshed|refresh token has expired|refresh token was (already used|revoked)|"
    r"oauth token has expired|token (has )?expired",
    re.IGNORECASE,
)


def limit_in(text: str) -> LimitError | None:
    """The usage limit ``text`` reports, or None. Copied in spirit from
    rnd-orchestra `workers/limits.classify`: the wording of both CLIs."""
    if not text or not (_CLAUDE_LIMIT.search(text) or _CODEX_LIMIT.search(text)):
        return None
    resets = _RESETS.search(text)
    return LimitError(_clip(text), resets=resets.group(1).strip() if resets else "")


def with_raw(exc: AgentError, raw: "RawReply") -> AgentError:
    """``exc`` carrying what the program gave back, so the record keeps its numbers."""
    exc.raw = raw
    return exc


def login_problem_in(text: str) -> LoginError | None:
    if text and _LOGIN.search(text):
        return LoginError(_clip(text), expired=bool(_EXPIRED.search(text)))
    return None


def _clip(text: str, limit: int = 600) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + " …"


# --- one program run ----------------------------------------------------------------


@dataclass
class RawReply:
    """What one backend run gave back, before it is known to be valid."""

    text: str = ""
    #: Structured output the program already parsed (Claude's `structured_output`).
    payload: Any = None
    exit_code: int | None = 0
    seconds: float = 0.0
    #: input / cached / output / reasoning tokens, whatever the program reported.
    tokens: dict[str, int] = field(default_factory=dict)
    #: Everything else worth keeping in the call's log (stderr tail, model, flags).
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class Ran:
    code: int | None
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False


def run_program(argv: list[str], *, stdin: str, env: dict[str, str], cwd: str | os.PathLike,
                timeout: float = CALL_TIMEOUT_S) -> Ran:
    """Run ``argv`` with ``stdin`` as its input; kill the whole tree past ``timeout``.

    The prompt goes on stdin, never on the command line: a command line has a
    length limit and, through a ``.cmd`` shim on Windows, a second parser.
    """
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=str(cwd), **procs.TEXT_IO, **procs.child_kwargs(),
        )
    except OSError as exc:
        raise StartError(f"{argv[0]}: {exc}") from exc
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        procs.kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - a child that ignores even the kill
            out, err = "", ""
        return Ran(proc.returncode, out or "", err or "", time.monotonic() - started, timed_out=True)
    return Ran(proc.returncode, out or "", err or "", time.monotonic() - started)


class Agent(ABC):
    """One AI program. A backend runs it once; `call` does everything around that."""

    #: "codex", "claude" or "fake".
    name: str = ""

    @abstractmethod
    def ask(self, *, stage: str, instructions: str, prompt: str, schema: type[BaseModel],
            cwd: Path, timeout: float) -> RawReply:
        """Run the program once. Raises an `AgentError` subclass for anything that
        is not a reply (a limit, a login, a timeout, a program that will not start)."""


# --- the reply -----------------------------------------------------------------------


def strip_code_fence(text: str) -> str:
    """Drop a ```json fence, and anything either side of the outermost object."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
        fence = cleaned.rfind("```")
        if fence != -1:
            cleaned = cleaned[:fence]
        cleaned = cleaned.strip()
    if cleaned.startswith("{"):
        return cleaned
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def parse_reply(raw: RawReply, schema: type[BaseModel]) -> tuple[BaseModel, dict | None]:
    """``raw`` as ``schema``, and what the tail repair found (None when nothing).

    Raises `ReplyUnreadable` -- carrying the tail-less reply when there is one.
    """
    if isinstance(raw.payload, dict):
        data = raw.payload
    elif raw.text.strip():
        try:
            data = json.loads(strip_code_fence(raw.text))
        except ValueError as exc:
            raise ReplyUnreadable(f"not JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ReplyUnreadable("the reply is JSON but not one object")
    else:
        raise ReplyUnreadable("the program returned no reply")
    try:
        parsed: BaseModel | dict = schema.model_validate(data)
        invalid = None
    except ValidationError as exc:
        parsed, invalid = data, exc
    found = leak.repair(parsed, schema)
    if found is None:
        if invalid is not None:
            raise ReplyUnreadable(_clip(str(invalid), 1200))
        return parsed, None  # type: ignore[return-value]
    if found.repaired is None:
        stripped = found.stripped if found.stripped_valid else None
        raise ReplyUnreadable(
            f"the reply wrote its fields as tags inside {', '.join(found.fields)} and they could not be "
            f"read back: {found.problem}. Put every field in its own field of the reply.",
            stripped=stripped,
        )
    return found.repaired, found.as_dict()


#: What the code stage's prompt says when the last script failed (`fake.py` reads it).
CODE_FIX_HEADING = "The script failed when it was run:"


REPAIR_HEADING = "Your previous reply could not be read as the required JSON:"


def repair_instruction(error: str) -> str:
    return "\n".join([
        "", "---", "", REPAIR_HEADING, "", f"    {_clip(error, 800)}", "",
        "Send the same content again as one valid JSON object matching the schema exactly.",
        "Write each field in its own field. Output the JSON only, with no prose and no code fence.",
    ])


@dataclass
class Reply:
    """What `call` hands back: the checked reply and what the page should say about it."""

    value: BaseModel
    stage: str
    #: A sentence for the page when the reply is not whole (a tail was cut off).
    notice: str = ""
    attempts: int = 1
    calls_used: int = 0


TAIL_CUT_NOTICE = "AI 의 답 끝부분이 형식에 맞지 않아 지우고 나머지만 보여 줍니다."


# --- the record -------------------------------------------------------------------


#: Calls the student's allowance is not charged for: the program never got as
#: far as the AI because its login could not be used. Still written down.
UNCOUNTED = frozenset({"LoginError"})


def _ledger(study_dir: Path) -> list[dict]:
    try:
        lines = (Path(study_dir) / "logs" / LEDGER).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({})
    return rows


def calls_made(study_dir: Path) -> int:
    """Every call written down, counted or not: what the next call is numbered after."""
    return len(_ledger(study_dir))


def calls_used(study_dir: Path) -> int:
    """The calls a study's allowance is charged for (`MAX_CALLS`)."""
    return sum(1 for row in _ledger(study_dir) if row.get("outcome") not in UNCOUNTED)


def _record(study_dir: Path, entry: dict, prompt: str, raw: RawReply | None) -> None:
    logs = Path(study_dir) / "logs"
    (logs / "ai").mkdir(parents=True, exist_ok=True)
    detail = {
        **entry,
        "prompt": prompt,
        "reply_text": raw.text if raw else "",
        "reply_payload": raw.payload if raw else None,
        "meta": raw.meta if raw else {},
    }
    name = f"{entry['n']:02d}-{entry['stage']}-{entry['attempt']}.json"
    (logs / "ai" / name).write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    entry = {**entry, "log": f"logs/ai/{name}"}
    with open(logs / LEDGER, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def full_prompt(instructions: str, prompt: str) -> str:
    """What the program is given, as one text: the role's instructions, then the task."""
    return f"{instructions.strip()}\n\n---\n\n{prompt.strip()}\n"


def call(agent: Agent, *, stage: str, instructions: str, prompt: str, study_dir: str | os.PathLike,
         max_calls: int = MAX_CALLS, timeout: float = CALL_TIMEOUT_S) -> Reply:
    """Ask ``agent`` for ``stage``'s reply. See the module docstring for the order."""
    schema = STAGES[stage]
    study_dir = Path(study_dir)
    study_dir.mkdir(parents=True, exist_ok=True)
    current = prompt
    last: ReplyUnreadable | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        used = calls_used(study_dir)
        if used >= max_calls:
            raise BudgetExceeded(f"{used} of {max_calls} calls used")
        entry: dict[str, Any] = {
            "n": calls_made(study_dir) + 1, "stage": stage, "attempt": attempt, "tool": agent.name,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        raw: RawReply | None = None
        sent = full_prompt(instructions, current)
        started = time.monotonic()
        try:
            raw = agent.ask(stage=stage, instructions=instructions, prompt=current, schema=schema,
                            cwd=study_dir, timeout=timeout)
            value, repaired = parse_reply(raw, schema)
        except ReplyUnreadable as exc:
            last = exc
            raw = raw or exc.raw
            _record(study_dir, {**entry, **_numbers(raw, started), "outcome": "unreadable",
                                "error": _clip(exc.detail, 300)}, sent, raw)
            current = prompt + repair_instruction(exc.detail)
            continue
        except AgentError as exc:
            raw = raw or exc.raw
            _record(study_dir, {**entry, **_numbers(raw, started), "outcome": type(exc).__name__,
                                "error": _clip(exc.detail, 300)}, sent, raw)
            raise
        _record(study_dir, {**entry, **_numbers(raw, started), "outcome": "ok",
                            **({"tail_repaired": repaired} if repaired else {})}, sent, raw)
        return Reply(value, stage, attempts=attempt, calls_used=calls_used(study_dir))
    assert last is not None
    if last.stripped is not None:
        return Reply(last.stripped, stage, notice=TAIL_CUT_NOTICE, attempts=MAX_ATTEMPTS,
                     calls_used=calls_used(study_dir))
    raise last


def _numbers(raw: RawReply | None, started: float) -> dict[str, Any]:
    return {
        "seconds": round(raw.seconds if raw and raw.seconds else time.monotonic() - started, 2),
        "exit_code": raw.exit_code if raw else None,
        "tokens": raw.tokens if raw else {},
    }


# --- settings ------------------------------------------------------------------------

SETTINGS_FILE = "ai_settings.json"

#: What Claude Code's ``--effort`` takes, lowest first. Empty sends none: the account's default.
EFFORTS = ("", "low", "medium", "high", "xhigh", "max")

_MODEL_NAME = re.compile(r"[A-Za-z0-9._:\-]{0,64}")

#: The two programs a study may use, in the order the app tries them when none is chosen.
TOOLS = ("codex", "claude")


def _saved(app_home: str | os.PathLike | None) -> dict:
    if app_home is None:
        return {}
    try:
        data = json.loads((Path(app_home) / "state" / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def chosen_tool(app_home: str | os.PathLike | None) -> str:
    """The program the student chose for studies, or "" -- whichever is ready."""
    use = _saved(app_home).get("use")
    return use if use in TOOLS else ""


def save_settings(app_home: str | os.PathLike, *, use: str = "", codex_model: str = "", claude_model: str = "",
                  claude_effort: str = "") -> str | None:
    """Write ``state/ai_settings.json``. Returns why not, in the student's words, or None.

    Only names: a model name is letters, digits and ``. _ : -`` (it goes on a
    command line), and an effort is one of `EFFORTS`. Empty means the account's own
    default -- the app does not guess what a plan may use.
    """
    values = {"use": use.strip(), "codex_model": codex_model.strip(), "claude_model": claude_model.strip(),
              "claude_effort": claude_effort.strip()}
    if values["use"] not in ("", *TOOLS):
        return "알 수 없는 프로그램입니다."
    for key in ("codex_model", "claude_model"):
        if not _MODEL_NAME.fullmatch(values[key]):
            return "모델 이름에는 영문자 · 숫자 · 점 · 밑줄 · 붙임표만 씁니다(64자까지)."
    if values["claude_effort"] not in EFFORTS:
        return "알 수 없는 effort 입니다."
    folder = Path(app_home) / "state"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"use": values["use"], "codex": {"model": values["codex_model"]},
            "claude": {"model": values["claude_model"], "effort": values["claude_effort"]}}
    tmp = folder / (SETTINGS_FILE + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, folder / SETTINGS_FILE)
    return None


def load_settings(app_home: str | os.PathLike | None) -> dict[str, dict[str, str]]:
    """``state/ai_settings.json``: per program, a model and an effort, both optional.

    Nothing set means the account's own default -- what a free ChatGPT account
    may use is not published, so the app does not name a model for it.
    """
    out: dict[str, dict[str, str]] = {"codex": {"model": ""}, "claude": {"model": "", "effort": ""}}
    saved = _saved(app_home)
    for tool, keys in out.items():
        given = saved.get(tool)
        if isinstance(given, dict):
            for key in keys:
                value = given.get(key)
                if not isinstance(value, str) or not _MODEL_NAME.fullmatch(value):
                    continue
                if key == "effort" and value not in EFFORTS:
                    continue
                keys[key] = value
    return out
