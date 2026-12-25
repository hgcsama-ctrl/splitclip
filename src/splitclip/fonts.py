"""Find a font that can draw both Chinese and Latin text."""

from __future__ import annotations

import contextlib
import glob
import os
import re
import shutil
import subprocess
import unicodedata
from collections.abc import Iterator
from functools import lru_cache

from PIL import ImageFont, features

from .errors import SplitclipError

ENV = "SPLITCLIP_FONT"

# (path or glob, face index). The index picks a Simplified Chinese medium or bold face.
_CANDIDATES = (
    ("/System/Library/AssetsV2/com_apple_MobileAsset_Font*/*/AssetData/PingFang.ttc", 11),
    ("/System/Library/Fonts/PingFang.ttc", 11),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("C:/Windows/Fonts/msyhbd.ttc", 0),
)


@lru_cache(maxsize=1)
def find_font() -> tuple[str, int]:
    """Return (path, face index). SPLITCLIP_FONT wins, as `path` or `path#index`."""
    if custom := os.environ.get(ENV):
        path, _, index = custom.partition("#")
        if not os.path.isfile(path) or (index and not index.isdigit()):
            raise SplitclipError(f"{ENV} must be a font file, optionally with #index (got {custom!r})")
        return path, int(index or 0)
    for pattern, index in _CANDIDATES:
        for path in sorted(glob.glob(pattern)):
            try:
                ImageFont.truetype(path, 20, index=index)
            except OSError:
                continue
            return path, index
    if fc := shutil.which("fc-list"):
        cmd = [fc, "-f", "%{file}\t%{index}\t%{family}\n", ":lang=zh-cn"]
        rows = [r.split("\t") for r in subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()]
        # One file can hold Japanese, Korean and Chinese shapes of the same characters.
        for path, index, _ in sorted((r for r in rows if len(r) == 3), key=lambda r: ("SC" not in r[2], r)):
            # Large numbers name a weight inside a variable font, which Pillow doesn't select this way.
            if os.path.isfile(path) and index.isdigit():
                return path, int(index) & 0xFFFF
    raise SplitclipError(f"No Chinese-capable font found. Install Noto Sans CJK or set {ENV}=/path/to/font.ttf")


Face = tuple[str, int]

# Fonts for writing systems that the main one leaves out.
_OTHERS = (
    ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 6),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("C:/Windows/Fonts/malgunbd.ttf", 0),
    ("C:/Windows/Fonts/segoeuib.ttf", 0),
    ("C:/Windows/Fonts/LeelawUIb.ttf", 0),
    ("C:/Windows/Fonts/NirmalaB.ttf", 0),
    ("C:/Windows/Fonts/Nirmala.ttc", 0),
    ("C:/Windows/Fonts/YuGothB.ttc", 0),
)
# Pictures among the letters: emoji, stars, clocks, hearts. A clip can do without them.
_SIGNS = re.compile("[\u20e3\u2139\u2300-\u23ff\u25aa-\u25fe\u2600-\u27bf\u2b00-\u2bff\u303d\U0001f000-\U0001faff]")
_JOINERS = re.compile("[\u200d\u20e3\ufe0e\ufe0f\U000e0020-\U000e007f]")  # they build emoji out of others
# Hebrew and Arabic run right to left, and the scripts of India and its neighbours join their letters.
_SHAPED = re.compile("[\u0590-\u08ff\u0900-\u0dff\u1000-\u109f\u1780-\u17ff\ufb1d-\ufdff\ufe70-\ufefc]")


@lru_cache(maxsize=512)
def _has(face: Face, char: str) -> bool:
    font = load(20, face)
    try:
        shape, unknown = font.getmask(char), font.getmask("\U0010fffe")
    except (OSError, ValueError):
        return False
    return shape.getbbox() is not None and (shape.size, bytes(shape)) != (unknown.size, bytes(unknown))


def missing(text: str, face: Face) -> str:
    """Characters that this font would leave out or draw as a box."""
    chars = dict.fromkeys(c for c in text if not c.isspace() and unicodedata.category(c) not in ("Cf", "Mn", "Cc"))
    return "".join(c for c in chars if not _has(face, c))


def _is_sign(char: str) -> bool:
    return bool(_SIGNS.match(char)) or unicodedata.category(char) == "So"


@lru_cache(maxsize=1)
def undrawable() -> str:
    """Signs that subtitles go without because the font lacks them. All emoji from U+1F000 on are left out too."""
    with contextlib.suppress(SplitclipError):
        main = find_font()
        codes = (*range(0x2000, 0x2C00), *range(0x3000, 0x3040), *range(0x3200, 0x3400))
        return "".join(c for c in map(chr, codes) if _is_sign(c) and not _has(main, c))
    return ""


def _fallbacks(char: str) -> Iterator[Face]:
    yield from ((path, index) for path, index in _OTHERS if os.path.isfile(path))
    if fc := shutil.which("fc-list"):
        cmd = [fc, "-f", "%{file}\\t%{index}\\n", f":charset={ord(char):x}"]
        for line in subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines():
            path, _, index = line.partition("\t")
            if os.path.isfile(path) and index.isdigit():
                yield path, int(index) & 0xFFFF


@lru_cache(maxsize=1024)
def pick(text: str) -> tuple[str, Face]:
    """The text as it can be drawn, and one font that holds all of it."""
    if _SHAPED.search(text) and not features.check("raqm"):
        raise SplitclipError(
            f"This text needs the FriBidi library to be drawn correctly: {text[:20]!r}. "
            "Install it with `brew install fribidi` or `apt install libfribidi0`"
        )
    main = find_font()
    gone = missing(text, main)
    if not gone:
        return text, main
    plain = text
    if signs := {c for c in gone if _is_sign(c)}:  # no colour emoji here, and the words matter more
        plain = " ".join("".join(c for c in _JOINERS.sub("", text) if c not in signs).split())
        if not (gone := missing(plain, main)):
            return plain, main
    for face in _fallbacks(gone[0]):
        with contextlib.suppress(OSError):
            if not missing(plain, face):
                return plain, face
    raise SplitclipError(f"No font here can draw {gone[:12]!r}. Set {ENV}=/path/to/font.ttf to one that can.")


@lru_cache(maxsize=256)
def load(size: int, face: Face | None = None) -> ImageFont.FreeTypeFont:
    path, index = face or find_font()
    return ImageFont.truetype(path, size, index=index)
