"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from . import __version__, app
from .audit import audit, doctor
from .demo import write_demo
from .errors import SplitclipError
from .formats import CHOICES, resolve
from .ingest import ingest
from .media import probe
from .render import check_outputs, render
from .skill import install_skill, skill_text
from .spec import SpecError, check_sources, load_spec
from .speech import MODEL_ENV

COMMANDS = ("ui", "doctor", "demo", "ingest", "validate", "render", "audit", "skill")


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _emit(result: Any, as_json: bool, text: str) -> None:
    if as_json:
        data = asdict(result) if is_dataclass(result) and not isinstance(result, type) else result
        text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    print(text)


def _files(result: Any) -> str:
    return "\n".join(f"{k:<11}{v}" for k, v in asdict(result).items() if isinstance(v, Path))


def _doctor(args: argparse.Namespace) -> int:
    rows = doctor()
    data = [dict(zip(("name", "required", "ok", "detail"), r, strict=True)) for r in rows]
    marks = [("ok" if r["ok"] else "MISSING" if r["required"] else "optional") for r in data]
    text = "\n".join(f"{m:<9}{r['name']:<12}{r['detail']}" for m, r in zip(marks, data, strict=True))
    _emit(data, args.json, text)
    return int(any(r["required"] and not r["ok"] for r in data))


def _demo(args: argparse.Namespace) -> int:
    _log("drawing the demo video")
    result = render(load_spec(write_demo(args.out)), args.out, _log)
    _emit(result, args.json, _files(result))
    return 0


def _ingest(args: argparse.Namespace) -> int:
    result = ingest(args.source, args.out, args.id, args.model, args.language, args.force, _log)
    _emit(result, args.json, _files(result))
    return 0


def _validate(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec, args.base)
    if not args.no_media:
        check_sources(spec, probe)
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
    results = [render(spec, args.out, _log, r, n) for r, n in zip(ratios, names, strict=True)]
    if len(results) == 1:
        _emit(results[0], args.json, _files(results[0]))
    else:
        _emit([asdict(r) for r in results], args.json, "\n\n".join(map(_files, results)))
    return 0


def _ui(args: argparse.Namespace) -> int:
    def announce(url: str) -> None:
        text = f"splitclip is open at {url}\nKeep this window open while you edit. Press Ctrl+C to stop."
        print(json.dumps({"url": url}) if args.json else text, flush=True)

    app.serve(args.video, args.port, not args.no_browser, args.idle, announce)
    return 0


def _skill(args: argparse.Namespace) -> int:
    text = skill_text()
    if not args.install:
        print(text, end="")
        return 0
    paths = install_skill(text)
    _emit([str(p) for p in paths], args.json, "\n".join(f"Installed {p}" for p in paths))
    return 0


def _audit(args: argparse.Namespace) -> int:
    reports = [audit(v, args.srt) for v in args.videos]
    lines = []
    for r in reports:
        lines.append(f"{'FAIL' if r.problems else 'PASS'}  {r.video} ({r.duration:.1f}s)")
        lines += [f"      - {p}" for p in r.problems]
    _emit([asdict(r) for r in reports], args.json, "\n".join(lines))
    return int(any(r.problems for r in reports))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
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

    p = command("ui", _ui, "open the editor in your browser (default)")
    p.add_argument("video", nargs="?", default="", help="video file to open")
    p.add_argument("--port", type=int, default=0, help="port to use (default: any free one)")
    p.add_argument("--no-browser", action="store_true", help="print the link without opening it")
    p.add_argument("--idle", type=float, default=0, metavar="MINUTES", help="stop when no page has been open this long")

    command("doctor", _doctor, "check ffmpeg, fonts and optional tools")

    p = command("demo", _demo, "draw a sample video and render a clip from it")
    p.add_argument("-o", "--out", type=Path, default=Path("splitclip-demo"), help="output folder")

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
    base(p)
    p.add_argument(
        "--for", dest="formats", action="append", default=[], metavar="PLATFORM", type=str.lower, choices=CHOICES,
        help="shape to make, by platform or ratio; repeat it for several. One of: " + ", ".join(CHOICES),
    )  # fmt: skip

    p = command("audit", _audit, "check finished clips; exits 1 if any has a problem")
    p.add_argument("videos", type=Path, nargs="+")
    p.add_argument("--srt", type=Path, help="subtitle file (default: next to the video)")

    p = command("skill", _skill, "print the guide for coding agents, or install it")
    p.add_argument("--install", action="store_true", help="add it to Claude Code and other agents of this user")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    # `splitclip` and `splitclip video.mp4` open the editor.
    if not argv or (not argv[0].startswith("-") and argv[0] not in COMMANDS and Path(argv[0]).is_file()):
        argv = ["ui", *argv]
    args = parser.parse_args(argv)
    if args.command == "audit" and args.srt and len(args.videos) > 1:
        parser.error("--srt works with one video at a time")
    try:
        return args.func(args)
    except SplitclipError as e:
        if args.json:
            print(json.dumps({"error": str(e), "problems": getattr(e, "problems", [])}, ensure_ascii=False, indent=2))
        else:
            print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


__all__ = ["SpecError", "main"]
