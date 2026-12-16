"""What goes back to the AI after a script has run: the named numbers, the figure names, one or two error lines.

Never the script's printed output (``print(df.head())`` is five people), never
a table file, never the whole traceback. And what does go back is filtered by
one rule: **a word that carries a digit or sits in quotes is sent only when
the AI already has it** -- in the script it wrote, in the codebook, or as a
column name. Anything else becomes ``[가린 값]``. That keeps
``KeyError: 'cvd_date'`` whole (the script wrote ``'cvd_date'``) and turns
``could not convert string to float: 'SYN00042'`` into ``... '[가린 값]'``.
Paths become their last part, so a home folder's name never travels.

What it cannot see: a word with no digit, unquoted, that is a cell's value --
an error message is free text. This cohort's text values are the codebook's
categories, which the rule keeps anyway.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import study_api
from .runner import Run

MASK = "[가린 값]"
MAX_ERROR_LINES = 2
MAX_LINE = 300
MAX_FIGURES = 20

_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|/)[^\s'\",:;)\]]*")
_QUOTED = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")
_TOKEN = re.compile(r"[A-Za-z0-9_.\-+]*\d[A-Za-z0-9_.\-+]*")
_DTYPE = re.compile(r"(u?int|float|complex)(8|16|32|64|128)|datetime64|timedelta64|utf-?8|ascii|latin-?1")
_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+)')
_FILE_NAME = re.compile(r"[\w\-]{1,64}\.(csv|json|png|py|txt|md)")


def known_words(*texts: str, columns: set[str] = frozenset()) -> set[str]:
    """Everything the AI already has: the words of these texts, and the column names."""
    words = set(columns)
    for text in texts:
        words.update(re.findall(r"[A-Za-z0-9_.\-+]+", text or ""))
        words.update(m.group(1) or m.group(2) or "" for m in _QUOTED.finditer(text or ""))
    return words


def mask(text: str, known: set[str]) -> str:
    """``text`` with every value the AI does not already have replaced by ``[가린 값]``."""
    text = _PATH.sub(lambda m: Path(m.group(0).rstrip("\\/")).name or MASK, text)

    def quoted(match: re.Match) -> str:
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        keep = inner in known or _FILE_NAME.fullmatch(inner) or _DTYPE.fullmatch(inner.lower())
        return match.group(0) if keep else match.group(0)[0] + MASK + match.group(0)[0]

    def bare(match: re.Match) -> str:
        word = match.group(0)
        if word in known or word.strip(".") in known or _DTYPE.fullmatch(word.lower()) or MASK in word:
            return word
        return MASK

    parts = re.split(r"('(?:[^'\n]*)'|\"(?:[^\"\n]*)\")", text)
    out = []
    for part in parts:
        if _QUOTED.fullmatch(part):
            out.append(quoted(_QUOTED.fullmatch(part)))
        else:
            out.append(_TOKEN.sub(bare, part))
    return "".join(out)[:MAX_LINE]


def error_lines(stderr: str, script: str, known: set[str]) -> list[str]:
    """At most two lines: where in the script it failed, and what the error said."""
    lines = [line for line in (stderr or "").splitlines() if line.strip()]
    name = Path(script).name
    where = ""
    for i, line in enumerate(lines):
        frame = _FRAME.match(line)
        if frame and Path(frame.group(1)).name == name:
            # The deepest frame in the script wins. The line number is ours to
            # give; the code line is the AI's own and is masked like the rest.
            code = lines[i + 1].strip() if i + 1 < len(lines) and not _FRAME.match(lines[i + 1]) else ""
            where = f"{name} line {frame.group(2)}" + (f": {mask(code, known)}" if code else "")
    last = next((line for line in reversed(lines) if not line.startswith((" ", "\t"))), "")
    out = [where[:MAX_LINE]] if where else []
    if last:
        out.append(mask(last, known))
    return out[:MAX_ERROR_LINES]


def gate(study: str | Path, run: Run, *, known: set[str]) -> dict:
    """What the next prompt may carry about ``run``. ``known`` is `known_words` of
    the script, the codebook and the columns."""
    study = Path(study)
    results = study / "results"
    metrics: dict[str, float | int] = {}
    labels: dict[str, str] = {}
    for name, entry in study_api.read_metrics(results).items():
        if any(c.isdigit() for c in name) and name not in known:
            continue  # a name built from a value (f"age_{x}") -- dropped, not masked
        metrics[name] = entry["value"]
        if entry.get("label"):
            labels[name] = mask(str(entry["label"]), known)
    figures = sorted(
        p.name for p in (results / study_api.FIGURES_DIR).glob("*.png")
        if not any(c.isdigit() for c in p.stem) or p.stem in known
    )[:MAX_FIGURES]
    return {
        "outcome": run.outcome,
        "exit_code": run.exit_code,
        "metrics": metrics,
        "labels": labels,
        "figures": figures,
        "error": _error(run, known),
    }


def _error(run: Run, known: set[str]) -> list[str]:
    if run.ok:
        return []
    if run.outcome == "timed_out":
        return ["The script did not finish within the time limit and was stopped."]
    if run.outcome == "syntax":
        return [run.message]  # written by `script_check` from the AI's own code
    return error_lines(run.stderr, run.script, known) or [f"The script ended with exit code {run.exit_code}."]


def as_prompt(g: dict) -> str:
    lines = [f"Run outcome: {g['outcome']} (exit code {g['exit_code']})."]
    if g["metrics"]:
        lines += ["Saved numbers (results/metrics.json):", json.dumps(g["metrics"], ensure_ascii=False)]
        lines += [f"- {k}: {v}" for k, v in g["labels"].items()]
    else:
        lines.append("No numbers were saved.")
    lines.append("Saved figures: " + (", ".join(g["figures"]) or "none") + ".")
    if g["error"]:
        lines += ["Error:", *[f"    {line}" for line in g["error"]]]
    return "\n".join(lines) + "\n"
