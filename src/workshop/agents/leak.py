"""A reply whose fields leaked, as text, into one of its own string fields.

Copied from rnd-orchestra `src/research_orchestrator/workers/leak.py` @ b86d511
(v0.4.10's tail repair), trimmed: the screen-marker list of the research edition's
conversation tab is gone. The two repositories do not import each other.

Measured there (claude_code, two answers on 2026-12-04): a string field ended in

    </answer> <basis>…</basis> <sources>…</sources> </StructuredOutput>

-- every other field of the reply, written as an XML element named after the
field, inside the first one. The reply validated (a string is a string), the
other fields were empty, and the tags reached the screen. The prompt had just
gained a tag-shaped placeholder in a sentence the model was told to write; this
edition's prompts and schemas carry none (`schemas.FORBIDDEN_CHARS`).

* `find` says where a string field's tail starts, and only when it is a tail:
  the tool's own name closing (`</StructuredOutput>`), a tool-call parameter
  tag, or the field's own closing tag followed by an element named after
  another field. A script that merely contains ``<b>`` is not one.
* `repair` puts the elements back into their fields -- only into a field that
  is still empty -- or reports the tail as unrecoverable, with the reply cut
  back to what came before it. `base.call` then asks once more, and if that
  fails too it hands the cut reply on with a notice, never the tail.
"""

from __future__ import annotations

import json
import re
import typing
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

#: The tool `--json-schema` replies through, on Claude Code.
OUTPUT_TOOL = "StructuredOutput"

_STRONG = re.compile(
    rf"</?{OUTPUT_TOOL}\s*>|<parameter\s+name\s*=|</parameter\s*>|</?invoke(?:\s[^>]*)?>|</?function_calls\s*>",
    re.IGNORECASE,
)


@dataclass
class Leak:
    """What `repair` found in one reply."""

    fields: list[str] = field(default_factory=list)
    recovered: list[str] = field(default_factory=list)
    problem: str | None = None
    repaired: BaseModel | None = None
    stripped: BaseModel | None = None
    #: Whether ``stripped`` validates against the schema.
    stripped_valid: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"fields": self.fields, "recovered": self.recovered, "problem": self.problem}


def _element(name: str) -> re.Pattern[str]:
    return re.compile(rf"<{re.escape(name)}\s*>(.*?)</{re.escape(name)}\s*>", re.DOTALL)


_PARAMETER = re.compile(r'<parameter\s+name\s*=\s*"([^"]+)"\s*>(.*?)</parameter\s*>', re.DOTALL)


def find(text: str, name: str, siblings: list[str]) -> int | None:
    """Where the tail of field ``name``'s text starts, or None when it has none."""
    if not text or "<" not in text:
        return None
    starts: list[int] = []
    strong = _STRONG.search(text)
    if strong:
        starts.append(strong.start())
    others = [s for s in siblings if s != name]
    alternatives = "|".join(re.escape(s) for s in others)
    if others:
        own = re.search(rf"</{re.escape(name)}\s*>\s*<(?:{alternatives})\s*>", text)
        if own:
            starts.append(own.start())
    if not starts:
        return None
    first = min(starts)
    if others:
        for match in re.finditer(rf"<({alternatives})\s*>", text[:first]):
            if _element(match.group(1)).search(text, match.start()):
                first = match.start()
                break
    closing = re.search(rf"</{re.escape(name)}\s*>\s*$", text[:first])
    return closing.start() if closing else first


def _list_type(annotation: Any) -> bool:
    return typing.get_origin(annotation) in (list, tuple, set)


def _value(raw: str, annotation: Any) -> Any:
    text = raw.strip()
    if _list_type(annotation):
        if not text:
            return []
        if text.startswith("["):
            return json.loads(text)
        return [part.strip() for part in re.split(r"[,\n]", text) if part.strip()]
    if annotation is str:
        return text
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def repair(parsed: BaseModel | dict, schema: type[BaseModel]) -> Leak | None:
    """``parsed`` with every leaked tail read back, or None when it has none.

    ``parsed`` may be the raw dict when it did not validate: a field the model
    left empty because its value went into another field's tail is exactly
    what makes a required field fail.
    """
    fields = schema.model_fields
    names = list(fields)
    data = parsed.model_dump() if isinstance(parsed, BaseModel) else dict(parsed)
    cut = dict(data)
    tails: dict[str, str] = {}
    for name, info in fields.items():
        value = data.get(name)
        if info.annotation is not str or not isinstance(value, str):
            continue
        start = find(value, name, names)
        if start is None:
            continue
        tails[name] = value[start:]
        cut[name] = value[:start].rstrip()
    if not tails:
        return None
    leak = Leak(fields=list(tails))
    try:
        leak.stripped = schema.model_validate(cut)
        leak.stripped_valid = True
    except ValidationError:
        leak.stripped = schema.model_construct(**{k: v for k, v in cut.items() if k in fields})

    filled = dict(cut)
    problems: list[str] = []
    for owner, tail in tails.items():
        found: list[tuple[str, str]] = []
        rest = tail
        for match in _PARAMETER.finditer(rest):
            found.append((match.group(1), match.group(2)))
        rest = _PARAMETER.sub(" ", rest)
        for name in names:
            if name == owner:
                continue
            found += [(name, match.group(1)) for match in _element(name).finditer(rest)]
            rest = _element(name).sub(" ", rest)
        rest = re.sub(rf"</{re.escape(owner)}\s*>", " ", rest)
        rest = _STRONG.sub(" ", rest)
        for name, raw in found:
            if name not in fields or name == owner:
                problems.append(f"{owner}: an element for {name!r}, which is not a field of the reply")
                continue
            try:
                value = _value(raw, fields[name].annotation)
            except ValueError as exc:
                problems.append(f"{name}: {exc}")
                continue
            if _empty(filled.get(name)) and not _empty(value):
                filled[name] = value
                leak.recovered.append(name)
        if rest.strip():
            problems.append(f"{owner}: text left over after the tail ({rest.strip()[:80]!r})")
    if not problems:
        try:
            leak.repaired = schema.model_validate(filled)
        except ValidationError as exc:
            problems.append(f"the recovered fields do not validate: {str(exc).splitlines()[0]}")
    leak.problem = "; ".join(problems) or None
    return leak
