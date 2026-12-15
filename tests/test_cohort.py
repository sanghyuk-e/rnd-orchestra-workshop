"""data/cohort.csv: the same bytes from the seed, the codebook's columns, and the
five planted answers (tests/cohort_checks.py computes them).

The ranges are wide enough to be about the *finding* -- "proteins add a little",
"the association goes once BMI is in the model" -- and narrow enough that a
change to the generator that loses one of them fails here.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cohort_checks  # noqa: E402
import make_cohort  # noqa: E402


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    return cohort_checks.load()


@pytest.fixture(scope="module")
def result(frame) -> dict:
    return cohort_checks.answers(frame)


def codebook_columns() -> list[str]:
    """Every column the codebook's tables name, `prot_01` ~ `prot_40` expanded."""
    names: list[str] = []
    for line in (DATA / "codebook.md").read_text(encoding="utf-8").splitlines():
        cell = re.match(r"\|\s*`([a-z0-9_]+)`(?:\s*~\s*`([a-z0-9_]+)`)?\s*\|", line)
        if not cell:
            continue
        first, last = cell.groups()
        if last:
            prefix = first.rsplit("_", 1)[0]
            lo, hi = int(first.rsplit("_", 1)[1]), int(last.rsplit("_", 1)[1])
            names += [f"{prefix}_{i:02d}" for i in range(lo, hi + 1)]
        else:
            names.append(first)
    return names


# --- the file ----------------------------------------------------------------------


def test_the_file_is_what_the_seed_makes():
    assert (DATA / "cohort.csv").read_bytes() == make_cohort.to_csv_bytes(make_cohort.generate())


def test_another_seed_makes_another_file():
    """The check above would pass for a generator that ignored its seed."""
    assert make_cohort.to_csv_bytes(make_cohort.generate(seed=1)) != (DATA / "cohort.csv").read_bytes()


def test_shape(frame):
    assert frame.shape == (5000, 73)
    assert frame["person_id"].is_unique
    assert frame["person_id"].str.fullmatch(r"SYN\d{5}").all()


def test_the_codebook_names_every_column_in_order(frame):
    assert codebook_columns() == list(frame.columns)


def test_the_codebook_holds_no_row(frame):
    """An AI designs from the codebook; no participant's value may be in it."""
    text = (DATA / "codebook.md").read_text(encoding="utf-8")
    assert not re.search(r"SYN\d{5}", text)
    raw = (DATA / "cohort.csv").read_text(encoding="utf-8").splitlines()
    for line in raw[1:200]:
        assert line not in text
    # Not a single person's protein values either (three decimals is the file's spelling).
    sample = frame["prot_07"].dropna().head(50).map(lambda v: f"{v:.3f}")
    assert not any(value in text for value in sample if len(value) > 5)


def test_values_stay_inside_what_the_codebook_says(frame):
    assert frame["age"].between(40, 75).all()
    assert set(frame["sex"]) == {"female", "male"}
    assert set(frame["smoking"]) == {"never", "former", "current"}
    assert frame["exercise_days"].between(0, 7).all()
    assert frame["drinks_per_week"].between(0, 40).all()
    assert frame["sleep_hours"].between(4, 10).all()
    assert frame["bmi"].dropna().between(16, 50).all()
    assert frame["egfr"].dropna().between(25, 135).all()
    assert frame["enroll_date"].between("2011-03-01", "2014-02-28").all()
    assert (frame["last_followup_date"] <= "2024-06-30").all()
    for col in ("hx_hypertension", "hx_diabetes", "family_history_cvd", "med_antihypertensive", "med_statin"):
        assert set(frame[col]) <= {0, 1}


def test_missing_is_an_empty_cell_and_only_where_the_codebook_says(frame):
    raw = (DATA / "cohort.csv").read_text(encoding="utf-8")
    assert "NA" not in raw.split("\n", 1)[1] and "nan" not in raw
    never_missing = ["person_id", "enroll_date", "last_followup_date", "age", "sex", "smoking", "drinks_per_week",
                     "exercise_days", "sleep_hours", "prs_cad", "prs_t2d", "prs_ckd"]
    assert not frame[never_missing].isna().any().any()
    for col in ("sbp", "ldl", "hba1c", "glucose", "crp", "prot_01"):
        assert 0.01 < frame[col].isna().mean() < 0.10, col


def test_events_happen_inside_follow_up(frame):
    for outcome in ("cvd", "diabetes", "ckd", "death"):
        when = frame[f"date_{outcome}"]
        seen = when.notna()
        assert (when[seen] > frame["enroll_date"][seen]).all()
        assert (when[seen] <= frame["last_followup_date"][seen]).all()
        assert 300 < seen.sum() < 1000, outcome
    died = frame["date_death"].notna()
    assert (frame.loc[died, "date_death"] == frame.loc[died, "last_followup_date"]).all()
    assert frame.loc[frame["hx_diabetes"] == 1, "date_diabetes"].isna().all()
    assert frame.loc[frame["egfr"] < 60, "date_ckd"].isna().all()


# --- the five example questions ----------------------------------------------------


def test_1_clinical_model_predicts_cvd_and_proteins_add_a_little(result):
    assert 0.66 <= result["cvd_auroc_clinical"] <= 0.75
    assert 0.01 <= result["cvd_auroc_gain_proteins"] <= 0.08


def test_2_exercise_and_diabetes_mostly_through_bmi(result):
    assert result["exercise_hr_age_sex"] < 0.95 and result["exercise_p_age_sex"] < 0.05
    assert 0.95 <= result["exercise_hr_bmi"] <= 1.05 and result["exercise_p_bmi"] > 0.05


def test_3_prs_cad_raises_cvd_and_smoking_does_not_change_it(result):
    assert 1.2 <= result["prs_cad_hr"] <= 1.5 and result["prs_cad_p"] < 0.001
    assert result["prs_smoking_interaction_p"] > 0.05


def test_4_two_proteins_for_ckd_and_their_neighbours_come_along(result):
    hr02, p02 = result["ckd_proteins"]["prot_02"]
    hr33, p33 = result["ckd_proteins"]["prot_33"]
    assert 1.35 <= hr02 <= 1.75 and p02 < 0.001
    assert 1.2 <= hr33 <= 1.5 and p33 < 0.001
    neighbours = [p for p in ("prot_01", "prot_03", "prot_04", "prot_05") if result["ckd_proteins"][p][1] < 0.05]
    assert len(neighbours) >= 2, neighbours
    # ...and nowhere near all forty.
    hits = [p for p, (_hr, pv) in result["ckd_proteins"].items() if pv < 0.05]
    assert len(hits) <= 15, hits


def test_5_alcohol_and_death_only_before_adjustment(result):
    assert result["drinks_hr_crude"] > 1.01 and result["drinks_p_crude"] < 0.01
    assert 0.98 <= result["drinks_hr_adjusted"] <= 1.02 and result["drinks_p_adjusted"] > 0.05


def test_what_was_not_planted_is_not_all_significant(result):
    """Sleep and block 8 (prot_36-40) against all four outcomes: chance only."""
    significant = [key for key, p in result["null_p"].items() if p < 0.05]
    assert len(result["null_p"]) == 24
    assert len(significant) <= 3, significant
