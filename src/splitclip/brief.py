"""A short path for coding agents: read one brief, write one answer, look at one picture.

Every line an agent reads is paid for again on each later turn, so `brief` prints a compact
transcript instead of files to open, and `cut` does the arithmetic, the render and the checks.
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
import statistics
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from . import faces, fonts, speech, srt
from .app import BOXES, EDITABLE, _first_words, _speed, build_spec
from .audit import audit
from .errors import SplitclipError
from .ingest import ORIGIN, file_name, ingest, is_url, name_of, origin, safe_id
from .media import MediaInfo, ffmpeg, grab_frame, on_screen, probe, read_from, upright
from .render import Canvas, RenderResult, render
from .spec import FPS, TITLE_SECONDS, Shot, Spec, check_sources, load_spec, parse_spec

PAGE = 12_000  # bytes of transcript printed at once: about 4,000 tokens in English or Chinese
BLOCK = 20.0  # seconds per line in the overview of a long video
CALM = 120.0  # in a longer video, a picture of the whole says too little about the part somebody chooses
LONG = 600.0  # looking for faces takes too long in a part of more seconds than this
ROW = 6  # frames side by side in the picture that shows a finished clip
LOOK = "look.jpg"
CHECK = "check.jpg"
ANSWER = "answer.txt"
CUT = "cut.json"
SHAPES = "shapes.txt"  # which shapes a clip was made in, written when it is finished

ANSWER_HELP = """\
Answer with lines like these, piped into: splitclip cut {folder} - --for douyin
CUT 12.5-31.0          source seconds; repeat the line to join pieces
CAM x,y,w,h            a camera box in the picture: tall clips stack CAM above SCREEN.
SCREEN x,y,w,h         Source pixels, read off the ruler; tight, near 1.2:1, wider loses its sides
BOX x,y,w,h            or only this part, such as one person; square or taller fills a tall clip
CUT 40-44 FIT          a piece with the whole picture, or with its own CAM, SCREEN or BOX
CUT 44-92 x12          waiting: 12 times as fast, silent, marked ×12. Make it last 2 to 4 seconds
TITLE big words        over the first 4 seconds and on the cover; repeat the line for a second row
HIDE x,y,w,h           nobody can read what is in this box; repeat for more. Lines in a chat get longer, so there
                       make it 1.5 times as wide and as high as those in the picture
MUSIC song.mp3         soft under the voice, from a file of the user; `MUSIC song.mp3 normal` is louder
7|translation          line 7 of the transcript; the translation is the big line
8*|translation         gold line (8! is red); once or twice
9||text                corrects a misheard line; 9|translation|text does both
10|-                   hides a line
Optional: ONLY translation, ONLY original, TOP original, SIZE normal, SIZE huge, COVER 4.0
(second of the clip)"""


def _load(folder: Path) -> tuple[dict[str, Any], list[srt.Cue]]:
    try:
        spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
        cues = [c for c in srt.parse((folder / "transcript.srt").read_text(encoding="utf-8")) if c.lines]
        folder / spec["src"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SplitclipError(f"{folder} has no transcript. Run `splitclip brief <video>` first.") from e
    return spec, cues


def _look_size(width: int, height: int) -> tuple[int, int]:
    w, h = 960, round(960 * height / width)
    return (w, h) if h <= 720 else (round(720 * width / height), 720)


def look_sheet(video: Path, width: int, height: int, first: float, last: float, out: Path) -> None:
    """One frame with a ruler in source pixels, and four small ones from the rest of this part of the video."""
    w, h = _look_size(width, height)
    small = (w // 4, h // 4)
    sheet = Image.new("RGB", (w, h + small[1]))
    for i, part in enumerate((0.5, 0.1, 0.3, 0.7, 0.9)):
        frame = out.with_name(f".look{i}.jpg")
        try:
            grab_frame(video, first + (last - first) * part, frame, quality=3)
            with Image.open(frame) as im:
                if i == 0:
                    sheet.paste(im.convert("RGB").resize((w, h)), (0, 0))
                else:
                    sheet.paste(im.convert("RGB").resize(small), ((i - 1) * small[0], h))
        finally:
            frame.unlink(missing_ok=True)
    draw, font = ImageDraw.Draw(sheet), fonts.load(14)
    step = 200 if max(width, height) > 1000 else 100
    for x in range(step, width, step):
        at = x * w // width
        draw.line((at, 0, at, h), fill=(255, 224, 92), width=1)
        draw.text((at + 3, 3), str(x), font=font, fill=(255, 224, 92), stroke_width=2, stroke_fill="black")
    for y in range(step, height, step):
        at = y * h // height
        draw.line((0, at, w, at), fill=(255, 224, 92), width=1)
        draw.text((3, at + 3), str(y), font=font, fill=(255, 224, 92), stroke_width=2, stroke_fill="black")
    sheet.save(out, quality=82)


def _lines(cues: list[srt.Cue], first: float, last: float) -> list[tuple[float, str]]:
    return [
        (c.start, f"{i}|{c.start:.1f}-{c.end:.1f}|{' '.join(c.lines)}")
        for i, c in enumerate(cues, 1)
        if c.end > first and c.start < last
    ]


def _overview(cues: list[srt.Cue], first: float, last: float) -> list[tuple[float, str]]:
    """Join subtitles into longer lines that keep only a start time."""
    rows: list[tuple[float, list[str]]] = []
    for c in cues:
        if c.end <= first or c.start >= last:
            continue
        if not rows or c.start - rows[-1][0] >= BLOCK:
            rows.append((c.start, []))
        rows[-1][1].extend(c.lines)
    return [(at, f"{at:.0f}s {' '.join(words)}") for at, words in rows]


@dataclass
class Brief:
    folder: Path
    picture: Path | None  # only for a part, or a short video
    width: int
    height: int
    duration: float
    overview: bool  # joined lines of a long video; ask for a part to get numbered ones
    lines: list[str]
    more_from: float | None  # where to continue when there was no room for everything
    to: float | None
    pages: int  # how much there is from here on, in pages like this one
    boxes: list[str] = field(default_factory=list)  # lines for the answer, as found by `faces`

    def __str__(self) -> str:
        folder = shlex.quote(str(self.folder))
        head = [f"{self.folder}  {self.width}x{self.height}  {self.duration:.1f}s"]
        tail = []
        if self.more_from is not None:
            until = "" if self.to is None else f" --to {self.to:g}"
            more = f"splitclip brief {folder} --from {self.more_from:g}{until}"
            tail.append(f"There is more, about {self.pages - 1} pages: {more}")
        if not self.picture:
            tail.append(
                f"Choose a part. For its numbered lines, a picture and how to answer: splitclip brief {folder} "
                "--from SECONDS --to SECONDS"
            )
        else:
            head.append(f"picture: {self.picture}")
            tail.append(ANSWER_HELP.format(folder=folder))
            if self.boxes:
                tail += ["Boxes found in this part. Change them only if the picture disagrees:", *self.boxes]
        return "\n".join([*head, "", *(self.lines or ["(no speech here)"]), "", *tail])


def end_of(info: MediaInfo, first: float, last: float | None) -> float:
    """Where a part ends, after a check that the video has it."""
    end = info.duration if last is None else last
    if not 0 <= first < min(end, info.duration):
        raise SplitclipError(f"--from {first:g} --to {end:g} is not a part of this {info.duration:.0f} second video.")
    return end


def _boxes(video: Path, info: MediaInfo, first: float, last: float) -> list[str]:
    """What `faces` found in a part, if that is more than the whole picture. Without it the agent has to look."""
    if last - first > LONG or not faces.ready():
        return []
    with contextlib.suppress(SplitclipError):
        looks = faces.looks(video, info, [(first, last)])
        if len(looks) == 1:  # good for every CUT in this part
            return [faces.boxes(looks[0])] if looks[0]["layout"] != "fit" else []
        return [faces.line(look) for look in looks]
    return []


def brief(
    source: str,
    out_dir: Path,
    clip_id: str = "",
    model: str = "",
    language: str = "auto",
    first: float = 0.0,
    last: float | None = None,
    page: int = PAGE,
    log: Callable[[str], None] = lambda _: None,
) -> Brief:
    """Prepare a video once, then describe it in as few words as possible."""
    given = Path(source)
    if (given / "spec.json").is_file():
        folder = given
    else:
        if not is_url(source) and not given.is_file():
            raise SplitclipError(f"Video not found: {source}")
        base, mark = safe_id(clip_id) if clip_id else name_of(source), origin(source)
        base = safe_id(base[:70])
        # The first free name, or the folder this very video used before.
        for n in range(1, 1000):
            folder = out_dir / (base if n == 1 else f"{base}-{n}")
            if not folder.exists():
                break
            known = (folder / ORIGIN).read_text().split() if (folder / ORIGIN).is_file() else []
            # Asking for another language or model means the last transcript was not good enough.
            if known[:1] == [mark] and language in ("auto", *known[1:2]) and model in ("", *known[2:]):
                break
        if not (folder / "transcript.srt").is_file():
            if not speech.engine(model):
                raise SplitclipError('Speech recognition is missing: pip install "splitclip[all]"')
            if not is_url(source) and not probe(given).has_audio:
                raise SplitclipError("The video has no sound, so there is no transcript. Write a spec by hand.")
            ingest(source, out_dir, folder.name, model, language, False, log)
    spec, cues = _load(folder)
    video = folder / spec["src"]
    info = probe(video)
    end = end_of(info, first, last)
    rows, overview = _lines(cues, first, end), False
    if last is None and sum(len(text.encode()) + 1 for _, text in rows) > page:
        rows, overview = _overview(cues, first, end), True
    look = None
    if last is not None or not (overview or info.duration > CALM):
        # Each part has a picture of its own: the camera is often somewhere else than in the rest of the video.
        look = folder / (LOOK if last is None else f"look-{first:g}-{last:g}.jpg")
        if not look.is_file():
            look_sheet(video, info.width, info.height, 0.0 if last is None else first, min(end, info.duration), look)
    shown: list[str] = []
    used, more = 0, None
    for at, text in rows:
        if shown and used + len(text.encode()) > page:
            more = float(int(at))
            break
        shown.append(text)
        used += len(text.encode()) + 1
    pages = -(-sum(len(text.encode()) + 1 for _, text in rows) // page)
    boxes = _boxes(video, info, first, min(end, info.duration)) if look else []
    return Brief(
        folder, look, info.width, info.height, round(info.duration, 1), overview, shown, more, last, pages, boxes
    )  # fmt: skip


_NUM = r"((?:\d+:){0,2}\d+(?:\.\d+)?)"
_CUT = re.compile(rf"CUT\s+{_NUM}\s*[-–—~]\s*{_NUM}\s*(.*)", re.I)
_BOX = re.compile(r"(CAM|SCREEN|BOX)\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*", re.I)
_BOX_KEYS = {"CAM": "cam_crop", "SCREEN": "scr_crop", "BOX": "pic_crop"}
_SPEED = re.compile(r"(?:^|\s+)[x×](\d+(?:\.\d+)?)(?=\s|$)", re.I)
_HIDE = re.compile(r"HIDE\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*", re.I)
_MUSIC = re.compile(r"MUSIC\s+(.+?)(?:\s+(soft|normal))?\s*", re.I)
_COVER = re.compile(rf"COVER\s+{_NUM}\s*", re.I)
_LINE = re.compile(r"(\d+)\s*([*!]?)\s*[|｜](.*)")
_HAN, _KANA = re.compile(r"[\u3400-\u9fff]"), re.compile(r"[\u3040-\u30ff]")


def clock(text: str) -> float:
    """Seconds, or a time like 1:02:03.5."""
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def _picture(text: str) -> dict[str, Any] | None:
    """The layout and boxes that FIT, BOX, or CAM and SCREEN ask for. None if the text is something else."""
    if text.upper() in ("", "FIT"):
        return {"layout": "fit"} if text else {}
    boxes = {_BOX_KEYS[m[1].upper()]: [int(n) for n in m.groups()[1:]] for m in _BOX.finditer(text)}
    if not boxes or _BOX.sub("", text):
        return None
    return {"layout": "crop" if "pic_crop" in boxes else "split", **boxes}


def _same_language(rows: list[dict[str, Any]]) -> bool:
    """Whether the texts in an answer are in the language of the video, so that they correct its lines."""

    def alike(a: str, b: str) -> bool:
        if all(_HAN.search(x) and not _KANA.search(x) for x in (a, b)):
            return True
        # Word by word: Spanish and Portuguese share most letters, but not most words.
        words = [re.findall(r"\w+", x.lower()) if " " in x else list(x.lower()) for x in (a, b)]
        return SequenceMatcher(None, *words).ratio() > 0.6

    pairs = [alike(r["text"], r["translation"]) for r in rows if r["text"] and r["translation"]]
    return sum(pairs) * 2 > len(pairs)


def _rows(cues: list[srt.Cue]) -> list[dict[str, Any]]:
    return [
        {"start": c.start, "end": c.end, "text": " ".join(c.lines), "translation": "", "emphasis": "normal"}
        for c in cues
    ]


def read_answer(text: str, spec: dict[str, Any], cues: list[srt.Cue]) -> dict[str, Any]:
    """Turn an answer into a project that `build_spec` understands."""
    rows = _rows(cues)
    project: dict[str, Any] = {"id": spec["id"], "video": spec["src"], "cues": rows, "segments": [], "size": "large"}
    project |= {"layout": "fit", "single": False, "answered": []}
    title: list[str] = []
    problems: list[str] = []
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", "```")):
            continue
        m = _CUT.fullmatch(line)
        fast = _SPEED.search(m[3]) if m else None
        if m and (look := _picture(_SPEED.sub("", m[3], count=1).strip())) is not None:
            speed = {"speed": int(x) if (x := float(fast[1])).is_integer() else x} if fast else {}
            project["segments"].append({"start": clock(m[1]), "end": clock(m[2]), **speed, **look})
        elif look := _picture(line):
            project |= look
        elif m := re.fullmatch(r"TITLE\s+(.+)", line, re.I):
            title.append(m[1])
        elif m := _HIDE.fullmatch(line):
            project.setdefault("hide", []).append([int(n) for n in m.groups()])
        elif m := _MUSIC.fullmatch(line):
            song = Path(m[1].strip("'\"")).expanduser().resolve()
            project["music"] = {"file": str(song), "name": song.name, "level": (m[2] or "soft").lower()}
        elif m := _COVER.fullmatch(line):
            project["cover_at"] = clock(m[1])
        elif m := re.fullmatch(r"SIZE\s+(normal|large|huge)", line, re.I):
            project["size"] = m[1].lower()
        elif m := re.fullmatch(r"(TOP|ONLY)\s+(original|translation)", line, re.I):
            project |= {"single": m[1].upper() == "ONLY", "swap": m[2].lower() == "translation"}
        elif m := _LINE.fullmatch(line):
            if not 1 <= int(m[1]) <= len(rows):
                problems.append(f"line {n}: the transcript has no line {m[1]}")
                continue
            row = rows[int(m[1]) - 1]
            words = [x.strip() for x in re.split(r"[|｜]", m[3])]
            if len(words) > 2:
                problems.append(f"line {n}: too many | signs")
                continue
            if words == ["-"]:
                row["text"] = row["translation"] = ""
                continue
            project["answered"].append(int(m[1]))
            row["translation"] = words[0]
            if len(words) == 2 and words[1]:
                row["text"] = "" if words[1] == "-" else words[1]
            row["emphasis"] = {"*": "gold", "!": "red"}.get(m[2], "normal")
        else:
            problems.append(f"line {n}: cannot read {line[:60]!r}")
    if not project["segments"]:
        problems.append("add at least one line like: CUT 12.5-31.0")
    for part in project["segments"] or [project]:
        if not all(part.get(box) or project.get(box) for box in BOXES[part.get("layout") or project["layout"]]):
            problems.append("CAM and SCREEN only work together. For one box alone, use BOX x,y,w,h")
            break
    if "pic_crop" in project and ("cam_crop" in project or "scr_crop" in project):
        problems.append("use BOX, or CAM and SCREEN. For both in one clip, write them on the CUT lines they belong to")
    if problems:
        raise SplitclipError("Cannot use this answer:\n" + "\n".join(f"  - {p}" for p in problems))
    project |= {"bigwords": "\n".join(title)} if title else {}
    both = project.get("swap") and not project["single"]  # TOP translation
    project["corrected"] = not both and _same_language(rows)
    if project["corrected"]:
        for row in rows:
            row |= {"text": row["translation"] or row["text"], "translation": ""}
    return {"swap": True} | project


def check_boxes(cam: list[int], screen: list[int], width: int, height: int) -> None:
    """Refuse boxes measured in pixels of the smaller look.jpg: they would show the wrong part of the video."""
    w, h = _look_size(width, height)
    scale = width / w
    right, bottom = (max(box[i] + box[i + 2] for box in (cam, screen)) for i in (0, 1))
    if scale >= 1.5 and right <= w and bottom <= h:
        fixed = [",".join(str(round(n * scale)) for n in box) for box in (cam, screen)]
        raise SplitclipError(
            f"CAM and SCREEN only cover the top left of the {width}x{height} video. Read the numbers off the ruler in "
            f"{LOOK}, not its own pixels. Probably: CAM {fixed[0]} and SCREEN {fixed[1]}"
        )


def grow(box: list[int], ratio: float, width: int, height: int, avoid: list[int]) -> list[int]:
    """Widen or heighten a box towards `ratio` with picture from around it, so less gets trimmed.

    It stays inside the frame and never grows into `avoid`.
    """
    x, y, w, h = box
    if w / h > ratio:
        new_h = min(height, round(w / ratio))
        x2, y2, w2, h2 = x, min(max(0, y - (new_h - h) // 2), height - new_h), w, new_h
    else:
        new_w = min(width, round(h * ratio))
        x2, y2, w2, h2 = min(max(0, x - (new_w - w) // 2), width - new_w), y, new_w, h
    ax, ay, aw, ah = avoid
    if x2 < ax + aw and ax < x2 + w2 and y2 < ay + ah and ay < y2 + h2:
        return box
    return [x2, y2, w2, h2]


@dataclass
class CutResult:
    duration: float
    check: Path
    outputs: list[RenderResult]
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def box_changes(shot: Shot, info: MediaInfo) -> list[float]:
    """Seconds of the source after the start of a shot where its camera box suddenly holds another picture.

    Streams and edited videos often enlarge the camera or cut away from it, and the box stays where it was. Then the
    picture is unlike the one 0.2 s before, much of it is lighter or darker, and hardly any part stays as it was. A cut
    within the same room and a person who moves stay below these limits. In a dark room it finds nothing.
    """
    w, h, lag, length = 32, 24, FPS // 5, shot.duration * shot.pace
    left, top, width, height = shot.cam_crop or shot.pic_crop or (0, 0, info.width, info.height)
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        look = f"{','.join(upright(info, Path(tmp)))},crop={width}:{height}:{left}:{top}"
        ffmpeg(
            *read_from(shot.src, shot.start), "-filter_complex",
            f"[0:v:{info.stream}]{on_screen(0, length)},{look},scale={w}:{h}:flags=area,format=gray[v]",
            "-map", "[v]", "-f", "rawvideo", "box.raw", cwd=Path(tmp),
        )  # fmt: skip
        data = (Path(tmp) / "box.raw").read_bytes()
    pictures = [data[i : i + w * h] for i in range(0, len(data), w * h)]
    found: list[float] = []
    for n, (a, b) in enumerate(zip(pictures, pictures[lag:], strict=False), lag):
        steps = [abs(x - y) for x, y in zip(a, b, strict=True)]
        if sum(steps) < 40 * w * h or sum(step < 12 for step in steps) > w * h / 3:
            continue
        one_colour = min(a) == max(a) or min(b) == max(b)
        if (one_colour or statistics.correlation(a, b) < 0.3) and (not found or n / FPS - found[-1] > 1):
            found.append(n / FPS)
    return found


def moments(spec: Spec, extra: list[float]) -> list[float]:
    """When to look at a finished clip: the title, each gold or red line, each part without one, at least every 8 s."""
    times, at = extra[:], 0.0
    for shot in spec.shots:
        loud = [(s.start + min(s.end, shot.duration)) / 2 for s in shot.subs if s.emphasis != "normal"]
        times += [at + t for t in loud or [shot.duration / 2]]
        at += shot.duration
    if spec.title:
        times.append(min(spec.title_until, at) / 2)
    while True:
        edges = [0.0, *sorted(times), at]
        a, b = max(zip(edges, edges[1:], strict=False), key=lambda gap: gap[1] - gap[0])
        if b - a < 8 and len(times) % ROW == 0:  # an empty place in a row costs as much as a picture
            return sorted(times)
        times.append((a + b) / 2)


def _in_video(spec: Spec, at: float) -> float:
    """The second in the source video that is on screen at a moment of the clip."""
    for shot in spec.shots:
        if at < shot.duration:
            break
        at -= shot.duration
    return shot.start + at * shot.pace


def check_sheet(spec: Spec, times: list[float], videos: list[Path], out: Path) -> None:
    """Small frames from every finished shape in one picture. The number on each is its second in the source video."""
    strips = []
    for n, video in enumerate(videos):
        info, wanted, columns = probe(video), times, ROW
        if info.width > info.height:
            columns = ROW // 2
            if n:  # a wide clip shows the whole picture, so no box can be wrong
                wanted = times[len(times) // 6 :: len(times) // 3][:3]
        w, h = 1080 // columns, round(1080 / columns * info.height / info.width)
        strip = Image.new("RGB", (1080, h * -(-len(wanted) // columns)))
        draw, font = ImageDraw.Draw(strip), fonts.load(13)
        for i, at in enumerate(wanted):
            frame, (x, y) = out.with_name(f".check{i}.jpg"), (i % columns * w, i // columns * h)
            try:
                grab_frame(video, at, frame, 3, info)
                with Image.open(frame) as im:
                    strip.paste(im.convert("RGB").resize((w, h)), (x, y))
            finally:
                frame.unlink(missing_ok=True)
            label = f"{_in_video(spec, at):.1f}"
            draw.text((x + 4, y + 3), label, font=font, fill=(255, 224, 92), stroke_width=2, stroke_fill="black")
        strips.append(strip)
    sheet = Image.new("RGB", (1080, sum(s.height for s in strips)))
    y = 0
    for strip in strips:
        sheet.paste(strip, (0, y))
        y += strip.height
    sheet.save(out, quality=82)


def _some(things: list[Any]) -> str:
    return ", ".join(map(str, things[:12])) + (" and more" if len(things) > 12 else "")


def _slips(project: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Signs that the cut or the line numbers slipped, as problems and notes. Every other check passes them."""
    inside, outside = [], []
    heard = [s for s in project["segments"] if _speed(s) == 1]
    for n, cue in enumerate(project["cues"], 1):
        shown = max((min(cue["end"], s["end"]) - max(cue["start"], s["start"]) for s in heard), default=-1)
        kept = shown >= min(0.3, (cue["end"] - cue["start"]) / 2)
        if n in project["answered"] and not kept:
            outside.append(n)
        if cue["text"] and not cue["translation"] and kept:
            inside.append(n)
    problems, notes = [], []
    if outside:
        cues = [project["cues"][n - 1] for n in outside]
        where = f"line {_some(outside)} at {cues[0]['start']:.1f}-{cues[-1]['end']:.1f}"
        problems.append(f"your answer has words for {where}, outside the cut. Extend CUT or fix the numbers")
        if len(heard) < len(project["segments"]):
            problems[-1] += ". Parts that run faster have no words"
    if inside and any(c["translation"] for c in project["cues"]):
        notes.append(f"no translation for lines {_some(inside)}")
    if project["corrected"]:
        notes.append(
            "your lines are in the language of the video, so they replaced its lines. To show both: TOP translation"
        )
    return problems, notes


def _repeats(spec: Spec) -> list[str]:
    notes = []
    for i, a in enumerate(spec.shots):
        for b in spec.shots[i + 1 :]:
            start, end = max(a.start, b.start), min(a.end, b.end)
            if a.src == b.src and end - start > 0.1:
                notes.append(f"{start:.1f}-{end:.1f} is in the clip twice")
    return notes


def _look_for_changes(spec: Spec, infos: dict[Path, MediaInfo], wide: bool) -> tuple[list[float], list[str], list[str]]:
    """Moments of the clip just after a box got another picture, as times, problems and notes."""
    after, cam, box, at = [], [], [], 0.0
    for shot in spec.shots:
        if (shot.pic_crop or shot.cam_crop) and not wide:  # a wide clip shows the whole picture
            for change in box_changes(shot, infos[shot.src]):
                after.append(at + min(change / shot.pace + 0.3, shot.duration - 0.05))
                (box if shot.pic_crop else cam).append(f"{shot.start + change:.2f}")
        at += shot.duration
    fix = "If the face is gone after that, start a new CUT there with its own boxes"
    problems = [f"CAM suddenly holds another picture at {_some(cam)}. {fix}"] if cam else []
    notes = [f"BOX suddenly holds another picture at {_some(box)}"] if box else []  # in a game that is ordinary
    return after[:ROW], problems, notes


def _fill_screens(data: dict[str, Any], spec: Spec, infos: dict[Path, MediaInfo], canvas: Canvas) -> dict[str, Any]:
    """The same spec with larger SCREEN boxes, where the panel of this shape has room for more of the picture."""
    if canvas.wide:
        return data
    shots, panel = [], canvas.split()[2]
    for raw, shot in zip(data["shots"], spec.shots, strict=True):
        if shot.cam_crop and shot.scr_crop:
            info, cam, screen = infos[shot.src], list(shot.cam_crop), list(shot.scr_crop)
            raw = raw | {"scr_crop": grow(screen, canvas.width / panel.height, info.width, info.height, cam)}
        shots.append(raw)
    return data | {"shots": shots}


def cut(
    folder: Path,
    answer: str,
    ratios: list[str],
    out_dir: Path,
    name: str = "",
    log: Callable[[str], None] = lambda _: None,
) -> CutResult:
    """Build the spec from an answer, render every shape, check them, and draw one picture of the result.

    Instead of an answer it takes a cut.json, which somebody may have edited, and makes the same files again.
    """
    old, cues = _load(folder)
    if answer.lstrip().startswith("{"):
        project = None
        try:
            data = json.loads(answer)
        except ValueError as e:
            raise SplitclipError(f"The JSON has a mistake: {e}") from e
    else:
        project = read_answer(answer, old, cues) | {"id": safe_id(name) if name else old["id"]}
        data = build_spec(project)
    spec = parse_spec(data, folder.resolve())
    if spec.cover_at is None and (cover := _first_words(spec)) is not None:
        data["cover_at"] = cover
    infos = check_sources(spec, probe)  # report mistakes before the slow part
    for shot in spec.shots:
        if shot.cam_crop and shot.scr_crop:
            check_boxes(shot.cam_crop, shot.scr_crop, infos[shot.src].width, infos[shot.src].height)
    known = (folder / ORIGIN).read_text().split()[:1] if (folder / ORIGIN).is_file() else []
    if known and Path(old["src"]).is_absolute() and known != [origin(old["src"])]:
        raise SplitclipError("The video changed after its transcript was made. Run `splitclip brief` on it again.")
    # Files of their own, for each clip: spec.json may hold somebody's hand edits.
    stem, prefix = (file_name(name), f"{file_name(name)}.") if name else (spec.id, "")
    if project:
        (folder / f"{prefix}{ANSWER}").write_text(answer, encoding="utf-8")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    (folder / f"{prefix}{CUT}").write_text(text, encoding="utf-8")
    outputs, problems = [], []
    for ratio in ratios:
        shaped = parse_spec(_fill_screens(data, spec, infos, Canvas.of(ratio)), folder.resolve())
        done = render(shaped, out_dir, log, ratio, f"{stem}-{ratio.replace(':', 'x')}")
        outputs.append(done)
        problems += [f"{done.video.name}: {p}" for p in audit(done.video, silent=spec.silent()).problems]
    (folder / f"{prefix}{SHAPES}").write_text(" ".join(ratios), encoding="utf-8")
    check = out_dir / f"{stem}.{CHECK}"
    changes, moved, notes = _look_for_changes(spec, infos, all(Canvas.of(r).wide for r in ratios))
    check_sheet(spec, moments(spec, changes), [o.video for o in outputs], check)
    slips, more = _slips(project) if project else ([], [])
    return CutResult(spec.duration, check, outputs, slips + moved + problems, more + notes + _repeats(spec))


def describe(result: CutResult) -> str:
    rows = [f"{result.duration:.1f}s"]
    rows += [f"video: {o.video} ({o.video.stat().st_size / 1e6:.1f} MB)" for o in result.outputs]
    rows.append("Each video has a .srt and a .cover.jpg beside it.")
    rows += [f"problem: {p}" for p in result.problems] or ["checks: no problems"]
    rows += [f"note: {n}" for n in result.notes]
    return "\n".join([*rows, f"Look at this one picture: {result.check}"])


def clips_in(folder: Path) -> list[Path]:
    """The cut.json of every clip in a folder that `brief` made. The clip that was finished last is the last one."""

    def finished(clip: Path) -> tuple[bool, float]:
        shapes = clip.with_name(clip.name.removesuffix(CUT) + SHAPES)
        known = shapes.is_file()  # not for a clip from before 0.6, or one that stopped with an error
        return known, (shapes if known else clip).stat().st_mtime

    return sorted((p for p in folder.glob(f"*{CUT}") if p.name == CUT or p.name.endswith(f".{CUT}")), key=finished)


def _differ(a: Shot, b: Shot) -> bool:
    """Whether two parts show other words, or the same ones at clearly other times."""
    if [(s.text, s.translation, s.emphasis) for s in a.subs] != [(s.text, s.translation, s.emphasis) for s in b.subs]:
        return True
    return any(max(abs(x.start - y.start), abs(x.end - y.end)) > 0.3 for x, y in zip(a.subs, b.subs, strict=True))


def _read_back(spec: Spec, project: dict[str, Any], video: Path) -> tuple[dict[str, Any], list[str]]:
    """Bring an edited cut.json into the project of its answer. Also returns what the editor has no place for."""
    shots = [s for s in spec.shots if s.src.resolve() == video]
    if not shots:
        raise SplitclipError("This clip is made from another video, so the editor cannot open it")
    looks = [{"layout": s.layout} | {box: list(getattr(s, box)) for box in BOXES[s.layout]} for s in shots]
    parts = [{"start": s.start, "end": s.end} | ({"speed": s.speed} if s.speed != 1 else {}) for s in shots]
    project = {"swap": True, "single": False} | project | looks[0] | {"size": spec.subtitle_size}
    project["segments"] = [part if look == looks[0] else part | look for part, look in zip(parts, looks, strict=True)]
    # A box that hides something in one part hides it in all of them: rather too much than too little.
    hide = [list(box) for box in dict.fromkeys(box for s in shots for box in s.hide)]
    project |= {"bigwords": spec.title, "hide": hide, "music": None}
    if song := spec.music:
        project["music"] = {"file": str(song.src), "name": song.src.name, "level": song.level, "start": song.start}
    project.pop("cover_at", None)
    if spec.cover_at != _first_words(spec):  # somebody chose it
        project["cover_at"] = spec.cover_at

    # Which line of the transcript is on screen when: a subtitle with the same times is that line.
    rows = [r | {k: " ".join(r[k].split()) for k in ("text", "translation")} for r in project["cues"]]
    marked = [r | {"text": str(i), "translation": ""} for i, r in enumerate(rows) if r["text"] or r["translation"]]
    pairs, new, unused = [], {}, []
    for shot, shown in zip(shots, build_spec(project | {"cues": marked})["shots"], strict=True):
        lines = {(s["start"], s["end"]): rows[int(s["text"])] for s in shown["subs"]}
        for sub in shot.subs if shot.speed == 1 else ():
            if (row := lines.pop((sub.start, sub.end), None)) is None:
                times = {"start": round(shot.start + sub.start, 3), "end": round(shot.start + sub.end, 3)}
                row = new.setdefault(tuple(times.values()), times | {"text": "", "translation": ""})
            pairs.append((row, sub))
        unused += lines.values()

    if any(sub.translation for _, sub in pairs):
        project["single"] = False
    above = sum(bool(sub.translation) and sub.text == row["text"] for row, sub in pairs)
    below = sum(bool(sub.translation) and sub.translation == row["text"] for row, sub in pairs)
    if above != below:  # where the words of the video are
        project["swap"] = below > above
    used: set[int] = set()
    for row, sub in pairs:
        if id(row) in used:  # the same moment in a second part: the editor has only one line for both
            continue
        used.add(id(row))
        row["emphasis"] = sub.emphasis
        if project["single"] and project["swap"]:
            if row["translation"] or sub.text != row["text"]:
                row["translation"] = sub.text
        elif project["single"]:
            row["text"] = sub.text
        elif project["swap"] and sub.translation:
            row |= {"text": sub.translation, "translation": sub.text}
        else:
            row |= {"text": sub.text, "translation": sub.translation}
    hidden = {id(row) for row in unused} - used
    project["cues"] = sorted((r for r in [*rows, *new.values()] if id(r) not in hidden), key=lambda r: r["start"])

    have = parse_spec(build_spec(project), video.parent).shots
    subs = [sub for shot in spec.shots for sub in shot.subs]
    lost = {
        "speaker names 说话人名字": any(sub.speaker for sub in subs),
        "context tags 情境标签": any(shot.context_tag for shot in spec.shots),
        "black and white 黑白": any(shot.bw for shot in spec.shots),
        "still screens 定住的屏幕": any(shot.scr_still_at is not None for shot in spec.shots),
        "parts of another video 别的视频里的片段": len(shots) < len(spec.shots),
        "some changes to the subtitles 部分字幕改动": any(map(_differ, shots, have)),
        "how long the big words stay 开头大字的时长": bool(spec.title) and spec.title_until != TITLE_SECONDS,
    }
    return project, [what for what, is_lost in lost.items() if is_lost]


def _grow_screens(project: dict[str, Any], info: MediaInfo) -> None:
    """Larger SCREEN boxes, as in the finished clip. The editor has one for all shapes, so the tallest one decides."""
    shapes = [canvas for canvas in map(Canvas.of, project.get("formats", ["9:16"])) if not canvas.wide]
    if not shapes:
        return
    ratio = min(canvas.width / canvas.split()[2].height for canvas in shapes)
    for part in (*project["segments"], project):
        cam, screen = (part.get(box) or project.get(box) for box in BOXES["split"])
        if cam and screen and ("cam_crop" in part or "scr_crop" in part):
            part["scr_crop"] = grow(screen, ratio, info.width, info.height, cam)


def for_editor(folder: Path, clip: Path | None) -> tuple[Path, dict[str, Any], list[str]]:
    """The video of a folder that `brief` made, what the editor needs to go on with a clip, and what it can't hold."""
    old, cues = _load(folder)
    video, lost = (folder / old["src"]).resolve(), []
    project: dict[str, Any] = {"id": old["id"], "video": old["src"], "cues": _rows(cues)}
    if clip:
        spec, same = load_spec(clip), False
        answer, shapes = (clip.with_name(clip.name.removesuffix(CUT) + end) for end in (ANSWER, SHAPES))
        if answer.is_file():
            with contextlib.suppress(SplitclipError):  # the transcript may be a newer one
                project = read_answer(answer.read_text(encoding="utf-8-sig"), old, cues)
                made = parse_spec(build_spec(project | {"id": spec.id}), folder.resolve())
                same = spec == (replace(made, cover_at=_first_words(made)) if made.cover_at is None else made)
        if not same:
            project, lost = _read_back(spec, project, video)
        if (song := project.get("music")) and not Path(song["file"]).is_file():
            project["music"] = None
            lost.append("the music 背景音乐")
        project["picked"] = True
        if shapes.is_file():
            project["formats"] = shapes.read_text(encoding="utf-8").split()
        _grow_screens(project, probe(video))
    project["cues"] = [c for c in project["cues"] if c["text"] or c["translation"]]  # without the hidden lines
    return video, {k: v for k, v in project.items() if k in ("cover_at", *EDITABLE)}, lost
