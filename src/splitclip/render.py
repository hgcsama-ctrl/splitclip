"""Render a spec to MP4, SRT, cover image and a contact sheet."""

from __future__ import annotations

import json
import math
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from . import fonts, overlay, srt
from .errors import SplitclipError
from .formats import SIZES
from .media import MediaInfo, ffmpeg, grab_frame, probe, require, run
from .spec import FPS, Box, Shot, Spec, check_sources

LOUDNORM = "loudnorm=I=-15:TP=-1.5:LRA=11"


@dataclass(frozen=True)
class Panel:
    y: int
    height: int


@dataclass(frozen=True)
class Canvas:
    """Where things go in one output shape."""

    width: int
    height: int

    @classmethod
    def of(cls, ratio: str) -> Canvas:
        return cls(*SIZES[ratio])

    @property
    def wide(self) -> bool:
        return self.width > self.height

    @property
    def bar_height(self) -> int:
        return 180 if self.height >= 1900 else 150

    def split(self) -> tuple[Panel, Panel, Panel]:
        """Camera on top, subtitle bar, screen below."""
        rest = self.height - self.bar_height
        cam = round(rest * 0.4919 / 2) * 2
        return Panel(0, cam), Panel(cam, self.bar_height), Panel(cam + self.bar_height, rest - cam)

    def fit(self, info: MediaInfo) -> tuple[int, int, int, Panel]:
        """Picture width, height and top, and the subtitle panel."""
        room = self.height if self.wide else self.height * 0.5625
        scale = min(self.width / info.width, room / info.height)
        w, h = round(info.width * scale / 2) * 2, round(info.height * scale / 2) * 2
        top = (self.height - h) // 2
        if self.wide:  # the picture fills the frame, so subtitles sit on it
            return w, h, top, Panel(self.height - 210, 190)
        return w, h, top, Panel(top + h + 16, 200)


@dataclass(frozen=True)
class RenderResult:
    video: Path
    srt: Path
    cover: Path
    sheet: Path
    duration: float


def aspect_crop(box: Box, width: int, height: int, bias_y: float = 0.25) -> Box:
    """Trim a box to the panel's aspect ratio, staying inside the box.

    `bias_y` is how much of the vertical trim comes off the top. It is below one half
    because faces usually sit in the upper part of a camera box.
    """
    x, y, w, h = box
    if w * height > h * width:
        new_w = h * width // height
        x += (w - new_w) // 2
        w = new_w
    else:
        new_h = w * height // width
        y += int((h - new_h) * bias_y)
        h = new_h
    return x, y, max(2, w - w % 2), max(2, h - h % 2)


def _render_shot(shot: Shot, info: MediaInfo, canvas: Canvas, work: Path, name: str) -> Path:
    W, H = canvas.width, canvas.height
    dur = f"{shot.duration:.4f}"
    inputs: list[str | Path] = [
        "-ss",
        f"{shot.start:.3f}",
        "-t",
        f"{shot.end - shot.start + 0.2:.3f}",
        "-i",
        shot.src,
    ]
    count = 1

    def add_input(*args: str | Path) -> int:
        nonlocal count
        inputs.extend(args)
        count += 1
        return count - 1

    look = "hue=s=0,eq=contrast=1.2:brightness=-0.02" if shot.bw else "null"
    graph = [f"color=c=black:s={W}x{H}:r={FPS}:d={dur}[bg]"]
    base = f"[0:v]setpts=PTS-STARTPTS,fps={FPS},setsar=1"

    # Two stacked panels make no sense in a wide frame, so split shots show the whole picture there.
    if shot.layout == "split" and not canvas.wide:
        assert shot.cam_crop and shot.scr_crop
        cam, bar, screen = canvas.split()
        screen_in = "[s0]"
        if shot.scr_still_at is None:
            graph.append(f"{base},split=2[c0][s0]")
        else:
            still = work / f"{name}_still.png"
            grab_frame(shot.src, shot.scr_still_at, still)
            i = add_input("-loop", "1", "-framerate", str(FPS), "-t", dur, "-i", still)
            graph.append(f"{base}[c0]")
            screen_in = f"[{i}:v]"
        for label, source, box, panel in (
            ("cam", "[c0]", shot.cam_crop, cam),
            ("scr", screen_in, shot.scr_crop, screen),
        ):
            x, y, w, h = aspect_crop(box, W, panel.height)
            graph.append(
                f"{source}crop={w}:{h}:{x}:{y},scale={W}:{panel.height}:flags=lanczos,setsar=1,{look}[{label}]"
            )
        graph += [f"[bg][cam]overlay=0:{cam.y}[v0]", f"[v0][scr]overlay=0:{screen.y}[v1]"]
        tag_y = screen.y + 24
    else:
        w, h, top, bar = canvas.fit(info)
        graph.append(f"{base},scale={w}:{h}:flags=lanczos,setsar=1,{look}[pic]")
        graph.append(f"[bg][pic]overlay={(W - w) // 2}:{top}[v1]")
        tag_y = top + 24

    images: list[tuple[Path, int, int, float, float]] = []
    if shot.context_tag:
        path = work / f"{name}_tag.png"
        overlay.tag(shot.context_tag, W - 56).save(path)
        images.append((path, 28, tag_y, 0.0, shot.duration))
    for i, sub in enumerate(shot.subs):
        path = work / f"{name}_sub{i}.png"
        overlay.subtitle(sub, W, bar.height, outline=canvas.wide).save(path)
        images.append((path, 0, bar.y, sub.start, min(sub.end, shot.duration)))

    last = "v1"
    for n, (path, x, y, start, end) in enumerate(images):
        # A single frame is enough: overlay repeats it until the main video ends.
        i = add_input("-i", path)
        # Half-open interval, so back-to-back subtitles never share a frame.
        graph.append(f"[{last}][{i}:v]overlay={x}:{y}:enable='gte(t,{start:.3f})*lt(t,{end:.3f})'[o{n}]")
        last = f"o{n}"
    graph.append(f"[{last}]format=yuv420p[vout]")

    if info.has_audio:
        audio = "[0:a:0]asetpts=PTS-STARTPTS,"
    else:
        audio = f"[{add_input('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo')}:a]"
    # Pad then trim to the exact picture length. The tiny fades hide clicks at the cuts.
    graph.append(
        f"{audio}aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{dur},"
        f"afade=t=in:d=0.02,afade=t=out:st={max(0.0, shot.duration - 0.025):.4f}:d=0.025[aout]"
    )

    # Near-lossless intermediate with PCM audio: no AAC padding, so cuts stay in sync.
    out = work / f"{name}.mkv"
    ffmpeg(
        *inputs, "-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]",
        "-frames:v", str(shot.frames), "-c:v", "libx264", "-crf", "12", "-preset", "veryfast",
        "-c:a", "pcm_s16le", out,
    )  # fmt: skip
    return out


def _loudness_filter(listing: Path) -> str:
    """Measure the joined audio, then normalise with those numbers.

    A silent clip has no loudness to correct, and loudnorm would turn it into NaN samples.
    """
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-f", "concat", "-safe", "0"]
    log = run([*cmd, "-i", str(listing), "-vn", "-af", f"{LOUDNORM}:print_format=json", "-f", "null", "-"]).stderr
    measured = json.loads(log[log.rindex("{") : log.rindex("}") + 1])
    keys = {"measured_I": "input_i", "measured_TP": "input_tp", "measured_LRA": "input_lra"}
    keys |= {"measured_thresh": "input_thresh", "offset": "target_offset"}
    if not all(math.isfinite(float(measured[k])) for k in keys.values()):
        return "anull"
    return ":".join([LOUDNORM, *(f"{k}={measured[v]}" for k, v in keys.items())]) + ",aresample=48000"


def contact_sheet(video: Path, times: list[float], out: Path, tile: tuple[int, int]) -> None:
    """Paste frames side by side, each labelled with its time."""
    sheet = Image.new("RGB", (tile[0] * len(times), tile[1]))
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        for i, t in enumerate(times):
            frame = Path(tmp) / f"{i}.jpg"
            grab_frame(video, t, frame, quality=3)
            with Image.open(frame) as im:
                im.thumbnail(tile)
                sheet.paste(im, (i * tile[0] + (tile[0] - im.width) // 2, (tile[1] - im.height) // 2))
            draw = ImageDraw.Draw(sheet)
            draw.rectangle((i * tile[0], 0, i * tile[0] + 96, 30), fill="black")
            draw.text((i * tile[0] + 8, 15), f"{t:.1f}s", font=fonts.load(18), fill=(255, 224, 92), anchor="lm")
    sheet.save(out, quality=88)


def _outputs(out_dir: Path, name: str) -> dict[str, Path]:
    return {
        "video": out_dir / f"{name}.mp4",
        "srt": out_dir / f"{name}.srt",
        "cover": out_dir / f"{name}.cover.jpg",
        "sheet": out_dir / f"{name}.sheet.jpg",
    }


def check_outputs(spec: Spec, out_dir: Path, name: str) -> None:
    """Refuse to write over a source video, even through a link or another spelling of its path."""
    sources = [src for src in dict.fromkeys(shot.src for shot in spec.shots) if src.exists()]
    for out in _outputs(out_dir, name).values():
        for src in sources:
            if out.exists() and out.samefile(src):
                raise SplitclipError(
                    f"{out} would overwrite the source video {src}. "
                    "Choose another output folder or change the spec's `id`."
                )


def render(
    spec: Spec, out_dir: Path, log: Callable[[str], None] = lambda _: None, ratio: str = "", name: str = ""
) -> RenderResult:
    """Render a spec. `ratio` and `name` override the shape and the file name."""
    canvas = Canvas.of(ratio or spec.format)
    name = name or spec.id
    check_outputs(spec, out_dir, name)
    infos = check_sources(spec, probe)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = RenderResult(**_outputs(out_dir, name), duration=spec.duration)
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        work = Path(tmp)
        names = []
        for i, shot in enumerate(spec.shots):
            log(f"[{i + 1}/{len(spec.shots)}] {shot.sid} ({shot.duration:.2f}s)")
            names.append(_render_shot(shot, infos[shot.src], canvas, work, f"{i:03d}").name)
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
        log("joining shots")
        ffmpeg(
            "-f", "concat", "-safe", "0", "-i", listing,
            "-af", _loudness_filter(listing),
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", result.video,
        )  # fmt: skip
    result.srt.write_text(srt.dump(srt.from_spec(spec)), encoding="utf-8")
    last = max(0.0, spec.duration - 0.1)
    cover_at = spec.duration / 2 if spec.cover_at is None else spec.cover_at
    grab_frame(result.video, min(cover_at, last), result.cover)
    contact_sheet(
        result.video,
        [spec.duration * f for f in (0.12, 0.38, 0.65, 0.88)],
        result.sheet,
        (round(480 * canvas.width / canvas.height), 480),
    )
    return result
