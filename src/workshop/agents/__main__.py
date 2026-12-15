"""Walk the four stages with the fake AI and show what each call left behind.

    uv run python -m workshop.agents                      # 정상
    uv run python -m workshop.agents --scenario bad_json  # one of fake.SCENARIOS
    uv run python -m workshop.agents --question "운동과 당뇨"

Only the fake: this is for rehearsing and for seeing the record, and calls no
AI. It does not run the analysis script either -- the guarded runner is the
next bundle's -- so the summary has no numbers to quote. The prompts here are
placeholders; the stages' real prompts come with the study flow.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .. import paths, procs
from . import base
from .fake import SCENARIOS, FakeAgent

ROOT = Path(__file__).resolve().parents[3]

PLACEHOLDER = {
    "design": "Design a study for the question below, using only the columns of the codebook.",
    "code": "Write one Python script that carries the design out and saves its numbers.",
    "review": "Review the results for leakage, the split, the number of events, a baseline and overclaiming.",
    "summary": "Write a short summary. Every number must come from the saved results.",
}


def _codebook() -> str:
    try:
        return (ROOT / "data" / "codebook.md").read_text(encoding="utf-8")
    except OSError:
        return "(codebook not found)"


def _new_folder(parent: Path, name: str) -> Path:
    """``parent/name``, or ``name-2``, ``-3``, ... -- never a folder that is already there."""
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        candidate = parent / (name if n == 1 else f"{name}-{n}")
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(f"no free folder name for {name}")


def main(argv: list[str] | None = None) -> int:
    procs.utf8_stdio()
    parser = argparse.ArgumentParser(description="the four stages with the fake AI")
    parser.add_argument("--scenario", choices=SCENARIOS, default="ok")
    parser.add_argument("--question", default="기본 정보로 심혈관 질환을 예측할 수 있습니까?")
    parser.add_argument("--study", type=Path, help="folder to write into (default: a new one under studies/)")
    args = parser.parse_args(argv)

    study = args.study or _new_folder(paths.studies_dir(), f"fake-{datetime.now():%Y%m%d-%H%M%S}")
    agent = FakeAgent(args.scenario)
    context = f"Question: {args.question}\n\nCodebook:\n{_codebook()}"
    print(f"연구 폴더: {study}")
    previous = ""
    for stage in ("design", "code", "review", "summary"):
        try:
            reply = base.call(agent, stage=stage, instructions=PLACEHOLDER[stage],
                              prompt=f"{context}\n\n{previous}", study_dir=study)
        except base.AgentError as exc:
            print(f"[{stage}] 멈춤: {exc.text}")
            if exc.detail:
                print(f"         자세히: {exc.detail[:200]}")
            break
        body = reply.value.model_dump()
        line = json.dumps(body, ensure_ascii=False)
        print(f"[{stage}] 시도 {reply.attempts}회 · 지금까지 {reply.calls_used}회 · {line[:110]}…")
        if reply.notice:
            print(f"         알림: {reply.notice}")
        previous = f"Previous stage ({stage}):\n{line}"
    print("\n기록 (logs/ai_calls.jsonl):")
    for raw in (study / "logs" / base.LEDGER).read_text(encoding="utf-8").splitlines():
        entry = json.loads(raw)
        print(f"  {entry['n']:>2} {entry['stage']:<8} 시도 {entry['attempt']} {entry['outcome']:<14} "
              f"{entry['seconds']:>5}s 종료 {entry['exit_code']} 토큰 {entry['tokens']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
