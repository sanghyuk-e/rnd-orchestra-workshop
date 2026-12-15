"""Claude Code: ``claude -p``, the student's own subscription login, one reply in a fixed shape.

Written new for this edition: the research edition drives Claude Code through
the Agent SDK (``claude-agent-sdk``, 204 MB installed), which is not brought
here. The isolation flags are the research edition's values
(`workers/claude_code_worker._options` @ b86d511), spelled as the CLI's own:

    claude -p --output-format json --json-schema <schema> --tools ""
              --strict-mcp-config --disallowedTools "mcp__*" --permission-mode dontAsk
              --no-session-persistence --setting-sources= --system-prompt <one fixed line>

* **No tools, no connectors, no settings files.** ``--tools ""`` takes every
  built-in tool away, ``--strict-mcp-config`` and the ``mcp__*`` deny keep the
  account's claude.ai connectors out, ``--setting-sources=`` keeps the
  student's own CLAUDE.md and settings out of the prompt.
* **The prompt is stdin.** Only a fixed sentence and the schema travel on the
  command line, and neither has a character ``cmd.exe`` would re-read.
* **No API key reaches it.** With ``ANTHROPIC_API_KEY`` set, Claude Code bills
  that key instead of the subscription; `cli_find.child_env`'s allow-list never
  carries it, nor ``CLAUDE_CODE_SIMPLE`` (what ``--bare`` sets).
* **`structured_output` may be missing**, so it is checked: without it the
  reply's ``result`` text is parsed instead, and a reply that is neither is
  asked again by `base.call`.

``--bare`` (checked on 2.1.333, 2026-12-15): the CLI's help says it is a
"minimal mode" in which "Anthropic auth is strictly ANTHROPIC_API_KEY or
apiKeyHelper ... (OAuth and keychain are never read)" -- so under it a student's
subscription login does not exist. It is opt-in there, and this module never
passes it. The research edition's survey quoted documentation saying it will
become ``-p``'s default; for that day, two things: when the program's own help
offers ``--no-bare`` it is passed (`flags_for`), and a reply that says it is not
logged in, or that an API key is missing or invalid, is reported as a login
problem rather than as a broken reply (`base.login_problem_in`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .. import cli_find
from . import base
from .schemas import claude_schema, schema_text

#: The whole system prompt. Replaces Claude Code's default, which is written for
#: a coding session with tools -- thousands of tokens of instructions this
#: call has no use for.
SYSTEM_PROMPT = (
    "You answer one research task. Reply with a single JSON object that matches the given schema, "
    "every field in its own field. You have no tools and need none."
)

#: Tells the CLI not to attach the account's claude.ai connectors.
CHILD_ENV = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}

#: Keys that would bill an API account instead of the subscription.
BILLING_ENV_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")

_HELP_CACHE: dict[tuple[str, float], str] = {}


def help_text(program: str | os.PathLike, env: dict[str, str] | None = None) -> str:
    """``claude --help``, once per program file (cached by path and mtime)."""
    path = Path(program)
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return ""
    if key not in _HELP_CACHE:
        code, out, err = cli_find.run_quiet([str(path), "--help"], cli_find.child_env(path, env=env))
        _HELP_CACHE[key] = (out or "") + (err or "") if code == 0 else ""
    return _HELP_CACHE[key]


def flags_for(help_output: str) -> list[str]:
    """Flags this version of the program needs to keep reading the subscription login."""
    return ["--no-bare"] if "--no-bare" in help_output else []


def command(program: str | os.PathLike, schema: type[BaseModel], *, model: str = "", effort: str = "",
            extra: list[str] | None = None) -> list[str]:
    argv = [
        str(program), "-p",
        "--output-format", "json",
        "--json-schema", schema_text(claude_schema(schema)),
        "--tools", "",
        "--strict-mcp-config",
        "--disallowedTools", "mcp__*",
        "--permission-mode", "dontAsk",
        "--no-session-persistence",
        # One token, the Agent SDK's own spelling of "none" (subprocess_cli.py).
        "--setting-sources=",
        "--system-prompt", SYSTEM_PROMPT,
        *(extra or []),
    ]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    return argv


def parse_result(stdout: str) -> dict[str, Any] | None:
    """The one result object ``--output-format json`` prints, or None."""
    text = (stdout or "").strip()
    if not text:
        return None
    for candidate in (text, *reversed(text.splitlines())):
        start = candidate.find("{")
        if start < 0:
            continue
        try:
            value = json.loads(candidate[start:])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def tokens_of(usage: dict[str, Any]) -> dict[str, int]:
    def num(key: str) -> int:
        value = usage.get(key)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    return {
        "input": num("input_tokens") + num("cache_creation_input_tokens"),
        "cached": num("cache_read_input_tokens"),
        "output": num("output_tokens"),
        "reasoning": 0,
    }


class ClaudeAgent(base.Agent):
    name = "claude"

    def __init__(self, program: str | os.PathLike, *, model: str = "", effort: str = "",
                 env: dict[str, str] | None = None) -> None:
        self.program = Path(program)
        self.model = model
        self.effort = effort
        self.env = env

    def ask(self, *, stage: str, instructions: str, prompt: str, schema: type[BaseModel],
            cwd: Path, timeout: float) -> base.RawReply:
        env = cli_find.child_env(self.program, env=self.env, extra=CHILD_ENV)
        extra = flags_for(help_text(self.program, self.env))
        argv = command(self.program, schema, model=self.model, effort=self.effort, extra=extra)
        ran = base.run_program(argv, stdin=base.full_prompt(instructions, prompt), env=env, cwd=cwd,
                               timeout=timeout)
        result = parse_result(ran.stdout) or {}
        structured = result.get("structured_output")
        raw = base.RawReply(
            text=str(result.get("result") or "") if structured is None else "",
            payload=structured if isinstance(structured, dict) else None,
            exit_code=ran.code,
            seconds=round(ran.seconds, 2),
            tokens=tokens_of(result.get("usage") or {}),
            meta={"flags": [a for a in argv[1:] if a.startswith("--")], "subtype": result.get("subtype"),
                  "structured_output": isinstance(structured, dict), "num_turns": result.get("num_turns"),
                  "cost_usd_estimate": result.get("total_cost_usd"),
                  "stderr_tail": ran.stderr.splitlines()[-15:], "model": self.model or "account default"},
        )
        if ran.timed_out:
            raise base.with_raw(base.CallTimeout(f"claude -p ran past {timeout:.0f}s"), raw)
        said = "\n".join(str(x) for x in (result.get("result") or "", ran.stderr, "" if result else ran.stdout))
        failed = ran.code != 0 or bool(result.get("is_error")) or not result
        if failed:
            hit = base.limit_in(said)
            if hit is not None:
                raise base.with_raw(hit, raw)
            login = base.login_problem_in(said)
            if login is not None:
                raise base.with_raw(login, raw)
            if str(result.get("subtype") or "").startswith("error_max_structured_output"):
                raise base.with_raw(base.ReplyUnreadable(f"claude -p: {result.get('subtype')}"), raw)
            raise base.with_raw(base.AgentError(
                f"claude -p failed (exit {ran.code}, {result.get('subtype') or 'no result'}): "
                + "\n".join(said.strip().splitlines()[-5:])), raw)
        return raw
