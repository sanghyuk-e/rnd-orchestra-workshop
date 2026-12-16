"""Every number the short write-up prints, held against ``results/metrics.json``.

A number the write-up prints that no saved number rounds to is shown to the
student as 「찾지 못한 숫자」 -- with the sentence it sits in -- rather than
fixed or blocked: whether ``70/30`` is a split the script used or a result
somebody made up is the student's call, and this check says where to look.

Copied and trimmed from rnd-orchestra `src/research_orchestrator/verify.py`
@ 53b76e5: the tokeniser (`_NUMBER`, what is blanked before it runs, the
precision a written number carries) and `within_rounding`. Left behind: every
other source of evidence (CSV cells, curves, the design, the literature), the
section rules, the ratio pass, the declared key numbers -- the write-up is
compared with the saved numbers and nothing else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A number as a write-up prints one. The lookbehind keeps ``prot_02`` from
#: being the number 2 and ``v2`` from being 2.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])"
    r"(?P<sign>[-+−]?)"
    r"(?P<body>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
    r"(?P<percent>\s*%)?"
)

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"

#: Text blanked before tokenising, because its digits are not results.
_STRIPPED: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:Figure|Table)s?\s+\d+(?!\.\d)(?:\s*(?:,|and|–|-)\s*\d+(?!\.\d))*", re.I),
    re.compile(r"(?:그림|표)\s*\d+(?!\.\d)(?:\s*[,·및~-]\s*\d+(?!\.\d))*"),
    re.compile(r"\[[\d\s,;-]+\]"),
    re.compile(r"(?<![0-9])\d{4}-\d{2}-\d{2}(?![0-9])"),
    re.compile(r"(?<![0-9])\d{4}/\d{1,2}/\d{1,2}(?![0-9])"),
    re.compile(rf"\b{_MONTH}\s+\d{{4}}(?![0-9])", re.I),
    re.compile(r"(?<![0-9])\d{4}년\s*\d{1,2}월(?:\s*\d{1,2}일)?"),
    re.compile(r"(?<![0-9.])(?:19|20)\d{2}\s*(?:[-–—]|to|~|부터|까지)\s*(?:19|20)\d{2}(?!\.?\d)", re.I),
    re.compile(r"\b9[05]\s*%\s*(?:CI|confidence|신뢰)", re.I),
    re.compile(r"`[^`]*`"),
    re.compile(r"https?://\S+"),
)

_SENTENCE = re.compile(r"(?<=[.!?。])\s+|\n+")
_FLOAT_SLACK = 1e-9


@dataclass(frozen=True)
class Token:
    text: str
    value: float
    places: int
    percent: bool
    sentence: str


def _places(body: str) -> int:
    """The decimal place a written number is exact to (negative above the units
    for scientific notation: ``4.57e+04`` is exact to the hundred)."""
    mantissa, _, exponent = body.lower().partition("e")
    decimals = len(mantissa.partition(".")[2])
    return decimals - int(exponent) if exponent else decimals


def within_rounding(stored: float, written: float, places: int) -> bool:
    """Whether ``written`` is ``stored`` rounded to ``places``, either way of rounding."""
    half = 10.0 ** (-places) / 2.0
    return abs(stored - written) <= half + _FLOAT_SLACK * max(1.0, abs(stored), half)


def tokens(text: str) -> list[Token]:
    cleaned = text or ""
    for pattern in _STRIPPED:
        cleaned = pattern.sub(lambda m: " " * len(m.group(0)), cleaned)
    found: list[Token] = []
    for sentence in _SENTENCE.split(cleaned):
        for match in _NUMBER.finditer(sentence):
            body = match.group("body").replace(",", "")
            sign = -1.0 if match.group("sign") in ("-", "−") else 1.0
            found.append(Token(match.group(0).strip(), sign * float(body), _places(body),
                               bool(match.group("percent")), sentence.strip()))
    return found


def matches(token: Token, stored: float) -> bool:
    """``token`` is ``stored`` as written -- or, written as a percentage, ``stored``
    as a proportion (0.146 → 14.6%). A sign the prose drops (``a fall of 0.02``)
    is allowed: the words carry it."""
    for value in (stored, -stored):
        if within_rounding(value, token.value, token.places):
            return True
        if token.percent and within_rounding(value * 100.0, token.value, token.places):
            return True
    return False


def unmatched(text: str, metrics: dict[str, float]) -> list[Token]:
    """The numbers in ``text`` that no saved number rounds to."""
    values = [float(v) for v in metrics.values()]
    return [t for t in tokens(text) if not any(matches(t, v) for v in values)]


def check(sections: dict[str, str], metrics: dict[str, float]) -> list[dict]:
    """「찾지 못한 숫자」 per section: the number as printed and the sentence it is in."""
    out = []
    for section, text in sections.items():
        for token in unmatched(text, metrics):
            out.append({"section": section, "number": token.text, "sentence": token.sentence[:200]})
    return out
