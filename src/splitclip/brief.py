"""A short path for coding agents: read one brief, write one answer, look at one picture.

Every line an agent reads is paid for again on each later turn, so `brief` prints a compact
transcript instead of files to open, and `cut` does the arithmetic, the render and the checks.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from . import fonts, speech, srt
from .app import build_spec
from .audit import audit
from .errors import SplitclipError
from .ingest import ORIGIN, ingest, is_url, name_of, origin, safe_id
from .media import grab_frame, probe
from .render import Canvas, RenderResult, render
from .spec import check_sources, parse_spec

PAGE = 12_000  # bytes of transcript printed at once: about 4,000 tokens in English or Chinese
BLOCK = 20.0  # seconds per line in the overview of a long video
LOOK = "look.jpg"
CHECK = "check.jpg"

ANSWER_HELP = """\
Answer with lines like these, piped into: splitclip cut {folder} - --for douyin
CUT 12.5-31.0          source seconds; repeat the line to join pieces
CAM x,y,w,h            when {look} shows a camera box: tall clips stack CAM above SCREEN
SCREEN x,y,w,h         source pixels, read them off the picture. Keep the box tight and close
                       to 1.2:1; a wider one loses its sides
COVER 4.0              optional, seconds into the finished clip
TOP original           optional, keeps the spoken language as the big line
7|translation          line 7 of the transcript; the translation is the big line
8*|translation         gold line (8! is red); use it once or twice
9|translation|original the third part corrects a misheard original
10|-                   hide a line"""


def _load(folder: Path) -> tuple[dict[str, Any], list[srt.Cue]]:
    try:
        spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
        cues = [c for c in srt.parse((folder / "transcript.srt").read_text(encoding="utf-8")) if c.lines]
    except (OSError, ValueError) as e:
        raise SplitclipError(f"{folder} has no transcript. Run `splitclip brief <video>` first.") from e
    return spec, cues


def _look_size(width: int, height: int) -> tuple[int, int]:
    w, h = 960, round(960 * height / width)
    return (w, h) if h <= 720 else (round(720 * width / height), 720)


def look_sheet(video: Path, width: int, height: int, duration: float, out: Path) -> None:
    """One frame with a ruler in source pixels, and four small ones from the rest of the video."""
    w, h = _look_size(width, height)
    small = (w // 4, h // 4)
    sheet = Image.new("RGB", (w, h + small[1]))
    for i, part in enumerate((0.5, 0.1, 0.3, 0.7, 0.9)):
        frame = out.with_name(f".look{i}.jpg")
        try:
            grab_frame(video, duration * part, frame, quality=3)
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
    picture: Path
    width: int
    height: int
    duration: float
    overview: bool  # joined lines of a long video; ask for a part to get numbered ones
    lines: list[str]
    more_from: float | None  # where to continue when there was no room for everything
    to: float | None
    pages: int  # how much there is from here on, in pages like this one

    def __str__(self) -> str:
        folder = shlex.quote(str(self.folder))
        head = [f"{self.folder}  {self.width}x{self.height}  {self.duration:.1f}s", f"picture: {self.picture}"]
        tail = []
        if self.more_from is not None:
            until = "" if self.to is None else f" --to {self.to:g}"
            more = f"splitclip brief {folder} --from {self.more_from:g}{until}"
            tail.append(f"There is more, about {self.pages - 1} pages: {more}")
        if self.overview:
            tail.append(
                f"This is an overview. For numbered lines: splitclip brief {folder} --from SECONDS --to SECONDS"
            )
        else:
            tail.append(ANSWER_HELP.format(folder=folder, look=self.picture))
        return "\n".join([*head, "", *(self.lines or ["(no speech here)"]), "", *tail])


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
    info, look = probe(video), folder / LOOK
    if not look.is_file():
        look_sheet(video, info.width, info.height, info.duration, look)

    end = info.duration if last is None else last
    if not 0 <= first < min(end, info.duration):
        raise SplitclipError(f"--from {first:g} --to {end:g} is not a part of this {info.duration:.0f} second video.")
    rows, overview = _lines(cues, first, end), False
    if last is None and sum(len(text.encode()) + 1 for _, text in rows) > page:
        rows, overview = _overview(cues, first, end), True
    shown: list[str] = []
    used, more = 0, None
    for at, text in rows:
        if shown and used + len(text.encode()) > page:
            more = float(int(at))
            break
        shown.append(text)
        used += len(text.encode()) + 1
    pages = -(-sum(len(text.encode()) + 1 for _, text in rows) // page)
    return Brief(folder, look, info.width, info.height, round(info.duration, 1), overview, shown, more, last, pages)


_NUM = r"((?:\d+:){0,2}\d+(?:\.\d+)?)"
_CUT = re.compile(rf"CUT\s+{_NUM}\s*[-–—~]\s*{_NUM}\s*", re.I)
_BOX = re.compile(r"(CAM|SCREEN)\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*", re.I)
_COVER = re.compile(rf"COVER\s+{_NUM}\s*", re.I)
_LINE = re.compile(r"(\d+)\s*([*!]?)\s*[|｜](.*)")


def clock(text: str) -> float:
    """Seconds, or a time like 1:02:03.5."""
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def read_answer(text: str, spec: dict[str, Any], cues: list[srt.Cue]) -> dict[str, Any]:
    """Turn an answer into a project that `build_spec` understands."""
    rows = [
        {"start": c.start, "end": c.end, "text": " ".join(c.lines), "translation": "", "emphasis": "normal"}
        for c in cues
    ]
    project: dict[str, Any] = {"id": spec["id"], "video": spec["src"], "cues": rows, "segments": [], "swap": True}
    problems: list[str] = []
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", "```")):
            continue
        if m := _CUT.fullmatch(line):
            project["segments"].append({"start": clock(m[1]), "end": clock(m[2])})
        elif m := _BOX.fullmatch(line):
            project["cam_crop" if m[1].upper() == "CAM" else "scr_crop"] = [int(x) for x in m.groups()[1:]]
        elif m := _COVER.fullmatch(line):
            project["cover_at"] = clock(m[1])
        elif m := re.fullmatch(r"TOP\s+(original|translation)", line, re.I):
            project["swap"] = m[1].lower() == "translation"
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
            row["translation"] = words[0]
            if len(words) == 2 and words[1]:
                row["text"] = words[1]
            row["emphasis"] = {"*": "gold", "!": "red"}.get(m[2], "normal")
        else:
            problems.append(f"line {n}: cannot read {line[:60]!r}")
    if not project["segments"]:
        problems.append("add at least one line like: CUT 12.5-31.0")
    if ("cam_crop" in project) != ("scr_crop" in project):
        problems.append("CAM and SCREEN only work together")
    if problems:
        raise SplitclipError("Cannot use this answer:\n" + "\n".join(f"  - {p}" for p in problems))
    project["layout"] = "split" if "cam_crop" in project else "fit"
    return project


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


def check_sheet(outputs: list[tuple[Path, float]], out: Path) -> None:
    """Frames from every finished shape in one picture, small enough to be cheap to look at."""
    strips = []
    for video, duration in outputs:
        info = probe(video)
        count = 2 if info.width > info.height else 4
        size = (1080 // count, round(1080 / count * info.height / info.width))
        strip = Image.new("RGB", (1080, size[1]))
        for i in range(count):
            frame = out.with_name(f".check{i}.jpg")
            try:
                grab_frame(video, duration * (i + 0.5) / count, frame, quality=3)
                with Image.open(frame) as im:
                    strip.paste(im.convert("RGB").resize(size), (i * size[0], 0))
            finally:
                frame.unlink(missing_ok=True)
        strips.append(strip)
    sheet = Image.new("RGB", (1080, sum(s.height for s in strips)))
    y = 0
    for strip in strips:
        sheet.paste(strip, (0, y))
        y += strip.height
    sheet.save(out, quality=82)


def _numbers(numbers: list[int]) -> str:
    return ", ".join(map(str, numbers[:12])) + (" and more" if len(numbers) > 12 else "")


def _slips(project: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Signs that the cut or the line numbers slipped, as problems and notes. Every other check passes them."""
    inside, outside = [], []
    for n, cue in enumerate(project["cues"], 1):
        shown = max(min(cue["end"], s["end"]) - max(cue["start"], s["start"]) for s in project["segments"])
        kept = shown >= min(0.3, (cue["end"] - cue["start"]) / 2)
        if cue["translation"] and not kept:
            outside.append(n)
        if cue["text"] and not cue["translation"] and kept:
            inside.append(n)
    problems, notes = [], []
    if outside:
        cues = [project["cues"][n - 1] for n in outside]
        where = f"line {_numbers(outside)} at {cues[0]['start']:.1f}-{cues[-1]['end']:.1f}"
        problems.append(f"translated, but outside the cut: {where}. Extend CUT or fix the numbers")
    if inside and any(c["translation"] for c in project["cues"]):
        notes.append(f"no translation for lines {_numbers(inside)}")
    return problems, notes


def cut(
    folder: Path,
    answer: str,
    ratios: list[str],
    out_dir: Path,
    name: str = "",
    log: Callable[[str], None] = lambda _: None,
) -> CutResult:
    """Build the spec from an answer, render every shape, check them, and draw one picture of the result."""
    old, cues = _load(folder)
    project = read_answer(answer, old, cues)
    if name:
        project["id"] = safe_id(name)
    data = build_spec(project)
    infos = check_sources(parse_spec(data, folder.resolve()), probe)  # report mistakes before the slow part
    info = next(iter(infos.values()))
    if project["layout"] == "split":
        check_boxes(project["cam_crop"], project["scr_crop"], info.width, info.height)
    known = (folder / ORIGIN).read_text().split()[:1] if (folder / ORIGIN).is_file() else []
    if known and Path(old["src"]).is_absolute() and known != [origin(old["src"])]:
        raise SplitclipError("The video changed after its transcript was made. Run `splitclip brief` on it again.")
    # Its own file: spec.json may hold somebody's hand edits.
    (folder / "cut.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    outputs, problems = [], []
    for ratio in ratios:
        shaped, canvas = dict(project), Canvas.of(ratio)
        if project["layout"] == "split" and not canvas.wide:
            panel = canvas.split()[2]
            box = project["scr_crop"]
            shaped["scr_crop"] = grow(box, canvas.width / panel.height, info.width, info.height, project["cam_crop"])
        spec = parse_spec(build_spec(shaped), folder.resolve())
        done = render(spec, out_dir, log, ratio, f"{spec.id}-{ratio.replace(':', 'x')}")
        outputs.append(done)
        problems += [f"{done.video.name}: {p}" for p in audit(done.video).problems]
    check = out_dir / f"{spec.id}.{CHECK}"
    check_sheet([(o.video, o.duration) for o in outputs], check)
    slips, notes = _slips(project)
    return CutResult(spec.duration, check, outputs, slips + problems, notes)


def describe(result: CutResult) -> str:
    rows = [f"{result.duration:.1f}s"]
    rows += [f"video: {o.video} ({o.video.stat().st_size / 1e6:.1f} MB)" for o in result.outputs]
    rows.append("Each video has a .srt and a .cover.jpg beside it.")
    rows += [f"problem: {p}" for p in result.problems] or ["checks: no problems"]
    rows += [f"note: {n}" for n in result.notes]
    return "\n".join([*rows, f"Look at this one picture: {result.check}"])
