"""Шаг render: JSON выпусков → статический сайт.

Сайт пересобирается целиком из `data/issues/*.json` при каждом прогоне.
Это значит, что вёрстку можно менять, не перезапуская модель: правишь шаблон,
рендеришь заново — весь архив переезжает на новое оформление.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .basho import CONFIG_PATH as BASHO_CALENDAR
from .basho import day_label, load_calendar
from .glossary import glossary
from .money import rate_on, with_dollars
from .names import by_romaji
from .rikishi import Rikishi, in_issue, polivanov
from .rikishi import collect as collect_rikishi
from .rikishi import pattern as name_pattern
from .tournaments import collect as collect_tournaments
from .tournaments import for_issue as tournament_of
from .translit import lint_digest
from .validate import CATEGORY_RANK, sort_blocks

TEMPLATES = Path("templates")
ISSUES = Path("data/issues")
SITE = Path("site")

DEFAULT_BASE_URL = "https://sumodigest.online/"

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")


def day(value: str) -> str:
    """2026-09-10 → «10 сентября 2026»."""
    parsed = date.fromisoformat(value)
    return f"{parsed.day} {MONTHS[parsed.month - 1]} {parsed.year}"


def tournament_day(when: str | None, calendar_path: Path | None = None) -> str | None:
    """Номер дня турнира для даты блока — по календарю, см. basho.day_label."""
    calendar_path = calendar_path or BASHO_CALENDAR
    if not when or not calendar_path.exists():
        return None
    return day_label(load_calendar(calendar_path), when)


def span(start: str, end: str) -> str:
    """2026-11-08, 2026-11-22 → «8–22 ноября 2026»; через месяц — оба месяца."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day} {MONTHS[last.month - 1]} {last.year}"
    return f"{first.day} {MONTHS[first.month - 1]} – {day(end)}"


def also_written(name: str) -> str:
    """Поливановское написание названия, если оно отличается: «Кюшу Басё» → «Кюсю басё»."""
    variant = polivanov(name)
    return variant if variant.casefold() != name.casefold() else ""


def mentions(count: int) -> str:
    """3 → «3 упоминания», 11 → «11 упоминаний»: русское множественное число."""
    if count % 10 == 1 and count % 100 != 11:
        word = "упоминание"
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        word = "упоминания"
    else:
        word = "упоминаний"
    return f"{count} {word}"


def stamp(value: str) -> str:
    """Дата выпуска → метка времени для Atom (RFC 3339)."""
    parsed = date.fromisoformat(value)
    return datetime(parsed.year, parsed.month, parsed.day,
                    tzinfo=UTC).isoformat().replace("+00:00", "Z")


# «Имя (漢字, romaji: Xxxx — требует проверки)» — конструкция из спецификации.
# В данных она остаётся как есть, в вёрстке от неё остаётся романизация и знак
# вопроса с подсказкой: в одном выпуске таких пометок бывает восемь, и «требует
# проверки» посреди предложения читатель спотыкается о каждую.
# Модель пишет пометку двумя видами: «(romaji: Takanosho — требует проверки)»
# и короче, «(romaji: Wakatakakage)». Ловим оба: хвост необязателен, зато
# пометка всегда стоит в скобках, и на закрывающую скобку регулярка опирается.
# Запятая перед пометкой входит в совпадение: если иероглифы уже стоят в той же
# скобке, «(翔猿, romaji: Tobizaru)» должно стать «(翔猿)», а не «(翔猿, 翔猿)».
ROMAJI_NOTE = re.compile(
    r"(?P<lead>,\s*)?romaji:\s*(?P<romaji>[A-Za-z][A-Za-z '-]*?)\s*"
    r"(?:—\s*требует проверки)?\s*(?=\))")

# «тачиай [начальный сход]» — пояснение термина. Модель ставит его при первом
# упоминании в каждом блоке (так задумано: блоки читают вразнобой и переставляет
# их код). На странице пояснения собираются в глоссарий внизу: даже приглушённые,
# в абзаце они рвут фразу, а в первом же абзаце их бывает два подряд.
GLOSS = re.compile(r"(?P<term>[^\s\[\]()]+)[  ]?\[(?P<gloss>[^\[\]]{2,80})\]")

# Термин перед скобкой может прийти с хвостом пунктуации: «тачиай, [начальный сход]».
TERM_EDGES = " ,.;:!?«»\"'—–-"

UNVERIFIED_MARK = ('<sup class="unverified" title="транслитерация требует '
                   'проверки">?</sup>')

# Скобка с японским написанием: «(豊昇龍)», «(元小結旭豊, Asahiyutaka?)».
# Кегль у иероглифа тот же, а площадку он занимает всю — рядом со строчной
# кириллицей самая служебная часть фразы выглядит самой заметной. Поэтому
# скобку приглушаем, но только эту: «(частичный разрыв)» — обычный текст.
CJK = r"぀-ヿ㐀-䶿一-鿿ｦ-ﾟ"
APPARATUS = re.compile(rf"(?P<space>[  ]?)\((?P<inside>[^()]*(?:[{CJK}]|"
                       rf"{re.escape(UNVERIFIED_MARK)})[^()]*)\)")
KANJI_RUN = re.compile(rf"[{CJK}]+")


def prose(text: str, glossary_of_page: dict[str, tuple[str, str]],
          shown: set[str] | None = None, yen_per_usd: float | None = None) -> Markup:
    """Текст выпуска → готовый к вёрстке HTML.

    Данные не трогаем: и пометка о проверке, и пояснения терминов остаются
    в JSON и уезжают в фид. Здесь снимается только то, что мешает читать
    страницу подряд. `glossary` общий на весь выпуск: пояснения вынимаются
    из фраз в порядке появления и собираются под текстом.

    `shown` — иероглифы, уже показанные на этой странице. Модель ставит их при
    первом упоминании в каждом блоке (так задумано: блоки читают вразнобой,
    и порядок им задаёт код), но на собранной странице «Оносато (大の里)»
    повторялось до десяти раз за выпуск. Повторы снимаются здесь, в вёрстке,
    а не правилом модели: в JSON и в фиде написание остаётся при каждом блоке.

    `yen_per_usd` — курс на дату выпуска: суммы в иенах получают «(≈ $N)».
    """
    seen = shown if shown is not None else set()
    known = by_romaji()

    def romaji_note(match: re.Match) -> str:
        """«romaji: Takanosho — требует проверки» → иероглифы, если имя знакомо.

        Знак «?» означает «написание не сверено», а не «в статьях этого выпуска
        не нашлось иероглифов»: у половины помеченных имён кандзи были
        в соседнем выпуске (разбор 30.09.2026).
        """
        romaji = match.group("romaji").strip()
        lead = match.group("lead") or ""
        name = known.get(romaji.casefold())
        if name is None:
            return lead + romaji + UNVERIFIED_MARK
        mark = "" if name.verified else UNVERIFIED_MARK
        before = match.string[match.string.rfind("(", 0, match.start()):match.start()]
        if name.kanji in before:
            return mark
        return lead + name.kanji + mark

    def apparatus(match: re.Match) -> str:
        inside = match.group("inside")
        kanji = KANJI_RUN.findall(inside)
        # Снимается только повтор чистого написания. Скобка, где кроме
        # иероглифов есть бейя или прежний ранг, несёт сведения, которых
        # в первом упоминании могло не быть, — она остаётся.
        bare = kanji and not KANJI_RUN.sub("", inside).strip(" ,;·—-")
        if bare and kanji[0] in seen:
            return ""
        if kanji:
            seen.add(kanji[0])
        return f'{match.group("space")}<span class="aside">({inside})</span>'

    marked = ROMAJI_NOTE.sub(romaji_note, str(escape(with_dollars(text, yen_per_usd))))
    marked = APPARATUS.sub(apparatus, marked)

    known = glossary()

    def collect(match: re.Match) -> str:
        """Пояснение уходит вниз страницы, определение берётся из словаря.

        Модель пишет пояснение по месту и в контексте фразы; словарь даёт
        одну формулировку на все выпуски. Термина нет в словаре — остаётся
        то, что написала модель, а термин уходит в отчёт прогона кандидатом
        (validate.check_glossary).
        """
        term = match.group("term").strip(TERM_EDGES)
        if term:
            glossary_of_page.setdefault(
                term.casefold(),
                (term, known.get(term.casefold()) or match.group("gloss")))
        return match.group("term")

    return Markup(GLOSS.sub(collect, marked))


# Для <title>, описания и разметки поисковиков нужен голый текст: без скобок
# с иероглифами и пометок «romaji: …», без пояснений терминов в квадратных
# скобках. В выдаче поисковика они превращаются в «Хошорю (豊昇龍, romaji: …»,
# и обрезка съедает смысл.
BRACKETED_GLOSS = re.compile(r"[  ]?\[[^\[\]]{2,80}\]")
APPARATUS_PLAIN = re.compile(rf"[  ]?\([^()]*(?:[{CJK}]|romaji:)[^()]*\)")

SITE_NAME = "Сумо-дайджест"


def plain(text: str, limit: int | None = None) -> str:
    """Текст выпуска → строка для title/description, при надобности обрезанная по слову."""
    text = APPARATUS_PLAIN.sub("", text or "")
    text = BRACKETED_GLOSS.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:—–-")
        text = cut + "…"
    return text


# Модель помечает главную схватку рубрикой прямо в подзаголовке. На странице
# это уместно, в выдаче — нет: «Главная схватка периода:» съедает начало
# заголовка и никем не ищется.
RUBRIC_PREFIX = re.compile(r"^(?:главная\s+)?схватка\s+периода\s*:\s*", re.IGNORECASE)


def news_order(block: dict) -> tuple[int, int, int]:
    """Какой блок главный в выпуске: значимость, рубрика, затем свежесть.

    То же, что validate.block_order, но свежесть первее для всех рубрик, включая
    хронику дней: порядок чтения и главная новость — разные вопросы.
    Блоки без даты (или с кривой датой) — вниз своей группы.
    """
    try:
        ordinal = date.fromisoformat(block.get("date") or "").toordinal()
    except (TypeError, ValueError):
        ordinal = 0
    return (-int(block.get("importance", 1)),
            CATEGORY_RANK.get(block.get("category", "other"), 9),
            -ordinal)


def headline(issue: dict) -> str:
    """Главный заголовок выпуска — подзаголовок самого значимого блока.

    «Сумо-дайджест — 8 декабря 2026» в выдаче не говорит ни о чём и никем
    не ищется; «Хошорю пропустит Аки Басё» — ищется.

    Брать первый блок нельзя: во время басё блоки стоят по дням турнира
    (validate.reading_order), и первым оказывается первый день периода.
    Выпуск 17.09.2026 назывался «День 1: …», хотя главным был кинбоши Такаясу
    на четвёртый день, а описание под заголовком говорило уже о пятом.
    Поэтому главный блок выбирается отдельно: значимость, рубрика, свежесть.
    Вне басё порядок блоков тот же, и заголовок не меняется.
    """
    blocks = [block for block in issue.get("blocks") or [] if block.get("subtitle")]
    if blocks:
        top = plain(min(blocks, key=news_order)["subtitle"])
        bare = RUBRIC_PREFIX.sub("", top)
        return bare[:1].upper() + bare[1:] if bare else top
    return f"{SITE_NAME} — {day(issue['issue_date'])}"


def seo_view(issue: dict, base_url: str) -> dict:
    """Всё, что нужно <head> страницы выпуска: заголовок, описание, адрес, JSON-LD."""
    url = f"{base_url}{issue['issue_date']}/"
    top = headline(issue)
    description = plain(issue.get("lead", ""), 160)
    published = stamp(issue["issue_date"])
    return {
        "title": f"{top} — {SITE_NAME}, {day(issue['issue_date'])}",
        "description": description,
        "url": url,
        "published": published,
        "jsonld": {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": plain(top, 110),
            "description": description,
            "datePublished": published,
            "dateModified": published,
            "inLanguage": "ru",
            "url": url,
            "mainEntityOfPage": url,
            "isAccessibleForFree": True,
            "articleSection": "Сумо",
            "author": {"@type": "Organization", "name": SITE_NAME, "url": base_url},
            "publisher": {"@type": "Organization", "name": SITE_NAME, "url": base_url},
        },
    }


TAG = re.compile(r"(<[^>]+>)")


def link_names(html: Markup, wrestlers: list[Rikishi], linked: set[str],
               prefix: str = "../") -> Markup:
    """Первое упоминание борца на странице → ссылка на его страницу.

    Только в тексте между тегами и только вне уже открытой ссылки: атрибуты
    и иероглифы в «аппарате» не трогаем. Одна ссылка на борца на страницу —
    десять ссылок на Оносато в одном выпуске читатель воспринимает как шум,
    а поисковик — как спам.
    """
    parts = TAG.split(str(html))
    inside_link = False
    for index, part in enumerate(parts):
        if index % 2:  # тег
            if part.startswith("<a "):
                inside_link = True
            elif part == "</a>":
                inside_link = False
            continue
        if inside_link:
            continue
        for rikishi in wrestlers:
            if rikishi.slug in linked:
                continue
            match = name_pattern(rikishi.name).search(part)
            if match:
                linked.add(rikishi.slug)
                anchor = (f'<a class="name" href="{prefix}borcy/{rikishi.slug}/">'
                          f"{match.group(0)}</a>")
                part = part[:match.start()] + anchor + part[match.end():]
                # Остаток куска мог содержать других борцов — ищем дальше по нему,
                # но уже за вставленной ссылкой.
                head, tail = part[:match.start() + len(anchor)], part[match.start() + len(anchor):]
                rest = link_names(Markup(tail), wrestlers, linked, prefix)
                part = head + str(rest)
                break
        parts[index] = part
    return Markup("".join(parts))


def page_view(issue: dict, wrestlers: list[Rikishi] | None = None) -> dict:
    """Копия выпуска с подготовленным текстом. Оригинал нужен индексу и фиду.

    `wrestlers` — борцы со своими страницами: первое упоминание каждого в лиде
    и в текстах блоков становится ссылкой. В подзаголовках ссылок нет —
    заголовок блока не место для навигации.
    """
    glossary: dict[str, tuple[str, str]] = {}
    # Иероглифы — один раз на страницу, в порядке чтения: лид, блоки, «мимо кассы».
    shown: set[str] = set()
    rate = rate_on(issue["issue_date"]) if issue.get("issue_date") else None
    view = dict(issue)
    view["lead"] = prose(issue.get("lead", ""), glossary, shown, rate)
    view["blocks"] = []
    for block in issue.get("blocks", []):
        prepared = dict(block)
        prepared["tournament_day"] = tournament_day(block.get("date"))
        prepared["subtitle"] = prose(block.get("subtitle", ""), glossary, shown, rate)
        prepared["body"] = prose(block.get("body", ""), glossary, shown, rate)
        view["blocks"].append(prepared)
    if issue.get("missed"):
        view["missed"] = prose(issue["missed"], glossary, shown, rate)
    view["glossary"] = list(glossary.values())
    if wrestlers:
        linked: set[str] = set()
        view["lead"] = link_names(view["lead"], wrestlers, linked)
        for prepared in view["blocks"]:
            prepared["body"] = link_names(prepared["body"], wrestlers, linked)
    return view


def has_unverified(view: dict) -> bool:
    """Есть ли на странице хоть один знак вопроса — от него зависит сноска внизу."""
    texts = [view["lead"], view.get("missed", ""),
             *(block[field] for block in view["blocks"]
               for field in ("subtitle", "body"))]
    return any(UNVERIFIED_MARK in str(text) for text in texts)


def content(issue: dict) -> str:
    """Текст выпуска для <content> в фиде: полный, а не тизер."""
    rate = rate_on(issue["issue_date"])

    def text(value: str) -> str:
        return escape(with_dollars(value, rate))

    parts = [f"<p>{text(issue['lead'])}</p>"]
    for block in issue.get("blocks", []):
        parts.append(f"<h3>{text(block['subtitle'])}</h3>")
        when = tournament_day(block.get("date"))
        if when:
            parts.append(f"<p>{escape(when)}, {escape(day(block['date']))}</p>")
        parts.append(f"<p>{text(block['body'])}</p>")
        links = ", ".join(
            f'<a href="{escape(source["url"])}">{escape(source["name"])}</a>'
            for source in block.get("sources", []))
        if links:
            parts.append(f"<p>Источники: {links}</p>")
    if issue.get("missed"):
        parts.append(f"<p>Мимо кассы: {text(issue['missed'])}</p>")
    return "".join(parts)


def environment() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES),
                      autoescape=select_autoescape(["html", "xml"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters["day"] = day
    env.filters["stamp"] = stamp
    env.filters["content"] = content
    env.filters["plain"] = plain
    env.filters["mentions"] = mentions
    env.globals["span"] = span
    env.filters["also_written"] = also_written
    return env


def load_issues(directory: Path = ISSUES) -> list[dict]:
    """Все выпуски архива, от новых к старым."""
    if not directory.exists():
        return []
    issues = [json.loads(path.read_text(encoding="utf-8"))
              for path in sorted(directory.glob("*.json"))]
    return sorted(issues, key=lambda issue: issue["issue_date"], reverse=True)


def render_site(issues: list[dict], out_dir: Path = SITE,
                base_url: str = DEFAULT_BASE_URL) -> list[Path]:
    """Собирает индекс, страницы выпусков и фид. Возвращает записанные файлы."""
    env = environment()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    wrestlers = collect_rikishi(issues)
    calendar = load_calendar(BASHO_CALENDAR) if BASHO_CALENDAR.exists() else []
    tournaments = collect_tournaments(issues, calendar)

    # issues отсортированы от новых к старым: соседи по списку — это
    # следующий (более новый) и предыдущий выпуски.
    for position, issue in enumerate(issues):
        newer = issues[position - 1]["issue_date"] if position > 0 else None
        older = issues[position + 1]["issue_date"] if position + 1 < len(issues) else None
        page_dir = out_dir / issue["issue_date"]
        page_dir.mkdir(parents=True, exist_ok=True)
        unavailable = [source["name"] for source in issue.get("sources_reviewed", [])
                       if source.get("status") == "failed"]
        view = page_view(issue, wrestlers)
        page = page_dir / "index.html"
        page.write_text(env.get_template("issue.html").render(
            issue=view, unavailable=unavailable, unverified=has_unverified(view),
            seo=seo_view(issue, base_url), newer=newer, older=older,
            wrestlers=in_issue(issue, wrestlers),
            tournament=tournament_of(issue, tournaments),
            base_url=base_url, site_name=SITE_NAME),
            encoding="utf-8")
        written.append(page)

    updated = issues[0]["issue_date"] if issues else date.today().isoformat()

    index = out_dir / "index.html"
    index.write_text(env.get_template("index.html").render(
        issues=issues, updated=updated, base_url=base_url, site_name=SITE_NAME,
        has_wrestlers=bool(wrestlers), tournaments=tournaments,
        headlines={issue["issue_date"]: headline(issue) for issue in issues}),
        encoding="utf-8")
    written.append(index)

    feed = out_dir / "feed.xml"
    feed.write_text(env.get_template("atom.xml").render(
        issues=issues, base_url=base_url, updated=stamp(updated)), encoding="utf-8")
    written.append(feed)

    # Постоянная страница словаря: в выпуске под текстом только встреченные
    # термины, а целиком список живёт здесь и не зависит от выпусков.
    terms = sorted(glossary().items())
    if terms:
        page_dir = out_dir / "slovar"
        page_dir.mkdir(parents=True, exist_ok=True)
        page = page_dir / "index.html"
        page.write_text(env.get_template("glossary.html").render(
            terms=terms, base_url=base_url, site_name=SITE_NAME,
            terms_ld=[{"@type": "DefinedTerm", "name": term, "description": definition}
                      for term, definition in terms]), encoding="utf-8")
        written.append(page)

    # Страницы борцов и их общий список: см. rikishi.py.
    if wrestlers:
        borcy = out_dir / "borcy"
        borcy.mkdir(parents=True, exist_ok=True)
        page = borcy / "index.html"
        page.write_text(env.get_template("rikishi_index.html").render(
            wrestlers=wrestlers, base_url=base_url, site_name=SITE_NAME),
            encoding="utf-8")
        written.append(page)
        for rikishi in wrestlers:
            page_dir = borcy / rikishi.slug
            page_dir.mkdir(parents=True, exist_ok=True)
            page = page_dir / "index.html"
            page.write_text(env.get_template("rikishi.html").render(
                rikishi=rikishi, base_url=base_url, site_name=SITE_NAME,
                url=f"{base_url}borcy/{rikishi.slug}/"), encoding="utf-8")
            written.append(page)

    # GitHub Pages отдаёт 404.html на любой несуществующий адрес. Без неё
    # битая ссылка уводит читателя на страницу GitHub — и он не возвращается.
    # Пути в ней абсолютные: она открывается по любому адресу, вложенному тоже.
    missing = out_dir / "404.html"
    missing.write_text(env.get_template("404.html").render(
        issues=issues, site_name=SITE_NAME,
        headlines={issue["issue_date"]: headline(issue) for issue in issues}),
        encoding="utf-8")
    written.append(missing)

    # Страницы турниров и их список: см. tournaments.py.
    if tournaments:
        basho_dir = out_dir / "basho"
        basho_dir.mkdir(parents=True, exist_ok=True)
        page = basho_dir / "index.html"
        page.write_text(env.get_template("basho_index.html").render(
            tournaments=tournaments, base_url=base_url, site_name=SITE_NAME),
            encoding="utf-8")
        written.append(page)
        for tournament in tournaments:
            page_dir = basho_dir / tournament.slug
            page_dir.mkdir(parents=True, exist_ok=True)
            page = page_dir / "index.html"
            page.write_text(env.get_template("basho.html").render(
                t=tournament, base_url=base_url, site_name=SITE_NAME,
                url=f"{base_url}basho/{tournament.slug}/"), encoding="utf-8")
            written.append(page)

    # Карта сайта и robots.txt: без них поисковик находит выпуски только
    # переходами с главной, а о новых узнаёт, когда сам решит зайти.
    sitemap = out_dir / "sitemap.xml"
    sitemap.write_text(env.get_template("sitemap.xml").render(
        issues=issues, updated=updated, base_url=base_url,
        glossary=bool(terms), wrestlers=wrestlers, tournaments=tournaments),
        encoding="utf-8")
    written.append(sitemap)

    robots = out_dir / "robots.txt"
    robots.write_text(f"User-agent: *\nAllow: /\n\nSitemap: {base_url}sitemap.xml\n",
                      encoding="utf-8")
    written.append(robots)

    style = out_dir / "style.css"
    shutil.copyfile(TEMPLATES / "style.css", style)
    written.append(style)

    # Файлы, которые должны лежать в корне сайта как есть: подтверждение прав
    # в Google Search Console и подобное. site/ пересобирается каждый прогон,
    # поэтому положить такой файл туда руками — значит потерять его.
    static = TEMPLATES / "static"
    if static.is_dir():
        for source in sorted(static.iterdir()):
            if source.is_file():
                shutil.copyfile(source, out_dir / source.name)
                written.append(out_dir / source.name)

    # Иначе GitHub Pages прогонит сайт через Jekyll и выбросит всё,
    # что начинается с подчёркивания.
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Собственный домен. Настройка живёт и в Settings → Pages, но site/
    # пересобирается каждый прогон, и пусть домен лежит в коде тоже.
    domain = urlsplit(base_url).netloc
    if domain and not domain.endswith("github.io"):
        (out_dir / "CNAME").write_text(domain + "\n", encoding="utf-8")
        written.append(out_dir / "CNAME")

    return written


def relint_archive(directory: Path = ISSUES) -> list[tuple[str, list, bool]]:
    """Прогоняет архив через текущие правила транслитерации и переписывает файлы.

    Заодно пересортировывает блоки текущим правилом: порядок — тоже правило,
    и менять его задним числом для архива нужно так же, как написание.

    Нужно каждый раз, когда в config/translit_rules.yml добавляется правило:
    новое написание должно доехать и до старых выпусков, а не только до будущих.
    """
    changed: list[tuple[str, list]] = []
    for path in sorted(directory.glob("*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))
        before = [block.get("subtitle") for block in issue.get("blocks", [])]
        fixed, report = lint_digest(issue)
        fixed = sort_blocks(fixed)
        reordered = [block.get("subtitle") for block in fixed.get("blocks", [])] != before
        if not report.fixes and not reordered:
            continue
        path.write_text(json.dumps(fixed, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        changed.append((path.name, report.fixes, reordered))
    return changed


def main() -> int:
    arguments = argparse.ArgumentParser(description="Сборка сайта из архива выпусков")
    arguments.add_argument("--issues", type=Path, default=ISSUES)
    arguments.add_argument("--out", type=Path, default=SITE)
    arguments.add_argument("--base-url", default=os.getenv("SUMO_DIGEST_BASE_URL",
                                                           DEFAULT_BASE_URL))
    arguments.add_argument("--relint", action="store_true",
                           help="применить текущие правила транслитерации к архиву")
    options = arguments.parse_args()

    if options.relint:
        for name, fixes, reordered in relint_archive(options.issues):
            listed = [f"«{w}» → «{r}» ×{n}" for w, r, n in fixes]
            if reordered:
                listed.append("блоки переставлены")
            print(f"поправлен {name}: {', '.join(listed)}")

    issues = load_issues(options.issues)
    if not issues:
        print(f"В {options.issues} нет ни одного выпуска — рендерить нечего.")
        return 1

    written = render_site(issues, options.out, options.base_url)
    print(f"выпусков в архиве: {len(issues)}")
    for path in written:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
