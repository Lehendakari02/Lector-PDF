"""Tests for «Guardar como PDF/A» (``app.core.pdfa``, through «Preparar para
enviar»).

The copies are checked twice: here, by what can be read with PyMuPDF (fonts
inside, the output intent, the metadata…), and with veraPDF, the validator of
the PDF Association, which knows every rule of PDF/A. veraPDF is Java and is
not part of the program: on GitHub it is downloaded for the tests (see
``tests/verapdf/pom.xml``); on a computer without it those tests are skipped,
but never on GitHub (``CI``), where a missing veraPDF is a failure.
"""

import io
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pymupdf
import pytest

from app.core import pdfa
from app.core.combine import Source
from app.core.prepare_send import DynamicXfa, Options, ProtectedPdfa, prepare
from app.core.signing import Visible, load_p12_signer, sign_pdf
from tests.core.test_prepare_send import filled_form

VERAPDF = Path(__file__).resolve().parents[1] / "verapdf"
SKIP = {"formulario-xfa-dinamico.pdf", "restringido.pdf", "no-se-firma.pdf"}
PASSWORDS = {"con-contrasena.pdf": "lector", "contrasena-firmable.pdf": "lector"}
EVERYTHING_KEPT = Options(
    flatten_form=False, flatten_annotations=False, hidden_data=False, pdfa=True
)


# ---- documents of every kind --------------------------------------------------


def studied(path: Path) -> Path:
    """Highlighted, underlined, crossed out, with notes, text boxes, drawing,
    shapes with transparency, a stamp, links (one that launches a program),
    an attached file and the document information filled in."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 100), "Texto subrayado para estudiar el artículo 14", fontsize=12)
        mark = page.add_highlight_annot(page.search_for("subrayado")[0])
        mark.set_colors(stroke=(1, 1, 0))
        mark.set_opacity(0.5)
        mark.update()
        page.add_underline_annot(page.search_for("estudiar")[0])
        page.add_strikeout_annot(page.search_for("artículo")[0])
        note = page.add_text_annot((300, 200), "Nota adhesiva con ñ y tildes")
        note.set_info(title="Persona Inventada")
        note.update()
        page.add_freetext_annot(
            pymupdf.Rect(72, 250, 300, 300),
            "Cuadro de texto ñ €",
            fontsize=11,
            text_color=(1, 0, 0),
        )
        ink = page.add_ink_annot([[(100, 400), (150, 420), (200, 380)]])
        ink.set_border(width=3)
        ink.update()
        square = page.add_rect_annot(pymupdf.Rect(300, 400, 400, 450))
        square.set_colors(stroke=(0, 0, 1), fill=(0.8, 0.8, 1))
        square.set_opacity(0.4)
        square.update()
        page.add_stamp_annot(pymupdf.Rect(72, 500, 250, 550), stamp=0)
        page.insert_link(
            {
                "kind": pymupdf.LINK_URI,
                "from": pymupdf.Rect(72, 600, 200, 620),
                "uri": "https://boe.es",
            }
        )
        page.insert_link(
            {
                "kind": pymupdf.LINK_LAUNCH,
                "from": pymupdf.Rect(72, 640, 200, 660),
                "file": "calc.exe",
            }
        )
        doc.set_metadata(
            {
                "author": "Persona Inventada",
                "title": "Prueba ñ & <cosas>",
                "creator": "Procesador de textos",
                "producer": "Lector",
                "creationDate": "D:20261130120000+01'00'",
                "modDate": "D:20261130",
            }
        )
        doc.embfile_add("datos.xml", b"<a/>")
        doc.save(path)
    return path


def _with_font(path: Path, font: str, content: bytes) -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page()
        xref = doc.get_new_xref()
        doc.update_object(xref, font)
        doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {xref} 0 R>>>>")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, content)
        doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        doc.save(path)
    return path


def _widths_of(font: pymupdf.Font) -> str:
    return " ".join(
        str(round(font.glyph_advance(ord(bytes([code]).decode("cp1252", "replace"))) * 1000))
        for code in range(32, 256)
    )


def arial_not_inside(path: Path) -> Path:
    """As Word leaves it when fonts are not included: Arial, only named."""
    return _with_font(
        path,
        "<</Type/Font/Subtype/TrueType/BaseFont/Arial/Encoding/WinAnsiEncoding/FirstChar 32"
        f"/LastChar 255/Widths[{_widths_of(pymupdf.Font('helv'))}]>>",
        "BT /F1 12 Tf 72 700 Td (Arial sin incluir: ñandú €) Tj ET".encode("cp1252"),
    )


def unknown_font(path: Path) -> Path:
    """A font nobody has, only named, with widths no standard font has."""
    return _with_font(
        path,
        "<</Type/Font/Subtype/TrueType/BaseFont/FuenteInventada/Encoding/WinAnsiEncoding"
        "/FirstChar 32/LastChar 34/Widths[217 333 401]>>",
        b'BT /F1 12 Tf 72 700 Td (! ") Tj ET',
    )


def printing_colours(path: Path, inherited: bool = False) -> Path:
    """Printing colours (CMYK): a picture and drawings, a layer, a script on
    opening and pictures to be smoothed. ``inherited``: the page takes its
    resources from the tree of pages."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "CMYK")
        picture = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 20, 20), False)
        picture.set_rect(picture.irect, (0, 200, 200, 0))
        page.insert_image(pymupdf.Rect(100, 100, 200, 200), pixmap=picture)
        layer = doc.add_ocg("Capa uno", on=True)
        page.insert_text((72, 300), "en una capa", oc=layer)
        content = page.get_contents()[0]
        doc.update_stream(
            content,
            doc.xref_stream(content) + b"\nq 0 1 1 0 k 72 400 100 50 re f Q 0.1 0.2 0.3 0.4 K\n",
        )
        doc.xref_set_key(doc.pdf_catalog(), "OpenAction", "<</S/JavaScript/JS(app.alert\\(1\\))>>")
        for xref in range(1, doc.xref_length()):
            if doc.xref_get_key(xref, "Subtype")[1] == "/Image":
                doc.xref_set_key(xref, "Interpolate", "true")
        if inherited:
            kind, value = doc.xref_get_key(page.xref, "Resources")
            pages = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
            doc.xref_set_key(pages, "Resources", value)
            doc.xref_set_key(page.xref, "Resources", "null")
        doc.save(path)
    return path


def transparent(path: Path) -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page()
        picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 30), True)
        picture.set_rect(picture.irect, (255, 0, 0, 128))
        page.insert_image(pymupdf.Rect(100, 100, 200, 200), pixmap=picture)
        page.draw_rect(
            pymupdf.Rect(50, 50, 300, 300), color=(0, 0, 1), fill=(0, 1, 0), fill_opacity=0.3
        )
        doc.save(path)
    return path


def _fonts_outside(path: Path) -> list[str]:
    """Fonts used by the copy that are not inside it."""
    outside = []
    with pymupdf.open(path) as doc:
        for xref in range(1, doc.xref_length()):
            try:
                if doc.xref_get_key(xref, "Type")[1] != "/Font":
                    continue
            except Exception:  # a free entry
                continue
            subtype = doc.xref_get_key(xref, "Subtype")[1]
            if subtype == "/Type3":
                continue
            holder = xref
            if subtype == "/Type0":
                kids = doc.xref_get_key(xref, "DescendantFonts")[1]
                holder = int(re.findall(r"(\d+) 0 R", kids)[0])
            kind, value = doc.xref_get_key(holder, "FontDescriptor")
            text = doc.xref_object(int(value.split()[0])) if kind == "xref" else value
            if "/FontFile" not in text:
                outside.append(doc.xref_get_key(xref, "BaseFont")[1])
    return outside


# ---- veraPDF ------------------------------------------------------------------


def verapdf(paths: list[Path]) -> str:
    """Check ``paths`` with veraPDF (PDF/A-2b); returns what failed, or ""."""
    jars = os.environ.get("LECTOR_PDF_VERAPDF")
    if not jars or not Path(jars).is_dir():
        if os.environ.get("CI"):
            pytest.fail("veraPDF is missing: on GitHub the PDF/A copies must be validated")
        pytest.skip("veraPDF is not installed here (LECTOR_PDF_VERAPDF)")
    java = os.environ.get("LECTOR_PDF_JAVA") or shutil.which("java") or "java"
    done = subprocess.run(
        [java, "-cp", str(Path(jars) / "*"), str(VERAPDF / "VeraCheck.java"), "2b"]
        + [str(path) for path in paths],
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [line for line in done.stdout.splitlines() if not line.startswith("PASS")]
    passed = sum(1 for line in done.stdout.splitlines() if line.startswith("PASS"))
    assert passed + sum(1 for line in lines if line.startswith("FAIL")) == len(paths), (
        f"veraPDF did not check every file:\n{done.stdout}\n{done.stderr}"
    )
    return "\n".join(lines)


def test_every_kind_of_document_becomes_real_pdfa(sample, tmp_path):
    """The samples, our own marks, fonts left out, printing colours,
    transparency, a size limit and a signature afterwards: veraPDF says
    every copy is PDF/A-2b."""
    made = tmp_path / "hechos"
    made.mkdir()
    sources = [
        (Source(path, PASSWORDS.get(path.name)), path.stem)
        for path in sorted(Path(sample("boe.pdf")).parent.glob("*.pdf"))
        if path.name not in SKIP
    ]
    for build in (studied, arial_not_inside, printing_colours, transparent):
        sources.append((Source(build(tmp_path / f"{build.__name__}.pdf")), build.__name__))
    inherited = printing_colours(tmp_path / "heredados.pdf", inherited=True)
    sources.append((Source(inherited), "heredados"))
    sources.append((Source(filled_form(sample, tmp_path / "relleno.pdf")), "relleno"))
    copies = []
    for source, stem in sources:
        for label, options in (("enviar", Options(pdfa=True)), ("todo", EVERYTHING_KEPT)):
            copy = made / f"{stem}-{label}.pdf"
            report = prepare(source, copy, options)
            assert report.pdfa is not None and report.pdfa.done, stem
            copies.append(copy)
    for stem in ("printing_colours", "escaneado"):  # pictures made lighter to fit
        copy = made / f"{stem}-pequeño.pdf"
        source = tmp_path / f"{stem}.pdf" if stem != "escaneado" else sample("escaneado.pdf")
        report = prepare(Source(source), copy, Options(pdfa=True, max_size=100_000))
        assert report.pdfa.done
        copies.append(copy)
    signer = load_p12_signer(sample("certificado-prueba.p12"), "prueba")
    to_sign = made / "relleno-enviar.pdf"
    copies.append(sign_pdf(to_sign, made / "firmado-invisible.pdf", signer))
    handwritten = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), True)
    handwritten.set_rect(handwritten.irect, (0, 0, 128, 200))
    copies.append(
        sign_pdf(
            to_sign,
            made / "firmado-visible.pdf",
            signer,
            Visible(0, (72, 600, 300, 660), handwritten.tobytes("png")),
        )
    )
    for copy in copies:
        assert not _fonts_outside(copy), copy.name
    assert verapdf(copies) == ""


def test_without_pdfa_a_copy_is_not_pdfa(sample, tmp_path):
    """The check is a real one: an ordinary copy fails it."""
    copy = tmp_path / "normal.pdf"
    prepare(Source(sample("formulario.pdf")), copy, Options())
    assert "FAIL" in verapdf([copy])


def test_a_font_nobody_has_leaves_the_copy_not_pdfa(tmp_path):
    copy = tmp_path / "copia.pdf"
    report = prepare(Source(unknown_font(tmp_path / "f.pdf")), copy, Options(pdfa=True))
    assert not report.pdfa.done
    assert report.pdfa.missing_fonts == ("FuenteInventada",)
    with pymupdf.open(copy) as doc:
        assert pdfa.claimed(doc) is None, "it never says it is PDF/A when it is not"
        assert doc[0].get_text().strip() == '! "', "the text is there all the same"


# ---- what the copy has --------------------------------------------------------


def test_fonts_go_inside_and_nothing_moves(tmp_path):
    for build in (arial_not_inside, studied, printing_colours):
        source = build(tmp_path / f"{build.__name__}.pdf")
        copy = tmp_path / f"{build.__name__}-a.pdf"
        report = prepare(Source(source), copy, EVERYTHING_KEPT)
        assert report.pdfa.done and report.pdfa.fonts_embedded
        assert not _fonts_outside(copy)
        with pymupdf.open(source) as before, pymupdf.open(copy) as after:
            assert before[0].get_text("words") == after[0].get_text("words"), "nothing moves"
            if build is not arial_not_inside:  # standard fonts: drawn the same
                one = before[0].get_pixmap(dpi=50)
                two = after[0].get_pixmap(dpi=50)
                changed = sum(
                    1 for a, b in zip(one.samples, two.samples, strict=True) if abs(a - b) > 8
                )
                assert changed == 0, f"{build.__name__} looks the same"


def test_a_font_of_the_computer_goes_in_only_with_its_letters(tmp_path, monkeypatch):
    """Calibri, not inside: the one of the computer goes in, cut down to the
    letters used (whole it weighs hundreds of kilobytes)."""
    from app.core import text_edit

    folder = tmp_path / "fuentes"
    folder.mkdir()
    shutil.copy(_a_truetype(), folder / "Calibri.ttf")
    shape = pymupdf.Font(fontfile=str(folder / "Calibri.ttf"))
    installed = {("calibri", False, False): folder / "Calibri.ttf"}
    monkeypatch.setattr(text_edit, "_installed", installed)
    source = _with_font(
        tmp_path / "calibri.pdf",
        "<</Type/Font/Subtype/TrueType/BaseFont/Calibri/Encoding/WinAnsiEncoding/FirstChar 32"
        f"/LastChar 255/Widths[{_widths_of(shape)}]>>",
        b"BT /F1 12 Tf 72 700 Td (Calibri sin incluir) Tj ET",
    )
    copy = tmp_path / "copia.pdf"
    report = prepare(Source(source), copy, Options(pdfa=True))
    assert report.pdfa.done and report.pdfa.fonts_embedded == ("Calibri",)
    assert copy.stat().st_size < (folder / "Calibri.ttf").stat().st_size / 4
    assert not _fonts_outside(copy)


def _a_truetype() -> Path:
    """A TrueType font file to play the font of the computer: the symbols
    font the program carries."""
    from app.core import symbols

    return symbols.font_file()


def test_the_metadata_says_pdfa_and_agrees_with_the_information(tmp_path):
    source = studied(tmp_path / "s.pdf")
    kept = tmp_path / "kept.pdf"
    prepare(Source(source), kept, EVERYTHING_KEPT)
    with pymupdf.open(kept) as doc:
        assert pdfa.claimed(doc) == 2
        xml = doc.get_xml_metadata()
        assert "<pdfaid:conformance>B</pdfaid:conformance>" in xml
        assert "Prueba ñ &amp; &lt;cosas&gt;" in xml
        assert doc.metadata["title"] == "Prueba ñ & <cosas>"
        assert "Persona Inventada" in xml and doc.metadata["author"] == "Persona Inventada"
        assert "<xmp:CreateDate>2026-11-30T12:00:00+01:00</xmp:CreateDate>" in xml
        catalog = doc.pdf_catalog()
        metadata = int(doc.xref_get_key(catalog, "Metadata")[1].split()[0])
        assert doc.xref_get_key(metadata, "Filter")[0] == "null", "PDF/A wants it readable"
    clean = tmp_path / "clean.pdf"
    prepare(Source(source), clean, Options(pdfa=True))
    with pymupdf.open(clean) as doc:
        assert pdfa.claimed(doc) == 2
        assert "Persona Inventada" not in doc.get_xml_metadata()
        assert not (doc.metadata or {}).get("author")


def test_what_pdfa_does_not_allow_goes(tmp_path):
    report = prepare(Source(studied(tmp_path / "s.pdf")), tmp_path / "c.pdf", EVERYTHING_KEPT)
    assert report.attachments_removed == 1, "a PDF/A-2 file carries no attached files"
    assert pdfa.ACTIONS in report.pdfa.removed, "the link that launches a program"
    with pymupdf.open(tmp_path / "c.pdf") as doc:
        assert doc.embfile_count() == 0
        page = doc[0]
        assert [link["kind"] for link in page.get_links()] == [pymupdf.LINK_URI]
        for annot in page.annots():
            assert annot.flags & 4, "every mark is printed"
            assert doc.xref_get_key(annot.xref, "AP/N")[0] != "null", "and has its drawing"
    report = prepare(
        Source(printing_colours(tmp_path / "p.pdf")), tmp_path / "pc.pdf", EVERYTHING_KEPT
    )
    assert pdfa.SCRIPTS in report.pdfa.removed
    with pymupdf.open(tmp_path / "pc.pdf") as doc:
        assert doc.xref_get_key(doc.pdf_catalog(), "OpenAction")[0] == "null"
        for xref in range(1, doc.xref_length()):
            assert doc.xref_get_key(xref, "Interpolate")[1] != "true"


def test_colours_are_explained(tmp_path):
    copy = tmp_path / "c.pdf"
    prepare(Source(printing_colours(tmp_path / "p.pdf")), copy, Options(pdfa=True))
    with pymupdf.open(copy) as doc:
        intents = doc.xref_get_key(doc.pdf_catalog(), "OutputIntents")[1]
        assert "/GTS_PDFA1" in intents and "sRGB IEC61966-2.1" in intents
        default = doc.xref_get_key(doc[0].xref, "Resources/ColorSpace/DefaultCMYK")
        assert default[0] == "xref", "printing colours have a profile on the page"
    plain = tmp_path / "plain.pdf"
    prepare(Source(transparent(tmp_path / "t.pdf")), plain, Options(pdfa=True))
    with pymupdf.open(plain) as doc:
        text = "".join(doc.xref_object(x) for x in range(1, doc.xref_length()))
        assert "DefaultCMYK" not in text, "nothing to explain without printing colours"


def _icc_parts(data: bytes) -> tuple[int, bytes, bytes, bytes, dict[bytes, bytes]]:
    size, version = struct.unpack(">I4xI", data[:12])
    assert data[36:40] == b"acsp"
    count = struct.unpack(">I", data[128:132])[0]
    tags = {}
    for index in range(count):
        signature, start, length = struct.unpack(">4sII", data[132 + 12 * index : 144 + 12 * index])
        assert start % 4 == 0 and start + length <= size
        tags[signature] = data[start : start + length]
    assert size == len(data)
    return version, data[12:16], data[16:20], data[20:24], tags


def test_the_colour_profiles_are_well_made():
    version, device, space, pcs, tags = _icc_parts(pdfa.srgb_profile())
    assert (version, device, space, pcs) == (0x02100000, b"mntr", b"RGB ", b"XYZ ")
    assert {b"desc", b"wtpt", b"rXYZ", b"rTRC", b"cprt"} <= set(tags)
    version, device, space, pcs, tags = _icc_parts(pdfa.cmyk_profile())
    assert (device, space, pcs) == (b"scnr", b"CMYK", b"Lab ")
    assert tags[b"A2B0"][:4] == b"mft1"
    usual = pdfa.usual_cmyk_profile()
    assert usual is not None, "MuPDF hands over its profile for printing colours"
    assert _icc_parts(usual)[2] == b"CMYK"


def test_the_colour_profiles_turn_colours_as_expected():
    image_cms = pytest.importorskip("PIL.ImageCms")
    from PIL import Image

    screen = image_cms.createProfile("sRGB")
    srgb = image_cms.ImageCmsProfile(io.BytesIO(pdfa.srgb_profile()))
    cmyk = image_cms.ImageCmsProfile(io.BytesIO(pdfa.cmyk_profile()))
    same = image_cms.buildTransform(srgb, screen, "RGB", "RGB")
    for colour in ((255, 0, 0), (10, 128, 200), (255, 255, 255)):
        turned = image_cms.applyTransform(Image.new("RGB", (1, 1), colour), same).getpixel((0, 0))
        assert all(abs(a - b) <= 2 for a, b in zip(turned, colour, strict=True))
    printing = image_cms.buildTransform(cmyk, screen, "CMYK", "RGB")
    for ink, colour in (((0, 0, 0, 0), (255, 255, 255)), ((0, 255, 255, 0), (255, 0, 0))):
        turned = image_cms.applyTransform(Image.new("CMYK", (1, 1), ink), printing).getpixel((0, 0))
        assert all(abs(a - b) <= 8 for a, b in zip(turned, colour, strict=True))


def test_recognised_text_stays_searchable(sample, tmp_path):
    copy = tmp_path / "c.pdf"
    prepare(Source(sample("ocr-malo.pdf")), copy, Options(pdfa=True))
    with pymupdf.open(sample("ocr-malo.pdf")) as before, pymupdf.open(copy) as after:
        assert after[0].get_text() == before[0].get_text()


def test_what_cannot_be_pdfa(sample, tmp_path):
    with pytest.raises(ProtectedPdfa):
        prepare(Source(sample("restringido.pdf")), tmp_path / "r.pdf", Options(pdfa=True))
    with pytest.raises(DynamicXfa):
        prepare(
            Source(sample("formulario-xfa-dinamico.pdf")),
            tmp_path / "x.pdf",
            Options(flatten_form=False, pdfa=True),
        )
    assert not (tmp_path / "r.pdf").exists() and not (tmp_path / "x.pdf").exists()


def test_the_choice_travels_to_the_other_process():
    options = Options(flatten_form=False, pdfa=True, max_size=3_000_000)
    assert Options.from_text(options.as_text()) == options
    assert not Options.from_text(Options().as_text()).pdfa


def test_a_signature_keeps_a_pdfa_copy_pdfa(sample, tmp_path):
    copy = tmp_path / "c.pdf"
    prepare(Source(sample("formulario.pdf")), copy, Options(pdfa=True))
    signer = load_p12_signer(sample("certificado-prueba.p12"), "prueba")
    signed = sign_pdf(copy, tmp_path / "f.pdf", signer, Visible(0, (72, 600, 300, 660)))
    with pymupdf.open(signed) as doc:
        assert pdfa.claimed(doc) == 2
    assert not _fonts_outside(signed), "the font of the signature box goes inside"
    box = Visible(0, (72, 600, 300, 660))
    plain = sign_pdf(sample("formulario.pdf"), tmp_path / "n.pdf", signer, box)
    assert _fonts_outside(plain), "an ordinary document keeps its signature as it was"
