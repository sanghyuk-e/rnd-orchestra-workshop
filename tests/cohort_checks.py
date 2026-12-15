"""The five example questions of data/README.md, answered the plain way.

Used by tests/test_cohort.py, and runnable on its own to see the numbers:

    uv run python tests/cohort_checks.py            # the committed file
    uv run python tests/cohort_checks.py --seeds 5  # five other seeds, to see what moves

Each analysis is the obvious one a student's study would run: a Cox model per
outcome on people at risk at enrolment, follow-up to the event or the last
follow-up date, and a held-out AUROC for the prediction question.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "cohort.csv"

PROTEINS = [f"prot_{i:02d}" for i in range(1, 41)]


def load(path: Path = CSV) -> pd.DataFrame:
    frame = pd.read_csv(path, dtype={"person_id": str})
    for col in ("enroll_date", "last_followup_date", "date_cvd", "date_diabetes", "date_ckd", "date_death"):
        frame[col] = pd.to_datetime(frame[col])
    return frame


def survival(frame: pd.DataFrame, outcome: str) -> pd.DataFrame:
    """Time in years and an event flag; follow-up ends at the event or the last follow-up."""
    out = frame.copy()
    end = out[f"date_{outcome}"].fillna(out["last_followup_date"])
    out["years"] = (end - out["enroll_date"]).dt.days / 365.25
    out["event"] = out[f"date_{outcome}"].notna().astype(int)
    out["male"] = (out["sex"] == "male").astype(int)
    out["current"] = (out["smoking"] == "current").astype(int)
    out["former"] = (out["smoking"] == "former").astype(int)
    if outcome == "diabetes":
        out = out[out["hx_diabetes"] == 0]
    if outcome == "ckd":
        out = out[out["egfr"] >= 60]
    return out[out["years"] > 0]


def cox(frame: pd.DataFrame, covariates: list[str], term: str) -> tuple[float, float]:
    """Hazard ratio of ``term`` and its p value, complete cases."""
    from lifelines import CoxPHFitter

    data = frame[["years", "event", *covariates]].dropna()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = CoxPHFitter().fit(data, "years", "event")
    return float(np.exp(fit.params_[term])), float(fit.summary.loc[term, "p"])


def cvd_auroc(frame: pd.DataFrame) -> tuple[float, float]:
    """Held-out AUROC of CVD by the end of follow-up: clinical model, then with all 40 proteins."""
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import train_test_split
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    data = survival(frame, "cvd")
    clinical = ["age", "male", "current", "former", "sbp", "ldl", "hdl", "hx_diabetes", "family_history_cvd"]
    train, test = train_test_split(data, test_size=0.3, random_state=0, stratify=data["event"])

    def auc(features: list[str]) -> float:
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=2000))
        model.fit(train[features], train["event"])
        return float(roc_auc_score(test["event"], model.predict_proba(test[features])[:, 1]))

    base = auc(clinical)
    return base, auc(clinical + PROTEINS) - base


def answers(frame: pd.DataFrame) -> dict:
    out: dict = {}
    # 1. prediction
    out["cvd_auroc_clinical"], out["cvd_auroc_gain_proteins"] = cvd_auroc(frame)
    # 2. exercise and diabetes, before and after BMI
    t2d = survival(frame, "diabetes")
    out["exercise_hr_age_sex"], out["exercise_p_age_sex"] = cox(t2d, ["age", "male", "exercise_days"], "exercise_days")
    out["exercise_hr_bmi"], out["exercise_p_bmi"] = cox(t2d, ["age", "male", "bmi", "exercise_days"], "exercise_days")
    # 3. prs_cad and CVD, and whether smoking changes it
    cvd = survival(frame, "cvd")
    out["prs_cad_hr"], out["prs_cad_p"] = cox(cvd, ["age", "male", "current", "former", "prs_cad"], "prs_cad")
    cvd = cvd.assign(prs_x_current=cvd["prs_cad"] * cvd["current"])
    _, out["prs_smoking_interaction_p"] = cox(
        cvd, ["age", "male", "current", "former", "prs_cad", "prs_x_current"], "prs_x_current")
    # 4. proteins and CKD, one at a time, adjusted for age and sex
    ckd = survival(frame, "ckd")
    out["ckd_proteins"] = {p: cox(ckd, ["age", "male", p], p) for p in PROTEINS}
    # 5. alcohol and death, crude and adjusted
    death = survival(frame, "death")
    out["drinks_hr_crude"], out["drinks_p_crude"] = cox(death, ["drinks_per_week"], "drinks_per_week")
    out["drinks_hr_adjusted"], out["drinks_p_adjusted"] = cox(
        death, ["age", "male", "current", "former", "drinks_per_week"], "drinks_per_week")
    # What was not planted.
    nulls = {}
    for outcome in ("cvd", "diabetes", "ckd", "death"):
        data = survival(frame, outcome)
        for term in ["sleep_hours", *[f"prot_{i}" for i in range(36, 41)]]:
            nulls[(outcome, term)] = cox(data, ["age", "male", term], term)[1]
    out["null_p"] = nulls
    out["events"] = {o: int(frame[f"date_{o}"].notna().sum()) for o in ("cvd", "diabetes", "ckd", "death")}
    return out


def show(result: dict) -> str:
    lines = [f"events {result['events']}"]
    for key, value in result.items():
        if isinstance(value, float):
            lines.append(f"{key:28s} {value:.4f}")
    prot = result["ckd_proteins"]
    hits = [p for p, (_hr, pv) in prot.items() if pv < 0.05]
    lines.append("ckd proteins p<0.05: " + ", ".join(f"{p}={prot[p][0]:.2f}" for p in hits))
    nulls = [k for k, p in result["null_p"].items() if p < 0.05]
    lines.append(f"unplanted p<0.05: {len(nulls)} of {len(result['null_p'])} {nulls}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=0)
    args = parser.parse_args(argv)
    if not args.seeds:
        print(show(answers(load())))
        return 0
    sys.path.insert(0, str(ROOT / "tools"))
    import io

    import make_cohort

    for seed in range(1, args.seeds + 1):
        data = make_cohort.to_csv_bytes(make_cohort.generate(seed=seed))
        print(f"--- seed {seed}")
        print(show(answers(load(io.BytesIO(data)))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
