"""Страницы турниров: хроника басё из уже вышедших выпусков.

Зачем. Под турнир ищут много и долго после него: «Кюсю басё 2026 результаты»,
«сумо ноябрь 2026». Выпуски дробят турнир на куски по два-три дня; страница
турнира собирает их в одну хронику: подготовка, дни по порядку, что было после.

Что относится к турниру — решает календарь (config/basho.yml) и дата блока,
а не текст и не модель, как и везде в проекте:
- «Перед турниром» — блоки за BEFORE_DAYS дней до первого дня: бандзуке выходит
  примерно за две недели, и всё о подготовке попадает сюда;
- дни турнира — блоки, чья дата приходится на дни басё, по порядку дней;
- «После турнира» — AFTER_DAYS дней после сэнсюраку: повышения, снятия, итоги.
Окна соседних турниров не пересекаются: между басё не меньше шести недель.
Блоки без даты на страницу турнира не попадают — отнести их не к чему.

Страница появляется, когда в её окне набралось MIN_BLOCKS блоков: турнир,
о котором архив знает одну заметку, хроникой не назовёшь.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .basho import Basho

BEFORE_DAYS = 16
AFTER_DAYS = 10
MIN_BLOCKS = 3


@dataclass
class Tournament:
    basho: Basho
    before: list[dict] = field(default_factory=list)
    days: list[tuple[int, list[dict]]] = field(default_factory=list)
    after: list[dict] = field(default_factory=list)

    @property
    def slug(self) -> str:
        return self.basho.id

    @property
    def year(self) -> str:
        return self.basho.start[:4]

    @property
    def count(self) -> int:
        return len(self.before) + len(self.after) + sum(len(b) for _, b in self.days)

    @property
    def latest(self) -> str:
        """Дата последнего выпуска, из которого что-то попало на страницу."""
        entries = self.before + self.after + [e for _, b in self.days for e in b]
        return max(entry["issue_date"] for entry in entries)

    def issue_dates(self) -> set[str]:
        entries = self.before + self.after + [e for _, b in self.days for e in b]
        return {entry["issue_date"] for entry in entries}


def _shift(when: str, days: int) -> str:
    return (date.fromisoformat(when) + timedelta(days=days)).isoformat()


def collect(issues: list[dict], calendar: list[Basho]) -> list[Tournament]:
    """Турниры с хроникой, от новых к старым. issues — в любом порядке."""
    found: list[Tournament] = []
    for basho in calendar:
        tournament = Tournament(basho=basho)
        by_day: dict[int, list[dict]] = {}
        first = _shift(basho.start, -BEFORE_DAYS)
        last = _shift(basho.end, AFTER_DAYS)
        for issue in issues:
            for position, block in enumerate(issue.get("blocks", []), start=1):
                when = block.get("date")
                if not when or not first <= when <= last:
                    continue
                entry = {"issue_date": issue["issue_date"], "anchor": f"b{position}",
                         "date": when, "subtitle": block.get("subtitle", ""),
                         "body": block.get("body", ""),
                         "importance": block.get("importance", 0)}
                number = basho.day_number(when)
                if number is not None:
                    by_day.setdefault(number, []).append(entry)
                elif when < basho.start:
                    tournament.before.append(entry)
                else:
                    tournament.after.append(entry)
        # Внутри дня — по значимости, как в выпуске; разделы — хронологически.
        order = lambda entry: (entry["date"], -entry["importance"], entry["issue_date"])  # noqa: E731
        tournament.before.sort(key=order)
        tournament.after.sort(key=order)
        tournament.days = [(number, sorted(by_day[number],
                                           key=lambda e: (-e["importance"], e["issue_date"])))
                           for number in sorted(by_day)]
        if tournament.count >= MIN_BLOCKS:
            found.append(tournament)
    found.sort(key=lambda t: t.basho.start, reverse=True)
    return found


def for_issue(issue: dict, tournaments: list[Tournament]) -> Tournament | None:
    """Турнир, в хронику которого попал этот выпуск, — для ссылки из выпуска."""
    for tournament in tournaments:
        if issue["issue_date"] in tournament.issue_dates():
            return tournament
    return None
