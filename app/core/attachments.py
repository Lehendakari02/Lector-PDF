"""Files attached inside a PDF: an electronic invoice with its XML, annexes…

A PDF can carry other files inside it, in two ways, both standard PDF:

- attached to the **document** (its list of "EmbeddedFiles"): what Adobe
  Reader shows with the paperclip of its side bar. Electronic invoices
  (Factur-X, ZUGFeRD) carry their XML this way, and PDF portfolios their files;
- attached to a **spot of a page**: a "FileAttachment" annotation, the
  paperclip or pin drawn on the page.

This module lists both, writes them out to a folder and opens them, and has
the orders (``app.core.commands``) that add a file to the document and take
one away. Those go into the journal, are saved when the user saves and
Deshacer takes them back. A file attached to a spot of a page is an ordinary
annotation: it is taken away like any other one.

What leaves the PDF is written with a name that is safe for Windows (a name
inside a PDF is only text: it may hold ``..\\``, a folder or letters Windows
does not allow), and never on top of another file unless the user chose that
very file. Programs (``.exe``, ``.js``, ``.bat``…) are never opened from here,
as Adobe Reader does: they can only be saved.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core import disk
from app.core.commands import CommandError, register_reader

DOCUMENT = "document"  # attached to the document
PAGE = "page"  # attached to a spot of a page (a paperclip annotation)

NOTICE_SETTING = "avisar_adjuntos"  # say it when a PDF opened carries files
MAX_SIZE = 100 * 1024 * 1024  # bytes: one file added; it also travels in the journal
OPENED_FOLDER = "Papiro PDF adjuntos abiertos"
FORGET_OPENED_HOURS = 24.0

# Files that are programs or run something when opened: Adobe Reader does not
# open them either. Saving them is still possible (with a warning).
PROGRAM_ENDINGS = frozenset(
    {
        "ade", "adp", "app", "application", "appref-ms", "asp", "bas", "bat", "cer",
        "chm", "cmd", "cnt", "com", "cpl", "crt", "csh", "der", "diagcab", "dll", "exe",
        "fxp", "gadget", "grp", "hlp", "hpj", "hta", "htm", "html", "inf", "ins", "isp",
        "its", "jar", "jnlp", "js", "jse", "ksh", "lnk", "mad", "maf", "mag", "mam",
        "maq", "mar", "mas", "mat", "mau", "mav", "maw", "mcf", "mda", "mdb", "mde",
        "mdt", "mdw", "mdz", "msc", "msh", "msh1", "msh2", "mshxml", "msh1xml",
        "msh2xml", "msi", "msp", "mst", "msu", "ops", "osd", "pcd", "pif", "pl", "plg",
        "prf", "prg", "printerexport", "ps1", "ps1xml", "ps2", "ps2xml", "psc1", "psc2",
        "psd1", "psdm1", "pst", "py", "pyc", "pyo", "pyw", "pyz", "pyzw", "reg", "scf",
        "scr", "sct", "settingcontent-ms", "shb", "shs", "svg", "theme", "url",
        "vb", "vbe", "vbp", "vbs", "vhd", "vhdx", "vsmacros", "vsw", "webpnp",
        "website", "ws", "wsb", "wsc", "wsf", "wsh", "xbap", "xll", "xnk", "docm",
        "dotm", "xlsm", "xltm", "xlam", "pptm", "potm", "ppam", "ppsm", "sldm",
        # Disk images open as a drive whose files lose the mark of coming from
        # outside; web archives and Windows packages run things too.
        "iso", "img", "cab", "mht", "mhtml", "xht", "xhtml", "shtml", "library-ms",
        "search-ms", "appx", "appxbundle", "msix", "msixbundle", "one", "onepkg",
    }
)  # fmt: skip

# Names Windows keeps for itself: a file cannot be called so, with any ending.
_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{n}" for n in range(1, 10)}
    | {f"lpt{n}" for n in range(1, 10)}
)
_NOT_ALLOWED = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_NAME = 150  # letters of a file name written out (Windows allows 255 for the path)


class AttachmentError(Exception):
    """An attached file could not be read or written out."""


@dataclass(frozen=True)
class Attachment:
    """One file inside the PDF, as the list of the window shows it."""

    key: tuple  # how to find it again: (DOCUMENT, name) or (PAGE, page, xref)
    file_name: str  # as it was called when attached
    size: int  # bytes
    description: str = ""
    page: int | None = None  # for those on a spot of a page (counting from 0)
    modified: str = ""  # "D:20261130…", as the PDF keeps dates; may be empty

    @property
    def on_page(self) -> bool:
        return self.key[0] == PAGE

    @property
    def is_program(self) -> bool:
        return is_program(self.file_name)

    @property
    def is_pdf(self) -> bool:
        return self.file_name.lower().endswith(".pdf")


def notice_wanted(settings) -> bool:
    """Whether to say, on opening a PDF, that it carries files (by default yes)."""
    return settings.get(NOTICE_SETTING, True) is not False


def is_program(file_name: str) -> bool:
    """Whether a file of this name would run something when opened."""
    name = file_name.strip().rstrip(". ").lower()
    return "." in name and name.rsplit(".", 1)[1] in PROGRAM_ENDINGS


def safe_name(file_name: str, fallback: str = "adjunto") -> str:
    """A name Windows takes for a file, made from the one kept in the PDF.

    Only the last part of a path counts (a name may be ``..\\..\\x.exe`` or
    ``C:/facturas/f.xml``); letters Windows does not allow become ``_``; the
    names Windows keeps (``CON``, ``NUL``…) get a ``_`` before them; a name
    that ends in a dot or a space loses it, and one too long is cut keeping
    its ending.
    """
    name = unicodedata.normalize("NFC", str(file_name or ""))
    name = re.split(r"[\\/]", name)[-1]
    name = _NOT_ALLOWED.sub("_", name).strip().rstrip(". ").strip()
    if not name.replace("_", "").replace(".", ""):
        name = fallback
    stem, dot, ending = name.rpartition(".")
    if not dot:
        stem, ending = name, ""
    if stem.split(".")[0].strip().lower() in _RESERVED:
        name = "_" + name
        stem = "_" + stem
    if len(name) > MAX_NAME:
        ending = ending[:20]
        stem = stem[: MAX_NAME - len(ending) - 1].rstrip(". ")
        name = f"{stem}.{ending}" if ending else stem
    return name


def free_path(folder: Path, file_name: str) -> Path:
    """Where to write ``file_name`` in ``folder`` without covering another
    file: «factura.xml», then «factura (2).xml», «factura (3).xml»…"""
    name = safe_name(file_name)
    path = folder / name
    stem, dot, ending = name.rpartition(".")
    if not dot or not stem:
        stem, ending = name, ""
    number = 2
    while path.exists():
        path = folder / (f"{stem} ({number}).{ending}" if ending else f"{stem} ({number})")
        number += 1
    return path


# ---- the document's list of files (a "name tree" of the PDF standard) ----
#
# Read here and not with PyMuPDF's ``embfile_*``: those only know a list
# without branches (/Kids), which long lists of other programs have, and
# find a file by its place in the list, which they count wrongly in places.


def _pdf(doc):
    import pymupdf

    return pymupdf._as_pdf_document(doc)


def _tree(doc):
    from pymupdf import mupdf

    names = mupdf.pdf_dict_getl(
        mupdf.pdf_trailer(_pdf(doc)), mupdf.PDF_ENUM_NAME_Root, mupdf.PDF_ENUM_NAME_Names
    )
    if not names.m_internal:
        return names
    return mupdf.pdf_dict_get(names, mupdf.PDF_ENUM_NAME_EmbeddedFiles)


def _leaves(node, depth: int = 0, seen: set[int] | None = None):
    """Every (names array, index) of the tree, in order.

    A damaged list can point back at itself (a branch among its own
    branches): each branch is read once, or such a list would never end.
    """
    from pymupdf import mupdf

    if seen is None:
        seen = set()
    if not node.m_internal or depth > 32:
        return
    number = mupdf.pdf_to_num(node)  # 0 for a branch written inside another
    if number:
        if number in seen:
            return
        seen.add(number)
    names = mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_Names)
    if names.m_internal and mupdf.pdf_is_array(names):
        for index in range(0, mupdf.pdf_array_len(names) - 1, 2):
            yield names, index
    kids = mupdf.pdf_dict_get(node, mupdf.PDF_ENUM_NAME_Kids)
    if kids.m_internal and mupdf.pdf_is_array(kids):
        for index in range(mupdf.pdf_array_len(kids)):
            yield from _leaves(mupdf.pdf_array_get(kids, index), depth + 1, seen)


def _entries(doc):
    """(name, file specification) of every file of the document's list."""
    from pymupdf import mupdf

    try:
        tree = _tree(doc)
        for names, index in _leaves(tree):
            name = mupdf.pdf_to_text_string(mupdf.pdf_array_get(names, index))
            spec = mupdf.pdf_array_get(names, index + 1)
            if spec.m_internal and mupdf.pdf_is_dict(spec):
                yield name, spec
    except Exception:  # a damaged list: what was read so far
        return


def embedded_names(doc) -> list[str]:
    return [name for name, _spec in _entries(doc)]


def _text(spec, key) -> str:
    from pymupdf import mupdf

    value = mupdf.pdf_dict_get(spec, key)
    return mupdf.pdf_to_text_string(value) if value.m_internal else ""


def _stream(spec):
    from pymupdf import mupdf

    stream = mupdf.pdf_dict_getl(spec, mupdf.PDF_ENUM_NAME_EF, mupdf.PDF_ENUM_NAME_F)
    if not stream.m_internal or not mupdf.pdf_is_stream(stream):
        stream = mupdf.pdf_dict_getl(spec, mupdf.PDF_ENUM_NAME_EF, mupdf.PDF_ENUM_NAME_UF)
    return stream if stream.m_internal and mupdf.pdf_is_stream(stream) else None


def _size(stream) -> int:
    from pymupdf import mupdf

    if stream is None:
        return 0
    for path in ((mupdf.PDF_ENUM_NAME_Params, mupdf.PDF_ENUM_NAME_Size), (mupdf.PDF_ENUM_NAME_DL,)):
        value = mupdf.pdf_dict_getl(stream, *path)
        if value.m_internal and mupdf.pdf_is_int(value):
            return max(0, mupdf.pdf_to_int(value))
    value = mupdf.pdf_dict_get(stream, mupdf.PDF_ENUM_NAME_Length)
    return max(0, mupdf.pdf_to_int(value)) if value.m_internal else 0


def _modified(stream) -> str:
    from pymupdf import mupdf

    if stream is None:
        return ""
    value = mupdf.pdf_dict_getl(stream, mupdf.PDF_ENUM_NAME_Params, mupdf.PDF_ENUM_NAME_ModDate)
    if not value.m_internal:
        value = mupdf.pdf_dict_getl(
            stream, mupdf.PDF_ENUM_NAME_Params, mupdf.PDF_ENUM_NAME_CreationDate
        )
    return mupdf.pdf_to_text_string(value) if value.m_internal else ""


def _embedded_data(doc, name: str) -> bytes:
    from pymupdf import mupdf

    for found, spec in _entries(doc):
        if found == name:
            stream = _stream(spec)
            if stream is None:
                raise AttachmentError("the attached file is empty")
            buffer = mupdf.pdf_load_stream(stream)
            return bytes(mupdf.fz_buffer_extract_copy(buffer))
    raise AttachmentError("the attached file is not there any more")


# ---- reading what the PDF carries ---------------------------------------


def count(doc) -> int:
    """How many files are attached to the document itself (quick: no page is read)."""
    return len(embedded_names(doc))


def document_files(doc) -> tuple[str, ...]:
    """What the files attached to the document itself are called (quick: no
    page is read), as the warning on opening it says them."""
    from pymupdf import mupdf

    return tuple(
        _text(spec, mupdf.PDF_ENUM_NAME_UF) or _text(spec, mupdf.PDF_ENUM_NAME_F) or name
        for name, spec in _entries(doc)
    )


def listing(doc) -> list[Attachment]:
    """Every file inside the PDF: those of the document first, in the order
    the PDF keeps them, then those on the pages, page by page."""
    import pymupdf
    from pymupdf import mupdf

    found: list[Attachment] = []
    for name, spec in _entries(doc):
        stream = _stream(spec)
        file_name = (
            _text(spec, mupdf.PDF_ENUM_NAME_UF) or _text(spec, mupdf.PDF_ENUM_NAME_F) or name
        )
        found.append(
            Attachment(
                (DOCUMENT, name),
                file_name,
                _size(stream),
                _text(spec, mupdf.PDF_ENUM_NAME_Desc),
                None,
                _modified(stream),
            )
        )
    for number in range(doc.page_count):
        try:
            page = doc[number]
            annotations = list(page.annots(types=[pymupdf.PDF_ANNOT_FILE_ATTACHMENT]) or ())
        except Exception:
            continue
        for annotation in annotations:
            try:
                info = annotation.file_info
            except Exception:
                continue  # a paperclip without a file inside
            found.append(
                Attachment(
                    (PAGE, number, annotation.xref),
                    info.get("filename") or annotation.info.get("content") or "adjunto",
                    int(info.get("size") or info.get("length") or 0),
                    info.get("description") or "",
                    number,
                    annotation.info.get("modDate") or "",
                )
            )
    return found


def data_of(doc, key) -> bytes:
    """What the attached file holds."""
    try:
        if key[0] == DOCUMENT:
            return _embedded_data(doc, key[1])
        if key[0] == PAGE:
            _, number, xref = key
            for annotation in doc[number].annots() or ():
                if annotation.xref == xref:
                    return annotation.get_file()
    except AttachmentError:
        raise
    except Exception as error:  # PyMuPDF raises several unrelated error types
        raise AttachmentError(f"cannot read the attached file: {error}") from error
    raise AttachmentError("the attached file is not there any more")


def _find(doc, key) -> Attachment:
    for attachment in listing(doc):
        if tuple(attachment.key) == tuple(key):
            return attachment
    raise AttachmentError("the attached file is not there any more")


# ---- writing them out ---------------------------------------------------


def write_file(data: bytes, path: Path) -> Path:
    """Write ``data`` to ``path`` whole or not at all: first next to it, then
    swapped in (a file there before, chosen by the user, is replaced)."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(temporary, "wb") as out:
            out.write(data)
            out.flush()
            disk.flush(out.fileno())
        os.replace(temporary, path)
    except OSError as error:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise AttachmentError(f"cannot write {path.name}: {error}") from error
    mark_as_from_outside(path)
    return path


# What Windows writes next to a file downloaded from the internet or taken
# out of an e-mail (the "Mark of the Web"): Word, Excel and the rest then open
# it in Protected View and Windows asks before running it.
ZONE_STREAM = ":Zone.Identifier"
ZONE_INTERNET = "[ZoneTransfer]\r\nZoneId=3\r\n"


def mark_as_from_outside(path: Path) -> bool:
    """Say on ``path`` that it came from outside this computer, as Outlook
    and the browsers do with an attachment: an attached file can come from
    anyone. Windows only; a disk that cannot keep the mark (a USB stick in
    FAT) is fine without it. Returns whether the mark was written."""
    if sys.platform != "win32":
        return False
    try:
        with open(f"{path}{ZONE_STREAM}", "w", encoding="ascii", newline="") as mark:
            mark.write(ZONE_INTERNET)
    except OSError:
        return False
    return True


def export(doc, keys, folder: str | Path) -> list[Path]:
    """Write the attached files ``keys`` into ``folder``, each with its own
    name (made safe, and «(2)» when there is a file of that name already).
    Returns where each one went."""
    folder = Path(folder)
    written = []
    for key in keys:
        attachment = _find(doc, key)
        data = data_of(doc, key)
        written.append(write_file(data, free_path(folder, attachment.file_name)))
    return written


def export_to(doc, key, target: str | Path) -> Path:
    """Write one attached file to exactly ``target`` (chosen by the user)."""
    return write_file(data_of(doc, key), Path(target))


def opened_root() -> Path:
    """Where the attached files opened from the program are put."""
    return Path(tempfile.gettempdir()) / OPENED_FOLDER


def forget_opened(hours: float = FORGET_OPENED_HOURS, now: float | None = None) -> int:
    """Delete the opened copies older than ``hours``. Returns how many folders went."""
    root = opened_root()
    now = time.time() if now is None else now
    gone = 0
    try:
        folders = list(root.iterdir())
    except OSError:
        return 0
    for folder in folders:
        try:
            if now - folder.stat().st_mtime < hours * 3600:
                continue
            for file in folder.iterdir():
                with contextlib.suppress(OSError):
                    os.chmod(file, stat.S_IWRITE | stat.S_IREAD)
            shutil.rmtree(folder)
            gone += 1
        except OSError:
            continue  # still open in another program: next time
    return gone


def export_to_open(doc, key, root: str | Path | None = None) -> Path:
    """A copy of the attached file to open with its program: in a folder of
    its own inside ``root`` (``opened_root``), read-only, so that its program
    says it is a copy (changes there do not go back into the PDF)."""
    attachment = _find(doc, key)
    if attachment.is_program:
        raise AttachmentError("programs are not opened from a PDF")
    folder = Path(root or opened_root()) / uuid.uuid4().hex[:12]
    try:
        folder.mkdir(parents=True)
    except OSError as error:
        raise AttachmentError(f"cannot make a folder to open it: {error}") from error
    path = write_file(data_of(doc, key), folder / safe_name(attachment.file_name))
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IREAD)
    return path


# ---- the orders ---------------------------------------------------------


def unique_name(taken, file_name: str) -> str:
    """The name under which a new file is kept in the document's list: its
    own, or «factura (2).xml» when another one is called so already."""
    taken = {name.lower() for name in taken}
    name = safe_name(file_name)
    stem, dot, ending = name.rpartition(".")
    if not dot or not stem:
        stem, ending = name, ""
    number = 2
    candidate = name
    while candidate.lower() in taken:
        candidate = f"{stem} ({number}).{ending}" if ending else f"{stem} ({number})"
        number += 1
    return candidate


def delete_embedded(doc, name: str) -> bool:
    """Take the file called ``name`` out of the document's list. False if
    it is not there. (PyMuPDF's ``embfile_del`` takes away the name of one
    file and the file of another for any file but the first one.)"""
    from pymupdf import mupdf

    for names, index in _leaves(_tree(doc)):
        if mupdf.pdf_to_text_string(mupdf.pdf_array_get(names, index)) == name:
            mupdf.pdf_array_delete(names, index + 1)  # its file
            mupdf.pdf_array_delete(names, index)  # its name
            return True
    return False


def _tidy_after_adding(doc, name: str, description: str) -> None:
    """What MuPDF leaves to set right after adding a file to the list.

    In a list with branches (/Kids) it puts the new file beside the branches,
    which the PDF standard does not allow: it goes into a branch of its own.
    An empty description is left out.
    """
    from pymupdf import mupdf

    pdf = _pdf(doc)
    tree = _tree(doc)
    names = mupdf.pdf_dict_get(tree, mupdf.PDF_ENUM_NAME_Names)
    kids = mupdf.pdf_dict_get(tree, mupdf.PDF_ENUM_NAME_Kids)
    if not description:
        for found, spec in _entries(doc):
            if found == name:
                mupdf.pdf_dict_del(spec, mupdf.PDF_ENUM_NAME_Desc)
    if names.m_internal and kids.m_internal and mupdf.pdf_is_array(kids):
        leaf = mupdf.pdf_new_dict(pdf, 2)
        mupdf.pdf_dict_put(leaf, mupdf.PDF_ENUM_NAME_Names, names)
        limits = mupdf.pdf_new_array(pdf, 2)
        first = mupdf.pdf_to_text_string(mupdf.pdf_array_get(names, 0))
        last = mupdf.pdf_to_text_string(
            mupdf.pdf_array_get(names, max(0, mupdf.pdf_array_len(names) - 2))
        )
        mupdf.pdf_array_push(limits, mupdf.pdf_new_text_string(first))
        mupdf.pdf_array_push(limits, mupdf.pdf_new_text_string(last))
        mupdf.pdf_dict_put(leaf, mupdf.PDF_ENUM_NAME_Limits, limits)
        mupdf.pdf_array_push(kids, mupdf.pdf_add_object(pdf, leaf))
        mupdf.pdf_dict_del(tree, mupdf.PDF_ENUM_NAME_Names)


def _set_page_mode(doc, value: tuple[str, str]) -> None:
    catalog = doc.pdf_catalog()
    kind, written = value
    doc.xref_set_key(catalog, "PageMode", written if kind != "null" else "null")


@dataclass(frozen=True)
class AddAttachment:
    """Attach a file to the document (its list, the paperclip of Adobe).

    ``name`` is its name in the document's list, chosen not to be taken
    (``unique_name``); ``file_name`` is what the file is called.
    """

    name: str
    file_name: str
    data: bytes
    description: str = ""

    attachment_change = True  # the window lists the attached files again

    def pages(self) -> list[int]:
        return []  # no page looks different

    def apply(self, doc) -> list[int]:
        if len(self.data) > MAX_SIZE:
            raise CommandError("the file is too big to attach")
        if self.name in embedded_names(doc):
            try:
                same = _embedded_data(doc, self.name) == self.data
            except AttachmentError:
                same = False
            if same:
                return []  # carried out before (and saved): recovered twice
            raise CommandError(f"there is another attached file called {self.name}")
        # MuPDF also tells the document to open with the list of attached
        # files in sight; it is left as it was: how the document opens elsewhere
        # is not ours to change.
        mode = doc.xref_get_key(doc.pdf_catalog(), "PageMode")
        try:
            doc.embfile_add(
                self.name,
                self.data,
                filename=self.file_name,
                ufilename=self.file_name,
                desc=self.description,
            )
            _tidy_after_adding(doc, self.name, self.description)
            _set_page_mode(doc, mode)
        except Exception as error:  # PyMuPDF raises several unrelated error types
            with contextlib.suppress(Exception):
                delete_embedded(doc, self.name)
            raise CommandError(f"cannot attach the file: {error}") from error
        return []

    def undo(self, doc) -> list[int]:
        try:
            delete_embedded(doc, self.name)
        except Exception as error:
            raise CommandError(f"cannot take the attached file away: {error}") from error
        return []

    def to_dict(self) -> dict:
        return {
            "what": "add_attachment",
            "name": self.name,
            "file_name": self.file_name,
            "data": base64.b64encode(self.data).decode("ascii"),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict) -> AddAttachment:
        return cls(
            str(data["name"]),
            str(data["file_name"]),
            base64.b64decode(data["data"]),
            str(data.get("description", "")),
        )


@dataclass(frozen=True)
class RemoveAttachment:
    """Take a file of the document's list away. Built with only its ``name``;
    the helper fills in the rest (``prepared``) so that Deshacer can put it
    back even after saving."""

    name: str
    file_name: str = ""
    data: bytes | None = None
    description: str = ""

    attachment_change = True

    def pages(self) -> list[int]:
        return []

    def prepared(self, doc) -> RemoveAttachment:
        if self.data is not None:
            return self
        try:
            found = _find(doc, (DOCUMENT, self.name))
            data = data_of(doc, found.key)
        except AttachmentError as error:
            raise CommandError(f"there is no attached file called {self.name}") from error
        return RemoveAttachment(self.name, found.file_name, data, found.description)

    def _as_added(self) -> AddAttachment:
        name = self.file_name or self.name
        return AddAttachment(self.name, name, self.data or b"", self.description)

    def apply(self, doc) -> list[int]:
        if self.data is None:
            raise CommandError("the order was not prepared")
        try:
            delete_embedded(doc, self.name)  # not there: taken before (and saved)
        except Exception as error:
            raise CommandError(f"cannot take the attached file away: {error}") from error
        return []

    def undo(self, doc) -> list[int]:
        return self._as_added().apply(doc)

    def to_dict(self) -> dict:
        return {
            "what": "remove_attachment",
            "name": self.name,
            "file_name": self.file_name,
            "data": None if self.data is None else base64.b64encode(self.data).decode("ascii"),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict) -> RemoveAttachment:
        written = data.get("data")
        return cls(
            str(data["name"]),
            str(data.get("file_name", "")),
            None if written is None else base64.b64decode(written),
            str(data.get("description", "")),
        )


def add_order(taken, path: str | Path, description: str = "") -> AddAttachment:
    """The order that attaches the file at ``path``, under a name not ``taken``."""
    path = Path(path)
    try:
        size = path.stat().st_size
        if size > MAX_SIZE:
            raise AttachmentError("too big")
        data = path.read_bytes()
    except OSError as error:
        raise AttachmentError(f"cannot read {path.name}: {error}") from error
    if len(data) > MAX_SIZE:
        raise AttachmentError("too big")
    return AddAttachment(unique_name(taken, path.name), path.name, data, description)


register_reader("add_attachment", AddAttachment.from_dict)
register_reader("remove_attachment", RemoveAttachment.from_dict)
