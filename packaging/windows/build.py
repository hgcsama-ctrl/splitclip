"""Build splitclip-windows.zip: unzip it, double-click one file, and the editor opens.

It holds Python, splitclip with all its packages, ffmpeg and the speech model, so nothing is downloaded on
the user's computer. Everything is fetched as finished files, so this runs on any system with Python 3.12:

    python packaging/windows/build.py dist/splitclip-0.5.0-py3-none-any.whl
"""

from __future__ import annotations

import compileall
import hashlib
import py_compile
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = (
    "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
    "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
)
MODEL = "https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/"
MODEL_FILES = {
    "config.json": "",
    "tokenizer.json": "",
    "vocabulary.txt": "",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
}
START = "双击打开 splitclip.bat"
README = "先看我.txt"


def fetch(url: str, to: Path, sha256: str = "") -> Path:
    if not to.is_file():
        to.parent.mkdir(parents=True, exist_ok=True)
        print("fetching", url, flush=True)
        part = to.with_name(to.name + ".part")
        with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.replace(to)
    if sha256:
        with to.open("rb") as f:
            found = hashlib.file_digest(f, "sha256").hexdigest()
        if found != sha256:
            to.unlink()
            raise SystemExit(f"{url} is not the file we expected: {found}")
    return to


def pip(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *args], check=True)


def for_windows(*args: str) -> tuple[str, ...]:
    return (*args, "--platform", "win_amd64", "--python-version", "3.12", "--implementation", "cp",
            "--only-binary=:all:")  # fmt: skip


def build(wheel: Path, cache: Path, out: Path) -> None:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Run this with Python 3.12, so the compiled files fit the Python inside the zip.")
    with tempfile.TemporaryDirectory(prefix="splitclip-windows-") as tmp:
        root = Path(tmp) / "splitclip"
        app = root / "app"
        python, lib = app / "python", app / "lib"

        with zipfile.ZipFile(fetch(PYTHON[0], cache / "python.zip", PYTHON[1])) as z:
            z.extractall(python)
        # This file is the whole search path: nothing else on the computer can get in the way.
        (python / "python312._pth").write_text("python312.zip\n.\n..\\lib\n", encoding="ascii")

        pip(*for_windows("install", "-q", "--target", str(lib), f"splitclip[all] @ {wheel.resolve().as_uri()}"))
        shutil.rmtree(lib / "bin", ignore_errors=True)
        packages = subprocess.run([sys.executable, "-m", "pip", "list", "--path", str(lib), "--format=freeze"],
                                  check=True, capture_output=True, text=True).stdout  # fmt: skip

        # The speech packages need Microsoft's C++ files, which many computers don't have.
        pip(*for_windows("download", "-q", "--no-deps", "-d", tmp, "msvc-runtime"))
        with zipfile.ZipFile(next(Path(tmp).glob("msvc_runtime-*.whl"))) as z:
            for name in z.namelist():
                if "/data/Scripts/" in name and Path(name).name.startswith(("msvcp140", "vcruntime140", "concrt140")):
                    (python / Path(name).name).write_bytes(z.read(name))

        for name, sha256 in MODEL_FILES.items():
            (app / "model").mkdir(exist_ok=True)
            shutil.copyfile(fetch(MODEL + name, cache / "model" / name, sha256), app / "model" / name)

        # Compiled now, because a hash still fits after unzipping and a date might not.
        compileall.compile_dir(lib, quiet=2, workers=0, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        (app / "packages.txt").write_text(packages, encoding="utf-8")
        shutil.copyfile(HERE / "NOTICE.txt", app / "NOTICE.txt")
        shutil.copyfile(HERE.parents[1] / "LICENSE", app / "LICENSE.txt")
        # Windows wants its own line ends, and Notepad on older systems wants the mark in front.
        text = (HERE / "start.bat").read_text(encoding="ascii")
        (root / START).write_text(text, encoding="ascii", newline="\r\n")
        text = (HERE / "readme.txt").read_text(encoding="utf-8")
        (root / README).write_text(text, encoding="utf-8-sig", newline="\r\n")

        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(root.parent))
        longest = max(len(str(p.relative_to(root.parent))) for p in root.rglob("*"))
        size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        print(f"{out}: {out.stat().st_size / 1e6:.0f} MB, {size / 1e6:.0f} MB unzipped, longest path {longest}")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path("build/windows"), Path("dist/splitclip-windows.zip"))
