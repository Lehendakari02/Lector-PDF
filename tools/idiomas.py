"""Keeps the catalogs of the languages up to date (task R.7).

    python tools/idiomas.py            # adds the new texts to every catalog
    python tools/idiomas.py --check    # only says what is missing (the tests use it)

It finds every text of the interface in the code: the Spanish of each
``self.tr("…")``, ``QCoreApplication.translate(context, "…")``,
``QT_TRANSLATE_NOOP(context, "…")`` and ``N_("…")``, and the names, help pages
and tips of ``app/ui/features.py`` and ``app/ui/help_topics.py``. Each catalog
(``app/recursos/idiomas/<code>.po``) keeps the translations it has, gets the new
texts without one, and loses the texts the program no longer has.

A catalog can be opened with Poedit or any other program for .po files.
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import i18n  # noqa: E402

CODE = ROOT / "app"
FOLDER = i18n.CATALOG_FOLDER
# Called with the text first, or a context and then the text.
_TEXT_FIRST = {"tr", "N_", "QT_TR_NOOP"}
_TEXT_SECOND = {"translate", "QT_TRANSLATE_NOOP"}
# The module-level ``translate(text)`` of features.py and help_topics.py.
_ONE_ARGUMENT_TRANSLATE = {"features.py", "help_topics.py"}

HEADER = {
    "es": None,
    "en": "English",
    "ca": "Català",
    "eu": "Euskara",
    "gl": "Galego",
}


def _name(function: ast.expr) -> str | None:
    if isinstance(function, ast.Attribute):
        return function.attr
    if isinstance(function, ast.Name):
        return function.id
    return None


def _constant(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def texts_in_code() -> dict[str, set[str]]:
    """{text: files where it is} for every text marked in the code."""
    found: dict[str, set[str]] = {}
    for path in sorted(CODE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        where = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = _name(node.func)
            text = None
            if name in _TEXT_FIRST:
                text = _constant(node.args[0])
            elif name in _TEXT_SECOND:
                if len(node.args) >= 2:
                    text = _constant(node.args[1])
                elif path.name in _ONE_ARGUMENT_TRANSLATE:
                    text = _constant(node.args[0])
            if text and text.strip():
                found.setdefault(text, set()).add(where)
    return found


def texts_of_features_and_help() -> dict[str, set[str]]:
    """The names, descriptions, words, help pages and tips (kept in tables)."""
    from app.ui import features, help_topics

    found: dict[str, set[str]] = {}

    def add(text: str, where: str) -> None:
        if text and text.strip():
            found.setdefault(text, set()).add(where)

    here = "app/ui/features.py"
    for mode in features.MODES:
        add(mode.value, here)
    for feature in features.FEATURES:
        for text in (feature.name, feature.description, feature.keywords, feature.short):
            add(text, here)
    for group in features.GROUPS.values():
        add(group.name, here)
        add(group.description, here)
    here = "app/ui/help_topics.py"
    for section in help_topics.SECTIONS:
        add(section, here)
    for item in help_topics.TOPICS:
        for text in (item.title, item.summary, item.keywords, item.more_keywords):
            add(text, here)
        for text in (*item.steps, *item.tips):
            add(text, here)
    for text, _topic in help_topics.TIPS:
        add(text, here)
    for text in help_topics.SCAN_TEXTS:  # on a Mac, the scan page is another
        add(text, here)
    return found


def all_texts() -> dict[str, set[str]]:
    found = texts_in_code()
    for text, places in texts_of_features_and_help().items():
        found.setdefault(text, set()).update(places)
    return found


# Shown at the top of a catalog that is not offered in Ajustes yet: a person who
# speaks the language has to read it first (CLAUDE.md, section 8).
DRAFT_NOTE = (
    "# Borrador: traducción sin revisar. El programa no ofrece este idioma hasta que"
    " lo revise alguien que lo hable."
)


def _header(code: str) -> dict:
    comments = [f"# Papiro PDF: {HEADER.get(code) or code}"]
    if code not in i18n.LANGUAGES:
        comments.append(DRAFT_NOTE)
    return {
        "comments": comments,
        "fuzzy": False,
        "msgid": "",
        "msgstr": (
            f"Content-Type: text/plain; charset=UTF-8\nLanguage: {code}\nX-Source-Language: es\n"
        ),
    }


def updated_catalog(code: str, texts: dict[str, set[str]]) -> tuple[str, list[str], list[str]]:
    """The new contents of a catalog; the texts added and the texts dropped."""
    path = i18n.catalog_path(code, FOLDER)
    old = i18n.parse_po(path.read_text(encoding="utf-8")) if path.exists() else []
    known = {entry["msgid"]: entry for entry in old if entry["msgid"] and not entry.get("msgctxt")}
    with_context = [entry for entry in old if entry.get("msgctxt")]
    entries = [_header(code)]
    added = []
    for text in sorted(texts, key=lambda item: (item.casefold(), item)):
        before = known.get(text)
        comments = [f"#: {place}" for place in sorted(texts[text])]
        extra = [c for c in (before or {}).get("comments", []) if c.startswith(("# ", "#."))]
        entries.append(
            {
                "comments": extra + comments,
                "fuzzy": bool(before and before["fuzzy"]),
                "msgid": text,
                "msgstr": before["msgstr"] if before else "",
            }
        )
        if before is None:
            added.append(text)
    entries.extend(entry for entry in with_context if entry["msgid"] in texts)
    dropped = [text for text in known if text not in texts]
    return i18n.write_po(entries), added, dropped


def missing(code: str, texts: dict[str, set[str]] | None = None) -> list[str]:
    """The texts of the program without a translation in catalog ``code``."""
    texts = all_texts() if texts is None else texts
    path = i18n.catalog_path(code, FOLDER)
    catalog = i18n.read_po(path.read_text(encoding="utf-8")) if path.exists() else {}
    return [text for text in texts if text not in catalog]


def main(arguments: list[str]) -> int:
    texts = all_texts()
    check = "--check" in arguments
    codes = [code for code in HEADER if code != i18n.SOURCE]
    codes = [code for code in codes if i18n.catalog_path(code, FOLDER).exists() or code == "en"]
    problems = 0
    for code in codes:
        contents, added, dropped = updated_catalog(code, texts)
        lacking = missing(code, texts)
        print(
            f"{code}: {len(texts)} texts, {len(lacking)} without translation, "
            f"{len(added)} new, {len(dropped)} no longer used"
        )
        if check:
            problems += len(added) + len(dropped)
        else:
            FOLDER.mkdir(parents=True, exist_ok=True)
            i18n.catalog_path(code, FOLDER).write_text(contents, encoding="utf-8", newline="\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
