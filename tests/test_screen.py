"""The page in a real browser: the 준비 card, the login round trip, 끄기.

Playwright is a development dependency only. Without a browser installed
(`uv run playwright install chromium`) these are skipped -- except when
``WORKSHOP_REQUIRE_SCREEN`` is set, as CI does, where a skip would be a check
that silently did not run.
"""

from __future__ import annotations

import os

import pytest

from workshop import procs

from conftest import wait_until

pytestmark = pytest.mark.screen


@pytest.fixture(scope="module")
def browser():
    required = bool(os.environ.get("WORKSHOP_REQUIRE_SCREEN"))
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        if required:
            raise
        pytest.skip("playwright is not installed")
    with sync_playwright() as play:
        try:
            chromium = play.chromium.launch()
        except Exception as exc:
            if required:
                raise
            pytest.skip(f"no browser for playwright: {str(exc).splitlines()[0]}")
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser, running):
    context = browser.new_context(locale="ko-KR")
    tab = context.new_page()
    errors: list[str] = []
    tab.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    tab.on("pageerror", lambda exc: errors.append(str(exc)))
    tab.goto(running.url)
    yield tab
    context.close()
    # A blocked inline script or a typo shows up here and nowhere else.
    real = [text for text in errors if "Failed to fetch" not in text and "ERR_CONNECTION_REFUSED" not in text
            and "Failed to load resource" not in text]
    assert real == [], real


def test_the_ready_card_shows_both_programs_found_and_logged_out(page, fake_tools):
    card = page.get_by_test_id("ready-card")
    card.get_by_role("heading", name="준비").wait_for()
    page.get_by_test_id("badge-codex").get_by_text("로그인이 필요합니다").wait_for()
    page.get_by_test_id("badge-claude").get_by_text("로그인이 필요합니다").wait_for()
    assert page.get_by_test_id("ready-badge").inner_text() == "준비가 필요합니다"
    assert page.get_by_test_id("login-codex").is_visible()
    assert page.get_by_test_id("login-claude").is_visible()
    assert page.locator("#version-line").inner_text().startswith("버전 ")
    # The path and the version are detail: not visible until 자세히 is opened.
    assert not page.get_by_test_id("path-codex").is_visible()
    page.get_by_test_id("details-codex").locator("summary").click()
    assert page.get_by_test_id("path-codex").inner_text() == str(fake_tools.paths["codex"])
    assert page.get_by_test_id("version-codex").inner_text() == "0.154.0"


def test_a_logged_in_program_reads_ready_with_its_plan_and_no_address(page, fake_tools, running):
    fake_tools.set(claude="ok")
    page.get_by_test_id("recheck-claude").click()
    page.get_by_test_id("badge-claude").get_by_text("준비되었습니다").wait_for()
    assert "요금제: pro" in page.get_by_test_id("line-claude").inner_text()
    assert page.get_by_test_id("ready-badge").inner_text() == "준비되었습니다"
    assert not page.get_by_test_id("login-claude").is_visible()
    assert "example.com" not in page.content()


def test_claude_login_from_the_page_with_a_pasted_code(page, fake_tools):
    page.get_by_test_id("login-claude").click()
    note = page.get_by_test_id("login-note-claude")
    note.wait_for()
    link = note.get_by_role("link", name="이 주소")
    link.wait_for()
    assert link.get_attribute("href").startswith("https://claude.com/")
    assert link.get_attribute("target") == "_blank"
    page.get_by_test_id("badge-claude").get_by_text("로그인하는 중입니다").wait_for()
    page.get_by_test_id("code-claude").fill("CODE-FROM-BROWSER")
    page.get_by_test_id("code-send-claude").click()
    page.get_by_test_id("badge-claude").get_by_text("준비되었습니다").wait_for()
    assert fake_tools.code_received() == "CODE-FROM-BROWSER"
    assert not note.is_visible()


def test_codex_login_from_the_page_ends_when_the_browser_side_does(page, fake_tools):
    page.get_by_test_id("login-codex").click()
    note = page.get_by_test_id("login-note-codex")
    note.get_by_role("link", name="이 주소").wait_for()
    assert note.get_by_role("link", name="이 주소").get_attribute("href").startswith("https://auth.openai.com/")
    assert not page.get_by_test_id("code-codex").is_visible(), "codex asks for no code"
    fake_tools.finish_codex_login()
    page.get_by_test_id("badge-codex").get_by_text("준비되었습니다").wait_for()


def test_a_program_that_is_not_installed_offers_a_path_box(page, fake_tools, tmp_path):
    fake_tools.paths["codex"].unlink()
    page.get_by_test_id("recheck-codex").click()
    page.get_by_test_id("badge-codex").get_by_text("설치가 필요합니다").wait_for()
    assert not page.get_by_test_id("login-codex").is_visible()
    page.get_by_test_id("details-codex").locator("summary").click()
    page.get_by_test_id("manual-codex").fill(str(tmp_path / "no" / "such" / "place" / "codex"))
    page.get_by_test_id("manual-save-codex").click()
    page.get_by_test_id("error-codex").get_by_text("그 경로에 파일이 없습니다.").wait_for()
    from conftest import write_fake_tool

    typed = write_fake_tool(tmp_path / "typed", "codex")
    page.get_by_test_id("manual-codex").fill(str(typed))
    page.get_by_test_id("manual-save-codex").click()
    page.get_by_test_id("badge-codex").get_by_text("로그인이 필요합니다").wait_for()
    assert page.get_by_test_id("path-codex").inner_text() == str(typed)


def test_how_to_remove_the_app_is_on_the_page_behind_a_toggle(page, running):
    box = page.get_by_test_id("uninstall")
    assert not page.locator("#path-home").is_visible()
    box.locator("summary").click()
    page.locator("#path-home").get_by_text(str(running.app.home)).wait_for()
    assert "앱 폴더와 아이콘을 지우면 됩니다" in box.inner_text()


def test_the_off_button_ends_the_app_and_says_so(page, running):
    """Pressed at once, before the page has heard anything back from the server."""
    port = running.app.port
    page.get_by_test_id("shutdown").click()
    page.get_by_test_id("gone").get_by_text("앱을 껐습니다").wait_for()
    assert not page.get_by_test_id("ready-card").is_visible()
    assert wait_until(lambda: not procs.port_busy(port))
    running.thread.join(timeout=10)
    assert not running.thread.is_alive()


def test_a_page_left_open_notices_the_app_went_away_and_came_back(page, running, app_home, fake_tools):
    """Closed by the idle rule, started again from the icon: the same tab carries on."""
    from conftest import Running

    page.get_by_test_id("badge-codex").wait_for()
    port = running.app.port
    running.stop()
    page.get_by_test_id("gone").get_by_text("앱이 꺼져 있습니다").wait_for()
    again = Running(app_home, fake_tools, start=port)
    try:
        assert again.app.port == port
        page.get_by_test_id("ready-card").wait_for()
        # ...and its buttons work, though the new server has a new token.
        page.get_by_test_id("recheck-codex").click()
        page.get_by_test_id("badge-codex").get_by_text("로그인이 필요합니다").wait_for()
        assert not page.get_by_test_id("error-codex").is_visible()
    finally:
        again.stop()


def test_a_button_pressed_with_an_old_token_fetches_the_new_one(page, running):
    """The app was restarted under an open page, and a button is pressed before the next poll."""
    page.get_by_test_id("badge-codex").wait_for()
    with page.expect_response("**/api/status") as seen:
        pass
    stale = seen.value.json()
    # From here on the page's polls keep answering with the old token...
    page.route("**/api/status", lambda route: route.fulfill(json=stale))
    running.app.token = "a-new-token-after-a-restart"
    # ...so this press is refused once, and has to recover by itself.
    with page.expect_response(lambda r: r.url.endswith("/api/recheck") and r.status == 200):
        page.get_by_test_id("recheck-codex").click()
    assert not page.get_by_test_id("error-codex").is_visible()


# --- a study, on the page, with the fake AI -------------------------------------------
#
# The fake answers each stage with a fixed reply; its script really runs on the
# synthetic cohort under the guard. Nothing calls an AI and nobody logs in.


def _study_page(browser, app_home, fake_tools, scenario, **app_kwargs):
    from conftest import Running

    server = Running(app_home, fake_tools, fake=scenario, **app_kwargs)
    context = browser.new_context(locale="ko-KR", viewport={"width": 1100, "height": 900})
    tab = context.new_page()
    errors: list[str] = []
    tab.on("pageerror", lambda exc: errors.append(str(exc)))
    tab.goto(server.url)
    return server, context, tab, errors


@pytest.fixture
def study(browser, app_home, fake_tools, request):
    scenario = getattr(request, "param", "ok")
    # A platform named, not this machine's: the Windows line is its own test.
    server, context, tab, errors = _study_page(browser, app_home, fake_tools, scenario, platform="darwin")
    yield server, tab
    context.close()
    server.stop()
    assert errors == [], errors


STUDY_WAIT = 90_000


def _start(tab, example: int = 1) -> str:
    from workshop import web

    tab.get_by_test_id(f"example-{example}").wait_for()
    tab.get_by_test_id(f"example-{example}").click()
    question = web.example_topics()[example - 1]["question"]
    assert tab.get_by_test_id("question").input_value() == question
    tab.get_by_test_id("start").click()
    tab.get_by_test_id("study-question").get_by_text(question).wait_for()
    return question


@pytest.mark.parametrize("study", ["ok"], indirect=True)
def test_a_study_runs_from_an_example_to_its_summary(study):
    server, tab = study
    tab.get_by_test_id("fake-banner").wait_for()
    tab.get_by_test_id("example-5").wait_for()
    assert tab.get_by_test_id("examples").locator("button").count() == 5
    assert not tab.get_by_test_id("windows-note").is_visible()
    question = _start(tab)
    tab.get_by_test_id("gate-card").wait_for(timeout=STUDY_WAIT)
    for key in ("design", "code", "review"):
        assert tab.get_by_test_id(f"stage-badge-{key}").inner_text() == "끝났습니다", key
    assert tab.get_by_test_id("stage-badge-summary").inner_text() == "기다립니다"
    assert "AI 호출 1번째" in tab.get_by_test_id("stage-meta-design").inner_text()
    assert "걸린 시간" in tab.get_by_test_id("stage-meta-code").inner_text()
    assert "study_api" in tab.get_by_test_id("script").inner_text()
    assert "auroc_clinical" in tab.get_by_test_id("metrics-1").inner_text()
    assert "AUROC, clinical model" in tab.get_by_test_id("metrics-1").inner_text()
    figure = tab.get_by_test_id("figure-roc_curve.png")
    figure.wait_for()
    assert tab.wait_for_function("el => el.complete && el.naturalWidth > 0", arg=figure.element_handle())
    # What was sent: folded until opened, then the whole prompt.
    assert not tab.get_by_test_id("prompt-design-1").is_visible()
    tab.get_by_test_id("sent-design").locator("summary").click()
    sent = tab.get_by_test_id("prompt-design-1")
    sent.wait_for()
    assert sent.inner_text().startswith("You are designing one study") and question in sent.inner_text()
    # The gate: the review and the two choices.
    gate = tab.get_by_test_id("gate-card")
    assert "누출" in gate.inner_text() and gate.get_by_test_id("gate-revise").is_visible()
    gate.get_by_test_id("gate-write-up").click()
    tab.get_by_test_id("missing-numbers").get_by_text("모두 저장된 숫자에서 찾았습니다").wait_for(timeout=STUDY_WAIT)
    assert not gate.is_visible()
    assert tab.get_by_test_id("study-badge").inner_text() == "끝났습니다"
    assert "AI 호출 4 / 8회" in tab.get_by_test_id("study-counters").inner_text()
    tab.get_by_test_id("open-folder").click()
    from conftest import wait_until

    assert wait_until(lambda: len(server.opened) == 1)
    assert server.opened[0].parent == server.app.home / "studies"


@pytest.mark.parametrize("study", ["revise"], indirect=True)
def test_changing_the_method_at_the_gate_goes_back_to_the_design(study):
    server, tab = study
    _start(tab, example=2)
    gate = tab.get_by_test_id("gate-card")
    gate.wait_for(timeout=STUDY_WAIT)
    assert tab.get_by_test_id("review-advice").first.inner_text() == "AI 의 권고: 방법을 바꾸기를 권합니다."
    assert not gate.get_by_test_id("gate-revise-why").is_visible()
    gate.get_by_test_id("gate-revise").click()
    tab.get_by_test_id("round-badge").get_by_text("2번째 설계").wait_for(timeout=STUDY_WAIT)
    gate.wait_for(timeout=STUDY_WAIT)
    tab.get_by_test_id("sent-design").locator("summary").click()
    sent = tab.get_by_test_id("prompt-design-4")
    sent.wait_for()
    text = sent.inner_text()
    assert "Review of the previous round" in text
    assert "추적 기간이 다르므로 Cox 모형이나 고정 기간 결과로 바꿔 보십시오." in text
    assert "overclaim (problem)" in text
    assert "AI 호출 4번째" in tab.get_by_test_id("stage-meta-design").inner_text()
    # Six calls used: a third round would not reach its write-up, so it is not offered.
    why = gate.get_by_test_id("gate-revise-why")
    why.wait_for()
    assert why.inner_text().startswith("남은 AI 호출 2회로는 방법을 바꿔 다시 돌 수 없습니다")
    assert "「그대로 정리」로 지금 결과를 정리할 수 있습니다" in why.inner_text()
    assert not gate.get_by_test_id("gate-revise").is_visible()
    gate.get_by_test_id("gate-write-up").click()
    tab.get_by_test_id("study-badge").get_by_text("끝났습니다").wait_for(timeout=STUDY_WAIT)
    assert "AI 호출 7 / 8회" in tab.get_by_test_id("study-counters").inner_text()


@pytest.mark.parametrize("study", ["code_broken"], indirect=True)
def test_a_script_that_never_works_stops_after_three_runs_and_says_why(study):
    from workshop import flow

    server, tab = study
    _start(tab)
    stopped = tab.get_by_test_id("study-stopped")
    stopped.wait_for(timeout=STUDY_WAIT)
    assert stopped.inner_text() == flow.limit_text("fixes", flow.Limits())
    assert stopped.get_attribute("data-limit") == "fixes"
    for n in (1, 2, 3):
        assert tab.get_by_test_id(f"run-{n}").inner_text().startswith("실패"), n
        assert tab.get_by_test_id(f"run-error-{n}").inner_text().endswith("KeyError: 'cvd_date'"), n
    assert tab.get_by_test_id("run-4").count() == 0
    assert tab.get_by_test_id("stage-badge-code").inner_text() == "멈췄습니다"
    assert tab.get_by_test_id("stage-badge-review").inner_text() == "기다립니다"
    assert not tab.get_by_test_id("gate-card").is_visible()
    assert "AI 호출 2·3·4번째" in tab.get_by_test_id("stage-meta-code").inner_text()
    assert "코드 실행 실패 3 / 3번" in tab.get_by_test_id("study-counters").inner_text()
    assert tab.get_by_test_id("start").is_enabled(), "a new study can be started"


def test_windows_says_there_is_no_full_boundary(browser, app_home, fake_tools):
    from workshop import runner

    server, context, tab, errors = _study_page(browser, app_home, fake_tools, "ok", platform="win32")
    try:
        note = tab.get_by_test_id("windows-note")
        note.wait_for()
        assert note.inner_text() == runner.WINDOWS_NOTE
        assert note.inner_text().startswith("Windows 에는 완전한 보호 경계가 없습니다.")
    finally:
        context.close()
        server.stop()
    assert errors == []


def test_the_ai_settings_are_saved_and_read_back(page, running, fake_tools):
    import json

    from workshop.agents import base

    page.get_by_test_id("ai-card").wait_for()
    now = page.get_by_test_id("ai-now")
    now.get_by_text("「준비」에서 AI 를 하나 준비해 주십시오.").wait_for()
    page.get_by_test_id("ai-use").select_option("claude")
    page.get_by_test_id("claude-model").fill("sonnet")
    page.get_by_test_id("claude-effort").select_option("high")
    page.get_by_test_id("ai-save").click()
    page.get_by_test_id("ai-saved").wait_for()
    saved = json.loads((running.app.home / "state" / base.SETTINGS_FILE).read_text(encoding="utf-8"))
    assert saved == {"use": "claude", "codex": {"model": ""}, "claude": {"model": "sonnet", "effort": "high"}}
    assert "고른 Claude Code 가 준비되지 않았습니다" in now.inner_text()
    page.reload()
    page.get_by_test_id("claude-model").wait_for()
    page.wait_for_function("document.getElementById('claude-model').value === 'sonnet'")
    assert page.get_by_test_id("claude-effort").input_value() == "high"
    assert page.get_by_test_id("ai-use").input_value() == "claude"
    page.get_by_test_id("codex-model").fill("gpt 6; rm -rf")
    page.get_by_test_id("ai-save").click()
    page.get_by_test_id("ai-error").get_by_text("모델 이름에는").wait_for()
    # A study cannot start with no AI ready, and the page says why.
    page.get_by_test_id("question").fill("운동과 당뇨")
    page.get_by_test_id("start").click()
    page.get_by_test_id("start-error").get_by_text("준비되지 않았습니다").wait_for()


def test_a_study_stopped_by_an_expired_login_offers_the_login_on_the_spot(browser, app_home, fake_tools):
    """「준비」 said ready; the first call said the login had run out. The stop line says
    that, a 「로그인」 button is right under it, and the call was not charged."""
    from workshop.agents import base

    fake_tools.set(codex="expired")
    server, context, tab, errors = _study_page(browser, app_home, fake_tools, None, platform="darwin",
                                               account_probe=lambda *_a, **_k: "ok")
    try:
        tab.get_by_test_id("badge-codex").get_by_text("준비되었습니다").wait_for()
        _start(tab)
        stopped = tab.get_by_test_id("study-stopped")
        stopped.wait_for(timeout=STUDY_WAIT)
        assert stopped.inner_text() == base.EXPIRED_TEXT
        assert "AI 호출 0 / 8회" in tab.get_by_test_id("study-counters").inner_text()
        button = tab.get_by_test_id("stop-login-button")
        button.wait_for()
        tab.get_by_test_id("line-codex").get_by_text("로그인이 만료되었습니다. 다시 로그인해 주십시오").wait_for(
            timeout=STUDY_WAIT)
        button.click()
        tab.get_by_test_id("stop-login-line").get_by_text("브라우저에서 로그인을 마치면 자동으로 확인합니다.").wait_for()
        fake_tools.finish_codex_login()
        tab.get_by_test_id("stop-login-line").get_by_text("로그인되었습니다.", exact=False).wait_for(timeout=STUDY_WAIT)
        assert not button.is_visible()
    finally:
        context.close()
        server.stop()
    assert errors == [], errors
