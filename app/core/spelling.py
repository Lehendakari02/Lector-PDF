"""Spelling: which words of a text are badly written, and what to put instead.

The words are checked by the spell checker of the system (on Windows, the one
Word and Edge use, see ``windows_spelling``; on a Mac, the one of Pages and
Mail, see ``mac_spelling``; on Linux, the dictionaries of LibreOffice through
Enchant, see ``linux_spelling``), which works without internet and
already knows the words the person added to it there. This module does the
rest, the same everywhere:

- It finds the words of a text and leaves out what a checker should not judge:
  single letters, abbreviations in capitals (BOE, DNI), names with capitals
  inside (iPhone), and anything with digits, an at sign or a web address.
- It picks the language of each text: with the automatic choice, the one of
  Spanish and English that accepts more of its words (Spanish when they tie).
- It keeps the person's own words in a small file of the program's data
  folder (``diccionario.txt``, one per line), never in Windows: the portable
  version leaves nothing behind on the computer of work.
- It remembers what was asked, so that checking while typing is instant.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from app.core import disk
from app.core.paths import data_dir
from app.core.settings import Settings

SPANISH = "es"
ENGLISH = "en"
AUTOMATIC = "auto"
LANGUAGES = (SPANISH, ENGLISH)

ON_SETTING = "ortografia"
LANGUAGE_SETTING = "ortografia_idioma"
DICTIONARY_FILE_NAME = "diccionario.txt"

MAX_SUGGESTIONS = 6
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
# A piece between spaces with one of these is an address, a file or a code.
_NOT_WORDS = re.compile(r"[\d@/\\_]|www\.|\.(?:com|es|org|net|pdf)\b", re.IGNORECASE)


def wanted(settings: Settings) -> bool:
    """Mark the mistakes while writing (on unless the person turned it off)."""
    return settings.get(ON_SETTING, True) is not False


def language_choice(settings: Settings) -> str:
    choice = settings.get(LANGUAGE_SETTING, AUTOMATIC)
    return choice if choice in (AUTOMATIC, *LANGUAGES) else AUTOMATIC


class Checker(Protocol):
    """The spell checker of one language."""

    def check(self, word: str) -> bool: ...

    def suggest(self, word: str) -> list[str]: ...


def words(text: str) -> list[tuple[int, int, str]]:
    """The words of ``text`` worth checking, as (start, end, word)."""
    found: list[tuple[int, int, str]] = []
    for piece in re.finditer(r"\S+", text):
        if _NOT_WORDS.search(piece.group()):
            continue
        for match in _WORD.finditer(piece.group()):
            word = match.group()
            if not worth_checking(word):
                continue
            start = piece.start() + match.start()
            found.append((start, start + len(word), word))
    return found


def worth_checking(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    if len(letters) < 2:
        return False
    if all(c.isupper() for c in letters):
        return False  # BOE, DNI, IRPF…
    return not any(c.isupper() for c in letters[1:])  # iPhone, McDonald, LexNET


def word_at(text: str, place: int) -> tuple[int, int, str] | None:
    """The word of ``text`` that ``place`` touches, checked or not."""
    for match in _WORD.finditer(text):
        if match.start() <= place <= match.end():
            return match.start(), match.end(), match.group()
    return None


class Speller:
    """The checkers of each language, the person's words and what was asked."""

    def __init__(
        self,
        checkers: dict[str, Checker] | None = None,
        dictionary: Path | None = None,
    ) -> None:
        self._checkers = dict(checkers or {})
        self.dictionary_path = (
            dictionary if dictionary is not None else data_dir() / DICTIONARY_FILE_NAME
        )
        self._own = self._read_dictionary()
        self._ignored: set[str] = set()
        self._known: dict[str, dict[str, bool]] = {lang: {} for lang in LANGUAGES}
        self.changed: list[Callable[[], None]] = []  # told when a word is added

    # ---- what there is ------------------------------------------------------

    def languages(self) -> list[str]:
        return [lang for lang in LANGUAGES if lang in self._checkers]

    def has(self, language: str) -> bool:
        return language in self._checkers

    @property
    def available(self) -> bool:
        return bool(self._checkers)

    # ---- checking -----------------------------------------------------------

    def is_correct(self, word: str, language: str) -> bool:
        if word in self._ignored or word in self._own or word.lower() in self._own:
            return True
        checker = self._checkers.get(language)
        if checker is None:
            return True
        known = self._known[language]
        if word not in known:
            try:
                known[word] = bool(checker.check(word))
            except Exception:  # noqa: BLE001 - a checker that fails says nothing
                known[word] = True
        return known[word]

    def language_for(self, text: str, choice: str = AUTOMATIC) -> str | None:
        """The language to check ``text`` with, or None if there is none."""
        if choice in LANGUAGES:
            return choice if choice in self._checkers else None
        present = self.languages()
        if len(present) < 2:
            return present[0] if present else None
        found = [word for _start, _end, word in words(text)]
        if not found:
            return SPANISH
        wrong = {lang: sum(not self.is_correct(w, lang) for w in found) for lang in present}
        return ENGLISH if wrong[ENGLISH] < wrong[SPANISH] else SPANISH

    def mistakes(
        self, text: str, choice: str = AUTOMATIC, language: str | None = None
    ) -> list[tuple[int, int, str]]:
        """The badly written words of ``text``, as (start, end, word).

        ``language`` forces one (a paragraph of a longer text uses the language
        of the whole text); otherwise it is picked with ``choice``.
        """
        if language is None:
            language = self.language_for(text, choice)
        if language is None:
            return []
        return [item for item in words(text) if not self.is_correct(item[2], language)]

    def suggestions(self, word: str, language: str) -> list[str]:
        checker = self._checkers.get(language)
        if checker is None:
            return []
        try:
            offered = checker.suggest(word)
        except Exception:  # noqa: BLE001
            return []
        unique: list[str] = []
        for item in offered:
            if item and item != word and item not in unique:
                unique.append(item)
        return unique[:MAX_SUGGESTIONS]

    # ---- the person's words -------------------------------------------------

    def ignore(self, word: str) -> None:
        """Accept ``word`` until the program closes."""
        self._ignored.add(word)
        self._tell()

    def add(self, word: str) -> bool:
        """Keep ``word`` as right for good. False if the file could not be written."""
        self._own.add(word)
        written = self._write_dictionary()
        self._tell()
        return written

    def own_words(self) -> list[str]:
        return sorted(self._own, key=str.casefold)

    def remove(self, word: str) -> bool:
        self._own.discard(word)
        written = self._write_dictionary()
        self._tell()
        return written

    def _tell(self) -> None:
        for listener in list(self.changed):
            listener()

    def _read_dictionary(self) -> set[str]:
        try:
            text = self.dictionary_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return set()
        return {line.strip() for line in text.splitlines() if line.strip()}

    def _write_dictionary(self) -> bool:
        """Safe writing: the whole file next to the old one, then swapped in."""
        path = self.dictionary_path
        temporary = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "w", encoding="utf-8", newline="\n") as file:
                file.write("".join(f"{word}\n" for word in self.own_words()))
                file.flush()
                disk.flush(file.fileno())
            os.replace(temporary, path)
        except OSError:
            with contextlib.suppress(OSError):
                temporary.unlink()
            return False
        return True


_speller: Speller | None = None


def speller() -> Speller:
    """The one of the program, with the checkers of the system (made once)."""
    global _speller
    if _speller is None:
        _speller = Speller(system_checkers())
    return _speller


def system_checkers() -> dict[str, Checker]:
    """The checkers the system has for Spanish and English: the one of Windows,
    the one of the Mac or the dictionaries of Linux."""
    from app.core import linux_spelling, mac_spelling, windows_spelling

    bridges = (windows_spelling, mac_spelling, linux_spelling)
    bridge = next((b for b in bridges if b.is_available()), None)
    if bridge is None:
        return {}
    found: dict[str, Checker] = {}
    for language in LANGUAGES:
        checker = bridge.checker_for(language)
        if checker is not None:
            found[language] = checker
    return found
