"""Command line interface."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, NoReturn

from . import __version__, app, faces, icon
from .audit import audit, checkup
from .brief import CUT, brief, clips_in, clock, cut, describe, end_of, for_editor
from .demo import write_demo
from .errors import SplitclipError
from .formats import CHOICES, resolve
from .ingest import file_name, ingest, is_url
from .media import probe
from .render import check_outputs, check_text, render, render_clean
from .skill import install_skill, skill_text
from .spec import SpecError, check_sources, load_spec
from .speech import MODEL_ENV

COMMANDS = ("ui", "doctor", "demo", "brief", "cut", "faces", "ingest", "validate", "render", "audit", "skill")


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _progress() -> Callable[[str], None]:
    """`_log` for something long. An agent pays for every line it reads, so a file or pipe gets one for each 10%."""
    last = ""

    def log(message: str) -> None:
        nonlocal last
        if not sys.stderr.isatty():
            message = re.sub(r"\d%$", "0%", message)
        if message != last:
            _log(message)
        last = message

    return log


def _emit(result: Any, as_json: bool, text: str) -> None:
    if as_json:
        data = asdict(result) if is_dataclass(result) and not isinstance(result, type) else result
        text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    print(text)


def _files(result: Any) -> str:
    return "\n".join(f"{k:<11}{v}" for k, v in asdict(result).items() if isinstance(v, Path))


def _doctor(args: argparse.Namespace) -> int:
    rows = checkup()
    data = [dict(zip(("name", "required", "ok", "detail"), r, strict=True)) for r in rows]
    marks = [("ok" if r["ok"] else "PROBLEM" if r["required"] else "optional") for r in data]
    text = "\n".join(f"{m:<9}{r['name']:<12}{r['detail']}" for m, r in zip(marks, data, strict=True))
    _emit(data, args.json, text)
    return int(any(r["required"] and not r["ok"] for r in data))


def _demo(args: argparse.Namespace) -> int:
    _log("drawing the demo video")
    result = render(load_spec(write_demo(args.out)), args.out, _log)
    _emit(result, args.json, _files(result))
    return 0


def _ingest(args: argparse.Namespace) -> int:
    result = ingest(args.source, args.out, args.id, args.model, args.language, args.force, _progress())
    _emit(result, args.json, _files(result))
    return 0


def _brief(args: argparse.Namespace) -> int:
    result = brief(args.source, args.out, args.id, args.model, args.language, args.first, args.last, log=_progress())
    _emit(result, args.json, str(result))
    return 0


def _cut(args: argparse.Namespace) -> int:
    try:
        raw = sys.stdin.buffer.read() if args.answer == "-" else Path(args.answer).read_bytes()
        answer = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise SplitclipError(f"Cannot read {args.answer}: {e}") from e
    ratios = list(dict.fromkeys(resolve(name) for name in args.formats)) or ["9:16"]
    # The edited cut.json of a clip makes that clip again, not a second one.
    name = args.name or (_name(Path(args.answer)) if args.answer.endswith(f".{CUT}") else "")
    result = cut(args.folder, answer, ratios, args.out, name)
    _emit(result, args.json, describe(result))
    return int(bool(result.problems))


def _faces(args: argparse.Namespace) -> int:
    if not faces.ready():
        raise SplitclipError('The face finder is missing: pip install "splitclip[all]"')
    info = probe(args.video)
    part = (args.first, min(end_of(info, args.first, args.last), info.duration))
    log = _log if sys.stderr.isatty() else lambda _: None  # it takes seconds, and an agent pays for every line
    looks = faces.looks(args.video, info, [part], resolve(args.format), log)
    _emit(looks, args.json, "\n".join(map(faces.line, looks)))
    return 0


def _validate(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec, args.base)
    check_text(spec, spec.format, None if args.no_media else check_sources(spec, probe))
    summary = {"valid": True, "id": spec.id, "shots": len(spec.shots), "duration": round(spec.duration, 2)}
    _emit(summary, args.json, f"OK: {spec.id}, {len(spec.shots)} shots, {spec.duration:.2f}s")
    return 0


def _render(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec, args.base)
    ratios = list(dict.fromkeys(resolve(name) for name in args.formats)) or [spec.format]
    # One shape keeps the plain name, so existing scripts find their file.
    names = [f"{spec.id}-{r.replace(':', 'x')}" for r in ratios] if len(ratios) > 1 else [spec.id]
    for name in names:  # check every shape before the first one is written
        check_outputs(spec, args.out, name)
    if args.clean:
        files = [f for r, n in zip(ratios, names, strict=True) for f in render_clean(spec, args.out, _log, r, n)]
        _emit([str(f) for f in files], args.json, "\n".join(map(str, files)))
        return 0
    results = [render(spec, args.out, _log, r, n) for r, n in zip(ratios, names, strict=True)]
    if len(results) == 1:
        _emit(results[0], args.json, _files(results[0]))
    else:
        _emit([asdict(r) for r in results], args.json, "\n\n".join(map(_files, results)))
    return 0


def _name(clip: Path) -> str:
    """The --name of a clip, from the name of its cut.json."""
    return clip.name.removesuffix(CUT).rstrip(".")


def _found(text: str) -> str:
    """The cut.json of a clip, also when its --name is typed with the spaces that became `-` in the name of the file."""
    clip = Path(text)
    try:
        if text.endswith(f".{CUT}") and not clip.exists():
            clip = clip.with_name(f"{file_name(_name(clip))}.{CUT}")
            return str(clip) if clip.is_file() else text
    except (SplitclipError, OSError):  # a name without letters, or one that is too long
        pass
    return text


def _is_brief(path: str) -> bool:
    """Whether this is a folder that `brief` made, or the cut.json of a clip in one."""
    given = Path(path)
    clip = given.is_file() and (given.name == CUT or given.name.endswith(f".{CUT}"))
    return bool(path) and ((given.parent if clip else given) / "spec.json").is_file()


def _open_brief(given: Path) -> str:
    """The id of an editor project with what an agent made. The same clip opens the same project again."""
    folder, clips = (given.parent, [given]) if given.is_file() else (given, clips_in(given))
    clip = clips[-1] if clips else None
    video, fields, lost = for_editor(folder, clip)
    probe(video)  # fail before making a folder
    named = clip and _name(clip)
    if len(clips) > 1:
        this, start = named or folder.resolve().name, app.start_again() or "splitclip"
        _log(f"This is {this}, the clip made last. To open another one / 打开的是最后做的 {this}，想开别的就运行：")
        paths = [f'"{other}"' if " " in str(other) else other for other in clips[-2::-1]]  # also for Windows
        _log("\n".join(f"  {start} {path}" for path in paths))
    if lost:
        _log(
            f"The editor has no place for these, so they are left out / 编辑器放不下这些，没有带进来：{', '.join(lost)}"
        )
    studio = app.Studio(app.home())
    made_from = hashlib.sha256(json.dumps([str(video), fields], sort_keys=True).encode()).hexdigest()
    for project in studio.projects():
        if studio.load(project["id"]).get("made_from") == made_from:
            return project["id"]
    title = f"{named} ({video.name})" if named else video.name
    new = studio.new_folder(folder.resolve().name)
    try:
        return studio.create(new, video, title, made_from=made_from, **fields)["id"]
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise


def _port(text: str) -> int:
    if not text.isdecimal() or int(text) > 65535:
        raise argparse.ArgumentTypeError(f"{text} is not a port: a number from 1 to 65535, or 0 for any free one")
    return int(text)


def _minutes(text: str) -> float:
    try:
        if (minutes := float(text)) >= 0:
            return minutes
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"{text} is not a number of minutes")


def _ui(args: argparse.Namespace) -> int:
    pid = _open_brief(Path(args.video)) if _is_brief(args.video) else ""

    def announce(url: str, new: bool) -> None:
        text = (
            f"splitclip is open at {url}\n"
            "If no page appeared, copy that address into your browser.\n"
            "Keep this window open while you edit. Press Ctrl+C to stop.\n\n"
            "一剪 splitclip 已经在浏览器里打开。没看到的话，把上面 http 开头的整串地址复制到浏览器。\n"
            "剪片的时候别关这个窗口，用完再关。"
        )
        if name := icon.found(app.home()):
            text += f"\n\nNext time, double-click the icon “{name}” / 下次再用，双击「{name}」的图标就行。"
        elif again := app.start_again():
            text += f"\n\nNext time, start it with / 下次再用，在终端里输入：\n{again}"
        if not new:
            text = f"splitclip was open already: {url}\n"
            text += "一剪 splitclip 本来就开着，已经在浏览器里打开了。原来那个窗口别关。"
        print(json.dumps({"url": url}) if args.json else text, flush=True)

    app.serve("" if pid else args.video, args.port, not args.no_browser, args.idle, announce, pid)
    return 0


def _skill(args: argparse.Namespace) -> int:
    text = skill_text()
    if not args.install:
        _emit({"skill": text}, args.json, text.rstrip())
        return 0
    paths = install_skill(text)
    text = "\n".join(f"Installed {p}" for p in paths)
    text += (
        "\n\nReady. An agent that is already running can read the guide with `splitclip skill`."
        " Then ask, for example:\n"
        '  "Cut the funniest 30 seconds of stream.mp4 for Douyin, with Chinese subtitles."\n'
        '  "把 talk.mp4 剪成 40 秒，配中文字幕，发抖音和 B 站用。"'
    )
    _emit([str(p) for p in paths], args.json, text)
    return 0


def _audit(args: argparse.Namespace) -> int:
    reports = [audit(v, args.srt) for v in args.videos]
    lines = []
    for r in reports:
        lines.append(f"{'FAIL' if r.problems else 'PASS'}  {r.video} ({r.duration:.1f}s)")
        lines += [f"      - {p}" for p in r.problems]
    _emit([asdict(r) for r in reports], args.json, "\n".join(lines))
    return int(any(r.problems for r in reports))


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        if "--json" in sys.argv:
            print(json.dumps({"error": message, "problems": []}, ensure_ascii=False))
        super().error(message)


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(
        prog="splitclip",
        description="Turn long videos into short clips with bilingual subtitles. "
        "Run it with no arguments, or with a video file, to open the editor.",
    )
    parser.add_argument("--version", action="version", version=f"splitclip {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    def command(name: str, func: Any, summary: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[common], help=summary, description=summary)
        p.set_defaults(func=func)
        return p

    def base(p: argparse.ArgumentParser) -> None:
        p.add_argument("--base", type=Path, help="folder that `src` paths start from (default: the spec's folder)")

    def platforms(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--for", dest="formats", action="append", default=[], type=str.lower, metavar="PLATFORM",
            choices=CHOICES,
            help="shape to make, by platform or ratio; repeat it for several. One of: " + ", ".join(CHOICES),
        )  # fmt: skip

    p = command("ui", _ui, "open the editor in your browser (default)")
    p.add_argument(
        "video", nargs="?", default="",
        help="what to open: a video file, a folder that `brief` made (opens the clip made last), "
        "or the NAME.cut.json of another clip in that folder",
    )  # fmt: skip
    p.add_argument("--port", type=_port, default=0, help="port to use (default: any free one)")
    p.add_argument("--no-browser", action="store_true", help="print the link without opening it")
    p.add_argument(
        "--idle", type=_minutes, default=0, metavar="MINUTES", help="stop when no page has been open this long"
    )

    command("doctor", _doctor, "check ffmpeg, fonts, the speech model and optional tools")

    p = command("demo", _demo, "draw a sample video and render a clip from it")
    p.add_argument("-o", "--out", type=Path, default=Path("splitclip-demo"), help="output folder")

    p = command("brief", _brief, "print a short description of a video, for a coding agent")
    p.add_argument("source", help="video file, URL, or a folder that `brief` made")
    p.add_argument("-o", "--out", type=Path, default=Path("clips"), help="parent folder (default: clips)")
    p.add_argument("--id", default="", help="clip id and folder name")
    p.add_argument("--model", default="", help=f"speech model name or ggml file (default: ${MODEL_ENV}, then small)")
    p.add_argument("--language", default="auto", help="spoken language code (default: auto)")
    p.add_argument("--from", dest="first", type=clock, default=0.0, metavar="SECONDS", help="start here")
    p.add_argument("--to", dest="last", type=clock, metavar="SECONDS", help="stop here, and number every line")

    p = command("cut", _cut, "render a short answer to `brief`, then check the result; exits 1 if a check fails")
    p.add_argument("folder", type=Path, help="folder that `brief` made")
    p.add_argument("answer", help="answer file, the cut.json of a clip, or - to read from standard input")
    p.add_argument("--name", default="", help="file name for the clip, to make several from one video")
    p.add_argument("-o", "--out", type=Path, default=Path("out"), help="output folder (default: out)")
    platforms(p)

    p = command("faces", _faces, "find the camera window or the person, and print CUT lines with the boxes")
    p.add_argument("video", type=Path, help="video file")
    p.add_argument("--from", dest="first", type=clock, default=0.0, metavar="SECONDS", help="start here")
    p.add_argument("--to", dest="last", type=clock, metavar="SECONDS", help="stop here")
    p.add_argument(
        "--for", dest="format", type=str.lower, default="9:16", metavar="PLATFORM", choices=CHOICES,
        help="shape of the clip, by platform or ratio (default: 9:16)",
    )  # fmt: skip

    p = command("ingest", _ingest, "transcribe a video and write a starter spec")
    p.add_argument("source", help="video file, or a URL (needs yt-dlp)")
    p.add_argument("-o", "--out", type=Path, default=Path("clips"), help="parent folder (default: clips)")
    p.add_argument("--id", default="", help="clip id and folder name")
    p.add_argument("--model", default="", help=f"speech model name or ggml file (default: ${MODEL_ENV}, then small)")
    p.add_argument("--language", default="auto", help="spoken language code (default: auto)")
    p.add_argument("--force", action="store_true", help="replace an existing spec.json")

    p = command("validate", _validate, "check a spec without rendering")
    p.add_argument("spec", type=Path)
    base(p)
    p.add_argument("--no-media", action="store_true", help="skip the checks that open the source videos")

    p = command("render", _render, "render a spec to video, subtitles and cover")
    p.add_argument("spec", type=Path)
    p.add_argument("-o", "--out", type=Path, default=Path("out"), help="output folder (default: out)")
    clean = "make a video without subtitles and one .srt per language, to go on in another editor"
    p.add_argument("--clean", action="store_true", help=clean)
    base(p)
    platforms(p)

    p = command("audit", _audit, "check finished clips; exits 1 if any has a problem")
    p.add_argument("videos", type=Path, nargs="+")
    p.add_argument("--srt", type=Path, help="subtitle file (default: next to the video)")

    p = command("skill", _skill, "print the guide for coding agents, or install it")
    p.add_argument("--install", action="store_true", help="add it to Claude Code and other agents of this user")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Pipes on Windows use an old code page that cannot hold most languages.
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    argv = [_found(text) for text in (sys.argv[1:] if argv is None else argv)]
    # `splitclip`, `splitclip video.mp4` and `splitclip clips/talk` open the editor.
    if not argv or (argv[0] not in COMMANDS and (Path(argv[0]).is_file() or _is_brief(argv[0]))):
        argv = ["ui", *argv]
    if argv[0] not in COMMANDS and not argv[0].startswith("-") and re.search(r"[./\\]", argv[0]):
        link = "To use a link, open the editor and paste it, or run `splitclip brief LINK`."
        print("error: " + (link if is_url(argv[0]) else f"Video not found: {argv[0]}"), file=sys.stderr)
        return 2
    args = parser.parse_args(argv)
    if args.command == "audit" and args.srt and len(args.videos) > 1:
        parser.error("--srt works with one video at a time")
    try:
        return args.func(args)
    except (SplitclipError, OSError) as e:
        text = ": ".join(filter(None, (e.strerror, e.filename))) if isinstance(e, OSError) else ""
        text = text or str(e)
        if args.json:
            print(json.dumps({"error": text, "problems": getattr(e, "problems", [])}, ensure_ascii=False, indent=2))
        else:
            print(f"error: {text}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


__all__ = ["SpecError", "main"]
