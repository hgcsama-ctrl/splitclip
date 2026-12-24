"""Find a font that can draw both Chinese and Latin text."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from functools import lru_cache

from PIL import ImageFont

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
        out = subprocess.run([fc, ":lang=zh-cn", "file", "index"], capture_output=True, text=True).stdout
        for line in sorted(out.splitlines()):
            path = line.split(":")[0].strip()
            if os.path.isfile(path):
                return path, 0
    raise SplitclipError(f"No Chinese-capable font found. Install Noto Sans CJK or set {ENV}=/path/to/font.ttf")


@lru_cache(maxsize=64)
def load(size: int) -> ImageFont.FreeTypeFont:
    path, index = find_font()
    return ImageFont.truetype(path, size, index=index)
