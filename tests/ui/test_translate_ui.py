"""Tests for «Traducir» in the window (task R.11).

A pretend engine writes each sentence in capitals with the model's name in
front, so these tests need neither a model nor the Internet.
"""

from pathlib import Path

import pymupdf
import pytest

from app.core import translation
from app.ui.features import Mode
from app.ui.settings_dialog import SettingsDialog


class FakeEngine:
    def __init__(self, folder: Path) -> None:
        self.name = Path(folder).name

    def translate(self, sentences, prefix=""):
        return [f"[{self.name}] {sentence.upper()}" for sentence in sentences]


def install(folder: Path, *names: str) -> None:
    for name in names:
        place = folder / name
        place.mkdir(parents=True, exist_ok=True)
        for file in ("model.bin", "source.spm", "target.spm"):
            (place / file).write_bytes(b"0123456789")


def english_pdf(path: Path, pages: int = 2) -> Path:
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page()
        page.insert_text(
            (72, 100),
            f"This is the page number {number + 1} of the contract.",
            fontsize=12,
        )
        page.insert_text((72, 130), "The tenant shall pay the rent every month.", fontsize=12)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def translating(window, tmp_path, wait_until):
    """The window with an English document open and pretend models."""
    panel = window.translate_panel
    folder = tmp_path / "modelos"
    folder.mkdir()
    panel.folder = folder
    panel.translator = translation.Translator(folder, FakeEngine)
    window.settings.set(translation.TARGET_SETTING, "es")
    panel._select(panel.target_box, "es")
    path = english_pdf(tmp_path / "Contract.pdf")
    assert window.open_document(path)
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    return panel, folder


def test_the_page_is_translated_beside_the_document(window, translating, wait_until):
    panel, folder = translating
    install(folder, "en-es")
    assert window.feature_actions["translate"] in window.mode_toolbars[Mode.READ].actions()
    window.feature_actions["translate"].trigger()
    assert panel.isVisible()
    wait_until(lambda: panel.result)
    assert "[en-es] THIS IS THE PAGE NUMBER 1 OF THE CONTRACT." in panel.result
    assert panel.status.text() == "Página 1: Inglés (detectado) → Español."
    assert panel.text.toPlainText().startswith("[en-es]")
    # Copy the translation.
    panel.copy_button.click()
    from PySide6.QtGui import QGuiApplication

    assert QGuiApplication.clipboard().text() == panel.result
    # The document did not change.
    assert not window.pdf_view.can_undo
    # The button closes it again.
    window.feature_actions["translate"].trigger()
    assert not panel.isVisible()


def test_turning_the_page_translates_the_new_one(window, translating, wait_until):
    panel, folder = translating
    install(folder, "en-es")
    window.toggle_translation()
    wait_until(lambda: "NUMBER 1" in panel.result)
    window.pdf_view.scroll_to_page(1)
    wait_until(lambda: "NUMBER 2" in panel.result)
    # Without following, it stays.
    panel.follow_box.setChecked(False)
    assert window.settings.get(translation.FOLLOW_SETTING) is False
    window.pdf_view.scroll_to_page(0)
    for _ in range(20):
        from PySide6.QtWidgets import QApplication

        QApplication.processEvents()
    assert "NUMBER 2" in panel.result


def test_the_selection_is_translated_from_the_right_click_menu(window, translating, wait_until):
    panel, folder = translating
    install(folder, "en-es")
    view = window.pdf_view
    view.select((0, 0), (0, 12))  # «This is the …»
    menu = view.context_menu(view.viewport().rect().center())
    action = next(a for a in menu.actions() if a.text() == "Traducir")
    assert action.isEnabled()
    action.trigger()
    assert panel.isVisible() and panel.what == "selection"
    wait_until(lambda: panel.result)
    assert panel.result.startswith("[en-es] THIS IS")
    assert "NUMBER 1" not in panel.result
    menu.deleteLater()


def test_a_missing_language_is_downloaded_when_asked(window, translating, wait_until):
    panel, folder = translating
    asked = []

    def download(where, model, progress, cancelled):
        asked.append(model.name)
        progress(model.size // 2, model.size)
        install(where, model.name)

    panel.download_model = download
    window.toggle_translation()
    wait_until(lambda: panel.download_button.isVisible())
    assert "descargarlo una sola vez" in panel.status.text()
    assert "MB" in panel.download_button.text()
    assert not asked, "nothing is downloaded without asking"
    panel.download_button.click()
    wait_until(lambda: panel.result)
    assert asked == ["en-es"]
    assert panel.result.startswith("[en-es]")


def test_a_failed_download_says_so_and_offers_it_again(window, translating, wait_until):
    panel, _folder = translating

    def download(where, model, progress, cancelled):
        raise translation.TranslationError("no network")

    panel.download_model = download
    window.toggle_translation()
    wait_until(lambda: panel.download_button.isVisible())
    panel.download_button.click()
    wait_until(lambda: "No se ha podido descargar" in panel.status.text())
    assert panel.download_button.isVisible()
    assert panel.last_error == "no network"


def test_the_same_language_and_choosing_another_target(window, translating, wait_until):
    panel, folder = translating
    install(folder, "en-es", "es-gl")
    window.toggle_translation()
    wait_until(lambda: panel.result.startswith("[en-es]"))
    panel._select(panel.target_box, "en")
    wait_until(lambda: "ya está en este idioma: Inglés" in panel.status.text())
    assert window.settings.get(translation.TARGET_SETTING) == "en"
    panel._select(panel.target_box, "gl")
    wait_until(lambda: panel.result.startswith("[es-gl] [EN-ES]"))


def test_a_scanned_page_offers_to_recognise_the_text(window, tmp_path, wait_until, sample):
    panel = window.translate_panel
    panel.translator = translation.Translator(tmp_path, FakeEngine)
    assert window.open_document(sample("escaneado.pdf"))
    wait_until(lambda: 0 in window.pdf_view.cached_pages())
    asked = []
    panel.recognise_wanted.disconnect()
    panel.recognise_wanted.connect(lambda: asked.append(True))
    window.toggle_translation()
    wait_until(lambda: panel.recognise_button.isVisible())
    assert "escaneada" in panel.status.text()
    panel.recognise_button.click()
    assert asked == [True]


def test_without_a_document_nothing_opens(window):
    assert not window.toggle_translation()
    assert not window.translate_panel.isVisible()


def test_settings_list_the_languages_downloaded_and_remove_them(window, tmp_path):
    folder = window.settings.path.parent / translation.FOLDER
    install(folder, "en-es", "fr-es")
    dialog = SettingsDialog(window)
    assert dialog.translate_list.count() == 2
    assert dialog.translate_list.item(0).text().startswith("Inglés → Español")
    assert "en total" in dialog.translate_space.text()
    dialog.translate_list.setCurrentRow(0)
    dialog.translate_remove_button.click()
    assert dialog.translate_list.count() == 1
    assert not (folder / "en-es").exists()
    index = dialog.translate_target_box.findData("eu")
    dialog.translate_target_box.setCurrentIndex(index)
    dialog.translate_target_box.activated.emit(index)
    assert window.settings.get(translation.TARGET_SETTING) == "eu"
    dialog.translate_follow_box.setChecked(False)
    assert window.settings.get(translation.FOLLOW_SETTING) is False
    dialog.deleteLater()
