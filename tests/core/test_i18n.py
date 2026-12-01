"""The language of the interface without Qt: catalogs and choosing (task R.7)."""

from app.core import i18n


def test_po_files_are_read_and_written_back():
    entries = [
        {"comments": ["#: app/ui/a.py"], "fuzzy": False, "msgid": "Abrir", "msgstr": "Open"},
        {
            "comments": [],
            "fuzzy": False,
            "msgid": 'Línea 1\n«dos» "tres"',
            "msgstr": 'Line 1\n“two” "three"',
        },
        {"comments": [], "fuzzy": True, "msgid": "Guardar", "msgstr": "Keep"},
        {"comments": [], "fuzzy": False, "msgid": "Sin traducir", "msgstr": ""},
    ]
    text = i18n.write_po(entries)
    assert [entry["msgid"] for entry in i18n.parse_po(text)] == [e["msgid"] for e in entries]
    # Fuzzy (not confirmed) and empty translations are left out.
    assert i18n.read_po(text) == {"Abrir": "Open", 'Línea 1\n«dos» "tres"': 'Line 1\n“two” "three"'}


def test_a_long_text_split_over_lines_is_joined():
    text = 'msgid ""\n"Una frase "\n"larga"\nmsgstr ""\n"A long "\n"sentence"\n'
    assert i18n.read_po(text) == {"Una frase larga": "A long sentence"}


def test_the_language_of_windows_is_used_if_the_program_has_it():
    assert i18n.choose(i18n.SYSTEM, ["es-ES", "en-US"]) == "es"
    assert i18n.choose(i18n.SYSTEM, ["en-GB"]) == "en"
    assert i18n.choose(None, ["es_MX"]) == "es"
    # A language the program does not have yet: English, the most understood.
    assert i18n.choose(i18n.SYSTEM, ["fr-FR", "de-DE"]) == "en"
    assert i18n.choose(i18n.SYSTEM, ["fr-FR", "es-ES"]) == "es"
    # What the user chose in Ajustes wins.
    assert i18n.choose("es", ["en-US"]) == "es"
    assert i18n.choose("xx", ["en-US"]) == "en"


def test_texts_are_translated_once_a_language_is_used(tmp_path):
    (tmp_path / "en.po").write_text(
        'msgid "Abrir"\nmsgstr "Open"\n\nmsgctxt "Menu"\nmsgid "Ver"\nmsgstr "View"\n',
        encoding="utf-8",
    )
    try:
        assert i18n.use("en", tmp_path)
        assert i18n.language() == "en"
        assert i18n.tr("Abrir") == "Open"
        assert i18n.tr("Ver", "Menu") == "View"
        assert i18n.tr("Ver") == "Ver"  # only with its context
        assert i18n.tr("No está") == "No está"  # untranslated: shown in Spanish
        # A missing catalog leaves the interface in Spanish.
        assert not i18n.use("ca", tmp_path)
        assert i18n.language() == "es"
        assert i18n.tr("Abrir") == "Abrir"
    finally:
        i18n.use(i18n.SOURCE)


def test_every_published_language_has_its_catalog():
    for code in i18n.LANGUAGES:
        if code != i18n.SOURCE:
            assert i18n.catalog_path(code).exists(), code
