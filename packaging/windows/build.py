"""Build splitclip-windows.zip: unzip it, double-click one file, and the editor opens.

It holds Python, splitclip with all its packages, ffmpeg and the speech model, so nothing is downloaded on
the user's computer. Everything is fetched as finished files, so this runs on any system with Python 3.13:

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
    "https://www.python.org/ftp/python/3.13.15/python-3.13.15-embed-amd64.zip",
    "d1f04d990aee1253d8569e8e5104e30fa9f5fa830899f14843448872d936a2cf",
)
RUNTIME = "msvc-runtime==14.51.36231"
MODEL = "https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/"
MODEL_FILES = {
    "config.json": "",
    "tokenizer.json": "",
    "vocabulary.txt": "",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
}
# The ffmpeg in the package is under the GPL, so its source is offered beside it. NOTICE.txt names the same versions.
SOURCES = {
    "ffmpeg.tar.gz": "https://github.com/FFmpeg/FFmpeg/archive/946fcce07b6dcd0331c8cc609192aeff5e1924f8.tar.gz",
    "x264.tar.gz": "https://code.videolan.org/videolan/x264/-/archive/0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee/x264.tar.gz",
    "x265.tar.gz": "https://github.com/Multicorewareinc/x265/archive/116b87573ed0cec20b75ccacd5641bf06f6e57bd.tar.gz",
    "xvidcore.tar.gz": "https://downloads.xvid.com/downloads/xvidcore-1.3.7.tar.gz",
    "vid.stab.tar.gz": "https://github.com/georgmartius/vid.stab/archive/e2445c4081658318223762a696eb1c645c2d7168.tar.gz",
    "rubberband.tar.gz": "https://github.com/breakfastquay/rubberband/archive/refs/tags/v4.0.0.tar.gz",
}
# Not used, and either large, under another licence or with names that are too long for some Windows folders.
UNUSED = (
    "bin", "ctranslate2/cudnn64_9.dll", "onnxruntime/quantization", "onnxruntime/tools", "onnxruntime/transformers",
)  # fmt: skip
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
    if sha256 and (found := sha256_of(to)) != sha256:
        to.unlink()
        raise SystemExit(f"{url} is not the file we expected: {found}")
    return to


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pip(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *args], check=True)


def for_windows(*args: str) -> tuple[str, ...]:
    return (*args, "--platform", "win_amd64", "--python-version", "3.13", "--implementation", "cp",
            "--only-binary=:all:")  # fmt: skip


def build(wheel: Path, cache: Path, out: Path) -> None:
    if sys.version_info[:2] != (3, 13):
        raise SystemExit("Run this with Python 3.13, so the compiled files fit the Python inside the zip.")
    with tempfile.TemporaryDirectory(prefix="splitclip-windows-") as tmp:
        root = Path(tmp) / "splitclip-app"  # not "splitclip": the projects have a folder with that name
        app = root / "app"
        python, lib = app / "python", app / "lib"

        with zipfile.ZipFile(fetch(PYTHON[0], cache / "python.zip", PYTHON[1])) as z:
            z.extractall(python)
        # This file is the whole search path: nothing else on the computer can get in the way.
        (python / "python313._pth").write_text("python313.zip\n.\n..\\lib\n", encoding="ascii")

        pip(*for_windows("install", "-q", "--no-deps", "--target", str(lib), "-r", str(HERE / "requirements.txt"),
                         str(wheel.resolve())))  # fmt: skip
        for name in UNUSED:
            path = lib / name
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
        # faster-whisper loads PyAV to read files. We hand it the sound ourselves, so 80 MB of codecs can stay out.
        (lib / "av").mkdir()
        (lib / "av" / "__init__.py").write_text('"""Not included: splitclip reads the sound itself."""\n')
        packages = subprocess.run([sys.executable, "-m", "pip", "list", "--path", str(lib), "--format=freeze"],
                                  check=True, capture_output=True, text=True).stdout  # fmt: skip

        # The speech packages need Microsoft's C++ files, which many computers don't have.
        pip(*for_windows("download", "-q", "--no-deps", "-d", tmp, RUNTIME))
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
        notice = (HERE / "NOTICE.txt").read_text(encoding="utf-8")
        [program] = (lib / "imageio_ffmpeg" / "binaries").glob("ffmpeg-win*.exe")
        if not all(part in notice for part in (program.name, sha256_of(program), *SOURCES.values())):
            raise SystemExit(
                "NOTICE.txt describes another ffmpeg. Update it, and SOURCES above, before you publish this."
            )
        (app / "NOTICE.txt").write_text(notice, encoding="utf-8", newline="\r\n")
        shutil.copytree(HERE / "licenses", app / "licenses")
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
        if longest > 125:  # Windows allows 260 in all, and people have long folder names of their own
            raise SystemExit(f"A path in the package has {longest} characters")
        print(f"{out}: {out.stat().st_size / 1e6:.0f} MB, {size / 1e6:.0f} MB unzipped, longest path {longest}")


def sources(cache: Path, out: Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for name, url in SOURCES.items():
            z.write(fetch(url, cache / name), f"ffmpeg-source/{name}")
    print(f"{out}: {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path("build/windows"), Path("dist/splitclip-windows.zip"))
    sources(Path("build/windows"), Path("dist/ffmpeg-source.zip"))
