"""Automatic checks on a finished clip before you publish it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import srt
from .formats import SIZES
from .media import MediaInfo, downloader, find_ffmpeg, probe, require, run

BLACK_SECONDS = 0.5
SILENCE_SECONDS = 2.0
FREEZE_SECONDS = 4.0
LOUDNESS = (-20.0, -10.0)


@dataclass
class AuditReport:
    video: str
    duration: float
    loudness: float | None
    problems: list[str] = field(default_factory=list)


def _scan(path: Path, info: MediaInfo) -> str:
    """Decode once with every detector attached. ffmpeg reports the findings on stderr."""
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-i", str(path)]
    cmd += ["-vf", f"blackdetect=d={BLACK_SECONDS}:pix_th=0.10,freezedetect=n=0.003:d={FREEZE_SECONDS}"]
    if info.has_audio:
        cmd += ["-af", f"silencedetect=n=-45dB:d={SILENCE_SECONDS},ebur128=framelog=quiet"]
    return run([*cmd, "-f", "null", "-"]).stderr


def _spans(log: str, name: str, duration: float) -> list[tuple[float, float]]:
    """Pair up `<name>_start` and `<name>_end`. A span still open at the end runs to the end."""
    starts = [float(x) for x in re.findall(rf"{name}_start: ?(-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(rf"{name}_end: ?(-?[\d.]+)", log)]
    ends += [duration] * (len(starts) - len(ends))
    return list(zip(starts, ends, strict=False))


def check_subtitles(cues: list[srt.Cue], duration: float) -> list[str]:
    problems = []
    if not cues:
        return ["subtitle file has no cues"]
    for a, b in zip(cues, cues[1:], strict=False):
        if b.start < a.end - 0.01:
            problems.append(f"subtitles overlap at {b.start:.2f}s")
    for c in cues:
        if c.end > duration + 0.3:
            problems.append(f"subtitle at {c.start:.2f}s runs past the end of the video")
        if not c.lines:
            problems.append(f"empty subtitle at {c.start:.2f}s")
    return problems


def audit(video: Path, subtitles: Path | None = None) -> AuditReport:
    """Check picture, sound and subtitles. `subtitles` defaults to the .srt next to the video."""
    info = probe(video)
    report = AuditReport(str(video), round(info.duration, 2), None)
    if not any(abs(info.width / info.height - w / h) < 0.01 for w, h in SIZES.values()):
        report.problems.append(f"shape is {info.width}x{info.height}, expected one of {', '.join(SIZES)}")
    elif min(info.width, info.height) < 720:
        report.problems.append(f"picture is only {info.width}x{info.height}, which looks soft on phones")

    log = _scan(video, info)
    for name, label in (("black", "black picture"), ("freeze", "frozen picture"), ("silence", "silence")):
        for start, end in _spans(log, name, info.duration):
            report.problems.append(f"{label} from {max(0.0, start):.1f}s to {end:.1f}s")
    if not info.has_audio:
        report.problems.append("no audio track")
    elif found := re.findall(r"I:\s+(-?[\d.]+) LUFS", log):
        report.loudness = float(found[-1])
        if not LOUDNESS[0] <= report.loudness <= LOUDNESS[1]:
            low, high = LOUDNESS
            report.problems.append(f"loudness is {report.loudness:.1f} LUFS, expected {low:.0f} to {high:.0f}")

    path = subtitles or video.with_suffix(".srt")
    if path.is_file():
        cues = srt.parse(path.read_text(encoding="utf-8-sig"))
        report.problems += check_subtitles(cues, info.duration)
    else:
        report.problems.append(f"no subtitle file at {path}")
    return report


def doctor() -> list[tuple[str, bool, bool, str]]:
    """Rows of (name, required, ok, detail)."""
    from . import fonts, speech
    from .errors import SplitclipError

    path = find_ffmpeg()
    rows = [("ffmpeg", True, bool(path), path or "reinstall splitclip, or install ffmpeg yourself")]
    engine = speech.engine()
    rows.append(("speech", False, bool(engine), engine or 'for automatic subtitles: pip install "splitclip[speech]"'))
    path = " ".join(downloader())
    rows.append(("yt-dlp", False, bool(path), path or 'to open links: pip install "splitclip[download]"'))
    try:
        path, index = fonts.find_font()
        rows.append(("font", True, True, f"{path} (face {index})"))
    except SplitclipError as e:
        rows.append(("font", True, False, str(e)))
    return rows
