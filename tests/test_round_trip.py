"""One study with the fake AI and the real runner, from question to write-up.

The fake's script really runs on data/cohort.csv under the guard; what is
checked is the disk: the numbers and the figure it made, where the broken
branch stops and what it wrote down, and that nothing outside the study
folder changed while it ran.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from workshop import rehearsal, runner
from workshop.agents import base
from workshop.agents.fake import FakeAgent

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def place(tmp_path):
    """A pretend home holding a copy of the app's data and the studies folder."""
    home = tmp_path / "home"
    data = home / "app" / "data"
    data.mkdir(parents=True)
    for name in ("cohort.csv", "codebook.md"):
        shutil.copyfile(ROOT / "data" / name, data / name)
    (home / "Documents").mkdir()
    (home / "Documents" / "thesis.txt").write_text("mine", encoding="utf-8")
    return {"home": home, "data": data, "study": home / "app" / "studies" / "s1"}


def _tree(root: Path, skip: Path) -> dict[str, str]:
    """Every file under ``root`` but ``skip``, with a digest of its bytes."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and skip not in path.parents:
            out[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _study(place, scenario: str) -> rehearsal.Outcome:
    return rehearsal.run(place["study"], FakeAgent(scenario), question="기본 정보로 심혈관 질환을 예측할 수 있습니까?",
                         data_file=place["data"] / "cohort.csv", home=place["home"], say=lambda _line: None)


def _rows(study: Path, name: str) -> list[dict]:
    return [json.loads(line) for line in (study / name).read_text(encoding="utf-8").splitlines()]


def test_a_whole_study_makes_its_numbers_and_its_figure(place):
    outcome = _study(place, "ok")
    study = place["study"]
    assert outcome.stopped == ""
    metrics = json.loads((study / "results" / "metrics.json").read_text(encoding="utf-8"))
    assert set(metrics) == {"n", "events", "auroc_clinical", "auroc_with_proteins", "auroc_gain"}
    assert metrics["n"]["value"] == 5000 and metrics["auroc_clinical"]["value"] > 0.6
    assert metrics["auroc_with_proteins"]["value"] > metrics["auroc_clinical"]["value"]
    figure = study / "results" / "figures" / "roc_curve.png"
    assert figure.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert [s["stage"] for s in outcome.stages] == ["design", "code", "review", "summary"]
    assert outcome.missing_numbers == []
    written = json.loads((study / "summary.json").read_text(encoding="utf-8"))
    assert str(metrics["auroc_clinical"]["value"]) in written["summary"]["results"]


def test_a_script_that_never_works_stops_after_two_more_tries_and_says_so(place):
    outcome = _study(place, "code_broken")
    study = place["study"]
    assert "3번 실패" in outcome.stopped
    assert [r.outcome for r in outcome.runs] == ["failed"] * runner.MAX_FAILURES
    assert [r["outcome"] for r in _rows(study, runner.RUNS_LOG)] == ["failed"] * 3
    assert [e["stage"] for e in _rows(study, f"logs/{base.LEDGER}")] == ["design", "code", "code", "code"]
    assert sorted(p.name for p in (study / "analysis").iterdir()) == [f"analysis_{n}.py" for n in (1, 2, 3)]
    assert all((study / f"logs/run_{n}.log").is_file() for n in (1, 2, 3))
    assert outcome.gate["error"][-1] == "KeyError: 'cvd_date'"
    # Nothing further is run, whoever asks.
    later = runner.run(study, study / "analysis" / "analysis_3.py", place["data"] / "cohort.csv",
                       home=place["home"])
    assert later.outcome == "refused"


def test_a_fix_after_one_failure_finishes_the_study(place):
    outcome = _study(place, "code_error")
    assert outcome.stopped == "" and [r.outcome for r in outcome.runs] == ["failed", "ok"]


def test_a_script_that_does_not_compile_is_refused_then_fixed(place):
    outcome = _study(place, "syntax")
    assert outcome.stopped == "" and [r.outcome for r in outcome.runs] == ["syntax", "ok"]
    assert not (place["study"] / "analysis" / "analysis_1.py").exists()


def test_an_invented_number_is_shown_as_not_found(place):
    outcome = _study(place, "wrong_number")
    assert [m["number"] for m in outcome.missing_numbers] == ["23%"]


@pytest.mark.parametrize("scenario", ["ok", "code_broken"])
def test_nothing_outside_the_study_folder_changes(place, scenario, app_home):
    home_before = _tree(place["home"], place["study"])
    app_before = _tree(app_home, place["study"])
    repo_data = hashlib.sha256((ROOT / "data" / "cohort.csv").read_bytes()).hexdigest()
    _study(place, scenario)
    assert _tree(place["home"], place["study"]) == home_before
    assert _tree(app_home, place["study"]) == app_before
    assert hashlib.sha256((ROOT / "data" / "cohort.csv").read_bytes()).hexdigest() == repo_data
    assert (place["study"] / "logs").is_dir()


def test_the_codebook_says_how_a_script_reads_and_saves():
    """The codebook is what the AI designs from, and its usage section is the
    one way a script gets at the data and saves results -- held to the module."""
    from workshop import study_api

    text = (ROOT / "data" / "codebook.md").read_text(encoding="utf-8")
    for call in ("from workshop import study_api as study", "study.load()", "study.save_metric(",
                 "study.save_figure("):
        assert call in text, call
    for name in ("load", "save_metric", "save_figure"):
        assert callable(getattr(study_api, name))
    assert "results/metrics.json" in text and "print" in text
