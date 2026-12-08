"""Turning Office documents into PDF with the programs the computer has.

When Microsoft Office is installed, Word, Excel or PowerPoint write the PDF
themselves, as they do with «Guardar como PDF», so it looks exactly as in
them; Acrobat and Foxit do the same. They are reached through COM (see
``wia``, no library needed), hidden, read-only and without asking anything:
a document with a password fails instead of showing a window. When the
person has those programs open with their own documents, they are left as
they were.

Without Office, LibreOffice (free) is used if it is installed. Without
either, ``other_formats`` falls back to the program's own readers.

Everything here works only on Windows (LibreOffice also elsewhere); each
call runs in a thread of its own and gives up after ``TIME_LIMIT`` seconds.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from app.core import wia

TIME_LIMIT = 180.0
WORD, EXCEL, POWERPOINT = "Word.Application", "Excel.Application", "PowerPoint.Application"
_WRONG_PASSWORD = "papiro-pdf-sin-clave"  # a document without a password ignores it
_IS_WINDOWS = sys.platform == "win32"
_found: dict[str, bool] = {}


class AppError(Exception):
    """The program could not write the PDF."""


def has_office_app(program_id: str) -> bool:
    """True if the Office program (``WORD``, ``EXCEL``, ``POWERPOINT``) is installed."""
    if not _IS_WINDOWS:
        return False
    if program_id not in _found:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{program_id}\CLSID"):
                _found[program_id] = True
        except OSError:
            _found[program_id] = False
    return _found[program_id]


def libreoffice() -> Path | None:
    """Where LibreOffice's program is, if it is installed."""
    candidates: list[Path] = []
    if _IS_WINDOWS:
        with contextlib.suppress(OSError):
            import winreg

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                with (
                    contextlib.suppress(OSError),
                    winreg.OpenKey(hive, r"SOFTWARE\LibreOffice\UNO\InstallPath") as key,
                ):
                    candidates.append(Path(winreg.QueryValueEx(key, "")[0]) / "soffice.exe")
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            folder = os.environ.get(variable)
            if folder:
                candidates.append(Path(folder) / "LibreOffice" / "program" / "soffice.exe")
    else:
        for name in ("soffice", "libreoffice"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
        # On a Mac: in Aplicaciones, for everybody or only for this person.
        for applications in (Path("/Applications"), Path.home() / "Applications"):
            candidates.append(applications / "LibreOffice.app" / "Contents" / "MacOS" / "soffice")
    return next((path for path in candidates if path.is_file()), None)


def _in_thread(job, time_limit: float):
    """Run ``job`` in a thread of its own; its answer, or ``AppError``."""
    answer: dict = {}

    def run() -> None:
        try:
            answer["value"] = job()
        except BaseException as error:  # noqa: BLE001 - passed on to the caller
            answer["error"] = error

    thread = threading.Thread(target=run, name="office-to-pdf", daemon=True)
    thread.start()
    thread.join(time_limit)
    if thread.is_alive():
        raise AppError("the program did not answer in time")
    if "error" in answer:
        error = answer["error"]
        raise AppError(f"{type(error).__name__}: {error}") from error
    return answer.get("value")


def _count(collection) -> int:
    try:
        return int(collection.get("Count") or 0)
    except wia.ComError:
        return 0


def _with_office(program_id: str, source: Path, target: Path) -> None:
    with wia.com_thread():
        app = wia.create(program_id)
        if program_id == WORD:
            documents = app.get("Documents")
            busy = _count(documents) > 0
            with contextlib.suppress(wia.ComError):
                app.put("DisplayAlerts", 0)
            document = documents.call("Open", str(source), False, True, False, _WRONG_PASSWORD)
            try:
                document.call("ExportAsFixedFormat", str(target), 17)  # wdExportFormatPDF
            finally:
                with contextlib.suppress(wia.ComError):
                    document.call("Close", 0)  # without saving
            if not busy and _count(documents) == 0:
                with contextlib.suppress(wia.ComError):
                    app.call("Quit", 0)
        elif program_id == EXCEL:
            books = app.get("Workbooks")
            busy = _count(books) > 0
            with contextlib.suppress(wia.ComError):
                app.put("DisplayAlerts", False)
            book = books.call("Open", str(source), 0, True, 5, _WRONG_PASSWORD)
            try:
                book.call("ExportAsFixedFormat", 0, str(target))  # xlTypePDF
            finally:
                with contextlib.suppress(wia.ComError):
                    book.call("Close", False)
            if not busy and _count(books) == 0:
                with contextlib.suppress(wia.ComError):
                    app.call("Quit")
        else:
            presentations = app.get("Presentations")
            busy = _count(presentations) > 0
            # Read-only, not as a new one, and without a window.
            presentation = presentations.call("Open", str(source), -1, 0, 0)
            try:
                presentation.call("SaveAs", str(target), 32)  # ppSaveAsPDF
            finally:
                with contextlib.suppress(wia.ComError):
                    presentation.call("Close")
            if not busy and _count(presentations) == 0:
                with contextlib.suppress(wia.ComError):
                    app.call("Quit")


def convert_with_office(program_id: str, source: Path, target: Path) -> None:
    """Have Word, Excel or PowerPoint write ``source`` as the PDF ``target``.

    Office adds «.pdf» to a name that does not end so (the caller writes to a
    temporary ``….tmp``), so it writes into a folder of its own, to a name
    ending in «.pdf», and the result is moved to ``target`` afterwards.
    """
    if not has_office_app(program_id):
        raise AppError(f"{program_id} is not installed")
    target.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="papiro-pdf-", ignore_cleanup_errors=True) as work:
        written = Path(work) / "documento.pdf"
        _in_thread(lambda: _with_office(program_id, source, written), TIME_LIMIT)
        if not written.is_file() or written.stat().st_size == 0:
            raise AppError("no PDF was written")
        shutil.move(written, target)


def convert_with_libreoffice(source: Path, target: Path, suffix: str) -> None:
    """Have LibreOffice write ``source`` as the PDF ``target``.

    The document is copied first with the ending of what it is (``suffix``),
    so that a Word document named «.pdf» is not taken for a PDF, and
    LibreOffice runs with a profile of its own, so that it works even when
    the person has it open."""
    program = libreoffice()
    if program is None:
        raise AppError("LibreOffice is not installed")
    with tempfile.TemporaryDirectory(prefix="papiro-pdf-lo-") as folder:
        work = Path(folder)
        copy = work / f"documento{suffix}"
        shutil.copyfile(source, copy)
        profile = (work / "perfil").as_uri()
        command = [
            str(program),
            f"-env:UserInstallation={profile}",
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(work / "pdf"),
            str(copy),
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(
                command,
                capture_output=True,
                timeout=TIME_LIMIT,
                check=False,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise AppError(str(error)) from error
        written = work / "pdf" / "documento.pdf"
        if not written.is_file() or written.stat().st_size == 0:
            raise AppError("LibreOffice wrote no PDF")
        shutil.move(str(written), target)
