"""Install what building the program needs on a Mac with an Intel processor (task 7.3c).

Usage on an Intel Mac (from the repository root):
    python packaging/intel_pieces.py FOLDER

Some pieces come ready only for a Mac with an Apple chip: PyMuPDF,
sentencepiece, cryptography and PyInstaller. They are built here from their
source code, in the versions of ``packaging/versiones-fijadas.txt``, and kept
in FOLDER: the next time, only what is missing is built (on GitHub the folder
is kept between runs until a version changes). Then everything is installed.

PyMuPDF also asks for its layout tools (``onnxruntime`` and others), which
the program does not use, leave out of the Mac program and do not exist for
Intel: they are not installed.
"""

import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINNED = ROOT / "packaging" / "versiones-fijadas.txt"
BUILT_HERE = ("pymupdf", "sentencepiece", "cryptography", "pyinstaller")
# Not for the program, and not made for Intel: left out.
LEFT_OUT = ("onnxruntime", "pymupdf-layout", "pymupdf4llm", "ruff")
MINIMUM_MAC = "14.0"  # as the program (packaging/build.py)


def pinned() -> dict[str, str]:
    versions = {}
    for line in PINNED.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "==" in line:
            name, version = line.split("==", 1)
            versions[name.strip().lower().replace("_", "-")] = version.strip()
    return versions


def wheel_of(folder: Path, name: str, version: str) -> Path | None:
    stem = name.replace("-", "_")
    for wheel in folder.glob("*.whl"):
        parts = wheel.name.split("-")
        if parts[0].lower() == stem and parts[1] == version:
            return wheel
    return None


def pip(*arguments: str, env: dict | None = None) -> None:
    subprocess.run([sys.executable, "-m", "pip", *arguments], check=True, env=env)


def build(folder: Path, name: str, version: str) -> None:
    environment = dict(os.environ, MACOSX_DEPLOYMENT_TARGET=MINIMUM_MAC)
    if name == "cryptography":
        # Its Rust part links the OpenSSL of Homebrew, which GitHub's Macs have.
        openssl = subprocess.run(
            ["brew", "--prefix", "openssl@3"], capture_output=True, text=True, check=True
        ).stdout.strip()
        environment["OPENSSL_DIR"] = openssl
    print(f"Building {name} {version} for Intel…", flush=True)
    pip(
        "wheel",
        "--no-deps",
        "--no-binary",
        name,
        "--wheel-dir",
        str(folder),
        f"{name}=={version}",
        env=environment,
    )


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    if sys.platform != "darwin" or platform.machine() != "x86_64":
        raise SystemExit("This is for a Mac with an Intel processor.")
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    versions = pinned()
    wheels = []
    for name in BUILT_HERE:
        wheel = wheel_of(folder, name, versions[name])
        if wheel is None:
            build(folder, name, versions[name])
            wheel = wheel_of(folder, name, versions[name])
            if wheel is None:
                raise SystemExit(f"{name} was not built")
        wheels.append(str(wheel))
    rest = [
        f"{name}=={version}"
        for name, version in versions.items()
        if name not in BUILT_HERE and name not in LEFT_OUT
    ]
    pip("install", "--no-deps", *wheels, *rest)
    pip("install", "--no-deps", "-e", str(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
