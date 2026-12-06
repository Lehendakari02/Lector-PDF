"""«Enviar por correo»: a new mail with the PDF attached (task R.10).

As Acrobat, Foxit and PDF-XChange do, the document is handed to the mail
program of Windows (Outlook, Thunderbird, eM Client…) through Simple MAPI:
it opens a new mail with the file attached and the person only writes to whom.
Nothing is sent by the program itself, and nothing goes to the Internet.

With a mail in the browser (Gmail, Outlook.com…), a web page cannot be given a
file, so the program opens a new mail there and the folder with the PDF
picked, ready to drag it into the mail (as Acrobat does with webmail).

A copy made for the mail (a lighter one, for instance) goes in a folder of the
program's data and is cleared after some days.
"""

import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from app.core.settings import Settings

# How to send. PROGRAM is the mail program of Windows; the rest open a new
# mail in the browser.
PROGRAM = "programa"
GMAIL = "gmail"
OUTLOOK_COM = "outlook"
MICROSOFT_365 = "microsoft365"
YAHOO = "yahoo"
OTHER = "otro"  # whatever opens the links «mailto:» (a program or a web mail)
CHOICES = (PROGRAM, GMAIL, OUTLOOK_COM, MICROSOFT_365, YAHOO, OTHER)
WEB_CHOICES = (GMAIL, OUTLOOK_COM, MICROSOFT_365, YAHOO, OTHER)

SETTING = "correo/enviar_con"  # one of CHOICES; missing: the program, if there is one
LIGHTER_SETTING = "correo/ofrecer_copia_ligera"  # offer a lighter copy of big files

# Most mail services take attachments up to 20-25 MB (Gmail and Outlook.com:
# 25 MB, Outlook at work: often 20 MB). Above this, a lighter copy is offered.
BIG = 20 * 1024 * 1024

FOLDER = "correo"  # copies made for the mail, in the program's data folder
KEEP_DAYS = 7

_COMPOSE = {
    GMAIL: "https://mail.google.com/mail/?view=cm&fs=1&su={subject}",
    OUTLOOK_COM: "https://outlook.live.com/mail/0/deeplink/compose?subject={subject}",
    MICROSOFT_365: "https://outlook.office.com/mail/deeplink/compose?subject={subject}",
    YAHOO: "https://compose.mail.yahoo.com/?subject={subject}",
    OTHER: "mailto:?subject={subject}",
}

# Answers of MAPISendMail.
SUCCESS = 0
USER_ABORT = 1  # the mail was closed without sending it: nothing to say
_MAPI_LOGON_UI = 0x00000001
_MAPI_DIALOG = 0x00000008


class MailError(Exception):
    """The mail program could not be reached."""


def choice(settings: Settings) -> str | None:
    """How the person sends mail, if they ever said it."""
    value = settings.get(SETTING)
    return value if value in CHOICES else None


def lighter_wanted(settings: Settings) -> bool:
    return settings.get(LIGHTER_SETTING, True) is not False


def subject_for(path: Path) -> str:
    """The subject the new mail starts with: the name of the document."""
    return Path(path).stem


def compose_url(service: str, subject: str) -> str:
    """The address that opens a new mail in ``service`` with ``subject``."""
    return _COMPOSE[service].format(subject=quote(subject, safe=""))


def default_program() -> str | None:
    """The name of the mail program of Windows that takes attachments from
    other programs (Simple MAPI), or None if there is none."""
    if sys.platform != "win32":
        return None
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"Software\Clients\Mail") as key:
                name = winreg.QueryValueEx(key, "")[0]
        except OSError:
            continue
        if isinstance(name, str) and name.strip():
            return _readable_name(name.strip())
    return None


def _readable_name(name: str) -> str:
    """«Microsoft Outlook» rather than the key's own spelling, when known."""
    known = {"microsoft outlook": "Outlook", "mozilla thunderbird": "Thunderbird"}
    return known.get(name.lower(), name)


def send_with_program(path: Path, subject: str, window: int = 0) -> int:
    """Open a new mail of the mail program with ``path`` attached.

    Returns the answer of MAPISendMailW (SUCCESS, USER_ABORT or an error
    number). Some programs (Outlook) only answer once the mail is sent or
    closed, so call it apart from the window. Raises MailError when Windows
    has no Simple MAPI at all.
    """
    if sys.platform != "win32":
        raise MailError("Simple MAPI is only on Windows")
    import ctypes
    from ctypes import wintypes

    class FileDesc(ctypes.Structure):
        _fields_ = [
            ("ulReserved", wintypes.ULONG),
            ("flFlags", wintypes.ULONG),
            ("nPosition", wintypes.ULONG),
            ("lpszPathName", wintypes.LPWSTR),
            ("lpszFileName", wintypes.LPWSTR),
            ("lpFileType", ctypes.c_void_p),
        ]

    class RecipDesc(ctypes.Structure):
        _fields_ = [
            ("ulReserved", wintypes.ULONG),
            ("ulRecipClass", wintypes.ULONG),
            ("lpszName", wintypes.LPWSTR),
            ("lpszAddress", wintypes.LPWSTR),
            ("ulEIDSize", wintypes.ULONG),
            ("lpEntryID", ctypes.c_void_p),
        ]

    class Message(ctypes.Structure):
        _fields_ = [
            ("ulReserved", wintypes.ULONG),
            ("lpszSubject", wintypes.LPWSTR),
            ("lpszNoteText", wintypes.LPWSTR),
            ("lpszMessageType", wintypes.LPWSTR),
            ("lpszDateReceived", wintypes.LPWSTR),
            ("lpszConversationID", wintypes.LPWSTR),
            ("flFlags", wintypes.ULONG),
            ("lpOriginator", ctypes.POINTER(RecipDesc)),
            ("nRecipCount", wintypes.ULONG),
            ("lpRecips", ctypes.POINTER(RecipDesc)),
            ("nFileCount", wintypes.ULONG),
            ("lpFiles", ctypes.POINTER(FileDesc)),
        ]

    try:
        mapi = ctypes.WinDLL("mapi32.dll")
        send = mapi.MAPISendMailW
    except (OSError, AttributeError) as error:
        raise MailError(str(error)) from error
    send.argtypes = [
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.POINTER(Message),
        wintypes.ULONG,
        wintypes.ULONG,
    ]
    send.restype = wintypes.ULONG

    path = Path(path).absolute()
    attached = FileDesc(0, 0, 0xFFFFFFFF, str(path), path.name, None)
    message = Message()
    message.lpszSubject = subject
    message.lpszNoteText = ""
    message.nFileCount = 1
    message.lpFiles = ctypes.pointer(attached)
    # A program called from a thread of its own needs COM ready there
    # (Outlook's Simple MAPI is a COM server).
    ole = ctypes.WinDLL("ole32.dll")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ready = ole.CoInitializeEx(None, 0x2) >= 0  # COINIT_APARTMENTTHREADED
    try:
        return int(send(0, window, ctypes.byref(message), _MAPI_LOGON_UI | _MAPI_DIALOG, 0))
    finally:
        if ready:
            ole.CoUninitialize()


def show_in_folder(path: Path) -> bool:
    """Open the folder of ``path`` with the file picked, to drag it."""
    path = Path(path).absolute()
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603, S607
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        arguments = ["-R", str(path)] if sys.platform == "darwin" else [str(path.parent)]
        subprocess.Popen([opener, *arguments])  # noqa: S603
        return True
    except OSError:
        return False


def copy_target(folder: Path, name: str) -> Path:
    """Where a copy for the mail goes: a folder of its own, so the file keeps
    the name of the document (the one the other person sees)."""
    place = Path(folder) / uuid.uuid4().hex[:12]
    place.mkdir(parents=True, exist_ok=True)
    return place / name


def tidy(folder: Path, days: int = KEEP_DAYS, now: float | None = None) -> int:
    """Remove the copies for the mail older than ``days``; return how many.

    A mail can still be open (or waiting in the outbox) for a while, so recent
    copies stay.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return 0
    limit = (time.time() if now is None else now) - days * 86400
    removed = 0
    for place in folder.iterdir():
        try:
            if place.stat().st_mtime >= limit:
                continue
            if place.is_dir():
                shutil.rmtree(place)
            else:
                os.remove(place)
            removed += 1
        except OSError:
            continue  # in use: next time
    return removed
