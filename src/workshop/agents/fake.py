"""A pretend AI that walks the four stages without calling any.

For tests and for rehearsing a class: it answers each stage with a fixed reply
written for this cohort (example 1 of data/README.md -- whatever the question
was, which its design says), and on request it fails the ways a real one does.

A scenario is chosen by a tag anywhere in the prompt -- the student's question
carries it -- or by ``FakeAgent(scenario=...)``, or ``WORKSHOP_FAKE_SCENARIO``:

==================  ==========================================================
``[BAD_JSON]``      the first reply is cut-off JSON; the retry is whole
``[LEAK]``          the design's fields arrive as tags inside ``question``;
                    read back without a retry
``[LEAK_BROKEN]``   the same, with text no field owns -- retried, then cut
                    off and handed on with a notice
``[LIMIT]``         every call answers with Codex's usage-limit sentence
``[CODE_ERROR]``    the first script fails when run; the fix works
``[CAP]``           the script fails every time, so fixing it reaches the
                    study's call cap
``[REVISE]``        the result review recommends changing the method
``[CODE_BROKEN]``   the script fails every time it is run; the runner stops
                    it after the first run and two more
``[SYNTAX]``        the first script does not compile and is refused before
                    it is saved; the fix works
``[WRONG_NUMBER]``  the write-up prints a number no saved result holds
==================  ==========================================================

Copied in spirit from rnd-orchestra `workers/fake_worker.py` @ b86d511 (one
fixture per schema, scenario tags in the question); none of its text is reused.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import base
from .schemas import stage_of

SCENARIOS = ("ok", "bad_json", "leak", "leak_broken", "limit", "code_error", "cap", "revise",
             "code_broken", "syntax", "wrong_number")

#: What Codex says at its usage limit (the research edition's recorded wording).
LIMIT_TEXT = ("You've hit your usage limit. Upgrade to Plus to continue using Codex "
              "(https://chatgpt.com/explore/plus), or try again at Jan 1st, 2027 9:00 AM.")

#: Tokens per stage, about what one call of that stage costs (input includes the CLI's own instructions).
FAKE_TOKENS = {
    "design": {"input": 15500, "cached": 9088, "output": 900, "reasoning": 0},
    "code": {"input": 17000, "cached": 9088, "output": 1600, "reasoning": 0},
    "review": {"input": 14000, "cached": 9088, "output": 600, "reasoning": 0},
    "summary": {"input": 14500, "cached": 9088, "output": 800, "reasoning": 0},
}

DESIGN: dict[str, Any] = {
    "feasible": True,
    "question": "기본 임상 정보로 심혈관 질환을 예측할 수 있는가, 혈중 단백질 40개를 더하면 예측이 나아지는가",
    "closer_question": "",
    "outcome": "date_cvd",
    "comparison": "기본 임상 모델과, 거기에 혈중 단백질 40개를 더한 모델의 AUROC 를 비교합니다.",
    "exposures": [f"prot_{i:02d}" for i in range(1, 41)],
    "covariates": ["age", "sex", "smoking", "sbp", "ldl", "hdl", "hx_diabetes", "family_history_cvd"],
    "population": "등록한 5,000명 전체. 추적 중 심혈관 질환이 처음 생겼는지를 결과로 봅니다.",
    "method": "로지스틱 회귀로 기본 임상 모델과 단백질을 더한 모델을 만들고, 나눠 둔 30% 에서 AUROC 를 비교합니다.",
    "success_criteria": ["기본 모델의 AUROC 가 0.65 이상", "단백질을 더한 모델의 AUROC 가 기본 모델보다 높음"],
    "cautions": ["가짜 AI 의 답입니다: 질문과 상관없이 정해진 예시로 설계합니다.",
                 "추적 기간이 사람마다 달라 「사건이 있었나」만 보면 오래 추적한 사람이 유리합니다."],
}

#: The analysis script. It reads and saves through `workshop.study_api`, the one
#: path an analysis script has, and really runs on data/cohort.csv under the
#: guarded runner: five named numbers and one figure.
GOOD_SCRIPT = '''"""Example 1: CVD from clinical information, then with the 40 proteins."""
import matplotlib.pyplot as plt
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import RocCurveDisplay, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from workshop import study_api as study

frame = study.load()
frame["event"] = frame["date_cvd"].notna().astype(int)
frame["male"] = (frame["sex"] == "male").astype(int)
frame["current"] = (frame["smoking"] == "current").astype(int)
frame["former"] = (frame["smoking"] == "former").astype(int)
CLINICAL = ["age", "male", "current", "former", "sbp", "ldl", "hdl", "hx_diabetes", "family_history_cvd"]
PROTEINS = [f"prot_{i:02d}" for i in range(1, 41)]

train, test = train_test_split(frame, test_size=0.3, random_state=0, stratify=frame["event"])


def predicted(features):
    model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=2000))
    model.fit(train[features], train["event"])
    return model.predict_proba(test[features])[:, 1]


clinical = predicted(CLINICAL)
with_proteins = predicted(CLINICAL + PROTEINS)
auroc_clinical = round(float(roc_auc_score(test["event"], clinical)), 3)
auroc_with_proteins = round(float(roc_auc_score(test["event"], with_proteins)), 3)

study.save_metric("n", len(frame), label="people in the cohort")
study.save_metric("events", int(frame["event"].sum()), label="people with a first CVD event")
study.save_metric("auroc_clinical", auroc_clinical, label="AUROC, clinical model, 30% test split", decimals=3)
study.save_metric("auroc_with_proteins", auroc_with_proteins, label="AUROC, clinical + 40 proteins", decimals=3)
study.save_metric("auroc_gain", round(auroc_with_proteins - auroc_clinical, 3), label="AUROC gain", decimals=3)

fig, ax = plt.subplots(figsize=(5, 5))
RocCurveDisplay.from_predictions(test["event"], clinical, name="clinical", ax=ax)
RocCurveDisplay.from_predictions(test["event"], with_proteins, name="clinical + proteins", ax=ax)
ax.plot([0, 1], [0, 1], linestyle="--", color="grey")
study.save_figure(fig, "roc_curve")
'''

#: The same script with the outcome column misspelled: fails with a KeyError when run.
BAD_SCRIPT = GOOD_SCRIPT.replace('frame["date_cvd"]', 'frame["cvd_date"]')
assert BAD_SCRIPT != GOOD_SCRIPT

#: The same script with a bracket left open: Python cannot compile it, so it is
#: refused before it is saved (`script_check`).
SYNTAX_SCRIPT = GOOD_SCRIPT.replace('CLINICAL = ["age",', 'CLINICAL = [["age",')
assert SYNTAX_SCRIPT != GOOD_SCRIPT


def code_reply(script: str) -> dict[str, Any]:
    return {
        "script": script,
        "explanation": "자료를 읽고 심혈관 사건 여부를 만든 뒤, 70% 로 두 모델을 맞추고 30% 에서 AUROC 를 잽니다.",
        "metrics": ["n", "events", "auroc_clinical", "auroc_with_proteins", "auroc_gain"],
        "figures": ["roc_curve.png"],
    }


def review_reply(revise: bool) -> dict[str, Any]:
    return {
        "summary": "기본 모델이 심혈관 질환을 어느 정도 가려내고, 단백질을 더하면 AUROC 가 조금 오릅니다.",
        "checks": [
            {"item": "leakage", "status": "ok", "note": "결과 날짜는 모델의 입력에 들어가지 않았습니다."},
            {"item": "split", "status": "ok", "note": "70/30 으로 나눈 뒤 평가는 30% 에서만 했습니다."},
            {"item": "events", "status": "ok", "note": "사건 수가 변수 수의 열 배를 넘습니다."},
            {"item": "baseline", "status": "ok", "note": "기본 임상 모델과 비교했습니다."},
            {"item": "overclaim", "status": "problem" if revise else "ok",
             "note": "추적 기간 차이를 다루지 않았습니다." if revise else "숫자를 넘어서는 주장이 없습니다."},
        ],
        "recommendation": "revise" if revise else "write_up",
        "revise_note": "추적 기간이 다르므로 Cox 모형이나 고정 기간 결과로 바꿔 보십시오." if revise else "",
    }


_METRIC = re.compile(r'"(auroc_clinical|auroc_with_proteins|auroc_gain|events|n)"\s*:\s*(-?\d+(?:\.\d+)?)')


def summary_reply(prompt: str) -> dict[str, Any]:
    found = dict(_METRIC.findall(prompt))
    if {"auroc_clinical", "auroc_with_proteins"} <= set(found):
        results = (f"기본 모델의 AUROC 는 {found['auroc_clinical']}, 단백질을 더한 모델은 "
                   f"{found['auroc_with_proteins']} 였습니다.")
    else:
        results = "저장된 결과 숫자를 받지 못해 숫자를 적지 않았습니다."
    return {
        "title": "기본 임상 정보와 혈중 단백질로 본 심혈관 질환 예측",
        "background": "심혈관 질환을 미리 가려내면 예방할 기회가 생깁니다.",
        "methods": "합성 코호트 5,000명을 학습용과 평가용으로 나눠 로지스틱 회귀 두 모델을 비교했습니다.",
        "results": results,
        "limitations": "합성 자료이며, 추적 기간 차이를 고려하지 않았습니다.",
        "conclusion": "단백질은 기본 모델에 조금 더할 뿐입니다.",
    }


def scenario_of(prompt: str, given: str | None = None) -> str:
    if given:
        return given
    for name in SCENARIOS[1:]:
        if f"[{name.upper()}]" in prompt:
            return name
    return os.environ.get("WORKSHOP_FAKE_SCENARIO", "") or "ok"


class FakeAgent(base.Agent):
    name = "fake"

    def __init__(self, scenario: str | None = None, *, delay: float | None = None) -> None:
        if scenario is not None and scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; one of {SCENARIOS}")
        self.scenario = scenario
        self.delay = float(os.environ.get("WORKSHOP_FAKE_DELAY", "0") or 0) if delay is None else delay

    def ask(self, *, stage: str, instructions: str, prompt: str, schema: type[BaseModel],
            cwd: Path, timeout: float) -> base.RawReply:
        if self.delay:
            time.sleep(self.delay)
        stage = stage_of(schema)
        scenario = scenario_of(prompt, self.scenario)
        retry = base.REPAIR_HEADING in prompt
        fixing = base.CODE_FIX_HEADING in prompt
        raw = base.RawReply(exit_code=0, seconds=self.delay, tokens=dict(FAKE_TOKENS[stage]),
                            meta={"scenario": scenario})

        if scenario == "limit":
            raw.exit_code, raw.tokens = 1, {}
            hit = base.limit_in(LIMIT_TEXT)
            assert hit is not None
            raise base.with_raw(hit, raw)

        if stage == "design":
            reply = dict(DESIGN)
            if scenario in ("leak", "leak_broken") and not (scenario == "leak" and retry):
                tail = (f"</question> <population>{reply['population']}</population> "
                        f"<method>{reply['method']}</method>")
                reply["population"], reply["method"] = "", ""
                if scenario == "leak_broken":
                    # Text no field owns: cannot be read back. The fields it carried are
                    # still whole in the reply, so cutting the tail leaves a valid design.
                    reply["population"], reply["method"] = DESIGN["population"], DESIGN["method"]
                    tail += " 그리고 끝에 남은 말 </StructuredOutput>"
                reply["question"] = f"{reply['question']}{tail}"
        elif stage == "code":
            failing = scenario in ("cap", "code_broken") or (scenario == "code_error" and not fixing)
            script = BAD_SCRIPT if failing else GOOD_SCRIPT
            if scenario == "syntax" and not fixing:
                script = SYNTAX_SCRIPT
            reply = code_reply(script)
        elif stage == "review":
            reply = review_reply(scenario == "revise")
        else:
            reply = summary_reply(prompt)
            if scenario == "wrong_number":
                reply["results"] += " 단백질을 더하면 위험이 23% 줄었습니다."

        raw.text = json.dumps(reply, ensure_ascii=False)
        if scenario == "bad_json" and not retry:
            raw.text = raw.text[: len(raw.text) // 2]
        return raw
