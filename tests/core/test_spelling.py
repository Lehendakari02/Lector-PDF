"""Spelling: finding the words, picking the language, the person's own words."""

import sys

import pytest

from app.core import linux_spelling, mac_spelling, spelling, windows_spelling
from app.core.settings import Settings
from app.core.spelling import ENGLISH, SPANISH, Speller


class FakeChecker:
    def __init__(self, good: set[str], offers: dict[str, list[str]] | None = None) -> None:
        self.good = good
        self.offers = offers or {}
        self.asked: list[str] = []

    def check(self, word: str) -> bool:
        self.asked.append(word)
        return word.lower() in self.good

    def suggest(self, word: str) -> list[str]:
        return self.offers.get(word, [])


SPANISH_WORDS = {"el", "artículo", "de", "la", "constitución", "dice", "año", "que", "es"}
ENGLISH_WORDS = {"the", "bill", "of", "lading", "says", "that", "is", "year"}


@pytest.fixture
def speller(tmp_path):
    return Speller(
        {
            SPANISH: FakeChecker(SPANISH_WORDS, {"artculo": ["artículo", "artículo", "artícelo"]}),
            ENGLISH: FakeChecker(ENGLISH_WORDS),
        },
        dictionary=tmp_path / "datos" / "diccionario.txt",
    )


def test_words_skip_what_a_checker_should_not_judge():
    text = "El BOE dice 14 cosas: art. 14, www.boe.es, julen@correo.com, iPhone y a"
    found = [word for _s, _e, word in spelling.words(text)]
    assert found == ["El", "dice", "cosas", "art"]


def test_words_keep_accents_eñe_and_apostrophes():
    text = "Año, camión y don't"
    assert spelling.words(text) == [(0, 3, "Año"), (5, 11, "camión"), (14, 19, "don't")]


def test_mistakes_give_their_place(speller):
    text = "El artculo de la Constitución"
    assert speller.mistakes(text) == [(3, 10, "artculo")]


def test_automatic_language_is_the_one_that_accepts_more(speller):
    assert speller.language_for("The bill of lading says") == ENGLISH
    assert speller.language_for("El artículo de la Constitución") == SPANISH
    assert speller.language_for("") == SPANISH  # a tie goes to Spanish
    # English text in Spanish only: every word is marked.
    assert len(speller.mistakes("The bill of lading", spelling.SPANISH)) == 4
    assert speller.mistakes("The bill of lading") == []


def test_a_language_windows_lacks_is_never_used(tmp_path):
    only_spanish = Speller({SPANISH: FakeChecker(SPANISH_WORDS)}, tmp_path / "d.txt")
    assert only_spanish.language_for("The bill of lading") == SPANISH
    assert only_spanish.language_for("x", ENGLISH) is None
    assert only_spanish.mistakes("The bill", ENGLISH) == []
    nothing = Speller({}, tmp_path / "e.txt")
    assert not nothing.available
    assert nothing.mistakes("Cualquier cosa mal escrita") == []


def test_suggestions_without_repeats_or_the_word_itself(speller):
    assert speller.suggestions("artculo", SPANISH) == ["artículo", "artícelo"]
    assert speller.suggestions("xyz", ENGLISH) == []


def test_each_word_is_asked_once(speller):
    checker = speller._checkers[SPANISH]
    for _ in range(5):
        speller.mistakes("el artculo", SPANISH)
    assert checker.asked.count("artculo") == 1


def test_added_words_are_kept_in_a_file_of_their_own(speller, tmp_path):
    told = []
    speller.changed.append(lambda: told.append(True))
    assert speller.add("Lehendakari")
    assert told
    assert speller.mistakes("el Lehendakari", SPANISH) == []
    path = tmp_path / "datos" / "diccionario.txt"
    assert path.read_text(encoding="utf-8") == "Lehendakari\n"
    again = Speller({SPANISH: FakeChecker(SPANISH_WORDS)}, path)
    assert again.own_words() == ["Lehendakari"]
    assert again.is_correct("Lehendakari", SPANISH)
    assert again.remove("Lehendakari")
    assert not again.is_correct("Lehendakari", SPANISH)
    assert path.read_text(encoding="utf-8") == ""


def test_a_word_added_in_small_letters_also_counts_capitalised(speller):
    speller.add("consignataria")
    assert speller.is_correct("Consignataria", SPANISH)
    speller.add("Bilbao")
    assert not speller.is_correct("bilbao", SPANISH)


def test_ignored_words_last_until_closing(speller, tmp_path):
    speller.ignore("artculo")
    assert speller.mistakes("el artculo", SPANISH) == []
    assert not (tmp_path / "datos" / "diccionario.txt").exists()


def test_a_damaged_or_locked_dictionary_does_not_stop_anything(tmp_path):
    path = tmp_path / "diccionario.txt"
    path.write_bytes(b"\xff\xfe\x00bad")
    broken = Speller({SPANISH: FakeChecker(SPANISH_WORDS)}, path)
    assert broken.own_words() == []
    blocked = Speller({}, tmp_path / "a-file" / "diccionario.txt")
    (tmp_path / "a-file").write_text("not a folder")
    assert blocked.add("palabra") is False
    assert blocked.is_correct("palabra", SPANISH)


def test_a_checker_that_fails_marks_nothing(tmp_path):
    class Broken:
        def check(self, word):
            raise OSError("COM went away")

        def suggest(self, word):
            raise OSError("COM went away")

    speller = Speller({SPANISH: Broken()}, tmp_path / "d.txt")
    assert speller.mistakes("palabra rara", SPANISH) == []
    assert speller.suggestions("palabra", SPANISH) == []


def test_settings_default_to_on_and_automatic(tmp_path):
    settings = Settings(tmp_path / "ajustes.json")
    assert spelling.wanted(settings)
    assert spelling.language_choice(settings) == spelling.AUTOMATIC
    settings.set(spelling.ON_SETTING, False)
    settings.set(spelling.LANGUAGE_SETTING, "klingon")
    assert not spelling.wanted(settings)
    assert spelling.language_choice(settings) == spelling.AUTOMATIC


def test_word_at_finds_the_word_a_place_touches():
    text = "el artículo 14"
    assert spelling.word_at(text, 5) == (3, 11, "artículo")
    assert spelling.word_at(text, 11) == (3, 11, "artículo")
    assert spelling.word_at(text, 13) is None


# ---- the real checker of Windows ---------------------------------------------

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="the checker of Windows")


@windows_only
def test_windows_has_a_spell_checker():
    assert windows_spelling.is_available()
    tags = windows_spelling.supported_languages()
    print("Spell checkers of this Windows:", tags)
    assert tags


@windows_only
def test_windows_checks_and_suggests():
    languages = [lang for lang in spelling.LANGUAGES if windows_spelling.tag_for(lang)]
    if not languages:
        pytest.skip("this Windows has no Spanish nor English checker")
    language = languages[0]
    checker = windows_spelling.checker_for(language)
    assert checker is not None
    good, bad = ("artículo", "artculo") if language == SPANISH else ("article", "artcle")
    assert checker.check(good)
    assert not checker.check(bad)
    assert good in checker.suggest(bad)
    for _ in range(200):  # nothing leaks or breaks when asked many times
        checker.check(bad)


def test_outside_windows_there_is_no_checker_of_windows():
    if sys.platform == "win32":
        pytest.skip("on Windows there is one")
    assert not windows_spelling.is_available()


# ---- the real checker of the Mac (task 7.3b) ---------------------------------

mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="the checker of the Mac")


@mac_only
def test_the_mac_has_a_spell_checker():
    assert mac_spelling.is_available()
    codes = mac_spelling.supported_languages()
    print("Spell checkers of this Mac:", codes)
    assert mac_spelling.code_for(SPANISH) and mac_spelling.code_for("en")


@mac_only
def test_the_mac_checks_and_suggests():
    checker = mac_spelling.checker_for(SPANISH)
    assert checker is not None
    assert checker.check("artículo")
    assert checker.check("año")
    assert not checker.check("artculo")
    assert "artículo" in checker.suggest("artculo")
    english = mac_spelling.checker_for("en")
    assert english.check("article") and not english.check("artcle")
    for _ in range(200):  # nothing leaks or breaks when asked many times
        checker.check("artculo")


@mac_only
def test_the_program_uses_the_checker_of_the_mac():
    assert set(spelling.system_checkers()) == {SPANISH, "en"}


def test_on_linux_the_checkers_are_the_dictionaries_of_linux():
    if sys.platform in ("win32", "darwin"):
        pytest.skip("Windows and the Mac have their own")
    assert not mac_spelling.is_available()
    found = spelling.system_checkers()
    assert all(isinstance(c, linux_spelling.LinuxChecker) for c in found.values())
    assert bool(found) == bool(linux_spelling.tag_for(SPANISH) or linux_spelling.tag_for(ENGLISH))


# ---- the dictionaries of Linux (task 7.6) ----------------------------------------

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Enchant of Linux")


@linux_only
def test_linux_checks_and_suggests_with_its_dictionaries():
    if not linux_spelling.is_available():
        pytest.skip("this Linux has no Enchant (GitHub's installs it)")
    print("Dictionaries of this Linux:", linux_spelling.supported_languages())
    for language, good, bad in ((SPANISH, "artículo", "artiuclo"), (ENGLISH, "house", "hosue")):
        checker = linux_spelling.checker_for(language)
        if checker is None:
            continue
        assert checker.check(good)
        assert not checker.check(bad)
        assert checker.suggest(bad)
        assert len(checker.suggest(bad)) <= linux_spelling.MOST_SUGGESTIONS
        for _ in range(200):  # nothing leaks or breaks when asked many times
            checker.check(bad)
            checker.suggest(bad)


def test_the_dictionary_of_each_language_is_chosen(monkeypatch):
    found = ["de_DE", "en_GB", "en_US", "es_AR", "es_ES"]
    monkeypatch.setattr(linux_spelling, "supported_languages", lambda: found)
    assert linux_spelling.tag_for(SPANISH) == "es_ES"
    assert linux_spelling.tag_for(ENGLISH) == "en_US"
    found[:] = ["es_MX", "en_IE"]
    assert linux_spelling.tag_for(SPANISH) == "es_MX"
    assert linux_spelling.tag_for(ENGLISH) == "en_IE"
    found[:] = ["de_DE"]
    assert linux_spelling.tag_for(SPANISH) is None


def test_outside_linux_there_is_no_checker_of_linux():
    if sys.platform.startswith("linux"):
        pytest.skip("on Linux there may be one")
    assert not linux_spelling.is_available()
