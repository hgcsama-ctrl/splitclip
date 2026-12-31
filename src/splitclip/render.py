"""Render a spec to MP4, SRT, cover image and a contact sheet."""

from __future__ import annotations

import json
import math
import re
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageDraw

from . import fonts, overlay, srt
from .errors import Cancelled, SplitclipError
from .formats import SIZES
from .media import MediaInfo, ffmpeg, grab_frame, on_screen, probe, read_from, require, run, sound_missing, upright
from .spec import FPS, TEXT_SIZES, Box, Music, Shot, Spec, SpecError, check_sources

LOUDNORM = "loudnorm=I=-15:TP=-1.5:LRA=11"
BT709 = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
# The same for every shot, so that they join by copying. Without B-frames (`-bf 0`) even a shot of one or two
# frames starts at the right time.
H264 = ("-c:v", "libx264", "-crf", "18", "-preset", "faster", "-bf", "0", "-pix_fmt", "yuv420p")
MUSIC = {"soft": -27.0, "normal": -22.0}  # LUFS, where speech has -15
ALONE = -18.0  # music in a clip without any other sound
SONG = "song.wav"
# At four times the rate it also sees the peaks between two samples. It hands everything on 5 ms late.
LIMITER = (
    "apad=pad_len=240,aresample=192000,alimiter=limit=0.8:level=0,aresample=48000,"
    "atrim=start_sample=240,asetpts=PTS-STARTPTS"
)
SPACE = 24  # between the edge of the picture and what is written on it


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

    @property
    def zoom(self) -> float:
        """A wide clip gets small on a phone held upright, so there everything written is bigger."""
        return 1.25 if self.wide else 1

    def text_scale(self, size: str) -> float:
        return TEXT_SIZES[size] * self.zoom

    def split(self) -> tuple[Panel, Panel, Panel]:
        """Camera on top, subtitle bar, screen below."""
        rest = self.height - self.bar_height
        cam = round(rest * 0.4919 / 2) * 2
        return Panel(0, cam), Panel(cam, self.bar_height), Panel(cam + self.bar_height, rest - cam)

    def fit(self, width: int, height: int, text: float = 1.0) -> tuple[int, int, int, Panel, bool]:
        """Picture width, height and top, the subtitle panel, and whether that sits on the picture.

        `width` and `height` are those of the part of the source that is shown.
        Bigger `text` gets a higher panel where there is room for one.
        """
        scale = min(self.width / width, self.height / height)
        w, h = round(width * scale / 2) * 2, round(height * scale / 2) * 2
        top, spare = (self.height - h) // 2, self.height - h
        if spare >= 216:
            room = min(round(200 * text), spare - 16)
            top = min(top, spare - room - 16)
            return w, h, top, Panel(top + h + 16, room), False
        # Phone apps put buttons and text over the lowest part of a tall video.
        low = 0.7 if self.height > 1.5 * self.width else 0.8
        room = round(190 * text)
        bottom = self.height - 20 - room
        return w, h, top, Panel(bottom if self.wide else min(bottom, round(self.height * low)), room), True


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


def shown(shot: Shot, info: MediaInfo, canvas: Canvas) -> Box:
    """The part of the source that a shot shows in one piece. In a wide frame that is all of it."""
    if shot.pic_crop and not canvas.wide:
        x, y, w, h = shot.pic_crop
        return x, y, w - w % 2, h - h % 2
    return 0, 0, info.width, info.height


def _title(spec: Spec, canvas: Canvas) -> Image.Image | None:
    return overlay.title(spec.title, canvas.width - 2 * overlay.MARGIN, canvas.zoom) if spec.title else None


def _title_frames(spec: Spec) -> int:
    return math.ceil(spec.title_until * FPS - 1e-6)


def _arrange(
    shot: Shot, info: MediaInfo, canvas: Canvas, scale: float, title: Image.Image | None, clean: bool = False
) -> tuple[int, Image.Image | None, int, bool]:
    """How far down the title goes, the labels of a shot and how far down they go, and whether both are in one place."""
    marks = [overlay.speed_mark(shot.speed, canvas.zoom)] if shot.speed != 1 and not clean else []
    if shot.context_tag:
        marks.append(overlay.tag(shot.context_tag, canvas.width - 56))
    label = overlay.stack(marks) if marks else None
    split = shot.layout == "split" and not canvas.wide
    top = canvas.split()[2].y if split else canvas.fit(*shown(shot, info, canvas)[2:], scale)[2]
    y = label_y = top + SPACE
    if not title:
        return y, label, label_y, False
    if not split and title.height + 2 * SPACE <= top:  # in the black above the picture
        y = top - SPACE - title.height
    elif not split and canvas.height > 1.5 * canvas.width:  # phone apps have buttons over the first rows
        y = max(y, round(0.07 * canvas.height))
    beside = not label or 28 + label.width + 12 <= (canvas.width - title.width) / 2
    apart = not label or label_y >= y + title.height + 12 or label_y + label.height + 12 <= y
    return y, label, label_y, not (beside or apart)


def _signs(
    shot: Shot, info: MediaInfo, canvas: Canvas, scale: float, title: Image.Image | None, until: int, clean: bool
) -> list[tuple[Image.Image, str]]:
    """What is written on the picture besides subtitles, with places for `overlay`. The title goes at frame `until`."""
    title = title if until > 0 else None
    y, label, label_y, clash = _arrange(shot, info, canvas, scale, title, clean)
    signs = []
    if label and title and clash:  # the labels come up to their place when the title is gone
        below = y + title.height + 12
        signs.append((label, f"28:{below}" if until >= shot.frames else f"28:'if(lt(n,{until}),{below},{label_y})'"))
    elif label:
        signs.append((label, f"28:{label_y}"))
    if title:
        while_there = "" if until >= shot.frames else f":enable='lt(n,{until})'"
        signs.append((title, f"{(canvas.width - title.width) // 2}:{y}{while_there}"))
    return signs


def save_cover(spec: Spec, ratio: str, video: Path, at: float, out: Path, infos: dict[Path, MediaInfo]) -> None:
    """The picture at `at` in a finished clip. The title belongs on it, also when it has left the screen by then."""
    canvas = Canvas.of(ratio)
    title = _title(spec, canvas)
    if not title:
        return grab_frame(video, at, out)
    frame = math.floor(at * FPS + 1e-6)
    grab_frame(video, frame / FPS, out)
    if frame < _title_frames(spec):
        return
    for shot in spec.shots:
        if frame < shot.frames:
            break
        frame -= shot.frames
    y, label, label_y, clash = _arrange(shot, infos[shot.src], canvas, canvas.text_scale(spec.subtitle_size), title)
    if label and clash:  # the labels are in the picture already
        y = label_y + label.height + 12
    with Image.open(out) as im:
        cover = im.convert("RGB")
    cover.paste(title, ((canvas.width - title.width) // 2, y), title)
    cover.save(out, quality=95)


def _hide(boxes: tuple[Box, ...], info: MediaInfo, name: str) -> str:
    """Filters that turn boxes of the source into a few large squares of one colour each."""
    steps, cell = [], min(info.width, info.height) / 12
    for i, (x, y, w, h) in enumerate(boxes):
        # Colours are stored for 2x2 pixels, so a box starts and ends at even ones. It may stick out of the picture.
        left, top = x - x % 2, y - y % 2
        width, height = (x + w - left + 1) // 2 * 2, (y + h - top + 1) // 2 * 2
        size = max(cell, max(width, height) / 8)
        across, down = max(1, round(width / size)), max(1, round(height / size))
        inside = f"{min(width, info.width - left)}:{min(height, info.height - top)}:{left}:{top}"
        steps.append(
            f"split[{name}{i}][{name}{i}in];[{name}{i}in]crop={inside},scale={across}:{down}:flags=area,"
            f"scale={width}:{height}:flags=neighbor[{name}{i}out];[{name}{i}][{name}{i}out]overlay={left}:{top}"
        )
    return ",".join(steps)


PREROLL = (10.0, 120.0, 1200.0)  # seconds to start early. The later ones are for files that ffmpeg enters too late.


def _subtitle_track(shot: Shot, width: int, bar: Panel, outline: bool, work: Path, name: str, scale: float) -> Path:
    """Draw the subtitles as one slideshow of images, timed in whole frames.

    One input however many lines there are: a command per line would outgrow the limit on Windows.
    """
    blank = f"{name}_blank.png"
    Image.new("RGBA", (width, bar.height)).save(work / blank)
    rows, at = [], 0

    def show(image: str, until: int) -> None:
        nonlocal at
        if until > at:
            rows.append(f"file '{image}'\noption framerate {FPS}\nduration {(until - at) / FPS:.6f}\n")
            at = until

    for i, sub in enumerate(shot.subs):
        # The first frame at or after each time, so back-to-back subtitles never share a frame.
        start, end = (min(shot.frames, math.ceil(t * FPS - 1e-6)) for t in (sub.start, sub.end))
        show(blank, start)
        image = f"{name}_sub{i}.png"
        overlay.subtitle(sub, width, bar.height, outline, scale).save(work / image)
        show(image, end)
    show(blank, shot.frames + 1)
    path = work / f"{name}_subs.txt"
    path.write_text("ffconcat version 1.0\n" + "".join(rows), encoding="utf-8")
    return path


def _matrix(src: Path, info: MediaInfo) -> str:
    """How a source writes colours as numbers. If it doesn't say, go by its size, as players do."""
    if info.transfer:
        return "bt709"  # upright() has converted it
    text = run([require("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(src.resolve())], check=False).stderr
    videos = [line for line in text.splitlines() if ": Video:" in line]
    said = re.search(r"\((?:tv, |pc, )?(bt709|bt2020|bt470|smpte|fcc)", "".join(videos[info.stream :]))
    if said:
        return said[1] if said[1] in ("bt709", "bt2020") else "bt601"
    return "bt709" if info.height >= 720 else "bt601"


def _colours(matrix: str) -> str:
    """Options for `scale` that give every shot the same kind of colours, whatever its source has."""
    return f"in_color_matrix={matrix}:out_color_matrix=bt709:out_range=tv,format=yuv420p,{BT709}"


def follows(before: Shot, shot: Shot) -> bool:
    """Whether a shot goes on where the one before it stops in the source."""
    return shot.src == before.src and abs(shot.start - before.until) < 1 / FPS


def goes_on(before: Shot, shot: Shot) -> bool:
    """Whether the sound goes on too. A shot that runs faster has none."""
    return follows(before, shot) and before.speed == shot.speed == 1


def close_gaps(spec: Spec) -> Spec:
    """Let shots that touch in the source meet exactly.

    A shot lasts a whole number of frames, so otherwise a few milliseconds would be lost or heard twice.
    """
    shots: list[Shot] = []
    for shot in spec.shots:
        if shots and follows(shots[-1], shot):
            shot = replace(shot, start=shots[-1].until)
        shots.append(shot)
    return replace(spec, shots=tuple(shots))


def _render_shot(
    shot: Shot, info: MediaInfo, matrix: str, canvas: Canvas, work: Path, name: str, scale: float, fades: list[str],
    signs: list[tuple[Image.Image, str]], early: tuple[float, ...] = PREROLL,
) -> Path:  # fmt: skip
    W, H = canvas.width, canvas.height
    dur = f"{shot.duration:.4f}"
    # Start early, on the frame grid: in footage with uneven frames, the sound may not start where the picture does.
    pre = math.floor(min(shot.start, early[0]) * FPS) / FPS
    inputs: list[str | Path] = read_from(shot.src, shot.start - pre)
    end, last_try = pre + shot.duration * shot.pace + 0.2, len(early) == 1 or shot.start <= early[0]
    found, check = "", []
    if not last_try:  # a second output of one tiny picture, which stops ffmpeg if there is none at the cut
        found = ",split[main][found];[found]scale=2:2[found];[main]null"
        check = ["-map", "[found]", "-frames:v", "1", "-f", "null", "-"]
    count = 1

    def add_input(*args: str | Path) -> int:
        nonlocal count
        inputs.extend(args)
        count += 1
        return count - 1

    look = "hue=s=0,eq=contrast=1.2:brightness=-0.02" if shot.bw else "null"
    look = f"flags=lanczos:{_colours('bt709' if shot.hide else matrix)},setsar=1,{look}"
    graph = [f"color=c=black:s={W}x{H}:r={FPS}:d={dur}[bg]"]
    # Of 30 pictures a second, only every fourth, for example.
    faster = f"select='gt(n+1,selected_n*{shot.pace:.9f})',setpts=N/{FPS}/TB," if shot.speed != 1 else ""
    hide = f",scale={_colours(matrix)},{_hide(shot.hide, info, 'hide')}" if shot.hide else ""
    base = (
        f"[0:v:{info.stream}]{on_screen(pre, end, last_try)}{found},setpts=PTS-STARTPTS,{faster}"
        f"{','.join(upright(info, work))}{hide}"
    )

    # Two stacked panels make no sense in a wide frame, so split shots show the whole picture there.
    if shot.layout == "split" and not canvas.wide:
        assert shot.cam_crop and shot.scr_crop
        cam, bar, screen = canvas.split()
        screen_in = "[s0]"
        if shot.scr_still_at is None:
            graph.append(f"{base},split=2[c0][s0]")
        else:
            still = work / f"{name}_still.png"
            grab_frame(shot.src, shot.scr_still_at, still, info=info)
            i = add_input("-loop", "1", "-framerate", str(FPS), "-t", dur, "-i", still)
            graph.append(f"{base}[c0]")
            screen_in = f"[{i}:v]"
            if shot.hide:
                graph.append(f"{screen_in}scale={_colours(matrix)},{_hide(shot.hide, info, 'still')}[s0]")
                screen_in = "[s0]"
        for label, source, box, panel in (
            ("cam", "[c0]", shot.cam_crop, cam),
            ("scr", screen_in, shot.scr_crop, screen),
        ):
            x, y, w, h = aspect_crop(box, W, panel.height)
            graph.append(f"{source}crop={w}:{h}:{x}:{y},scale={W}:{panel.height}:{look}[{label}]")
        graph += [f"[bg][cam]overlay=0:{cam.y}[v0]", f"[v0][scr]overlay=0:{screen.y}[v1]"]
        outline = False
    else:
        x, y, w, h = shown(shot, info, canvas)
        part = "" if (w, h) == (info.width, info.height) else f",crop={w}:{h}:{x}:{y}"
        w, h, top, bar, outline = canvas.fit(w, h, scale)
        graph.append(f"{base}{part},scale={w}:{h}:{look}[pic]")
        graph.append(f"[bg][pic]overlay={(W - w) // 2}:{top}[v1]")

    last = "v1"
    for n, (image, place) in enumerate(signs):
        path = work / f"{name}_sign{n}.png"
        image.save(path)
        graph.append(f"[{last}][{add_input('-i', path)}:v]overlay={place}[signed{n}]")
        last = f"signed{n}"
    if shot.subs:
        i = add_input("-f", "concat", "-safe", "0", "-i", _subtitle_track(shot, W, bar, outline, work, name, scale))
        graph.append(f"[{last}][{i}:v]overlay=0:{bar.y}[subbed]")
        last = "subbed"
    graph.append(f"[{last}]format=yuv420p,{BT709}[vout]")  # again, since older versions label it like [bg]

    if info.has_audio:
        audio, enter = f"[0:a:{info.audio}]", shot.start - pre
        if sound_missing(shot.src, info, enter, shot.start):
            audio = f"[{add_input('-vn', '-i', shot.src.resolve())}:a:{info.audio}]"
            audio += f"atrim=start={enter:.6f},asetpts=PTS-{enter:.6f}/TB,"
        audio += f"atrim=0:{end:.6f},aresample=48000:async=1:first_pts=0,"
        audio += f"atrim=start={pre:.6f},asetpts=PTS-STARTPTS,"
    else:
        audio = f"[{add_input('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo')}:a]"
    # Pad then trim to the exact picture length.
    trim = f"atrim=end_sample={shot.frames * 48000 // FPS}"
    graph.append(",".join([f"{audio}aresample=48000,aformat=channel_layouts=stereo,apad", trim, *fades]) + "[aout]")

    # This is the finished picture, but PCM audio: no AAC padding, so cuts stay in sync.
    out = work / f"{name}.mov"
    try:
        ffmpeg(
            "-abort_on", "empty_output_stream", *inputs, "-filter_complex", ";".join(graph),
            "-map", "[vout]", "-map", "[aout]", "-frames:v", str(shot.frames), *H264, "-c:a", "pcm_s16le", out,
            *check, cwd=work,
        )  # fmt: skip
    except SplitclipError as e:
        if last_try or isinstance(e, Cancelled):
            raise
        return _render_shot(shot, info, matrix, canvas, work, name, scale, fades, signs, early[1:])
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
    # loudnorm can leave a gap before the last 3 seconds, so the samples are numbered again.
    return (
        ":".join([LOUDNORM, *(f"{k}={measured[v]}" for k, v in keys.items())])
        + ",aresample=48000,aformat=channel_layouts=stereo,asetpts=N/SR/TB"
    )


def _fetch_song(music: Music, seconds: float, work: Path) -> None:
    """Bring the part of the music that a clip needs into `work`. A little quieter: loud songs go over the limit."""
    ffmpeg(
        "-ss", f"{music.start:.3f}", "-i", music.src.resolve(), "-map", "0:a:0", "-t", f"{seconds + 1:.3f}",
        "-af", "volume=0.5", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", work / SONG,
    )  # fmt: skip


def _under(seconds: float, loudness: float, work: Path) -> str:
    """Filters that make the music as long as the clip and as loud as asked for."""
    with wave.open(str(work / SONG)) as song:
        length = song.getnframes()
    used = f"atrim=end_sample={round(seconds * 48000)}"
    if length < round(seconds * 48000):  # short fades, so that there is no click where it starts again
        end = max(0.0, length / 48000 - 0.05)
        used = f"afade=d=0.05,afade=t=out:st={end:.4f}:d=0.05,aloop=loop=-1:size={length},{used}"
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-i", str(work / SONG)]
    log = run([*cmd, "-af", f"{used},ebur128=framelog=quiet", "-f", "null", "-"]).stderr
    found = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
    gain = loudness - (found if found > -70 else -14.0)  # nothing to measure in silence or a blink of music
    away = min(1.5, seconds / 2)
    return f"{used},volume={gain:.2f}dB,afade=d={away / 5:.3f},afade=t=out:st={seconds - away:.3f}:d={away:.3f}"


def contact_sheet(video: Path, times: list[float], out: Path, tile: tuple[int, int]) -> None:
    """Paste frames side by side, each labelled with its time."""
    sheet, info = Image.new("RGB", (tile[0] * len(times), tile[1])), probe(video)
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        for i, t in enumerate(times):
            frame = Path(tmp) / f"{i}.jpg"
            grab_frame(video, t, frame, 3, info)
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
    """Refuse to write over a source video or the music, even through a link or another spelling of its path."""
    used = {shot.src: "source video" for shot in spec.shots} | ({spec.music.src: "music"} if spec.music else {})
    for out in (*_outputs(out_dir, name).values(), out_dir / f"{name}.clean.mp4"):
        for src, what in used.items():
            if out.exists() and src.exists() and out.samefile(src):
                raise SplitclipError(
                    f"{out} would overwrite the {what} {src}. Choose another output folder or change the spec's `id`."
                )


def check_text(spec: Spec, ratio: str, infos: dict[Path, MediaInfo] | None = None) -> None:
    """Find words that are too long for the screen before rendering anything."""
    canvas, problems = Canvas.of(ratio), []
    try:
        _title(spec, canvas)
    except SplitclipError as e:
        problems.append(f"spec: {e}")
    scale = canvas.text_scale(spec.subtitle_size)
    for i, shot in enumerate(spec.shots):
        for j, sub in enumerate(shot.subs):
            if shot.layout == "split" and not canvas.wide:
                room = canvas.bar_height
            else:
                room = canvas.fit(*shown(shot, infos[shot.src], canvas)[2:], scale)[3].height if infos else 190
            try:
                overlay.subtitle(sub, canvas.width, room, scale=scale)
            except SplitclipError as e:
                problems.append(f"shots[{i}].subs[{j}]: {e}")
    if problems:
        raise SpecError(problems)


def render(
    spec: Spec, out_dir: Path, log: Callable[[str], None] = lambda _: None, ratio: str = "", name: str = ""
) -> RenderResult:
    """Render a spec. `ratio` and `name` override the shape and the file name."""
    canvas, spec = Canvas.of(ratio or spec.format), close_gaps(spec)
    name = name or spec.id
    check_outputs(spec, out_dir, name)
    infos = check_sources(spec, probe)
    check_text(spec, ratio or spec.format, infos)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = RenderResult(**_outputs(out_dir, name), duration=spec.duration)
    _join(spec, infos, canvas, result.video, log)
    result.srt.write_text(srt.dump(srt.from_spec(spec)), encoding="utf-8")
    last = max(0.0, spec.duration - 0.1)
    cover_at = spec.duration / 2 if spec.cover_at is None else spec.cover_at
    save_cover(spec, ratio or spec.format, result.video, min(cover_at, last), result.cover, infos)
    contact_sheet(
        result.video,
        [spec.duration * f for f in (0.12, 0.38, 0.65, 0.88)],
        result.sheet,
        (round(480 * canvas.width / canvas.height), 480),
    )
    return result


def render_clean(
    spec: Spec, out_dir: Path, log: Callable[[str], None] = lambda _: None, ratio: str = "", name: str = ""
) -> list[Path]:
    """The same clip without words and music, and a subtitle file for each language.

    Jianying, CapCut, Premiere and others can import these, so people can go on editing there.
    """
    canvas, name = Canvas.of(ratio or spec.format), name or spec.id
    check_outputs(spec, out_dir, name)
    spec = replace(close_gaps(spec), title="", music=None)
    infos = check_sources(spec, probe)
    out_dir.mkdir(parents=True, exist_ok=True)
    video = out_dir / f"{name}.clean.mp4"
    _join(replace(spec, shots=tuple(replace(shot, subs=()) for shot in spec.shots)), infos, canvas, video, log, True)
    files, cues = [video], srt.from_spec(spec)
    for n, end in enumerate(("main", "second")):
        if lines := [srt.Cue(c.start, c.end, (c.lines[n],)) for c in cues if len(c.lines) > n]:
            files.append(out_dir / f"{name}.{end}.srt")
            files[-1].write_text(srt.dump(lines), encoding="utf-8")
    return files


def _join(
    spec: Spec, infos: dict[Path, MediaInfo], canvas: Canvas, video: Path, log: Callable[[str], None],
    clean: bool = False,
) -> None:  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        work = Path(tmp)
        names, matrix = [], {src: _matrix(src, info) for src, info in infos.items()}
        scale, shots = canvas.text_scale(spec.subtitle_size), spec.shots
        title, until = _title(spec, canvas), _title_frames(spec)
        if spec.music:
            _fetch_song(spec.music, spec.duration, work)
        for i, shot in enumerate(shots):
            log(f"[{i + 1}/{len(shots)}] {shot.sid} ({shot.duration:.2f}s)")
            fades = []  # They hide clicks at the cuts. Where the sound goes on, they would be a dip.
            if i == 0 or not goes_on(shots[i - 1], shot):
                fades.append("afade=t=in:d=0.02")
            if i == len(shots) - 1 or not goes_on(shot, shots[i + 1]):
                fades.append(f"afade=t=out:st={max(0.0, shot.duration - 0.025):.4f}:d=0.025")
            if shot.speed != 1:
                fades = ["volume=0"]
            info, look = infos[shot.src], matrix[shot.src]
            signs = _signs(shot, info, canvas, scale, title, until, clean)
            until -= shot.frames
            names.append(_render_shot(shot, info, look, canvas, work, f"{i:03d}", scale, fades, signs).name)
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
        log("joining shots")
        sound = ["-af", _loudness_filter(listing)]
        if spec.music:
            loudness = ALONE if sound[1] == "anull" else MUSIC[spec.music.level]
            mix = f"[0:a]{sound[1]}[a];[1:a]{_under(spec.duration, loudness, work)}[b]"
            mix += f";[a][b]amix=inputs=2:duration=first:normalize=0,{LIMITER}[mix]"
            sound = ["-i", work / SONG, "-filter_complex", mix, "-map", "0:v", "-map", "[mix]"]
        part = video.with_name(f".{video.stem}.part.mp4")  # a failed render must not damage an earlier one
        ffmpeg(
            "-f", "concat", "-safe", "0", "-i", listing, *sound,
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", part,
        )  # fmt: skip
        part.replace(video)
