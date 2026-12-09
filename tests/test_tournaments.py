"""Страницы турниров: что попадает в хронику басё и в каком порядке."""

from sumo_digest.basho import Basho
from sumo_digest.tournaments import MIN_BLOCKS, collect, for_issue

KYUSHU = Basho(id="2026-kyushu", name="Кюшу Басё", place="Фукуока",
               start="2026-11-08", end="2026-11-22")
CALENDAR = [KYUSHU]


def block(when: str | None, subtitle: str, importance: int = 3) -> dict:
    return {"date": when, "subtitle": subtitle, "body": subtitle, "importance": importance}


def issue(issue_date: str, *blocks: dict) -> dict:
    return {"issue_date": issue_date, "blocks": list(blocks)}


ISSUES = [
    issue("2026-11-26", block("2026-11-25", "Атамифуджи — озеки"),
          block("2026-12-10", "Новости дзюнгё")),
    issue("2026-11-19",
          block("2026-11-17", "День 10, второстепенное", importance=2),
          block("2026-11-17", "День 10, главное", importance=5),
          block("2026-11-16", "День 9"),
          block(None, "Без даты")),
    issue("2026-11-02", block("2026-10-27", "Бандзуке опубликовано"),
          block("2026-10-10", "Слишком рано")),
]


def test_blocks_are_split_into_before_days_and_after_by_date():
    tournament = collect(ISSUES, CALENDAR)[0]
    assert [e["subtitle"] for e in tournament.before] == ["Бандзуке опубликовано"]
    assert [number for number, _ in tournament.days] == [9, 10]
    assert [e["subtitle"] for e in tournament.after] == ["Атамифуджи — озеки"]


def test_blocks_outside_the_window_or_without_date_are_left_out():
    """Октябрьская заметка и декабрьское дзюнгё к Кюшу Басё не относятся."""
    tournament = collect(ISSUES, CALENDAR)[0]
    everything = ([e["subtitle"] for e in tournament.before + tournament.after]
                  + [e["subtitle"] for _, items in tournament.days for e in items])
    assert "Слишком рано" not in everything
    assert "Новости дзюнгё" not in everything
    assert "Без даты" not in everything


def test_within_a_day_importance_decides_and_anchor_points_at_the_block():
    tournament = collect(ISSUES, CALENDAR)[0]
    day_ten = dict(tournament.days)[10]
    assert [e["subtitle"] for e in day_ten] == ["День 10, главное", "День 10, второстепенное"]
    assert day_ten[0]["anchor"] == "b2"


def test_too_little_material_makes_no_page():
    sparse = [issue("2026-11-19", *[block("2026-11-17", "x")] * (MIN_BLOCKS - 1))]
    assert collect(sparse, CALENDAR) == []


def test_issue_links_to_its_tournament():
    tournaments = collect(ISSUES, CALENDAR)
    assert for_issue(ISSUES[1], tournaments).slug == "2026-kyushu"
    assert for_issue(issue("2026-12-08", block("2026-12-07", "y")), tournaments) is None
