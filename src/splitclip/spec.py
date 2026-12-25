"""The clip spec: parsing and validation.

Every problem is collected and reported at once with its location, because specs are
often written by an agent that can fix all of them in one pass.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import SplitclipError
from .formats import CHOICES, resolve
from .media import MediaInfo

FPS = 30
LAYOUTS = ("split", "fit", "crop")
EMPHASIS = ("normal", "gold", "red")
TEXT_SIZES = {"normal": 1.0, "large": 1.3, "huge": 1.6}
DEFAULT_MAX_DURATION = 90.0
Box = tuple[int, int, int, int]

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_TOP_KEYS = {"$schema", "id", "src", "layout", "format", "subtitle_size", "cover_at", "max_duration", "shots"}
_SHOT_KEYS = {
    "sid", "src", "start", "end", "layout", "cam_crop", "scr_crop", "pic_crop", "scr_still_at", "bw", "context_tag",
    "subs",
}  # fmt: skip
_SUB_KEYS = {"start", "end", "text", "translation", "zh", "en", "speaker", "speaker_col", "emphasis"}


class SpecError(SplitclipError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Invalid spec:\n" + "\n".join(f"  - {p}" for p in problems))


@dataclass(frozen=True)
class Sub:
    start: float
    end: float
    text: str
    translation: str = ""
    speaker: str = ""
    speaker_col: tuple[int, int, int] = (120, 210, 255)
    emphasis: str = "normal"


@dataclass(frozen=True)
class Shot:
    sid: str
    src: Path
    start: float
    end: float
    layout: str = "split"
    cam_crop: Box | None = None
    scr_crop: Box | None = None
    pic_crop: Box | None = None  # the part of the picture that a "crop" shot shows
    scr_still_at: float | None = None
    bw: bool = False
    context_tag: str = ""
    subs: tuple[Sub, ...] = ()

    @property
    def frames(self) -> int:
        return max(1, round((self.end - self.start) * FPS))

    @property
    def duration(self) -> float:
        """Length on screen, rounded to whole frames so subtitles never drift across shots."""
        return self.frames / FPS


@dataclass(frozen=True)
class Spec:
    id: str
    shots: tuple[Shot, ...]
    cover_at: float | None = None
    format: str = "9:16"
    subtitle_size: str = "normal"

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.shots)


class _Reader:
    def __init__(self) -> None:
        self.problems: list[str] = []

    def fail(self, where: str, message: str) -> None:
        self.problems.append(f"{where}: {message}")

    def number(self, obj: dict[str, Any], key: str, where: str, default: float | None = None) -> float | None:
        value = obj.get(key)
        if value is None:
            if default is None:
                self.fail(where, f"`{key}` is required")
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            self.fail(where, f"`{key}` must be a number of seconds, 0 or more (got {value!r})")
            return None
        return float(value)

    def text(self, obj: dict[str, Any], key: str, where: str) -> str:
        value = obj.get(key, "")
        if not isinstance(value, str):
            self.fail(where, f"`{key}` must be text (got {value!r})")
            return ""
        return " ".join(value.split())

    def path(self, obj: dict[str, Any], key: str, where: str) -> str:
        """Like `text`, but a file name keeps its spaces."""
        value = obj.get(key, "")
        if not isinstance(value, str):
            self.fail(where, f"`{key}` must be text (got {value!r})")
            return ""
        return value

    def choice(self, obj: dict[str, Any], key: str, options: tuple[str, ...], default: str, where: str) -> str:
        value = obj.get(key, default)
        if value not in options:
            self.fail(where, f"`{key}` must be one of {', '.join(options)} (got {value!r})")
            return default
        return value

    def integers(self, value: Any, count: int) -> tuple[int, ...] | None:
        if (
            isinstance(value, (list, tuple))
            and len(value) == count
            and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        ):
            return tuple(value)
        return None

    def box(self, obj: dict[str, Any], key: str, where: str) -> Box | None:
        box = self.integers(obj.get(key), 4)
        if box is None:
            self.fail(where, f"`{key}` must be [x, y, width, height] in source pixels")
            return None
        if box[0] < 0 or box[1] < 0 or box[2] < 16 or box[3] < 16:
            self.fail(where, f"`{key}` needs x, y >= 0 and width, height >= 16 (got {list(box)})")
            return None
        return box  # type: ignore[return-value]

    def unknown(self, obj: dict[str, Any], allowed: set[str], where: str) -> None:
        for key in sorted(set(obj) - allowed):
            self.fail(where, f"unknown field `{key}`")


def _parse_sub(r: _Reader, raw: Any, where: str, shot_len: float | None) -> Sub | None:
    if not isinstance(raw, dict):
        r.fail(where, "must be an object")
        return None
    r.unknown(raw, _SUB_KEYS, where)
    start, end = r.number(raw, "start", where), r.number(raw, "end", where)
    # `zh` / `en` are accepted as aliases for Chinese-first specs.
    text = r.text(raw, "text" if "text" in raw else "zh", where)
    translation = r.text(raw, "translation" if "translation" in raw else "en", where)
    if not text:
        r.fail(where, "`text` is required")
    colour = r.integers(raw.get("speaker_col", (120, 210, 255)), 3)
    if colour is None or not all(0 <= c <= 255 for c in colour):
        r.fail(where, "`speaker_col` must be [red, green, blue], each 0 to 255")
        colour = (120, 210, 255)
    emphasis = r.choice(raw, "emphasis", EMPHASIS, "normal", where)
    if start is None or end is None:
        return None
    if end <= start:
        r.fail(where, f"`end` ({end}) must be after `start` ({start})")
    elif shot_len is not None and start >= shot_len:
        r.fail(
            where,
            f"starts at {start}s but the shot is only {shot_len:.2f}s long; times count from the shot start",
        )
    return Sub(start, end, text, translation, r.text(raw, "speaker", where), colour, emphasis)  # type: ignore[arg-type]


def _parse_shot(r: _Reader, raw: Any, index: int, top: dict[str, Any], base: Path) -> Shot | None:
    where = f"shots[{index}]"
    if not isinstance(raw, dict):
        r.fail(where, "must be an object")
        return None
    r.unknown(raw, _SHOT_KEYS, where)
    src = r.path(raw, "src", where) or r.path(top, "src", "spec")
    if not src:
        r.fail(where, "`src` is required, here or at the top level")
    start, end = r.number(raw, "start", where), r.number(raw, "end", where)
    length = None
    if start is not None and end is not None:
        if end <= start:
            r.fail(where, f"`end` ({end}) must be after `start` ({start})")
        else:
            length = end - start
    layout = r.choice({"layout": top.get("layout", "split"), **raw}, "layout", LAYOUTS, "split", where)
    cam = scr = pic = None
    if layout == "split":
        cam, scr = r.box(raw, "cam_crop", where), r.box(raw, "scr_crop", where)
    elif layout == "crop":
        pic = r.box(raw, "pic_crop", where)
    still = r.number(raw, "scr_still_at", where) if raw.get("scr_still_at") is not None else None
    bw = raw.get("bw", False)
    if not isinstance(bw, bool):
        r.fail(where, "`bw` must be true or false")

    raw_subs = raw.get("subs", [])
    if not isinstance(raw_subs, list):
        r.fail(where, "`subs` must be a list")
        raw_subs = []
    subs = [_parse_sub(r, s, f"{where}.subs[{i}]", length) for i, s in enumerate(raw_subs)]
    good = sorted((s for s in subs if s), key=lambda s: s.start)
    for a, b in zip(good, good[1:], strict=False):
        if b.start < a.end - 0.01:
            r.fail(where, f"subtitles overlap: {a.text!r} ends at {a.end}s, {b.text!r} starts at {b.start}s")
    if start is None or end is None:
        return None
    sid = r.text(raw, "sid", where) or f"{index + 1:02d}"
    tag = r.text(raw, "context_tag", where)
    return Shot(sid, base / src, start, end, layout, cam, scr, pic, still, bool(bw), tag, tuple(good))


def parse_spec(data: Any, base: Path = Path()) -> Spec:
    """Validate a decoded spec. Relative `src` paths are resolved against `base`."""
    if not isinstance(data, dict):
        raise SpecError(["spec: must be a JSON object"])
    r = _Reader()
    r.unknown(data, _TOP_KEYS, "spec")
    clip_id = data.get("id")
    if not isinstance(clip_id, str) or not _ID.fullmatch(clip_id):
        r.fail("spec", "`id` is required and may only use letters, digits, dot, dash and underscore")
    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        r.fail("spec", "`shots` must be a list with at least one shot")
        raw_shots = []
    shots = [_parse_shot(r, s, i, data, base) for i, s in enumerate(raw_shots)]
    cover_at = r.number(data, "cover_at", "spec") if data.get("cover_at") is not None else None
    shape = r.choice(data, "format", CHOICES, "9:16", "spec")
    size = r.choice(data, "subtitle_size", tuple(TEXT_SIZES), "normal", "spec")
    limit = r.number(data, "max_duration", "spec", DEFAULT_MAX_DURATION)
    if not r.problems:
        spec = Spec(str(clip_id), tuple(s for s in shots if s), cover_at, resolve(shape), size)
        if limit is not None and spec.duration > limit:
            r.fail(
                "spec",
                f"clip is {spec.duration:.1f}s, over the {limit:.0f}s limit (raise `max_duration` to allow)",
            )
        if cover_at is not None and cover_at >= spec.duration:
            r.fail("spec", f"`cover_at` ({cover_at}) is past the end of the clip ({spec.duration:.1f}s)")
        if not r.problems:
            return spec
    raise SpecError(r.problems)


def load_spec(path: Path, base: Path | None = None) -> Spec:
    """Read a spec. Relative `src` paths start from `base`, or from the spec's own folder."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise SplitclipError(f"Cannot read spec {path}: {e.strerror}") from e
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise SplitclipError(f"{path} is not valid JSON: {e}") from e
    return parse_spec(data, (base or path.parent).resolve())


def check_sources(spec: Spec, probe: Callable[[Path], MediaInfo]) -> dict[Path, MediaInfo]:
    """Check cut times and crops against the real videos."""
    infos: dict[Path, MediaInfo] = {}
    problems: list[str] = []
    for i, shot in enumerate(spec.shots):
        if shot.src not in infos:
            infos[shot.src] = probe(shot.src)
        info, where = infos[shot.src], f"shots[{i}]"
        if shot.end > info.duration + 0.1:
            problems.append(f"{where}: ends at {shot.end}s but {shot.src.name} is {info.duration:.2f}s long")
        if shot.scr_still_at is not None and shot.scr_still_at >= info.duration:
            problems.append(f"{where}: `scr_still_at` is past the end of {shot.src.name}")
        for key, box in (("cam_crop", shot.cam_crop), ("scr_crop", shot.scr_crop), ("pic_crop", shot.pic_crop)):
            if box and (box[0] + box[2] > info.width or box[1] + box[3] > info.height):
                problems.append(
                    f"{where}: `{key}` {list(box)} does not fit in {shot.src.name} ({info.width}x{info.height})"
                )
    if problems:
        raise SpecError(problems)
    return infos
