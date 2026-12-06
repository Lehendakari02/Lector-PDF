"""Tests for «Enviar por correo» in the window (task R.10).

Nothing reaches Windows here: the mail program, the browser and the folder
are replaced by recorders.
"""

import shutil
from pathlib import Path

import pymupdf
import pytest

from app.core import mail
from app.ui.mail_dialog import MailChoiceDialog
from app.ui.settings_dialog import SettingsDialog


@pytest.fixture
def mailing(window, sample, tmp_path, wait_until):
    """The window with a document open and a record of what reached Windows."""
    window.show_problem_dialogs = False
    seen = {"program": [], "web": [], "folder": []}
    window.find_mail_program = lambda: "Thunderbird"

    def program(path, subject):
        seen["program"].append((path, subject))
        return mail.SUCCESS

    window.mail_program_send = program
    window.open_mail_address = lambda address: seen["web"].append(address)
    window.show_file_in_folder = lambda path: seen["folder"].append(path) or True

    def open_it(name="Contrato de alquiler.pdf", original="boe.pdf"):
        path = tmp_path / name
        shutil.copy(original if isinstance(original, Path) else sample(original), path)
        assert window.open_document(path)
        wait_until(lambda: 0 in window.pdf_view.cached_pages())
        return path

    seen["open"] = open_it
    return seen


def test_with_a_mail_program_the_pdf_goes_attached(window, mailing, wait_until):
    path = mailing["open"]()
    window.mail_choice_answer = lambda dialog: pytest.fail("nothing to ask")
    window.feature_actions["email"].trigger()
    wait_until(lambda: mailing["program"])
    assert mailing["program"] == [(path, "Contrato de alquiler")]
    assert not mailing["web"] and not mailing["folder"]
    assert "Thunderbird" in window.statusBar().currentMessage()
    assert window.email_action in window.menuBar().actions()[0].menu().actions()


def test_without_a_mail_program_it_asks_once_and_remembers(window, mailing):
    path = mailing["open"]()
    window.find_mail_program = lambda: None
    asked = []

    def answer(dialog):
        asked.append(list(dialog.buttons))
        dialog.choose(mail.GMAIL)
        return True

    window.mail_choice_answer = answer
    assert window.send_by_mail()
    assert asked == [list(mail.WEB_CHOICES)], "no program: it is not offered"
    assert mailing["web"] == [mail.compose_url(mail.GMAIL, "Contrato de alquiler")]
    assert mailing["folder"] == [path]
    assert "Arrastra «Contrato de alquiler.pdf»" in window.statusBar().currentMessage()
    assert window.settings.get(mail.SETTING) == mail.GMAIL
    # The second time it does not ask.
    window.mail_choice_answer = lambda dialog: pytest.fail("remembered")
    assert window.send_by_mail()
    assert len(mailing["web"]) == 2


def test_cancelling_the_question_sends_nothing(window, mailing):
    mailing["open"]()
    window.find_mail_program = lambda: None
    window.mail_choice_answer = lambda dialog: False
    assert not window.send_by_mail()
    assert not mailing["web"] and window.settings.get(mail.SETTING) is None


def test_when_the_program_fails_the_web_is_offered(window, mailing, wait_until):
    path = mailing["open"]()
    window.mail_program_send = lambda path, subject: 2  # MAPI_E_FAILURE
    reasons = []

    def answer(dialog):
        reasons.append(dialog.reason.text())
        assert mail.PROGRAM not in dialog.buttons
        dialog.choose(mail.OUTLOOK_COM)
        return True

    window.mail_choice_answer = answer
    assert window.send_by_mail()
    wait_until(lambda: mailing["web"])
    assert "Thunderbird no ha podido" in reasons[0]
    assert mailing["web"][0].startswith("https://outlook.live.com/")
    assert mailing["folder"] == [path]


def test_closing_the_mail_without_sending_is_not_a_failure(window, mailing, qt_app):
    mailing["open"]()
    calls = []
    window.mail_program_send = lambda path, subject: calls.append(1) or mail.USER_ABORT
    window.mail_choice_answer = lambda dialog: pytest.fail("nothing went wrong")
    assert window.send_by_mail()
    for _ in range(40):
        qt_app.processEvents()
        if calls:
            break
    assert calls and not mailing["web"]


def test_changes_are_saved_first(window, mailing, wait_until):
    path = mailing["open"]()
    view = window.pdf_view
    assert view.rotate_pages([0], 90)
    wait_until(lambda: not view._changing and not view.saving)
    window.save_first_answer = False
    assert not window.send_by_mail()
    assert not mailing["program"]
    window.save_first_answer = True
    assert not window.send_by_mail(), "it goes on once saved"
    wait_until(lambda: mailing["program"])
    with pymupdf.open(path) as doc:
        assert doc[0].rotation == 90


def photo_pdf(path):
    """A page with a sharp photo, which a lighter copy makes much smaller."""
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1600, 2200), False)
    for x in range(0, 1600, 40):
        picture.set_rect(pymupdf.IRect(x, 0, x + 40, 2200), ((x * 7) % 256, x % 256, 90))
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=picture)
        doc.save(path)
    return path


def test_a_big_file_can_go_as_a_lighter_copy(window, mailing, monkeypatch, wait_until, tmp_path):
    photo_pdf(tmp_path / "foto.pdf")
    path = mailing["open"]("Escaneado.pdf", tmp_path / "foto.pdf")
    before = path.read_bytes()
    monkeypatch.setattr(mail, "BIG", 1000)
    window.big_mail_answer = "lighter"
    assert window.send_by_mail()
    wait_until(lambda: mailing["program"])
    attached = mailing["program"][0][0]
    assert attached != path and attached.name == "Escaneado.pdf"
    assert attached.parent.parent == window.settings.path.parent / mail.FOLDER
    assert attached.stat().st_size < len(before)
    assert path.read_bytes() == before, "the document does not change"


def test_a_big_file_can_go_as_it_is_or_not_at_all(window, mailing, monkeypatch, wait_until):
    path = mailing["open"]()
    monkeypatch.setattr(mail, "BIG", 1000)
    window.big_mail_answer = ""
    assert not window.send_by_mail()
    window.big_mail_answer = "as_is"
    assert window.send_by_mail()
    wait_until(lambda: mailing["program"])
    assert mailing["program"][0][0] == path
    # Not asked when it is turned off in the settings.
    window.settings.set(mail.LIGHTER_SETTING, False)
    window.big_mail_answer = "lighter"
    assert window.send_by_mail()
    wait_until(lambda: len(mailing["program"]) == 2)
    assert mailing["program"][1][0] == path


def test_without_a_document_it_says_so(window, mailing):
    assert not window.send_by_mail()
    assert "Abre primero" in window.statusBar().currentMessage()


def test_the_dialog_offers_the_program_first(qt_app):
    dialog = MailChoiceDialog(None, "Outlook", None)
    assert list(dialog.buttons) == list(mail.CHOICES)
    assert dialog.chosen == mail.PROGRAM and dialog.remember
    assert "Outlook" in dialog.buttons[mail.PROGRAM].text()
    dialog.deleteLater()


def test_the_settings_choose_how_to_send(window, mailing):
    dialog = SettingsDialog(window)
    box = dialog.mail_box
    assert box.currentData() == mail.PROGRAM
    box.setCurrentIndex(box.findData(mail.YAHOO))
    box.activated.emit(box.currentIndex())
    assert window.settings.get(mail.SETTING) == mail.YAHOO
    dialog.mail_lighter_box.setChecked(False)
    assert not mail.lighter_wanted(window.settings)
    dialog.deleteLater()
    window.find_mail_program = lambda: None
    window.settings.set(mail.SETTING, None)
    dialog = SettingsDialog(window)
    assert dialog.mail_box.currentData() == ""
    assert dialog.mail_box.findData(mail.PROGRAM) == -1
    dialog.deleteLater()


def test_a_file_that_cannot_be_lighter_goes_as_it_is(window, mailing, monkeypatch, wait_until):
    path = mailing["open"]("Escaneado.pdf", "escaneado.pdf")
    monkeypatch.setattr(mail, "BIG", 1000)
    window.big_mail_answer = "lighter"
    assert window.send_by_mail()
    wait_until(lambda: mailing["program"])
    assert mailing["program"][0][0] == path
