"""The small set of functions an analysis script calls: read the data, save a named number, save a figure.

    from workshop import study_api as study

    frame = study.load()                                   # the cohort as a pandas DataFrame
    study.save_metric("auroc_clinical", 0.699, label="AUROC, clinical model", decimals=3)
    study.save_figure(fig, "roc_curve")                    # results/figures/roc_curve.png

One path for the AI and the student alike, because the app reads what these
write: `results/metrics.json` is the only thing about a run's *results* that is
handed back to the AI (`results_gate`), and the short write-up's numbers are
checked against it (`check_numbers`). A number printed to the screen is not
saved -- the AI never sees a script's printed output.

It runs inside the guarded analysis script, so it imports only what the script
would (pandas, matplotlib), and only when a function needs it. Where things
are comes from the environment the runner gives the script:

``WORKSHOP_DATA``     the cohort file (read-only)
``WORKSHOP_RESULTS``  the study's ``results/`` folder
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

DATA_ENV = "WORKSHOP_DATA"
RESULTS_ENV = "WORKSHOP_RESULTS"

METRICS_FILE = "metrics.json"
FIGURES_DIR = "figures"

#: A number's name: a letter, then letters, digits and underscores.
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")

#: The most numbers one study saves. A write-up quotes a handful; hundreds
#: would be a table, and a table is not what this file is for.
MAX_METRICS = 100

#: What the AI is told about this module (part of the code stage's prompt).
GUIDE = """\
Use the helper module, and nothing else, to read the data and save results:

    from workshop import study_api as study
    frame = study.load()          # pandas DataFrame; date columns are parsed as dates
    study.save_metric("auroc_clinical", value, label="AUROC of the clinical model", decimals=3)
    study.save_figure(fig, "roc_curve")   # a matplotlib figure, saved as results/figures/roc_curve.png

- Every number the write-up will quote must be saved with save_metric under its own name
  (lower case, letters, digits and underscores). Printed output is never shown to anyone.
- Do not print rows of the data. Do not write files anywhere else.
- The script may not use the network, start other programs, or use ctypes.
"""


class StudyError(ValueError):
    """A call the helper refuses, said in the student's words."""


def data_file() -> Path:
    named = os.environ.get(DATA_ENV)
    if not named:
        raise StudyError(f"자료 파일의 위치({DATA_ENV})가 없습니다. 앱의 실행기로 돌려 주십시오.")
    return Path(named)


def results_dir() -> Path:
    named = os.environ.get(RESULTS_ENV)
    if not named:
        raise StudyError(f"결과 폴더의 위치({RESULTS_ENV})가 없습니다. 앱의 실행기로 돌려 주십시오.")
    folder = Path(named)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _is_date_column(name: str) -> bool:
    return name.startswith("date_") or name.endswith("_date")


def load(*, dates: bool = True):
    """The cohort as a DataFrame. Columns named ``date_*`` or ``*_date`` become dates."""
    import pandas as pd

    frame = pd.read_csv(data_file())
    if dates:
        for column in frame.columns:
            if _is_date_column(str(column)):
                frame[column] = pd.to_datetime(frame[column], errors="coerce")
    return frame


def _number(value: Any) -> float | int:
    """``value`` as a plain finite number, or a refusal saying why not."""
    if isinstance(value, bool):
        return int(value)
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        value = value.item()  # a numpy scalar
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise StudyError(f"save_metric 는 숫자 하나만 저장합니다(받은 것: {type(value).__name__}).")
    if isinstance(value, float) and not math.isfinite(value):
        raise StudyError("save_metric 에 숫자가 아닌 값(NaN 또는 무한대)이 왔습니다.")
    return value


def save_metric(name: str, value: Any, *, label: str = "", unit: str = "",
                decimals: int | None = None) -> None:
    """Save one named number to ``results/metrics.json``, replacing an older one of that name."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise StudyError(f"숫자 이름 {name!r} 는 쓸 수 없습니다: 영문자로 시작하고 영문자 · 숫자 · _ 만 씁니다.")
    entry: dict[str, Any] = {"value": _number(value)}
    if label:
        entry["label"] = str(label)[:120]
    if unit:
        entry["unit"] = str(unit)[:20]
    if decimals is not None:
        entry["decimals"] = int(decimals)
    path = results_dir() / METRICS_FILE
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}
    if name not in saved and len(saved) >= MAX_METRICS:
        raise StudyError(f"숫자는 {MAX_METRICS}개까지 저장합니다.")
    saved[name] = entry
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")


def save_figure(fig, name: str) -> Path:
    """Save a matplotlib figure as ``results/figures/<name>.png`` and close it."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise StudyError(f"그림 이름 {name!r} 는 쓸 수 없습니다: 영문자로 시작하고 영문자 · 숫자 · _ 만 씁니다.")
    folder = results_dir() / FIGURES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.png"
    fig.savefig(target, dpi=150, bbox_inches="tight")
    try:
        import matplotlib.pyplot as plt

        plt.close(fig)
    except ImportError:  # pragma: no cover - a figure without pyplot
        pass
    return target


def read_metrics(results: str | Path) -> dict[str, dict[str, Any]]:
    """``results/metrics.json`` as ``{name: {"value": ..., ...}}``, a bare number read as ``{"value": n}``.

    Read by the app, not by a script; anything that is not a named finite
    number is left out.
    """
    try:
        saved = json.loads((Path(results) / METRICS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, entry in saved.items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            continue
        body = entry if isinstance(entry, dict) else {"value": entry}
        try:
            value = _number(body.get("value"))
        except StudyError:
            continue
        out[name] = {**{k: v for k, v in body.items() if k in ("label", "unit", "decimals")}, "value": value}
    return out
