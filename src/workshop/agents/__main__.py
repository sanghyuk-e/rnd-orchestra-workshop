"""One study with the fake AI, from question to write-up, and what it left behind.

    uv run python -m workshop.agents                          # 정상
    uv run python -m workshop.agents --scenario code_broken   # one of fake.SCENARIOS
    uv run python -m workshop.agents --question "운동과 당뇨"
    uv run python -m workshop.agents --revise                 # 관문에서 한 번 「방법을 바꿔 다시」

Only the fake: this is for rehearsing and for seeing the record, and calls no
AI. The study goes through the app's own flow (`workshop.flow`, through
`workshop.rehearsal`), with the four stages' real prompts, and the analysis
script it writes is really run, under the guard, on the synthetic cohort. The
gate after the review is answered 「그대로 정리」, or 「방법을 바꿔 다시」 once
with ``--revise``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .. import flow, paths, procs, rehearsal, runner
from . import base
from .fake import SCENARIOS, FakeAgent


def main(argv: list[str] | None = None) -> int:
    procs.utf8_stdio()
    parser = argparse.ArgumentParser(description="one study with the fake AI")
    parser.add_argument("--scenario", choices=SCENARIOS, default="ok")
    parser.add_argument("--question", default="기본 정보로 심혈관 질환을 예측할 수 있습니까?")
    parser.add_argument("--study", type=Path, help="folder to write into (default: a new one under studies/)")
    parser.add_argument("--data", type=Path, help="the data file (default: data/cohort.csv)")
    parser.add_argument("--revise", action="store_true", help="answer the gate once with 방법을 바꿔 다시")
    args = parser.parse_args(argv)

    study = args.study or flow.new_folder(paths.studies_dir(), f"fake-{datetime.now():%Y%m%d-%H%M%S}")
    print(f"연구 폴더: {study}")
    print(runner.GUARD_NOTE)
    if sys.platform == "win32":  # pragma: no cover - Windows
        print(runner.WINDOWS_NOTE)
    outcome = rehearsal.run(study, FakeAgent(args.scenario), question=args.question, data_file=args.data,
                            choices=("revise",) if args.revise else ())

    print("\n기록 (logs/ai_calls.jsonl):")
    ledger = study / "logs" / base.LEDGER
    for raw in ledger.read_text(encoding="utf-8").splitlines() if ledger.is_file() else []:
        entry = json.loads(raw)
        print(f"  {entry['n']:>2} {entry['stage']:<8} 시도 {entry['attempt']} {entry['outcome']:<14} "
              f"{entry['seconds']:>5}s 종료 {entry['exit_code']}")
    if outcome.gate and outcome.gate["metrics"]:
        print("\n저장된 숫자 (results/metrics.json):")
        for name, value in outcome.gate["metrics"].items():
            print(f"  {name} = {value}")
    if outcome.missing_numbers:
        print("\n찾지 못한 숫자 (정리 글에 있지만 저장된 숫자에 없음):")
        for item in outcome.missing_numbers:
            print(f"  {item['number']} — {item['section']}: {item['sentence']}")
    elif not outcome.stopped:
        print("\n정리 글의 숫자는 모두 저장된 숫자에서 찾았습니다.")
    print(f"\n걸린 시간 {outcome.seconds}초")
    files = sorted(p.relative_to(study).as_posix() for p in study.rglob("*")
                   if p.is_file() and ".cache" not in p.relative_to(study).parts)
    print("만들어진 파일:")
    for name in files:
        print(f"  {name}")
    if outcome.stopped:
        print(f"\n멈춤: {outcome.stopped}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
