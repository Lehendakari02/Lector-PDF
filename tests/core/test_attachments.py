"""Tests for the files attached inside a PDF (task O.11)."""

import os
import stat
import sys
import threading
import time

import pymupdf
import pytest

from app.core import attachments
from app.core.attachments import (
    DOCUMENT,
    PAGE,
    AddAttachment,
    AttachmentError,
    RemoveAttachment,
    add_order,
    export,
    export_to,
    export_to_open,
    free_path,
    is_program,
    listing,
    safe_name,
    unique_name,
)
from app.core.commands import CommandError, command_from_dict
from app.core.document import PdfDocument
from app.core.render_service import RenderService

INVOICE_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<Factura><Total>121,00</Total>'
    "<Cliente>Peña Hermanos S.L.</Cliente></Factura>"
).encode()


def invoice(path=None):
    """An invoice with its XML attached to the document and a note with a
    file pinned to its first page, as other programs make them."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Factura 2026-117")
    doc.embfile_add(
        "factura.xml", INVOICE_XML, filename="factura.xml", ufilename="factura.xml", desc="XML"
    )
    page.add_file_annot((300, 300), b"anexo de la pagina", "anexo.txt", desc="Anexo")
    if path is not None:
        doc.save(path)
        doc.close()
        return path
    return doc


def reopened(doc):
    return pymupdf.open("pdf", doc.tobytes())


def test_both_kinds_of_attached_files_are_listed():
    doc = invoice()
    found = listing(doc)
    assert [item.file_name for item in found] == ["factura.xml", "anexo.txt"]
    xml, pinned = found
    assert xml.key == (DOCUMENT, "factura.xml") and not xml.on_page
    assert xml.size == len(INVOICE_XML) and xml.description == "XML"
    assert pinned.on_page and pinned.page == 0 and pinned.key[0] == PAGE
    assert pinned.size == len(b"anexo de la pagina") and pinned.description == "Anexo"
    assert attachments.data_of(doc, xml.key) == INVOICE_XML
    assert attachments.data_of(doc, pinned.key) == b"anexo de la pagina"
    assert attachments.count(doc) == 1  # only the document's own: no page is read


def test_a_pdf_without_attachments_lists_nothing():
    doc = pymupdf.open()
    doc.new_page()
    assert listing(doc) == [] and attachments.count(doc) == 0


def test_the_document_says_how_many_files_it_carries(tmp_path):
    path = invoice(tmp_path / "factura.pdf")
    assert PdfDocument(path).attachments == ("factura.xml",)


def test_names_from_inside_the_pdf_are_made_safe_for_windows():
    assert safe_name("factura.xml") == "factura.xml"
    assert safe_name("..\\..\\Windows\\system32\\x.dll") == "x.dll"
    assert safe_name("C:/facturas/2026/f.xml") == "f.xml"
    assert safe_name('fac<tu>ra:"1"?.xml') == "fac_tu_ra__1__.xml"
    assert safe_name("CON.txt") == "_CON.txt"
    assert safe_name("nul") == "_nul"
    assert safe_name("informe. ") == "informe"
    assert safe_name("") == "adjunto" and safe_name("..") == "adjunto"
    assert safe_name("año ñandú.pdf") == "año ñandú.pdf", "the ñ stays"
    long = safe_name("a" * 400 + ".xml")
    assert len(long) <= attachments.MAX_NAME and long.endswith(".xml")


def test_programs_are_known_by_their_ending():
    for name in ("setup.exe", "factura.pdf.js", "x.BAT", "macro.xlsm", "a.vbs ", "s.ps1"):
        assert is_program(name), name
    for name in ("factura.xml", "anexo.pdf", "foto.jpg", "datos.csv", "sin_extension"):
        assert not is_program(name), name


def test_writing_out_never_covers_another_file(tmp_path):
    (tmp_path / "factura.xml").write_text("mío")
    assert free_path(tmp_path, "factura.xml").name == "factura (2).xml"
    (tmp_path / "factura (2).xml").write_text("mío")
    assert free_path(tmp_path, "factura.xml").name == "factura (3).xml"
    assert free_path(tmp_path, "LEEME").name == "LEEME"


def test_saving_every_attached_file_in_a_folder(tmp_path):
    doc = invoice()
    (tmp_path / "factura.xml").write_text("otra")
    written = export(doc, [item.key for item in listing(doc)], tmp_path)
    assert [path.name for path in written] == ["factura (2).xml", "anexo.txt"]
    assert written[0].read_bytes() == INVOICE_XML
    assert (tmp_path / "factura.xml").read_text() == "otra", "the file there before stays"
    assert not [path for path in tmp_path.iterdir() if path.name.endswith(".tmp")]


def test_saving_one_to_the_file_chosen_replaces_it(tmp_path):
    doc = invoice()
    target = tmp_path / "elegido.xml"
    target.write_text("antes")
    assert export_to(doc, (DOCUMENT, "factura.xml"), target) == target
    assert target.read_bytes() == INVOICE_XML


def test_a_file_that_is_not_there_any_more_is_an_error(tmp_path):
    doc = invoice()
    with pytest.raises(AttachmentError):
        export(doc, [(DOCUMENT, "no-existe.xml")], tmp_path)
    with pytest.raises(AttachmentError):
        export_to(doc, (PAGE, 0, 99999), tmp_path / "x")


def test_a_copy_to_open_is_apart_and_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path))
    doc = invoice()
    opened = export_to_open(doc, (DOCUMENT, "factura.xml"))
    assert opened.read_bytes() == INVOICE_XML and opened.name == "factura.xml"
    assert opened.parent.parent == attachments.opened_root()
    assert not os.stat(opened).st_mode & stat.S_IWRITE
    # A second one goes to a folder of its own (both may be open at once).
    again = export_to_open(doc, (DOCUMENT, "factura.xml"))
    assert again.parent != opened.parent


@pytest.mark.skipif(sys.platform != "win32", reason="the mark of the web is a Windows thing")
def test_files_taken_out_carry_the_mark_of_coming_from_outside(tmp_path, monkeypatch):
    """As Outlook does with an e-mail attachment: Word or Excel then open it
    in Protected View, and Windows asks before running a program."""
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path))
    doc = invoice()
    opened = export_to_open(doc, (DOCUMENT, "factura.xml"))
    saved = export(doc, [(DOCUMENT, "factura.xml")], tmp_path)[0]
    for path in (opened, saved):
        with open(f"{path}{attachments.ZONE_STREAM}", encoding="ascii") as mark:
            assert "ZoneId=3" in mark.read()


def test_disk_images_and_web_archives_count_as_programs():
    for name in ("factura.iso", "copia.IMG", "pagina.mht", "notas.one", "app.msix"):
        assert attachments.is_program(name), name
    assert not attachments.is_program("factura.xml")


def test_programs_are_never_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path))
    doc = pymupdf.open()
    doc.new_page()
    doc.embfile_add("setup.exe", b"MZ", filename="setup.exe")
    with pytest.raises(AttachmentError):
        export_to_open(doc, (DOCUMENT, "setup.exe"))
    assert export(doc, [(DOCUMENT, "setup.exe")], tmp_path)[0].read_bytes() == b"MZ"


def test_old_opened_copies_are_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments.tempfile, "gettempdir", lambda: str(tmp_path))
    doc = invoice()
    old = export_to_open(doc, (DOCUMENT, "factura.xml"))
    new = export_to_open(doc, (DOCUMENT, "factura.xml"))
    long_ago = time.time() - 2 * 24 * 3600
    os.utime(old.parent, (long_ago, long_ago))
    assert attachments.forget_opened() == 1
    assert not old.exists() and new.exists()


def test_attaching_a_file_and_undoing_it():
    doc = invoice()
    order = AddAttachment("contrato.pdf", "contrato.pdf", b"%PDF-1.7 anexo", "Anexo I")
    assert order.apply(doc) == []
    saved = reopened(doc)
    added = [item for item in listing(saved) if item.file_name == "contrato.pdf"][0]
    assert added.description == "Anexo I"
    assert attachments.data_of(saved, added.key) == b"%PDF-1.7 anexo"
    order.undo(doc)
    assert [item.file_name for item in listing(reopened(doc))] == ["factura.xml", "anexo.txt"]


def test_attaching_does_not_change_how_the_document_opens():
    doc = pymupdf.open()
    doc.new_page()
    AddAttachment("a.txt", "a.txt", b"a").apply(doc)
    assert doc.xref_get_key(doc.pdf_catalog(), "PageMode")[0] == "null"
    assert "/Desc" not in doc.xref_get_key(doc.pdf_catalog(), "Names/EmbeddedFiles")[1]
    other = pymupdf.open()
    other.new_page()
    other.xref_set_key(other.pdf_catalog(), "PageMode", "/UseOutlines")
    AddAttachment("a.txt", "a.txt", b"a").apply(other)
    assert other.xref_get_key(other.pdf_catalog(), "PageMode") == ("name", "/UseOutlines")


def test_attaching_again_after_recovering_does_nothing():
    doc = invoice()
    order = AddAttachment("contrato.pdf", "contrato.pdf", b"uno")
    order.apply(doc)
    order.apply(doc)  # the journal gives it again after it was saved
    assert len(listing(doc)) == 3
    with pytest.raises(CommandError):
        AddAttachment("contrato.pdf", "contrato.pdf", b"otro").apply(doc)


def test_a_new_file_never_takes_the_name_of_another():
    assert unique_name(["factura.xml"], "factura.xml") == "factura (2).xml"
    assert unique_name(["Factura.XML", "factura (2).xml"], "factura.xml") == "factura (3).xml"
    assert unique_name([], "..\\x.txt") == "x.txt"


def test_the_order_to_attach_a_file_of_the_computer(tmp_path):
    source = tmp_path / "factura.xml"
    source.write_bytes(INVOICE_XML)
    order = add_order(["factura.xml"], source, "copia")
    assert order.name == "factura (2).xml" and order.file_name == "factura.xml"
    assert order.data == INVOICE_XML and order.description == "copia"
    with pytest.raises(AttachmentError):
        add_order([], tmp_path / "no-existe.xml")


def test_a_file_too_big_is_not_attached(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_SIZE", 10)
    source = tmp_path / "grande.bin"
    source.write_bytes(b"x" * 11)
    with pytest.raises(AttachmentError):
        add_order([], source)
    doc = pymupdf.open()
    doc.new_page()
    with pytest.raises(CommandError):
        AddAttachment("g.bin", "g.bin", b"x" * 11).apply(doc)


def test_taking_a_file_away_and_putting_it_back():
    doc = invoice()
    order = RemoveAttachment("factura.xml").prepared(doc)
    assert order.data == INVOICE_XML and order.description == "XML"
    order.apply(doc)
    assert [item.file_name for item in listing(reopened(doc))] == ["anexo.txt"]
    order.undo(doc)
    saved = reopened(doc)
    assert attachments.data_of(saved, (DOCUMENT, "factura.xml")) == INVOICE_XML
    assert listing(saved)[0].description == "XML"
    order.apply(doc)
    order.apply(doc)  # recovered twice: nothing more happens
    with pytest.raises(CommandError):
        RemoveAttachment("no-existe.xml").prepared(doc)
    with pytest.raises(CommandError):
        RemoveAttachment("factura.xml").apply(doc)  # not prepared


def test_taking_away_one_of_several_leaves_the_others_whole():
    # PyMuPDF's own embfile_del mixes the names and files of the others up.
    doc = pymupdf.open()
    doc.new_page()
    for name in ("uno.txt", "dos.txt", "tres.txt"):
        doc.embfile_add(name, name.encode(), filename=name, ufilename=name, desc=name)
    RemoveAttachment("dos.txt").prepared(doc).apply(doc)
    saved = reopened(doc)
    found = listing(saved)
    assert [item.file_name for item in found] == ["uno.txt", "tres.txt"]
    for item in found:
        assert attachments.data_of(saved, item.key) == item.file_name.encode()
        assert item.description == item.file_name


def test_a_list_of_files_with_branches(tmp_path):
    """Other programs may keep a long list in branches (/Kids)."""
    doc = pymupdf.open()
    doc.new_page()
    leaves = []
    for name in ("a.txt", "b.txt"):
        stream = doc.get_new_xref()
        doc.update_object(stream, "<< /Type /EmbeddedFile >>")
        doc.update_stream(stream, name.encode())
        leaf = doc.get_new_xref()
        doc.update_object(
            leaf,
            f"<< /Limits [({name}) ({name})] /Names [({name}) << /Type /Filespec "
            f"/F ({name}) /UF ({name}) /EF << /F {stream} 0 R >> >>] >>",
        )
        leaves.append(f"{leaf} 0 R")
    kids = " ".join(leaves)
    doc.xref_set_key(doc.pdf_catalog(), "Names", f"<< /EmbeddedFiles << /Kids [{kids}] >> >>")
    saved = reopened(doc)
    assert [item.file_name for item in listing(saved)] == ["a.txt", "b.txt"]
    RemoveAttachment("b.txt").prepared(saved).apply(saved)
    again = reopened(saved)
    assert [item.file_name for item in listing(again)] == ["a.txt"]
    assert attachments.data_of(again, (DOCUMENT, "a.txt")) == b"a.txt"
    # A new file goes into a branch of its own, never beside the branches.
    AddAttachment("c.txt", "c.txt", b"c").apply(again)
    last = reopened(again)
    assert [item.file_name for item in listing(last)] == ["a.txt", "c.txt"]
    tree = last.xref_get_key(last.pdf_catalog(), "Names/EmbeddedFiles")[1]
    assert "/Kids" in tree and "/Names" not in tree
    assert attachments.data_of(last, (DOCUMENT, "c.txt")) == b"c"


def test_the_orders_travel_in_the_journal():
    added = AddAttachment("a (2).xml", "a.xml", INVOICE_XML, "Anexo")
    assert command_from_dict(added.to_dict()) == added
    removed = RemoveAttachment("a.xml", "a.xml", b"\x00\xff", "d")
    assert command_from_dict(removed.to_dict()) == removed
    assert command_from_dict(RemoveAttachment("a.xml").to_dict()) == RemoveAttachment("a.xml")


class Waiter:
    def __init__(self):
        self.lists, self.exported, self.changed = [], [], []
        self._moved = threading.Condition()

    def add(self, where, item):
        with self._moved:
            where.append(item)
            self._moved.notify_all()

    def wait(self, condition):
        with self._moved:
            assert self._moved.wait_for(condition, 30), "timed out"


def test_the_helper_lists_writes_out_and_changes_them(tmp_path):
    path = invoice(tmp_path / "factura.pdf")
    waiter = Waiter()
    service = RenderService(
        on_page=lambda page: None,
        on_attachments=lambda number, found: waiter.add(waiter.lists, (number, found)),
        on_attachments_exported=lambda *answer: waiter.add(waiter.exported, answer),
        on_changed=lambda *change: waiter.add(waiter.changed, change),
    )
    try:
        service.open(path)
        number = service.list_attachments()
        waiter.wait(lambda: waiter.lists)
        assert waiter.lists[0][0] == number
        assert [item.file_name for item in waiter.lists[0][1]] == ["factura.xml", "anexo.txt"]

        out = tmp_path / "fuera"
        out.mkdir()
        number = service.export_attachments([(DOCUMENT, "factura.xml")], folder=out)
        waiter.wait(lambda: waiter.exported)
        assert waiter.exported[0][0] == number and waiter.exported[0][2] == ""
        assert (out / "factura.xml").read_bytes() == INVOICE_XML

        # Attaching a file changes the helper's document, not the file yet.
        service.apply(AddAttachment("nuevo.txt", "nuevo.txt", b"nuevo"))
        waiter.wait(lambda: waiter.changed)
        service.list_attachments()
        waiter.wait(lambda: len(waiter.lists) > 1)
        assert "nuevo.txt" in [item.file_name for item in waiter.lists[1][1]]
        with pymupdf.open(path) as doc:
            assert doc.embfile_names() == ["factura.xml"]

        # A removal is prepared by the helper: it comes back with the data.
        service.apply(RemoveAttachment("factura.xml"))
        waiter.wait(lambda: len(waiter.changed) > 1)
        assert waiter.changed[1][1].data == INVOICE_XML

        service.export_attachments([(DOCUMENT, "no-existe")], folder=out)
        waiter.wait(lambda: len(waiter.exported) > 1)
        assert waiter.exported[1][1] == [] and waiter.exported[1][2]
    finally:
        service.shutdown()
