"""One study from question to write-up, on the command line: design, code, run, review, summary.

The pieces of this bundle put together once -- the structure summary into the
prompts, the script saved through `script_check` and run through the guarded
`runner`, only `results_gate` going back to the AI, the write-up held to the
saved numbers by `check_numbers`. The study flow with the human gate and the
page is the next bundle's; the instructions here are placeholders until its
four prompts exist.

A failed run is handed back with `results_gate`'s two lines for a fix, until
`runner.MAX_FAILURES` -- the first run and two more -- is spent. Then the study
stops, and `logs/script_runs.jsonl` says why.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

from . import check_numbers, paths, results_gate, runner, study_api
from . import summary as structure
from .agents import base

INSTRUCTIONS = {
    "design": "Design a study for the question below, using only the columns of the codebook.",
    "code": "Write one Python script that carries the design out.",
    "review": "Review the results for leakage, the split, the number of events, a baseline and overclaiming.",
    "summary": "Write a short summary. Every number must come from the saved numbers.",
}


@dataclass
class Outcome:
    study: Path
    stages: list[dict] = field(default_factory=list)
    runs: list[runner.Run] = field(default_factory=list)
    gate: dict | None = None
    missing_numbers: list[dict] = field(default_factory=list)
    #: Empty when the study reached its write-up; otherwise why it stopped.
    stopped: str = ""
    seconds: float = 0.0


def _ask(agent, stage: str, prompt: str, study: Path, outcome: Outcome, say) -> base.Reply:
    reply = base.call(agent, stage=stage, instructions=INSTRUCTIONS[stage], prompt=prompt, study_dir=study)
    outcome.stages.append({"stage": stage, "attempts": reply.attempts, "calls_used": reply.calls_used,
                           "notice": reply.notice})
    say(f"[{stage}] AI 호출 {reply.attempts}회 · 이 연구에서 지금까지 {reply.calls_used}회")
    return reply


def run(study: str | Path, agent, *, question: str, data_file: str | Path | None = None,
        home: str | Path | None = None, layers: Collection[str] | None = None,
        timeout: float = runner.TIMEOUT_S, say: Callable[[str], None] = print) -> Outcome:
    started = time.monotonic()
    study = Path(study)
    study.mkdir(parents=True, exist_ok=True)
    data_file = Path(data_file) if data_file else paths.data_dir() / "cohort.csv"
    codebook = (data_file.parent / "codebook.md").read_text(encoding="utf-8") \
        if (data_file.parent / "codebook.md").is_file() else ""
    shape = structure.summarise(data_file)
    columns = {c.name for c in shape.columns}
    context = f"Question: {question}\n\nCodebook:\n{codebook}\n\nData structure:\n{shape.as_prompt()}"
    outcome = Outcome(study)
    try:
        design = _ask(agent, "design", context, study, outcome, say)
        design_text = json.dumps(design.value.model_dump(), ensure_ascii=False)
        code_prompt = f"{context}\nDesign:\n{design_text}\n\n{study_api.GUIDE}"
        reply = _ask(agent, "code", code_prompt, study, outcome, say)
        while True:
            script = reply.value.script
            saved, refused = runner.save_script(study, script)
            attempt = refused or runner.run(study, saved, data_file, timeout=timeout, home=home, layers=layers)
            outcome.runs.append(attempt)
            known = results_gate.known_words(script, codebook, columns=columns)
            outcome.gate = results_gate.gate(study, attempt, known=known)
            say(f"[run {attempt.n}] {attempt.outcome} · 종료 {attempt.exit_code} · {attempt.seconds}초 · "
                f"보호 {' + '.join(attempt.guards) or '-'} · 숫자 {len(outcome.gate['metrics'])}개 · "
                f"그림 {len(outcome.gate['figures'])}개")
            for line in outcome.gate["error"]:
                say(f"         {line}")
            if attempt.ok:
                break
            if attempt.outcome == "refused" or runner.attempts_left(study) == 0:
                outcome.stopped = (attempt.message if attempt.outcome == "refused" else
                                   f"코드 실행이 {runner.MAX_FAILURES}번 실패해 멈췄습니다. 기록: {runner.RUNS_LOG}")
                return outcome
            fix = (f"{code_prompt}\n\n{base.CODE_FIX_HEADING}\n{results_gate.as_prompt(outcome.gate)}\n"
                   f"The script you wrote:\n{script}")
            reply = _ask(agent, "code", fix, study, outcome, say)
        results = results_gate.as_prompt(outcome.gate)
        _ask(agent, "review", f"Design:\n{design_text}\n\n{results}", study, outcome, say)
        written = _ask(agent, "summary", f"Design:\n{design_text}\n\n{results}", study, outcome, say)
    except base.AgentError as exc:
        outcome.stopped = exc.text
        return outcome
    finally:
        outcome.seconds = round(time.monotonic() - started, 2)
    sections = written.value.model_dump()
    outcome.missing_numbers = check_numbers.check(
        {k: v for k, v in sections.items() if k != "title"}, outcome.gate["metrics"])
    (study / "summary.json").write_text(json.dumps(
        {"summary": sections, "missing_numbers": outcome.missing_numbers}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    outcome.seconds = round(time.monotonic() - started, 2)
    return outcome
