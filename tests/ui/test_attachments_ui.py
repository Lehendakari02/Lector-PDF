"""Tests for «Adjuntos»: the files inside a PDF, in the window (task O.11)."""

import pymupdf

from app.core import attachments
from app.ui.attachments_dialog import FOLDER_SETTING
from app.ui.main_window import Mode

XML = b"<Factura><Total>121,00</Total></Factura>"


def make_invoice(path, with_files=True):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Factura 2026-117")
    if with_files:
        doc.embfile_add("factura.xml", XML, filename="factura.xml", ufilename="factura.xml")
        annex = pymupdf.open()
        annex.new_page().insert_text((72, 100), "Anexo I")
        doc.embfile_add("anexo.pdf", annex.tobytes(), filename="anexo.pdf", ufilename="anexo.pdf")
        doc.embfile_add("setup.exe", b"MZ", filename="setup.exe", ufilename="setup.exe")
    doc.save(path)
    return path


def open_invoice(window, tmp_path, wait_until, with_files=True):
    window.show_problem_dialogs = False
    path = make_invoice(tmp_path / "factura.pdf", with_files)
    assert window.open_document(path)
    view = window.pdf_view
    wait_until(lambda: 0 in view.cached_pages())
    return view, path


def run_dialog(window, wait_until, work):
    """Open «Adjuntos» and let ``work`` use the window once the list is there."""
    seen = {}

    def answer(dialog):
        wait_until(lambda: dialog.listed)
        work(dialog, seen)

    window.attachments_answer = answer
    window.set_mode(Mode.ORGANIZE)
    window.feature_actions["attachments"].trigger()
    return seen


def names_in(dialog):
    return [item.file_name for item in dialog.found]


def test_opening_a_pdf_with_files_says_so(window, tmp_path, wait_until):
    open_invoice(window, tmp_path, wait_until)
    banner = window.current_document.attachments_banner
    assert banner.isVisibleTo(window)
    assert "3 archivos adjuntos" in banner.message.text()
    assert "«factura.xml»" in banner.message.text()
    seen = {}
    window.attachments_answer = lambda dialog: seen.setdefault("shown", dialog)
    banner.show_button.click()
    assert "shown" in seen


def test_no_strip_without_files_or_when_not_wanted(window, tmp_path, wait_until):
    open_invoice(window, tmp_path, wait_until, with_files=False)
    assert not window.current_document.attachments_banner.isVisibleTo(window)
    window.settings.set(attachments.NOTICE_SETTING, False)
    window.close_document()
    make_invoice(tmp_path / "otra.pdf")
    assert window.open_document(tmp_path / "otra.pdf")
    assert not window.current_document.attachments_banner.isVisibleTo(window)


def test_saving_the_xml_of_an_invoice_in_a_folder(window, tmp_path, wait_until, monkeypatch):
    open_invoice(window, tmp_path, wait_until)
    out = tmp_path / "contabilidad"
    out.mkdir()

    def work(dialog, seen):
        seen["names"] = names_in(dialog)
        assert dialog.save_all_button.isEnabled()
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(0).setSelected(True)
        dialog._ask_save_file = lambda suggested, attachment: out / suggested.name
        dialog.save_picked()
        wait_until(lambda: not dialog._asked)
        seen["said"] = dialog.message.text()

    seen = run_dialog(window, wait_until, work)
    assert seen["names"] == ["factura.xml", "anexo.pdf", "setup.exe"]
    assert (out / "factura.xml").read_bytes() == XML
    assert "Guardado «factura.xml»" in seen["said"] and "Abrir la carpeta" in seen["said"]
    assert window.settings.get(FOLDER_SETTING) == str(out), "the folder is remembered"


def test_saving_all_of_them_warns_of_the_program(window, tmp_path, wait_until):
    open_invoice(window, tmp_path, wait_until)
    out = tmp_path / "todos"
    out.mkdir()

    def work(dialog, seen):
        dialog._ask_folder = lambda suggested: out
        dialog.save_all()
        wait_until(lambda: not dialog._asked)
        seen["said"] = dialog.message.text()

    seen = run_dialog(window, wait_until, work)
    assert sorted(path.name for path in out.iterdir()) == ["anexo.pdf", "factura.xml", "setup.exe"]
    assert "Guardados 3 archivos" in seen["said"] and "programa" in seen["said"]


def test_opening_one_with_its_program_and_never_a_program(
    window, tmp_path, wait_until, monkeypatch
):
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    open_invoice(window, tmp_path, wait_until)
    opened = []

    def work(dialog, seen):
        dialog._open_with_program = lambda path: opened.append(path) or True
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(2).setSelected(True)  # setup.exe
        dialog.open_picked()
        seen["program"] = dialog.message.text()
        assert not dialog._asked, "nothing is written out to open"
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(0).setSelected(True)
        dialog.open_picked()
        wait_until(lambda: not dialog._asked)
        seen["opened"] = dialog.message.text()

    seen = run_dialog(window, wait_until, work)
    assert "es un programa" in seen["program"]
    assert len(opened) == 1 and opened[0].read_bytes() == XML
    assert opened[0].parent.parent == attachments.opened_root()
    assert "Es una copia" in seen["opened"]


def test_an_attached_pdf_opens_in_a_tab_of_its_own(window, tmp_path, wait_until, monkeypatch):
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    open_invoice(window, tmp_path, wait_until)
    tabs = len(window.documents)

    def work(dialog, seen):
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(1).setSelected(True)  # anexo.pdf
        dialog.open_picked()
        wait_until(lambda: not dialog._asked)

    run_dialog(window, wait_until, work)
    assert len(window.documents) == tabs + 1
    assert window.current_document.path.name == "anexo.pdf"
    assert not window.current_document.remembered, "a copy: not a recent file"


def test_adding_a_file_undoing_and_saving(window, tmp_path, wait_until):
    view, path = open_invoice(window, tmp_path, wait_until)
    contract = tmp_path / "contrato firmado.pdf"
    contract.write_bytes(b"%PDF-1.7 contrato")
    again = tmp_path / "factura.xml"
    again.write_bytes(b"<otra/>")

    def work(dialog, seen):
        dialog._ask_files_to_add = lambda suggested: [contract, again]
        dialog.add_files()
        wait_until(lambda: len(dialog.found) == 5)
        seen["names"] = names_in(dialog)
        seen["said"] = dialog.message.text()

    seen = run_dialog(window, wait_until, work)
    assert seen["names"][3:] == ["contrato firmado.pdf", "factura.xml"]
    assert "Añadidos 2 archivos" in seen["said"]
    assert view.modified and view.breaks_signatures
    wait_until(lambda: not view._changing)
    assert view.undo()  # the second one goes away
    wait_until(lambda: not view._changing)
    window.save_document()
    wait_until(lambda: not view.saving)
    with pymupdf.open(path) as doc:
        found = attachments.listing(doc)
        assert [item.file_name for item in found] == [
            "factura.xml",
            "anexo.pdf",
            "setup.exe",
            "contrato firmado.pdf",
        ]
        assert attachments.data_of(doc, found[3].key) == b"%PDF-1.7 contrato"


def test_taking_one_away_and_bringing_it_back(window, tmp_path, wait_until):
    view, path = open_invoice(window, tmp_path, wait_until)

    def work(dialog, seen):
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(2).setSelected(True)  # setup.exe
        dialog.remove_picked()
        wait_until(lambda: len(dialog.found) == 2)
        seen["names"] = names_in(dialog)
        seen["said"] = dialog.message.text()
        assert view.undo()
        wait_until(lambda: len(dialog.found) == 3)
        seen["back"] = names_in(dialog)

    seen = run_dialog(window, wait_until, work)
    assert seen["names"] == ["factura.xml", "anexo.pdf"]
    assert "Deshacer" in seen["said"]
    assert seen["back"] == ["factura.xml", "anexo.pdf", "setup.exe"]


def test_a_pdf_without_files_says_how_to_add_one(window, tmp_path, wait_until):
    open_invoice(window, tmp_path, wait_until, with_files=False)

    def work(dialog, seen):
        seen["empty"] = dialog.stack.currentWidget() is dialog.empty
        seen["buttons"] = (dialog.open_button.isEnabled(), dialog.add_button.isEnabled())

    seen = run_dialog(window, wait_until, work)
    assert seen == {"empty": True, "buttons": (False, True)}
