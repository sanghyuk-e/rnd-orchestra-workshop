"""What a student's machine downloads, held to the lock file."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Libraries that read or write files from C, past python's own `open` -- which
#: is where the next bundle's guard on analysis scripts watches. None may arrive
#: as somebody's dependency.
REFUSED = {"lxml", "cffi", "uvloop", "grpcio", "pyarrow", "pyreadstat", "h5py", "tables",
           "python-pptx", "xlsxwriter", "pycparser", "cryptography"}

DEV_ONLY = {"pytest", "playwright", "greenlet", "pyee", "iniconfig", "pluggy", "pygments", "colorama"}


def _lock() -> dict:
    with open(ROOT / "uv.lock", "rb") as handle:
        return tomllib.load(handle)


def test_no_library_that_opens_files_from_c_is_locked():
    names = {package["name"] for package in _lock()["package"]}
    assert not names & REFUSED, sorted(names & REFUSED)


def test_the_app_itself_needs_no_web_framework_and_no_node():
    names = {package["name"] for package in _lock()["package"]}
    for heavy in ("langgraph", "langchain", "fastapi", "flask", "uvicorn", "starlette", "claude-agent-sdk", "mcp"):
        assert heavy not in names, heavy


def test_what_is_installed_for_a_student_is_the_expected_set():
    """Change this list on purpose: every name here is megabytes on thirty laptops."""
    lock = _lock()
    names = {package["name"] for package in lock["package"]} - DEV_ONLY - {"rnd-orchestra-workshop"}
    assert names == {
        "annotated-types", "autograd", "autograd-gamma", "cloudpickle", "contourpy", "cycler", "fonttools",
        "formulaic", "interface-meta", "joblib", "kiwisolver", "lifelines", "matplotlib", "narwhals", "numpy",
        "packaging", "pandas", "patsy", "pillow", "pydantic", "pydantic-core", "pyparsing", "python-dateutil",
        "pytz", "scikit-learn", "scipy", "statsmodels", "tabulate", "threadpoolctl", "typing-extensions",
        "typing-inspection", "tzdata", "wrapt",
    }


def test_python_is_pinned_to_one_minor_version():
    with open(ROOT / "pyproject.toml", "rb") as handle:
        project = tomllib.load(handle)["project"]
    assert project["requires-python"] == ">=3.12,<3.13"
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.12"
