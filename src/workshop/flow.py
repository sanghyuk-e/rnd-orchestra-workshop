"""One study, in order: design, analysis code, result review, the student's choice, short summary.

The app's study flow. The page starts a study here and reads it back from here,
the command line (`rehearsal`, ``python -m workshop.agents``) walks the same
steps, and every step is written to the study folder as it happens:

``study.json``      where the study stands -- what the page draws
``logs/ai/``        every prompt sent and every reply (`agents.base.call`)
``analysis/``       each script the AI wrote; ``logs/run_<n>.log`` what it printed
``results/``        the saved numbers and figures of the last run
``summary.json``    the write-up and its 「찾지 못한 숫자」

There is one human gate, after the result review: the student chooses
「그대로 정리」 (``write_up``), which goes on to the summary, or 「방법을 바꿔
다시」 (``revise``), which goes back to the design with the review in its
prompt. The study waits there with no thread behind it, so a gate survives
the app being turned off.

Four limits, each said on the page in one line when it is reached
(`limit_text`): AI calls (`agents.base.MAX_CALLS`, 8, retries included),
failed script runs (`runner.MAX_FAILURES`, 3 -- the first and two fixes),
one script's time (`runner.TIMEOUT_S`, 120 s) and the study's working time
(`STUDY_S`, 20 minutes). The working time is the AI's turns and the scripts'
runs; the time a study sits at the gate while the student reads is not
counted, since that is the part of the class the study is for.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import check_numbers, paths, procs, prompts, results_gate, runner, study_api
from . import summary as structure
from .agents import base

log = logging.getLogger("workshop")

STATE_FILE = "study.json"
SUMMARY_FILE = "summary.json"
SCHEMA = 1

STAGES = prompts.STAGES
STAGE_NAMES = {"design": "설계", "code": "분석 코드", "review": "결과 검토", "summary": "정리"}

#: A study's working time: the AI's turns and the scripts' runs, not the gate.
STUDY_S = 20 * 60

CHOICES = ("write_up", "revise")

#: The fewest AI calls a 「방법을 바꿔 다시」 needs to reach a write-up: one for each
#: stage of a new round, and the write-up. The gate offers it only when that many
#: are left, so that either of its buttons ends in a write-up.
REVISE_CALLS = len(STAGES)

#: Kept back for the write-up: no other stage may spend the study's last call.
SUMMARY_RESERVE = 1

#: When a new round runs out of calls before its review, the write-up is made
#: from the round before it -- the one the student chose to leave.
FALL_BACK = ("AI 호출이 모자라 바꾼 방법을 끝까지 돌리지 못했습니다. 앞 바퀴의 설계 · 결과 · 검토로 정리합니다.")
ROUNDS_DIR = "rounds"


def revise_problem(calls_used: int, limits_calls: int) -> str:
    """Why the gate cannot offer 「방법을 바꿔 다시」, or "" when it can."""
    left = max(0, limits_calls - calls_used)
    if left >= REVISE_CALLS:
        return ""
    return (f"남은 AI 호출 {left}회로는 방법을 바꿔 다시 돌 수 없습니다(설계부터 정리까지 {REVISE_CALLS}회가 필요합니다). "
            "「그대로 정리」로 지금 결과를 정리할 수 있습니다.")

#: A study folder's name: what `Desk.start` makes, and all the page may name.
ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")


@dataclass(frozen=True)
class Limits:
    calls: int = base.MAX_CALLS
    script_s: float = float(runner.TIMEOUT_S)
    study_s: float = float(STUDY_S)
    #: Not a setting: the runner's own count, here so the page can say it.
    failures: int = runner.MAX_FAILURES


def limit_text(kind: str, limits: Limits) -> str:
    """The one line the page says when ``kind`` of limit stopped the study."""
    minutes = int(limits.study_s // 60)
    return {
        "calls": f"AI 호출 상한({limits.calls}회)에 닿아 멈췄습니다. 새 연구로 시작해 주십시오.",
        # Every stage but the write-up stops one call short of the cap (`SUMMARY_RESERVE`).
        "calls_reserve": (f"AI 호출 상한({limits.calls}회) 가운데 정리 글 몫 {SUMMARY_RESERVE}회만 남아 멈췄습니다. "
                          "새 연구로 시작해 주십시오."),
        "fixes": (f"코드 실행이 {limits.failures}번 실패해 멈췄습니다(처음 한 번과 고쳐서 다시 "
                  f"{limits.failures - 1}번). 새 연구로 시작해 주십시오."),
        "study_time": (f"연구 하나에 쓸 수 있는 시간({minutes}분)을 다 써서 멈췄습니다. "
                       "새 연구로 시작해 주십시오." if minutes else
                       f"연구 하나에 쓸 수 있는 시간({limits.study_s:g}초)을 다 써서 멈췄습니다. "
                       "새 연구로 시작해 주십시오."),
    }[kind]


INTERRUPTED = "앱이 꺼져서 연구가 멈췄습니다. 새 연구로 시작해 주십시오."
CANCELLED = "앱을 끄면서 연구를 멈췄습니다. 새 연구로 시작해 주십시오."
BROKEN = "연구를 진행하는 중에 앱에 문제가 생겨 멈췄습니다. 앱 폴더의 logs 폴더를 진행자에게 보여 주십시오."


class _Limit(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class _Cancelled(Exception):
    """The app is being turned off: stop where the study stands."""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _empty_stage(stage: str) -> dict[str, Any]:
    record: dict[str, Any] = {"state": "waiting", "seconds": 0.0, "started_at": None, "calls": [],
                              "reply": None, "notice": ""}
    if stage == "code":
        record.update({"runs": [], "results": None})
    if stage == "summary":
        record["missing_numbers"] = []
    return record


def read_state(folder: str | os.PathLike) -> dict | None:
    try:
        data = json.loads((Path(folder) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA else None


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # pragma: no cover - Windows: a reader has it open for a moment
            if attempt == 19:
                raise
            time.sleep(0.05)


def call_record(folder: str | os.PathLike, n: int) -> dict | None:
    """The n-th AI call of a study as `agents.base` wrote it down, or None."""
    folder = Path(folder) / "logs" / "ai"
    for path in sorted(folder.glob(f"{int(n):02d}-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("n") == n:
            return data
    return None


class Study:
    """One study folder and the steps that fill it."""

    def __init__(self, folder: str | os.PathLike, agent: base.Agent | None, *,
                 data_file: str | os.PathLike | None = None, home: str | os.PathLike | None = None,
                 layers: Collection[str] | None = None, limits: Limits | None = None,
                 clock: Callable[[], float] = time.monotonic, say: Callable[[str], None] | None = None):
        self.folder = Path(folder)
        self.agent = agent
        self.home = home
        self.layers = layers
        self.limits = limits or Limits()
        self.clock = clock
        self.say = say or (lambda _line: None)
        self.state: dict[str, Any] = read_state(self.folder) or {}
        named = data_file or self.state.get("data_file") or paths.data_dir() / "cohort.csv"
        self.data_file = Path(named)
        #: In this process only: what was asked (stage, attempts), and each run as the runner returned it.
        self.asked: list[dict] = []
        self.runs: list[runner.Run] = []
        self.cancelled = threading.Event()
        #: Told which program could not use its login, so the 준비 card stops calling it ready.
        self.on_login_problem: Callable[[str, bool], None] | None = None
        self._lock = threading.Lock()
        self._published = json.dumps(self.state, ensure_ascii=False)
        self._segment: float | None = None
        self._stage_t0 = 0.0
        self._context: str | None = None

    # -- the record ----------------------------------------------------------------

    @classmethod
    def create(cls, folder: str | os.PathLike, agent: base.Agent, *, question: str, tool: str = "",
               **kwargs: Any) -> "Study":
        study = cls(folder, agent, **kwargs)
        study.folder.mkdir(parents=True, exist_ok=True)
        study.state = {
            "schema": SCHEMA,
            "id": study.folder.name,
            "question": question.strip(),
            "tool": tool or agent.name,
            "created_at": _now(),
            "status": "running",
            "stage": "design",
            "round": 1,
            "worked_s": 0.0,
            "running_since": None,
            "stopped": "",
            "limit": "",
            "detail": "",
            "data_file": str(study.data_file),
            "limits": asdict(study.limits),
            "stages": {stage: _empty_stage(stage) for stage in STAGES},
            "rounds": [],
        }
        study.save()
        return study

    def save(self) -> None:
        with self._lock:
            text = json.dumps(self.state, ensure_ascii=False, indent=2)
            self._published = text
        _write_atomic(self.folder / STATE_FILE, text)

    def snapshot(self) -> dict:
        """What the page draws: the record as last saved, and the two counts kept elsewhere."""
        with self._lock:
            data = json.loads(self._published)
        return with_counts(self.folder, data)

    @property
    def status(self) -> str:
        return str(self.state.get("status", ""))

    # -- time ------------------------------------------------------------------------

    def worked(self) -> float:
        extra = self.clock() - self._segment if self._segment is not None else 0.0
        return float(self.state.get("worked_s", 0.0)) + extra

    def _remaining(self) -> float:
        return self.limits.study_s - self.worked()

    # -- running -------------------------------------------------------------------

    def run(self) -> dict:
        """Go on from where the study stands, until the gate, the end, or a stop."""
        if self.status != "running":
            return self.state
        self._segment = self.clock()
        self.state["running_since"] = time.time()
        self.save()
        steps = {"design": self._design, "code": self._code, "review": self._review, "summary": self._summary}
        try:
            while self.status == "running":
                if self.cancelled.is_set():
                    self._stop(CANCELLED)
                    break
                try:
                    steps[self.state["stage"]]()
                except _Limit as hit:
                    if hit.kind == "calls_reserve" and self._can_fall_back():
                        self._fall_back()
                        continue
                    raise
        except _Cancelled:
            self._stop(CANCELLED)
        except _Limit as hit:
            self._stop(limit_text(hit.kind, self.limits), limit=hit.kind)
        except base.LoginError as exc:
            # Which program, so the page can offer its login right there.
            tool = str(self.state.get("tool") or "")
            self.state["login"] = {"tool": tool, "expired": exc.expired}
            self._stop(exc.text, detail=exc.detail)
            if self.on_login_problem is not None and tool:
                self.on_login_problem(tool, exc.expired)
        except base.AgentError as exc:
            self._stop(exc.text, detail=exc.detail)
        except Exception as exc:  # noqa: BLE001 - a fault of the app still ends in words on the page
            log.exception("study %s failed", self.folder.name)
            self._stop(BROKEN, detail=f"{type(exc).__name__}: {exc}")
        finally:
            self.state["worked_s"] = round(self.worked(), 2)
            self._segment = None
            self.state["running_since"] = None
            self.save()
        return self.state

    def decide(self, choice: str) -> None:
        """The student's answer at the gate. Sets the next stage; `run` goes on from it."""
        if self.status != "gate":
            raise ValueError("이 연구는 지금 선택을 기다리고 있지 않습니다.")
        if choice not in CHOICES:
            raise ValueError("알 수 없는 선택입니다.")
        if choice == "revise":
            problem = revise_problem(base.calls_used(self.folder), self.limits.calls)
            if problem:
                raise ValueError(problem)
        stages = self.state["stages"]
        entry = {
            "round": self.state["round"],
            "design": stages["design"]["reply"],
            "review": stages["review"]["reply"],
            "runs": stages["code"]["runs"],
            "choice": choice,
            "decided_at": _now(),
        }
        if choice == "revise":
            # What a write-up of this round needs, should the next one run out
            # of calls: the three stages as they stand, and the result files.
            entry["stages"] = copy.deepcopy({k: stages[k] for k in ("design", "code", "review")})
            kept = self.folder / ROUNDS_DIR / f"round_{self.state['round']}" / runner.RESULTS_DIR
            shutil.rmtree(kept, ignore_errors=True)
            if (self.folder / runner.RESULTS_DIR).is_dir():
                shutil.copytree(self.folder / runner.RESULTS_DIR, kept)
        self.state["rounds"].append(entry)
        if choice == "write_up":
            self.state["stage"] = "summary"
        else:
            self.state["round"] += 1
            for stage in ("design", "code", "review"):
                stages[stage] = _empty_stage(stage)
            self.state["stage"] = "design"
        self.state["status"] = "running"
        self.save()

    def _enter(self, stage: str) -> dict:
        record = self.state["stages"][stage]
        record["state"] = "running"
        record["started_at"] = time.time()
        self.state["stage"] = stage
        self._stage_t0 = self.clock()
        self.save()
        return record

    def _leave(self, stage: str, state: str = "done") -> None:
        record = self.state["stages"][stage]
        record["seconds"] = round(float(record["seconds"]) + self.clock() - self._stage_t0, 2)
        record["started_at"] = None
        record["state"] = state

    def _stop(self, text: str, *, limit: str = "", detail: str = "") -> None:
        stage = self.state.get("stage")
        if stage in STAGES and self.state["stages"][stage]["state"] == "running":
            self._leave(stage, "stopped")
        self.state.update({"status": "stopped", "stopped": text, "limit": limit, "detail": detail[:600]})
        self.say(f"멈춤: {text}")

    def _can_fall_back(self) -> bool:
        rounds = self.state.get("rounds") or []
        return (self.state.get("stage") in ("design", "code", "review") and bool(rounds)
                and rounds[-1].get("choice") == "revise" and bool(rounds[-1].get("stages"))
                and base.calls_used(self.folder) < self.limits.calls)

    def _fall_back(self) -> None:
        """A new round ran out of calls: write up the round before it instead."""
        stage = self.state["stage"]
        if self.state["stages"][stage]["state"] == "running":
            self._leave(stage, "stopped")
        stages = self.state["stages"]
        previous = self.state["rounds"][-1]
        self.state["rounds"].append({
            "round": self.state["round"],
            "design": stages["design"]["reply"],
            "runs": stages["code"]["runs"],
            "choice": "out_of_calls",
            "decided_at": _now(),
        })
        for key, record in previous["stages"].items():
            stages[key] = copy.deepcopy(record)
        self.state["round"] = previous["round"]
        results = self.folder / runner.RESULTS_DIR
        kept = self.folder / ROUNDS_DIR / f"round_{previous['round']}" / runner.RESULTS_DIR
        shutil.rmtree(results, ignore_errors=True)
        if kept.is_dir():
            shutil.copytree(kept, results)
        stages["summary"]["notice"] = FALL_BACK
        self.state["stage"] = "summary"
        self.say(f"[fall back] {FALL_BACK}")
        self.save()

    def _context_text(self) -> str:
        if self._context is None:
            codebook_path = self.data_file.parent / "codebook.md"
            codebook = codebook_path.read_text(encoding="utf-8") if codebook_path.is_file() else ""
            shape = structure.summarise(self.data_file)
            self._columns = {c.name for c in shape.columns}
            self._codebook = codebook
            self._context = prompts.context(self.state["question"], codebook, shape.as_prompt())
        return self._context

    def _check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise _Cancelled()

    def _ask(self, stage: str, prompt: str) -> base.Reply:
        self._check_cancelled()
        remaining = self._remaining()
        if remaining <= 0:
            raise _Limit("study_time")
        record = self.state["stages"][stage]
        before = base.calls_made(self.folder)
        timeout = min(base.CALL_TIMEOUT_S, remaining)
        try:
            # Every stage but the write-up leaves the study's last call to it.
            cap = self.limits.calls - (0 if stage == "summary" else SUMMARY_RESERVE)
            reply = base.call(self.agent, stage=stage, instructions=prompts.instructions(stage), prompt=prompt,
                              study_dir=self.folder, max_calls=cap, timeout=timeout)
        except base.BudgetExceeded as exc:
            raise _Limit("calls" if stage == "summary" else "calls_reserve") from exc
        except base.CallTimeout:
            if timeout < base.CALL_TIMEOUT_S:
                raise _Limit("study_time") from None
            raise
        finally:
            record["calls"] += list(range(before + 1, base.calls_made(self.folder) + 1))
            self.save()
        if reply.notice:
            record["notice"] = reply.notice
        self.asked.append({"stage": stage, "attempts": reply.attempts, "calls_used": reply.calls_used,
                           "notice": reply.notice})
        self.say(f"[{stage}] AI 호출 {reply.attempts}회 · 이 연구에서 지금까지 {reply.calls_used}회")
        return reply

    # -- the four stages -----------------------------------------------------------

    def _design(self) -> None:
        record = self._enter("design")
        previous = self.state["rounds"][-1] if self.state["round"] > 1 and self.state["rounds"] else None
        reply = self._ask("design", prompts.design_task(self._context_text(), previous))
        record["reply"] = reply.value.model_dump()
        self._leave("design")
        self.state["stage"] = "code"
        self.save()

    def _code(self) -> None:
        record = self._enter("code")
        design = self.state["stages"]["design"]["reply"]
        task = prompts.code_task(self._context_text(), design)
        reply = self._ask("code", task)
        while True:
            value = reply.value
            record["reply"] = {"script": value.script, "explanation": value.explanation,
                               "metrics": value.metrics, "figures": value.figures}
            saved, refused = runner.save_script(self.folder, value.script)
            remaining = self._remaining()
            if remaining <= 0 and refused is None:
                raise _Limit("study_time")
            timeout = min(self.limits.script_s, remaining)
            attempt = refused or runner.run(self.folder, saved, self.data_file, timeout=timeout,
                                            home=self.home, layers=self.layers)
            self.runs.append(attempt)
            known = results_gate.known_words(value.script, self._codebook, columns=self._columns)
            results = results_gate.gate(self.folder, attempt, known=known)
            record["runs"].append(_run_view(self.folder, attempt, results, self.limits))
            record["results"] = results
            self.say(f"[run {attempt.n}] {attempt.outcome} · 종료 {attempt.exit_code} · {attempt.seconds}초 · "
                     f"보호 {' + '.join(attempt.guards) or '-'} · 숫자 {len(results['metrics'])}개 · "
                     f"그림 {len(results['figures'])}개")
            for line in results["error"]:
                self.say(f"         {line}")
            self.save()
            self._check_cancelled()
            if attempt.ok:
                break
            if attempt.outcome == "refused" or runner.attempts_left(self.folder) == 0:
                raise _Limit("fixes")
            if attempt.outcome == "timed_out" and timeout < self.limits.script_s:
                raise _Limit("study_time")
            reply = self._ask("code", prompts.code_fix_task(task, results_gate.as_prompt(results), value.script))
        self._leave("code")
        self.state["stage"] = "review"
        self.save()

    def _review(self) -> None:
        record = self._enter("review")
        code = self.state["stages"]["code"]
        last = code["runs"][-1]
        prompt = prompts.review_task(self.state["stages"]["design"]["reply"], last["script"],
                                     code["reply"]["script"], results_gate.as_prompt(code["results"]))
        reply = self._ask("review", prompt)
        record["reply"] = reply.value.model_dump()
        self._leave("review")
        self.state["stage"] = "gate"
        self.state["status"] = "gate"
        self.save()

    def _summary(self) -> None:
        record = self._enter("summary")
        results = self.state["stages"]["code"]["results"]
        prompt = prompts.summary_task(self.state["question"], self.state["stages"]["design"]["reply"],
                                      self.state["stages"]["review"]["reply"], results_gate.as_prompt(results))
        reply = self._ask("summary", prompt)
        sections = reply.value.model_dump()
        missing = check_numbers.check({k: v for k, v in sections.items() if k != "title"}, results["metrics"])
        record["reply"] = sections
        record["missing_numbers"] = missing
        _write_atomic(self.folder / SUMMARY_FILE, json.dumps(
            {"summary": sections, "missing_numbers": missing}, ensure_ascii=False, indent=2))
        self._leave("summary")
        self.state["stage"] = ""
        self.state["status"] = "done"
        self.save()


def _run_view(folder: Path, attempt: runner.Run, results: dict, limits: Limits) -> dict:
    """One run as the page shows it: the student's own numbers with their labels, unmasked --
    the masking is for what goes back to the AI, and this stays on the student's screen."""
    saved = study_api.read_metrics(folder / runner.RESULTS_DIR) if attempt.outcome not in ("refused", "syntax") else {}
    message = attempt.message
    if attempt.outcome == "timed_out":
        message = f"스크립트가 {limits.script_s:g}초 안에 끝나지 않아 멈췄습니다."
    return {
        "n": attempt.n,
        "outcome": attempt.outcome,
        "exit_code": attempt.exit_code,
        "seconds": attempt.seconds,
        "script": attempt.script,
        "log": attempt.log,
        "guards": attempt.guards,
        "message": message,
        "error": results["error"],
        "metrics": [{"name": name, **entry} for name, entry in saved.items()],
        "figures": results["figures"],
    }


def with_counts(folder: Path, data: dict) -> dict:
    """``data`` with what the ledgers say: AI calls used, script runs failed, and the clock."""
    data = dict(data)
    data["calls_used"] = base.calls_used(folder)
    if data.get("status") == "gate":
        calls = int((data.get("limits") or {}).get("calls") or base.MAX_CALLS)
        problem = revise_problem(data["calls_used"], calls)
        data["revise"] = {"allowed": not problem, "why": problem}
    data["failures"] = runner.failures(folder)
    data["now"] = time.time()
    data["folder"] = str(folder)
    return data


def new_folder(parent: Path, name: str) -> Path:
    """``parent/name``, or ``name-2``, ``-3``, ... -- never a folder that is already there."""
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        candidate = parent / (name if n == 1 else f"{name}-{n}")
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(f"no free folder name for {name}")


class Desk:
    """The studies this app runs: at most one at a time, each in a thread of its own.

    The page asks here and gets an answer at once; the study goes on in its
    thread and writes ``study.json`` as it does, which is what the page reads.
    """

    def __init__(self, studies_dir: str | os.PathLike, make_agent: Callable[[str], base.Agent], *,
                 data_file: str | os.PathLike | None = None, limits: Limits | None = None,
                 home: str | os.PathLike | None = None, layers: Collection[str] | None = None,
                 on_login_problem: Callable[[str, bool], None] | None = None):
        self.studies_dir = Path(studies_dir)
        self.on_login_problem = on_login_problem
        self.make_agent = make_agent
        self.data_file = Path(data_file) if data_file else paths.data_dir() / "cohort.csv"
        self.limits = limits or Limits()
        self.home = home
        self.layers = layers
        self._lock = threading.Lock()
        self._live: dict[str, Study] = {}
        self._threads: dict[str, threading.Thread] = {}

    def folder(self, study_id: str) -> Path | None:
        """The folder for ``study_id``, when it names one of this app's studies -- and nothing else."""
        if not study_id or len(study_id) > 80 or not set(study_id) <= ID_CHARS or study_id.startswith("."):
            return None
        folder = self.studies_dir / study_id
        return folder if (folder / STATE_FILE).is_file() else None

    def newest(self) -> str | None:
        """The study started last, by its own record of when."""
        if not self.studies_dir.is_dir():
            return None
        found = []
        for folder in self.studies_dir.iterdir():
            state = read_state(folder) if folder.is_dir() else None
            if state is not None:
                found.append((str(state.get("created_at") or ""), folder.name))
        return max(found)[1] if found else None

    def running(self) -> bool:
        with self._lock:
            return any(thread.is_alive() for thread in self._threads.values())

    def _study(self, folder: Path, agent: base.Agent | None, **kwargs: Any) -> Study:
        return Study(folder, agent, data_file=self.data_file, home=self.home, layers=self.layers,
                     limits=self.limits, **kwargs)

    def _go(self, study: Study) -> None:
        study.on_login_problem = self.on_login_problem

        def work() -> None:
            study.run()

        thread = threading.Thread(target=work, name=f"study-{study.folder.name}", daemon=True)
        with self._lock:
            self._live[study.folder.name] = study
            self._threads[study.folder.name] = thread
        thread.start()

    def start(self, question: str, tool: str) -> Study:
        question = (question or "").strip()
        if not question:
            raise ValueError("질문을 적어 주십시오.")
        if len(question) > 2000:
            raise ValueError("질문이 너무 깁니다. 2,000자 안으로 적어 주십시오.")
        if self.running():
            raise ValueError("진행 중인 연구가 있습니다. 끝난 뒤에 시작해 주십시오.")
        agent = self.make_agent(tool)
        folder = new_folder(self.studies_dir, f"study-{datetime.now():%Y%m%d-%H%M%S}")
        study = Study.create(folder, agent, question=question, tool=tool, data_file=self.data_file,
                             home=self.home, layers=self.layers, limits=self.limits)
        self._go(study)
        return study

    def decide(self, study_id: str, choice: str) -> Study:
        folder = self.folder(study_id)
        if folder is None:
            raise ValueError("그 연구를 찾지 못했습니다.")
        if self.running():
            raise ValueError("진행 중인 연구가 있습니다.")
        with self._lock:
            study = self._live.get(study_id)
        if study is None:
            study = self._study(folder, None)
            if not study.state:
                raise ValueError("그 연구를 찾지 못했습니다.")
        study.decide(choice)  # raises when the study is not at its gate
        study.agent = self.make_agent(str(study.state.get("tool") or ""))
        self._go(study)
        return study

    def view(self, study_id: str | None = None) -> dict | None:
        """``study_id``'s record, or the newest study's when none is named."""
        if study_id is None:
            study_id = self.newest()
            if study_id is None:
                return None
        folder = self.folder(study_id)
        if folder is None:
            return None
        with self._lock:
            study = self._live.get(study_id)
            alive = bool(self._threads.get(study_id) and self._threads[study_id].is_alive())
        if study is not None:
            return study.snapshot()
        state = read_state(folder)
        if state is None:
            return None
        if state.get("status") == "running" and not alive:
            # Written by an app that is no longer running: it will not go on by itself.
            state.update({"status": "stopped", "stopped": INTERRUPTED, "running_since": None})
            stage = state.get("stage")
            if stage in STAGES and state["stages"][stage]["state"] == "running":
                state["stages"][stage]["state"] = "stopped"
                state["stages"][stage]["started_at"] = None
            _write_atomic(folder / STATE_FILE, json.dumps(state, ensure_ascii=False, indent=2))
        return with_counts(folder, state)

    def stop_all(self, wait: float = 0.0) -> None:
        """The app is being turned off: every study stops where it stands, and a
        script that is running is ended rather than left without its clock."""
        with self._lock:
            studies = list(self._live.values())
            threads = list(self._threads.values())
        for study in studies:
            study.cancelled.set()
        procs.end_children()
        deadline = time.monotonic() + wait
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
