"""Automatic checks on a finished clip before you publish it."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, srt
from .errors import SplitclipError
from .formats import SIZES
from .media import MediaInfo, downloader, find_ffmpeg, probe, require, run

BLACK_SECONDS = 0.5
SILENCE_SECONDS = 2.0
FREEZE_SECONDS = 4.0
LOUDNESS = (-20.0, -10.0)
# A blink of made-up video that goes through what rendering and checking need from ffmpeg.
TRIAL = (
    "color=s=64x64:r=30:d=0.2,tpad=stop_duration=0.1,trim=start=0.1,setpts=PTS-STARTPTS,select='gt(n+1,selected_n*2)',"
    "format=gbrp10le,lut3d,"
    "setparams=color_trc=bt709,split[a][b];[b]crop=32:32,scale=48:48,hue=s=0,eq=contrast=1.2[c];"
    "[a][c]overlay,blackdetect,freezedetect,format=yuv420p[v];"
    "sine=d=0.2,apad=pad_dur=0.1,atrim=0:0.2,asetpts=PTS-STARTPTS,afade=d=0.02,loudnorm,silencedetect,"
    "ebur128=framelog=quiet,"
    "aloop=1:9600,volume=2dB,aresample=48000,asplit[c][d];[c][d]amix=normalize=0,alimiter=level=0[s]"
)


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


def _unwanted(start: float, end: float, wanted: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """What is left of a silence without the parts that are silent on purpose."""
    left = [(start, end)]
    for a, b in wanted:
        left = [(x, y) for c, d in left for x, y in ((c, min(d, a)), (max(c, b), d)) if y - x >= SILENCE_SECONDS]
    return left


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


def audit(video: Path, subtitles: Path | None = None, silent: list[tuple[float, float]] | None = None) -> AuditReport:
    """Check picture, sound and subtitles. `subtitles` defaults to the .srt next to the video.

    `silent` are the parts without sound on purpose.
    """
    info = probe(video)
    report = AuditReport(str(video), round(info.duration, 2), None)
    if not any(abs(info.width / info.height - w / h) < 0.01 for w, h in SIZES.values()):
        report.problems.append(f"shape is {info.width}x{info.height}, expected one of {', '.join(SIZES)}")
    elif min(info.width, info.height) < 720:
        report.problems.append(f"picture is only {info.width}x{info.height}, which looks soft on phones")

    log = _scan(video, info)
    for name, label in (("black", "black picture"), ("freeze", "frozen picture"), ("silence", "silence")):
        spans = _spans(log, name, info.duration)
        if name == "silence" and silent:
            spans = [part for span in spans for part in _unwanted(*span, silent)]
        for start, end in spans:
            report.problems.append(f"{label} from {max(0.0, start):.1f}s to {end:.1f}s")
    if not info.has_audio:
        report.problems.append("no audio track")
    elif found := re.findall(r"I:\s+(-?[\d.]+) LUFS", log):
        report.loudness = float(found[-1])
        heard = info.duration - sum(end - start for start, end in silent or ())
        if heard > 0.1 and not LOUDNESS[0] <= report.loudness <= LOUDNESS[1]:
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


def _try_ffmpeg() -> str:
    """The reason why ffmpeg can't make a clip, or an empty string."""
    cmd = [require("ffmpeg"), "-nostdin", "-v", "error", "-filter_complex", TRIAL, "-map", "[v]", "-map", "[s]"]
    try:
        done = run([*cmd, "-c:v", "libx264", "-c:a", "aac", "-f", "null", "-"], check=False)
    except SplitclipError as e:
        return str(e)
    return next(iter(done.stderr.strip().splitlines()), "it stops at once") if done.returncode else ""


def checkup() -> list[tuple[str, bool, bool, str]]:
    """`doctor` for the terminal: it also tries ffmpeg and looks at the model and the disk. It needs no network."""
    from . import speech

    rows = doctor()
    if rows[0][2] and (error := _try_ffmpeg()):
        detail = f"{rows[0][3]} does not work: {error}. Update it or remove it: splitclip brings its own"
        rows[0] = ("ffmpeg", True, False, detail)
    if speech.engine():
        model = os.environ.get(speech.MODEL_ENV) or speech.DEFAULT_MODEL
        size = " (about 500 MB)" if model == speech.DEFAULT_MODEL else ""
        ready = speech.ready()
        detail = f"{model}, on this computer" if ready else f"{model}: the first transcript downloads it{size}"
        rows.append(("model", False, ready, detail))
    free = shutil.disk_usage(Path.home()).free / 1e9
    rows.append(("disk", True, free > 2, f"{free:.0f} GB free" + ("" if free > 2 else ". Make room for at least 2 GB")))
    return [("splitclip", True, True, __version__), *rows]
