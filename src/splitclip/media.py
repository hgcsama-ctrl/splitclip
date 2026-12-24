"""Thin wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import SplitclipError


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration: float
    has_audio: bool


def find_ffmpeg() -> str | None:
    """The system ffmpeg, or the one bundled with the imageio-ffmpeg package."""
    if path := shutil.which("ffmpeg"):
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def find_tool(name: str) -> str | None:
    """Look on PATH, then beside this Python, where pip puts yt-dlp."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def require(tool: str) -> str:
    path = find_ffmpeg() if tool == "ffmpeg" else find_tool(tool)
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


def _probe_with_ffmpeg(path: Path) -> MediaInfo:
    """Read `ffmpeg -i` output, for machines without ffprobe."""
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path)]
    text = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    streams = [line for line in text.splitlines() if re.match(r"\s*Stream #", line)]
    # Cover art in audio files is listed as a video stream too.
    video = next((s for s in streams if ": Video:" in s and "attached pic" not in s), "")
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video)
    if not size:
        raise SplitclipError(f"No video stream in {path}")
    width, height = int(size[1]), int(size[2])
    rotation = re.search(r"rotation of (-?[\d.]+) degrees", text)
    if rotation and round(float(rotation[1])) % 180:
        width, height = height, width
    clock = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    seconds = int(clock[1]) * 3600 + int(clock[2]) * 60 + float(clock[3]) if clock else 0.0
    return MediaInfo(width, height, seconds, any(": Audio:" in s for s in streams))


def probe(path: Path) -> MediaInfo:
    if not path.is_file():
        raise SplitclipError(f"Video not found: {path}")
    if not shutil.which("ffprobe"):
        return _probe_with_ffmpeg(path)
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
