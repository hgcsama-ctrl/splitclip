"""The editor: a small web page served to this computer only.

Projects live in ~/splitclip/<id>/project.json. Subtitles and segments are kept in source
time, so moving a cut never shifts the text; `build_spec` converts them when rendering.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.request
import webbrowser
from collections import Counter
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from itertools import pairwise, zip_longest
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, demo, faces, fonts, icon, speech, srt
from .audit import audit, doctor
from .errors import Cancelled, Conflict, SplitclipError
from .formats import PLATFORMS, SIZES, resolve
from .ingest import download, name_of, safe_id
from .media import APP_ENV, MediaInfo, cancel_with, check_cancelled, ffmpeg, probe, sound_length, upright
from .render import render, render_clean, save_cover
from .spec import DEFAULT_MAX_DURATION, TEXT_SIZES, Spec, load_spec, parse_spec

HOME_ENV = "SPLITCLIP_HOME"
KEY_HEADER = "X-Splitclip-Key"
MEDIA = r"mp4|m4v|mov|mkv|webm|flv|avi|wmv|mpe?g|m2?ts|mts|3gp|vob|mp3|m4a|wav|flac|ogg|opus|aac|wma|srt|ass|vtt"
PRIVATE = (  # what can be in an error message: see Studio.scrub
    (r"(split it up: |make it shorter: |drawn correctly: |can draw ).*", r"\1[words]"),
    (r"(Video not found: |No video stream in |the length of |No project called ).*", r"\1[video]"),
    (r"(找不到视频：|已经损坏：).*", r"\1[video]"),
    (r"「[^」\n]*」|“[^”\n]*”", "[words]"),  # the page puts these around subtitles
    (r"(https?://)(?:[^/\s]*@)?([^/\s]+)\S*", r"\1\2/…"),
    # yt-dlp starts with the name of the video, if it knows one
    (r"((?:ERROR|WARNING): \[[^]\n]+\] )(?!(?:Unable|Unsupported|Failed|No|This|Got|HTTP) )[^\n:]+(?=:)", r"\1[video]"),
    (r"\?[^\s?]\S*", "?…"),
    (r"(\[projects\][\\/]+)[^\\/\s:]+", r"\1…"),  # a project is called after its video
    (rf"(?i)(?:\b[a-z]:)?[\\/](?!…)[^\n\"]*\.({MEDIA})\b", r"[file].\1"),
    (rf"(?i)[^\s\\/:\"'\[\]]+\.({MEDIA})\b", r"[file].\1"),
    (r"(?i)((?:[a-z]:)?[\\/]+(?:users|home)[\\/]+)[^\\/\s]+", r"\1…"),
)
EDITABLE = (
    "cues", "segments", "layout", "cam_crop", "scr_crop", "pic_crop", "formats", "swap", "single", "size",
    "picked", "numbered", "language", "heard", "title", "title_for", "ideas", "idea",
    "boxed", "chosen", "declined", "bigwords", "music", "hide",
)  # fmt: skip
ASIDE = ("numbered", "language", "ideas", "boxed", "chosen", "declined")  # no reason to refuse to make a video
BOXES = {"split": ("cam_crop", "scr_crop"), "crop": ("pic_crop",), "fit": ()}  # what each layout needs
MAX_JSON = 20_000_000
MAX_MUSIC = 500_000_000
MUSIC_FILE = re.compile(r"music-[0-9a-f]{12}\.[a-z0-9]{1,8}")
DEMO = "Sample / 示例"
CHUNK = 1 << 20
MARGIN = 5.0  # seconds to listen to on each side of a chosen part, so that its ends can still be moved
MIRROR = "https://hf-mirror.com"  # not ours, and only used when somebody presses the button that says so
RUNNING = ".running.json"  # in the projects folder: where the open editor can be reached


def home() -> Path:
    return Path(os.environ.get(HOME_ENV) or Path.home() / "splitclip")


def _speed(part: dict[str, Any]) -> float:
    return float(part.get("speed") or 1)


def _lasts(part: dict[str, Any]) -> float:
    """Seconds of a part in the finished clip."""
    return (part["end"] - part["start"]) / _speed(part)


def _meet(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    """Whether a part goes on where the one before it stops: then only the boxes change there."""
    return bool(a and b) and a["end"] == b["start"] and _speed(a) == _speed(b) == 1


def _said(cue: dict[str, Any]) -> bool:
    return bool(str(cue.get("text", "")).strip() or str(cue.get("translation", "")).strip())


def build_spec(project: dict[str, Any]) -> dict[str, Any]:
    """Turn an editor project into a clip spec."""
    layout, shots, total = project.get("layout", "fit"), [], 0.0
    cover, chosen = project.get("cover_at"), project.get("cover_from")
    segments = project["segments"]
    for before, segment, then in zip([None, *segments], segments, [*segments[1:], None], strict=False):
        start, end = float(segment["start"]), float(segment["end"])
        subs: list[dict[str, Any]] = []
        # Where the video runs faster nobody can be heard, so there are no words either.
        cues = [] if _speed(segment) != 1 else [c for c in project["cues"] if _said(c)]
        cues.sort(key=lambda c: c["start"])
        for cue, after in zip_longest(cues, cues[1:]):
            # Where two lines overlap, the later one takes over, so none of them disappears.
            until = after["start"] if after and after["start"] > cue["start"] else cue["end"]
            a = max(cue["start"] - start, subs[-1]["end"] if subs else 0.0)
            b = min(cue["end"], until, end) - start
            text, translation = str(cue.get("text", "")).strip(), str(cue.get("translation", "")).strip()
            if project.get("swap") and translation:
                text, translation = translation, text
            if project.get("single"):
                translation = ""
            if not subs and a < 0.3 and cue["end"] > end and _meet(segment, then):  # even if its words come after it
                a = 0.0
            if b - a < 0.05 or not (text or translation):
                continue
            # A cut through the edge of a line would only flash it.
            goes_on = cue["start"] < start and _meet(before, segment) or cue["end"] > end and _meet(segment, then)
            if b - a < 0.3 and b - a < (cue["end"] - cue["start"]) / 2 and not goes_on:
                continue
            if not subs and a < 0.3:  # words in the very first picture, not a blink after it
                a = 0.0
            sub = {"start": round(a, 3), "end": round(b, 3), "text": text or translation}
            if text and translation:
                sub["translation"] = translation
            if cue.get("emphasis", "normal") != "normal":
                sub["emphasis"] = cue["emphasis"]
            subs.append(sub)
        shot: dict[str, Any] = {"start": start, "end": end, "subs": subs}
        if _speed(segment) != 1:
            shot["speed"] = segment["speed"]
        look = segment.get("layout") or layout  # a part of the clip may have a layout and boxes of its own
        if look != layout:
            shot["layout"] = look
        shot |= {box: segment.get(box) or project.get(box) for box in BOXES[look]}
        shots.append(shot)
        if chosen is not None and start <= chosen < end:  # the picture somebody chose is still in the clip
            cover, chosen = round(total + (chosen - start) / _speed(segment), 3), None
        total += _lasts(segment)
    spec: dict[str, Any] = {"id": project["id"], "src": project["video"], "layout": layout, "shots": shots}
    if project.get("size"):
        spec["subtitle_size"] = project["size"]
    if words := str(project.get("bigwords") or "").strip():
        spec["title"] = words
    if project.get("hide"):
        spec["hide"] = project["hide"]
    if music := project.get("music"):
        spec["music"] = {"src": music["file"], "start": music.get("start") or 0, "level": music.get("level") or "soft"}
    if cover is not None and cover < total:  # the clip may be shorter by now
        # A shot is cut to whole frames, so the last picture comes a little before the sum of the lengths.
        spec["cover_at"] = round(max(0.0, min(cover, total - 0.1 - 0.04 * len(shots))), 3)
    if total > DEFAULT_MAX_DURATION:  # the page already warns about long clips
        spec["max_duration"] = int(total) + 1
    return spec


def _without(asked: list[list[float]], done: list[list[float]]) -> list[list[float]]:
    """What is left of some stretches of time when others are taken away. Crumbs under a second are not worth it."""
    left = [[a, b] for a, b in asked]
    for c, d in done:
        left = [part for a, b in left for part in ([a, min(b, c)], [max(a, d), b]) if part[1] > part[0]]
    return [[a, b] for a, b in left if b - a >= 1]


def _together(parts: Iterable[Iterable[float]]) -> list[list[float]]:
    """Stretches of time in order, as few as possible."""
    out: list[list[float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in parts):
        if out and a <= out[-1][1] + 0.01:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _heard(project: dict[str, Any]) -> list[list[float]]:
    """The parts of the video that have their subtitles. Before 0.6 it was always all or nothing."""
    whole = [[0.0, project["duration"]]] if project["cues"] else []
    return project["heard"] if isinstance(project.get("heard"), list) else whole


def _content(project: dict[str, Any]) -> list[Any]:
    """All that decides what a finished file contains, to tell whether one is still up to date."""
    spec = build_spec(project)
    spec.pop("cover_at", None)
    return [spec, sorted(resolve(f) for f in project["formats"])]


def _fresh(project: dict[str, Any]) -> bool:
    return "made" not in project or project["made"] == json.loads(json.dumps(_content(project)))


def _shared(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> float:
    """How much of the longer one of two choices from a video is in the other one too, as in editor.html.

    It counts seconds of the finished clip: a minute of waiting that runs 20 times faster is only 3 of them.
    """
    lengths = [sum(map(_lasts, parts)) for parts in (a, b)]
    pairs = [(max(0.0, min(s["end"], o["end"]) - max(s["start"], o["start"])), s, o) for s in a for o in b]
    both = sum(overlap / max(_speed(s), _speed(o)) for overlap, s, o in pairs)
    return both / max(0.001, max(lengths))


def _settle(project: dict[str, Any]) -> None:
    """Every moment of the video has finished files of its own. Bring up those of the one that is chosen now.

    With slightly other ends it is a new version of that clip. A highlight out of it, or a longer part with it in
    there, is a clip of its own: in doubt nothing is replaced.
    """
    clip: dict[str, Any] = {"n": 0, "outputs": [], "takes": 0}
    most = 2 / 3
    for made in project.get("clips", []):
        share = _shared(made["parts"], project["segments"])
        if made["idea"] == project.get("idea") and share > most:
            clip, most = made, share
    for k in ("made", "cover_from"):
        project.pop(k, None)
    project |= {k: clip[k] for k in ("outputs", "takes", "made", "cover_from") if k in clip} | {"clip": clip["n"]}


def _nth(name: str, clip: int) -> str:
    """The first clip of a video has the plain names. The others have a number, so that they never replace it."""
    return name if clip < 2 else f"{name}-{clip}"


def _check(project: dict[str, Any], base: dict[str, int] | None, by: str, fields: Iterable[str]) -> None:
    """Stop when somebody other than page `by` has changed one of these fields since that page read them."""
    revs, authors = project.get("revs", {}), project.get("by", {})
    if base is not None and any(revs.get(k, 0) != base.get(k, 0) and not (by and authors.get(k) == by) for k in fields):
        raise Conflict("This project was changed in another tab. Reload the page to see the newer version.")


def _replace(new: Path, old: Path) -> None:
    """Windows refuses this while somebody still reads the old file, such as the browser that has just played it."""
    for wait in (0.1, 0.2, 0.5, 1, 2, 4, 8, 8, 0):
        try:
            new.replace(old)
            return
        except PermissionError as e:
            if not wait:
                raise SplitclipError(f"{old.name} is open in another program. Close it there and try again.") from e
            time.sleep(wait)


def _sweep(folder: Path, names: str) -> None:
    """Remove unfinished work from a computer that was switched off, but not what another splitclip is doing now."""
    for old in folder.glob(names):
        if time.time() - old.stat().st_mtime > 6 * 3600:
            shutil.rmtree(old, ignore_errors=True)


def _first_words(spec: Spec) -> float | None:
    """A moment with the first subtitle on screen: a better cover than some frame in the middle."""
    at = 0.0
    for shot in spec.shots:
        for sub in shot.subs:
            return round(at + sub.start + min(1.0, (min(sub.end, shot.duration) - sub.start) / 2), 2)
        at += shot.duration
    return None


def _keep_song(folder: Path, song: Path, name: str) -> dict[str, Any]:
    """Copy music into a project. Its new name says what is in it, so a finished clip knows when it is another song."""
    if not (length := sound_length(song)):
        raise SplitclipError("There is no sound in that file")
    mark = hashlib.sha256()
    with song.open("rb") as file:
        while block := file.read(CHUNK):
            mark.update(block)
    kind = re.sub(r"[^a-z0-9]", "", Path(name).suffix.lower())[:8] or "mp3"
    kept = folder / f"music-{mark.hexdigest()[:12]}.{kind}"
    if not kept.is_file() or kept.stat().st_size != song.stat().st_size:  # the disk may have been full the last time
        shutil.copyfile(song, kept)
    return {"file": kept.name, "name": name, "seconds": round(length, 2)}


def _look(project: dict[str, Any]) -> dict[str, Any]:
    """How a clip looks, for “Same as last time”. A ValueError or its like means that the project is damaged."""
    time: Counter[str] = Counter()
    for s in project["segments"]:  # parts of a clip can look different: then it is the look that lasts longest
        layout = s.get("layout") or project["layout"]
        boxes = {box: s.get(box) or project.get(box) for box in BOXES[layout]}
        time[json.dumps([layout, boxes])] += _lasts(s)
    layout, boxes = json.loads(time.most_common(1)[0][0])
    size = project.get("size") or "normal"
    formats = list(dict.fromkeys(resolve(f) for f in project["formats"]))
    if not formats or size not in TEXT_SIZES:
        raise ValueError("not a finished clip")
    hide = project.get("hide") or []
    for x, y, w, h in [*boxes.values(), *hide]:
        if not (0 <= x < x + w <= project["width"] and 0 <= y < y + h <= project["height"]):
            raise ValueError("a box outside the picture")
    swap, single = bool(project.get("swap")), bool(project.get("single"))
    look = {"formats": formats, "layout": layout, "size": size, "swap": swap, "single": single, **boxes}
    return look | {k: project[k] for k in ("hide", "music") if project.get(k)}


def _default_boxes(width: int, height: int) -> dict[str, list[int]]:
    """A camera in the bottom left corner and the rest as the screen: a common stream layout.

    And a square in the middle, for one person in a wide picture.
    """
    cam_w, cam_h, side = width // 4, height // 3, min(width, height)
    return {
        "cam_crop": [0, height - cam_h, cam_w, cam_h],
        "scr_crop": [cam_w, 0, width - cam_w, height],
        "pic_crop": [(width - side) // 2, (height - side) // 2, side, side],
    }


def _by_hand(project: dict[str, Any]) -> dict[str, Any]:
    """What somebody did in step 3 before 0.7, which did not write it down: those boxes are not moved by themselves."""
    if "boxed" in project or "chosen" in project:
        return {}
    first = _default_boxes(project.get("width", 0), project.get("height", 0))
    moved = any(project.get(box, at) != at for box, at in first.items())
    own = moved or any(s.get(key) for s in project["segments"] for key in ("layout", *first))
    return ({"boxed": "own"} if own else {}) | ({"chosen": True} if project.get("layout", "fit") != "fit" else {})


class Studio:
    """Projects on disk and the background jobs that work on them."""

    def __init__(self, root: Path):
        self.root = root
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.stops: dict[str, threading.Event] = {}
        self.heavy = threading.Lock()  # one transcription or render at a time
        self.trouble = (0.0, "")  # when something last went wrong, and what: for `report`

    def note(self, trouble: str) -> None:
        self.trouble = (time.monotonic(), self.scrub("\n".join(trouble.strip().splitlines()[-14:])))

    def folder(self, pid: str) -> Path:
        if safe_id(pid) != pid or not (self.root / pid / "project.json").is_file():
            raise SplitclipError(f"No project called {pid!r}")
        return self.root / pid

    def load(self, pid: str) -> dict[str, Any]:
        project = json.loads((self.folder(pid) / "project.json").read_text(encoding="utf-8"))
        if project.get("outputs") and "clips" not in project:  # before 0.7 there was one finished clip at a time
            made = project.setdefault("made", json.loads(json.dumps(_content(project))))
            parts = [{"start": s["start"], "end": s["end"]} for s in made[0]["shots"]]
            first = {"n": 1, "idea": None, "title": "", "parts": parts, "outputs": project["outputs"]}
            first["cover_from"] = project.get("cover_from")
            project["clips"] = [first | {"made": made, "takes": project.get("takes", 1)}]
            _settle(project)  # another part may have been chosen since
        return project | _by_hand(project)

    def save(self, project: dict[str, Any]) -> None:
        path = self.root / project["id"] / "project.json"
        temp = path.with_suffix(f".{threading.get_ident()}.tmp")
        temp.write_text(json.dumps(project, ensure_ascii=False, indent=1), encoding="utf-8")
        _replace(temp, path)

    def update(
        self, pid: str, changes: dict[str, Any], allowed: tuple[str, ...] = EDITABLE,
        base: dict[str, int] | None = None, by: str = "", seen: dict[str, int] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Save some fields. `base` holds the revision of each field that page `by` made the change on.

        `seen` says how many of the lines that are being written down it has: the others are kept.
        """
        with self.lock:
            project = self.load(pid)
            changes = {k: v for k, v in changes.items() if k in allowed}
            if (music := changes.get("music")) and not MUSIC_FILE.fullmatch(music["file"]):
                raise SplitclipError("Bad file name")
            _check(project, base, by, changes)
            if (job := self.jobs.get(pid, {})).get("rows") and "cues" in changes and seen is not None:
                count = int(seen.get(job["run"], 0 if job["state"] == "running" else len(job["rows"])))
                if new := job["rows"][count : job["kept"]]:
                    changes["cues"] = sorted(changes["cues"] + new, key=lambda c: c["start"])
                    changes["heard"] = _together([*(changes.get("heard") or _heard(project)), *job["heard"]])
                job["kept"] = max(job["kept"], count)
            revs = project.setdefault("revs", {})
            project |= changes
            revs |= {k: revs.get(k, 0) + 1 for k in changes}
            project["by"] = project.get("by", {}) | dict.fromkeys(changes, by)
            if changes.keys() & {"segments", "idea", "clips"}:
                _settle(project)
            self.save(project)
        return project

    def delete(self, pid: str) -> None:
        """Remove a project, its copy of the video and its exports. An original elsewhere stays."""
        folder, search = self.folder(pid), f"{pid}+faces"
        if stop := self.stops.get(search):
            stop.set()
        for _ in range(100):  # Windows does not delete a video that is being read
            if self.jobs.get(search, {}).get("state") != "running":
                break
            time.sleep(0.05)
        with self.lock:
            if self.jobs.get(pid, {}).get("state") == "running":
                raise SplitclipError("Still working on the previous step. Please wait for it to finish.")
            shutil.rmtree(folder)

    def discard(self, pid: str, n: int) -> list[dict[str, Any]]:
        """Delete finished clip `n` of a video, with all its files. Says which ones are left."""
        folder = self.folder(pid)
        with self.lock:
            if self.jobs.get(pid, {}).get("state") == "running":
                raise SplitclipError("Still working on the previous step. Please wait for it to finish.")
            project = self.load(pid)
            for ratio in SIZES:
                for file in (folder / "out").glob(f"{_nth(pid, n)}-{ratio.replace(':', 'x')}.*"):
                    file.unlink()
            shutil.rmtree(folder / "out" / _nth("clean", n), ignore_errors=True)
            (folder / f"{_nth('spec', n)}.json").unlink(missing_ok=True)
            project["clips"] = [c for c in project.get("clips", []) if c["n"] != n]
            _settle(project)
            self.save(project)
        return project["clips"]

    def new_folder(self, name: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        base = safe_id(name[:60])
        for n in range(1, 10_000):
            folder = self.root / (base if n == 1 else f"{base}-{n}")
            try:
                folder.mkdir()
                return folder
            except FileExistsError:
                continue
        raise SplitclipError("Too many projects with the same name")

    def create(self, folder: Path, video: Path, name: str, **extra: Any) -> dict[str, Any]:
        info = probe(video)
        if info.duration <= 0:
            raise SplitclipError(f"Could not read the length of {video.name}")
        if music := extra.get("music"):  # from an agent, as a path
            extra["music"] = music | _keep_song(folder, Path(music["file"]), music["name"])
        project = {
            "id": folder.name,
            "name": name,
            "video": str(video),
            "width": info.width,
            "height": info.height,
            "duration": info.duration,
            "has_audio": info.has_audio,
            "cues": [],
            "segments": [{"start": 0.0, "end": round(min(info.duration, 30.0), 2)}],
            "layout": "fit",
            "formats": ["9:16"],
            "swap": False,
            "size": "large",
            "picked": False,
            "language": "auto",
            "outputs": [],
            **_default_boxes(info.width, info.height),
            **extra,
        }
        self.save(project)
        return project

    def open_path(self, raw: str) -> dict[str, Any]:
        video = Path(raw.strip().strip("'\"")).expanduser().resolve()
        probe(video)  # fail before making a folder
        return self.create(self.new_folder(video.stem), video, video.name)

    def open_demo(self) -> dict[str, Any]:
        with contextlib.suppress(SplitclipError, ValueError):
            if (project := self.load("demo")).get("name") == DEMO:
                return project
        folder = self.new_folder("demo")
        demo.write_demo(folder)
        cues = [
            {
                "start": round(shot["start"] + s["start"], 3),
                "end": round(shot["start"] + s["end"], 3),
                "text": s["text"],
                "translation": s["translation"],
                "emphasis": s.get("emphasis", "normal"),
            }
            for shot in demo.SPEC["shots"]
            for s in shot["subs"]
        ]
        # Where the streamer can be found, the sample shows it: step 3 does the same as with a video of one's own.
        boxes = {"layout": "split", "cam_crop": list(demo.CAM_BOX), "scr_crop": [485, 130, 1000, 818]}
        return self.create(
            folder, folder / demo.SPEC["src"], DEMO, cues=cues, segments=[{"start": 0.0, "end": 7.5}],
            **({} if faces.ready() else boxes),
        )  # fmt: skip

    def projects(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(self.root.glob("*/project.json"), key=lambda p: -p.stat().st_mtime):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                folder = path.parent
                found.append(
                    {
                        "id": data["id"], "name": data["name"], "duration": data["duration"],
                        "changed": path.stat().st_mtime,
                        "size": sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()),
                    }
                )  # fmt: skip
            except (ValueError, KeyError, TypeError, OSError):
                continue  # a damaged project must not hide the others
        return found

    def last_look(self, pid: str) -> dict[str, Any]:
        """The look of the clip that was finished last in another project, or nothing. The sample does not count."""
        here = self.load(pid)
        done = [(f.stat().st_mtime, f) for f in self.root.glob("*/spec*.json")]  # written when a clip is finished
        for _, file in sorted(done, reverse=True):
            with contextlib.suppress(ValueError, LookupError, TypeError, AttributeError, OSError, SplitclipError):
                project = json.loads(file.with_name("project.json").read_text(encoding="utf-8"))
                if file.parent.name != pid and project.get("clips", project["outputs"]) and project["name"] != DEMO:
                    look, same = _look(project), all(project[k] == here[k] for k in ("width", "height"))
                    if "music" in look:
                        if (file.parent / look["music"]["file"]).is_file():
                            look["music"] = look["music"] | {"from": file.parent.name}
                        else:
                            del look["music"]
                    return {k: v for k, v in look.items() if same or not k.endswith("_crop") and k != "hide"}
        return {}

    def add_music(self, pid: str, song: Path, name: str) -> dict[str, Any]:
        """Put music into a project's folder. The page saves the answer as `music`, so that undo works as always."""
        folder = self.folder(pid)
        kept = _keep_song(folder, song, name)
        used = json.dumps(self.load(pid))  # another finished clip in it may have music of its own
        for old in folder.glob("music-*"):  # no longer used, and hardly anybody still wants to undo that
            if old.name != kept["file"] and old.name not in used and time.time() - old.stat().st_mtime > 6 * 3600:
                with contextlib.suppress(OSError):
                    old.unlink()
        _sweep(folder, "new-music*")
        return {"start": 0, "level": "soft"} | kept

    def same_music(self, pid: str, other: str) -> dict[str, Any]:
        """The music of another project, for “Same as last time”."""
        if not (music := self.load(other).get("music")):
            raise SplitclipError("That project has no music")
        return self.add_music(pid, self.folder(other) / music["file"], music["name"]) | {
            k: music[k] for k in ("start", "level") if k in music
        }

    # Background jobs

    def start(
        self, key: str, kind: str, work: Callable[[Callable[[str], None]], Any], quick: bool = False, **more: Any,
    ) -> dict[str, Any]:  # fmt: skip
        """Run `work` in the background. A `quick` one waits for no other job, and ends an older one of its key."""
        with self.lock:
            if self.jobs.get(key, {}).get("state") == "running":
                if not quick:
                    raise SplitclipError("Still working on the previous step. Please wait for it to finish.")
                self.stops[key].set()
            job = {"kind": kind, "state": "running", "message": "", "error": "", "result": None, **more}
            self.jobs[key] = job
            stop = self.stops[key] = threading.Event()

        def body() -> None:
            cancel_with(stop)
            try:
                if not quick and not self.heavy.acquire(blocking=False):
                    job["message"] = "waiting for another job"
                    while not self.heavy.acquire(timeout=0.3):
                        check_cancelled()
                try:
                    job["result"] = work(lambda m: job.update(message=m))
                finally:
                    if not quick:
                        self.heavy.release()
                job["state"] = "done"
            except Cancelled:
                job.update(state="cancelled", error="Stopped")
            except SplitclipError as e:
                job.update(state="failed", error=str(e))
                self.note(f"{kind}: {e}")
            except Exception as e:  # show it in the page instead of losing it with the thread
                traceback.print_exc()
                job.update(state="failed", error=f"{type(e).__name__}: {e}")
                self.note(f"{kind}: {traceback.format_exc()}")

        threading.Thread(target=body, daemon=True).start()
        return job

    def job(self, key: str, seen: str = "") -> dict[str, Any]:
        """How a job is doing. Listening also hands out its lines, from number `seen` on."""
        job = self.jobs.get(key) or {"state": "idle"}
        if "rows" not in job:
            return job
        with self.lock:
            return job | {"rows": job["rows"][int(seen) :] if seen else []}

    def transcribe(
        self, pid: str, language: str = "auto", parts: Iterable[Iterable[float]] = (), by: str = "", mirror: str = "",
        base: dict[str, int] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Write down what is said in these parts, or everywhere, wherever that has not been done yet.

        Finished lines are saved as they come, so a stop keeps them. They are only ever added to what is there.
        """
        project, run = self.load(pid), secrets.token_hex(4)
        _check(project, base, by, ("cues", "heard"))
        known = {(c["start"], c["text"]) for c in project["cues"]}  # version 0.5 left no note of what it had heard
        video, length = Path(project["video"]), project["duration"]
        chosen = [(float(a), float(b)) for a, b in parts]
        asked = [(max(0.0, a - MARGIN), min(length, b + MARGIN)) for a, b in chosen] or [(0.0, length)]
        todo = _without(_together(asked), _heard(project))
        if not todo:
            raise SplitclipError("There are subtitles for all of this already")
        amount = sum(b - a for a, b in todo)
        edges = {0.0, length, *(t for part in _heard(project) for t in part)}

        def broken(cue: srt.Cue, start: float, end: float) -> bool:
            """A sentence cut through by the end of the margin. Its other half may be asked for later."""
            first = cue.start < start + 0.2 and start not in edges
            last = cue.end > end - 0.2 and end not in edges
            return bool(chosen) and (first or last) and not any(cue.start < b and cue.end > a for a, b in chosen)

        def listen(start: float, end: float, before: float, log: Callable[[str], None]) -> None:
            job = self.jobs[pid]
            told, heard = job["rows"], job["heard"]

            def progress(text: str) -> None:
                if at := re.fullmatch(r"listening (\d+)%", text):  # of everything that was asked for
                    done = before + (end - start) * int(at[1]) / 100
                    text = f"listening {100 * done / amount:.0f}%"
                log(text)

            def more(cues: list[srt.Cue], until: float) -> None:
                whole = [c for c in cues if not broken(c, start, end)]
                a = cues[0].end if cues and cues[0] not in whole else start
                b = cues[-1].start if cues and cues[-1] not in whole and cues[-1].end > end - 0.2 else min(end, until)
                rows = [
                    {"start": c.start, "end": c.end, "text": srt.join(c.lines), "translation": "", "emphasis": "normal"}
                    for c in whole
                    if (c.start, srt.join(c.lines)) not in known
                ]
                self.hear(pid, told + rows, _together([*heard, (a, max(a, b))]))

            stop = None if end >= length else end
            cues = speech.transcribe(
                video, language=language, log=progress, start=start, end=stop, on_cues=more, endpoint=mirror
            )
            more(cues, end)

        def work(log: Callable[[str], None]) -> int:
            before = 0.0
            for start, end in todo:
                listen(start, end, before, log)
                before += end - start
            return len(self.jobs[pid]["rows"])

        self.start(pid, "speech", work, run=run, rows=[], heard=_heard(project), kept=0, amount=amount)
        with self.lock:  # from here on, another tab that still shows the old lines cannot save over the new ones
            project = self.load(pid)
            project.setdefault("heard", _heard(project))
            revs, authors = project.setdefault("revs", {}), project.setdefault("by", {})
            revs["cues"], authors["cues"] = revs.get("cues", 0) + 1, by
            if self.jobs[pid]["run"] == run and not self.jobs[pid]["kept"]:
                project["seen"] = {run: 0}
            self.save(project)
        return {"run": run, "revs": revs}

    def hear(self, pid: str, rows: list[dict[str, Any]], heard: list[list[float]]) -> None:
        """Add the lines that are new to the project, whatever somebody did to the others meanwhile."""
        with self.lock:
            job, project = self.jobs[pid], self.load(pid)
            new, stopped = rows[job["kept"] :], job["kept"] > len(job["rows"])
            job |= {"rows": rows, "heard": heard}
            if stopped:  # the page went back to what was there before
                return
            job["kept"] = len(rows)
            project["cues"] = sorted(project["cues"] + new, key=lambda c: c["start"])
            project["heard"] = _together([*project.get("heard", []), *heard])
            project["seen"] = {job["run"]: len(rows)}
            self.save(project)

    def streamer(self, pid: str, parts: Iterable[Iterable[float]], ratio: str, about: str) -> str:
        """Find the streamer in these parts, beside whatever else is going on.

        The answer stays with the project, under the words by which the page knows what it was about.
        """
        project, key = self.load(pid), f"{pid}+faces"
        chosen = [(float(a), float(b)) for a, b in parts]

        def work(log: Callable[[str], None]) -> dict[str, Any]:
            video = Path(project["video"])
            looks = faces.looks(video, probe(video), chosen, ratio, log)
            with self.lock:
                now = self.load(pid)
                now["found"] = dict([*now.get("found", {}).items(), (about, looks)][-12:])  # the other moments too
                self.save(now)
            return {about: looks}

        self.start(key, "faces", work, quick=True)
        return key

    def preview(self, pid: str) -> None:
        """Make a copy the browser can play, for formats it can't, such as MKV or ProRes."""
        project, folder = self.load(pid), self.folder(pid)

        def work(log: Callable[[str], None]) -> str:
            log("making a preview the browser can play")
            temp, info = folder / "preview.part.mp4", probe(Path(project["video"]))
            look = ",".join([*upright(info, folder), "scale=-2:'2*trunc(min(720,ih)/2)'"])
            ffmpeg(
                "-i", project["video"], "-filter_complex", f"[0:v:{info.stream}]{look}[v]",
                "-map", "[v]", "-map", f"0:a:{info.audio}?", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", temp, cwd=folder,
            )  # fmt: skip
            temp.replace(folder / "preview.mp4")
            return "preview.mp4"

        self.start(pid, "preview", work)

    def export(self, pid: str, base: dict[str, int] | None = None, by: str = "") -> None:
        project, folder = self.load(pid), self.folder(pid)
        _check(project, base, by, (k for k in EDITABLE if k not in ASIDE))
        ratios = list(dict.fromkeys(resolve(f) for f in project["formats"]))
        if not ratios:
            raise SplitclipError("Choose at least one platform")
        data = build_spec(project)
        spec = parse_spec(data, folder)
        if spec.cover_at is None and (cover := _first_words(spec)) is not None:
            data["cover_at"] = cover
            spec = parse_spec(data, folder)
        clips = project.get("clips", [])
        clip = project.get("clip") or 1 + max((c["n"] for c in clips), default=0)

        def work(log: Callable[[str], None]) -> list[dict[str, Any]]:
            # Finished files change places with the old ones all at once, so that a stopped job leaves no mixture.
            out, outputs = folder / "out", []
            _sweep(folder, "out.new*")
            new = Path(tempfile.mkdtemp(prefix="out.new", dir=folder))
            try:
                make(log, new, outputs)
                out.mkdir(exist_ok=True)
                shutil.rmtree(out / _nth("clean", clip), ignore_errors=True)  # made from what is replaced now
                made = [(file, out / file.name) for file in new.iterdir()]
                for _, old in made:
                    if old.exists():
                        _replace(old, old)  # changes nothing, but shows whether it can be replaced
                for file, old in made:
                    _replace(file, old)
                text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"  # `clean` makes this same clip again
                (folder / f"{_nth('spec', clip)}.json").write_text(text, encoding="utf-8")
            finally:
                shutil.rmtree(new, ignore_errors=True)
            parts = [{k: s[k] for k in ("start", "end", "speed") if s.get(k) is not None} for s in project["segments"]]
            at = project.get("title_for")  # the title of another moment may still be around
            title = project.get("title") if at and _shared(parts, [{"start": at[0], "end": at[1]}]) else ""
            done = {"n": clip, "idea": project.get("idea"), "title": title, "parts": parts, "outputs": outputs}
            done |= {"made": json.loads(json.dumps(_content(project))), "takes": project.get("takes", 0) + 1}
            done["cover_from"] = project.get("cover_from")
            every = [c for c in clips if c["n"] != clip] + [done]
            self.update(pid, {"clips": sorted(every, key=lambda c: c["n"])}, ("clips",))
            return outputs

        def make(log: Callable[[str], None], out: Path, outputs: list[dict[str, Any]]) -> None:
            for i, ratio in enumerate(ratios, 1):
                prefix = f"{ratio} ({i}/{len(ratios)}) " if len(ratios) > 1 else ""
                name = f"{_nth(pid, clip)}-{ratio.replace(':', 'x')}"
                done = render(spec, out, lambda m, p=prefix: log(p + m), ratio, name)
                log(prefix + "checking the result")
                problems = audit(done.video, silent=spec.silent()).problems
                if not any(shot.subs for shot in spec.shots):  # a clip without words is a choice
                    problems.remove("subtitle file has no cues")
                if not project["has_audio"]:  # nor can a silent video be too quiet
                    problems = [p for p in problems if not p.startswith(("loudness", "silence"))]
                outputs.append(
                    {
                        "ratio": ratio,
                        "video": done.video.name,
                        "srt": done.srt.name,
                        "cover": done.cover.name,
                        "duration": round(done.duration, 2),
                        "problems": problems,
                        "words": any(shot.subs for shot in spec.shots),
                    }
                )

        self.start(pid, "export", work)

    def clean(self, pid: str) -> None:
        """The clip as it was last made, without subtitles in the picture, for another editor."""
        project, folder = self.load(pid), self.folder(pid)
        if not project["outputs"]:  # another tab has gone on to another moment
            raise SplitclipError("This part has not been made into a video yet")
        spec = load_spec(folder / f"{_nth('spec', project.get('clip', 1))}.json")
        clean = folder / "out" / _nth("clean", project.get("clip", 1))

        def work(log: Callable[[str], None]) -> list[str]:
            files: list[Path] = []
            shutil.rmtree(clean, ignore_errors=True)
            for i, made in enumerate(project["outputs"], 1):
                prefix = f"{made['ratio']} ({i}/{len(project['outputs'])}) " if len(project["outputs"]) > 1 else ""
                name = Path(made["video"]).stem
                files += render_clean(spec, clean, lambda m, p=prefix: log(p + m), made["ratio"], name)
            return [f.name for f in files]

        self.start(pid, "clean", work)

    def report(self, pid: str = "", seen: Iterable[str] = ()) -> str:
        """What a helper needs to know, as text the user reads first. No names, words, paths or links."""
        how = " (Windows app)" if os.environ.get(APP_ENV) else " (Mac icon)" if os.environ.get(icon.ICON_ENV) else ""
        lines = [f"splitclip {__version__}{how}", platform.platform()]
        lines.append(f"Python {platform.python_version()}, {platform.machine()}, {os.cpu_count()} cores")
        tools = [f"{name} {'ok' if ok else 'MISSING'}" for name, _, ok, _ in doctor()]
        free = shutil.disk_usage(self.root if self.root.exists() else Path.home()).free / 1e9
        lines.append(f"{', '.join(tools)}, model {'ok' if speech.ready() else 'not here yet'}, {free:.0f} GB free")
        with contextlib.suppress(SplitclipError, OSError, ValueError):  # it can be the project that is broken
            p = self.load(pid)
            size = Path(p["video"]).stat().st_size / 1e6 if Path(p["video"]).is_file() else 0
            lines.append(
                f"video {Path(p['video']).suffix}, {p['width']}x{p['height']}, {p['duration']:.0f} s, {size:.0f} MB, "
                f"sound {'yes' if p['has_audio'] else 'no'}, {len(p['cues'])} lines, "
                f"{1 + sum(not _meet(*two) for two in pairwise(p['segments']))} parts, "
                f"{p['layout']}, {' '.join(p['formats'])}"
            )
            faster, hidden = sum(_speed(s) != 1 for s in p["segments"]), len(p.get("hide") or [])
            more = [f"{faster} faster parts"] * bool(faster) + [f"{hidden} hidden boxes"] * bool(hidden)
            more += [what for what, key in (("big words", "bigwords"), ("music", "music")) if p.get(key)]
            if more:
                lines.append("with " + ", ".join(more))
        lines += ["On screen: " + self.scrub(text) for text in seen]
        at, trouble = self.trouble
        if trouble:
            lines += ["", f"Last error, {(time.monotonic() - at) / 60:.0f} minutes ago:", self.scrub(trouble)]
        return "\n".join(lines)

    def scrub(self, text: str) -> str:
        """Take out what people may not want to show: this text is meant for a public page."""
        code = Path(__file__).resolve().parents[1]
        hidden = {str(self.root): "[projects]", str(code): "[app]", sys.prefix: "[python]", str(Path.home()): "~"}
        ids = []
        for file in self.root.glob("*/project.json"):
            ids.append(file.parent.name)
            with contextlib.suppress(OSError, ValueError, AttributeError):
                p = json.loads(file.read_text(encoding="utf-8"))
                video, name = str(p.get("video", "")), str(p.get("name", ""))
                hidden |= dict.fromkeys((video, Path(video).name, name), "[video]")
        text = unicodedata.normalize("NFC", text)
        for name in sorted(hidden, key=len, reverse=True):
            plain = unicodedata.normalize("NFC", name)
            for spelling in {plain, plain.replace("\\", "\\\\"), plain.replace("\\", "/")}:
                if len(spelling) > 3:
                    text = text.replace(spelling, hidden[name])
        for pid in sorted(ids, key=len, reverse=True):
            if not re.fullmatch(r"clip(-\d+)?", pid):  # what a name without Latin letters becomes
                text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(pid)}(?![A-Za-z0-9])", "[project]", text)
        for pattern, stand_in in PRIVATE:
            text = re.sub(pattern, stand_in, text)
        return text

    def cover(self, pid: str, at: float) -> None:
        """Use another moment of the finished clip as its cover, in every shape."""
        folder, project = self.folder(pid) / "out", self.load(pid)
        at = max(0.0, min([at, *(made["duration"] - 0.1 for made in project["outputs"])]))
        spec = load_spec(self.folder(pid) / f"{_nth('spec', project.get('clip', 1))}.json")
        # From the project, because the video itself may be gone by now.
        info = MediaInfo(*(project[k] for k in ("width", "height", "duration", "has_audio")))
        infos = {shot.src: info for shot in spec.shots}
        for made in project["outputs"]:
            save_cover(spec, made["ratio"], folder / made["video"], at, folder / made["cover"], infos)
        for shot in build_spec(project)["shots"]:  # keep the moment of the video: the next clip may be another one
            if at < _lasts(shot):
                mine = {"cover_from": round(shot["start"] + at * _speed(shot), 3)}
                clips = [c | mine if c["n"] == project.get("clip") else c for c in project.get("clips", [])]
                self.update(pid, {"clips": clips}, ("clips",))
                break
            at -= _lasts(shot)

    def fetch(self, url: str) -> str:
        """Download a link in the background; the job result is the new project's id."""
        if not re.match(r"https?://", url):
            raise SplitclipError("That is not a web link")
        key = "download"

        def work(log: Callable[[str], None]) -> str:
            log("downloading")
            folder = self.new_folder(name_of(url))
            try:
                download(url, folder / "source.mp4")
                return self.create(folder, folder / "source.mp4", url)["id"]
            except BaseException:
                shutil.rmtree(folder, ignore_errors=True)
                raise

        self.start(key, "download", work)
        return key

    def reveal(self, pid: str, clean: bool = False) -> None:
        folder = self.folder(pid) / "out" / (_nth("clean", self.load(pid).get("clip", 1)) if clean else "")
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])


def _action(path: str) -> str:
    """What a request was about, without the project it names."""
    parts = path.strip("/").split("/")
    return parts[0] if parts[0] != "api" else parts[-1] if len(parts) in (2, 4) else parts[1]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def log_message(self, *args: Any) -> None:
        pass

    # Plumbing

    def _send(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str) -> None:
        self.close_connection = True  # an unread request body would corrupt the next request
        self._json({"error": message}, status)

    def _allowed(self, path: str, query: dict[str, str]) -> bool:
        """Only this page may talk to the server: other sites can reach localhost too."""
        host = self.headers.get("Host", "")
        if host not in self.server.hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            return False
        # Not a cookie: browsers send those to every port of this computer.
        given = self.headers.get(KEY_HEADER) or (query.get("key", "") if path.startswith("/media/") else "")
        return secrets.compare_digest(given.encode(), self.server.token.encode())

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_JSON:
            raise SplitclipError("Request is too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise SplitclipError("Expected a JSON object")
        return data

    def _handle(self, route: Callable[[str, dict[str, str]], None]) -> None:
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if self.headers.get("Host", "") in self.server.hosts and url.path == "/":
                return self._page()  # the page itself holds nothing private
            if not self._allowed(url.path, query):
                return self._fail(403, "This link is out of date. Start splitclip again.")
            self.server.last_seen = time.monotonic()
            route(unquote(url.path), query)
        except Conflict as e:
            self._fail(409, str(e))
        except SplitclipError as e:
            self.server.studio.note(f"{_action(url.path)}: {e}")
            self._fail(400, str(e))
        except (ValueError, KeyError, TypeError) as e:
            self.server.studio.note(f"{_action(url.path)}: {traceback.format_exc()}")
            self._fail(400, f"Bad request: {e}")
        except ConnectionError:
            self.close_connection = True  # the browser seeks by dropping connections
        except OSError as e:
            self.server.studio.note(f"{_action(url.path)}: {traceback.format_exc()}")
            self._fail(500, f"{e.strerror or e}: {e.filename or ''}".rstrip(": "))

    def do_GET(self) -> None:
        self._handle(self._get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._handle(self._post)

    def do_PUT(self) -> None:
        self._handle(self._put)

    def _page(self) -> None:
        page = files("splitclip").joinpath("editor.html").read_bytes()
        policy = (
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
            "media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        self._send(200, page, "text/html; charset=utf-8", Content_Security_Policy=policy)

    # Routes

    def _get(self, path: str, query: dict[str, str]) -> None:
        studio = self.server.studio
        parts = path.strip("/").split("/")
        if path == "/api/state":
            tools = {name: {"ok": ok, "detail": detail} for name, _, ok, detail in doctor()}
            self._json(
                {
                    "version": __version__, "projects": studio.projects(), "tools": tools,
                    "platforms": PLATFORMS, "sizes": SIZES, "home": str(studio.root), "model": speech.ready(),
                    "lacks": fonts.undrawable(), "app": bool(os.environ.get(APP_ENV)), "again": start_again(),
                    "icon": icon.found(studio.root), "faces": faces.ready(),
                    "free": shutil.disk_usage(studio.root if studio.root.exists() else Path.home()).free,
                }
            )  # fmt: skip
        elif path == "/api/ping":
            self._json({"ok": True})
        elif parts[:2] == ["api", "project"] and len(parts) == 3:
            project = studio.load(parts[2])
            self._json(project | {"fresh": _fresh(project)})
        elif parts[:2] == ["api", "project"] and len(parts) == 4 and parts[3] == "last":
            self._json(studio.last_look(parts[2]))
        elif parts[:2] == ["api", "job"] and len(parts) == 3:
            self._json(studio.job(parts[2], query.get("seen", "")))
        elif parts[0] == "media" and len(parts) == 3 and parts[2] == "source":
            folder = studio.folder(parts[1])
            preview = folder / "preview.mp4"
            self._file(preview if preview.is_file() else Path(studio.load(parts[1])["video"]))
        elif parts[0] == "media" and len(parts) == 4 and parts[2] == "out":
            if Path(parts[3]).name != parts[3] or parts[3].startswith("."):
                raise SplitclipError("Bad file name")
            self._file(studio.folder(parts[1]) / "out" / parts[3], query.get("download", ""))
        elif parts[0] == "media" and len(parts) == 4 and parts[2] == "music":
            if not MUSIC_FILE.fullmatch(parts[3]):
                raise SplitclipError("Bad file name")
            self._file(studio.folder(parts[1]) / parts[3])
        else:
            self._fail(404, "Not found")

    def _post(self, path: str, query: dict[str, str]) -> None:
        studio, data = self.server.studio, self._body()
        parts = path.strip("/").split("/")
        if path == "/api/open":
            if data.get("url"):
                self._json({"job": studio.fetch(str(data["url"]).strip())})
            elif data.get("demo"):
                self._json(studio.open_demo())
            else:
                self._json(studio.open_path(str(data["path"])))
        elif path == "/api/icon":
            if icon.found(studio.root) is None:
                return self._fail(404, "Not found")
            self._json({"icon": icon.make(studio.root, start_again(), bool(data.get("zh")))})
        elif path == "/api/report":
            seen = data.get("seen")
            seen = [str(text)[:2000] for text in seen[:5]] if isinstance(seen, list) else []
            self._json({"text": studio.report(str(data.get("project") or ""), seen)})
        elif parts[:2] == ["api", "job"] and len(parts) == 4 and parts[3] == "cancel":
            if stop := studio.stops.get(parts[2]):
                stop.set()
            self._json({"ok": True})
        elif parts[:2] == ["api", "project"] and len(parts) == 4:
            pid, action = parts[2], parts[3]
            base, by = data["base"] if isinstance(data.get("base"), dict) else None, str(data.get("by", ""))
            if action in ("clean", "cover"):  # they are about the clip that this page shows
                _check(studio.load(pid), base, by, ("segments", "idea"))
            if action == "save":
                seen = data["seen"] if isinstance(data.get("seen"), dict) else None
                saved = studio.update(pid, data, base=base, by=by, seen=seen)
                now = {k: saved.get(k) for k in ("revs", "clip", "outputs", "takes")}
                return self._json(now | {"fresh": _fresh(saved)})
            elif action == "delete":
                studio.delete(pid)
            elif action == "discard":
                return self._json({"clips": studio.discard(pid, int(data["n"]))})
            elif action == "transcribe":
                parts, mirror = data.get("parts") or [], MIRROR if data.get("mirror") else ""
                return self._json(studio.transcribe(pid, str(data.get("language") or "auto"), parts, by, mirror, base))
            elif action == "faces":
                return self._json({"job": studio.streamer(pid, data["parts"], str(data["ratio"]), str(data["about"]))})
            elif action == "music":
                return self._json(studio.same_music(pid, str(data["from"])))
            elif action == "preview":
                studio.preview(pid)
            elif action == "export":
                studio.export(pid, base, by)
            elif action == "reveal":
                studio.reveal(pid, bool(data.get("clean")))
            elif action == "clean":
                studio.clean(pid)
            elif action == "cover":
                studio.cover(pid, float(data["at"]))
            elif action == "srt":
                cues = [c for c in srt.parse(str(data["text"])) if c.lines]
                if not cues:
                    raise SplitclipError("No subtitles found in that file")
                two = srt.two_languages(cues)
                rows = [
                    {"start": c.start, "end": c.end, "text": c.lines[0] if two else srt.join(c.lines),
                     "translation": srt.join(c.lines[1:]) if two else "", "emphasis": "normal"}
                    for c in cues
                ]  # fmt: skip
                studio.folder(pid)
                return self._json({"cues": rows})
            else:
                return self._fail(404, "Not found")
            self._json({"ok": True})
        else:
            self._fail(404, "Not found")

    def _receive(self, target: Path) -> None:
        left = int(self.headers.get("Content-Length") or 0)
        with target.open("wb") as out:
            while left:
                chunk = self.rfile.read(min(CHUNK, left))
                if not chunk:
                    raise SplitclipError("The upload was interrupted")
                out.write(chunk)
                left -= len(chunk)

    def _put(self, path: str, query: dict[str, str]) -> None:
        if path not in ("/api/upload", "/api/music"):
            return self._fail(404, "Not found")
        name = Path(query.get("name", "video.mp4").replace("\\", "/")).name
        size = int(self.headers.get("Content-Length") or 0)
        studio = self.server.studio
        studio.root.mkdir(parents=True, exist_ok=True)
        if path == "/api/music" and size > MAX_MUSIC:
            raise SplitclipError("That file is too large for music")
        if size > shutil.disk_usage(studio.root).free - (1 << 30):
            raise SplitclipError("Not enough free disk space for this video")
        if path == "/api/music":
            pid = query["project"]
            with tempfile.TemporaryDirectory(prefix="new-music", dir=studio.folder(pid)) as tmp:
                self._receive(Path(tmp) / "song")
                music = studio.add_music(pid, Path(tmp) / "song", name)
            return self._json(music)
        folder = studio.new_folder(Path(name).stem)
        try:
            target = folder / f"source{re.sub(r'[^.A-Za-z0-9]', '', Path(name).suffix) or '.mp4'}"
            self._receive(target)
            self._json(studio.create(folder, target, name))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def _file(self, path: Path, save_as: str = "") -> None:
        if not path.is_file():
            return self._fail(404, f"{path.name} is missing. Was it moved or deleted?")
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if wanted and any(wanted.groups()):
            first, last = wanted.groups()
            start = int(first) if first else max(0, size - int(last))
            end = min(int(last), size - 1) if first and last else size - 1
            if start > end:
                return self._send(416, b"", "text/plain", Content_Range=f"bytes */{size}")
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if save_as:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(save_as, safe='')}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left and (chunk := f.read(min(CHUNK, left))):
                self.wfile.write(chunk)
                left -= len(chunk)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root: Path, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.studio = Studio(root)
        self.token = secrets.token_urlsafe(24)
        self.last_seen = time.monotonic()
        port = self.server_address[1]
        self.hosts = (f"127.0.0.1:{port}", f"localhost:{port}")

    @property
    def url(self) -> str:
        # After the #, so the browser never sends it anywhere.
        return f"http://{self.hosts[0]}/#key={self.token}"

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # browsers drop connections all the time
            super().handle_error(request, client_address)

    def stop_when_idle(self, minutes: float) -> None:
        while True:
            time.sleep(min(5.0, minutes * 30))
            if any(job["state"] == "running" for job in list(self.studio.jobs.values())):
                self.last_seen = time.monotonic()  # somebody may come back for it, so the time starts after the work
            elif time.monotonic() - self.last_seen > minutes * 60:
                return self.shutdown()


def start_again() -> str:
    """What to type to open the editor another time, if it has to be typed."""
    if os.environ.get(APP_ENV):
        return ""
    return 'uvx --python 3.12 "splitclip[all]"' if re.search(r"[\\/]archive-v\d+[\\/]", sys.prefix) else "splitclip"


def _already_open(root: Path) -> str:
    """The address of an editor that is open for the same projects, or nothing. Two of them would only be confusing."""
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        about = json.loads((root / RUNNING).read_text(encoding="utf-8"))
        address, key = about["url"].split("/#key=")
        ours = about["version"] == __version__ and re.fullmatch(r"http://127\.0\.0\.1:\d+", address)
        if ours and _ask(address, key, "/api/ping", timeout=2) == {"ok": True}:
            return about["url"]
    return ""


def _ask(address: str, key: str, path: str, body: Any = None, timeout: float = 60) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(address + path, data, {KEY_HEADER: key})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this computer needs no proxy
    try:
        with opener.open(request, timeout=timeout) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        raise SplitclipError(json.load(e)["error"]) from e


def _say_where(root: Path, url: str) -> None:
    """Leave the address for the next start. The key in it opens the projects, so only this user may read it."""
    with contextlib.suppress(OSError):
        root.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=root, prefix=RUNNING)  # made with mode 600
        with open(handle, "w", encoding="utf-8") as file:
            json.dump({"url": url, "version": __version__}, file)
        os.replace(name, root / RUNNING)


def serve(
    video: str = "", port: int = 0, browser: bool = True, idle: float = 0,
    announce: Callable[[str, bool], None] = lambda url, new: print(url), project: str = "",
) -> None:  # fmt: skip
    root = home()
    # A program that starts the editor for itself (no browser) stops it as well, so it gets one of its own.
    if browser and not port and (link := _already_open(root)):
        if video:
            path = str(Path(video).expanduser().resolve())
            project = _ask(*link.split("/#key="), "/api/open", {"path": path})["id"]
        link += f"&project={project}" if project else ""
        announce(link, False)
        webbrowser.open(link)
        return
    server = Server(root, port)
    link = server.url
    if video:
        project = server.studio.open_path(video)["id"]
    link += f"&project={project}" if project else ""
    announce(link, True)
    if browser:
        _say_where(root, server.url)
        threading.Thread(target=webbrowser.open, args=(link,), daemon=True).start()
    if idle:
        threading.Thread(target=server.stop_when_idle, args=(idle,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if browser and server.url in _read(root / RUNNING):
            (root / RUNNING).unlink(missing_ok=True)


def _read(path: Path) -> str:
    with contextlib.suppress(OSError):
        return path.read_text(encoding="utf-8")
    return ""
