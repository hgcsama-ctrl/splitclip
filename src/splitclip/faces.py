"""Find the streamer: where the camera window is, and when it moves, grows or goes away.

A face alone says little, because streamers watch videos full of other faces. What gives the camera away is its
window: its edges stay in one place while the picture beside them changes. Everything here runs on small pictures.
"""

from __future__ import annotations

import importlib.util
import math
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from itertools import pairwise
from pathlib import Path
from typing import Any

from .errors import not_started
from .media import MediaInfo, check_cancelled, ffmpeg, in_step, on_screen, read_from, upright
from .render import Canvas
from .spec import FPS

MODEL = "yunet.onnx"  # YuNet from OpenCV's model zoo, MIT licence: packaging/windows/licenses/yunet.txt
SIDE = 640  # the size of the pictures that the model takes, and that everything here is measured in
OFTEN = FPS // 2  # look at every so many frames first, and between two of them only where something changed
MOST = 240  # pictures in all. A longer choice gets fewer per second.
LEAST = 12.0  # seconds to look at, even for a shorter choice
AROUND = 3  # pictures before and after a part, at least: its first frame may be the last one of another window
SHORT = 1.0  # seconds: no look is shorter
FACE = 0.6  # how sure the model has to be
SMALL = 0.015  # of the picture: a smaller frame with a face is a portrait in a game

Box = tuple[float, float, float, float]  # x, y, width, height
Rect = tuple[int, int, int, int]  # left, top, right, bottom


def ready() -> bool:
    """Whether this can work here: a plain `pip install splitclip` lacks both packages."""
    return all(importlib.util.find_spec(name) for name in ("numpy", "onnxruntime"))


def finder() -> Callable[[Any], Any]:
    """A function that finds the faces in a small picture: rows of score, x, y, width, height."""
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # it would report to Microsoft
    try:
        import numpy as np
        import onnxruntime

        onnxruntime.disable_telemetry_events()  # the same in Windows
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        weights = (files(__package__) / MODEL).read_bytes()
        model = onnxruntime.InferenceSession(weights, options, providers=["CPUExecutionProvider"])
    except (ImportError, OSError) as e:  # a file is missing, or something on the computer took it away
        raise not_started("the face finder", e) from e
    names = [f"{kind}_{step}" for step in (8, 16, 32) for kind in ("cls", "obj", "bbox")]

    def find(picture: Any) -> Any:
        image = np.zeros((1, 3, SIDE, SIDE), np.float32)
        image[0, :, : picture.shape[0], : picture.shape[1]] = picture.transpose(2, 0, 1)
        out = dict(zip(names, model.run(names, {model.get_inputs()[0].name: image}), strict=True))
        found = []
        for step in (8, 16, 32):
            kind, there, box = (out[f"{k}_{step}"][0] for k in ("cls", "obj", "bbox"))
            score = np.sqrt(kind[:, 0].clip(0, 1) * there[:, 0].clip(0, 1))
            at = np.flatnonzero(score > FACE)
            x, y = ((at % (SIDE // step) + box[at, 0]) * step, (at // (SIDE // step) + box[at, 1]) * step)
            w, h = np.exp(box[at, 2]) * step, np.exp(box[at, 3]) * step
            found.append(np.stack([score[at], x - w / 2, y - h / 2, w, h], axis=1))
        rows = np.concatenate(found)
        kept: list[Any] = []
        for row in rows[np.argsort(-rows[:, 0])]:  # the model finds one face several times
            if all(_overlap(_rect(row[1:]), _rect(k[1:])) < 0.3 for k in kept):
                kept.append(row)
        return np.array(kept).reshape(-1, 5)

    return find


def _rect(box: Any) -> Any:
    x, y, w, h = box
    return x, y, x + w, y + h


def _overlap(a: Any, b: Any) -> float:
    """How much of two rectangles is common to both, from 0 to 1."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    both = max(0, w) * max(0, h)
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


def _pictures(video: Path, info: MediaInfo, start: float, end: float, every: int) -> Any:
    """What a player shows from `start` on, one small picture for each `every` frames."""
    import numpy as np

    height = max(2, round(SIDE * info.height / info.width))
    tries = list(dict.fromkeys(min(start, seconds) for seconds in (2.0, 15.0, 120.0)))  # as in `grab_frame`
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        look = ",".join(upright(info, Path(tmp)))
        for back in tries:
            shown = on_screen(back, back + end - start, back == tries[-1])
            chain = f"{shown},select='not(mod(n,{every}))',{look},scale={SIDE}:{height}:flags=area,format=bgr24"
            ffmpeg(
                *read_from(video, start - back), "-filter_complex", f"[0:v:{info.stream}]{chain}[v]", "-map", "[v]",
                "-fps_mode", "passthrough", "-f", "rawvideo", "small.raw", *in_step(video, f"a:{info.audio}?"),
                cwd=Path(tmp),
            )  # fmt: skip
            pictures = np.fromfile(Path(tmp) / "small.raw", np.uint8).reshape(-1, height, SIDE, 3)
            if len(pictures):
                break
    return pictures


def _edges(pictures: Any) -> tuple[Any, Any]:
    """Where each picture has an upright and a level line. The second one is turned: column, then row."""
    import numpy as np

    def lines(picture: Any) -> Any:
        a = picture.astype(np.int16)
        step = np.zeros(a.shape[:2], np.int16)
        step[:, 1:-1] = np.abs(a[:, 2:] - a[:, :-2]).max(axis=2)
        wide = np.pad(step, ((0, 0), (2, 2)))
        return (step > 6) & (step >= wide[:, :-4]) & (step >= wide[:, 4:])

    count, height = pictures.shape[:2]
    up, level = np.empty((count, height, SIDE), bool), np.empty((count, SIDE, height), bool)
    for i, picture in enumerate(pictures):
        up[i], level[i] = lines(picture), lines(picture.transpose(1, 0, 2))
    return up, level


def _window(up: Any, level: Any, face: Any, others: list[Any]) -> Rect | None:
    """The frame of long lines around a face. `up` and `level` say how often there is a line in each place.

    Sides on the border of the picture need no line. Usually the smallest clear frame is right. But the room behind the
    streamer has doors and posters: if a line of the frame goes on past its corner to a larger one, that one is meant.
    But not if only the larger one has an odd shape, such as the column of a camera and the chat below it.
    """
    import numpy as np

    height, (x, y, w, h) = up.shape[0], face
    a0, a1 = int(max(0, x - w / 10)), int(min(SIDE, x + w * 1.1))
    b0, b1 = int(max(0, y - h / 5)), int(min(height, y + h * 1.25))
    columns, rows = (np.pad(np.cumsum(m, axis=0), ((1, 0), (0, 0))) for m in (up, level))

    def best(sums: Any, low: int, high: int, a: int, b: int, border: int) -> Any:
        """The longest lines between `low` and `high`, going by the piece beside the face, and the border."""
        part, got = (sums[b] - sums[a]) / max(1, b - a), []
        clear = part + 0.1 * (np.roll(part, 1) + np.roll(part, -1))  # the middle of a thick line comes first
        for i in np.argsort(-clear[low : high + 1]) + low:
            if len(got) == 10 or part[i] < 0.4:
                break
            if all(abs(i - g) > 2 for g in got):
                got.append(int(i))
        return np.array([*got, border])

    x0, y0, x1, y1 = rects = np.stack([g.ravel() for g in np.meshgrid(
        best(columns, 2, a0, b0, b1, 0), best(rows, 2, b0, a0, a1, 0),
        best(columns, a1, SIDE - 3, b0, b1, SIDE), best(rows, b1, height - 3, a0, a1, height),
        indexing="ij",
    )])  # fmt: skip

    def line(sums: Any, at: Any, a: Any, b: Any, border: int) -> Any:
        """How much of the way from `a` to `b` has a line, in pixels."""
        there = np.minimum(at, border - 1)
        return np.where((at <= 0) | (at >= border), np.nan, sums[b, there] - sums[a, there])

    drawn = np.stack([line(columns, x0, y0, y1, SIDE), line(rows, y0, x0, x1, height),
                      line(columns, x1, y0, y1, SIDE), line(rows, y1, x0, x1, height)])  # fmt: skip
    long = np.stack([y1 - y0, x1 - x0, y1 - y0, x1 - x0])
    sides, free = drawn / long, np.isnan(drawn)
    area = (x1 - x0) * (y1 - y0) / (SIDE * height)
    mean = np.nansum(sides, axis=0) / np.maximum((~free).sum(axis=0), 1)
    good = (np.where(free, 1, sides).min(axis=0) > 0.55) & (mean > 0.7) & (area < 0.85) & ~free.all(axis=0)
    good &= (x1 - x0 > 1.9 * w) & (y1 - y0 > 1.6 * h) & (x1 - x0 < 4 * (y1 - y0))  # a strip is a bar of the game
    if not good.any():
        return None
    i = int(np.argmax(np.where(good, np.where(free, 0.75, sides).mean(axis=0) - 0.3 * area, -9)))

    same = np.abs(rects - rects[:, [i]]) < 3
    more = np.maximum(long - long[:, [i]], 1)
    goes_on = same & ~free & (more > 0.1 * long) & (drawn - drawn[:, [i]] > 0.8 * more)
    odd = np.abs(np.log((x1 - x0) / np.maximum(y1 - y0, 1) / 1.4))
    larger = good & goes_on.any(axis=0) & (area < 5 * area[i]) & (odd < max(0.36, odd[i] + 0.01))
    larger &= (x0 < x0[i] + 3) & (y0 < y0[i] + 3) & (x1 > x1[i] - 3) & (y1 > y1[i] - 3)
    larger &= (same | free | (sides > np.nan_to_num(sides[:, [i]], nan=1) - 0.02)).all(axis=0)
    for other in others:  # two cameras side by side
        at, of = other[0] + other[2] / 2, other[1] + other[3] / 2
        larger &= (at < x0) | (at > x1) | (of < y0) | (of > y1)
    if larger.any():
        i = int(np.argmax(np.where(larger, area, 0)))
    return tuple(int(v) for v in rects[:, i])  # type: ignore[return-value]


def _thick(lines: Any) -> Any:
    """The same lines, but three pixels wide: an edge between two pixels shows up in one or the other."""
    wide = lines.copy()
    wide[..., 1:] |= lines[..., :-1]
    wide[..., :-1] |= lines[..., 1:]
    return wide


def _sides(up: Any, level: Any, rect: Rect) -> list[tuple[int, Any, int, slice]]:
    """The sides of a window that are not the border of the picture: number, lines, place, from where to where."""
    x0, y0, x1, y1 = rect
    sides = ((up, x0, slice(y0, y1)), (level, y0, slice(x0, x1)), (up, x1, slice(y0, y1)), (level, y1, slice(x0, x1)))
    return [(n, lines, at, along) for n, (lines, at, along) in enumerate(sides) if 0 < at < lines.shape[2]]


def _seen(up: Any, level: Any, rect: Rect) -> Any:
    """How much of the edges of a window each picture has, from 0 to 1."""
    sides = _sides(up, level, rect)
    return sum(lines[:, along, at - 1 : at + 2].any(axis=2).mean(axis=1) for _, lines, at, along in sides) / len(sides)


def _measure(up: Any, level: Any, rect: Rect) -> Rect:
    """The same window with each side where its line is clearest, going by the pictures that have it."""
    import numpy as np

    on, new = np.flatnonzero(_seen(up, level, rect) > 0.6), list(rect)
    on = on[:: 1 + len(on) // 60]
    for n, lines, at, along in _sides(up[on], level[on], rect):
        near = np.arange(max(1, at - 4), min(lines.shape[2] - 1, at + 5))
        if len(on):
            new[n] = int(near[np.argmax(lines[:, along][:, :, near].mean(axis=(0, 1)))])
    return tuple(new)  # type: ignore[return-value]


@dataclass
class Window:
    rect: Rect
    seen: Any  # how much of its edges is in each picture, from 0 to 1
    on: Any  # in which pictures it is there
    times: int = 1  # how often it was found
    sharp: float = 0  # how clear its edges are in these
    faces: float = 0  # in how many of them it has a face in it, from 0 to 1
    weight: float = 0  # how much it looks like the streamer's own camera


def _within(rect: Rect, face: Any) -> bool:
    return bool(rect[0] < face[1] + face[3] / 2 < rect[2] and rect[1] < face[2] + face[4] / 2 < rect[3])


def _beside(rect: Rect, face: Any) -> bool:
    _, x, y, w, h = face
    return bool(rect[0] < x + w * 1.5 and x - w / 2 < rect[2] and rect[1] < y + h * 1.5 and y - h / 2 < rect[3])


def _area(rect: Rect, height: int) -> float:
    """How much of the picture it takes, from 0 to 1."""
    return (rect[2] - rect[0]) * (rect[3] - rect[1]) / (SIDE * height)


def _middle(a: Rect, b: Rect) -> bool:
    """Whether the middle of `a` is in `b`."""
    return b[0] <= (a[0] + a[2]) / 2 <= b[2] and b[1] <= (a[1] + a[3]) / 2 <= b[3]


def _weigh(window: Window, faces: list[Any], pictures: Any) -> None:
    """The streamer moves and is there most of the time, and the camera is small and nearly always at the border."""
    height = pictures.shape[1]
    x0, y0, x1, y1 = window.rect
    on = window.on.nonzero()[0]
    there = [any(_within(window.rect, f) and f[4] > 0.1 * (y1 - y0) for f in faces[t]) for t in on]
    # Beside it when not in it: then it is no window, but a poster or a door behind the streamer.
    beside = [not a and any(_beside(window.rect, f) for f in faces[t]) for a, t in zip(there, on, strict=True)]
    window.faces = 0 if sum(beside) > 0.25 * sum(there) else sum(there) / max(1, len(there))
    corner = (min(x0, SIDE - x1) < SIDE / 16) + (min(y0, height - y1) < SIDE / 16)
    small = 1 - _area(window.rect, height) / 2
    window.sharp = float(window.seen[window.on].mean()) if len(there) else 0
    inside = pictures[on[:60], y0:y1:2, x0:x1:2, 1].astype("int16")
    still = len(there) < 2 or (abs(inside[1:] - inside[:-1]) > 10).mean() < 0.01  # a photo, or a video that has stopped
    window.weight = len(there) / len(faces) * window.faces * (0.5, 0.8, 1.0)[corner] * small * (0.2 if still else 1)


def _part_of(small: Window, large: Window, height: int) -> bool:
    """Whether a frame is only a piece of another: a line of the larger one runs along it and on."""
    a, b = small.rect, large.rect
    inside = all(b[n] - 3 < a[n] and a[n + 2] < b[n + 2] + 3 for n in (0, 1))
    shared = [n for n in range(4) if abs(a[n] - b[n]) < 4 and 0 < b[n] < (SIDE, height)[n % 2]]
    longer = any(b[3 - n % 2] - b[1 - n % 2] > a[3 - n % 2] - a[1 - n % 2] + 6 for n in shared)
    together = (small.on & large.on).sum() > 0.8 * small.on.sum() and large.sharp > small.sharp - 0.05
    odd = [abs(math.log((r[2] - r[0]) / (r[3] - r[1]) / 1.4)) for r in (a, b)]
    alike = _area(b, height) < 5 * _area(a, height) and odd[1] < max(0.36, odd[0] + 0.01)
    return bool(inside and longer and together and alike)


def _windows(faces: list[Any], pictures: Any, up: Any, level: Any, parts: list[slice]) -> list[Window]:
    """Every frame with a face in it, the most likely one first."""
    height, found = up.shape[1], []
    for t, part in ((t, p) for p in parts for t in range(p.start, p.stop, 2)):
        around, maps = slice(t, min(part.stop, t + 2)), None
        for i, face in enumerate(faces[t]):
            if any(w.times > 4 and w.on[t] and _within(w.rect, face) and _area(w.rect, height) < 0.5 for w in found):
                continue
            maps = maps or (_thick(up[around]).mean(axis=0), _thick(level[around]).mean(axis=0))
            rect = _window(*maps, face[1:], [f[1:] for k, f in enumerate(faces[t]) if k != i])
            if not rect:
                continue
            for w in found:
                if max(abs(a - b) for a, b in zip(rect, w.rect, strict=True)) < 4:
                    w.times += 1
                    break
            else:
                rect = _measure(up, level, rect)
                found.append(Window(rect, seen := _seen(up, level, rect), seen > 0.6))
    for w in found:
        _weigh(w, faces, pictures)
    kept: list[Window] = []
    found = [w for w in found if not any(_part_of(w, k, height) for k in found)]
    for w in sorted(found, key=lambda w: -w.weight * w.sharp * w.times / (w.times + 0.5)):
        # Lines that hold the same face at the same time are the same window, or something around it.
        same = [k for k in kept if _middle(k.rect, w.rect) or _middle(w.rect, k.rect)]
        for k in same:
            w.on = w.on & (w.seen > k.seen - 0.05)
        double = any(2 * (w.on & k.on).sum() > w.on.sum() for k in same)
        if same and not double:
            w.rect = _measure(up[w.on], level[w.on], w.rect)
            w.seen = _seen(up, level, w.rect)
            _weigh(w, faces, pictures)
        # In one large room there are doors and shelves enough to make a big frame, but not a clear one.
        size = _area(w.rect, height)
        # And lines in a game that somebody walks past are not there for long, nor at the border with a face each time.
        likely = w.weight > min(0.1, 0.5 * w.on.mean())
        clear = w.sharp > 0.74 + 0.2 * size
        if w.on.sum() > 1 and w.faces > 0.4 and SMALL < size < 0.85 and clear and likely and not double:
            kept.append(w)
    return kept


def _moved(main: Window, others: list[Window], pictures: Any) -> list[Window]:
    """Where the camera went when somebody else's picture took its old place: the colours of the room went along."""
    import numpy as np

    def colours(window: Window, t: int) -> Any:
        x0, y0, x1, y1 = window.rect
        inside = pictures[t, y0 + 2 : y1 - 2 : 2, x0 + 2 : x1 - 2 : 2] // 43  # six steps of each colour
        return np.bincount((inside @ np.array([36, 6, 1])).ravel(), minlength=216) / inside[..., 0].size

    for w in others:
        alone, both = np.flatnonzero(main.on & ~w.on), np.flatnonzero(main.on & w.on)
        if min(len(alone), len(both)) < 4:
            continue
        room = np.mean([colours(main, t) for t in alone[:60]], axis=0)
        here, there = (np.mean([np.minimum(room, colours(k, t)).sum() for t in both[:60]]) for k in (main, w))
        if here < 0.6 and there > 0.7:
            for t in np.flatnonzero(main.on):
                main.on[t] = np.minimum(room, colours(main, t)).sum() > (here + there) / 2
            main.seen = np.where(main.on, main.seen, 0)
            return [w]
    return []


def _streamer(
    windows: list[Window], parts: list[slice], pictures: Any, elsewhere: Callable[[], tuple[Any, Any]]
) -> list[Window]:
    """The windows that can be one and the same camera, which is never in two places at once.

    A streamer who watches another streamer: then one of two cameras is also there in the rest of the video, and
    `elsewhere` gives the lines of some pictures from there.
    """
    if not windows:
        return []
    main, *others = windows
    moved = _moved(main, others, pictures)
    near = 0.7 * main.weight * main.sharp  # a portrait in a corner of the game has a face too, but no clear window
    rivals = [w for w in others if w.weight * w.sharp > near and (w.on & main.on).sum() > 0.5 * main.on.sum()]
    if rivals:
        lines = elsewhere()
        often = [(float((_seen(*lines, w.rect) > 0.6).mean()), -i) for i, w in enumerate((main, *rivals))]
        (most, i), (next_, _) = sorted(often, reverse=True)[:2]
        if most - next_ < 0.2:  # two people with a camera each
            return []
        main = (main, *rivals)[-i]
        others = [w for w in windows if w is not main]
    same = [main, *(moved if main is windows[0] else [])]
    for w in others:
        if any(w is k for k in same):
            continue
        wide = [(r[2] - r[0]) / (r[3] - r[1]) for r in (w.rect, main.rect)]
        corner = sum(a == b for a, b in zip(w.rect, main.rect, strict=True)) > 1
        apart = all((w.on & k.on & (abs(k.seen - w.seen) < 0.25)).sum() < 0.3 * w.on.sum() for k in same)
        alone = not any(k.on[part].any() for k in same for part in parts if w.on[part].any())
        if apart and (corner or alone or max(wide) < 1.15 * min(wide)):
            same.append(w)
    return same


def _cut_out(faces: list[Any], pictures: Any) -> Rect | None:
    """The place of a streamer without a window: a round camera, or somebody in front of the game itself.

    The face is small, at the side, and stays there while nearly everything else changes.
    """
    import numpy as np

    height = pictures.shape[1]
    rows = [f for found in faces for f in found if height / 16 < f[4] < height / 4]
    best: Any = None
    for f in rows[:: 1 + len(rows) // 200]:
        near = [r for r in rows if abs(r[1] - f[1]) < f[3] and abs(r[2] - f[2]) < f[4] and 0.6 < r[4] / f[4] < 1.7]
        if best is None or len(near) > len(best):
            best = near
    if best is None or len(best) < 0.7 * len(faces) or len(faces) < 6:
        return None
    x, y, w, h = np.median(np.array(best)[:, 1:], axis=0)
    if 0.3 * SIDE < x + w / 2 < 0.7 * SIDE:
        return None
    sides = zip((x - 1.2 * w, y - 0.8 * h, x + 2.2 * w, y + 2.9 * h), (SIDE, height) * 2, strict=True)
    rect = [0 if v < end / 16 else end if v > end * 15 / 16 else int(v) for v, end in sides]
    steps = np.abs(np.diff(pictures[:, ::4, ::4].astype(np.int16), axis=0)).max(axis=3) > 25
    steps[:, rect[1] // 4 : rect[3] // 4, rect[0] // 4 : rect[2] // 4] = False
    return tuple(rect) if (steps.mean(axis=(1, 2)) > 0.4).mean() > 0.1 else None  # type: ignore[return-value]


def _labels(windows: list[Window], pictures: Any) -> Any:
    """Which window each picture has, by number, or -1."""
    import numpy as np

    if not windows:
        return np.full(len(pictures), -1)
    seen = np.stack([w.seen for w in windows])
    label = np.where(seen.max(axis=0) > 0.6, seen.argmax(axis=0), -1)
    # A dark room beside a dark page has no edges. Then the room itself shows that the window is still there.
    for n in np.unique(label[label >= 0]):
        x0, y0, x1, y1 = windows[n].rect
        inside = pictures[:, y0 + 2 : y1 - 2 : 3, x0 + 2 : x1 - 2 : 3].astype(np.int16)
        usual = np.median(inside[np.flatnonzero(label == n)[:60]], axis=0)
        same = (np.abs(inside - usual).max(axis=3) < 16).mean(axis=(1, 2))
        label[(label == -1) & (same > 0.7 * np.median(same[label == n]))] = n
    return label


def _runs(label: Any) -> list[list[Any]]:
    """Stretches of equal labels: from, to, label."""
    return _joined([[i, i + 1, int(n)] for i, n in enumerate(label)])


def _joined(runs: list[list[Any]]) -> list[list[Any]]:
    out = runs[:1]
    for run in runs[1:]:
        if run[2] == out[-1][2]:
            out[-1][1] = run[1]
        else:
            out.append(run)
    return out


def _settle(runs: list[list[Any]], least: float) -> list[list[Any]]:
    """Without the stretches shorter than `least`: they go to the longer one beside them."""

    def length(run: list[Any]) -> float:
        return run[1] - run[0]

    while len(runs) > 1 and length(short := min(runs, key=length)) < least:
        i = runs.index(short)
        short[2] = max(runs[max(0, i - 1) : i] + runs[i + 1 : i + 2], key=length)[2]
        runs = _joined(runs)
    return runs


def _change(pictures: Any, before: Window | None, after: Window | None) -> int:
    """The first of these pictures that shows the window `after` instead of `before`. The last one surely does."""
    import numpy as np

    up, level = _edges(pictures)
    old, new = (_seen(up, level, w.rect) if w else np.zeros(len(pictures)) for w in (before, after))
    more = old - new
    more = more - (more[0] + more[-1]) / 2  # a game has lines everywhere, so half of a frame can seem to be there
    return int(np.argmax(np.concatenate([[0], np.cumsum(more)])))  # as if it changed at picture 0, 1, 2, ...


def _camera(rect: Rect, faces: Any, ratio: float, height: int) -> Box:
    """The part of a camera window for the upper panel: as much as fits, but no more than the person needs."""
    import numpy as np

    left, top = (v + 1 if v else 0 for v in rect[:2])  # the line itself is half of what lies beside the window
    right, bottom = (v if v == end else v - 0.5 for v, end in zip(rect[2:], (SIDE, height), strict=True))
    x, y, w, h = faces.T
    crown, chin = np.percentile(y - 0.45 * h, 10), np.percentile(y + 1.1 * h, 90)
    ears = np.percentile(x + w * 1.3, 90) - np.percentile(x - w * 0.3, 10)
    tall = min(bottom - top, (right - left) / ratio, max(4.5 * np.median(h), 1.2 * (chin - crown), ears / ratio))
    wide = tall * ratio
    middle, eyes = np.median(x + w / 2), np.median(y + h / 2)
    at = min(eyes - 0.43 * tall, crown) if tall > chin - crown else eyes - tall / 2
    at = min(max(top, at), bottom - tall)
    return min(max(left, middle - wide / 2), right - wide), at, wide, tall


def _screen(rect: Rect, weights: Any, ratio: float) -> Box | None:
    """The part of the picture for the lower panel: beside the camera window, and where most things are."""
    import numpy as np

    height, (x0, y0, x1, y1) = weights.shape[0], rect
    sums = np.pad(weights.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    beside = ((0, 0, x0, height), (x1 + 1, 0, SIDE, height), (0, 0, SIDE, y0), (0, y1 + 1, SIDE, height))
    best: tuple[float, Box] | None = None
    for left, top, right, bottom in beside:
        largest = min(bottom - top, (right - left) / ratio)
        if largest * ratio < 0.36 * SIDE:  # a strip that shows nothing
            continue
        found = []
        for size in (1, 0.94, 0.88, 0.82, 0.76, 0.7):
            tall, wide = int(largest * size), int(largest * size * ratio)
            x, y = np.meshgrid(np.arange(left, right - wide + 1, 2), np.arange(top, bottom - tall + 1, 2))
            inside = sums[y + tall, x + wide] - sums[y, x + wide] - sums[y + tall, x] + sums[y, x]
            i = np.unravel_index(np.argmax(inside), inside.shape)
            found.append((float(inside[i]), (int(x[i]), int(y[i]), wide, tall)))
        value, box = [f for f in found if f[0] > 0.9 * found[0][0]][-1]
        if not best or value > best[0]:
            best = value, box
    return best[1] if best else None


def _busy(pictures: Any, up: Any, level: Any) -> Any:
    """Where things are: what moves, what has lines and letters, and a little the middle."""
    import numpy as np

    green = pictures[..., 1].astype(np.int16)
    moves = (np.abs(np.diff(green, axis=0)) > 12).mean(axis=0) if len(green) > 1 else np.zeros(green.shape[1:])
    lines = up.mean(axis=0) + level.mean(axis=0).T
    height, y, x = len(moves), *np.ogrid[-1 : 1 : moves.shape[0] * 1j, -1 : 1 : SIDE * 1j]
    middle = np.exp(-(x**2 + y**2) / 0.7)
    return sum(part / max(part.sum(), 1e-9) for part in (moves * middle, lines * middle, middle / 2 + 0 * height))


def _person(faces: list[Any], height: int, rect: Rect) -> Box | None:
    """A box around the one person who fills a wide picture, or None if there are several or it is unsure."""
    import numpy as np

    left, top, right, bottom = rect
    some = [f for f in faces if len(f)]
    if len(some) < max(1, 0.6 * len(faces)):
        return None
    first = [max(f, key=lambda r: r[3] * r[4]) for f in some]
    alone = [sum(r[3] * r[4] > b[3] * b[4] / 2 for r in f) == 1 for f, b in zip(some, first, strict=True)]
    x, w, h = (np.array([f[k] for f in first]) for k in (1, 3, 4))
    middle, tall = x + w / 2, bottom - top
    low, high = np.percentile(middle, (10, 90))
    wide = max(min(tall, right - left), high - low + 1.6 * np.median(w))
    if np.mean(alone) < 0.7 or np.median(h) < 0.06 * tall or wide > 1.35 * tall or wide > right - left:
        return None
    if np.median(h) < 0.2 * height and not 0.2 < (np.median(middle) - left) / (right - left) < 0.8:
        return None
    return min(max(left, (low + high) / 2 - wide / 2), right - wide), top, wide, tall


def looks(
    video: Path, info: MediaInfo, parts: list[tuple[float, float]], ratio: str = "9:16",
    log: Callable[[str], None] = lambda _: None, find: Callable[[Any], Any] | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """How to show these parts of a video: start, end, layout and its boxes, as in a segment of an editor project.

    They cover the parts without gaps. A new one begins only where the camera window moves, grows, goes away or fills
    the picture, never because the streamer moves.
    """
    canvas = Canvas.of(ratio)
    if canvas.wide or info.width <= info.height or not parts:  # the whole picture fits
        return [{"start": a, "end": b, "layout": "fit"} for a, b in parts]
    find = find or finder()  # first, because it also explains why numpy does not start
    import numpy as np

    length = sum(b - a for a, b in parts)
    every = max(OFTEN, math.ceil(length * FPS / MOST))
    # Little can be learnt from a few seconds, so look a little around them too.
    more = max(AROUND, math.ceil((LEAST - length) / len(parts) / 2 * FPS / every))
    before = [min(more, int(a * FPS / every)) for a, _ in parts]
    until = [max(b, min(b + more * every / FPS, info.duration)) for _, b in parts]
    amount = sum(n + math.ceil((b - a) * FPS / every) for (a, _), b, n in zip(parts, until, before, strict=True))
    read, faces, spans = [], [], []
    for (start, _), end, n in zip(parts, until, before, strict=True):
        read.append(_pictures(video, info, start - n * every / FPS, end, every))
        spans.append(slice(len(faces), len(faces) + len(read[-1])))
        for picture in read[-1]:
            check_cancelled()
            log(f"looking for the face {min(99, 100 * len(faces) // amount)}%")
            faces.append(find(picture))
    pictures = np.concatenate(read) if len(read) > 1 else read[0]
    del read  # a few hundred megabytes
    height, (up, level) = pictures.shape[1], _edges(pictures)

    def elsewhere() -> tuple[Any, Any]:
        log("looking at the rest of the video")
        times = [info.duration * (i + 0.5) / 10 for i in range(10)]
        return _edges(np.concatenate([_pictures(video, info, t, t + 1 / FPS, 1)[:1] for t in times]))

    windows, torn = _windows(faces, pictures, up, level, spans), False
    if windows:
        windows = _streamer(windows, spans, pictures, elsewhere)
        torn = not windows  # between two people: then the larger face is no better guess
        label = _labels(windows, pictures)
    elif rect := _cut_out(faces, pictures):
        label = np.zeros(len(pictures), int)
        windows = [Window(rect, label + 1, label == 0)]
    else:
        label = np.full(len(pictures), -1)
    whole, scale = (0, 0, SIDE, height), info.width / SIDE
    cam, _, screen = canvas.split()

    def box(b: Box) -> list[int]:
        x, y, w, h = (v * scale for v in b)
        x, y = math.ceil(x), math.ceil(y)
        return [x, y, *(2 * int((min(v, end)) / 2 + 0.01) for v, end in ((w, info.width - x), (h, info.height - y)))]

    known: dict[int, dict[str, Any]] = {}
    for n, window in enumerate(windows):
        at = np.flatnonzero(label == n)
        inside = [np.array([f for f in faces[t] if _within(window.rect, f)]).reshape(-1, 5) for t in at]
        if not sum(map(len, inside)):
            continue
        some = at[:: 1 + len(at) // 60]
        shown = _screen(window.rect, _busy(pictures[some], up[some], level[some]), canvas.width / screen.height)
        if shown:
            camera = _camera(window.rect, np.concatenate(inside)[:, 1:], canvas.width / cam.height, height)
            known[n] = {"layout": "split", "cam_crop": box(camera), "scr_crop": box(shown)}
        elif person := _person(inside, height, window.rect):
            known[n] = {"layout": "crop", "pic_crop": box(person)}

    def change(here: float, old: int, new: int) -> float:
        """When the window `new` takes over: between `here` and the next picture that was looked at."""
        step = every
        while step > 1:
            wide, step = step, max(1, step // 15)
            near = _pictures(video, info, here, here + (wide + step) / FPS, step)
            first = _change(near, *(windows[n] if n >= 0 else None for n in (old, new)))
            here += (first if step == 1 else max(0, first - 1)) * step / FPS
        return round(here, 3)

    out: list[dict[str, Any]] = []
    for (start, end), span, skip in zip(parts, spans, before, strict=True):
        # What lies around the part counts for how long a window is there. So a look can be shorter than SHORT, but
        # only where the part begins or ends: a clip must not open with the boxes of a window that comes later.
        begin, picture = start - skip * every / FPS, every / FPS
        runs = _settle(_runs(label[span]), 2)
        times = [begin]
        for (_, b, n), (*_, m) in pairwise(runs):
            here = begin + (b - 1) * picture
            times.append(change(here, n, m) if start - picture < here < end else here)
        times.append(max(end, begin + (span.stop - span.start) * picture))
        for a, b, n in _settle([[a, b, n] for (a, b), (*_, n) in zip(pairwise(times), runs, strict=True)], SHORT):
            if min(b, end) - max(a, start) < 0.5 / FPS:  # less than a picture: the look beside it takes it over
                continue
            first = a if a - start >= 0.5 / FPS else start
            last = b if end - b >= 0.5 / FPS else end
            look = known.get(n)
            at = [span.start + math.ceil((t - begin) / picture - 0.01) for t in (first, last)]
            if n < 0 and not torn and (person := _person(faces[at[0] : max(at[1], at[0] + 1)], height, whole)):
                look = {"layout": "crop", "pic_crop": box(person)}
            out.append({"start": first, "end": last, **(look or {"layout": "fit"})})
    return out


def boxes(look: dict[str, Any]) -> str:
    """The layout and boxes of a look, the way `splitclip cut` reads them."""
    names = {"cam_crop": "CAM", "scr_crop": "SCREEN", "pic_crop": "BOX"}
    return " ".join(f"{name} {','.join(map(str, look[box]))}" for box, name in names.items() if box in look) or "FIT"


def line(look: dict[str, Any]) -> str:
    return f"CUT {round(look['start'], 3)}-{round(look['end'], 3)} {boxes(look)}"
