"""Forms made for Adobe Reader (XFA): telling them apart and finding Adobe."""

import shutil
import sys
import types

import pymupdf

from app.core import xfa
from app.core.document import PdfDocument
from app.core.xfa import XfaKind, xfa_kind, xfa_kind_of_file


def test_a_dynamic_xfa_form_is_told_apart(sample):
    assert xfa_kind_of_file(sample("formulario-xfa-dinamico.pdf")) is XfaKind.DYNAMIC
    assert PdfDocument(sample("formulario-xfa-dinamico.pdf")).xfa is XfaKind.DYNAMIC


def test_an_xfa_form_with_ordinary_fields_is_hybrid(sample):
    assert xfa_kind_of_file(sample("formulario-xfa-hibrido.pdf")) is XfaKind.HYBRID
    assert PdfDocument(sample("formulario-xfa-hibrido.pdf")).xfa is XfaKind.HYBRID


def test_ordinary_documents_and_forms_are_not_xfa(sample):
    for name in ("formulario.pdf", "boe.pdf", "escaneado.pdf", "firmado.pdf", "largo.pdf"):
        assert xfa_kind_of_file(sample(name)) is None, name
        assert PdfDocument(sample(name)).xfa is None, name


def test_a_locked_document_is_not_looked_into(sample):
    assert xfa_kind_of_file(sample("con-contrasena.pdf")) is None
    assert PdfDocument(sample("con-contrasena.pdf")).xfa is None


def _xfa_document(xfa_value: str, needs_rendering: bool = False, field: bool = False):
    doc = pymupdf.open()
    page = doc.new_page()
    if field:
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = "nombre"
        widget.rect = pymupdf.Rect(100, 100, 300, 120)
        page.add_widget(widget)
    catalog = doc.pdf_catalog()
    if not field:
        doc.xref_set_key(catalog, "AcroForm", "<< /Fields [] >>")
    if xfa_value:
        doc.xref_set_key(catalog, "AcroForm/XFA", xfa_value)
    if needs_rendering:
        doc.xref_set_key(catalog, "NeedsRendering", "true")
    return doc


def _stream(doc, data: bytes = b"<xdp:xdp/>") -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, data)
    return xref


def test_the_xml_can_be_one_stream_instead_of_packets():
    doc = _xfa_document("")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm/XFA", f"{_stream(doc)} 0 R")
    assert xfa_kind(doc) is XfaKind.DYNAMIC


def test_an_empty_xfa_entry_is_not_a_form():
    assert xfa_kind(_xfa_document("[]")) is None


def test_needs_rendering_makes_it_dynamic_even_with_fields():
    doc = _xfa_document("", field=True)
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm/XFA", f"[(template) {_stream(doc)} 0 R]")
    assert xfa_kind(doc) is XfaKind.HYBRID
    doc.xref_set_key(doc.pdf_catalog(), "NeedsRendering", "true")
    assert xfa_kind(doc) is XfaKind.DYNAMIC
    doc.xref_set_key(doc.pdf_catalog(), "NeedsRendering", "false")
    assert xfa_kind(doc) is XfaKind.HYBRID


def test_a_document_that_is_not_a_pdf_is_not_a_form():
    with pymupdf.open("txt", b"hola") as doc:
        assert xfa_kind(doc) is None


def test_a_file_that_cannot_be_read_is_not_a_form(tmp_path):
    broken = tmp_path / "roto.pdf"
    broken.write_bytes(b"not a pdf at all")
    assert xfa_kind_of_file(broken) is None
    assert xfa_kind_of_file(tmp_path / "missing.pdf") is None


def test_filling_a_hybrid_form_here_leaves_its_xfa_alone(sample, tmp_path):
    """The program does not touch the XFA: Adobe keeps working with it."""
    path = tmp_path / "relleno.pdf"
    shutil.copy(sample("formulario-xfa-hibrido.pdf"), path)
    with pymupdf.open(path) as doc:
        before = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA")
        page = doc[0]
        widget = next(page.widgets())
        widget.field_value = "Ana"
        widget.update()
        doc.saveIncr()
    with pymupdf.open(path) as doc:
        assert doc.xref_get_key(doc.pdf_catalog(), "AcroForm/XFA") == before
        assert xfa_kind(doc) is XfaKind.HYBRID


# ---- finding Adobe Reader ----


class _FakeKey:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _fake_winreg(entries: dict[tuple[int, str], str]):
    """A stand-in for Windows' registry with these (root, key) → path entries."""
    module = types.SimpleNamespace(
        HKEY_CURRENT_USER=1,
        HKEY_LOCAL_MACHINE=2,
        KEY_READ=0x20019,
        KEY_WOW64_64KEY=0x100,
        KEY_WOW64_32KEY=0x200,
    )

    def open_key(root, name, _reserved, _access):
        if (root, name) not in entries:
            raise OSError("no such key")
        return _FakeKey(entries[(root, name)])

    module.OpenKey = open_key
    module.QueryValueEx = lambda key, _name: (key.value, 1)
    return module


def test_adobe_reader_is_found_where_windows_says(monkeypatch, tmp_path):
    program = tmp_path / "Acrobat.exe"
    program.write_bytes(b"")
    key = rf"{xfa._APP_PATHS}\Acrobat.exe"
    monkeypatch.setitem(sys.modules, "winreg", _fake_winreg({(2, key): f'"{program}"'}))
    monkeypatch.setattr(xfa.sys, "platform", "win32")
    assert xfa.adobe_reader() == program


def test_an_old_reader_is_found_too(monkeypatch, tmp_path):
    program = tmp_path / "AcroRd32.exe"
    program.write_bytes(b"")
    key = rf"{xfa._APP_PATHS}\AcroRd32.exe"
    monkeypatch.setitem(sys.modules, "winreg", _fake_winreg({(1, key): str(program)}))
    monkeypatch.setattr(xfa.sys, "platform", "win32")
    assert xfa.adobe_reader() == program


def test_a_reader_that_was_uninstalled_is_not_offered(monkeypatch, tmp_path):
    key = rf"{xfa._APP_PATHS}\Acrobat.exe"
    gone = tmp_path / "Acrobat.exe"  # in the registry, but not on the disk
    monkeypatch.setitem(sys.modules, "winreg", _fake_winreg({(2, key): str(gone)}))
    monkeypatch.setattr(xfa.sys, "platform", "win32")
    assert xfa.adobe_reader() is None


def test_without_windows_there_is_no_adobe_to_look_for(monkeypatch):
    monkeypatch.setattr(xfa.sys, "platform", "linux")
    assert xfa.adobe_reader() is None
