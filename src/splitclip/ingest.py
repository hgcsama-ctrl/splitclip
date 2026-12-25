"""Prepare a source video: download, transcribe, and write a starter spec."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import speech, srt
from .errors import SplitclipError
from .media import downloader, probe, require, run
from .render import contact_sheet
from .spec import DEFAULT_MAX_DURATION

ORIGIN = ".origin"


@dataclass(frozen=True)
class IngestResult:
    video: Path
    sheet: Path
    spec: Path
    transcript: Path | None


_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)  # Windows keeps these names for devices


def safe_id(name: str) -> str:
    """A short name that is safe as a file and folder on every system. Applying it twice changes nothing."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name)[:80].strip("-._") or "clip"
    return f"clip-{name}" if _RESERVED.match(name) else name


def file_name(name: str) -> str:
    """Like `safe_id`, but it keeps the letters of every language, so that 打工 and 离谱 stay two files."""
    name = unicodedata.normalize("NFC", name)
    name = "".join(c if c in "._-" or unicodedata.category(c)[0] in "LMN" else " " for c in name)
    name = re.sub(" +", "-", name)[:60].strip("-._")
    if not name:
        raise SplitclipError("The name of the clip needs a letter or a digit, for example part-2")
    return f"clip-{name}" if _RESERVED.match(name) else name


def is_url(source: str) -> bool:
    return bool(re.match(r"https?://", source))


def name_of(source: str) -> str:
    """A readable id for a file or link, without the query of a link: it can hold private keys."""
    if not is_url(source):
        return safe_id(Path(source).stem)
    url = urlsplit(source)
    video = parse_qs(url.query).get("v", [""])[0]  # youtube.com/watch?v=...
    return safe_id(video or url.path.rstrip("/").rsplit("/", 1)[-1] or url.netloc)


def origin(source: str) -> str:
    """Tells two sources with the same name apart, and a file from a newer version of itself."""
    if not is_url(source):
        stat = Path(source).stat()
        source = f"{Path(source).resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha256(source.encode()).hexdigest()


BY_HAND = "Download the video yourself and use the file."
_LOGIN = re.compile(r"cookies|log ?in|sign in|private|members|registered|not authorized|confirm your age", re.I)
_OFFLINE = re.compile(r"resolve|getaddrinfo|nodename|timed out|unreachable|refused|reset by|proxy|SSL", re.I)


def _why(log: str) -> str:
    """What to do about a failed download, then the last words of yt-dlp without its advice about cookies."""
    said = next((x for x in reversed(log.splitlines()) if x.startswith("ERROR")), log.strip()[-200:])
    if "Unsupported URL" in said:
        text = f"There is no video that splitclip can open at this link. {BY_HAND}"
    elif _LOGIN.search(said):
        text = f"This site wants a login, and splitclip never signs in or reads your cookies. {BY_HAND}"
    elif _OFFLINE.search(said):
        text = "The site did not answer. Check your internet connection and try again."
    else:
        text = f"The site did not give out this video. {BY_HAND}"
    short = re.split(r"(?i)\.? (?:use --|please report|see  ?https)", said)[0]
    return f"{text}\n{short[:200]}"


def download(url: str, dest: Path) -> None:
    fmt = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
    command = downloader()
    if not command:
        raise SplitclipError('To open links, install one more package: pip install "splitclip[download]"')
    done = run(
        [
            *command,
            "--ffmpeg-location",
            require("ffmpeg"),
            "--no-playlist",
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "-o",
            str(dest),
            "--",
            url,
        ],
        check=False,
    )
    if done.returncode:
        raise SplitclipError(_why(done.stderr))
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
    clip_id = safe_id(clip_id) if clip_id else name_of(source)
    folder = out_dir / clip_id
    spec_path = folder / "spec.json"
    if spec_path.exists() and not force:
        raise SplitclipError(f"{spec_path} already exists. Use --force to replace it, or --id for a new folder.")
    mark, said = folder / ORIGIN, f"{origin(source)} {language} {model or '-'}"
    if is_url(source):
        video = folder / "source.mp4"
        folder.mkdir(parents=True, exist_ok=True)
        if not video.exists() or not mark.is_file() or mark.read_text().split()[:1] != [origin(source)]:
            video.unlink(missing_ok=True)
            mark.write_text(said)  # so that a second try after an error goes on in this folder
            log("downloading")
            download(source, video)
        src = video.name
    else:
        video = Path(source).resolve()
        src = str(video)
    info = probe(video)
    folder.mkdir(parents=True, exist_ok=True)
    mark.write_text(said)

    transcript = None
    cues: list[srt.Cue] = []
    if info.has_audio and (model or speech.engine()):
        cues = speech.transcribe(video, model, language, log)
        transcript = folder / "transcript.srt"
        transcript.write_text(srt.dump(cues), encoding="utf-8")
    else:
        log("no subtitles: " + ('install "splitclip[speech]"' if info.has_audio else "the video has no sound"))

    data = starter_spec(clip_id, src, info.duration, cues)
    spec_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sheet = folder / "sheet.jpg"
    contact_sheet(video, [info.duration * f for f in (0.1, 0.3, 0.5, 0.7, 0.9)], sheet, (384, 216))
    return IngestResult(video, sheet, spec_path, transcript)
