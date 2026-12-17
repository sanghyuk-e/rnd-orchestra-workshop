"""The four stages' prompts: what each must say, and the one shape none may have.

The shape is a word in angle brackets. In the research edition (v0.4.9) a
prompt that showed a placeholder that way led the model to write its own
reply's fields as tags, and they reached the screen (`agents/leak.py`). An
example here is always a real value.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from workshop import flow, prompts, rehearsal, study_api
from workshop.agents.fake import FakeAgent

ROOT = Path(__file__).resolve().parents[1]

#: Anything a model could take for a tag: a bracket opening onto a letter, a slash or an exclamation mark.
TAG = re.compile(r"<[A-Za-z/!]")


@pytest.mark.parametrize("stage", prompts.STAGES)
def test_no_instructions_carry_a_tag(stage):
    text = prompts.instructions(stage)
    assert not TAG.search(text), TAG.search(text).group(0)


@pytest.mark.parametrize("stage", prompts.STAGES)
def test_the_instructions_are_english_and_ask_for_korean(stage):
    text = prompts.instructions(stage)
    hangul = sum(1 for ch in text if "가" <= ch <= "힣")
    assert hangul < 30, f"{stage}: {hangul} Hangul letters in English instructions"
    assert "in Korean" in text and "합니다" in text


def test_the_code_stage_carries_the_helper_guide_word_for_word():
    text = prompts.instructions("code")
    assert study_api.GUIDE.rstrip("\n") in text
    assert prompts.GUIDE_MARK not in text
    for rule in ("One file, one script", "120 seconds", "study.save_metric", "study.save_figure", "study.load()"):
        assert rule in text, rule


def test_the_design_stage_asks_for_the_four_things_a_design_names():
    text = prompts.instructions("design")
    for item in ("Outcome", "Comparison", "Adjustment", "Sample", "columns of the codebook"):
        assert item in text, item
    assert "feasible" in text and "closer_question" in text
    assert prompts.PREVIOUS_HEADING in text, "what a second round is told to look for"


def test_the_review_stage_checks_the_five_things():
    text = prompts.instructions("review")
    for item in ("`leakage`", "`split`", "`events`", "`baseline`", "`overclaim`"):
        assert item in text, item
    assert "`write_up`" in text and "`revise`" in text


def test_the_summary_stage_quotes_saved_numbers_only():
    text = prompts.instructions("summary")
    assert "Quote only saved numbers" in text and "Compute nothing" in text


def test_the_codebook_loses_its_fold_markup_and_keeps_its_words():
    codebook = (ROOT / "data" / "codebook.md").read_text(encoding="utf-8")
    assert "<details>" in codebook, "the test no longer sees the markup it removes"
    plain = prompts.plain_codebook(codebook)
    assert not TAG.search(plain)
    assert "`load()` 는 이름이" in plain and "자세히" in plain


@pytest.mark.parametrize("scenario,choices,calls", [
    ("code_error", (), 5),           # design, code, the failed run's fix, review, summary
    ("revise", ("revise",), 7),      # ...and a second design with the review in it
])
def test_no_prompt_a_whole_study_sent_carries_a_tag(tmp_path, scenario, choices, calls):
    data = tmp_path / "data"
    data.mkdir()
    for name in ("cohort.csv", "codebook.md"):
        shutil.copyfile(ROOT / "data" / name, data / name)
    outcome = rehearsal.run(tmp_path / "s", FakeAgent(scenario), question="심혈관 질환 예측",
                            data_file=data / "cohort.csv", say=lambda _line: None, choices=choices)
    assert outcome.state["status"] == "done"
    sent = [flow.call_record(outcome.study, n)["prompt"] for n in range(1, calls + 1)]
    assert flow.call_record(outcome.study, calls + 1) is None
    for text in sent:
        assert not TAG.search(text), TAG.search(text).group(0)
