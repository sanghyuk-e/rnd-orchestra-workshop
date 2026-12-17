"""What each of the four stages is told, and the task each is given.

The instructions are the four English files beside this module -- `design.md`,
`code.md`, `review.md`, `summary.md` -- read as they stand, except that the code
stage's carries `study_api.GUIDE` word for word where its marker is. The task
is built here from what the study has so far: the question, the codebook, the
data's structure, the design, the script, and what `results_gate` lets back.

Two rules, held by `tests/test_prompts.py`:

* **No tag-shaped text.** A placeholder written as a word in angle brackets is
  what led a model to write its reply's fields as tags in the research edition
  (v0.4.9, `agents/leak.py`). An example is given with a real value instead,
  and the codebook's own ``<details>`` markup is taken out before it is sent.
* **Every sentence the student reads comes back in Korean**, while the
  instructions themselves are English: each file says which fields.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .. import study_api
from ..agents import base

STAGES = ("design", "code", "review", "summary")

GUIDE_MARK = "@@STUDY_API_GUIDE@@"

#: The heading a later design's task opens its review section with (`design.md` names it).
PREVIOUS_HEADING = "Review of the previous round"

_FOLDER = Path(__file__).resolve().parent

#: The HTML a markdown file uses to fold a section away -- tags, which a prompt does not carry.
_FOLD_TAGS = re.compile(r"</?(?:details|summary)\s*>", re.IGNORECASE)


def instructions(stage: str) -> str:
    """``stage``'s instructions, as the AI program is given them."""
    if stage not in STAGES:
        raise KeyError(stage)
    text = (_FOLDER / f"{stage}.md").read_text(encoding="utf-8")
    if stage == "code":
        text = text.replace(GUIDE_MARK, study_api.GUIDE.rstrip("\n"))
    return text


def plain_codebook(text: str) -> str:
    """The codebook without its fold markup: the words stay, the tags go."""
    return _FOLD_TAGS.sub("", text or "")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def context(question: str, codebook: str, structure: str) -> str:
    """What every stage that designs or writes code starts from."""
    return (f"Question: {question.strip()}\n\nCodebook:\n{plain_codebook(codebook).strip()}\n\n"
            f"Data structure:\n{structure.strip()}\n")


def _review_lines(review: dict) -> list[str]:
    lines = [str(review.get("summary") or "").strip()]
    for check in review.get("checks") or []:
        lines.append(f"- {check.get('item')} ({check.get('status')}): {check.get('note')}")
    note = str(review.get("revise_note") or "").strip()
    if note:
        lines.append(f"What the reviewer suggested changing: {note}")
    return lines


def design_task(context_text: str, previous: dict | None = None) -> str:
    """The design stage's task; ``previous`` is the last round's design and review
    when the student chose to change the method."""
    if not previous:
        return context_text
    parts = [
        context_text,
        f"{PREVIOUS_HEADING}",
        "The student read this review and chose to change the method.",
        "",
        "Previous design:",
        _json(previous.get("design") or {}),
        "",
        "What the review found:",
        *_review_lines(previous.get("review") or {}),
    ]
    return "\n".join(parts) + "\n"


def code_task(context_text: str, design: dict) -> str:
    return f"{context_text}\nDesign:\n{_json(design)}\n"


def code_fix_task(task: str, results: str, script: str) -> str:
    """The code stage's task after a run failed: the same task, what came back, the script."""
    return f"{task}\n{base.CODE_FIX_HEADING}\n{results}\nThe script you wrote:\n{script}\n"


def review_task(design: dict, script_name: str, script: str, results: str) -> str:
    return (f"Design:\n{_json(design)}\n\nThe script that ran ({script_name}):\n{script.rstrip()}\n\n"
            f"What it saved:\n{results}")


def summary_task(question: str, design: dict, review: dict, results: str) -> str:
    return (f"Question: {question.strip()}\n\nDesign:\n{_json(design)}\n\nReview of the results:\n"
            + "\n".join(_review_lines(review)) + f"\n\nWhat the script saved:\n{results}")
