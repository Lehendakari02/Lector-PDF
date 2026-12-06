"""The interface in English (task R.7): every text has its translation, and the
window really comes out in English."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from app.core import i18n
from app.ui import features, help_topics, language
from app.ui.language import _CatalogTranslator

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("idiomas", ROOT / "tools" / "idiomas.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("idiomas", module)
    spec.loader.exec_module(module)
    return module


# Texts that show braces literally (an example of a mark the user writes).
_LITERAL_BRACES = (
    "{Nombre}",
    "{direccion}",
    "{Dirección}",
    "{, hacia la izquierda }",
    "{Name}",
    "{Address}",
    "{, to the left }",
    "{Nom}",
    "{Adreça}",
    "{Izena}",
    "{Helbidea}",
    "{Nome}",
    "{Enderezo}",
)

# Every catalog in the folder: the published languages and the drafts that
# wait for a review (Catalan, Basque, Galician) are checked alike.
_CATALOGS = sorted(
    path.stem for path in i18n.CATALOG_FOLDER.glob("*.po") if path.stem != i18n.SOURCE
)


def _placeholders(text: str) -> list[str]:
    for literal in _LITERAL_BRACES:
        text = text.replace(literal, "")
    return sorted(re.findall(r"\{\w*\}|%\d|</?[a-z][a-z0-9]*[^<>]*>", text))


def _mnemonics(text: str) -> int:
    return len(re.findall(r"&(?=\w)", text.replace("&&", "")))


@pytest.fixture(scope="module")
def texts():
    return _tool().all_texts()


@pytest.mark.parametrize("code", _CATALOGS)
def test_the_catalog_is_up_to_date_and_complete(code, texts):
    """A new text of the interface needs its translation: run
    ``python tools/idiomas.py`` and translate what it adds."""
    tool = _tool()
    _contents, added, dropped = tool.updated_catalog(code, texts)
    assert not added, f"not in {code}.po yet (run tools/idiomas.py): {added[:5]}"
    assert not dropped, f"no longer used, still in {code}.po: {dropped[:5]}"
    assert tool.missing(code, texts) == []


@pytest.mark.parametrize("code", _CATALOGS)
def test_translations_keep_the_numbers_marks_and_keys(code):
    catalog = i18n.read_po(i18n.catalog_path(code).read_text(encoding="utf-8"))
    for source, done in catalog.items():
        assert _placeholders(source) == _placeholders(done), source
        assert _mnemonics(source) == _mnemonics(done), source
        assert source.count("\n") == done.count("\n"), source
        assert source.startswith(" ") == done.startswith(" "), source
        assert source.endswith(" ") == done.endswith(" "), source


@pytest.fixture
def english(qt_app):
    translator = _CatalogTranslator(qt_app)
    i18n.use("en")
    qt_app.installTranslator(translator)
    yield
    qt_app.removeTranslator(translator)
    i18n.use(i18n.SOURCE)


def _visible_texts(widget: QWidget) -> list[str]:
    found = []
    for child in [widget, *widget.findChildren(QWidget)]:
        if isinstance(child, (QAbstractButton, QLabel)) and child.text():
            found.append(child.text())
        if child.toolTip():
            found.append(child.toolTip())
        found.extend(action.text() for action in child.actions() if action.text())
    return found


def test_the_window_comes_out_in_english(english, settings):
    from app.ui.main_window import MainWindow

    window = MainWindow(settings)
    try:
        catalog = i18n.read_po(i18n.catalog_path("en").read_text(encoding="utf-8"))
        spanish = {source for source, done in catalog.items() if source != done}
        untranslated = [text for text in _visible_texts(window) if text in spanish]
        assert untranslated == []
        assert features.translate(features.Mode.STUDY.value) == "Annotate"
    finally:
        window.unsaved_answer = "discard"
        window.close()
        window.deleteLater()


def test_the_help_and_the_finder_answer_in_english(english):
    found = [item.id for item in help_topics.search_topics("join")]
    assert "merge" in found
    assert [feature.id for feature in features.search_features("sign")]
    page = help_topics.topic("ocr")
    assert all(not step.startswith("Pulsa") for step in help_topics.steps_of(page))


def test_in_spanish_nothing_changes(qt_app):
    assert QApplication.translate("Features", "Anotar") == "Anotar"
    assert i18n.tr("Abrir") == "Abrir"


def test_a_draft_is_not_offered_and_an_offered_language_is_not_a_draft():
    """Catalan, Basque and Galician wait for someone who speaks them: their
    catalog says so at the top and Ajustes does not offer them."""
    tool = _tool()
    assert {"ca", "eu", "gl"} <= set(_CATALOGS)
    for code in _CATALOGS:
        draft = tool.DRAFT_NOTE in i18n.catalog_path(code).read_text(encoding="utf-8")
        assert draft == (code not in i18n.LANGUAGES), code


@pytest.mark.parametrize("code", [code for code in i18n.LANGUAGES if code != "en"])
def test_qt_buttons_come_out_in_every_language(qt_app, code):
    """Sí/No/Cancelar of Qt's own windows: from Qt's translation, or, for the
    languages Qt does not translate (Galician, Basque), from the program."""
    own = language.own_qt_words(code)
    if own:
        assert own[("QPlatformTheme", "&Yes")] and own[("QPlatformTheme", "Cancel")]
        assert own[("QLineEdit", "&Copy")].replace("&", "")
        return
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translator = QTranslator()
    assert translator.load(QLocale(code), "qtbase", "_", folder), code
    assert translator.translate("QPlatformTheme", "&Yes")


def test_windows_in_catalan_basque_or_galician_chooses_it():
    assert i18n.choose(i18n.SYSTEM, ["ca-ES", "es-ES"]) == "ca"
    assert i18n.choose(i18n.SYSTEM, ["eu-ES"]) == "eu"
    assert i18n.choose(i18n.SYSTEM, ["gl-ES"]) == "gl"


@pytest.mark.parametrize("code", ["ca", "eu", "gl"])
def test_the_window_comes_out_in_catalan_basque_and_galician(qt_app, settings, code):
    from app.ui.main_window import MainWindow

    translator = _CatalogTranslator(qt_app)
    i18n.use(code)
    qt_app.installTranslator(translator)
    window = MainWindow(settings)
    try:
        catalog = i18n.read_po(i18n.catalog_path(code).read_text(encoding="utf-8"))
        spanish = {source for source, done in catalog.items() if source != done}
        assert [text for text in _visible_texts(window) if text in spanish] == []
    finally:
        window.unsaved_answer = "discard"
        window.close()
        window.deleteLater()
        qt_app.removeTranslator(translator)
        i18n.use(i18n.SOURCE)
