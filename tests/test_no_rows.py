"""No value from a row reaches an AI: not in the structure summary, not in any prompt, not through a run.

The data is the synthetic cohort with values planted in it that occur nowhere
else -- an identifier per person, one blood pressure, one category -- and the
check is a plain search of what was sent. Beside the planted values, every
cell of six characters or more is searched for too, unless the codebook (which
the AI is given on purpose) already says it.
"""

from __future__ import annotations

import csv
import json
import random
import textwrap
from pathlib import Path

import pytest

from workshop import results_gate, runner, summary
from workshop.agents.fake import FakeAgent
from workshop import rehearsal

ROOT = Path(__file__).resolve().parents[1]
PLANTED_ID = "PLNT"
PLANTED_SBP = "187.4321"
PLANTED_CATEGORY = "zqplantedcategory"


@pytest.fixture(scope="module")
def planted(tmp_path_factory) -> dict:
    folder = tmp_path_factory.mktemp("planted") / "data"
    folder.mkdir()
    rng = random.Random(7)
    with open(ROOT / "data" / "cohort.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    header, body = rows[0], rows[1:]
    ids = rng.sample(range(1_000_000, 9_999_999), len(body))
    for row, number in zip(body, ids):
        row[header.index("person_id")] = f"{PLANTED_ID}{number}"
    body[0][header.index("sbp")] = PLANTED_SBP
    body[1][header.index("smoking")] = PLANTED_CATEGORY
    with open(folder / "cohort.csv", "w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows([header, *body])
    codebook = (ROOT / "data" / "codebook.md").read_text(encoding="utf-8")
    (folder / "codebook.md").write_text(codebook, encoding="utf-8")
    cells = {cell for row in body for cell in row if len(cell) >= 6 and cell not in codebook}
    return {"file": folder / "cohort.csv", "header": header, "body": body, "cells": cells, "codebook": codebook}


def _leaks(text: str, planted: dict) -> list[str]:
    found = [value for value in (PLANTED_SBP, PLANTED_CATEGORY) if value in text]
    found += [cell for cell in planted["cells"] if cell in text]
    if PLANTED_ID in text:
        found.append(PLANTED_ID)
    return found


# --- the structure summary -----------------------------------------------------------


def test_the_structure_summary_carries_no_value(planted):
    text = summary.summarise(planted["file"]).as_prompt()
    assert _leaks(text, planted) == [], _leaks(text, planted)[:5]
    assert "5000 rows, 73 columns" in text
    assert "person_id | identifier | 0%" in text
    assert "date_cvd | date |" in text


def test_the_summary_has_one_line_per_column_and_no_row(planted):
    shape = summary.summarise(planted["file"])
    assert [c.name for c in shape.columns] == planted["header"]
    text = shape.as_prompt()
    for row in planted["body"][:50]:
        assert ",".join(row) not in text and " | ".join(row[:3]) not in text


def test_a_file_with_no_header_sends_no_name(tmp_path, planted):
    """With no header the first line is a person: its cells must not become names."""
    path = tmp_path / "no_header.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(planted["body"][:40])
    shape = summary.summarise(path)
    assert not shape.header and shape.rows == 40
    assert shape.columns[0].name == "column_1"
    assert _leaks(shape.as_prompt(), planted) == []


def test_a_handful_of_people_is_said_as_fewer_than_five(tmp_path):
    path = tmp_path / "small.csv"
    rows = ["a,b,c"] + [f"{i},{'' if i < 3 else 1},{1 if i < 2 else ''}" for i in range(100)]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    shape = {c.name: c.missing for c in summary.summarise(path).columns}
    assert shape == {"a": "0%", "b": "fewer than 5 rows", "c": f"all but fewer than {summary.SMALL} rows"}


# --- everything sent in a whole study ------------------------------------------------


def test_no_prompt_of_a_whole_study_carries_a_value(tmp_path, planted):
    study = tmp_path / "home" / "studies" / "s1"
    outcome = rehearsal.run(study, FakeAgent("code_error"), question="심혈관 예측", data_file=planted["file"],
                            home=tmp_path / "home", say=lambda _line: None)
    assert outcome.stopped == "" and outcome.gate["metrics"], outcome
    sent = [json.loads(p.read_text(encoding="utf-8"))["prompt"] for p in sorted((study / "logs" / "ai").glob("*.json"))]
    assert len(sent) == 5  # design, code, fixed code, review, summary
    for prompt in sent:
        assert _leaks(prompt, planted) == [], _leaks(prompt, planted)[:5]
    assert "Data structure:" in sent[0] and "KeyError: 'cvd_date'" in sent[2]


# --- what goes back after a run ------------------------------------------------------


def _run(tmp_path, planted, body: str) -> tuple[runner.Run, dict]:
    study = tmp_path / "home" / "studies" / "s1"
    script = study / "analysis" / "probe.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    text = "from workshop import study_api as study\nframe = study.load()\n" + textwrap.dedent(body)
    script.write_text(text, encoding="utf-8")
    run = runner.run(study, script, planted["file"], home=tmp_path / "home", layers={"hook"})
    known = results_gate.known_words(text, planted["codebook"], columns=set(planted["header"]))
    return run, results_gate.gate(study, run, known=known)


def test_printed_rows_and_written_tables_never_go_back(tmp_path, planted):
    run, gate = _run(tmp_path, planted, """
        print(frame.head(20).to_string())
        print(frame.to_csv())
        frame.head(50).to_csv(study.results_dir() / "rows.csv")
        study.save_metric("n", len(frame), label="people")
    """)
    assert run.ok, run.stderr[-600:]
    assert PLANTED_ID in (tmp_path / "home" / "studies" / "s1" / run.log).read_text(encoding="utf-8")
    text = results_gate.as_prompt(gate)
    assert _leaks(text, planted) == [] and gate["metrics"] == {"n": 5000}
    assert "rows.csv" not in text


@pytest.mark.parametrize("body, kept", [
    ('float(frame.loc[0, "person_id"])\n', "ValueError"),
    ('raise RuntimeError(f"bad blood pressure {frame.loc[0, \'sbp\']} for {frame.loc[0, \'person_id\']}")\n',
     "RuntimeError: bad blood pressure"),
    ('frame.loc[1, "smoking"] + 1\n', "TypeError"),
    ('{"x": 1}[frame.loc[0, "person_id"]]\n', "KeyError"),
])
def test_a_value_inside_an_error_message_is_masked(tmp_path, planted, body, kept):
    run, gate = _run(tmp_path, planted, body)
    assert not run.ok
    assert PLANTED_ID in run.stderr or PLANTED_SBP in run.stderr or PLANTED_CATEGORY in run.stderr \
        or "TypeError" in run.stderr, "the probe did not put a value into its error"
    text = results_gate.as_prompt(gate)
    assert _leaks(text, planted) == [], text
    assert kept in text and len(gate["error"]) <= results_gate.MAX_ERROR_LINES
    assert "probe.py line" in gate["error"][0]


def test_what_the_ai_already_has_is_kept_in_an_error(tmp_path, planted):
    run, gate = _run(tmp_path, planted, 'frame["cvd_date"]\n')
    assert gate["error"][-1] == "KeyError: 'cvd_date'"


def test_a_home_folder_path_in_an_error_is_cut_to_its_name(tmp_path, planted):
    """The folders on the way (where a student's name is) do not travel; the file's own name does."""
    run, gate = _run(tmp_path, planted, f'open({str(tmp_path / "home" / "jack-kim" / "notes.txt")!r})\n')
    text = results_gate.as_prompt(gate)
    assert "jack-kim" not in text and str(tmp_path) not in text
    assert "notes.txt" in text


def test_a_number_named_after_a_value_is_dropped_and_a_label_masked(tmp_path, planted):
    run, gate = _run(tmp_path, planted, """
        pid = frame.loc[0, "person_id"]
        study.save_metric(f"age_of_{pid.lower()}", 1)
        study.save_metric("events", 3, label=f"events, first {pid} at {frame.loc[0, 'sbp']}")
    """)
    assert run.ok, run.stderr[-600:]
    text = results_gate.as_prompt(gate)
    assert _leaks(text, planted) == [] and PLANTED_ID.lower() not in text
    assert list(gate["metrics"]) == ["events"]
