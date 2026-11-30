"""Forms made with Adobe LiveCycle (XFA), which only Adobe Reader fills.

XFA ("XML Forms Architecture") is Adobe's own way of describing a form, kept
inside the PDF as XML. Many forms of the Spanish administration and of banks
still use it. The PDF engine of this program (MuPDF), like most viewers
outside Adobe, does not run XFA, so:

- a *dynamic* XFA form has no ordinary PDF content: other viewers show a
  page that only says "Please wait..." or a blank page, and there are no
  fields to fill. Only Adobe Reader can show and fill it;
- a *hybrid* (static) XFA form also carries ordinary PDF fields, so it can
  be seen and filled here. But Adobe Reader shows the XFA copy of the data,
  not the ordinary fields, so what is written here may look empty in Adobe
  (and to whoever receives it, if their system reads the XFA data).

This module only tells which kind a document is, and finds Adobe Reader on
the computer. It never changes the document: the program does not handle
XFA (decided in the office review of 29/11/2026, task O.1).
"""

import enum
import os
import sys
from pathlib import Path

import pymupdf


class XfaKind(enum.Enum):
    """What kind of XFA form a document is."""

    DYNAMIC = "dynamic"  # only Adobe Reader shows and fills it
    HYBRID = "hybrid"  # fields fill here, but Adobe shows its own copy of the data


def _true(value: tuple[str, str]) -> bool:
    return value[0] == "bool" and value[1] == "true"


def _has_xfa(doc: pymupdf.Document, catalog: int) -> bool:
    kind, value = doc.xref_get_key(catalog, "AcroForm/XFA")
    if kind == "array":
        return value.strip("[] \n") != ""
    return kind == "xref"  # the whole XML in one stream


def _has_fields(doc: pymupdf.Document) -> bool:
    """Whether the document has ordinary PDF form fields on its pages."""
    for page in doc:
        for _widget in page.widgets():
            return True
    return False


def xfa_kind(doc: pymupdf.Document) -> XfaKind | None:
    """The kind of XFA form ``doc`` is, or None if it is not one.

    Never raises: a document that cannot be read this far is simply not
    called an XFA form (opening it gives its own message).
    """
    try:
        # «is_encrypted», not «needs_pass»: asking MuPDF whether a password
        # is needed tries the empty one, and a document already opened with
        # its password then reads (and saves) its contents wrong.
        if not doc.is_pdf or doc.is_encrypted:
            return None
        catalog = doc.pdf_catalog()
        if not _has_xfa(doc, catalog):
            return None
        # "NeedsRendering" says the pages must be built from the XFA: what the
        # file has as ordinary pages is only a "Please wait..." placeholder.
        if _true(doc.xref_get_key(catalog, "NeedsRendering")):
            return XfaKind.DYNAMIC
        return XfaKind.HYBRID if _has_fields(doc) else XfaKind.DYNAMIC
    except Exception:  # PyMuPDF raises several unrelated error types
        return None


def xfa_kind_of_file(path: str | Path, password: str | None = None) -> XfaKind | None:
    """``xfa_kind`` of the PDF at ``path``."""
    try:
        with pymupdf.open(path, filetype="pdf") as doc:
            if doc.needs_pass and not (password and doc.authenticate(password)):
                return None
            return xfa_kind(doc)
    except Exception:
        return None


# Where Windows says Adobe's programs are (Acrobat Reader of today calls
# itself "Acrobat.exe"; older Readers, "AcroRd32.exe").
_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
_ADOBE_PROGRAMS = ("Acrobat.exe", "AcroRd32.exe")


def _registered_program(name: str) -> Path | None:
    import winreg  # Windows only

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(
                    root, rf"{_APP_PATHS}\{name}", 0, winreg.KEY_READ | view
                ) as key:
                    value, _kind = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            path = Path(os.path.expandvars(str(value).strip().strip('"')))
            if path.is_file():
                return path
    return None


def adobe_reader() -> Path | None:
    """The program of Adobe Reader (or Acrobat) on this computer, if there is one."""
    if sys.platform != "win32":
        return None
    for name in _ADOBE_PROGRAMS:
        try:
            found = _registered_program(name)
        except Exception:
            found = None
        if found is not None:
            return found
    return None
