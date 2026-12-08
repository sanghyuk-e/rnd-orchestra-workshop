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
