"""The page's files: what must be true of them before a browser is involved."""

from __future__ import annotations

import re
from pathlib import Path

from workshop import paths

STATIC = paths.static_dir()


def test_the_page_has_no_inline_script_or_style():
    """The server's Content-Security-Policy would block either."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r"<script(?![^>]*\bsrc=)", html) is None
    assert "<style" not in html and " style=" not in html
    assert not re.search(r"\son[a-z]+=", html)
    assert 'lang="ko"' in html


def test_the_page_loads_nothing_from_the_network():
    for name in ("index.html", "app.js", "style.css"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert "http://" not in text and "https://" not in text and "//cdn" not in text, name


def test_the_cards_and_the_off_button_are_in_the_page():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for marker in ('data-testid="ready-card"', 'data-testid="ai-card"', 'data-testid="study-card"',
                   'data-testid="progress"', 'data-testid="off-card"', 'data-testid="shutdown"',
                   'data-testid="uninstall"', 'data-testid="question"', 'data-testid="start"',
                   'data-testid="windows-note"', 'data-testid="open-folder"'):
        assert marker in html, marker
    assert ">끄기</button>" in html


def test_the_wording_is_formal_and_the_paths_are_behind_a_toggle():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    lead = re.findall(r'<p class="lead">(.*?)</p>', html, flags=re.S)
    assert len(lead) == 4
    for sentence in lead:
        assert "니다." in sentence, sentence
        assert "~/" not in sentence and "CLI" not in sentence and "PATH" not in sentence
    # Where things are on disk is detail: inside <details>, never in a lead.
    assert html.index('id="path-home"') > html.index('data-testid="uninstall"')


def test_the_static_folder_is_exactly_what_the_server_serves():
    from workshop import web

    served = {name for name, _kind in web._STATIC.values()}
    assert served == {p.name for p in STATIC.iterdir() if p.is_file()}


def test_every_sentence_the_script_writes_on_the_page_is_formal():
    """The Korean the page's script puts on screen: 「~합니다」 and 「~십시오」, never 「갱신」."""
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    sentences = [s for s in re.findall(r'"([^"]*[가-힣][^"]*)"', script) + re.findall(r"`([^`]*[가-힣][^`]*)`", script)
                 if s.rstrip().endswith(".")]
    assert sentences, "the test no longer sees the page's sentences"
    for sentence in sentences:
        assert re.search(r"(니다|십시오)\.$", sentence.rstrip()), sentence
    assert "갱신" not in script and "갱신" not in (STATIC / "index.html").read_text(encoding="utf-8")


def test_nothing_the_server_or_an_ai_wrote_is_read_as_markup():
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in script, sink
