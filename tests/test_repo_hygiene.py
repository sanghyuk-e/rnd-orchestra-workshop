"""What the repository says about itself: what git ignores, and under which licence each part is.

`Claude outputs/` is the folder a Cowork conversation writes into the top of a
connected folder when it hands a file down -- it happened to the research
edition on 10/29, 12/2 and 12/9. Untracked, it would make `git status` dirty in
a developer's checkout; ignored, it is nobody's business.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _ignore_lines() -> list[str]:
    return [line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]


def test_cowork_outputs_are_ignored_by_rule():
    assert "Claude outputs/" in _ignore_lines()


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(), reason="not a git checkout")
@pytest.mark.parametrize("path", ["Claude outputs/poster.pptx", "Claude outputs/notes/a b.md"])
def test_git_itself_ignores_a_file_there(path):
    done = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT, check=False)
    assert done.returncode == 0, f"git does not ignore {path!r}"


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(), reason="not a git checkout")
def test_the_data_and_the_licences_are_not_ignored():
    for path in ("data/cohort.csv", "data/codebook.md", "data/README.md", "data/LICENSE", "LICENSE"):
        done = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT, check=False)
        assert done.returncode == 1, f"{path} would be ignored"


def test_the_code_is_mit_and_the_data_is_cc_by():
    code = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert code.startswith("MIT License") and "Jack (Sang-hyuk Lee)" in code
    data = (ROOT / "data" / "LICENSE").read_text(encoding="utf-8")
    assert "CC BY 4.0" in data and "creativecommons.org/licenses/by/4.0/legalcode" in data
    assert "Jack (Sang-hyuk Lee)" in data


def test_the_readme_says_which_licence_covers_what():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "MIT" in readme and "CC BY 4.0" in readme
    assert "data/LICENSE" in readme or "(data/LICENSE)" in readme


def test_the_cohort_is_kept_with_lf_endings_on_every_system():
    """`* text=auto eol=lf`: a Windows checkout must have the same bytes the seed makes."""
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "* text=auto eol=lf" in attributes
    assert b"\r\n" not in (ROOT / "data" / "cohort.csv").read_bytes()[:100_000]
