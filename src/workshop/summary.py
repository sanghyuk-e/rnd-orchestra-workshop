"""The data's shape, for a prompt: column names, kinds, the row count and missing shares -- never a value.

The AI designs the study and writes the script from the codebook and this;
it is given no file tool and never sees a row. Replaces, for this edition, the
research edition's 2,269-line `privacy.py`, most of which exists because its
roles *could* read files.

What is sent, and why each piece cannot carry a person's value:

* **the file name, the row and column counts** -- what the codebook says too;
* **each column's name, in the file's order** -- unless the first line does not
  look like names (a file with no header has a person's values on its first
  line): then the columns are sent as ``column_1`` ... and the AI is told so;
* **each column's kind** (`number`, `integer`, `date`, `category`, `text`,
  `identifier`) -- worked out from the values here, in this process, and sent
  as one word: no example, range, mean, list of categories or count of them;
* **each column's missing share**, as a percentage with one decimal. A count
  under ``SMALL`` (5) -- four people missing a value, or four people having
  one -- is sent as "fewer than 5" rather than a number: a column that only a
  handful of people have filled in says something about those few, and a
  date column's share is an event rate the analysis will report anyway.

Deliberately **not** sent, although each would help a model and none is a
row: the number of distinct values (a column with one value is a constant
whose value the codebook names; a column with two is a binary variable -- both
follow from the codebook), minima and maxima (the edges of a distribution are
one person each), and example rows, even invented ones (the codebook's value
ranges do that job without coming from the data).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

#: Below this, a count is "fewer than 5" rather than a number.
SMALL = 5

#: Cells read as missing. The cohort leaves them empty; a hand-made file may not.
MISSING = {"", "na", "n/a", "nan", "null", "none", "."}

_INT = re.compile(r"[-+]?\d+")
_FLOAT = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?")
#: A column name that names an identifier.
_ID_NAME = re.compile(r"(^|_)(id|ids|eid|mrn|pid)$", re.IGNORECASE)
#: A header cell that is not a name: a number, a date, or a code with four or
#: more digits in it (``SYN00001``).
_NOT_A_NAME = re.compile(r"^[-+]?[\d.,]+$|^\d{4}-\d{2}-\d{2}|\d{4,}")

#: More distinct values than this, and a text column is free text, not a category.
CATEGORY_LIMIT = 50


@dataclass
class Column:
    name: str
    kind: str
    missing: str


@dataclass
class Summary:
    file: str
    rows: int
    columns: list[Column] = field(default_factory=list)
    header: bool = True

    def as_prompt(self) -> str:
        lines = [
            f"Data file: {self.file}. {self.rows} rows, {len(self.columns)} columns.",
            "No values from the data are shown here: only names, kinds and the share of missing cells.",
        ]
        if not self.header:
            lines.append("The first line does not look like column names, so the columns are numbered.")
        lines.append("")
        lines.append("column | kind | missing")
        lines += [f"{c.name} | {c.kind} | {c.missing}" for c in self.columns]
        return "\n".join(lines) + "\n"


def _looks_like_header(cells: list[str]) -> bool:
    names = [c.strip() for c in cells]
    if not names or any(not n or len(n) > 64 or _NOT_A_NAME.search(n) for n in names):
        return False
    return len(set(names)) == len(names)


def _kind(name: str, present: list[str], rows: int) -> str:
    if _ID_NAME.search(name):
        return "identifier"
    if not present:
        return "category"
    if all(_INT.fullmatch(v) for v in present):
        return "integer"
    if all(_FLOAT.fullmatch(v) for v in present):
        return "number"
    if all(_DATE.fullmatch(v) for v in present):
        return "date"
    distinct = len(set(present))
    if distinct == len(present) and len(present) >= SMALL:
        return "identifier"  # every value different: a key, whatever its name
    return "category" if distinct <= CATEGORY_LIMIT else "text"


def _share(missing: int, rows: int) -> str:
    if rows == 0 or missing == 0:
        return "0%"
    if missing < SMALL:
        return f"fewer than {SMALL} rows"
    if rows - missing == 0:
        return "100%"
    if rows - missing < SMALL:
        return f"all but fewer than {SMALL} rows"
    return f"{100 * missing / rows:.1f}%"


def summarise(path: str | Path) -> Summary:
    """The shape of one comma-separated file, read here and never sent whole."""
    path = Path(path)
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        first = next(reader, [])
        header = _looks_like_header(first)
        names = [c.strip() for c in first] if header else [f"column_{i + 1}" for i in range(len(first))]
        values: list[list[str]] = [[] for _ in names]
        rows = 0
        for line in ([] if header else [first]) + [*reader]:
            rows += 1
            for i in range(len(names)):
                values[i].append(line[i].strip() if i < len(line) else "")
    summary = Summary(file=path.name, rows=rows, header=header)
    for name, cells in zip(names, values):
        present = [v for v in cells if v.lower() not in MISSING]
        summary.columns.append(Column(name, _kind(name, present, rows), _share(rows - len(present), rows)))
    return summary
