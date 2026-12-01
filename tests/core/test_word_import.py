"""Word documents (.docx) written as PDF with their look: app.core.word_import."""

import zipfile
from pathlib import Path

import pymupdf
import pytest

from app.core import word_import
from app.core.word_import import Fonts, WordImportError, convert
from tests.core.word_maker import make_docx, para, picture, run

NO_FONTS = Fonts({})  # the same on every computer: MuPDF's own fonts


def to_pdf(tmp_path, body, **kwargs):
    source = make_docx(tmp_path / "apuntes.docx", body, **kwargs)
    target = tmp_path / "apuntes.pdf"
    convert(source, target, NO_FONTS)
    return pymupdf.open(target)


def spans(doc, page=0):
    found = []
    for block in doc[page].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            found.extend(line["spans"])
    return found


def span_with(doc, text, page=0):
    return next(s for s in spans(doc, page) if text in s["text"])


def test_text_and_page_size_from_the_document(tmp_path):
    body = para("Artículo 14. Los españoles son iguales ante la ley.")
    with to_pdf(tmp_path, body) as doc:
        assert doc.page_count == 1
        assert doc[0].rect.width == pytest.approx(595.3, abs=0.5)  # A4 from w:pgSz
        assert doc[0].rect.height == pytest.approx(841.9, abs=0.5)
        assert "Artículo 14. Los españoles son iguales ante la ley." in doc[0].get_text()
        first = span_with(doc, "Artículo")
        assert first["bbox"][0] == pytest.approx(1701 / 20, abs=1)  # left margin, 3 cm


def test_landscape_letter_page(tmp_path):
    section = '<w:sectPr><w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/></w:sectPr>'
    with to_pdf(tmp_path, para("Apaisado"), section=section) as doc:
        assert doc[0].rect.width == pytest.approx(792, abs=0.5)
        assert doc[0].rect.height == pytest.approx(612, abs=0.5)


def test_bold_italic_colour_and_size_of_runs(tmp_path):
    """What MuPDF's own reader of .docx loses: an academy's notes in bold italics."""
    runs = (
        run("Negrita", "<w:b/>")
        + run(" y ")
        + run("cursiva", "<w:i/>")
        + run(" roja", '<w:color w:val="C00000"/><w:sz w:val="32"/>')
        + run(" fuerte", "")
    )
    body = para(runs=runs) + para(
        runs='<w:r><w:rPr><w:rStyle w:val="Destacado"/></w:rPr><w:t>Estilo</w:t></w:r>'
    )
    with to_pdf(tmp_path, body) as doc:
        bold = span_with(doc, "Negrita")
        assert bold["flags"] & pymupdf.TEXT_FONT_BOLD
        italic = span_with(doc, "cursiva")
        assert italic["flags"] & pymupdf.TEXT_FONT_ITALIC
        red = span_with(doc, "roja")
        assert red["color"] == 0xC00000
        assert red["size"] == pytest.approx(16)
        assert span_with(doc, "y")["size"] == pytest.approx(11)  # from the defaults
        assert span_with(doc, "Estilo")["flags"] & pymupdf.TEXT_FONT_BOLD  # a character style


def test_bold_written_on_the_paragraph_mark_only_is_not_bold(tmp_path):
    body = para(props="<w:rPr><w:b/></w:rPr>", text="Normal")
    with to_pdf(tmp_path, body) as doc:
        assert not span_with(doc, "Normal")["flags"] & pymupdf.TEXT_FONT_BOLD


def test_justified_and_centred_paragraphs(tmp_path):
    long = "Texto de un artículo bastante largo para ocupar varias líneas " * 6
    body = para(long, '<w:jc w:val="both"/>') + para("Centrado", '<w:jc w:val="center"/>')
    with to_pdf(tmp_path, body) as doc:
        lines = [
            line for block in doc[0].get_text("dict")["blocks"] for line in block.get("lines", [])
        ]
        right = 595.3 - 1701 / 20
        assert lines[0]["bbox"][2] == pytest.approx(right, abs=2)  # justified: full width
        centred = span_with(doc, "Centrado")["bbox"]
        middle = (centred[0] + centred[2]) / 2
        assert middle == pytest.approx(595.3 / 2, abs=3)


def test_headings_make_the_index(tmp_path):
    body = (
        para("Tema 5. La Constitución", '<w:pStyle w:val="Ttulo1"/>')
        + para("Texto")
        + para("1. Derechos", '<w:pStyle w:val="Ttulo2"/>')
        + para("Más texto", "")
        + para("2. Deberes", '<w:pStyle w:val="Ttulo2"/><w:pageBreakBefore/>')
    )
    with to_pdf(tmp_path, body) as doc:
        assert doc.page_count == 2
        assert [entry[:3] for entry in doc.get_toc()] == [
            [1, "Tema 5. La Constitución", 1],
            [2, "1. Derechos", 1],
            [2, "2. Deberes", 2],
        ]
        assert span_with(doc, "Tema 5")["size"] == pytest.approx(16)
        assert span_with(doc, "Tema 5")["flags"] & pymupdf.TEXT_FONT_BOLD


def test_numbered_and_bulleted_lists(tmp_path):
    def item(text, num, level=0):
        return para(text, f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num}"/></w:numPr>')

    body = (
        item("Primero", 1)
        + item("Segundo", 1)
        + item("dentro", 1, 1)
        + item("otro", 1, 1)
        + item("Tercero", 1)
        + item("de nuevo", 1, 1)
        + item("Viñeta", 2)
    )
    with to_pdf(tmp_path, body, numbering=True) as doc:
        text = doc[0].get_text()
        for expected in ("1.", "2.", "a)", "b)", "3."):
            assert expected in text
        # A new item starts the letters again.
        words = [word[4] for word in doc[0].get_text("words")]
        assert words[words.index("3.") :][:4] == ["3.", "Tercero", "a)", "de"]
        assert "•" in text  # Word's Symbol bullet, as an ordinary character
        bullet = span_with(doc, "•")
        assert bullet["bbox"][0] > 1701 / 20 + 10  # indented, like the list


def test_page_break_inside_a_paragraph(tmp_path):
    runs = run("Antes") + '<w:r><w:br w:type="page"/></w:r>' + run("Después")
    with to_pdf(tmp_path, para(runs=runs)) as doc:
        assert doc.page_count == 2
        assert "Antes" in doc[0].get_text()
        assert "Después" in doc[1].get_text()


def test_table_with_borders_merged_cells_and_shading(tmp_path):
    def cell(text, props=""):
        return f"<w:tc><w:tcPr>{props}</w:tcPr>{para(text)}</w:tc>"

    shaded = '<w:shd w:val="clear" w:fill="D9D9D9"/>'
    table = (
        '<w:tbl><w:tblPr><w:tblStyle w:val="Tablaconcuadrcula"/></w:tblPr>'
        '<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="6000"/></w:tblGrid>'
        f"<w:tr>{cell('Artículo', shaded)}{cell('Contenido')}</w:tr>"
        f"<w:tr>{cell('14', '<w:vMerge w:val="restart"/>')}{cell('Igualdad')}</w:tr>"
        f"<w:tr>{cell('', '<w:vMerge/>')}{cell('Sin discriminación')}</w:tr>"
        f"<w:tr>{cell('Fila unida', '<w:gridSpan w:val="2"/>')}</w:tr>"
        "</w:tbl>"
    )
    with to_pdf(tmp_path, table) as doc:
        page = doc[0]
        text = page.get_text()
        for word in ("Artículo", "Contenido", "14", "Igualdad", "Sin discriminación", "Fila unida"):
            assert word in text
        assert text.count("14") == 1
        content = span_with(doc, "Contenido")["bbox"]
        article = span_with(doc, "Artículo")["bbox"]
        assert content[0] - article[0] == pytest.approx(100, abs=4)  # the first column: 2000 twips
        drawings = page.get_drawings()
        assert any(d.get("fill") and abs(d["fill"][0] - 0xD9 / 255) < 0.02 for d in drawings)
        assert sum(1 for d in drawings if d.get("color") is not None or d["type"] in "sf") > 4


def test_picture(tmp_path):
    image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), 0)
    image.clear_with(120)
    body = para("Logo:") + para(runs=picture(width_pt=120, height_pt=60))
    with to_pdf(tmp_path, body, image=image.tobytes("png")) as doc:
        pictures = doc[0].get_image_info()
        assert len(pictures) == 1
        box = pymupdf.Rect(pictures[0]["bbox"])
        assert box.width == pytest.approx(120, abs=1)
        assert box.height == pytest.approx(60, abs=1)


def test_links_to_web_pages(tmp_path):
    body = para(
        runs='<w:hyperlink r:id="rIdLink">' + run("BOE", '<w:u w:val="single"/>') + "</w:hyperlink>"
    )
    with to_pdf(tmp_path, body, links={"rIdLink": "https://www.boe.es/"}) as doc:
        links = doc[0].get_links()
        assert [link["uri"] for link in links] == ["https://www.boe.es/"]


def test_footnotes_go_at_the_end_with_their_number(tmp_path):
    body = para(
        runs=run("Texto con nota") + '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
        '<w:footnoteReference w:id="1"/></w:r>'
    )
    with to_pdf(tmp_path, body, footnotes={1: "Véase el artículo 92."}) as doc:
        text = doc[0].get_text()
        assert "Véase el artículo 92." in text
        assert span_with(doc, "Véase")["bbox"][1] > span_with(doc, "Texto con nota")["bbox"][1]


def test_footer_with_the_page_number(tmp_path):
    footer = para(
        runs=run("Página ") + '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        + run("7")
        + '<w:r><w:fldChar w:fldCharType="end"/></w:r>',
        props='<w:jc w:val="center"/>',
    )
    runs = run("Uno") + '<w:r><w:br w:type="page"/></w:r>' + run("Dos")
    with to_pdf(tmp_path, para(runs=runs), footer=footer) as doc:
        assert doc.page_count == 2
        assert "Página 1" in doc[0].get_text()
        assert "Página 2" in doc[1].get_text()
        assert "Página 7" not in doc[0].get_text()  # Word's last number, left out
        assert span_with(doc, "Página")["bbox"][1] > 841.9 - 72


def test_hidden_text_and_deleted_changes_are_left_out(tmp_path):
    runs = (
        run("Visible")
        + run(" oculto", "<w:vanish/>")
        + "<w:del><w:r><w:delText>borrado</w:delText></w:r></w:del>"
        + '<w:ins><w:r><w:t xml:space="preserve"> añadido</w:t></w:r></w:ins>'
    )
    with to_pdf(tmp_path, para(runs=runs)) as doc:
        text = doc[0].get_text()
        assert "Visible añadido" in text
        assert "oculto" not in text
        assert "borrado" not in text


def test_spaces_and_tabs_are_kept(tmp_path):
    runs = run("Art.") + "<w:r><w:tab/></w:r>" + run("1   tres")
    with to_pdf(tmp_path, para(runs=runs)) as doc:
        words = [w[4] for w in doc[0].get_text("words")]
        assert words == ["Art.", "1", "tres"]
        first, second = doc[0].get_text("words")[:2]
        assert second[0] - first[2] > 15  # the tab leaves room


def test_document_without_styles_nor_section(tmp_path):
    body = para("Sin estilos")
    with to_pdf(tmp_path, body, styles=False, section="") as doc:
        assert "Sin estilos" in doc[0].get_text()
        assert doc[0].rect.width == pytest.approx(595.3, abs=0.5)


def test_empty_document_gives_one_blank_page(tmp_path):
    with to_pdf(tmp_path, "") as doc:
        assert doc.page_count == 1


def test_installed_fonts_are_used_and_only_the_letters_needed(tmp_path):
    """On Windows the text is in Calibri, Times New Roman… as in Word. Here a
    font of PyMuPDF plays the part of Calibri."""
    import pymupdf.mupdf  # noqa: F401  (the fonts that come with PyMuPDF)

    font_file = tmp_path / "calibri.ttf"
    font_file.write_bytes(pymupdf.Font("cour").buffer)
    fonts = Fonts({"calibri": {"regular": font_file}})
    source = make_docx(tmp_path / "a.docx", para("Hola mundo"))
    convert(source, tmp_path / "a.pdf", fonts)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        names = [font[3] for font in doc.get_page_fonts(0)]
        # The file given (PyMuPDF's Courier is Nimbus Mono), only with the letters used.
        assert [name.split("+")[-1] for name in names] == ["Nimbus Mono PS Regular"]
        assert all("+" in name for name in names)
    # A font missing on the computer: a similar one, or a generic one.
    assert Fonts({"arial": {"regular": font_file}}).css_family("Helvetica").startswith("f0")
    assert Fonts({}).css_family("Times New Roman") == "serif"
    assert Fonts({}).css_family("Courier New") == "monospace"
    assert Fonts({}).css_family("Aptos") == "sans-serif"


def test_a_font_found_only_in_bold_is_not_used_for_plain_text(tmp_path):
    # Review R.4: on Windows Cambria regular is in cambria.ttc (left out), so
    # only «Cambria Bold» was found and every line came out in bold.
    bold, serif = tmp_path / "cambriab.ttf", tmp_path / "times.ttf"
    fonts = Fonts({"cambria": {"bold": bold}, "times new roman": {"regular": serif}})
    family = fonts.css_family("Cambria")
    assert family == "f0, serif"
    assert list(fonts.used) == ["times new roman"]
    assert Fonts({"cambria": {"bold": bold}}).css_family("Cambria") == "serif"


def test_fonts_of_windows_from_the_registry_names(tmp_path):
    found = {}
    word_import._add_font(found, "Calibri (TrueType)", "calibri.ttf", tmp_path)
    word_import._add_font(found, "Calibri Bold (TrueType)", "calibrib.ttf", tmp_path)
    word_import._add_font(found, "Calibri Bold Italic (TrueType)", "calibriz.ttf", tmp_path)
    word_import._add_font(found, "Cambria & Cambria Math (TrueType)", "cambria.ttc", tmp_path)
    assert found == {
        "calibri": {
            "regular": tmp_path / "calibri.ttf",
            "bold": tmp_path / "calibrib.ttf",
            "bolditalic": tmp_path / "calibriz.ttf",
        }
    }


def test_number_formats():
    assert word_import._format_number(4, "upperRoman") == "IV"
    assert word_import._format_number(14, "lowerRoman") == "xiv"
    assert word_import._format_number(28, "lowerLetter") == "ab"
    assert word_import._format_number(3, "decimalZero") == "03"


def test_not_a_word_document(tmp_path):
    bad = tmp_path / "roto.docx"
    bad.write_bytes(b"PK\x03\x04 esto no es un zip")
    with pytest.raises(WordImportError):
        convert(bad, tmp_path / "x.pdf", NO_FONTS)
    other = tmp_path / "otro.docx"
    with zipfile.ZipFile(other, "w") as package:
        package.writestr("hola.txt", "hola")
    with pytest.raises(WordImportError):
        convert(other, tmp_path / "x.pdf", NO_FONTS)


def test_entities_are_refused(tmp_path):
    """A document made to fill the memory (the «billion laughs») is not read."""
    source = make_docx(tmp_path / "a.docx", para("x"))
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(source, "a") as package:
        package.writestr("word/document2.xml", bomb)
    # The main part is looked up by its relation: point it at the bomb.
    rebuilt = tmp_path / "b.docx"
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(rebuilt, "w") as new:
        for item in old.infolist():
            data = old.read(item)
            if item.filename == "word/document.xml":
                data = bomb.encode()
            if item.filename != "word/document2.xml":
                new.writestr(item, data)
    with pytest.raises(WordImportError):
        convert(rebuilt, tmp_path / "x.pdf", NO_FONTS)


def _calibri_or_alike() -> Fonts | None:
    """Calibri on Windows; Carlito (made to look the same) where it is installed."""
    fonts = Fonts()
    if "calibri" in fonts.files:
        return fonts
    folder = Path("/usr/share/fonts/truetype/crosextra")
    if (folder / "Carlito-Regular.ttf").exists():
        return Fonts({"calibri": {"regular": folder / "Carlito-Regular.ttf"}})
    return None


def test_letters_joined_by_the_font_are_found_and_copied(tmp_path):
    """Calibri joins «tí», «fi», «ff»… into one drawing, which MuPDF then read
    as «ơ»: «Artículo 14» was neither found nor copied right (seen on Windows)."""
    fonts = _calibri_or_alike()
    if fonts is None:
        pytest.skip("needs Calibri or Carlito")
    source = make_docx(tmp_path / "a.docx", para("Artículo 14: oficio, efectivo y práctica"))
    convert(source, tmp_path / "a.pdf", fonts)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert doc[0].get_text().strip() == "Artículo 14: oficio, efectivo y práctica"


def test_no_break_spaces_are_copied_as_spaces():
    cmap = (
        b"2 beginbfchar\n<0003> <00A0>\n<00A0> <0041>\nendbfchar\n"
        b"2 beginbfrange\n<0005> <0005> <00a0>\n<0006> <0008> <00A0>\nendbfrange"
    )
    assert word_import._space_cmap(cmap) == (
        b"2 beginbfchar\n<0003> <0020>\n<00A0> <0041>\nendbfchar\n"
        b"3 beginbfrange\n<0005> <0005> <0020>\n<0006> <0006> <0020>\n<0007> <0008> <00A1>"
        b"\nendbfrange"
    )


def test_hyphens_are_copied_as_minus_signs():
    """With Calibri «-15,00 €» was copied as «‐15,00 €» (seen on Windows)."""
    cmap = b"1 beginbfchar\n<0010> <2010>\nendbfchar"
    assert word_import._space_cmap(cmap) == b"1 beginbfchar\n<0010> <002D>\nendbfchar"


def test_joined_letters_are_copied_as_letters():
    """Fonts that join «fi» in one drawing said it was «ﬁ»: «oficio» was not
    found by other readers, nor copied as typed."""
    cmap = b"2 beginbfrange\n<006C> <006E> <FB00>\n<0070> <0071> <2020>\nendbfrange"
    assert word_import._space_cmap(cmap) == (
        b"4 beginbfrange\n<006C> <006C> <00660066>\n<006D> <006D> <00660069>\n"
        b"<006E> <006E> <0066006C>\n<0070> <0071> <2020>\nendbfrange"
    )
