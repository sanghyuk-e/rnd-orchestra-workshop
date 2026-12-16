"""The write-up's numbers against the saved ones: what is found, what is 「찾지 못한 숫자」."""

from __future__ import annotations

import pytest

from workshop import check_numbers as cn

METRICS = {"n": 5000, "events": 731, "auroc_clinical": 0.6984, "auroc_gain": 0.047, "event_share": 0.1462,
           "hr_bmi": 1.004, "change": -0.021}


@pytest.mark.parametrize("text", [
    "기본 모델의 AUROC 는 0.698 이었습니다.",
    "AUROC 0.70",
    "5,000명 가운데 731명에게 사건이 있었습니다.",
    "사건 비율은 14.6% 였습니다.",          # a proportion written as a percentage
    "15% 에게 사건이 있었습니다.",            # ...at the precision it is written to
    "보정 HR 1.004",
    "AUROC 가 0.021 줄었습니다.",            # the sign is in the words
    "4.7e-02",
])
def test_a_saved_number_is_found(text):
    assert cn.unmatched(text, METRICS) == [], [t.text for t in cn.unmatched(text, METRICS)]


@pytest.mark.parametrize("text, missing", [
    ("기본 모델의 AUROC 는 0.712 였습니다.", "0.712"),     # a wrong third decimal
    ("AUROC 0.69", "0.69"),                                # rounds the wrong way
    ("위험이 23% 줄었습니다.", "23%"),
    ("4,999명", "4,999"),
    ("HR 1.4", "1.4"),
])
def test_a_number_nothing_holds_is_reported(text, missing):
    assert [t.text for t in cn.unmatched(text, METRICS)] == [missing]


@pytest.mark.parametrize("text", [
    "그림 1 과 표 2 를 보십시오.",
    "Figure 3 shows it.",
    "2011-03-01 부터 2014-02-28 까지 등록했습니다.",
    "2011년 3월에 시작했습니다.",
    "2011-2014 년에 등록했습니다.",
    "95% CI 를 적었습니다.",
    "`prot_02` 와 prot_33 을 봤습니다.",
    "참고문헌 [1, 2] 를 봅니다.",
])
def test_what_is_not_a_result_is_not_counted(text):
    assert cn.tokens(text) == [], [t.text for t in cn.tokens(text)]


def test_precision_is_what_was_written():
    [token] = cn.tokens("0.6980")
    assert token.places == 4 and not cn.matches(token, 0.6984)
    [token] = cn.tokens("4.57e+04")
    assert token.places == -2 and cn.matches(token, 45726)


def test_the_check_names_section_and_sentence():
    found = cn.check({"results": "AUROC 는 0.698 이었습니다. 위험은 23% 줄었습니다.", "methods": "5,000명을 봤습니다."},
                     METRICS)
    assert found == [{"section": "results", "number": "23%", "sentence": "위험은 23% 줄었습니다."}]
