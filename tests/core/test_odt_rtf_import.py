"""LibreOffice (.odt) and RTF documents written as PDF with their look (task O.13)."""

import zipfile

import pymupdf
import pytest

from app.core import odt_import, other_formats, rtf_import
from app.core.word_import import Fonts, WordImportError

NO_FONTS = Fonts({})

OFFICE = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"'
)

STYLES = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles {OFFICE}>
<office:styles>
<style:default-style style:family="paragraph">
<style:text-properties fo:font-size="12pt"/></style:default-style>
<style:style style:name="Standard" style:family="paragraph"/>
<style:style style:name="Heading_1" style:family="paragraph" style:parent-style-name="Standard">
<style:text-properties fo:font-size="16pt" fo:font-weight="bold"/></style:style>
</office:styles>
<office:automatic-styles>
<style:page-layout style:name="pm1"><style:page-layout-properties fo:page-width="21cm"
 fo:page-height="29.7cm" fo:margin-top="2cm" fo:margin-bottom="2cm" fo:margin-left="3cm"
 fo:margin-right="2cm"/></style:page-layout>
</office:automatic-styles>
<office:master-styles><style:master-page style:name="Standard" style:page-layout-name="pm1">
<style:footer><text:p>Página <text:page-number>1</text:page-number></text:p></style:footer>
</style:master-page></office:master-styles>
</office:document-styles>"""


def make_odt(path, body, automatic=""):
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content {OFFICE}>
<office:automatic-styles>
<style:style style:name="P1" style:family="paragraph" style:parent-style-name="Standard">
<style:paragraph-properties fo:text-align="justify"/></style:style>
<style:style style:name="T1" style:family="text"><style:text-properties fo:font-weight="bold"/>
</style:style>
<style:style style:name="T2" style:family="text"><style:text-properties fo:font-style="italic"
 fo:color="#c00000"/></style:style>
<style:style style:name="C1" style:family="table-cell"><style:table-cell-properties
 fo:background-color="#d9d9d9" fo:border="0.5pt solid #000000"/></style:style>
<style:style style:name="C2" style:family="table-cell"><style:table-cell-properties
 fo:border="0.5pt solid #000000"/></style:style>
<style:style style:name="Col1" style:family="table-column"><style:table-column-properties
 style:column-width="3cm"/></style:style>
<style:style style:name="Col2" style:family="table-column"><style:table-column-properties
 style:column-width="10cm"/></style:style>
<text:list-style style:name="L1">
<text:list-level-style-number text:level="1" style:num-suffix="." style:num-format="1"/>
<text:list-level-style-number text:level="2" style:num-suffix=")" style:num-format="a"/>
</text:list-style>
<text:list-style style:name="L2">
<text:list-level-style-bullet text:level="1" text:bullet-char="•"/></text:list-style>
{automatic}
</office:automatic-styles>
<office:body><office:text>{body}</office:text></office:body>
</office:document-content>"""
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        package.writestr("content.xml", content)
        package.writestr("styles.xml", STYLES)
    return path


def odt_pdf(tmp_path, body):
    source = make_odt(tmp_path / "apuntes.odt", body)
    target = tmp_path / "apuntes.pdf"
    odt_import.convert(source, target, NO_FONTS)
    return pymupdf.open(target)


def span_with(doc, text, page=0):
    for block in doc[page].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if text in span["text"]:
                    return span
    raise AssertionError(f"{text!r} not found")


def test_odt_text_styles_and_page(tmp_path):
    body = (
        '<text:h text:style-name="Heading_1" text:outline-level="1">Tema 5</text:h>'
        '<text:p text:style-name="P1">Texto <text:span text:style-name="T1">negrita</text:span>'
        ' y <text:span text:style-name="T2">cursiva roja</text:span>.<text:s text:c="3"/>fin'
        "<text:tab/>tab</text:p>"
    )
    with odt_pdf(tmp_path, body) as doc:
        assert doc[0].rect.width == pytest.approx(595.3, abs=0.5)
        assert doc.get_toc()[0][:3] == [1, "Tema 5", 1]
        assert span_with(doc, "Tema 5")["flags"] & pymupdf.TEXT_FONT_BOLD
        assert span_with(doc, "Tema 5")["size"] == pytest.approx(16)
        assert span_with(doc, "negrita")["flags"] & pymupdf.TEXT_FONT_BOLD
        italic = span_with(doc, "cursiva")
        assert italic["flags"] & pymupdf.TEXT_FONT_ITALIC
        assert italic["color"] == 0xC00000
        assert span_with(doc, "Texto")["bbox"][0] == pytest.approx(3 * 72 / 2.54, abs=1)
        words = [w[4] for w in doc[0].get_text("words")]
        assert words[words.index("fin") + 1] == "tab"  # the tab is a gap, not lost text
        assert "Página 1" in doc[0].get_text()  # the footer with the page number


def test_odt_lists(tmp_path):
    body = (
        '<text:list text:style-name="L1">'
        "<text:list-item><text:p>Primero</text:p></text:list-item>"
        "<text:list-item><text:p>Segundo</text:p>"
        "<text:list><text:list-item><text:p>dentro</text:p></text:list-item>"
        "<text:list-item><text:p>otro</text:p></text:list-item></text:list>"
        "</text:list-item>"
        "<text:list-item><text:p>Tercero</text:p></text:list-item></text:list>"
        '<text:list text:style-name="L2"><text:list-item><text:p>Viñeta</text:p>'
        "</text:list-item></text:list>"
    )
    with odt_pdf(tmp_path, body) as doc:
        words = [w[4] for w in doc[0].get_text("words")]
        assert words[:12] == [
            "1.", "Primero", "2.", "Segundo", "a)", "dentro", "b)", "otro",
            "3.", "Tercero", "•", "Viñeta",
        ]  # fmt: skip


def test_odt_table_with_joined_cells(tmp_path):
    body = (
        "<table:table><table:table-column table:style-name='Col1'/>"
        "<table:table-column table:style-name='Col2'/>"
        "<table:table-row><table:table-cell table:style-name='C1'><text:p>Artículo</text:p>"
        "</table:table-cell><table:table-cell table:style-name='C2'><text:p>Contenido</text:p>"
        "</table:table-cell></table:table-row>"
        "<table:table-row><table:table-cell table:number-columns-spanned='2' "
        "table:style-name='C2'><text:p>Fila unida</text:p></table:table-cell>"
        "<table:covered-table-cell/></table:table-row></table:table>"
    )
    with odt_pdf(tmp_path, body) as doc:
        content = span_with(doc, "Contenido")["bbox"]
        article = span_with(doc, "Artículo")["bbox"]
        assert content[0] - article[0] == pytest.approx(3 * 72 / 2.54, abs=4)
        drawings = doc[0].get_drawings()
        assert any(d.get("fill") and abs(d["fill"][0] - 0xD9 / 255) < 0.02 for d in drawings)
        assert "Fila unida" in doc[0].get_text()


def test_odt_footnote_link_and_picture(tmp_path):
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 10), 0)
    body = (
        "<text:p>Ver <text:a xlink:href='https://www.boe.es/'>BOE</text:a>"
        "<text:note text:note-class='footnote'><text:note-citation>1</text:note-citation>"
        "<text:note-body><text:p>Nota al pie.</text:p></text:note-body></text:note></text:p>"
        "<text:p><draw:frame svg:width='4cm' svg:height='2cm'>"
        "<draw:image xlink:href='Pictures/logo.png'/></draw:frame></text:p>"
    )
    source = make_odt(tmp_path / "a.odt", body)
    with zipfile.ZipFile(source, "a") as package:
        package.writestr("Pictures/logo.png", picture.tobytes("png"))
    odt_import.convert(source, tmp_path / "a.pdf", NO_FONTS)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert [link["uri"] for link in doc[0].get_links()] == ["https://www.boe.es/"]
        assert "Nota al pie." in doc[0].get_text()
        info = doc[0].get_image_info()
        assert pymupdf.Rect(info[0]["bbox"]).width == pytest.approx(4 * 72 / 2.54, abs=1)


def test_not_an_odt(tmp_path):
    other = tmp_path / "hoja.ods"
    with zipfile.ZipFile(other, "w") as package:
        package.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        package.writestr(
            "content.xml",
            f"<office:document-content {OFFICE}><office:body><office:spreadsheet/>"
            "</office:body></office:document-content>",
        )
    assert not odt_import.is_odt(other)
    with pytest.raises(WordImportError):
        odt_import.convert(other, tmp_path / "x.pdf", NO_FONTS)


RTF = (
    r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\froman Times New Roman;}{\f1\fswiss Arial;}"
    r"{\f2\fnil\fcharset2 Symbol;}}"
    r"{\colortbl;\red192\green0\blue0;\red217\green217\blue217;}"
    r"{\info{\title No sale}}"
    r"\paperw11906\paperh16838\margl1701\margr1701\margt1417\margb1417"
    r"{\footer \pard\qc P\'e1gina {\field{\*\fldinst PAGE}{\fldrslt 9}}\par}"
    r"\pard\qj\f1\fs32\b Tema 5\b0\fs24\par"
    r"\pard\qj Art\'edculo 14: \b negrita\b0 , \i\cf1 cursiva roja\i0\cf0 , "
    r"\u241?and\'fa y x{\super 2}.\par"
    r"{\pntext\f2\'b7\tab}\pard\li720\fi-360 Vi\'f1eta\par"
    r'Ver {\field{\*\fldinst HYPERLINK "https://www.boe.es/"}{\fldrslt BOE}}'
    r"{\super\chftn{\footnote\pard\plain\fs20{\super\chftn} Nota al pie.}}\par"
    r"\trowd\clcbpat2\clbrdrt\clbrdrl\clbrdrb\clbrdrr\cellx1701"
    r"\clbrdrt\clbrdrl\clbrdrb\clbrdrr\cellx8504"
    r"\pard\intbl Art\'edculo\cell Contenido\cell\row"
    r"\trowd\clbrdrt\clbrdrl\clbrdrb\clbrdrr\cellx8504\pard\intbl Fila unida\cell\row"
    r"\pard Despu\'e9s\page Otra p\'e1gina\par}"
)


def test_rtf_letters_tables_notes_and_pages(tmp_path):
    source = tmp_path / "apuntes.rtf"
    source.write_bytes(RTF.encode("latin-1"))
    assert rtf_import.is_rtf(source)
    assert rtf_import.convert(source, tmp_path / "a.pdf", NO_FONTS) == 2
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert doc[0].rect.width == pytest.approx(595.3, abs=0.5)
        text = doc[0].get_text()
        assert "No sale" not in text and "Times New Roman" not in text
        assert "Artículo 14: negrita" in text
        assert "ñandú" in text
        assert "Viñeta" in text and "•" in text
        assert span_with(doc, "Tema 5")["flags"] & pymupdf.TEXT_FONT_BOLD
        assert span_with(doc, "Tema 5")["size"] == pytest.approx(16)
        assert span_with(doc, "negrita")["flags"] & pymupdf.TEXT_FONT_BOLD
        red = span_with(doc, "cursiva roja")
        assert red["flags"] & pymupdf.TEXT_FONT_ITALIC and red["color"] == 0xC00000
        assert not span_with(doc, "Artículo 14")["flags"] & pymupdf.TEXT_FONT_BOLD
        assert [link["uri"] for link in doc[0].get_links()] == ["https://www.boe.es/"]
        assert "Fila unida" in text
        assert any(
            d.get("fill") and abs(d["fill"][0] - 0xD9 / 255) < 0.02 for d in doc[0].get_drawings()
        )
        assert "Página 1" in text and "Página 9" not in text
        assert "Otra página" in doc[1].get_text()
        assert "Nota al pie." in doc[1].get_text()  # the notes, after the text
        assert "Página 2" in doc[1].get_text()
        assert span_with(doc, "Artículo 14")["bbox"][0] == pytest.approx(1701 / 20, abs=1)


def test_rtf_broken_or_not_rtf(tmp_path):
    bad = tmp_path / "a.rtf"
    bad.write_bytes(b"hola")
    with pytest.raises(WordImportError):
        rtf_import.convert(bad, tmp_path / "x.pdf", NO_FONTS)
    cut = tmp_path / "b.rtf"
    cut.write_bytes(RTF[: len(RTF) // 2].encode("latin-1"))  # cut short: what there is
    assert rtf_import.convert(cut, tmp_path / "y.pdf", NO_FONTS) >= 1


def test_kinds_and_conversion_through_other_formats(tmp_path):
    odt = make_odt(tmp_path / "Tema.odt.pdf", "<text:p>Hola</text:p>")
    rtf = tmp_path / "Tema.doc"  # old programs saved RTF with the name of Word
    rtf.write_bytes(RTF.encode("latin-1"))
    assert other_formats.kind_of(odt) == other_formats.ODT
    assert other_formats.kind_of(rtf) == other_formats.RTF
    other_formats.convert(odt, tmp_path / "o.pdf")
    other_formats.convert(rtf, tmp_path / "r.pdf")
    with pymupdf.open(tmp_path / "o.pdf") as doc:
        assert "Hola" in doc[0].get_text()
