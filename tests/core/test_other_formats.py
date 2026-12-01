"""Telling what a file is from its contents, and writing it as PDF: app.core.other_formats."""

import zipfile

import pymupdf
import pytest

from app.core import other_formats as of
from tests.core.word_maker import make_docx, para


def test_what_a_file_is_comes_from_its_contents(tmp_path):
    word = make_docx(tmp_path / "Tema.docx.pdf", para("Hola"))
    assert of.kind_of(word) == of.WORD  # named .pdf, but a Word document
    pdf = tmp_path / "de verdad.docx"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(pdf)
    assert of.kind_of(pdf) == of.PDF  # and the other way round
    picture = tmp_path / "foto"
    picture.write_bytes(pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), 0).tobytes("png"))
    assert of.kind_of(picture) == of.PICTURE
    jpeg = tmp_path / "foto.jpg"
    jpeg.write_bytes(pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), 0).tobytes("jpg"))
    assert of.kind_of(jpeg) == of.PICTURE
    epub = tmp_path / "libro.zip"
    with zipfile.ZipFile(epub, "w") as package:
        package.writestr("mimetype", "application/epub+zip")
        package.writestr("META-INF/container.xml", "<container/>")
    assert of.kind_of(epub) == of.EBOOK
    text = tmp_path / "notas.txt"
    text.write_text("hola")
    assert of.kind_of(text) == of.TEXT
    unknown = tmp_path / "programa.exe"
    unknown.write_bytes(b"MZ\x90\x00" + b"\x00" * 100)
    assert of.kind_of(unknown) == of.UNKNOWN
    assert of.kind_of(tmp_path / "no existe.pdf") == of.UNKNOWN
    garbage = tmp_path / "roto.pdf"
    garbage.write_bytes(b"\x00\x01\x02 nada")
    assert of.kind_of(garbage) == of.UNKNOWN  # left to the PDF reader, which says it is damaged


def test_pdf_names_for_the_copy():
    assert of.suggested_pdf_name("Tema 5.docx") == "Tema 5.pdf"
    assert of.suggested_pdf_name("ART. 36 CODIGO PENAL.docx.pdf") == "ART. 36 CODIGO PENAL.pdf"
    assert of.suggested_pdf_name("libro.EPUB") == "libro.pdf"
    assert of.suggested_pdf_name("v1.2 notas") == "v1.2 notas.pdf"
    assert of.suggested_pdf_name(".docx") == ".docx.pdf"


def test_each_original_has_its_own_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(of, "converted_folder", lambda: tmp_path / "convertidos")
    (tmp_path / "convertidos").mkdir()
    one = make_docx((tmp_path / "a").mkdir() or tmp_path / "a" / "Tema 1.docx", para("A"))
    two = make_docx((tmp_path / "b").mkdir() or tmp_path / "b" / "Tema 1.docx", para("B"))
    assert of.converted_path(one) != of.converted_path(two)
    assert of.converted_path(one).name == "Tema 1.pdf"
    assert of.converted_path(one) == of.converted_path(one)


def test_word_text_and_picture_as_pdf(tmp_path):
    word = make_docx(tmp_path / "a.docx", para("Artículo 14"))
    assert of.convert(word, tmp_path / "a.pdf") == 1
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert "Artículo 14" in doc[0].get_text()
    text = tmp_path / "notas.txt"
    text.write_bytes("Año, camión y ÁRBOL".encode("cp1252"))  # Notepad's old «ANSI»
    of.convert(text, tmp_path / "t.pdf")
    with pymupdf.open(tmp_path / "t.pdf") as doc:
        assert "Año, camión y ÁRBOL" in doc[0].get_text()
        assert doc[0].rect.width == pytest.approx(595.3, abs=1)
    utf16 = tmp_path / "u.txt"
    utf16.write_bytes("Ñandú".encode("utf-16"))
    of.convert(utf16, tmp_path / "u.pdf")
    with pymupdf.open(tmp_path / "u.pdf") as doc:
        assert "Ñandú" in doc[0].get_text()
    photo = tmp_path / "foto.png"
    photo.write_bytes(
        pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 100), 0).tobytes("png")
    )
    assert of.convert(photo, tmp_path / "f.pdf") == 1
    with pymupdf.open(tmp_path / "f.pdf") as doc:
        assert doc[0].get_image_info()
        assert doc[0].rect.width == pytest.approx(150)  # small: as it is (200 pixels at 96 dpi)


def test_a_big_photo_goes_on_a_page_of_a_sheet_of_paper(tmp_path):
    photo = tmp_path / "foto.jpg"
    big = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4000, 3000), 0)
    big.clear_with(200)
    photo.write_bytes(big.tobytes("jpg"))
    of.convert(photo, tmp_path / "f.pdf")
    with pymupdf.open(tmp_path / "f.pdf") as doc:
        assert doc[0].rect.width == pytest.approx(841.9, abs=0.5)
        assert doc[0].rect.height == pytest.approx(841.9 * 3 / 4, abs=0.5)
        info = doc[0].get_image_info()
        assert pymupdf.Rect(info[0]["bbox"]).width == pytest.approx(841.9, abs=1)


def test_a_failed_conversion_leaves_nothing_behind(tmp_path):
    bad = tmp_path / "roto.docx"
    bad.write_bytes(b"PK\x03\x04" + b"\x00" * 50)
    target = tmp_path / "roto.pdf"
    with pytest.raises(of.ConvertError):
        of.convert(bad, target, of.WORD)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == [bad]
    with pytest.raises(of.ConvertError):
        of.convert(bad, target, of.UNKNOWN)


def test_the_open_window_lists_every_kind():
    patterns = of.open_filter().split()
    assert patterns[0] == "*.pdf"
    for wanted in ("*.docx", "*.epub", "*.xps", "*.txt", "*.jpg"):
        assert wanted in patterns


def test_an_empty_file_is_told_apart(tmp_path):
    empty = tmp_path / "vacio.pdf"
    empty.write_bytes(b"")
    assert of.is_empty(empty)
    assert not of.is_empty(tmp_path / "no-existe.pdf")
    (tmp_path / "lleno.pdf").write_bytes(b"%PDF-1.7")
    assert not of.is_empty(tmp_path / "lleno.pdf")


def test_the_pdfs_made_from_other_documents_are_forgotten_a_day_later(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(of.tempfile, "gettempdir", lambda: str(tmp_path))
    root = tmp_path / of.CONVERTED_FOLDER
    old, recent, waiting = root / "old", root / "recent", root / "waiting"
    for folder in (old, recent, waiting):
        folder.mkdir(parents=True)
        (folder / "Tema.pdf").write_bytes(b"%PDF-1.7")
    now = 1_000_000_000.0
    for folder in (old, waiting):
        os.utime(folder, (now - 25 * 3600, now - 25 * 3600))
    os.utime(recent, (now - 3600, now - 3600))
    gone = of.forget_converted(keep=[waiting / "Tema.pdf"], now=now)
    assert gone == 1
    assert not old.exists()
    assert recent.exists(), "used today"
    assert waiting.exists(), "its changes wait in the recovery journal"
    assert of.forget_converted(now=now) == 1
    # Nothing there yet: nothing to do.
    monkeypatch.setattr(of.tempfile, "gettempdir", lambda: str(tmp_path / "none"))
    assert of.forget_converted() == 0
