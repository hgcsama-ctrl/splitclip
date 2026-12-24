"""Picture shapes, and which platform uses which."""

from __future__ import annotations

from .errors import SplitclipError

SIZES = {"9:16": (1080, 1920), "3:4": (1080, 1440), "1:1": (1080, 1080), "16:9": (1920, 1080)}

# The usual shape for each platform. Most of them accept others too.
PLATFORMS = {
    "tiktok": "9:16",
    "shorts": "9:16",
    "reels": "9:16",
    "douyin": "9:16",
    "channels": "9:16",
    "kuaishou": "9:16",
    "xiaohongshu": "3:4",
    "instagram": "1:1",
    "bilibili": "16:9",
    "youtube": "16:9",
    "x": "16:9",
}
CHOICES = (*SIZES, *PLATFORMS)


def resolve(name: str) -> str:
    """Turn a platform name or a ratio into a ratio."""
    key = name.strip().lower()
    ratio = PLATFORMS.get(key, key)
    if ratio not in SIZES:
        raise SplitclipError(f"Unknown format {name!r}. Use one of: {', '.join(CHOICES)}")
    return ratio
