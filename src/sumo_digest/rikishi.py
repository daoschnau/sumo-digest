"""Страницы борцов: все упоминания борца в архиве на одной странице.

Зачем. Выпуск живёт неделю и тонет в архиве, а борца ищут годами: «Оносато
новости», «Аонишики травма». Страница борца собирает его блоки из всех выпусков
и со временем только растёт.

Кто получает страницу. Только борцы со сверенным написанием (`verified: true`
в data/names.json): имя стоит в заголовке страницы и в её адресе, и неверная
транслитерация там — уже не знак «?» в абзаце, а то, что попадёт в выдачу.
Сверил владелец имя — страница появится при следующей сборке сама.
И только с двумя упоминаниями и больше: страница из одной строки — пустышка.

Как ищется упоминание. По русскому написанию с границами слова. Иероглифы
не используются: модель всегда пишет имя по-русски, а иероглифы в словаре
бывают из одного знака (輝 — Кагаяки) и совпадают с чужими именами.
Имена на -а/-я склоняются («обыграл Котодзакуру»), поэтому для них
допускаются падежные окончания; остальные японские имена в русском тексте
не склоняются.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .names import Name, names

MIN_MENTIONS = 2

CYRILLIC = "А-Яа-яЁё"

# Латиница для адреса страницы — обратная к русской записи японских имён,
# поэтому адрес совпадает с привычной романизацией: «Фуджинокава» → fujinokawa,
# «Дайейшо» → daieisho. Строится из русского написания, а не из romaji:
# romaji в словаре заполнен у меньшинства имён, и адрес менялся бы в тот день,
# когда его впишут. Русское написание сверено — оно и стабильно.
DIGRAPHS = (("дж", "j"), ("дз", "z"), ("ей", "ei"), ("ай", "ai"), ("ой", "oi"),
            ("уй", "ui"), ("ий", "ii"))
TRANSLIT = dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ["a", "b", "w", "g", "d", "e", "yo", "j", "z", "i", "i", "k", "l", "m", "n",
     "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sh", "", "y", "",
     "e", "yu", "ya"], strict=True))


def slug(ru: str) -> str:
    """«Хошорю» → «hoshoryu», «Ёшинофуджи» → «yoshinofuji»."""
    text = ru.casefold()
    for pair, latin in DIGRAPHS:
        text = text.replace(pair, latin)
    latin = "".join(TRANSLIT.get(char, char) for char in text)
    return re.sub(r"[^a-z0-9]+", "-", latin).strip("-")


# Поливанов — то, как японские имена пишут русская Википедия, спортивные сайты
# и фанаты: «Хосёрю», «Аонисики», «Кирисима». Сайт пишет по своей системе
# (спецификация, §3), и в текст выпусков поливановское написание не идёт. Но
# ищут борца именно так, поэтому страница борца называет и этот вариант:
# в заголовке, в описании и в разметке. Правила — механическая перекодировка
# слогов, а не словарь: порядок важен, длинные сочетания раньше коротких.
POLIVANOV = (
    ("джо", "дзё"), ("джу", "дзю"), ("джа", "дзя"), ("дж", "дз"),
    ("шо", "сё"), ("шу", "сю"), ("ша", "ся"), ("ше", "сэ"), ("ши", "си"),
    ("чо", "тё"), ("чу", "тю"), ("ча", "тя"), ("че", "тэ"), ("чи", "ти"),
)
CONSONANTS = "бвгдзклмнпрстфхц"


def polivanov(ru: str) -> str:
    """«Хошорю» → «Хосёрю», «Вакатакакаге» → «Вакатакакагэ», «Фуджи» → «Фудзи»."""
    text = ru.casefold()
    for wrong, right in POLIVANOV:
        text = text.replace(wrong, right)
    # «е» после согласной у Поливанова — «э»: Набатамэ, Тэрунофудзи, Дайэйсё.
    text = re.sub(rf"(?<=[{CONSONANTS}аоуэиыйе])е", "э", text)
    return "-".join(part[:1].upper() + part[1:] for part in text.split("-"))


def pattern(name: Name) -> re.Pattern:
    """Русское написание с границами слова; для имён на -а/-я — с падежами."""
    ru = name.ru
    if ru[-1] in "ая":
        body = re.escape(ru[:-1]) + "(?:а|я|ы|и|е|у|ю|ой|ей|ою|ею)"
    else:
        body = re.escape(ru)
    return re.compile(rf"(?<![{CYRILLIC}]){body}(?![{CYRILLIC}])")


@dataclass
class Rikishi:
    name: Name
    slug: str
    also: str = ""  # поливановское написание, если оно отличается
    mentions: list[dict] = field(default_factory=list)


def eligible(dictionary: tuple[Name, ...] | None = None) -> list[Name]:
    """Сверенные борцы, по одному на русское написание.

    В словаре у одного борца бывает два ключа (старое и новое написание
    сикона иероглифами), а в разделе rikishi попадаются названия бея —
    «Исегахама-бея» борцом не является.
    """
    seen: dict[str, Name] = {}
    for name in dictionary if dictionary is not None else names():
        if name.role != "rikishi" or not name.verified or name.ru.endswith("-бея"):
            continue
        seen.setdefault(name.ru, name)
    return list(seen.values())


def collect(issues: list[dict], dictionary: tuple[Name, ...] | None = None) -> list[Rikishi]:
    """Борцы с упоминаниями, от самых частых. issues — от новых к старым."""
    all_names = tuple(dictionary if dictionary is not None else names())

    found: list[Rikishi] = []
    for name in eligible(all_names):
        match = pattern(name)
        alternative = polivanov(name.ru)
        rikishi = Rikishi(name=name, slug=slug(name.ru),
                          also=alternative if alternative != name.ru else "")
        for issue in issues:
            for position, block in enumerate(issue.get("blocks", []), start=1):
                text = f"{block.get('subtitle', '')}\n{block.get('body', '')}"
                if match.search(text):
                    rikishi.mentions.append({
                        "issue_date": issue["issue_date"],
                        "anchor": f"b{position}",
                        "date": block.get("date") or issue["issue_date"],
                        "subtitle": block.get("subtitle", ""),
                    })
        # Новые сверху по дате события: внутри выпуска блоки стоят по значимости,
        # а на странице борца читают хронику.
        rikishi.mentions.sort(key=lambda m: (m["date"], m["issue_date"]), reverse=True)
        if len(rikishi.mentions) >= MIN_MENTIONS:
            found.append(rikishi)
    found.sort(key=lambda r: (-len(r.mentions), alphabetical(r)))
    return found


def alphabetical(rikishi: Rikishi) -> str:
    """Ключ сортировки по алфавиту: в Юникоде «Ё» стоит раньше «А»."""
    return rikishi.name.ru.casefold().replace("ё", "е")


def in_issue(issue: dict, wrestlers: list[Rikishi]) -> list[Rikishi]:
    """Борцы со страницами, упомянутые в этом выпуске, — для ссылок внизу выпуска."""
    return sorted((r for r in wrestlers
                   if any(m["issue_date"] == issue["issue_date"] for m in r.mentions)),
                  key=alphabetical)
