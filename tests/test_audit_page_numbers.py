from __future__ import annotations

from padres_analytics.audit.page_numbers import audit, known_numbers

RECORD = {"through": "2026-09-27", "woba": 0.274, "n": 126, "line": {"hr": 20}}


def test_bound_numbers_pass_and_a_typed_one_is_flagged() -> None:
    page = (
        "<main><p>He had .274 wOBA, 27.4% of it, 20 homers, 126 hitters through September 27, "
        '2026.</p><svg role="img" aria-label="a .274 wOBA"><text>.274</text></svg></main>'
    )
    assert audit(page, [RECORD], {}) == []
    bad = audit(page.replace("126 hitters", "133 hitters"), [RECORD], {})
    assert [t for t, _ in bad] == ["133"]


def test_allow_file_clears_a_printed_outside_number_and_script_text_is_ignored() -> None:
    page = "<head><title>9</title></head><script>var a = 77;</script><p>ESPN has 21.8% there.</p>"
    assert [t for t, _ in audit(page, [RECORD], {})] == ["21.8%"]
    assert audit(page, [RECORD], {"21.8": "ESPN strikeout rate, 2024"}) == []


def test_known_numbers_keep_percent_and_date_parts() -> None:
    k = known_numbers([RECORD])
    assert {0.274, 27.4, 27.0, 126.0, 20.0, 2026.0, 9.0}.issubset(k)


def test_a_trailing_comma_is_not_part_of_the_number() -> None:
    assert [t for t, _ in audit("<p>born September 5, 1996, so</p>", [], {})] == ["5", "1996"]
