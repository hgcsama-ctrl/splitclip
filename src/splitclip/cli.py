"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .audit import audit, doctor
from .demo import write_demo
from .errors import SplitclipError
from .ingest import MODEL_ENV, ingest
from .media import probe
from .render import render
from .spec import SpecError, check_sources, load_spec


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
    spec = load_spec(args.spec)
    if not args.no_media:
        check_sources(spec, probe)
    summary = {"valid": True, "id": spec.id, "shots": len(spec.shots), "duration": round(spec.duration, 2)}
    _emit(summary, args.json, f"OK: {spec.id}, {len(spec.shots)} shots, {spec.duration:.2f}s")
    return 0


def _render(args: argparse.Namespace) -> int:
    result = render(load_spec(args.spec), args.out, _log)
    _emit(result, args.json, _files(result))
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
        description="Turn long videos into 9:16 clips with bilingual subtitles, from one JSON file.",
    )
    parser.add_argument("--version", action="version", version=f"splitclip {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    def command(name: str, func: Any, summary: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[common], help=summary, description=summary)
        p.set_defaults(func=func)
        return p

    command("doctor", _doctor, "check ffmpeg, fonts and optional tools")

    p = command("demo", _demo, "draw a sample video and render a clip from it")
    p.add_argument("-o", "--out", type=Path, default=Path("splitclip-demo"), help="output folder")

    p = command("ingest", _ingest, "transcribe a video and write a starter spec")
    p.add_argument("source", help="video file, or a URL (needs yt-dlp)")
    p.add_argument("-o", "--out", type=Path, default=Path("clips"), help="parent folder (default: clips)")
    p.add_argument("--id", default="", help="clip id and folder name")
    p.add_argument("--model", default="", help=f"whisper.cpp ggml model file (default: ${MODEL_ENV})")
    p.add_argument("--language", default="auto", help="spoken language code (default: auto)")
    p.add_argument("--force", action="store_true", help="replace an existing spec.json")

    p = command("validate", _validate, "check a spec without rendering")
    p.add_argument("spec", type=Path)
    p.add_argument("--no-media", action="store_true", help="skip the checks that open the source videos")

    p = command("render", _render, "render a spec to video, subtitles and cover")
    p.add_argument("spec", type=Path)
    p.add_argument("-o", "--out", type=Path, default=Path("out"), help="output folder (default: out)")

    p = command("audit", _audit, "check finished clips; exits 1 if any has a problem")
    p.add_argument("videos", type=Path, nargs="+")
    p.add_argument("--srt", type=Path, help="subtitle file (default: next to the video)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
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
