"""Put the Mac program in a ``.dmg`` (task 7.3), the usual way to hand one out.

Usage on a Mac (from the repository root), after ``packaging/build.py``:
    python packaging/dmg.py dist/Papiro-PDF.dmg

Opening the ``.dmg`` shows the program next to a shortcut to «Aplicaciones»
(*Applications*): it is installed by dragging one onto the other.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dist" / "Papiro-PDF.app"
VOLUME_NAME = "Papiro PDF"


def make_dmg(target: Path, app: Path = APP) -> Path:
    if not app.is_dir():
        raise SystemExit(f"{app} is missing: run packaging/build.py first")
    with tempfile.TemporaryDirectory() as folder:
        staging = Path(folder) / VOLUME_NAME
        staging.mkdir()
        subprocess.run(["ditto", str(app), str(staging / app.name)], check=True)
        (staging / "Applications").symlink_to("/Applications")
        target.unlink(missing_ok=True)
        _hdiutil(
            [
                "hdiutil",
                "create",
                "-volname",
                VOLUME_NAME,
                "-srcfolder",
                str(staging),
                "-fs",
                "HFS+",
                "-format",
                "ULMO",  # compressed with LZMA: the smallest download
                "-ov",
                str(target),
            ]
        )
    return target


def _hdiutil(command: list[str], tries: int = 5) -> None:
    """``hdiutil`` sometimes answers «Resource busy» while the Mac is still
    looking at the files just copied (seen on GitHub's Macs): wait and again."""
    for attempt in range(1, tries + 1):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode == 0:
            return
        print(result.stderr.strip())
        if "Resource busy" not in result.stderr or attempt == tries:
            raise SystemExit(f"hdiutil failed: {result.stderr.strip()}")
        time.sleep(10 * attempt)


def main() -> int:
    if sys.platform != "darwin":
        raise SystemExit("A .dmg can only be made on a Mac.")
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "Papiro-PDF.dmg"
    make_dmg(target.resolve())
    print(f"{target}: {target.stat().st_size / 1024 / 1024:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
