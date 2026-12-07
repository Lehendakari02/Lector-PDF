"""Where the program keeps its own files (settings, recovery journal, versions).

Installed version: the user's local application data folder
(``%LOCALAPPDATA%`` on Windows, ``~/Library/Application Support`` on a Mac and
``$XDG_DATA_HOME`` or ``~/.local/share`` on Linux).
Portable version: a folder next to the program, never ``%APPDATA%``, so it can
run from a USB stick or a work computer without leaving anything behind.
A build is portable when the file ``portable.txt`` sits next to the program.
"""

import os
import sys
from pathlib import Path

DATA_FOLDER_NAME = "Papiro-PDF"
OLD_DATA_FOLDER_NAME = "Lector-PDF"  # the program's name until version 1.2.0
PORTABLE_MARKER = "portable.txt"
PORTABLE_DATA_FOLDER = "datos"


def is_packaged() -> bool:
    """True when running as the built Windows program, not from source code."""
    return bool(getattr(sys, "frozen", False))


def program_dir() -> Path:
    """Folder that contains the program (the ``.exe``, or the source code)."""
    if is_packaged():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resources_dir() -> Path:
    """Folder with the files that go along with the program (licences…).

    Next to the program on Windows; inside ``Papiro-PDF.app/Contents/Resources``
    on a Mac, where Apple wants them (the program itself is in ``Contents/MacOS``).
    """
    if is_packaged() and sys.platform == "darwin":
        return program_dir().parent / "Resources"
    return program_dir()


def is_portable() -> bool:
    """True for the portable version (see the module description)."""
    return is_packaged() and (program_dir() / PORTABLE_MARKER).is_file()


def _data_root() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) if base else Path.home() / "AppData" / "Local"
    if sys.platform == "darwin":
        # Where every Mac program keeps its own files (Fase 7).
        return Path.home() / "Library" / "Application Support"
    base = os.environ.get("XDG_DATA_HOME")
    return Path(base) if base else Path.home() / ".local" / "share"


def data_dir() -> Path:
    """Folder for the program's own files. It is not created here.

    If the folder of the old name is still there and the new one is not (it
    could not be renamed, see ``move_old_data``), the old one is used: nothing
    of what the user had is left behind.
    """
    if is_portable():
        return program_dir() / PORTABLE_DATA_FOLDER
    root = _data_root()
    new, old = root / DATA_FOLDER_NAME, root / OLD_DATA_FOLDER_NAME
    if not new.exists() and old.is_dir():
        return old
    return new


def move_old_data() -> bool:
    """Rename the data folder of the versions called Lector-PDF to the new name.

    Done once, when the program starts. True if it was moved. The portable
    version keeps its ``datos`` folder, so it has nothing to move.
    """
    if is_portable():
        return False
    root = _data_root()
    new, old = root / DATA_FOLDER_NAME, root / OLD_DATA_FOLDER_NAME
    if new.exists() or not old.is_dir():
        return False
    try:
        os.rename(old, new)
    except OSError:
        return False  # in use or not allowed: data_dir() keeps using the old one
    return True
