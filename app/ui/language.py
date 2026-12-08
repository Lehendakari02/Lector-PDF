"""Puts the interface in the language chosen (task R.7).

The texts of the program come from the catalogs of ``app.core.i18n``; Qt's own
words (the Sí/No/Aceptar/Cancelar of its standard windows) from Qt's own
translations. Changing the language needs a restart, like the size of the
interface: every window is built with its words.
"""

import os

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from app.core import i18n
from app.core.restart import set_own_variable
from app.core.settings import Settings


def system_languages() -> list[str]:
    """The languages of Windows, the preferred one first ("es-ES", "en-GB"…)."""
    return list(QLocale.system().uiLanguages())


_started = False  # the program chose its language from the settings


def wanted_language(settings: Settings, starting: bool = False) -> str:
    """The language the settings ask for. ``starting``: the program is about
    to start in it (so a change in Ajustes needs a restart)."""
    global _started
    _started = _started or starting
    return i18n.choose(settings.get(i18n.SETTING, i18n.SYSTEM), system_languages())


def restart_needed(settings: Settings) -> bool:
    """Whether the language chosen in Ajustes is not the one in use."""
    return _started and wanted_language(settings) != i18n.language()


class _QtWords(QTranslator):
    """Qt's words in the language chosen, except the names of the keys: Qt
    would write «Control+Mayúsculas+S» where Windows and the program say
    «Ctrl+Mayús+S» (and the key list is searched by «ctrl+s»), so those stay
    as they were."""

    def translate(self, context, source_text, disambiguation=None, n=-1):
        if context == "QShortcut":
            return None  # None, not "": an empty text would be shown as it is
        return super().translate(context, source_text, disambiguation, n) or None


class _CatalogTranslator(QTranslator):
    """The program's own texts, from the catalog of the language chosen.

    The text alone finds its translation, whatever class asks for it: PySide
    names the context after the class of the object, which a subclass changes.
    """

    def translate(self, context, source_text, disambiguation=None, n=-1):
        done = i18n.tr(source_text, context or "")
        return done if done != source_text else None

    def isEmpty(self) -> bool:  # noqa: N802 - Qt's name
        return False


# Qt brings no translation of its own words in Galician or Basque: the ones
# the program can show (the buttons of its standard windows, the menu of a
# text box, the colour window, the cancel of a progress window).
_BUTTONS = (
    "OK",
    "Save",
    "Save All",
    "Open",
    "&Yes",
    "Yes to &All",
    "&No",
    "N&o to All",
    "Abort",
    "Retry",
    "Ignore",
    "Close",
    "Cancel",
    "Discard",
    "Help",
    "Apply",
    "Reset",
    "Restore Defaults",
)
_EDITING = ("&Undo", "&Redo", "Cu&t", "&Copy", "&Paste", "Delete", "Select All")
_COLOURS = (
    "Hu&e:",
    "&Sat:",
    "&Val:",
    "&Red:",
    "&Green:",
    "Bl&ue:",
    "A&lpha channel:",
    "Select Color",
    "&Basic colors",
    "&Custom colors",
    "&Add to Custom Colors",
    "&Pick Screen Color",
    "&HTML:",
    "Cursor at %1, %2\nPress ESC to cancel",
)
_OWN_QT_WORDS = {
    "gl": (
        (
            "Aceptar",
            "Gardar",
            "Gardar todo",
            "Abrir",
            "&Si",
            "Si a &todo",
            "&Non",
            "N&on a todo",
            "Abortar",
            "Reintentar",
            "Ignorar",
            "Pechar",
            "Cancelar",
            "Descartar",
            "Axuda",
            "Aplicar",
            "Restablecer",
            "Restaurar os valores por defecto",
        ),
        ("&Desfacer", "&Refacer", "Cor&tar", "&Copiar", "&Pegar", "Eliminar", "Seleccionar todo"),
        (
            "&Matiz:",
            "&Sat.:",
            "&Val.:",
            "&Vermello:",
            "V&erde:",
            "A&zul:",
            "Canle a&lfa:",
            "Escoller cor",
            "Cores &básicas",
            "Cores &personalizadas",
            "&Engadir ás cores personalizadas",
            "&Coller unha cor da pantalla",
            "&HTML:",
            "Cursor en %1, %2\nPreme Esc para cancelar",
        ),
    ),
    "eu": (
        (
            "Ados",
            "Gorde",
            "Gorde dena",
            "Ireki",
            "&Bai",
            "Bai &guztiei",
            "&Ez",
            "E&z guztiei",
            "Abortatu",
            "Saiatu berriro",
            "Ez ikusi",
            "Itxi",
            "Utzi",
            "Baztertu",
            "Laguntza",
            "Aplikatu",
            "Berrezarri",
            "Leheneratu lehenetsiak",
        ),
        ("&Desegin", "&Berregin", "&Ebaki", "&Kopiatu", "&Itsatsi", "Ezabatu", "Hautatu dena"),
        (
            "Ñ&abardura:",
            "&Sat.:",
            "&Bal.:",
            "&Gorria:",
            "&Berdea:",
            "&Urdina:",
            "A&lfa kanala:",
            "Aukeratu kolorea",
            "Oinarrizko &koloreak",
            "&Kolore pertsonalizatuak",
            "&Gehitu kolore pertsonalizatuetara",
            "&Hartu pantailako kolore bat",
            "&HTML:",
            "Kurtsorea hemen: %1, %2\nSakatu Esc uzteko",
        ),
    ),
}


def own_qt_words(code: str) -> dict[tuple[str, str], str]:
    """{(context, Qt's English text): translation} for a language Qt has no
    translation for; empty for the others."""
    if code not in _OWN_QT_WORDS:
        return {}
    buttons, editing, colours = _OWN_QT_WORDS[code]
    words = {}
    for context in ("QPlatformTheme", "QDialogButtonBox"):
        words.update(
            {(context, source): done for source, done in zip(_BUTTONS, buttons, strict=True)}
        )
    for context in ("QLineEdit", "QWidgetTextControl"):
        words.update(
            {(context, source): done for source, done in zip(_EDITING, editing, strict=True)}
        )
    words.update({("QColorDialog", s): done for s, done in zip(_COLOURS, colours, strict=True)})
    words[("QProgressDialog", "Cancel")] = buttons[_BUTTONS.index("Cancel")]
    return words


class _OwnQtWords(QTranslator):
    """Qt's words from ``own_qt_words``."""

    def __init__(self, parent, words: dict[tuple[str, str], str]) -> None:
        super().__init__(parent)
        self._words = words

    def translate(self, context, source_text, disambiguation=None, n=-1):
        return self._words.get((context, source_text))

    def isEmpty(self) -> bool:  # noqa: N802 - Qt's name
        return False


def install_qt_words(app: QApplication, code: str) -> bool:
    """Load Qt's words in language ``code``. Without them its standard buttons
    say «Yes», «No» and «OK» whatever language Windows is in."""
    if code == "en":
        return True  # Qt is written in English
    words = own_qt_words(code)
    if words:
        return app.installTranslator(_OwnQtWords(app, words))
    translator = _QtWords(app)  # kept alive by its parent
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if not translator.load(QLocale(code), "qtbase", "_", folder):
        return False
    return app.installTranslator(translator)


def install_language(app: QApplication, code: str) -> str:
    """Put the interface in language ``code``; returns the language in use
    (Spanish if that catalog is missing)."""
    used = code if i18n.use(code) else i18n.SOURCE
    set_own_variable(os.environ, i18n.ENVIRONMENT, used)  # a restart chooses again
    install_qt_words(app, used)
    if used != i18n.SOURCE or i18n.MAC_KEYS:  # on a Mac, Spanish too: its keys
        app.installTranslator(_CatalogTranslator(app))
    if QLocale.system().language() != QLocale(used).language():
        QLocale.setDefault(QLocale(used))  # dates and numbers as in that language
    return used
