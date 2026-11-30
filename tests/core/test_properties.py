"""Tests for the properties of a document and changing its description."""

import pymupdf

from app.core.commands import command_from_dict
from app.core.properties import SetInfo, paper_name, pdf_date, read_properties

XMP = """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:pdf="http://ns.adobe.com/pdf/1.3/" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/"
 pdfaid:part="2" pdfaid:conformance="B">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">Viejo</rdf:li></rdf:Alt></dc:title>
<dc:creator><rdf:Seq><rdf:li>Ana</rdf:li></rdf:Seq></dc:creator>
<pdf:Keywords>uno</pdf:Keywords>
</rdf:Description></rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>"""


def document(xmp: bool = False):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Hola", fontname="helv")
    doc.new_page(width=842, height=595)
    doc.set_metadata(
        {
            "title": "Viejo",
            "author": "Ana",
            "keywords": "uno",
            "creationDate": "D:20261130120500+01'00'",
        }
    )
    if xmp:
        doc.set_xml_metadata(XMP)
    return pymupdf.open(stream=doc.tobytes(), filetype="pdf")


def test_what_a_document_says_about_itself():
    facts = read_properties(document(xmp=True))
    assert facts.info["title"] == "Viejo" and facts.info["author"] == "Ana"
    assert facts.created == "30/11/2026 12:05"
    assert facts.pages == 2
    assert facts.page_size == "A4 vertical, 210 × 297 mm"
    assert facts.sizes_differ
    assert facts.pdfa == "PDF/A-2b"
    assert [font.name for font in facts.fonts] == ["Helvetica"]
    assert not facts.encrypted and facts.signatures == 0


def test_paper_names_and_dates():
    assert paper_name(612, 792) == "Carta vertical, 216 × 279 mm"
    assert paper_name(842, 595) == "A4 horizontal, 297 × 210 mm"
    assert paper_name(425, 283) == "150 × 100 mm"
    assert pdf_date("D:2026") == "01/01/2026"
    assert pdf_date("basura") == ""


def test_the_description_changes_and_undo_puts_it_back():
    doc = document()
    order = SetInfo(("Viejo", "Ana", "", "uno"), ("Nuevo", "Luis", "Tema 5", "dos"))
    assert order.apply(doc) == []
    assert doc.metadata["title"] == "Nuevo" and doc.metadata["subject"] == "Tema 5"
    saved = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    assert saved.metadata["author"] == "Luis"
    order.undo(doc)
    assert doc.metadata["title"] == "Viejo" and doc.metadata["author"] == "Ana"


def test_the_xml_description_changes_too_so_adobe_shows_the_new_title():
    doc = document(xmp=True)
    before = doc.get_xml_metadata()
    order = SetInfo(("Viejo", "Ana", "", "uno"), ("Nuevo & <bueno>", "Luis", "", "dos"), before)
    order.apply(doc)
    xml = doc.get_xml_metadata()
    assert "Nuevo &amp; &lt;bueno&gt;" in xml and "Viejo" not in xml
    assert "<rdf:li>Luis</rdf:li>" in xml and "<pdf:Keywords>dos</pdf:Keywords>" in xml
    assert 'pdfaid:part="2"' in xml, "the rest of the description stays"
    order.undo(doc)
    assert doc.get_xml_metadata() == before


def test_the_order_is_written_in_the_journal():
    order = SetInfo(("a", "b", "c", "d"), ("e", "f", "g", "h"), "<x/>")
    assert command_from_dict(order.to_dict()) == order


def test_a_protected_document_says_what_it_allows(tmp_path):
    doc = document()
    path = tmp_path / "p.pdf"
    doc.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="x",
        user_pw="",
        permissions=pymupdf.PDF_PERM_PRINT,
    )
    facts = read_properties(pymupdf.open(path))
    assert facts.encrypted
    assert facts.permissions["print"] and not facts.permissions["copy"]
