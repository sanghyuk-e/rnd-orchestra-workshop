"""One study on the command line, through the app's own flow: `flow.Study`, start to finish.

The thin entrance `python -m workshop.agents` and the tests use. Nothing about
the study is decided here: the stages, their prompts, the limits and the gate
are `flow`'s. The one thing a command line has to do for itself is answer the
gate, which on the page is the student's: here it is answered from
``choices`` in order (`flow.CHOICES`), and with 「그대로 정리」 (``write_up``)
once they run out, so a rehearsal always reaches its write-up or its stop.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import flow, runner


@dataclass
class Outcome:
    study: Path
    #: One entry per stage asked: stage, attempts, calls used so far, notice.
    stages: list[dict] = field(default_factory=list)
    runs: list[runner.Run] = field(default_factory=list)
    #: What `results_gate` let back after the last run.
    gate: dict | None = None
    missing_numbers: list[dict] = field(default_factory=list)
    #: Empty when the study reached its write-up; otherwise why it stopped.
    stopped: str = ""
    seconds: float = 0.0
    #: `study.json` as the study left it.
    state: dict = field(default_factory=dict)


def run(study: str | Path, agent, *, question: str, data_file: str | Path | None = None,
        home: str | Path | None = None, layers: Collection[str] | None = None,
        timeout: float = runner.TIMEOUT_S, say: Callable[[str], None] = print,
        choices: Sequence[str] = (), limits: flow.Limits | None = None) -> Outcome:
    started = time.monotonic()
    limits = limits or flow.Limits(script_s=float(timeout))
    s = flow.Study.create(Path(study), agent, question=question, data_file=data_file, home=home, layers=layers,
                          limits=limits, say=say)
    s.run()
    answers = list(choices)
    while s.status == "gate":
        choice = answers.pop(0) if answers else "write_up"
        problem = flow.revise_problem(flow.base.calls_used(s.folder), s.limits.calls) if choice == "revise" else ""
        if problem:
            # The page does not offer the button then; the command line says why and writes up.
            say(f"[gate] {problem}")
            choice = "write_up"
        say(f"[gate] {choice}")
        s.decide(choice)
        s.run()
    state = s.state
    return Outcome(
        study=s.folder,
        stages=s.asked,
        runs=s.runs,
        gate=state["stages"]["code"].get("results"),
        missing_numbers=state["stages"]["summary"].get("missing_numbers", []),
        stopped=state.get("stopped", ""),
        seconds=round(time.monotonic() - started, 2),
        state=state,
    )
