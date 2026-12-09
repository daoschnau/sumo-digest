"""Страницы борцов: кто получает страницу, как ищутся упоминания, адреса."""

from sumo_digest.names import Name
from sumo_digest.rikishi import collect, in_issue, slug

KOTOZAKURA = Name(kanji="琴桜", ru="Котодзакура", verified=True)
ONOSATO = Name(kanji="大の里", ru="Оносато", verified=True)
URA = Name(kanji="宇良", ru="Ура", verified=False)
STABLE = Name(kanji="伊勢ヶ濱部屋", ru="Исегахама-бея", verified=True)
KAGAYAKI = Name(kanji="輝", ru="Кагаяки", verified=True)
DICTIONARY = (KOTOZAKURA, ONOSATO, URA, STABLE, KAGAYAKI)


def issue(issue_date: str, *texts: str) -> dict:
    return {"issue_date": issue_date,
            "blocks": [{"subtitle": text, "body": "", "date": issue_date} for text in texts]}


ISSUES = [
    issue("2026-11-23", "Оносато обыграл Котодзакуру", "Исегахама-бея закрыла лагерь"),
    issue("2026-11-19", "Котодзакура вышел на 9-2", "Ура снялся с турнира"),
    issue("2026-11-16", "Ура вернулся", "Турнир 輝く: блестящий день"),
]


def test_slug_follows_the_usual_romanization():
    assert slug("Фуджинокава") == "fujinokawa"
    assert slug("Дайейшо") == "daieisho"
    assert slug("Котодзакура") == "kotozakura"
    assert slug("Вакатакакаге") == "wakatakakage"
    assert slug("Ёшинофуджи") == "yoshinofuji"


def test_declined_name_is_found():
    """«обыграл Котодзакуру» — тоже упоминание Котодзакуры."""
    found = {r.name.ru: r for r in collect(ISSUES, DICTIONARY)}
    assert len(found["Котодзакура"].mentions) == 2


def test_unverified_names_and_stables_get_no_page():
    """Неверное написание в адресе и заголовке страницы попадёт в выдачу."""
    found = {r.name.ru for r in collect(ISSUES, DICTIONARY)}
    assert "Ура" not in found
    assert "Исегахама-бея" not in found


def test_single_mention_is_not_a_page_and_kanji_alone_do_not_count():
    """Однознаковый 輝 совпадает с чем угодно; страница из одной строки — пустышка."""
    found = {r.name.ru for r in collect(ISSUES, DICTIONARY)}
    assert "Кагаяки" not in found
    assert "Оносато" not in found


def test_word_boundary_keeps_names_apart():
    issues = [issue("2026-11-23", "Котодзакурами любовались"),
              issue("2026-11-19", "Котодзакура выиграл")]
    assert collect(issues, (KOTOZAKURA,)) == []


def test_mentions_newest_first_and_issue_links_alphabetical():
    issues = ISSUES + [issue("2026-11-12", "Оносато вышел вперёд")]
    found = {r.name.ru: r for r in collect(issues, DICTIONARY)}
    dates = [m["issue_date"] for m in found["Котодзакура"].mentions]
    assert dates == sorted(dates, reverse=True)
    assert found["Котодзакура"].mentions[0]["anchor"] == "b1"
    listed = [r.name.ru for r in in_issue(ISSUES[0], list(found.values()))]
    assert listed == ["Котодзакура", "Оносато"]


def test_polivanov_spelling_matches_russian_wikipedia():
    """Борца ищут так, как пишет Википедия, а не так, как пишет спецификация."""
    from sumo_digest.rikishi import polivanov

    assert polivanov("Хошорю") == "Хосёрю"
    assert polivanov("Аонишики") == "Аонисики"
    assert polivanov("Фуджинокава") == "Фудзинокава"
    assert polivanov("Чураноуми") == "Тюраноуми"
    assert polivanov("Дайейшо") == "Дайэйсё"
    assert polivanov("Вакатакакаге") == "Вакатакакагэ"
    assert polivanov("Ёшинофуджи") == "Ёсинофудзи"
    assert polivanov("Оносато") == "Оносато"


def test_polivanov_variant_is_attached_only_when_it_differs():
    found = {r.name.ru: r for r in collect(ISSUES, DICTIONARY)}
    assert found["Котодзакура"].also == ""
    hoshoryu = Name(kanji="豊昇龍", ru="Хошорю", verified=True)
    issues = [issue("2026-11-23", "Хошорю вышел"), issue("2026-11-19", "Хошорю снялся")]
    assert collect(issues, (hoshoryu,))[0].also == "Хосёрю"
