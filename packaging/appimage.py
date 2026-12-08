"""Put the Linux program in an AppImage, one file that runs without installing (task 7.6).

Usage on Linux (from the repository root), after ``packaging/build.py``:
    python packaging/appimage.py TOOLS_FOLDER OUTPUT.AppImage

An AppImage is the program's folder packed in a compressed image, behind a
small starter (the "runtime") that opens it when the file is run. Most
Linux systems run it with a double click, with nothing to install: the
runtime used here carries what it needs (no «libfuse2», which recent Ubuntu
versions no longer bring).

The two pieces come from the AppImage project on GitHub (MIT licence) and
are checked against the fingerprints written here: if they change, the
build stops, and someone looks at the new version before writing its
fingerprint. Neither goes inside the program.
"""

import hashlib
import os
import shutil
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM_NAME = "Papiro-PDF"
APP_ID = "io.github.lehendakari02.papiro-pdf"  # the same name as on the Mac
BUILT = ROOT / "dist" / PROGRAM_NAME
APPDIR = ROOT / "build" / f"{PROGRAM_NAME}.AppDir"

TOOL_URL = (
    "https://github.com/AppImage/appimagetool/releases/download/continuous/"
    "appimagetool-x86_64.AppImage"
)
RUNTIME_URL = (
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"
)
# Fingerprints (SHA-256) of the versions looked at. Empty: print it and stop.
TOOL_SHA256 = "e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03"
RUNTIME_SHA256 = "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46"

DESKTOP_ENTRY = f"""[Desktop Entry]
Type=Application
Name=Papiro PDF
GenericName=Editor de PDF
GenericName[en]=PDF editor
GenericName[ca]=Editor de PDF
GenericName[eu]=PDF editorea
GenericName[gl]=Editor de PDF
Comment=Lee, anota, rellena, firma y organiza tus PDF
Comment[en]=Read, annotate, fill in, sign and organise your PDFs
Comment[ca]=Llegeix, anota, emplena, signa i organitza els teus PDF
Comment[eu]=Irakurri, oharrak jarri, bete, sinatu eta antolatu zure PDFak
Comment[gl]=Le, anota, enche, asina e organiza os teus PDF
Exec={PROGRAM_NAME} %F
Icon={APP_ID}
Terminal=false
Categories=Office;Viewer;
MimeType=application/pdf;
Keywords=PDF;editor;firmar;subrayar;formulario;
StartupWMClass={PROGRAM_NAME}
"""

APP_RUN = f"""#!/bin/sh
# Starts Papiro PDF from inside the AppImage.
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/{PROGRAM_NAME}/{PROGRAM_NAME}" "$@"
"""


def fetch(url: str, target: Path, fingerprint: str) -> str:
    """Download ``url`` once into ``target``. Returns what is wrong with it, if anything."""
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as answer:
            target.write_bytes(answer.read())
    found = hashlib.sha256(target.read_bytes()).hexdigest()
    if found != fingerprint:
        target.unlink()  # never kept in the cache
        return (
            f"{target.name} is not the version looked at (SHA-256 {found}, expected "
            f"{fingerprint or 'none yet'})."
        )
    target.chmod(target.stat().st_mode | stat.S_IXUSR)
    return ""


def draw_icon(target: Path, pixels: int = 256) -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "packaging")]
    from make_images import png_bytes, render
    from PySide6.QtGui import QGuiApplication

    from app.ui import icons

    app = QGuiApplication.instance() or QGuiApplication(["appimage", "-platform", "offscreen"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png_bytes(render(icons.LOGO, pixels)))
    del app


def make_appdir() -> Path:
    """The folder that goes inside the AppImage, as the AppImage tools want it."""
    if not (BUILT / PROGRAM_NAME).is_file():
        raise SystemExit(f"Build the program first: {BUILT / PROGRAM_NAME} is missing.")
    shutil.rmtree(APPDIR, ignore_errors=True)
    shutil.copytree(BUILT, APPDIR / "usr" / "lib" / PROGRAM_NAME, symlinks=True)
    run = APPDIR / "AppRun"
    run.write_text(APP_RUN, encoding="utf-8")
    run.chmod(0o755)
    (APPDIR / f"{APP_ID}.desktop").write_text(DESKTOP_ENTRY, encoding="utf-8")
    applications = APPDIR / "usr" / "share" / "applications"
    applications.mkdir(parents=True)
    shutil.copyfile(APPDIR / f"{APP_ID}.desktop", applications / f"{APP_ID}.desktop")
    icon = APPDIR / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps" / f"{APP_ID}.png"
    draw_icon(icon)
    shutil.copyfile(icon, APPDIR / f"{APP_ID}.png")
    (APPDIR / ".DirIcon").symlink_to(f"{APP_ID}.png")
    return APPDIR


def main() -> int:
    if len(sys.argv) != 3 or not sys.platform.startswith("linux"):
        print(__doc__)
        return 2
    tools, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    tool, runtime = tools / "appimagetool-x86_64.AppImage", tools / "runtime-x86_64"
    problems = [
        problem
        for problem in (
            fetch(TOOL_URL, tool, TOOL_SHA256),
            fetch(RUNTIME_URL, runtime, RUNTIME_SHA256),
        )
        if problem
    ]
    if problems:
        print("\n".join(problems))
        print("Check the new versions, then write their fingerprints in packaging/appimage.py.")
        return 1
    appdir = make_appdir()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    environment = dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1")
    subprocess.run(
        [str(tool), "--no-appstream", "--runtime-file", str(runtime), str(appdir), str(output)],
        check=True,
        env=environment,
        cwd=ROOT,
    )
    output.chmod(0o755)
    print(f"{output.name}: {output.stat().st_size / 1_000_000:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
