"""Asking an AI: Codex, Claude Code, or a fake that calls nobody.

`make` picks the program the student chose, found by `cli_find` at its full
path, with the model the settings name (none by default). `base.call` is the one
way to use it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from .. import cli_find
from . import base
from .base import AgentError, Reply, call
from .claude import ClaudeAgent
from .codex import CodexAgent
from .fake import FakeAgent

__all__ = ["AgentError", "Reply", "call", "make", "ClaudeAgent", "CodexAgent", "FakeAgent"]


def make(tool: str, *, app_home: Path | None = None, manual: str | None = None,
         env: Mapping[str, str] | None = None, home: Path | None = None,
         scenario: str | None = None) -> base.Agent:
    """The agent for ``tool`` ("codex", "claude" or "fake")."""
    if tool == "fake":
        return FakeAgent(scenario)
    if tool not in cli_find.TOOLS:
        raise ValueError(f"unknown AI program: {tool}")
    found = cli_find.find(tool, app_home=app_home, manual=manual, env=env, home=home)
    if found is None:
        raise base.StartError(f"{tool} was not found in any of the known folders")
    chosen = base.load_settings(app_home)[tool]
    child = dict(os.environ if env is None else env)
    if tool == "codex":
        return CodexAgent(found.path, model=chosen.get("model", ""), env=child)
    return ClaudeAgent(found.path, model=chosen.get("model", ""), effort=chosen.get("effort", ""), env=child)
