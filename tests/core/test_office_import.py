"""Old Word (.doc), Excel (.xlsx, .xls) and PowerPoint (.pptx, .ppt) read
without Office (task O.14)."""

import datetime
import zipfile
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from openpyxl.styles import Alignment, Font, PatternFill

from app.core import (
    doc_import,
    office_apps,
    ole,
    other_formats,
    ppt_import,
    pptx_import,
    sheet_import,
    xls_import,
)
from app.core.word_import import Fonts, WordImportError

SAMPLES = Path(__file__).parent.parent / "ejemplos" / "office"
NO_FONTS = Fonts({})  # the same on every computer: MuPDF's own letters


def span_with(doc, text, page=0):
    for block in doc[page].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if text in span["text"]:
                    return span
    raise AssertionError(f"{text!r} not on page {page}")


# -- compound files --


def test_compound_file_streams():
    compound = ole.OleFile.open(SAMPLES / "apuntes.doc")
    assert compound.exists("WordDocument")
    assert compound.read("WordDocument")[:2] == b"\xec\xa5"
    assert ole.is_ole((SAMPLES / "gastos.xls").read_bytes()[:8])


def test_not_a_compound_file(tmp_path):
    other = tmp_path / "x.doc"
    other.write_bytes(b"%PDF-1.7 not a Word document" * 30)
    with pytest.raises(ole.OleError):
        ole.OleFile.open(other)
    with pytest.raises(WordImportError):
        doc_import.convert(other, tmp_path / "x.pdf", NO_FONTS)
    broken = tmp_path / "roto.doc"
    broken.write_bytes((SAMPLES / "apuntes.doc").read_bytes()[:3000])
    with pytest.raises((WordImportError, ole.OleError)):
        doc_import.convert(broken, tmp_path / "y.pdf", NO_FONTS)


# -- Word 97-2003 --


def test_old_word_document(tmp_path):
    target = tmp_path / "apuntes.pdf"
    assert doc_import.convert(SAMPLES / "apuntes.doc", target, NO_FONTS) == 2
    with pymupdf.open(target) as doc:
        assert doc[0].rect.width == pytest.approx(595.3, abs=0.5)
        text = doc[0].get_text()
        for expected in ("1.", "a)", "2.", "•", "Primero", "Dentro", "Viñeta", "Fila unida"):
            assert expected in text
        assert "Después de la tabla. Ñandú, oficio." in text
        assert "Otra página" in doc[1].get_text()
        assert "Texto de la nota." in doc[1].get_text()  # the notes, at the end
        assert doc.get_toc()[0][:3] == [1, "Tema 5. La Constitución", 1]
        heading = span_with(doc, "Tema 5")
        assert heading["flags"] & pymupdf.TEXT_FONT_BOLD and heading["size"] == pytest.approx(16)
        assert span_with(doc, "negrita")["flags"] & pymupdf.TEXT_FONT_BOLD
        red = span_with(doc, "cursiva roja")
        assert red["flags"] & pymupdf.TEXT_FONT_ITALIC and red["color"] == 0xC00000
        assert span_with(doc, "grande")["size"] == pytest.approx(18)
        assert [link["uri"] for link in doc[0].get_links()] == ["https://www.boe.es/"]
        assert len(doc[0].get_images()) == 1
        # The joined row goes across the whole table.
        row = span_with(doc, "Fila unida")["bbox"]
        content = span_with(doc, "Contenido")["bbox"]
        assert row[0] < content[0]
        centred = span_with(doc, "Centrado")["bbox"]
        assert centred[0] > 250


# -- numbers as Excel shows them --


@pytest.mark.parametrize(
    ("value", "code", "shown"),
    [
        (1234.5, '#,##0.00 "€"', "1.234,50 €"),
        (0.215, "0%", "22%"),
        (2.5, "0", "3"),
        (1.005, "0.00", "1,01"),
        (-15, "#,##0.00;(#,##0.00)", "(15,00)"),
        (-15, "#,##0.00", "-15,00"),
        (0, '#,##0.00;-#,##0.00;"-"', "-"),
        (12, "000", "012"),
        (1234567, "#,##0,", "1.235"),
        (123456789, "0.00E+00", "1,23E+08"),
        (3.14159, "General", "3,14159"),
        (5, '"Tema "0', "Tema 5"),
        (46329, "dd/mm/yyyy", "03/11/2026"),
        (46329.75, "d mmmm yyyy h:mm", "3 noviembre 2026 18:00"),
        (46329, "mmm-yy", "nov-26"),
        (0.5, "h:mm AM/PM", "12:00 p. m."),
        (datetime.datetime(2026, 11, 30), "General", "30/11/2026"),
        (True, "General", "VERDADERO"),
        ("hola", "@", "hola"),
        (None, "0.00", ""),
    ],
)
def test_number_formats(value, code, shown):
    assert sheet_import.format_value(value, code) == shown


# -- Excel --


def test_excel_97_book(tmp_path):
    sheets, base_1904 = xls_import.read(SAMPLES / "gastos.xls")
    assert not base_1904
    assert [sheet.name for sheet in sheets] == ["Gastos", "Ancha"]
    gastos = sheets[0]
    assert gastos.merged == [(0, 0, 0, 3)]
    assert gastos.cells[(2, 0)].number_format == "dd/mm/yyyy"
    assert gastos.cells[(1, 0)].bold and gastos.cells[(1, 0)].fill == "4472C4"
    target = tmp_path / "gastos.pdf"
    assert other_formats.convert(SAMPLES / "gastos.xls", target, use_apps=False) == 3
    with pymupdf.open(target) as doc:
        text = doc[0].get_text()
        for expected in ("Informe de gastos", "03/11/2026", "1.234,50 €", "21%", "-15,00 €"):
            assert expected in text
        assert "1.309,40 €" in text  # the last result of the formula
        assert [entry[1] for entry in doc.get_toc()] == ["Gastos", "Ancha"]
        assert doc[0].rect.width < doc[0].rect.height
        assert doc[1].rect.width > doc[1].rect.height  # 29 columns: on its side
        assert "Columna 1" in doc[1].get_text() and "Columna 29" in doc[2].get_text()


def test_excel_book(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Notas"
    sheet["A1"] = "Tema"
    sheet["A1"].font = Font(bold=True, color="C00000")
    sheet["B1"] = "Nota"
    sheet["A2"] = "Constitución"
    sheet["B2"] = 7.25
    sheet["B2"].number_format = "0.0"
    sheet["B2"].fill = PatternFill("solid", fgColor="FFFF00")
    sheet["A3"] = "Oculta"
    sheet["C2"] = "columna oculta"
    sheet.column_dimensions["C"].hidden = True
    sheet["A4"] = "Unidas"
    sheet.merge_cells("A4:B4")
    sheet["A4"].alignment = Alignment(horizontal="center")
    sheet.row_dimensions[3].hidden = True
    hidden = book.create_sheet("Escondida")
    hidden["A1"] = "no sale"
    hidden.sheet_state = "hidden"
    source = tmp_path / "notas.xlsx"
    book.save(source)
    assert other_formats.kind_of(source) == other_formats.EXCEL
    target = tmp_path / "notas.pdf"
    assert other_formats.convert(source, target, use_apps=False) == 1
    with pymupdf.open(target) as doc:
        text = doc[0].get_text()
        assert "Constitución" in text and "7,3" in text
        assert "Oculta" not in text and "columna oculta" not in text and "no sale" not in text
        header = span_with(doc, "Tema", 0)
        assert header["flags"] & pymupdf.TEXT_FONT_BOLD and header["color"] == 0xC00000
        assert any(
            d.get("fill") and d["fill"][:2] == (1.0, 1.0) and d["fill"][2] < 0.1
            for d in doc[0].get_drawings()
        )


def test_empty_excel_book(tmp_path):
    source = tmp_path / "vacio.xlsx"
    openpyxl.Workbook().save(source)
    assert sheet_import.convert(source, tmp_path / "v.pdf", NO_FONTS) == 1


# -- PowerPoint --

_PML = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _rels(*items):
    body = "".join(
        f'<Relationship Id="{rid}" Type="{_TYPE}/{kind}" Target="{target}"/>'
        for rid, kind, target in items
    )
    return f'<Relationships xmlns="{_RELS}">{body}</Relationships>'


def _placeholder(kind, x, y, w, h, text_body=""):
    xfrm = f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>' if w else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="x"/><p:cNvSpPr/><p:nvPr>'
        f'<p:ph type="{kind}"/></p:nvPr></p:nvSpPr><p:spPr>{xfrm}</p:spPr>'
        f"{text_body}</p:sp>"
    )


def _text(*paragraphs):
    return f"<p:txBody><a:bodyPr/>{''.join(paragraphs)}</p:txBody>"


def make_pptx(path: Path, picture: bytes) -> Path:
    emu = 12700
    master = (
        f'<p:sldMaster {_PML}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFF2CC"/>'
        "</a:solidFill></p:bgPr></p:bg><p:spTree>"
        + _placeholder("title", 36 * emu, 20 * emu, 648 * emu, 60 * emu)
        + _placeholder("body", 36 * emu, 100 * emu, 648 * emu, 280 * emu)
        + "</p:spTree></p:cSld><p:txStyles>"
        '<p:titleStyle><a:lvl1pPr algn="ctr"><a:defRPr sz="4000" b="1">'
        '<a:solidFill><a:schemeClr val="accent1"/></a:solidFill></a:defRPr></a:lvl1pPr>'
        "</p:titleStyle><p:bodyStyle>"
        '<a:lvl1pPr marL="228600" indent="-228600"><a:buChar char="•"/>'
        '<a:defRPr sz="2400"/></a:lvl1pPr>'
        '<a:lvl2pPr marL="685800" indent="-228600"><a:buChar char="–"/>'
        '<a:defRPr sz="2000"/></a:lvl2pPr></p:bodyStyle></p:txStyles></p:sldMaster>'
    )
    theme = (
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="T">'
        '<a:themeElements><a:clrScheme name="c"><a:dk1><a:srgbClr val="000000"/></a:dk1>'
        '<a:lt1><a:srgbClr val="FFFFFF"/></a:lt1><a:accent1><a:srgbClr val="1F4E79"/>'
        '</a:accent1></a:clrScheme><a:fontScheme name="f"><a:majorFont>'
        '<a:latin typeface="Arial"/></a:majorFont><a:minorFont><a:latin typeface="Arial"/>'
        "</a:minorFont></a:fontScheme></a:themeElements></a:theme>"
    )
    layout = (
        f"<p:sldLayout {_PML}><p:cSld><p:spTree>"
        + _placeholder("title", 36 * emu, 20 * emu, 648 * emu, 60 * emu)
        + _placeholder("body", 36 * emu, 100 * emu, 648 * emu, 280 * emu)
        + "</p:spTree></p:cSld></p:sldLayout>"
    )
    run = '<a:r><a:rPr lang="es-ES"{props}/><a:t>{text}</a:t></a:r>'
    italic = ' i="1"'

    def title(text):
        return _placeholder(
            "title", 0, 0, 0, 0, _text(f"<a:p>{run.format(props='', text=text)}</a:p>")
        )

    slide1 = (
        f"<p:sld {_PML}><p:cSld><p:spTree>"
        + _placeholder(
            "title", 0, 0, 0, 0, _text(f"<a:p>{run.format(props='', text='Tema 5')}</a:p>")
        )
        + _placeholder(
            "body",
            0,
            0,
            0,
            0,
            _text(
                f"<a:p>{run.format(props='', text='Artículo 14')}</a:p>",
                f'<a:p><a:pPr lvl="1"/>{run.format(props=italic, text="Igualdad")}</a:p>',
                f"<a:p><a:pPr><a:buNone/></a:pPr>{run.format(props='', text='Sin viñeta')}</a:p>",
            ),
        )
        + '<p:pic><p:nvPicPr><p:cNvPr id="5" name="foto"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        '<p:blipFill><a:blip r:embed="rIdPic"/></p:blipFill><p:spPr><a:xfrm>'
        f'<a:off x="{600 * emu}" y="{300 * emu}"/><a:ext cx="{80 * emu}" cy="{40 * emu}"/>'
        "</a:xfrm></p:spPr></p:pic></p:spTree></p:cSld></p:sld>"
    )
    slide2 = (
        f"<p:sld {_PML}><p:cSld><p:spTree>"
        + _placeholder(
            "title", 0, 0, 0, 0, _text(f"<a:p>{run.format(props='', text='Tabla')}</a:p>")
        )
        + '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="3" name="t"/><p:cNvGraphicFramePr/>'
        f'<p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{36 * emu}" y="{100 * emu}"/>'
        f'<a:ext cx="{400 * emu}" cy="{80 * emu}"/></p:xfrm><a:graphic><a:graphicData>'
        f'<a:tbl><a:tblGrid><a:gridCol w="{200 * emu}"/><a:gridCol w="{200 * emu}"/></a:tblGrid>'
        '<a:tr h="0"><a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>Artículo</a:t></a:r></a:p>'
        '</a:txBody><a:tcPr><a:solidFill><a:srgbClr val="D9D9D9"/></a:solidFill></a:tcPr></a:tc>'
        "<a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>Contenido</a:t></a:r></a:p></a:txBody>"
        "<a:tcPr/></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
        "</p:spTree></p:cSld></p:sld>"
    )
    hidden = f'<p:sld {_PML} show="0"><p:cSld><p:spTree/></p:cSld></p:sld>'
    presentation = (
        f'<p:presentation {_PML}><p:sldIdLst><p:sldId id="256" r:id="rId1"/>'
        '<p:sldId id="257" r:id="rId3"/><p:sldId id="258" r:id="rId2"/></p:sldIdLst>'
        f'<p:sldSz cx="{720 * emu}" cy="{405 * emu}"/></p:presentation>'
    )
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("ppt/presentation.xml", presentation)
        package.writestr(
            "ppt/_rels/presentation.xml.rels",
            _rels(
                ("rId1", "slide", "slides/slide1.xml"),
                ("rId2", "slide", "slides/slide2.xml"),
                ("rId3", "slide", "slides/slide3.xml"),
            ),
        )
        package.writestr("ppt/slides/slide1.xml", slide1)
        package.writestr("ppt/slides/slide2.xml", slide2)
        package.writestr("ppt/slides/slide3.xml", hidden)
        for number in (1, 2, 3):
            items = [("rIdL", "slideLayout", "../slideLayouts/slideLayout1.xml")]
            if number == 1:
                items.append(("rIdPic", "image", "../media/foto.png"))
            package.writestr(f"ppt/slides/_rels/slide{number}.xml.rels", _rels(*items))
        package.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        package.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _rels(("rIdM", "slideMaster", "../slideMasters/slideMaster1.xml")),
        )
        package.writestr("ppt/slideMasters/slideMaster1.xml", master)
        package.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            _rels(("rIdT", "theme", "../theme/theme1.xml")),
        )
        package.writestr("ppt/theme/theme1.xml", theme)
        package.writestr("ppt/media/foto.png", picture)
    return path


def _picture() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 4), 0)
    pixmap.set_rect(pixmap.irect, (200, 30, 30))
    return pixmap.tobytes("png")


def test_powerpoint_presentation(tmp_path):
    source = make_pptx(tmp_path / "tema.pptx", _picture())
    assert other_formats.kind_of(source) == other_formats.POWERPOINT
    target = tmp_path / "tema.pdf"
    assert pptx_import.convert(source, target, NO_FONTS) == 2  # the hidden one left out
    with pymupdf.open(target) as doc:
        assert doc[0].rect == pymupdf.Rect(0, 0, 720, 405)
        assert [entry[1] for entry in doc.get_toc()] == ["Tema 5", "Tabla"]
        title = span_with(doc, "Tema 5")
        # Where it is, its size, bold and colour come from the layout and the master.
        assert title["size"] == pytest.approx(40)
        assert title["flags"] & pymupdf.TEXT_FONT_BOLD
        assert title["color"] == 0x1F4E79
        assert 10 <= title["bbox"][1] <= 80  # in the title's place, at the top
        assert abs((title["bbox"][0] + title["bbox"][2]) / 2 - 360) < 5  # centred
        text = doc[0].get_text()
        assert "•" in text and "–" in text
        assert span_with(doc, "Artículo 14")["size"] == pytest.approx(24)
        assert span_with(doc, "Igualdad")["flags"] & pymupdf.TEXT_FONT_ITALIC
        assert span_with(doc, "Artículo 14")["bbox"][1] > 90  # in the body's place
        line = [w[4] for w in doc[0].get_text("words") if w[1] > 90]
        assert "Sin" in line and line[line.index("Sin") - 1] != "•"
        assert len(doc[0].get_images()) == 1
        background = doc[0].get_drawings()[0]
        assert background["fill"] == pytest.approx((1.0, 0xF2 / 255, 0xCC / 255), abs=0.01)
        assert "Artículo" in doc[1].get_text() and "Contenido" in doc[1].get_text()


def test_old_powerpoint(tmp_path):
    target = tmp_path / "tema.pdf"
    assert ppt_import.convert(SAMPLES / "tema.ppt", target, NO_FONTS) == 2
    with pymupdf.open(target) as doc:
        assert doc[0].rect.width == pytest.approx(793.7, abs=1)
        assert "Tema 5: La Constitución" in doc[0].get_text()
        assert "Artículo 14: igualdad" in doc[0].get_text()
        assert "Texto suelto, ñandú" in doc[1].get_text()


# -- what each is, and Office or LibreOffice first --


def test_kinds_of_office_documents(tmp_path):
    assert other_formats.kind_of(SAMPLES / "apuntes.doc") == other_formats.OLD_WORD
    assert other_formats.kind_of(SAMPLES / "gastos.xls") == other_formats.EXCEL
    assert other_formats.kind_of(SAMPLES / "tema.ppt") == other_formats.POWERPOINT
    misnamed = tmp_path / "ART. 36.doc.pdf"
    misnamed.write_bytes((SAMPLES / "apuntes.doc").read_bytes())
    assert other_formats.kind_of(misnamed) == other_formats.OLD_WORD
    assert other_formats.suggested_pdf_name(misnamed) == "ART. 36.pdf"
    for suffix in (".doc", ".xls", ".xlsx", ".ppt", ".pptx"):
        assert suffix in other_formats.open_suffixes()


def test_office_first_then_libreoffice_then_own(tmp_path, monkeypatch):
    calls = []

    def office(program, source, target):
        calls.append(program)
        raise office_apps.AppError("not installed")

    def libreoffice(source, target, suffix):
        calls.append(suffix)
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page()
            doc.save(target)

    monkeypatch.setattr(office_apps, "convert_with_office", office)
    monkeypatch.setattr(office_apps, "convert_with_libreoffice", libreoffice)
    target = tmp_path / "a.pdf"
    assert other_formats.convert(SAMPLES / "gastos.xls", target) == 2
    assert calls == ["Excel.Application", ".xls"]

    def no_libreoffice(source, target, suffix):
        raise office_apps.AppError("not installed")

    monkeypatch.setattr(office_apps, "convert_with_libreoffice", no_libreoffice)
    assert other_formats.convert(SAMPLES / "tema.ppt", target) == 2  # its own reader
    # Word 2007 documents are always read by the program itself.
    calls.clear()
    with pymupdf.open(target) as doc:
        assert "Tema 5" in doc[0].get_text()


def test_office_apps_are_not_found_outside_windows(monkeypatch):
    monkeypatch.setattr(office_apps, "_IS_WINDOWS", False)
    assert not office_apps.has_office_app(office_apps.WORD)
    with pytest.raises(office_apps.AppError):
        office_apps.convert_with_office(office_apps.WORD, Path("x.doc"), Path("x.pdf"))


def test_a_cell_typed_far_away_does_not_make_endless_pages(tmp_path):
    # Review R.2: a value typed by mistake in the last cell of the sheet made
    # the program try to lay out seventeen thousand million cells.
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Nombre"
    sheet["B2"] = "Ana"
    sheet["XFD1048576"] = "perdido"
    source = tmp_path / "lejos.xlsx"
    book.save(source)
    target = tmp_path / "lejos.pdf"
    assert other_formats.convert(source, target, use_apps=False) == 1
    with pymupdf.open(target) as doc:
        text = doc[0].get_text()
        assert "Nombre" in text and "Ana" in text and "perdido" in text


def test_empty_rows_and_columns_up_to_a_gap_are_kept():
    assert sheet_import._kept({0, 3}) == [0, 1, 2, 3]
    assert sheet_import._kept({5}) == [0, 1, 2, 3, 4, 5]
    far = sheet_import.GAP + 10
    assert sheet_import._kept({0, far}) == [0, far]
    assert sheet_import._kept({far}) == [far]


def test_office_is_given_a_name_ending_in_pdf(tmp_path, monkeypatch):
    # Review R.4: Excel adds «.pdf» to a name ending in «.tmp», so the PDF it
    # wrote was never found and Office was never used.
    names = []

    def excel(program, source, target):
        names.append(target.name)
        if not target.name.endswith(".pdf"):
            target = target.with_name(target.name + ".pdf")
        with pymupdf.open() as doc:
            doc.new_page()
            doc.save(target)

    monkeypatch.setattr(office_apps, "has_office_app", lambda program: True)
    monkeypatch.setattr(office_apps, "_with_office", excel)
    target = tmp_path / "gastos.pdf"
    assert other_formats.convert(SAMPLES / "gastos.xls", target) == 1
    assert names and all(name.endswith(".pdf") for name in names)
    assert target.is_file()
    assert [p.name for p in tmp_path.iterdir()] == ["gastos.pdf"], "nothing left behind"
