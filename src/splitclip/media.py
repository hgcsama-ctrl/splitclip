"""Thin wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .errors import Cancelled, SplitclipError, not_started

APP_ENV = "SPLITCLIP_APP"  # set by the Windows app, where nobody has opened a terminal


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration: float
    has_audio: bool
    stream: int = 0  # which video stream: cover art can come first
    sar: float = 1.0  # shape of one stored pixel; width and height above are already corrected
    transfer: str = ""  # "pq" or "hlg" for HDR
    audio: int = 0  # which audio track: the one players choose, so words and sound match


@lru_cache
def _usable(path: str) -> bool:
    """Whether a program of ffmpeg starts and is not older than 7: 4.4 can't join the parts, 6.0 loses bits of sound."""
    try:
        said = subprocess.run([path, "-version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    version = re.match(rb"\w+ version n?(\d+)\.", said.stdout)  # builds from git have no such number
    return not said.returncode and (not version or int(version[1]) >= 7)


def find_ffmpeg() -> str | None:
    """The system ffmpeg, or the one bundled with the imageio-ffmpeg package. The Windows app uses its own."""
    system = None if os.environ.get(APP_ENV) else shutil.which("ffmpeg")
    if system and _usable(system):
        return system
    try:
        import imageio_ffmpeg
    except ImportError:
        return system
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except RuntimeError:  # there is none, or it does not start: then whoever runs it learns the reason
        return next(map(str, Path(imageio_ffmpeg.__file__).parent.glob("binaries/ffmpeg-*")), None)


def find_tool(name: str) -> str | None:
    """Look on PATH, then beside this Python, where pip puts yt-dlp."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def downloader() -> list[str]:
    """The command that runs yt-dlp, or an empty list. The Windows app has the package but no yt-dlp.exe."""
    if path := find_tool("yt-dlp"):
        return [path]
    return [sys.executable, "-m", "yt_dlp"] if importlib.util.find_spec("yt_dlp") else []


def require(tool: str) -> str:
    path = find_ffmpeg() if tool == "ffmpeg" else find_tool(tool)
    if not path:
        raise SplitclipError(f"{tool} was not found on PATH. Run `splitclip doctor` for install hints.")
    return path


_job = threading.local()


def cancel_with(event: threading.Event) -> None:
    """Let `event` stop whatever this thread runs from now on."""
    _job.cancel = event


def check_cancelled() -> None:
    event = getattr(_job, "cancel", None)
    if event and event.is_set():
        raise Cancelled("Stopped")


def _failed(proc: subprocess.CompletedProcess[str]) -> SplitclipError:
    tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
    name = proc.args[2] if proc.args[0] == sys.executable else Path(proc.args[0]).name
    name = re.sub(r"^(ffmpeg|ffprobe)\b.*", r"\1", name)  # ours is called ffmpeg-win-x86_64-v9.0.2.exe
    return SplitclipError(f"{name} failed with exit code {proc.returncode}:\n{tail}")


def run(
    cmd: list[str], cwd: Path | None = None, check: bool = True, env: dict[str, str] | None = None,
    watch: Callable[[], None] | None = None,
) -> subprocess.CompletedProcess[str]:  # fmt: skip
    """Run a command, turning a failure into a readable error. `watch` is called while it runs."""
    check_cancelled()
    pipes = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    try:
        process = subprocess.Popen(cmd, **pipes, text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env)
    except OSError as e:
        raise not_started(Path(cmd[0]).name, e) from e
    with process as child:
        while True:
            try:
                out, err = child.communicate(timeout=0.3 if watch or getattr(_job, "cancel", None) else None)
                break
            except subprocess.TimeoutExpired:
                try:
                    check_cancelled()
                    if watch:
                        watch()
                except Cancelled:
                    child.kill()
                    child.communicate()
                    raise
            except BaseException:
                child.kill()
                raise
    proc = subprocess.CompletedProcess(cmd, child.returncode, out, err)
    if check and proc.returncode != 0:
        raise _failed(proc)
    return proc


def ffmpeg(*args: str | Path, cwd: Path | None = None) -> None:
    run([require("ffmpeg"), "-nostdin", "-y", "-loglevel", "error", *map(str, args)], cwd)


def _last_time(log: str) -> float:
    times = re.findall(r"time=(\d+):(\d+):([\d.]+)", log)
    return int(times[-1][0]) * 3600 + int(times[-1][1]) * 60 + float(times[-1][2]) if times else 0.0


def _measure(path: Path) -> float:
    """The length of a file whose header doesn't say, such as a recording made by a browser."""
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path.resolve()), "-c", "copy", "-f", "null", "-"]
    return _last_time(run(cmd).stderr)


def sound_length(path: Path) -> float:
    """Seconds of sound in a file such as a song, or 0. Read to its end, because the header of an .mp3 may guess."""
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path.resolve()), "-map", "0:a:0"]
    said = run([*cmd, "-c", "copy", "-f", "null", "-"], check=False).stderr
    return _last_time(said)


def _info(
    path: Path, size: tuple[int, int], sar: tuple[int, int], rotation: float, duration: float, stream: int, trc: str,
    tracks: list[bool],
) -> MediaInfo:  # fmt: skip
    """ffmpeg turns phone footage upright, so everything here describes the upright, square-pixel picture."""
    width, height = size
    num, den = sar if sar[0] and sar[1] else (1, 1)
    if round(rotation) % 180:
        width, height, num, den = height, width, den, num
    transfer = {"smpte2084": "pq", "arib-std-b67": "hlg"}.get(trc, "")
    return MediaInfo(
        width=round(width * num / den / 2) * 2 if num != den else width,
        height=height,
        duration=duration or _measure(path),
        has_audio=bool(tracks),
        stream=stream,
        sar=num / den,
        transfer=transfer,
        audio=tracks.index(True) if True in tracks else 0,
    )


def _pair(text: str) -> tuple[int, int]:
    a, _, b = text.partition(":")
    return (int(a), int(b)) if a.isdigit() and b.isdigit() else (1, 1)


def _probe_with_ffmpeg(path: Path) -> MediaInfo:
    """Read `ffmpeg -i` output, for machines without ffprobe."""
    cmd = [require("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path)]
    proc = run(cmd, check=False)  # without an output file it always says that it failed
    if "Input #0" not in proc.stderr:  # damaged, or something else than a video
        raise _failed(proc)
    text = proc.stderr
    streams = [line for line in text.splitlines() if re.match(r"\s*Stream #", line)]
    videos = [s for s in streams if ": Video:" in s]
    # Cover art is listed as a video stream too.
    index = next((i for i, s in enumerate(videos) if "attached pic" not in s), None)
    video = "" if index is None else videos[index]
    size = re.search(r"\b(\d{1,5})x(\d{1,5})\b", video.split(": Video:")[-1])
    if index is None or not size:
        raise SplitclipError(f"No video stream in {path}")
    rotation = re.search(r"rotation of (-?[\d.]+) degrees", text)
    sar = re.search(r"\bSAR (\d+:\d+)", video)
    trc = re.search(r"smpte2084|arib-std-b67", video)
    clock = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    seconds = int(clock[1]) * 3600 + int(clock[2]) * 60 + float(clock[3]) if clock else 0.0
    return _info(
        path, (int(size[1]), int(size[2])), _pair(sar[1]) if sar else (1, 1), float(rotation[1]) if rotation else 0,
        seconds, index, trc[0] if trc else "", ["(default)" in s for s in streams if ": Audio:" in s],
    )  # fmt: skip


def probe(path: Path) -> MediaInfo:
    if not path.is_file():
        raise SplitclipError(f"Video not found: {path}")
    tool = None if os.environ.get(APP_ENV) else shutil.which("ffprobe")
    if not tool or not _usable(tool):
        return _probe_with_ffmpeg(path)
    entries = (
        "format=duration:stream=codec_type,width,height,sample_aspect_ratio,color_transfer"
        ":stream_disposition=attached_pic,default:stream_side_data=rotation"
    )
    out = run([tool, "-v", "error", "-show_entries", entries, "-of", "json", str(path.resolve())]).stdout
    data = json.loads(out)
    streams = data.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video"]
    index = next((i for i, s in enumerate(videos) if not s.get("disposition", {}).get("attached_pic")), None)
    if index is None or not videos[index].get("width"):
        raise SplitclipError(f"No video stream in {path}")
    video = videos[index]
    return _info(
        path,
        (int(video["width"]), int(video["height"])),
        _pair(video.get("sample_aspect_ratio", "")),
        float(next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)),
        float(data.get("format", {}).get("duration") or 0),
        index,
        video.get("color_transfer", ""),
        [bool(s.get("disposition", {}).get("default")) for s in streams if s.get("codec_type") == "audio"],
    )


LUT = "sdr.cube"
LUT_SIZE = 33


def _to_nits(value: float, transfer: str) -> float:
    if transfer == "pq":
        p = value ** (1 / 78.84375)
        return 10000 * (max(p - 0.8359375, 0) / (18.8515625 - 18.6875 * p)) ** (1 / 0.1593017578125)
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    return value * value / 3 if value <= 0.5 else (math.exp((value - c) / a) + b) / 12  # scene light, 0 to 1


def write_sdr_lut(path: Path, transfer: str) -> None:
    """A colour table from HDR (BT.2020) to ordinary video (BT.709).

    ffmpeg's own tone mapping needs a library that many builds leave out; every build has `lut3d`.
    """
    steps = [_to_nits(i / (LUT_SIZE - 1), transfer) for i in range(LUT_SIZE)]
    knee, peak = 0.7, 1000 / 203  # 203 nits is where HDR puts ordinary white
    top = (peak - knee) / (1 - knee)

    def tone(x: float) -> float:
        if x <= knee:
            return x
        t = min((x - knee) / (1 - knee), top)
        return knee + (1 - knee) * t * (1 + t / top**2) / (1 + t)

    rows = [f"LUT_3D_SIZE {LUT_SIZE}"]
    for b in steps:
        for g in steps:
            for r in steps:
                gain = 1 / 203
                if transfer == "hlg":  # scene light to a 1000 nit screen
                    gain = 1000 * max(0.2627 * r + 0.678 * g + 0.0593 * b, 1e-9) ** 0.2 / 203
                x, y, z = r * gain, g * gain, b * gain
                rgb = (
                    1.6605 * x - 0.5876 * y - 0.0728 * z,
                    -0.1246 * x + 1.1329 * y - 0.0083 * z,
                    -0.0182 * x - 0.1006 * y + 1.1187 * z,
                )
                high = max(*rgb, 1e-9)
                scale = tone(high) / high
                rows.append(" ".join(f"{min(max(c * scale, 0), 1) ** (1 / 2.2):.5f}" for c in rgb))
    path.write_text("\n".join(rows) + "\n", encoding="ascii")


def upright(info: MediaInfo, work: Path) -> list[str]:
    """Filters that give square pixels and ordinary colours. Run ffmpeg in `work`: the colour table is there."""
    steps = []
    if info.sar != 1:
        steps.append(f"scale={info.width}:{info.height}")
    if info.transfer:
        if not (work / LUT).exists():
            write_sdr_lut(work / LUT, info.transfer)
        steps.append(
            f"scale=in_color_matrix=bt2020:in_range=tv,format=gbrp10le,lut3d=file={LUT}:interp=tetrahedral,"
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"
        )
    return [*steps, "setsar=1"]


def read_from(video: Path, at: float) -> list[str | Path]:
    """Input for ffmpeg in which `at` is second 0, for the filters of `on_screen`.

    Close to the start it reads the file from its beginning and only moves the times: versions before 9 hand over
    nothing at all when they look for a place before the first picture, as they do for `-ss 0` in some .mkv files.
    """
    where = ["-itsoffset", f"{-at:.6f}"] if at < 0.5 else ["-noaccurate_seek", "-ss", f"{at:.6f}"]
    return [*where, "-i", video.resolve()]


def sound_missing(video: Path, info: MediaInfo, at: float, by: float) -> bool:
    """Whether ffmpeg, when it enters the video at `at`, finds the first sound only after `by`.

    It enters a .mkv file where the picture is. Some recorders write few pictures, long after the sound that belongs
    to them, and then that sound is already past. Reading the file from its beginning finds it.
    """
    if at < 0.5 or not info.has_audio:
        return False
    cmd = [require("ffmpeg"), "-nostdin", "-v", "error", *map(str, read_from(video, at)), "-map", f"0:a:{info.audio}"]
    out = run([*cmd, "-frames:a", "1", "-c", "copy", "-f", "framecrc", "-"], check=False).stdout
    step, first = re.search(r"#tb 0: (\d+)/(\d+)", out), re.search(r"^0,[^,]*,\s*(-?\d+)", out, re.MULTILINE)
    return not step or not first or int(first[1]) * int(step[1]) / int(step[2]) > by - at + 0.05


def in_step(video: Path, other: str) -> list[str]:
    """One more output for ffmpeg, which does nothing but use the stream `other`.

    In .ts files it counts the time from the first of the streams in use, and picture and sound start up to a second
    apart. So a command for one of them has to use the other one too.
    """
    ts = video.suffix.lower() in (".ts", ".mts", ".m2ts")
    return ["-map", f"0:{other}", "-c", "copy", "-f", "null", "-"] if ts else []


def on_screen(start: float, end: float, last_try: bool = True) -> str:
    """Filters that show from `start` on, at every 1/30 s, what a player shows. The input comes from `read_from`.

    Some recordings store a picture only when it changes, minutes after the one before. When ffmpeg enters a video,
    it reads from the last whole picture before that point and throws away what comes before it. `read_from` asks for
    that too, with times below 0, so here a picture stays until the next, or for ever if there is none.

    In a few files ffmpeg enters too late and has only what comes after `start`. Then there is no picture at all, so
    that the caller can go back further, but in the `last_try` the first one is shown early.
    """
    known = "" if last_try else f"trim=end={end:.6f},select='if(n,ld(0),st(0,lte(t,{start + 0.02:.3f})))',"
    hold = "fps=30:eof_action=pass,tpad=stop=-1:stop_mode=clone"
    return f"{hold},{known}fps=30:start_time=0,trim=start={start:.6f}:end={end:.6f}"


def grab_frame(video: Path, at: float, out: Path, quality: int = 2, info: MediaInfo | None = None) -> None:
    """Save the picture on screen at `at`, or the last one if the picture ends before that."""
    info, error = info or probe(video), None
    out.unlink(missing_ok=True)  # an old picture there would look like a success
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        look, sound = ",".join(upright(info, Path(tmp))), in_step(video, f"a:{info.audio}?")
        tries = list(dict.fromkeys(min(at, seconds) for seconds in (2.0, 15.0, 120.0, 1200.0)))
        for back in tries:
            chain = f"{on_screen(back, back + 0.5, back == tries[-1])},{look}"
            try:
                ffmpeg(
                    *read_from(video, at - back), "-filter_complex", f"[0:v:{info.stream}]{chain}[v]", "-map", "[v]",
                    "-frames:v", "1", "-q:v", str(quality), "-update", "1", out.resolve(),
                    *(["-frames:a", "1", *sound] if sound else []), cwd=Path(tmp),
                )  # fmt: skip
            except Cancelled:
                raise
            except SplitclipError as e:
                error = e
            if out.is_file():
                return
    raise SplitclipError(f"Could not read a frame at {at:.2f}s from {video}") from error
