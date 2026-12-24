"""Prepare a source video: download, transcribe, and write a starter spec."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import speech, srt
from .errors import SplitclipError
from .media import probe, require, run
from .render import contact_sheet
from .spec import DEFAULT_MAX_DURATION


@dataclass(frozen=True)
class IngestResult:
    video: Path
    sheet: Path
    spec: Path
    transcript: Path | None


def safe_id(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._") or "clip"


def download(url: str, dest: Path) -> None:
    fmt = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
    run(
        [
            require("yt-dlp"),
            "--no-playlist",
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "-o",
            str(dest),
            "--",
            url,
        ]
    )
    if not dest.is_file():
        raise SplitclipError(f"yt-dlp finished but {dest} is missing")


def starter_spec(clip_id: str, src: str, duration: float, cues: list[srt.Cue]) -> dict:
    """One `fit` shot over the opening of the video. It renders as is; edit from there."""
    end = round(min(duration, DEFAULT_MAX_DURATION, 60.0), 2)
    subs, previous = [], 0.0
    for cue in cues:
        start, stop = max(cue.start, previous), min(cue.end, end)
        line = " ".join(cue.lines)
        if line and stop - start >= 0.05:
            subs.append({"start": round(start, 3), "end": round(stop, 3), "text": line, "translation": ""})
            previous = stop
    return {
        "id": clip_id,
        "src": src,
        "layout": "fit",
        "shots": [{"sid": "01", "start": 0.0, "end": end, "subs": subs}],
    }


def ingest(
    source: str,
    out_dir: Path,
    clip_id: str = "",
    model: str = "",
    language: str = "auto",
    force: bool = False,
    log: Callable[[str], None] = lambda _: None,
) -> IngestResult:
    is_url = bool(re.match(r"https?://", source))
    clip_id = safe_id(clip_id or (source.rstrip("/").rsplit("/", 1)[-1] if is_url else Path(source).stem))
    folder = out_dir / clip_id
    spec_path = folder / "spec.json"
    if spec_path.exists() and not force:
        raise SplitclipError(f"{spec_path} already exists. Use --force to replace it, or --id for a new folder.")
    if is_url:
        video = folder / "source.mp4"
        folder.mkdir(parents=True, exist_ok=True)
        if not video.exists():
            log("downloading")
            download(source, video)
        src = video.name
    else:
        video = Path(source).resolve()
        src = str(video)
    info = probe(video)
    folder.mkdir(parents=True, exist_ok=True)

    transcript = None
    cues: list[srt.Cue] = []
    if info.has_audio and (model or speech.engine()):
        cues = speech.transcribe(video, model, language, log)
        transcript = folder / "transcript.srt"
        transcript.write_text(srt.dump(cues), encoding="utf-8")
    else:
        log("no subtitles: " + ('install "splitclip[speech]"' if info.has_audio else "the video has no sound"))

    sheet = folder / "sheet.jpg"
    contact_sheet(video, [info.duration * f for f in (0.1, 0.3, 0.5, 0.7, 0.9)], sheet, (384, 216))
    data = starter_spec(clip_id, src, info.duration, cues)
    spec_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return IngestResult(video, sheet, spec_path, transcript)
