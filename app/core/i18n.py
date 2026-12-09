"""The language of the interface (task R.7).

The program is written in Spanish: every text of the interface is in Spanish in
the code, and a catalog per language (``app/recursos/idiomas/<code>.po``, the
usual format of translators: Poedit, Weblate…) gives each Spanish text in that
language. A text the catalog does not have is shown in Spanish, so a catalog
that is not complete never leaves a button without a name.

The interface asks for its texts through Qt (``self.tr``); this module is the
part without Qt, so the PDF logic can use it too (``tr`` for the few words it
writes itself, such as the name of a copy or the words of a report).

The language is chosen in Ajustes → General; by default, the one of Windows:
Spanish if Windows is in Spanish, the language of Windows if the program has
it, and English otherwise.
"""

import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

SETTING = "idioma"
SYSTEM = "sistema"  # the setting's value for "the language of Windows"
SOURCE = "es"  # the language the program is written in
FALLBACK = "en"  # for a Windows in a language the program does not have

# The languages the interface can be in, with their names in their own
# language (as a language is always offered). Catalan, Basque and Galician:
# offered since 06/12/2026 (Julen's decision; no native review).
LANGUAGES: dict[str, str] = {
    "es": "Español",
    "en": "English",
    "ca": "Català",
    "eu": "Euskara",
    "gl": "Galego",
}

# In the source tree or in the packaged program (as the OCR language files).
CATALOG_FOLDER = (
    Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    / "app"
    / "recursos"
    / "idiomas"
)
CONTEXT_SEPARATOR = "\x04"  # between a context and its text, as gettext does
# Tells the helper processes (the one that draws the pages, text recognition…)
# the language of the window that started them.
ENVIRONMENT = "PAPIRO_PDF_IDIOMA"

_catalog: dict[str, str] = {}
_language = SOURCE
_chosen = False


def N_(text: str) -> str:  # noqa: N802 - the usual name of this mark
    """Mark a text to be translated later, where it is shown (with ``tr``).

    For texts kept in tables (the names of a list, the reasons of an error):
    the mark lets ``tools/idiomas.py`` find them, and changes nothing.
    """
    return text


def tr(text: str, context: str = "") -> str:
    """``text`` in the language of the interface (as it is, if not translated)."""
    return mac_keys(_translated(text, context)) if MAC_KEYS else _translated(text, context)


def _translated(text: str, context: str) -> str:
    if not _chosen and os.environ.get(ENVIRONMENT, SOURCE) != SOURCE:
        use(os.environ[ENVIRONMENT])  # a helper process: the window's language
    if not _catalog or not text:
        return text
    if context:
        found = _catalog.get(f"{context}{CONTEXT_SEPARATOR}{text}")
        if found:
            return found
    return _catalog.get(text) or text


# ---- the keys of a Mac (task 7.7) ---------------------------------------------

# A Mac writes its keys with symbols (⌘S, ⇧⌘S) and its Command key does what
# Ctrl does in Windows (Qt calls it «Ctrl» too). The texts keep the keys of
# Windows; on a Mac they are shown its way, in every language.
MAC_KEYS = sys.platform == "darwin"
_SHIFT_WORDS = ("Mayús", "Shift", "Maj", "Maius", "Maiús")
_MAC_SYMBOLS = {"Meta": "⌃", "Alt": "⌥", **dict.fromkeys(_SHIFT_WORDS, "⇧"), "Ctrl": "⌘"}
_MAC_ORDER = "⌃⌥⇧⌘"  # the order Apple writes them in
_MODIFIER = "|".join(_MAC_SYMBOLS)
_COMBINATION = re.compile(rf"(?<![\w+])((?:(?:{_MODIFIER})\+)+)(\+|[^\s+),.;:»”]+)")
_LONE_MODIFIER = re.compile(rf"\b({_MODIFIER})\b")
_HELP_KEY = re.compile(r"(?<![\w+])F1\b")


def _mac_combination(match: re.Match) -> str:
    modifiers, key = match.group(1).split("+")[:-1], match.group(2)
    if key == "Tab":
        # Ctrl+Tab moves between tabs: on a Mac it is the Control key (⌃Tab),
        # as in Safari; Command+Tab belongs to the Mac.
        modifiers = ["Meta" if name == "Ctrl" else name for name in modifiers]
    symbols = sorted({_MAC_SYMBOLS[name] for name in modifiers}, key=_MAC_ORDER.index)
    # A word after the keys («rueda», «clic») goes apart: «⌘ rueda».
    gap = " " if len(key) > 1 and key[0].islower() else ""
    return "".join(symbols) + gap + key


def mac_keys(text: str) -> str:
    """``text`` with its keys written as a Mac writes them: «Ctrl+Mayús+S» is
    «⇧⌘S», «Ctrl+Tab» is «⌃Tab», a lone «Ctrl» is «⌘» and the help, «F1», is
    «⌘?» (F1 works too, but a Mac keyboard needs fn for it)."""
    text = _HELP_KEY.sub("⌘?", text)
    if "+" not in text and not _LONE_MODIFIER.search(text):
        return text
    text = _COMBINATION.sub(_mac_combination, text)
    return _LONE_MODIFIER.sub(lambda match: _MAC_SYMBOLS[match.group(1)], text)


def language() -> str:
    """The code of the language in use ("es", "en"…)."""
    return _language


def choose(wanted: object, system_languages: Iterable[str]) -> str:
    """The language to use, from the setting and the languages of Windows.

    ``wanted`` is the setting (a code, or ``SYSTEM``); ``system_languages`` are
    the languages of Windows in order of preference ("en-GB", "es-ES"…).
    """
    if isinstance(wanted, str) and wanted in LANGUAGES:
        return wanted
    for name in system_languages:
        code = re.split(r"[-_]", name.strip().lower())[0]
        if code in LANGUAGES:
            return code
    return FALLBACK


def catalog_path(code: str, folder: Path | None = None) -> Path:
    return (folder or CATALOG_FOLDER) / f"{code}.po"


def use(code: str, folder: Path | None = None) -> bool:
    """Use the language ``code`` from now on. False if its catalog is missing
    or empty: the interface then stays in Spanish."""
    global _catalog, _language, _chosen
    _chosen = True
    if code == SOURCE:
        _catalog, _language = {}, SOURCE
        return True
    try:
        catalog = read_po(catalog_path(code, folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        catalog = {}
    if not catalog:
        _catalog, _language = {}, SOURCE
        return False
    _catalog, _language = catalog, code
    return True


# ---- the .po format ----------------------------------------------------------

_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "r": "\r"}


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        raise ValueError(f"not a quoted text: {text[:40]}")
    body = text[1:-1]
    return re.sub(r"\\(.)", lambda match: _ESCAPES.get(match.group(1), match.group(1)), body)


def _quote(text: str) -> str:
    return (
        '"'
        + (text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t"))
        + '"'
    )


def read_po(text: str) -> dict[str, str]:
    """The translations of a .po file: {text (or context + text): translation}.

    Entries without a translation, and those marked "fuzzy" (a guess the
    translator has not confirmed), are left out.
    """
    entries = parse_po(text)
    return {
        key(entry["msgid"], entry.get("msgctxt", "")): entry["msgstr"]
        for entry in entries
        if entry["msgid"] and entry.get("msgstr") and not entry["fuzzy"]
    }


def key(text: str, context: str = "") -> str:
    return f"{context}{CONTEXT_SEPARATOR}{text}" if context else text


def parse_po(text: str) -> list[dict]:
    """Every entry of a .po file, with its comments, in order."""
    entries: list[dict] = []
    current: dict = {"comments": [], "fuzzy": False}
    field = None

    def finish() -> None:
        nonlocal current, field
        if "msgid" in current:
            current.setdefault("msgstr", "")
            entries.append(current)
        current, field = {"comments": [], "fuzzy": False}, None

    for line in text.splitlines():
        line = line.strip()
        if not line:
            if "msgid" in current:
                finish()
            continue
        if line.startswith("#"):
            if "msgid" in current:
                finish()
            if line.startswith("#,") and "fuzzy" in line:
                current["fuzzy"] = True
            current["comments"].append(line)
            continue
        if line.startswith('"'):
            if field is None:
                raise ValueError(f"a text without its name: {line[:40]}")
            current[field] += _unquote(line)
            continue
        name, _, rest = line.partition(" ")
        if name not in ("msgctxt", "msgid", "msgstr"):
            raise ValueError(f"unknown line: {line[:40]}")
        if name in ("msgctxt", "msgid") and "msgstr" in current:
            finish()
        field = name
        current[field] = _unquote(rest)
    finish()
    return entries


def write_po(entries: list[dict]) -> str:
    """A .po file with ``entries`` (as ``parse_po`` gives them)."""
    blocks = []
    for entry in entries:
        lines = list(entry.get("comments", []))
        if entry.get("fuzzy") and not any(c.startswith("#,") for c in lines):
            lines.append("#, fuzzy")
        if entry.get("msgctxt"):
            lines.append(f"msgctxt {_quote(entry['msgctxt'])}")
        lines.append(f"msgid {_quote(entry['msgid'])}")
        lines.append(f"msgstr {_quote(entry.get('msgstr', ''))}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"
