"""Makes the translation models that «Traducir» downloads (task R.11).

    python tools/modelos_traduccion.py salida/

Runs on GitHub (workflow «Modelos de traducción»), never on the user's
computer and never inside the program. For each OPUS-MT model of the
University of Helsinki listed below it:

1. downloads it from Hugging Face (``Helsinki-NLP/opus-mt-…``);
2. converts it to CTranslate2 with 8-bit numbers (``int8``), which makes it
   four times smaller and faster on an ordinary computer;
3. translates a test sentence with it, so a broken model is never published;
4. packs it in ``traduccion-<name>.zip`` with a note of where it comes from
   and its licence (CC-BY 4.0 for these models).

At the end it writes ``SHA256SUMS.txt``. The program only accepts a download
whose size and fingerprint are the ones written in ``app/core/translation.py``.

Needs, only here: ``ctranslate2``, ``transformers``, ``torch``, ``sentencepiece``
and ``huggingface_hub``.
"""

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.translation import MODELS  # noqa: E402

# A sentence in every source language, to check that each model translates.
TEST_SENTENCES = {
    "en": "The applicant must submit the signed form before the end of the month.",
    "es": "El solicitante debe presentar el formulario firmado antes de que acabe el mes.",
    "fr": "Le demandeur doit présenter le formulaire signé avant la fin du mois.",
    "de": "Der Antragsteller muss das unterschriebene Formular vor Monatsende einreichen.",
    "it": "Il richiedente deve presentare il modulo firmato prima della fine del mese.",
    "pt": "O requerente deve apresentar o formulário assinado antes do fim do mês.",
    "ca": "El sol·licitant ha de presentar el formulari signat abans que acabi el mes.",
    "gl": "O solicitante debe presentar o formulario asinado antes de que remate o mes.",
    "eu": "Eskatzaileak sinatutako inprimakia aurkeztu behar du hilabetea amaitu baino lehen.",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def licence_of(repository: str) -> str:
    from huggingface_hub import model_info

    card = model_info(repository).card_data
    return str(getattr(card, "license", "") or "cc-by-4.0") if card else "cc-by-4.0"


def make(name: str, source: str, out: Path, prefix: str = "") -> Path:
    repository = f"Helsinki-NLP/opus-mt-{name}"
    folder = out / name
    if folder.exists():
        shutil.rmtree(folder)
    subprocess.run(
        [
            "ct2-transformers-converter",
            "--model",
            repository,
            "--quantization",
            "int8",
            "--copy_files",
            "source.spm",
            "target.spm",
            "--output_dir",
            str(folder),
        ],
        check=True,
    )
    licence = licence_of(repository)
    (folder / "ATRIBUCION.txt").write_text(
        f"OPUS-MT {name}\n"
        f"Autores: Jörg Tiedemann y el grupo Language Technology Research, "
        f"Universidad de Helsinki (proyecto OPUS-MT).\n"
        f"Original: https://huggingface.co/{repository}\n"
        f"Licencia: {licence}\n"
        f"Cambios: convertido a CTranslate2 con números de 8 bits (int8) para Papiro PDF.\n",
        encoding="utf-8",
    )
    # The program translates the sentence the same way it does on the
    # user's computer, so the test also checks the program's own code.
    from app.core import translation

    engine = translation.Engine(folder)
    sentence = TEST_SENTENCES[source]
    result = engine.translate([sentence], prefix)[0]
    print(f"[{name}] {sentence}\n[{name}] → {result}", flush=True)
    if not result.strip() or result.strip() == sentence:
        raise RuntimeError(f"{name}: the test sentence did not come out translated")
    package = out / f"traduccion-{name}.zip"
    package.unlink(missing_ok=True)
    # Fixed dates inside, so the same model always gives the same file.
    with zipfile.ZipFile(package, "w", zipfile.ZIP_STORED) as archive:
        for file in sorted(folder.iterdir()):
            entry = zipfile.ZipInfo(file.name, date_time=(2026, 12, 1, 0, 0, 0))
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, file.read_bytes())
    shutil.rmtree(folder)
    return package


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "modelos").resolve()
    out.mkdir(parents=True, exist_ok=True)
    made, failed = {}, []
    for model in MODELS.values():
        try:
            package = make(model.name, model.source, out, model.prefix)
        except Exception as error:  # noqa: BLE001 - report every model, then fail
            print(f"[{model.name}] FAILED: {error}", flush=True)
            failed.append(model.name)
            continue
        made[package.name] = (package.stat().st_size, sha256(package))
    lines = [f"{digest}  {name}" for name, (_size, digest) in sorted(made.items())]
    (out / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    # Ready to paste into app/core/translation.py (name: size, fingerprint).
    sizes = {name: list(value) for name, value in sorted(made.items())}
    (out / "tamanos.json").write_text(json.dumps(sizes, indent=1), encoding="ascii")
    print(json.dumps(sizes, indent=1))
    if failed:
        print("Models that failed:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
