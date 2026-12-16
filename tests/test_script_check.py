"""Saving a script: a syntax error is refused with its line, and style never is."""

from __future__ import annotations

import json

import pytest

from workshop import runner, script_check


@pytest.mark.parametrize("text, line", [
    ("x = [1, 2\nprint(x)\n", 1),
    ("def f(:\n    pass\n", 1),
    ("a = 1\nif a\n    print(a)\n", 2),
    ("a = 1\n  b = 2\n", 2),
    ("print('unclosed)\n", 1),
])
def test_a_syntax_error_is_refused_with_its_line(text, line):
    problem = script_check.check(text)
    assert problem is not None and problem.line == line
    assert f"line {line}" in problem.for_ai("analysis_1.py")
    assert f"{line}번째 줄" in problem.for_student()


def test_a_nul_byte_is_refused():
    assert script_check.check("x = 1\x00\n") is not None


@pytest.mark.parametrize("text", [
    "import os, sys, json\n",                                  # unused imports
    "x=1;y=2\n" + "z = '" + "a" * 300 + "'\n",                 # crowded and very long
    "def f( a ,b ):\n  return a+b\n",                          # two-space indent, odd spacing
    "l = 1\nO = 0\nI = l\n",                                   # ambiguous names
    "",                                                        # empty
])
def test_style_is_never_a_reason_to_refuse(text):
    assert script_check.check(text) is None


def test_nothing_is_run_by_checking(tmp_path):
    marker = tmp_path / "ran"
    assert script_check.check(f"open({str(marker)!r}, 'w').write('x')\n") is None
    assert not marker.exists()


def test_the_runner_does_not_save_a_script_that_does_not_compile(tmp_path):
    study = tmp_path / "study"
    saved, refused = runner.save_script(study, "x = [1, 2\n")
    assert saved is None and refused is not None and refused.outcome == "syntax"
    assert "line 1" in refused.message
    assert not (study / "analysis").exists() or not list((study / "analysis").iterdir())
    rows = [json.loads(line) for line in (study / runner.RUNS_LOG).read_text(encoding="utf-8").splitlines()]
    assert rows[0]["outcome"] == "syntax", "a refused save is an attempt the study spent"
    saved, refused = runner.save_script(study, "x = [1, 2]\n")
    assert refused is None and saved.read_text(encoding="utf-8") == "x = [1, 2]\n"
