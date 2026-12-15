"""Write the workshop's synthetic cohort: data/cohort.csv.

    uv run python tools/make_cohort.py            # writes data/cohort.csv
    uv run python tools/make_cohort.py --check    # exit 1 when the file differs

Nobody in it is real. Every value is drawn from one fixed seed, and every
relationship in it was written down here on purpose -- the column names, the
units, the dates and the identifiers are invented for this workshop and copy no
real cohort's field numbers or names.

Five relationships are planted so that the five example questions in
data/README.md have an answer worth finding (tests/test_cohort.py holds them):

1. Cardiovascular events follow age, sex, smoking, blood pressure, LDL, HDL,
   diabetes, family history and ``prs_cad``; three proteins (07, 19, 23) add a
   little on top of the clinical model.
2. Exercise lowers diabetes risk almost only *through* BMI: the association is
   there with age and sex in the model and mostly goes once BMI is added.
3. ``prs_cad`` raises cardiovascular risk the same way in smokers and in
   non-smokers -- there is no interaction to find.
4. Proteins 02 and 33 predict chronic kidney disease; 02's correlated block
   neighbours (01, 03, 04, 05) come along with it, which is the multiple-testing
   lesson.
5. Alcohol has no effect on death at all. It is drawn higher in men and in
   smokers, who die earlier, so it looks harmful until sex and smoking are
   adjusted for.

Left without any effect: sleep, alcohol (on everything), and the proteins of
block 8 (36-40). What a student finds there is chance.

Everything is element-wise arithmetic on draws from one `numpy.random.Generator`
(no matrix products, whose last digit can depend on the processor), and every
number is written at a fixed number of decimals, so the file comes out the same
bytes on macOS and Windows.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261229
N = 5000

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "cohort.csv"

ENROLL_FIRST = date(2011, 3, 1)
ENROLL_DAYS = 3 * 365  # enrolment runs for three years
STUDY_END = date(2024, 6, 30)  # the last day anybody is followed

#: Proteins come in eight blocks of five that share a factor.
BLOCK_SIZE = 5
N_PROTEINS = 40
BLOCK_LOADING = 0.65  # correlation within a block is about 0.42


def _clip(values: np.ndarray, low: float, high: float) -> np.ndarray:
    return np.minimum(np.maximum(values, low), high)


def _event_days(rng: np.random.Generator, rate_per_year: np.ndarray) -> np.ndarray:
    """Days to an event under a constant yearly hazard."""
    u = rng.random(rate_per_year.shape[0])
    return np.floor(-np.log(u) / rate_per_year * 365.25)


def generate(seed: int = SEED, n: int = N) -> pd.DataFrame:
    rng = np.random.default_rng(seed)

    # --- who --------------------------------------------------------------------
    age = np.round(_clip(rng.normal(56, 8, n), 40, 75), 0)
    male = (rng.random(n) < 0.48).astype(int)
    u = rng.random(n)
    p_current = np.where(male == 1, 0.22, 0.12)
    p_former = np.where(male == 1, 0.28, 0.20)
    smoking = np.where(u < p_current, "current", np.where(u < p_current + p_former, "former", "never"))
    current = (smoking == "current").astype(int)
    former = (smoking == "former").astype(int)

    # Alcohol: more in men and in smokers. No effect on any outcome.
    drink_rate = 2.0 + 7.0 * male + 8.0 * current + 2.0 * former
    drinks = rng.poisson(drink_rate * rng.gamma(2.0, 0.5, n))
    drinks = np.minimum(drinks, 40)

    exercise = rng.binomial(7, np.where(current == 1, 0.30, 0.42))
    sleep = np.round(_clip(rng.normal(7.0, 1.0, n), 4, 10) * 2) / 2

    # --- body and blood ---------------------------------------------------------
    bmi = _clip(rng.normal(28.8, 4.0, n) - 1.0 * exercise + 0.6 * male, 16, 50)
    waist = 52 + 1.85 * bmi + 7 * male + rng.normal(0, 5, n)
    sbp = 112 + 0.55 * (age - 56) + 0.9 * (bmi - 27) + 5 * male + rng.normal(0, 14, n)
    sbp = _clip(sbp, 85, 210)
    dbp = _clip(22 + 0.42 * sbp + rng.normal(0, 7, n), 45, 130)
    ldl = _clip(rng.normal(3.4, 0.85, n), 0.8, 7.5)
    hdl = _clip(rng.normal(1.50 - 0.22 * male - 0.018 * (bmi - 27), 0.33, n), 0.5, 3.2)
    tg = np.exp(rng.normal(0.30 + 0.025 * (bmi - 27), 0.45, n))

    # Proteins: eight correlated blocks of five, standardised, invented names.
    factors = [rng.standard_normal(n) for _ in range(N_PROTEINS // BLOCK_SIZE)]
    noise_scale = (1 - BLOCK_LOADING**2) ** 0.5
    prot = {}
    for i in range(N_PROTEINS):
        prot[i + 1] = BLOCK_LOADING * factors[i // BLOCK_SIZE] + noise_scale * rng.standard_normal(n)

    prs_cad = rng.standard_normal(n)
    prs_t2d = rng.standard_normal(n)
    prs_ckd = rng.standard_normal(n)

    hba1c = 5.35 + 0.030 * (bmi - 27) + 0.14 * prs_t2d + rng.normal(0, 0.38, n)
    hba1c = _clip(hba1c, 4.2, 11.0)
    glucose = _clip(5.0 + 0.85 * (hba1c - 5.4) + rng.normal(0, 0.45, n), 3.2, 15)
    egfr = _clip(rng.normal(90 - 0.9 * (age - 56), 13, n), 25, 135)
    crp = np.exp(rng.normal(0.25 + 0.05 * (bmi - 27) + 0.3 * current, 0.9, n))
    alt = np.exp(rng.normal(3.1 + 0.03 * (bmi - 27) + 0.15 * male, 0.4, n))

    hx_diabetes = (hba1c >= 6.5).astype(int)
    p_htn = 1 / (1 + np.exp(-(sbp - 142) / 6))
    hx_hypertension = (rng.random(n) < p_htn).astype(int)
    med_bp = (hx_hypertension == 1) & (rng.random(n) < 0.6)
    family_cvd = (rng.random(n) < 0.24).astype(int)
    p_statin = 1 / (1 + np.exp(-(-3.0 + 0.7 * (ldl - 3.4) + 0.06 * (age - 56) + 1.0 * hx_diabetes)))
    med_statin = rng.random(n) < p_statin

    # --- time -------------------------------------------------------------------
    enroll_offset = rng.integers(0, ENROLL_DAYS, n)
    enroll = np.array([ENROLL_FIRST + timedelta(days=int(d)) for d in enroll_offset])
    to_end = np.array([(STUDY_END - e).days for e in enroll])
    # Some people leave the study early.
    lost = rng.random(n) < 0.06
    lost_after = np.floor(rng.random(n) * to_end)
    censor = np.where(lost, lost_after, to_end)

    lp_death = (0.085 * (age - 56) + 0.40 * male + 0.65 * current + 0.25 * former
                + 0.22 * np.log(crp) + 0.30 * prot[1])
    death_days = _event_days(rng, 0.0045 * np.exp(lp_death))

    lp_cvd = (0.065 * (age - 56) + 0.45 * male + 0.55 * current + 0.20 * former
              + 0.016 * (sbp - 130) + 0.28 * (ldl - 3.4) - 0.60 * (hdl - 1.4)
              + 0.45 * hx_diabetes + 0.25 * family_cvd + 0.30 * prs_cad
              + 0.30 * prot[7] + 0.30 * prot[19] + 0.30 * prot[23])
    cvd_days = _event_days(rng, 0.0085 * np.exp(lp_cvd))

    lp_t2d = (1.35 * (hba1c - 5.4) + 0.065 * (bmi - 27) + 0.012 * (age - 56)
              + 0.30 * prs_t2d + 0.20 * prot[11] + 0.20 * prot[30] - 0.015 * exercise)
    t2d_days = _event_days(rng, 0.0105 * np.exp(lp_t2d))

    lp_ckd = (-0.045 * (egfr - 90) + 0.022 * (age - 56) + 0.50 * hx_diabetes
              + 0.014 * (sbp - 130) + 0.30 * prs_ckd + 0.48 * prot[2] + 0.30 * prot[33])
    ckd_days = _event_days(rng, 0.0070 * np.exp(lp_ckd))

    followed = np.minimum(censor, death_days)  # death ends follow-up
    death_seen = death_days <= censor

    def seen(days: np.ndarray, at_risk: np.ndarray) -> np.ndarray:
        return at_risk & (days <= followed)

    cvd_seen = seen(cvd_days, np.ones(n, bool))
    t2d_seen = seen(t2d_days, hx_diabetes == 0)  # already diabetic at enrolment: no new onset
    ckd_seen = seen(ckd_days, egfr >= 60)  # already below 60 at enrolment: no new onset

    def dates(days: np.ndarray, flag: np.ndarray) -> list[str]:
        return [(e + timedelta(days=int(d))).isoformat() if f else "" for e, d, f in zip(enroll, days, flag)]

    last = [(e + timedelta(days=int(d))).isoformat() for e, d in zip(enroll, followed)]

    # --- missing laboratory values ----------------------------------------------
    def with_missing(values: np.ndarray, share: float, decimals: int) -> list[str]:
        gone = rng.random(n) < share
        fmt = f"{{:.{decimals}f}}"
        return ["" if g else fmt.format(v) for v, g in zip(values, gone)]

    def fixed(values: np.ndarray, decimals: int) -> list[str]:
        fmt = f"{{:.{decimals}f}}"
        return [fmt.format(v) for v in values]

    cols: dict[str, list] = {
        "person_id": [f"SYN{i:05d}" for i in range(1, n + 1)],
        "enroll_date": [e.isoformat() for e in enroll],
        "last_followup_date": last,
        "age": [str(int(a)) for a in age],
        "sex": np.where(male == 1, "male", "female").tolist(),
        "bmi": with_missing(bmi, 0.02, 1),
        "waist_cm": with_missing(waist, 0.03, 0),
        "smoking": smoking.tolist(),
        "drinks_per_week": [str(int(d)) for d in drinks],
        "exercise_days": [str(int(d)) for d in exercise],
        "sleep_hours": fixed(sleep, 1),
        "sbp": with_missing(sbp, 0.03, 0),
        "dbp": with_missing(dbp, 0.03, 0),
        "ldl": with_missing(ldl, 0.05, 2),
        "hdl": with_missing(hdl, 0.05, 2),
        "triglycerides": with_missing(tg, 0.05, 2),
        "hba1c": with_missing(hba1c, 0.04, 1),
        "glucose": with_missing(glucose, 0.08, 1),
        "egfr": with_missing(egfr, 0.04, 0),
        "crp": with_missing(crp, 0.06, 2),
        "alt": with_missing(alt, 0.07, 0),
        "hx_hypertension": hx_hypertension.tolist(),
        "hx_diabetes": hx_diabetes.tolist(),
        "family_history_cvd": family_cvd.tolist(),
        "med_antihypertensive": med_bp.astype(int).tolist(),
        "med_statin": med_statin.astype(int).tolist(),
    }
    for i in range(1, N_PROTEINS + 1):
        cols[f"prot_{i:02d}"] = with_missing(prot[i], 0.03, 3)
    cols["prs_cad"] = fixed(prs_cad, 3)
    cols["prs_t2d"] = fixed(prs_t2d, 3)
    cols["prs_ckd"] = fixed(prs_ckd, 3)
    cols["date_cvd"] = dates(cvd_days, cvd_seen)
    cols["date_diabetes"] = dates(t2d_days, t2d_seen)
    cols["date_ckd"] = dates(ckd_days, ckd_seen)
    cols["date_death"] = dates(death_days, death_seen)
    return pd.DataFrame(cols)


def to_csv_bytes(frame: pd.DataFrame) -> bytes:
    """The file's exact bytes: UTF-8, LF, no index, every value already text."""
    return frame.to_csv(index=False, lineterminator="\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare with data/cohort.csv, write nothing")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    data = to_csv_bytes(generate())
    digest = hashlib.sha256(data).hexdigest()
    if args.check:
        current = args.out.read_bytes() if args.out.is_file() else b""
        same = current == data
        print(f"{'same' if same else 'DIFFERENT'}: {args.out} ({len(data):,} bytes, sha256 {digest[:16]})")
        return 0 if same else 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(data)
    print(f"wrote {args.out} ({len(data):,} bytes, sha256 {digest[:16]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
