"""The study flow: four stages, one gate, four limits -- with the fake AI and the real runner.

What is checked is the study folder: `study.json` as the page reads it, the
prompts `agents.base` wrote down, and where each limit stops the study and
what it says when it does.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

from workshop import flow, prompts, rehearsal
from workshop.agents.fake import FakeAgent

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "기본 정보로 심혈관 질환을 예측할 수 있습니까?"


@pytest.fixture
def place(tmp_path):
    home = tmp_path / "home"
    data = home / "app" / "data"
    data.mkdir(parents=True)
    for name in ("cohort.csv", "codebook.md"):
        shutil.copyfile(ROOT / "data" / name, data / name)
    return {"home": home, "data": data, "studies": home / "app" / "studies"}


def _study(place, scenario="ok", *, choices=(), limits=None, delay=0.0):
    return rehearsal.run(place["studies"] / "s1", FakeAgent(scenario, delay=delay), question=QUESTION,
                         data_file=place["data"] / "cohort.csv", home=place["home"], say=lambda _line: None,
                         choices=choices, limits=limits)


def _prompt(study: Path, n: int) -> str:
    record = flow.call_record(study, n)
    assert record is not None, n
    return record["prompt"]


def _task(study: Path, n: int) -> str:
    """The n-th call's task: what follows the stage's instructions."""
    return _prompt(study, n).split("\n\n---\n\n", 1)[1]


def test_a_study_walks_the_four_stages_and_records_each(place):
    outcome = _study(place)
    state = json.loads((outcome.study / flow.STATE_FILE).read_text(encoding="utf-8"))
    assert state["status"] == "done" and state["stopped"] == ""
    assert [state["stages"][s]["state"] for s in flow.STAGES] == ["done"] * 4
    assert [state["stages"][s]["calls"] for s in flow.STAGES] == [[1], [2], [3], [4]]
    assert all(state["stages"][s]["seconds"] >= 0 for s in flow.STAGES)
    assert state["stages"]["code"]["seconds"] > 0, "the code stage ran a real script"
    run = state["stages"]["code"]["runs"][-1]
    assert run["outcome"] == "ok" and run["figures"] == ["roc_curve.png"]
    names = {m["name"]: m for m in run["metrics"]}
    assert names["auroc_clinical"]["label"] == "AUROC, clinical model, 30% test split"
    assert state["stages"]["design"]["reply"]["comparison"]
    assert state["stages"]["summary"]["missing_numbers"] == []
    assert state["rounds"][0]["choice"] == "write_up"
    # Each stage was told its own instructions, word for word.
    for n, stage in enumerate(flow.STAGES, start=1):
        assert _prompt(outcome.study, n).startswith(prompts.instructions(stage).strip())


def test_changing_the_method_goes_back_to_the_design_with_the_review_in_its_prompt(place):
    outcome = _study(place, "revise", choices=("revise",))
    state = outcome.state
    assert state["status"] == "done" and state["round"] == 2
    assert [r["choice"] for r in state["rounds"]] == ["revise", "write_up"]
    asked = [s["stage"] for s in outcome.stages]
    assert asked == ["design", "code", "review", "design", "code", "review", "summary"]
    first, second = _task(outcome.study, 1), _task(outcome.study, 4)
    review = state["rounds"][0]["review"]
    assert prompts.PREVIOUS_HEADING not in first
    assert prompts.PREVIOUS_HEADING in second
    assert review["revise_note"] and review["revise_note"] in second
    problem = next(c for c in review["checks"] if c["status"] == "problem")
    assert f"- {problem['item']} (problem): {problem['note']}" in second
    assert json.dumps(state["rounds"][0]["design"]["outcome"]) in second, "the previous design goes too"
    # The second round's stages start again; the first round's are kept.
    assert state["stages"]["design"]["calls"] == [4]
    assert state["rounds"][0]["runs"][0]["outcome"] == "ok"


def test_three_failed_runs_stop_the_study_and_say_so(place):
    outcome = _study(place, "code_broken")
    state = outcome.state
    assert state["status"] == "stopped" and state["limit"] == "fixes"
    assert state["stopped"] == flow.limit_text("fixes", flow.Limits())
    assert "3번 실패" in state["stopped"]
    runs = state["stages"]["code"]["runs"]
    assert [r["outcome"] for r in runs] == ["failed"] * 3
    assert runs[-1]["error"][-1] == "KeyError: 'cvd_date'"
    assert state["stages"]["code"]["state"] == "stopped"
    assert state["stages"]["review"]["state"] == "waiting"


def test_the_ai_call_limit_stops_the_study_and_says_which(place):
    limits = flow.Limits(calls=3)
    outcome = _study(place, "code_broken", limits=limits)
    # The third call is the write-up's, so the code stage stops after its second.
    assert outcome.state["limit"] == "calls_reserve"
    assert outcome.stopped == "AI 호출 상한(3회) 가운데 정리 글 몫 1회만 남아 멈췄습니다. 새 연구로 시작해 주십시오."
    assert outcome.state["stages"]["code"]["calls"] == [2]


def test_a_script_over_its_time_is_stopped_and_counted(place):
    """One script's limit, made small: every run is stopped and the study ends on the fixes limit."""
    outcome = _study(place, "ok", limits=flow.Limits(script_s=0.3))
    runs = outcome.state["stages"]["code"]["runs"]
    assert [r["outcome"] for r in runs] == ["timed_out"] * 3
    assert runs[0]["message"] == "스크립트가 0.3초 안에 끝나지 않아 멈췄습니다."
    assert outcome.state["limit"] == "fixes"


def test_the_study_time_limit_stops_before_the_next_step(place):
    outcome = _study(place, "ok", limits=flow.Limits(study_s=0.25), delay=0.2)
    state = outcome.state
    assert state["limit"] == "study_time"
    assert "시간" in state["stopped"] and "다 써서 멈췄습니다" in state["stopped"]
    assert state["worked_s"] >= 0.25


def test_the_gate_waits_with_no_thread_and_a_desk_carries_on(place):
    desk = flow.Desk(place["studies"], lambda tool: FakeAgent("revise"), data_file=place["data"] / "cohort.csv",
                     home=place["home"])
    study = desk.start(QUESTION, "fake")
    _wait(lambda: desk.view(study.folder.name)["status"] == "gate")
    # The thread writes the gate down and then returns: a moment, not a wait.
    deadline = time.monotonic() + 5
    while desk.running() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not desk.running(), "a study at its gate holds no thread"
    # Another desk -- the app started again -- finds the same gate on disk.
    again = flow.Desk(place["studies"], lambda tool: FakeAgent("revise"), data_file=place["data"] / "cohort.csv",
                      home=place["home"])
    assert again.view()["status"] == "gate"
    again.decide(study.folder.name, "revise")
    _wait(lambda: again.view(study.folder.name)["status"] == "gate")
    assert again.view(study.folder.name)["round"] == 2
    again.decide(study.folder.name, "write_up")
    _wait(lambda: again.view(study.folder.name)["status"] == "done")
    view = again.view()
    assert view["calls_used"] == 7 and view["failures"] == 0
    with pytest.raises(ValueError, match="선택을 기다리고"):
        again.decide(study.folder.name, "write_up")


def test_one_study_runs_at_a_time(place):
    desk = flow.Desk(place["studies"], lambda tool: FakeAgent(delay=0.5), data_file=place["data"] / "cohort.csv",
                     home=place["home"])
    first = desk.start(QUESTION, "fake")
    assert desk.running()
    with pytest.raises(ValueError, match="진행 중인 연구"):
        desk.start("두 번째 질문", "fake")
    with pytest.raises(ValueError, match="질문을 적어"):
        flow.Desk(place["studies"], lambda tool: FakeAgent()).start("   ", "fake")
    desk.stop_all(wait=30)
    assert desk.view(first.folder.name)["status"] in ("stopped", "gate")


def test_a_study_left_running_by_an_app_that_went_away_reads_as_stopped(place):
    desk = flow.Desk(place["studies"], lambda tool: FakeAgent(), data_file=place["data"] / "cohort.csv",
                     home=place["home"])
    folder = flow.new_folder(place["studies"], "study-old")
    study = flow.Study.create(folder, FakeAgent(), question=QUESTION, data_file=place["data"] / "cohort.csv")
    study.state["stages"]["design"]["state"] = "running"
    study.save()
    view = desk.view("study-old")
    assert view["status"] == "stopped" and view["stopped"] == flow.INTERRUPTED
    assert view["stages"]["design"]["state"] == "stopped"


@pytest.mark.parametrize("name", ["", "..", "../x", "a/b", ".hidden", "x" * 81, "없는-연구"])
def test_a_study_id_names_a_study_folder_and_nothing_else(place, name):
    desk = flow.Desk(place["studies"], lambda tool: FakeAgent())
    assert desk.folder(name) is None


def _wait(check, timeout=90.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_turning_the_app_off_ends_a_script_that_is_still_running(tmp_path):
    """A script's clock is the thread waiting on it; when the app goes, `end_children` ends the script."""
    import os
    import sys
    import threading

    from workshop import procs

    done = {}
    waiter = threading.Thread(target=lambda: done.update(r=procs.run_tree(
        [sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path, env=dict(os.environ), timeout=120)))
    started = time.monotonic()
    waiter.start()
    _wait(lambda: procs._LIVE)
    assert procs.end_children() == 1
    waiter.join(30)
    assert not waiter.is_alive() and time.monotonic() - started < 30
    assert done["r"].exit_code != 0 and not procs._LIVE


# --- the gate offers only a way that ends in a write-up ------------------------------


def test_after_two_rounds_the_gate_no_longer_offers_a_third_and_the_study_is_written_up(place):
    """What a student did: 「방법을 바꿔 다시」 twice. A round is three calls, so the
    third round stopped at the cap of eight with no write-up at all."""
    outcome = _study(place, "revise", choices=("revise", "revise"))
    state = outcome.state
    assert state["status"] == "done", state["stopped"]
    assert [r["choice"] for r in state["rounds"]] == ["revise", "write_up"]
    assert state["stages"]["summary"]["state"] == "done"
    assert flow.revise_problem(6, 8).startswith("남은 AI 호출 2회로는 방법을 바꿔 다시 돌 수 없습니다")
    assert "「그대로 정리」로 지금 결과를 정리할 수 있습니다" in flow.revise_problem(6, 8)
    assert flow.revise_problem(4, 8) == ""


def test_the_gate_says_whether_it_can_offer_a_new_round_and_refuses_one_it_cannot(place):
    desk = flow.Desk(place["studies"], lambda tool: FakeAgent("revise"), data_file=place["data"] / "cohort.csv",
                     home=place["home"])
    study = desk.start(QUESTION, "fake")
    _wait(lambda: desk.view(study.folder.name)["status"] == "gate")
    first = desk.view(study.folder.name)
    assert first["revise"] == {"allowed": True, "why": ""}
    desk.decide(study.folder.name, "revise")
    _wait(lambda: desk.view(study.folder.name)["status"] == "gate")
    second = desk.view(study.folder.name)
    assert second["calls_used"] == 6 and second["revise"]["allowed"] is False
    assert "남은 AI 호출 2회로는" in second["revise"]["why"]
    with pytest.raises(ValueError, match="방법을 바꿔 다시 돌 수 없습니다"):
        desk.decide(study.folder.name, "revise")
    desk.decide(study.folder.name, "write_up")
    _wait(lambda: desk.view(study.folder.name)["status"] == "done")


def test_a_new_round_that_runs_out_of_calls_is_written_up_from_the_round_before(place):
    """Round one: design, code that fails, its fix, review -- four calls, so a new
    round is offered. Round two fails its first script too, and the fix leaves no
    call for the review: the study goes back to round one and writes that up,
    rather than reaching a gate with nothing left or stopping with no write-up."""
    outcome = _study(place, "code_error", choices=("revise",))
    state = outcome.state
    assert state["status"] == "done", state["stopped"]
    assert [r["choice"] for r in state["rounds"]] == ["revise", "out_of_calls"]
    assert state["round"] == 1
    assert state["stages"]["summary"]["notice"] == flow.FALL_BACK
    assert [s["stage"] for s in outcome.stages][-1] == "summary"
    # The write-up is round one's: its review, its runs, and its result files back on disk.
    assert state["stages"]["review"]["calls"] == [4]
    assert [r["outcome"] for r in state["stages"]["code"]["runs"]] == ["failed", "ok"]
    assert (outcome.study / "results" / "metrics.json").is_file()
    assert state["stages"]["summary"]["missing_numbers"] == []
    ledger = (outcome.study / "logs" / "ai_calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(ledger) == 8 and json.loads(ledger[-1])["stage"] == "summary"


def test_no_stage_but_the_write_up_spends_the_last_call(place):
    outcome = _study(place, "code_broken", limits=flow.Limits(calls=4))
    # design 1, code 2, fix 3 -- the fourth is the write-up's, so the second fix is not asked.
    assert outcome.state["limit"] == "calls_reserve"
    assert outcome.state["stages"]["code"]["calls"] == [2, 3]
