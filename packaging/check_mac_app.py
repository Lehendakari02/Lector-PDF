"""Install the Mac program from its ``.dmg`` and use it as a person would (task 7.3).

Usage on a Mac (from the repository root), after ``packaging/dmg.py``:
    python packaging/check_mac_app.py PATH_TO_DMG FIRST_PDF SECOND_PDF SCREENSHOT_FOLDER

Nobody on the project has a Mac, so the GitHub Mac does the steps of
``docs/probar-en-mac.md`` that need no hands:

1. Opens the ``.dmg`` and checks it holds the program and «Aplicaciones».
2. Copies the program to /Applications, as dragging it there does.
3. Checks the Mac offers it to open PDF files («Abrir con»).
4. Opens a PDF with it the way the Finder does (``open``), while closed and
   while open: the file arrives as a message from the system, not as an argument.
5. Quits it the way the Dock and the menu do, and starts it again: the tabs of
   the last time come back.
6. Pictures every screen (each mode, light and dark, Ajustes, the help).
7. Checks the program wrote no errors in its error log.

Screenshots of each step go to SCREENSHOT_FOLDER, for people to look at.
The program keeps its data in the usual folder of the user that runs this:
use a machine made for the check (GitHub's), not your own Mac.
"""

import base64
import ctypes
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BUNDLE_ID = "io.github.lehendakari02.papiro-pdf"
APP_NAME = "Papiro-PDF.app"
INSTALLED = Path("/Applications") / APP_NAME
DATA = Path.home() / "Library" / "Application Support" / "Papiro-PDF"
SETTINGS = DATA / "ajustes.json"
ERROR_LOG = DATA / "errores.jsonl"
WAIT_SECONDS = 90
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)


class CheckFailed(Exception):
    pass


def run(*command: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def install_from(dmg: Path) -> None:
    mount = Path(tempfile.mkdtemp(prefix="papiro-dmg-"))
    result = run("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(dmg))
    if result.returncode != 0:
        raise CheckFailed(f"The .dmg does not open: {result.stderr.strip()}")
    try:
        app = mount / APP_NAME
        shortcut = mount / "Applications"
        if not (app / "Contents" / "MacOS" / "Papiro-PDF").is_file():
            raise CheckFailed("The .dmg does not hold the program.")
        if not shortcut.is_symlink() or str(shortcut.readlink()) != "/Applications":
            raise CheckFailed("The .dmg has no shortcut to «Aplicaciones».")
        if INSTALLED.exists():
            run("rm", "-rf", str(INSTALLED))
        copied = run("ditto", str(app), str(INSTALLED))
        if copied.returncode != 0:
            raise CheckFailed(f"The program cannot be copied to /Applications: {copied.stderr}")
    finally:
        run("hdiutil", "detach", str(mount), "-force")
    verified = run("codesign", "--verify", "--deep", "--strict", str(INSTALLED))
    if verified.returncode != 0:
        raise CheckFailed(f"The installed program is damaged: {verified.stderr.strip()}")
    print("Installed from the .dmg in /Applications.")


def pdf_viewers() -> list[str]:
    """Bundle identifiers of the programs the Mac offers for PDF files."""
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_uint32,
    ]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    services.LSCopyAllRoleHandlersForContentType.restype = ctypes.c_void_p
    services.LSCopyAllRoleHandlersForContentType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    utf8 = 0x08000100
    roles_all = 0xFFFFFFFF  # viewers and editors: the program says it is an editor
    pdf = cf.CFStringCreateWithCString(None, b"com.adobe.pdf", utf8)
    handlers = services.LSCopyAllRoleHandlersForContentType(pdf, roles_all)
    cf.CFRelease(pdf)
    if not handlers:
        return []
    found = []
    buffer = ctypes.create_string_buffer(512)
    for index in range(cf.CFArrayGetCount(handlers)):
        if cf.CFStringGetCString(cf.CFArrayGetValueAtIndex(handlers, index), buffer, 512, utf8):
            found.append(buffer.value.decode().lower())
    cf.CFRelease(handlers)
    return found


def check_open_with() -> None:
    run(LSREGISTER, "-f", str(INSTALLED))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if BUNDLE_ID in pdf_viewers():
            print("The Mac offers the program to open PDF files.")
            return
        time.sleep(1)
    raise CheckFailed(f"The Mac does not offer the program for PDF files: {pdf_viewers()}")


def open_tabs() -> list[str]:
    try:
        stored = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [Path(p).name for p in stored.get("sesion", {}).get("abiertos", [])]


def running() -> bool:
    return run("pgrep", "-f", f"{APP_NAME}/Contents/MacOS/Papiro-PDF").returncode == 0


def wait_until(test, what: str, seconds: float = WAIT_SECONDS) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(0.5)
    raise CheckFailed(f"Waited {seconds:.0f} s for: {what}.")


def open_like_the_finder(*documents: Path) -> None:
    result = run("open", "-a", str(INSTALLED), *(str(d) for d in documents))
    if result.returncode != 0:
        raise CheckFailed(f"«open» failed: {result.stderr.strip()}")


def screenshot(folder: Path, name: str) -> None:
    time.sleep(3)  # let the page be drawn
    picture = folder / f"{name}.png"
    result = run("screencapture", "-x", str(picture))
    if result.returncode != 0:
        print(f"No screenshot {name}: {result.stderr.strip()}")
        return
    print_picture(picture)


def print_picture(picture: Path) -> None:
    """In the log, small, for whoever can read the log but not download files."""
    name = picture.stem
    small = picture.with_suffix(".jpg")
    run(
        "sips",
        "-Z",
        "1400",
        "-s",
        "format",
        "jpeg",
        "-s",
        "formatOptions",
        "60",
        str(picture),
        "--out",
        str(small),
    )
    if small.is_file():
        print(f"=== screenshot {name} ===")
        print(base64.b64encode(small.read_bytes()).decode("ascii"))
        print(f"=== end {name} ===")


def quit_like_the_dock() -> None:
    result = run("osascript", "-e", f'tell application id "{BUNDLE_ID}" to quit', timeout=60)
    # Qt answers the Mac "not now" (-128, «User canceled») and then ends by
    # itself once every window has agreed to close: what counts is that it ends.
    try:
        wait_until(lambda: not running(), "the program to end after «Salir»", 30)
    except CheckFailed as problem:
        raise CheckFailed(f"{problem} osascript said: {result.stderr.strip()}") from None
    print("It ends with «Salir», as from the Dock.")


def check_screens(shots: Path, document: Path) -> None:
    """Every screen (each mode, Ajustes, the help…), pictured by the program."""
    stored = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.is_file() else {}
    stored["idioma"] = "es"  # GitHub's Mac speaks English; the pictures, in Spanish
    SETTINGS.write_text(json.dumps(stored), encoding="utf-8")
    folder = shots / "pantallas"
    result = run(
        str(INSTALLED / "Contents" / "MacOS" / "Papiro-PDF"),
        "--screen-tour",
        str(folder),
        str(document),
        timeout=WAIT_SECONDS * 3,
    )
    print(result.stdout + result.stderr)
    if result.returncode != 0:
        raise CheckFailed(f"The screen tour ended with code {result.returncode}.")
    for picture in sorted(folder.glob("*.png")):
        print_picture(picture)
    print("Every screen pictured.")


def check_error_log() -> None:
    if ERROR_LOG.is_file() and ERROR_LOG.read_text(encoding="utf-8").strip():
        raise CheckFailed(f"The program wrote errors:\n{ERROR_LOG.read_text(encoding='utf-8')}")
    print("No errors in the program's error log.")


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)  # in order, next to GitHub's own lines
    if len(sys.argv) != 5 or sys.platform != "darwin":
        print(__doc__)
        return 2
    dmg, first, second = (Path(arg).resolve() for arg in sys.argv[1:4])
    shots = Path(sys.argv[4])
    shots.mkdir(parents=True, exist_ok=True)
    if running():
        print("Papiro PDF is already running: close it first.")
        return 2
    SETTINGS.unlink(missing_ok=True)
    ERROR_LOG.unlink(missing_ok=True)
    try:
        install_from(dmg)
        check_open_with()

        open_like_the_finder(first)
        wait_until(lambda: open_tabs() == [first.name], f"{first.name} open")
        screenshot(shots, "1-abrir-un-pdf")
        print("A PDF opened from the Finder starts the program with it.")

        open_like_the_finder(second)
        wait_until(lambda: open_tabs() == [first.name, second.name], f"{second.name} added")
        screenshot(shots, "2-abrir-otro-pdf")
        print("Another PDF opened from the Finder joins the window already open.")

        quit_like_the_dock()
        result = run("open", "-a", str(INSTALLED))
        if result.returncode != 0:
            raise CheckFailed(f"It does not start again: {result.stderr.strip()}")
        wait_until(running, "the program to start again")
        time.sleep(5)
        if open_tabs() != [first.name, second.name]:
            raise CheckFailed(f"The tabs of the last time did not come back: {open_tabs()}")
        screenshot(shots, "3-vuelven-las-pestanas")
        print("Started again, the tabs of the last time come back.")
        quit_like_the_dock()
        check_screens(shots, first)
        check_error_log()
    except CheckFailed as problem:
        print(problem)
        screenshot(shots, "fallo")
        return 1
    finally:
        if running():
            run("pkill", "-f", f"{APP_NAME}/Contents/MacOS/Papiro-PDF")
    print("The program installed from the .dmg works as from the Finder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
