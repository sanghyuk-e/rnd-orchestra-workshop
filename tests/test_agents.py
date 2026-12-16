"""Asking an AI, with no AI: the schemas' shapes, the one path, and each backend's command.

Codex and Claude Code are `tests/fake_cli.py` behind a wrapper in a pretend
home; the fake agent stands in for both where the program itself is not the
point. Nothing here reaches a model, a network or a login.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import BaseModel

from workshop import agents
from workshop import study_api
from workshop.agents import base, claude, codex, fake, leak, schemas

ROOT = Path(__file__).resolve().parents[1]

SECRETS = {
    "OPENAI_API_KEY": "sk-openai",
    "CODEX_API_KEY": "sk-codex",
    "ANTHROPIC_API_KEY": "sk-ant",
    "ANTHROPIC_AUTH_TOKEN": "tok",
    "CLAUDE_CODE_OAUTH_TOKEN": "oauth",
}

DESIGN = dict(fake.DESIGN)


@pytest.fixture
def study(tmp_path) -> Path:
    return tmp_path / "study"


def ledger(study: Path) -> list[dict]:
    path = study / "logs" / base.LEDGER
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- the schemas -----------------------------------------------------------------------


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _objects(value)


def _keys(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            if key != "properties":
                yield from _keys(value)
            else:
                for prop in value.values():
                    yield from _keys(prop)
    elif isinstance(node, list):
        for value in node:
            yield from _keys(value)


@pytest.mark.parametrize("stage", list(schemas.STAGES))
def test_the_codex_schema_is_strict(stage):
    strict = schemas.codex_schema(schemas.STAGES[stage])
    assert list(strict["properties"]) == list(schemas.STAGES[stage].model_fields)
    objects = list(_objects(strict))
    assert objects
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])
    assert set(_keys(strict)) <= schemas._STRICT_KEYS
    assert not {"$ref", "$defs", "default", "minLength"} & set(_keys(strict))


@pytest.mark.parametrize("stage", list(schemas.STAGES))
def test_the_claude_schema_is_the_same_model_inlined(stage):
    model = schemas.STAGES[stage]
    shape = schemas.claude_schema(model)
    assert "$ref" not in json.dumps(shape) and "$defs" not in shape and "title" not in shape
    assert set(shape["properties"]) == set(model.model_fields)
    assert set(shape.get("required", [])) == {n for n, f in model.model_fields.items() if f.is_required()}


def test_a_dict_field_has_no_strict_form():
    class Open(BaseModel):
        counts: dict[str, int]

    with pytest.raises(schemas.NotStrict):
        schemas.codex_schema(Open)
    for model in schemas.STAGES.values():
        assert "additionalProperties\": {" not in json.dumps(model.model_json_schema())


def _descriptions(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                yield value
            else:
                yield from _descriptions(value)
    elif isinstance(node, list):
        for value in node:
            yield from _descriptions(value)


def test_nothing_on_a_command_line_has_a_tag_or_a_shell_character():
    """A placeholder like a path in angle brackets is what made the research
    edition's tail leak; and cmd.exe re-reads a .cmd shim's arguments."""
    texts = [claude.SYSTEM_PROMPT]
    for model in schemas.STAGES.values():
        texts += list(_descriptions(schemas.claude_schema(model)))
        texts += list(_descriptions(schemas.codex_schema(model)))
    for text in texts:
        assert not set(text) & schemas.FORBIDDEN_CHARS, text


def test_every_stage_has_a_fake_reply_that_validates():
    replies = {"design": fake.DESIGN, "code": fake.code_reply(fake.GOOD_SCRIPT),
               "review": fake.review_reply(False), "summary": fake.summary_reply("")}
    for stage, reply in replies.items():
        schemas.STAGES[stage].model_validate(reply)


# --- the tail -------------------------------------------------------------------------


def test_a_leaked_tail_is_read_back_without_a_retry(study):
    reply = agents.call(fake.FakeAgent("leak"), stage="design", instructions="x", prompt="q", study_dir=study)
    assert reply.attempts == 1 and reply.notice == ""
    assert reply.value.population == DESIGN["population"] and reply.value.method == DESIGN["method"]
    assert "<" not in reply.value.question
    [entry] = ledger(study)
    assert entry["outcome"] == "ok" and set(entry["tail_repaired"]["recovered"]) == {"population", "method"}


def test_a_tail_that_cannot_be_read_is_asked_again_then_cut_off(study):
    reply = agents.call(fake.FakeAgent("leak_broken"), stage="design", instructions="x", prompt="q", study_dir=study)
    assert reply.attempts == 2 and reply.notice == base.TAIL_CUT_NOTICE
    assert reply.value.question == DESIGN["question"]
    assert all("<" not in str(v) for v in reply.value.model_dump().values())
    entries = ledger(study)
    assert [e["outcome"] for e in entries] == ["unreadable", "unreadable"]
    second = json.loads((study / entries[1]["log"]).read_text(encoding="utf-8"))
    assert base.REPAIR_HEADING in second["prompt"]


def test_a_script_with_angle_brackets_is_not_a_tail():
    code = schemas.AnalysisCode(script="if a < 3 and b > 2:\n    print('<b>x</b>')", explanation="e",
                                metrics=[], figures=[])
    assert leak.repair(code, schemas.AnalysisCode) is None


def test_a_field_left_empty_by_the_leak_still_comes_back():
    """population is required (min_length 1): the reply only validates once the tail is read."""
    data = dict(DESIGN, population="", question=DESIGN["question"] + "</question> <population>P</population>")
    value, found = base.parse_reply(base.RawReply(text=json.dumps(data)), schemas.Design)
    assert value.population == "P" and found["recovered"] == ["population"]


# --- the one retry ---------------------------------------------------------------------


def test_a_reply_in_the_wrong_shape_is_asked_once_more(study):
    reply = agents.call(fake.FakeAgent("bad_json"), stage="review", instructions="x", prompt="q", study_dir=study)
    assert reply.attempts == 2
    assert [e["outcome"] for e in ledger(study)] == ["unreadable", "ok"]


def test_two_wrong_replies_stop_after_the_second(study):
    class AlwaysBroken(base.Agent):
        name = "broken"

        def ask(self, **_):
            return base.RawReply(text='{"summary": ')

    with pytest.raises(base.ReplyUnreadable):
        agents.call(AlwaysBroken(), stage="review", instructions="x", prompt="q", study_dir=study)
    assert len(ledger(study)) == 2


@pytest.mark.parametrize("error", [base.LimitError, base.LoginError, base.CallTimeout, base.StartError,
                                   base.ForbiddenAction, base.AgentError])
def test_nothing_but_a_wrong_shape_is_retried(study, error):
    class Failing(base.Agent):
        name = "failing"
        asked = 0

        def ask(self, **_):
            self.asked += 1
            raise error("detail")

    agent = Failing()
    with pytest.raises(error):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert agent.asked == 1
    assert len(ledger(study)) == 1


# --- the record and the cap --------------------------------------------------------------


def test_every_call_leaves_seconds_tokens_and_an_exit_code(study):
    agents.call(fake.FakeAgent(), stage="design", instructions="INSTR", prompt="QUESTION", study_dir=study)
    [entry] = ledger(study)
    assert {"seconds", "tokens", "exit_code", "outcome", "stage", "attempt", "at", "tool"} <= set(entry)
    assert entry["tokens"] == fake.FAKE_TOKENS["design"] and entry["exit_code"] == 0
    detail = json.loads((study / entry["log"]).read_text(encoding="utf-8"))
    assert "INSTR" in detail["prompt"] and "QUESTION" in detail["prompt"]


def test_a_study_may_start_the_ai_eight_times_and_no_more(study):
    agent = fake.FakeAgent()
    for _ in range(base.MAX_CALLS):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    with pytest.raises(base.BudgetExceeded) as caught:
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert "8" in caught.value.text
    assert len(ledger(study)) == base.MAX_CALLS


def test_a_retry_counts_against_the_cap(study):
    agent = fake.FakeAgent("bad_json")
    for _ in range(base.MAX_CALLS // 2):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    with pytest.raises(base.BudgetExceeded):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)


# --- limits -------------------------------------------------------------------------------


@pytest.mark.parametrize("text, resets", [
    ("You've hit your usage limit. Upgrade to Plus ... or try again at Jan 1st, 2027 9:00 AM.", "try again at Jan 1st"),
    ("You've hit your session limit · resets 5:20pm (Asia/Seoul)", "resets 5:20pm (Asia/Seoul)"),
    ("You've hit your weekly limit · resets Dec 22, 9am", "resets Dec 22"),
    ("stream error: usage_limit_reached", ""),
])
def test_both_programs_limit_sentences_are_read(text, resets):
    hit = base.limit_in(text)
    assert hit is not None and hit.resets.startswith(resets)
    assert "한도" in hit.text


@pytest.mark.parametrize("text", ["Error: 500 Internal Server Error", "rate of events per year",
                                  "The limits of this analysis", "429 Too Many Requests", ""])
def test_other_failures_are_not_a_limit(text):
    assert base.limit_in(text) is None


def test_a_limit_is_reported_at_once_and_never_waited_out(study):
    started = time.monotonic()
    with pytest.raises(base.LimitError) as caught:
        agents.call(fake.FakeAgent("limit"), stage="design", instructions="x", prompt="q", study_dir=study)
    assert time.monotonic() - started < 2
    assert "try again at" in caught.value.text
    [entry] = ledger(study)
    assert entry["outcome"] == "LimitError" and entry["exit_code"] == 1


# --- the fake's six ways ----------------------------------------------------------------


def test_the_fake_walks_the_four_stages(study):
    agent = fake.FakeAgent()
    for stage in schemas.STAGES:
        reply = agents.call(agent, stage=stage, instructions="x", prompt="q", study_dir=study)
        assert isinstance(reply.value, schemas.STAGES[stage])
    assert [e["stage"] for e in ledger(study)] == list(schemas.STAGES)


def test_a_scenario_tag_in_the_question_picks_the_scenario(study):
    with pytest.raises(base.LimitError):
        agents.call(fake.FakeAgent(), stage="design", instructions="x", prompt="질문 [LIMIT]", study_dir=study)


def _run_script(script: str, tmp_path: Path) -> subprocess.CompletedProcess:
    path = tmp_path / "analysis.py"
    path.write_text(script, encoding="utf-8")
    env = {**os.environ, "WORKSHOP_DATA": str(ROOT / "data" / "cohort.csv"),
           "WORKSHOP_RESULTS": str(tmp_path / "results")}
    return subprocess.run([sys.executable, "-I", str(path)], capture_output=True, text=True, env=env,
                          encoding="utf-8", errors="replace", timeout=120)


def test_code_error_fails_when_run_and_the_fix_works(study, tmp_path):
    agent = fake.FakeAgent("code_error")
    first = agents.call(agent, stage="code", instructions="x", prompt="q", study_dir=study).value
    failed = _run_script(first.script, tmp_path)
    assert failed.returncode != 0 and "KeyError" in failed.stderr
    fixed = agents.call(agent, stage="code", instructions="x",
                        prompt=f"q\n{base.CODE_FIX_HEADING}\n{failed.stderr[-300:]}", study_dir=study).value
    done = _run_script(fixed.script, tmp_path)
    assert done.returncode == 0, done.stderr
    metrics = {k: v["value"] for k, v in study_api.read_metrics(tmp_path / "results").items()}
    assert metrics["n"] == 5000 and metrics["auroc_with_proteins"] > metrics["auroc_clinical"]


def test_cap_fixing_a_script_that_never_works_reaches_the_cap(study):
    agent = fake.FakeAgent("cap")
    with pytest.raises(base.BudgetExceeded):
        prompt = "q"
        for _ in range(20):
            reply = agents.call(agent, stage="code", instructions="x", prompt=prompt, study_dir=study)
            assert reply.value.script == fake.BAD_SCRIPT
            prompt = f"q\n{base.CODE_FIX_HEADING}\nKeyError: 'cvd_date'"
    assert len(ledger(study)) == base.MAX_CALLS


def test_revise_recommends_changing_the_method(study):
    reply = agents.call(fake.FakeAgent("revise"), stage="review", instructions="x", prompt="q", study_dir=study)
    assert reply.value.recommendation == "revise" and reply.value.revise_note


def test_the_summary_quotes_the_numbers_it_was_given(study):
    prompt = 'saved results: {"auroc_clinical": 0.699, "auroc_with_proteins": 0.746}'
    reply = agents.call(fake.FakeAgent(), stage="summary", instructions="x", prompt=prompt, study_dir=study)
    assert "0.699" in reply.value.results and "0.746" in reply.value.results


def test_the_demo_runs_the_four_stages(tmp_path):
    from workshop.agents.__main__ import main

    assert main(["--study", str(tmp_path / "demo")]) == 0
    assert [e["outcome"] for e in ledger(tmp_path / "demo")] == ["ok"] * 4


# --- Codex, through a fake program ----------------------------------------------------


def _codex(fake_tools, monkeypatch, **state):
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CLAUDE_CODE_SIMPLE", "1")
    fake_tools.set(codex="ok", claude="ok", reply=state.pop("reply", DESIGN), **state)
    return agents.make("codex", home=fake_tools.user_home)


def test_codex_command_is_the_measured_one_and_names_no_model(fake_tools, monkeypatch, study):
    agent = _codex(fake_tools, monkeypatch)
    reply = agents.call(agent, stage="design", instructions="INSTR", prompt="QUESTION", study_dir=study)
    assert reply.value.question == DESIGN["question"]
    [run] = [c for c in fake_tools.calls() if c["args"][:1] == ["exec"]]
    args = run["args"]
    for flag in ("--json", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--output-schema", "-o"):
        assert flag in args
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert "--model" not in args and "-m" not in args
    assert args[-1] == "-"
    assert "QUESTION" not in " ".join(args)
    stdin = (fake_tools.bin / "codex_stdin.txt").read_text(encoding="utf-8")
    assert "INSTR" in stdin and "QUESTION" in stdin
    sent = json.loads((fake_tools.bin / "codex_schema.json").read_text(encoding="utf-8"))
    assert sent == schemas.codex_schema(schemas.Design)
    [entry] = ledger(study)
    assert entry["tokens"] == {"input": 10453, "cached": 9088, "output": 5, "reasoning": 0}


def test_codex_model_comes_from_the_settings(fake_tools, monkeypatch, study, app_home):
    (app_home / "state").mkdir(exist_ok=True)
    (app_home / "state" / base.SETTINGS_FILE).write_text(json.dumps({"codex": {"model": "gpt-6-luna"}}),
                                                         encoding="utf-8")
    fake_tools.set(codex="ok", reply=DESIGN)
    agent = agents.make("codex", home=fake_tools.user_home, app_home=app_home)
    agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    [run] = [c for c in fake_tools.calls() if c["args"][:1] == ["exec"]]
    assert run["args"][run["args"].index("--model") + 1] == "gpt-6-luna"


def test_a_setting_that_is_not_a_model_name_is_ignored(app_home):
    (app_home / "state").mkdir(exist_ok=True)
    (app_home / "state" / base.SETTINGS_FILE).write_text(
        json.dumps({"codex": {"model": "x; rm -rf /"}, "claude": {"model": "sonnet", "effort": "low"}}),
        encoding="utf-8")
    chosen = base.load_settings(app_home)
    assert chosen["codex"]["model"] == "" and chosen["claude"] == {"model": "sonnet", "effort": "low"}


@pytest.mark.parametrize("tool", ["codex", "claude"])
def test_no_api_key_reaches_either_program(fake_tools, monkeypatch, study, tool):
    _codex(fake_tools, monkeypatch)
    agent = agents.make(tool, home=fake_tools.user_home)
    agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    runs = [c for c in fake_tools.calls() if c["tool"] == tool]
    assert runs
    for run in runs:
        assert not set(SECRETS) & set(run["env"]), run["env"]
        assert "CLAUDE_CODE_SIMPLE" not in run["env"]
    assert set(codex.BILLING_ENV_KEYS) | set(claude.BILLING_ENV_KEYS) <= set(SECRETS)


def test_codex_limit_and_login_and_an_action(fake_tools, monkeypatch, study):
    agent = _codex(fake_tools, monkeypatch, codex_exec="limit")
    with pytest.raises(base.LimitError):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    fake_tools.set(codex_exec="login")
    with pytest.raises(base.LoginError):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    fake_tools.set(codex_exec="action")
    with pytest.raises(base.ForbiddenAction):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)


def test_a_program_that_does_not_answer_is_stopped_whole(fake_tools, monkeypatch, study):
    agent = _codex(fake_tools, monkeypatch, codex_exec="sleep")
    started = time.monotonic()
    with pytest.raises(base.CallTimeout):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study, timeout=2)
    assert time.monotonic() - started < 20
    [entry] = ledger(study)
    assert entry["outcome"] == "CallTimeout"


def test_the_call_timeout_is_five_minutes_and_the_cap_eight():
    assert base.CALL_TIMEOUT_S == 300 and base.MAX_CALLS == 8


# --- Claude Code, through a fake program -----------------------------------------------


def test_claude_command_takes_no_tools_no_connectors_and_never_bare(fake_tools, monkeypatch, study):
    fake_tools.set(claude="ok", reply=DESIGN)
    agent = agents.make("claude", home=fake_tools.user_home)
    reply = agents.call(agent, stage="design", instructions="INSTR", prompt="QUESTION", study_dir=study)
    assert reply.value.outcome == "date_cvd"
    [run] = [c for c in fake_tools.calls() if c["args"][:1] == ["-p"]]
    args = run["args"]
    assert args[args.index("--output-format") + 1] == "json"
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args
    assert args[args.index("--disallowedTools") + 1] == "mcp__*"
    assert "--setting-sources=" in args
    assert "--bare" not in args and "--no-bare" not in args
    assert json.loads(args[args.index("--json-schema") + 1]) == schemas.claude_schema(schemas.Design)
    assert "QUESTION" not in " ".join(args)
    stdin = (fake_tools.bin / "claude_stdin.txt").read_text(encoding="utf-8")
    assert "INSTR" in stdin and "QUESTION" in stdin
    assert "ENABLE_CLAUDEAI_MCP_SERVERS" in run["env"]
    [entry] = ledger(study)
    assert entry["tokens"] == {"input": 3012, "cached": 9000, "output": 400, "reasoning": 0}


def test_claude_passes_no_bare_when_its_own_help_offers_it(fake_tools, study):
    fake_tools.set(claude="ok", reply=DESIGN, claude_help_no_bare=True)
    claude._HELP_CACHE.clear()
    agent = agents.make("claude", home=fake_tools.user_home)
    agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    [run] = [c for c in fake_tools.calls() if c["args"][:1] == ["-p"]]
    assert "--no-bare" in run["args"]
    claude._HELP_CACHE.clear()


def test_claude_without_structured_output_is_read_from_its_text(fake_tools, study):
    fake_tools.set(claude="ok", reply=DESIGN, claude_p="no_structured")
    agent = agents.make("claude", home=fake_tools.user_home)
    reply = agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert reply.value.question == DESIGN["question"]


@pytest.mark.parametrize("mode, error", [("limit", base.LimitError), ("bare_login", base.LoginError)])
def test_claude_failures_are_named(fake_tools, study, mode, error):
    """bare_login is what a -p run says when it reads only an API key -- what
    --bare does, should it become -p's default."""
    fake_tools.set(claude="ok", reply=DESIGN, claude_p=mode)
    agent = agents.make("claude", home=fake_tools.user_home)
    with pytest.raises(error):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert len(ledger(study)) == 1


def test_claude_giving_up_on_the_shape_is_asked_once_more(fake_tools, study):
    fake_tools.set(claude="ok", reply=DESIGN, claude_p="max_structured")
    agent = agents.make("claude", home=fake_tools.user_home)
    with pytest.raises(base.ReplyUnreadable):
        agents.call(agent, stage="design", instructions="x", prompt="q", study_dir=study)
    assert len(ledger(study)) == 2


def test_a_missing_program_is_a_start_error(tmp_path):
    with pytest.raises(base.StartError):
        agents.make("codex", home=tmp_path / "nobody")
    assert isinstance(agents.make("fake"), fake.FakeAgent)
