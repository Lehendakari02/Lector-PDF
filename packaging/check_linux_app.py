"""Use the Linux AppImage as a person would (task 7.6).

Usage on Linux (from the repository root), after ``packaging/appimage.py``,
inside a graphic session with a window manager (on GitHub: Xvfb and Openbox):
    python packaging/check_linux_app.py PATH_TO_APPIMAGE FIRST_PDF SECOND_PDF SCREENSHOT_FOLDER

Nobody on the project uses Linux every day, so GitHub's Linux does the
steps that need no hands:

1. Runs the AppImage as it is downloaded (a single file), with a PDF.
2. Runs it again with another PDF while open: it joins the same window.
3. Closes the window the way the close button does, and runs it again
   with nothing: the tabs of the last time come back.
4. Checks the program wrote no errors in its error log.
5. «Actualizar ahora»: this AppImage, run as the new version, takes the
   place of an old one, keeps the old one aside and the result starts.
6. «Escanear» (task 7.8), when SANE has a scanner (on GitHub, the made-up
   "test" scanner of SANE): opens the window with keys (``xdotool``), scans
   a sheet from the glass and makes the PDF, which opens in a tab.

The program keeps its data under a home folder made for the check.
Screenshots of each step go to SCREENSHOT_FOLDER, for people to look at.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WAIT_SECONDS = 90
WINDOW_TITLE = "Papiro PDF"


class CheckFailed(Exception):
    pass


def run(*command: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


class Program:
    def __init__(self, appimage: Path) -> None:
        self.appimage = appimage
        home = Path(tempfile.mkdtemp(prefix="papiro-home-"))
        self.home = home
        # As on a Linux in Spanish: the screenshots are for people who read it.
        self.environment = {
            **os.environ,
            "HOME": str(home),
            "LANGUAGE": "es",
            "LANG": "es_ES.UTF-8",
        }
        self.environment.pop("XDG_DATA_HOME", None)
        data = home / ".local" / "share" / "Papiro-PDF"
        self.settings = data / "ajustes.json"
        self.error_log = data / "errores.jsonl"
        self.running: subprocess.Popen | None = None

    def start(self, *documents: Path) -> None:
        self.running = subprocess.Popen(
            [str(self.appimage), *(str(d) for d in documents)], env=self.environment
        )

    def start_again(self, *documents: Path) -> int:
        """A second start, while the first is open: it hands over and ends."""
        try:
            second = subprocess.run(
                [str(self.appimage), *(str(d) for d in documents)],
                env=self.environment,
                timeout=WAIT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise CheckFailed("The second start did not end: it opened its own window.") from None
        return second.returncode

    def open_tabs(self) -> list[str]:
        try:
            stored = json.loads(self.settings.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [Path(p).name for p in stored.get("sesion", {}).get("abiertos", [])]

    def ended(self) -> bool:
        return self.running is None or self.running.poll() is not None

    def close_window(self) -> None:
        """Ask the window manager to close the window, as its close button does."""
        result = run("wmctrl", "-c", WINDOW_TITLE)
        try:
            wait_until(self.ended, "the program to end after closing its window", 30)
        except CheckFailed as problem:
            raise CheckFailed(f"{problem} wmctrl said: {result.stderr.strip()}") from None
        if self.running.returncode != 0:
            raise CheckFailed(f"It ended with code {self.running.returncode}.")
        print("It ends when its window is closed.")

    def stop(self) -> None:
        if not self.ended():
            self.running.kill()
            self.running.wait(30)


def wait_until(test, what: str, seconds: float = WAIT_SECONDS) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(0.5)
    raise CheckFailed(f"Waited {seconds:.0f} s for: {what}.")


def screenshot(folder: Path, name: str) -> None:
    time.sleep(3)  # let the page be drawn
    picture = folder / f"{name}.png"
    result = run("import", "-window", "root", str(picture))
    if result.returncode != 0:
        print(f"No screenshot {name}: {result.stderr.strip()}")
        return
    print_picture(picture)


def print_picture(picture: Path) -> None:
    """In the log, small, for whoever can read the log but not download files."""
    name = picture.stem
    small = picture.with_suffix(".jpg")
    run("convert", str(picture), "-resize", "1400x1400>", "-quality", "60", str(small))
    if small.is_file():
        print(f"=== screenshot {name} ===")
        print(base64.b64encode(small.read_bytes()).decode("ascii"))
        print(f"=== end {name} ===")


def keys(*steps: str) -> None:
    """Keys to the window that has the focus (``xdotool``)."""
    for step in steps:
        if step.startswith("type:"):
            run("xdotool", "type", "--delay", "60", step[5:])
        else:
            run("xdotool", "key", step)
        time.sleep(0.8)


def window_open(title: str) -> bool:
    return bool(run("xdotool", "search", "--name", f"^{title}$").stdout.strip())


def check_scan(program: Program, shots: Path) -> None:
    """«Escanear» from the feature search, one sheet from the glass, «Crear
    PDF», and the name offered in the save window: the PDF opens."""
    found = run("xdotool", "search", "--name", WINDOW_TITLE).stdout.split()
    if not found:
        raise CheckFailed("No window to scan from.")
    run("xdotool", "windowactivate", "--sync", found[-1])
    keys("ctrl+k", "type:Escanear", "Return")
    wait_until(lambda: window_open("Escanear"), "the window «Escanear»", 30)
    time.sleep(5)  # it looks for the scanners
    screenshot(shots, "4-escanear")
    keys("Return")  # «Escanear», the button ready
    time.sleep(8)
    screenshot(shots, "5-hoja-escaneada")
    keys("Return")  # «Crear PDF»
    time.sleep(3)
    screenshot(shots, "6-guardar-como")
    keys("Return")  # the name offered in the save window
    made: list[Path] = []

    def pdf_made() -> bool:
        made[:] = sorted(program.home.rglob("Escaneado*.pdf"))
        return bool(made)

    wait_until(pdf_made, "the scanned PDF", 60)
    time.sleep(6)  # it opens and its text is looked for
    screenshot(shots, "7-pdf-escaneado")
    keys("ctrl+s")  # its recognised text, saved: closing asks nothing
    time.sleep(2)
    if window_open("El documento está en una carpeta temporal"):  # the home of the check
        keys("Tab", "Return")  # «Guardar aquí de todos modos»
        time.sleep(3)
    print(f"It scans a sheet into {made[0].name}.")


def check_screens(program: Program, shots: Path, document: Path) -> None:
    """Every screen (each mode, Ajustes, the help…), pictured by the program."""
    folder = shots / "pantallas"
    result = subprocess.run(
        [str(program.appimage), "--screen-tour", str(folder), str(document)],
        env=program.environment,
        capture_output=True,
        text=True,
        timeout=WAIT_SECONDS * 3,
        check=False,
    )
    print(result.stdout + result.stderr)
    if result.returncode != 0:
        raise CheckFailed(f"The screen tour ended with code {result.returncode}.")
    for picture in sorted(folder.glob("*.png")):
        print_picture(picture)
    print("Every screen pictured.")


def check_update(appimage: Path) -> None:
    home = Path(tempfile.mkdtemp(prefix="papiro-home-"))
    environment = {**os.environ, "HOME": str(home)}
    environment.pop("XDG_DATA_HOME", None)
    old = home / "Descargas" / "Papiro-PDF.AppImage"
    old.parent.mkdir()
    old.write_text("vieja", encoding="utf-8")
    old.chmod(0o755)
    result = subprocess.run(
        [str(appimage), "--apply-update", str(old), "0", "--no-start"],
        env=environment,
        timeout=WAIT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise CheckFailed(f"The update ended with code {result.returncode}.")
    if old.read_bytes() != appimage.read_bytes():
        raise CheckFailed("The new AppImage did not take the place of the old one.")
    kept = home / ".local" / "share" / "Papiro-PDF" / "actualizacion" / "anterior" / old.name
    if not kept.is_file() or kept.read_text(encoding="utf-8") != "vieja":
        raise CheckFailed("The old AppImage was not kept aside.")
    started = subprocess.run(
        [str(old), "--autoclose"], env=environment, timeout=WAIT_SECONDS, check=False
    )
    if started.returncode != 0:
        raise CheckFailed(f"The updated AppImage does not start (code {started.returncode}).")
    print("The AppImage updates itself and starts.")


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)  # in order, next to GitHub's own lines
    if len(sys.argv) != 5 or not sys.platform.startswith("linux"):
        print(__doc__)
        return 2
    appimage, first, second = (Path(arg).resolve() for arg in sys.argv[1:4])
    shots = Path(sys.argv[4])
    shots.mkdir(parents=True, exist_ok=True)
    program = Program(appimage)
    try:
        program.start(first)
        wait_until(lambda: program.open_tabs() == [first.name], f"{first.name} open")
        screenshot(shots, "1-abrir-un-pdf")
        print("The AppImage starts with a PDF.")

        code = program.start_again(second)
        if code != 0:
            raise CheckFailed(f"The second start ended with code {code}.")
        wanted = [first.name, second.name]
        wait_until(lambda: program.open_tabs() == wanted, f"{second.name} added")
        screenshot(shots, "2-abrir-otro-pdf")
        print("Another PDF joins the window already open.")

        program.close_window()
        program.start()
        time.sleep(8)
        if program.ended():
            raise CheckFailed(f"It does not start again (code {program.running.returncode}).")
        if program.open_tabs() != wanted:
            raise CheckFailed(f"The tabs of the last time did not come back: {program.open_tabs()}")
        screenshot(shots, "3-vuelven-las-pestanas")
        print("Started again, the tabs of the last time come back.")
        if os.environ.get("SANE_CONFIG_DIR"):
            check_scan(program, shots)
        program.close_window()
        check_screens(program, shots, first)

        if program.error_log.is_file() and program.error_log.read_text(encoding="utf-8").strip():
            raise CheckFailed(f"The program wrote errors:\n{program.error_log.read_text()}")
        print("No errors in the program's error log.")
        check_update(appimage)
    except CheckFailed as problem:
        print(problem)
        screenshot(shots, "fallo")
        return 1
    finally:
        program.stop()
    print("The AppImage works as from the desktop.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
