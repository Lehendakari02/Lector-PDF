"""Check, with the built Mac program, that it can update itself (task 7.5).

Usage on a Mac (from the repository root), after ``packaging/build.py``:
    python packaging/check_mac_update.py dist/Papiro-PDF.app

Makes an "old" copy of the program in a folder of its own (as Aplicaciones),
puts a "new" copy where the program leaves a download, and asks the new one
to take the place of the old one, the way "Actualizar ahora" does. Then checks
that the new program is in place, that its signature is whole, that the old
one was kept aside and that the updated program starts. The program keeps its
data under a home folder made for the check.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROGRAM = Path("Contents") / "MacOS" / "Papiro-PDF"
TIMEOUT_SECONDS = 180


def main() -> int:
    if len(sys.argv) != 2 or sys.platform != "darwin":
        print(__doc__)
        return 2
    built = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        home = root / "casa"
        data = home / "Library" / "Application Support" / "Papiro-PDF"
        applications = root / "Aplicaciones"
        old = applications / built.name
        new = data / "actualizacion" / "nueva" / built.name
        for copy in (old, new):
            copy.parent.mkdir(parents=True)
            subprocess.run(["ditto", str(built), str(copy)], check=True)
        (old / "Contents" / "Resources" / "solo-en-la-vieja.txt").write_text("old")

        environment = dict(os.environ, HOME=str(home))
        # A process that has already ended stands in for the program that closed.
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait()
        code = subprocess.run(
            [str(new / PROGRAM), "--apply-update", str(old), str(ended.pid), "--no-start"],
            timeout=TIMEOUT_SECONDS,
            check=False,
            env=environment,
        ).returncode
        problems = []
        if code != 0:
            problems.append(f"the update ended with code {code}")
        if (old / "Contents" / "Resources" / "solo-en-la-vieja.txt").exists():
            problems.append("the old program is still in place")
        kept = data / "actualizacion" / "anterior" / built.name
        if not (kept / "Contents" / "Resources" / "solo-en-la-vieja.txt").is_file():
            problems.append("the old program was not kept aside")
        verified = subprocess.run(
            ["codesign", "--verify", "--deep", "--strict", str(old)],
            capture_output=True,
            text=True,
            check=False,
        )
        if verified.returncode != 0:
            problems.append(f"the updated program is damaged: {verified.stderr.strip()}")
        if not problems:
            started = subprocess.run(
                [str(old / PROGRAM), "--autoclose"],
                timeout=TIMEOUT_SECONDS,
                check=False,
                env=environment,
            )
            if started.returncode != 0:
                problems.append(f"the updated program does not start ({started.returncode})")
        shutil.rmtree(root, ignore_errors=True)
    for problem in problems:
        print(f"Problem: {problem}")
    if problems:
        return 1
    print("The Mac program updates itself and starts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
