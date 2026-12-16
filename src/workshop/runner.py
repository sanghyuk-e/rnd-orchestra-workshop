"""Running the analysis script an AI wrote, on a student's laptop.

Trimmed from rnd-orchestra `src/research_orchestrator/tools/runner.py` @ 53b76e5
(`child_env`, `_wrap_guard`, `_wrap_seatbelt`, `launch`): about 200 of its
2,033 lines. Gone on purpose: the per-script ledger and its budget, docker, R,
the font cache, the tool-facing file reader. Kept: the environment built by
allow-list, the audit-hook launcher (``python -I -P -B -X utf8``), the macOS
seatbelt around it, scratch folders inside the study. New: the whole process
*tree* is ended at the time limit (`procs.run_tree`), and a study may fail
``MAX_FAILURES`` times -- the first run and two more -- before the runner
refuses to start another.

What a run leaves, all inside the study folder:

``analysis/analysis_<n>.py``  the script, one file per saved attempt
``results/``                  what the script saved (emptied before each run)
``logs/run_<n>.log``          everything it printed -- the student's own record,
                              never sent to an AI (`results_gate` decides that)
``logs/script_runs.jsonl``    one line per attempt: saved, refused, ran, failed
``logs/script_denials.jsonl`` what the guard refused, written by the hook
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from . import dataguard, procs, script_check, study_api

#: One script, start to finish.
TIMEOUT_S = 120

#: Failed attempts a study may have -- the first and two more. A run that
#: succeeds is not counted.
MAX_FAILURES = 3

ANALYSIS_DIR = "analysis"
RESULTS_DIR = "results"
RUNS_LOG = "logs/script_runs.jsonl"
DENIALS_LOG = "logs/script_denials.jsonl"
RULES_FILE = "logs/.script_guard.json"
SCRATCH = (".cache/matplotlib", ".cache/tmp")

LAUNCHER = Path(__file__).resolve().parent / "script_guard.py"

#: The student's sentence about what keeps their laptop safe, and its 자세히.
GUARD_NOTE = "AI 가 쓴 코드는 이 노트북에서 돌고, 보호 장치가 연구 폴더 밖을 건드리지 못하게 막습니다."
GUARD_DETAILS = (
    "코드는 그 연구 폴더에만 쓸 수 있고, 실습 자료는 읽기만 하며, 집 폴더의 다른 파일 · 인터넷 · 다른 프로그램 "
    "실행에 닿지 못합니다. 한 번에 120초가 넘으면 멈춥니다. 맥에서는 운영체제의 보호(시트벨트)가 한 겹 더 "
    "있습니다."
)
WINDOWS_NOTE = (
    "Windows 에는 완전한 보호 경계가 없습니다. 파이썬 안의 감시 장치(감사 훅)만 있어서, 이를 일부러 비켜 가도록 "
    "쓴 코드는 막지 못합니다. AI 가 쓴 코드는 실행 전에 연구 폴더의 analysis 에 저장되어 그대로 볼 수 있습니다."
)


@dataclass
class Run:
    """One attempt, as the page and the next prompt read it."""

    n: int
    outcome: str  # "ok", "failed", "timed_out", "syntax", "refused"
    exit_code: int | None = None
    seconds: float = 0.0
    script: str = ""
    log: str = ""
    guards: list[str] = field(default_factory=list)
    #: Refusals the guard logged during this run that are worth reading.
    refusals: int = 0
    #: The full stderr. Kept in memory for `results_gate`; never written to a prompt as it stands.
    stderr: str = ""
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


def _runs(study: Path) -> list[dict]:
    try:
        lines = (study / RUNS_LOG).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [json.loads(line) for line in lines if line.strip()]


def failures(study: str | Path) -> int:
    return sum(1 for row in _runs(Path(study)) if row["outcome"] not in ("ok", "refused"))


def attempts_left(study: str | Path) -> int:
    return max(0, MAX_FAILURES - failures(study))


def _record(study: Path, run: Run) -> Run:
    row = {k: v for k, v in asdict(run).items() if k != "stderr"}
    row["at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    (study / "logs").mkdir(parents=True, exist_ok=True)
    with open(study / RUNS_LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return run


def _refused(study: Path) -> Run | None:
    if attempts_left(study) > 0:
        return None
    return _record(study, Run(len(_runs(study)) + 1, "refused", message=(
        f"코드 실행이 {MAX_FAILURES}번 실패해 더 돌리지 않습니다(처음 한 번과 다시 두 번). "
        "방법을 바꾸려면 새 연구로 시작해 주십시오.")))


def save_script(study: str | Path, text: str) -> tuple[Path | None, Run | None]:
    """Save ``text`` as the next ``analysis/analysis_<n>.py``. A script Python cannot
    compile is not saved: it comes back as a failed attempt (it spends one)."""
    study = Path(study)
    refused = _refused(study)
    if refused:
        return None, refused
    n = len(_runs(study)) + 1
    name = f"analysis_{n}.py"
    problem = script_check.check(text, name)
    if problem is not None:
        return None, _record(study, Run(n, "syntax", script=f"{ANALYSIS_DIR}/{name}",
                                        message=problem.for_ai(name)))
    target = study / ANALYSIS_DIR / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return target, None


def child_env(study: Path, data_file: Path) -> dict[str, str]:
    """The whole environment a script gets, by allow-list: no key of this
    process -- an API key least of all -- can reach it."""
    env = {key: os.environ[key] for key in procs.INHERITED_ENV if key in os.environ}
    env.update(procs.UTF8_ENV)
    env.update({
        study_api.DATA_ENV: str(data_file),
        study_api.RESULTS_ENV: str(study / RESULTS_DIR),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MPLCONFIGDIR": str(study / SCRATCH[0]),
        "MPLBACKEND": "Agg",
        # joblib -- scikit-learn's n_jobs -- runs in this one process; the
        # guard refuses the worker processes it would otherwise start.
        "JOBLIB_MULTIPROCESSING": "0",
    })
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = str(study / SCRATCH[1])
    return env


def interpreter() -> str:
    """This venv's python -- the console one: ``pythonw.exe`` (what the Windows
    shortcut starts the app with) gives a child no stdout to report through."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":  # pragma: no cover - Windows
        exe = exe.with_name("python.exe")
    return str(exe)


def default_layers() -> set[str]:
    return {"hook", "seatbelt"} if dataguard.seatbelt_available() else {"hook"}


def command(study: Path, rules: dataguard.Rules, script: Path,
            layers: Collection[str]) -> tuple[list[str], list[str]]:
    """The argv for ``script`` under ``layers``, and what they are called."""
    argv = [interpreter()]
    guards = []
    if "hook" in layers:
        rules_file = study / RULES_FILE
        rules_file.parent.mkdir(parents=True, exist_ok=True)
        rules_file.write_text(json.dumps(rules.payload(), indent=2), encoding="utf-8")
        # -I -P: no PYTHONPATH, no user site, not the script's folder. -B: no
        # bytecode. -X utf8: -I throws PYTHONUTF8 away, and a Korean Windows
        # would otherwise read UTF-8 files as cp949 (measured, research edition).
        argv += ["-I", "-P", "-B", "-X", "utf8", str(LAUNCHER), "--rules", str(rules_file)]
        guards.append("hook")
    argv.append(str(script))
    if "seatbelt" in layers and dataguard.seatbelt_available():
        argv = [dataguard.SEATBELT_BIN, "-p", dataguard.seatbelt_profile(rules), *argv]
        guards.append("seatbelt")
    return argv, guards


def _real_refusals(study: Path, since: int) -> int:
    try:
        lines = (study / DENIALS_LOG).read_text(encoding="utf-8").splitlines()[since:]
    except OSError:
        return 0
    return sum(1 for line in lines if line.strip() and json.loads(line).get("kind") != "noise")


def _count_lines(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0


def run(study: str | Path, script: str | Path, data_file: str | Path, *,
        timeout: float = TIMEOUT_S, home: str | Path | None = None,
        layers: Collection[str] | None = None) -> Run:
    """Run ``script`` once with the study as its one writable folder.

    ``home`` and ``layers`` are for tests: a pretend home folder, and one
    guard at a time (``{"hook"}`` is what Windows has).
    """
    study = Path(study).resolve()
    script = Path(script).resolve()
    data_file = Path(data_file).resolve()
    refused = _refused(study)
    if refused:
        return refused
    n = len(_runs(study)) + 1
    rules = dataguard.rules(study, data_file.parent, home=home)
    shutil.rmtree(study / RESULTS_DIR, ignore_errors=True)
    for folder in (RESULTS_DIR, *SCRATCH, "logs"):
        (study / folder).mkdir(parents=True, exist_ok=True)
    argv, guards = command(study, rules, script, default_layers() if layers is None else layers)
    denials_before = _count_lines(study / DENIALS_LOG)
    try:
        done = procs.run_tree(argv, cwd=study, env=child_env(study, data_file), timeout=timeout)
    finally:
        (study / RULES_FILE).unlink(missing_ok=True)
    log = f"logs/run_{n}.log"
    (study / log).write_text(
        f"$ {script.name}\nexit {done.exit_code} · {done.seconds}s · guards {' + '.join(guards) or 'none'}\n"
        f"\n--- stdout ---\n{done.stdout}\n--- stderr ---\n{done.stderr}\n",
        encoding="utf-8",
    )
    outcome = "timed_out" if done.timed_out else ("ok" if done.exit_code == 0 else "failed")
    return _record(study, Run(
        n, outcome, done.exit_code, done.seconds, script=_relative(script, study), log=log,
        guards=guards, refusals=_real_refusals(study, denials_before), stderr=done.stderr,
        message=f"{timeout:g}초 안에 끝나지 않아 멈췄습니다." if done.timed_out else "",
    ))


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name
