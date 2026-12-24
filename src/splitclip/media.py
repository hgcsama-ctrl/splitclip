"""Thin wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import SplitclipError


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration: float
    has_audio: bool


def require(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise SplitclipError(f"{tool} was not found on PATH. Run `splitclip doctor` for install hints.")
    return path


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command, turning a failure into a readable error."""
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise SplitclipError(f"{Path(cmd[0]).name} failed with exit code {proc.returncode}:\n{tail}")
    return proc


def ffmpeg(*args: str | Path) -> None:
    run([require("ffmpeg"), "-nostdin", "-y", "-loglevel", "error", *map(str, args)])


def probe(path: Path) -> MediaInfo:
    if not path.is_file():
        raise SplitclipError(f"Video not found: {path}")
    entries = "format=duration:stream=codec_type,width,height:stream_side_data=rotation"
    out = run([require("ffprobe"), "-v", "error", "-show_entries", entries, "-of", "json", str(path)]).stdout
    data = json.loads(out)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise SplitclipError(f"No video stream in {path}")
    width, height = int(video["width"]), int(video["height"])
    # ffmpeg applies the rotation flag of phone footage, so crops refer to the rotated picture.
    rotation = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)
    if int(rotation) % 180:
        width, height = height, width
    return MediaInfo(
        width=width,
        height=height,
        duration=float(data.get("format", {}).get("duration") or 0),
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
    )


def grab_frame(video: Path, at: float, out: Path, quality: int = 2) -> None:
    ffmpeg("-ss", f"{at:.3f}", "-i", video, "-frames:v", "1", "-q:v", str(quality), out)
    if not out.is_file():
        raise SplitclipError(f"Could not read a frame at {at:.2f}s from {video}")
