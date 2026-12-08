"""Offering the Linux program (the AppImage) to the desktop, to open PDFs (task 7.6).

An AppImage is one file that runs from wherever it is kept, so the desktop
does not know it until it is told. When the person asks for it (Ajustes →
General), this module writes the usual, per-user entry of a program
(``~/.local/share/applications``, the freedesktop.org standard that GNOME,
KDE, Xfce and the others read) with its icon, so the program shows in the
menu of applications and in «Abrir con», and chooses it for PDF files.

Only the person's own folders are touched (no administrator rights), and it
can be undone. If the AppImage is moved, the entry is corrected the next time
the program starts from its new place.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from app.core.updates import running_appimage

APP_ID = "io.github.lehendakari02.papiro-pdf"  # the same as in packaging/appimage.py
DESKTOP_NAME = f"{APP_ID}.desktop"
ICON_NAME = f"{APP_ID}.png"
MIME_TYPES = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
    "application/vnd.oasis.opendocument.text",
    "application/rtf",
    "application/epub+zip",
    "application/oxps",
)


def _data_home() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    return Path(base) if base else Path.home() / ".local" / "share"


def desktop_file() -> Path:
    return _data_home() / "applications" / DESKTOP_NAME


def icon_file() -> Path:
    return _data_home() / "icons" / "hicolor" / "256x256" / "apps" / ICON_NAME


def available() -> bool:
    """True where it makes sense: the AppImage, on Linux."""
    return sys.platform.startswith("linux") and running_appimage() is not None


def _quoted(path: Path) -> str:
    """A path as the freedesktop.org standard wants it inside ``Exec``."""
    text = str(path)
    for special in ("\\", '"', "`", "$"):
        text = text.replace(special, "\\" + special)
    return f'"{text}"'


def entry(appimage: Path) -> str:
    """The text of the program's entry for the desktop."""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Papiro PDF\n"
        "GenericName=Editor de PDF\n"
        "GenericName[en]=PDF editor\n"
        "Comment=Lee, anota, rellena, firma y organiza tus PDF\n"
        "Comment[en]=Read, annotate, fill in, sign and organise your PDFs\n"
        f"Exec={_quoted(appimage)} %F\n"
        f"TryExec={appimage}\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Office;Viewer;\n"
        f"MimeType={';'.join(MIME_TYPES)};\n"
        "StartupWMClass=Papiro-PDF\n"
    )


def _run(*command: str) -> bool:
    if shutil.which(command[0]) is None:
        return False
    try:
        return subprocess.run(command, capture_output=True, timeout=30, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def is_installed() -> bool:
    return desktop_file().is_file()


def install(appimage: Path | None = None, make_default: bool = True) -> bool:
    """Write the entry and the icon, and choose the program for PDF files.

    Returns False if the entry could not be written. Choosing it for PDF files
    is asked of the desktop (``xdg-mime``); where that tool is missing, the
    program is still in «Abrir con».
    """
    appimage = appimage or running_appimage()
    if appimage is None:
        return False
    try:
        desktop_file().parent.mkdir(parents=True, exist_ok=True)
        desktop_file().write_text(entry(appimage), encoding="utf-8")
        inside = Path(os.environ.get("APPDIR", "")) / ICON_NAME
        if os.environ.get("APPDIR") and inside.is_file():
            icon_file().parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(inside, icon_file())
    except OSError:
        return False
    _run("update-desktop-database", str(desktop_file().parent))
    if make_default:
        _run("xdg-mime", "default", DESKTOP_NAME, "application/pdf")
    return True


def uninstall() -> bool:
    """Take the entry and the icon away. The desktop then offers its other programs."""
    try:
        desktop_file().unlink(missing_ok=True)
        icon_file().unlink(missing_ok=True)
    except OSError:
        return False
    _run("update-desktop-database", str(desktop_file().parent))
    return True


def refresh(appimage: Path | None = None) -> bool:
    """If the entry exists and points elsewhere (the AppImage was moved), correct it.

    Run when the program starts. Returns True if it was corrected.
    """
    appimage = appimage or running_appimage()
    if appimage is None or not is_installed():
        return False
    try:
        if desktop_file().read_text(encoding="utf-8") == entry(appimage):
            return False
    except OSError:
        return False
    return install(appimage, make_default=False)
