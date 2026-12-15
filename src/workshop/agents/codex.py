"""Codex: ``codex exec``, the ChatGPT login, one reply in a fixed shape.

Copied and trimmed from rnd-orchestra `src/research_orchestrator/workers/codex_worker.py`
@ b86d511 (`parse_events`, the event-error reading, the billing keys). Its MCP
server, feature switches, stall watchdog and model presets are gone: this app
gives the AI no tools at all, and runs nothing it writes.

The command is the one measured on a free ChatGPT account (2026-12-10, codex-cli
0.154.0), plus where the reply goes:

    codex exec --json --skip-git-repo-check --ephemeral --ignore-user-config
               --sandbox read-only --cd <study> --output-schema <file> -o <file> -

* **No model is named** unless the settings name one: which models a free
  account may use is not published, and naming one it cannot use would fail
  every call. ``--model`` appears only when ``state/ai_settings.json`` sets it.
* **The prompt is stdin** (``-``), never an argument.
* **No API key reaches it.** The environment is `cli_find.child_env`'s
  allow-list, which never carries ``OPENAI_API_KEY`` or ``CODEX_API_KEY``.
* **A reply that did anything is thrown away.** With ``--sandbox read-only`` and
  no tools there is nothing to do; but the event stream is read for a command,
  a file change, a web search or a tool call anyway, because a switch that does
  not hold is the kind of thing found afterwards.
* Measured: a one-word answer cost 10,453 input tokens (9,088 cached) -- the
  CLI's own instructions -- and the stream names no model.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .. import cli_find
from . import base
from .schemas import codex_schema

#: Event items that mean the AI did something rather than answer.
FORBIDDEN_ITEMS = {"command_execution", "file_change", "mcp_tool_call", "web_search", "patch_apply"}

#: Keys that would bill an OpenAI API account instead of the ChatGPT plan --
#: kept out by the allow-list already; named so a test can say so.
BILLING_ENV_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY")


def command(program: str | os.PathLike, *, study_dir: Path, schema_file: Path, last_file: Path,
            model: str = "") -> list[str]:
    argv = [
        str(program), "exec",
        "--json",
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--sandbox", "read-only",
        "--cd", str(study_dir),
        "--output-schema", str(schema_file),
        "-o", str(last_file),
    ]
    if model:
        argv += ["--model", model]
    argv.append("-")
    return argv


def _event_error_text(event: dict[str, Any]) -> str | None:
    error = event.get("error")
    if isinstance(error, dict):
        text = error.get("message")
    elif isinstance(error, str):
        text = error
    else:
        text = None
    text = text or event.get("message")
    return str(text) if text else None


def parse_events(lines: list[str]) -> dict[str, Any]:
    """What the ``--json`` stream says: messages, usage, errors, and anything done."""
    summary: dict[str, Any] = {"thread_id": None, "messages": [], "usage": {}, "errors": [],
                               "actions": [], "turns": 0}
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "thread.started":
            summary["thread_id"] = event.get("thread_id")
        elif kind == "turn.completed":
            summary["turns"] += 1
            for key, value in (event.get("usage") or {}).items():
                if isinstance(value, int):
                    summary["usage"][key] = summary["usage"].get(key, 0) + value
        elif kind in ("turn.failed", "error"):
            summary["errors"].append(_event_error_text(event))
        elif kind in ("item.completed", "item.started"):
            item = event.get("item") or {}
            item_type = item.get("type")
            if item_type == "agent_message" and kind == "item.completed":
                summary["messages"].append(item.get("text") or "")
            elif item_type in FORBIDDEN_ITEMS:
                summary["actions"].append(item_type)
    return summary


def tokens_of(usage: dict[str, int]) -> dict[str, int]:
    return {
        "input": int(usage.get("input_tokens", 0)),
        "cached": int(usage.get("cached_input_tokens", 0)),
        "output": int(usage.get("output_tokens", 0)),
        "reasoning": int(usage.get("reasoning_output_tokens", 0)),
    }


class CodexAgent(base.Agent):
    name = "codex"

    def __init__(self, program: str | os.PathLike, *, model: str = "", env: dict[str, str] | None = None) -> None:
        self.program = Path(program)
        self.model = model
        self.env = env

    def ask(self, *, stage: str, instructions: str, prompt: str, schema: type[BaseModel],
            cwd: Path, timeout: float) -> base.RawReply:
        env = cli_find.child_env(self.program, env=self.env)
        with tempfile.TemporaryDirectory(prefix="workshop-codex-") as tmp:
            schema_file = Path(tmp) / "schema.json"
            schema_file.write_text(json.dumps(codex_schema(schema)), encoding="utf-8")
            last_file = Path(tmp) / "last_message.txt"
            argv = command(self.program, study_dir=cwd, schema_file=schema_file, last_file=last_file,
                           model=self.model)
            ran = base.run_program(argv, stdin=base.full_prompt(instructions, prompt), env=env,
                                   cwd=cwd, timeout=timeout)
            last = last_file.read_text(encoding="utf-8") if last_file.is_file() else ""

        summary = parse_events(ran.stdout.splitlines())
        stderr_tail = ran.stderr.splitlines()[-15:]
        raw = base.RawReply(
            text=last.strip() or (summary["messages"][-1] if summary["messages"] else ""),
            exit_code=ran.code,
            seconds=round(ran.seconds, 2),
            tokens=tokens_of(summary["usage"]),
            meta={"argv": [Path(argv[0]).name, *argv[1:]], "thread_id": summary["thread_id"],
                  "turns": summary["turns"], "actions": summary["actions"], "stderr_tail": stderr_tail,
                  "model": self.model or "account default"},
        )
        if ran.timed_out:
            raise base.with_raw(base.CallTimeout(f"codex exec ran past {timeout:.0f}s"), raw)
        errors = "\n".join(e for e in summary["errors"] if e)
        said = f"{errors}\n{ran.stderr}"
        hit = base.limit_in(said)
        if hit is not None:
            raise base.with_raw(hit, raw)
        if summary["actions"]:
            raise base.with_raw(base.ForbiddenAction(f"the event stream holds {sorted(set(summary['actions']))}"), raw)
        if ran.code != 0 or errors:
            login = base.login_problem_in(said)
            if login is not None:
                raise base.with_raw(login, raw)
            raise base.with_raw(base.AgentError(
                f"codex exec failed (exit {ran.code}): " + (errors or "\n".join(stderr_tail[-5:]))), raw)
        return raw
