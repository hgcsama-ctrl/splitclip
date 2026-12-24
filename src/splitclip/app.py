"""The editor: a small web page served to this computer only.

Projects live in ~/splitclip/<id>/project.json. Subtitles and segments are kept in source
time, so moving a cut never shifts the text; `build_spec` converts them when rendering.
"""

from __future__ import annotations

import contextlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from itertools import zip_longest
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, demo, speech, srt
from .audit import audit, doctor
from .errors import Cancelled, Conflict, SplitclipError
from .formats import PLATFORMS, SIZES, resolve
from .ingest import download, name_of, safe_id
from .media import cancel_with, check_cancelled, ffmpeg, probe, upright
from .render import render
from .spec import DEFAULT_MAX_DURATION, parse_spec

HOME_ENV = "SPLITCLIP_HOME"
KEY_HEADER = "X-Splitclip-Key"
EDITABLE = ("cues", "segments", "layout", "cam_crop", "scr_crop", "formats", "swap", "cover_at", "language")
MAX_JSON = 20_000_000
DEMO = "Sample / 示例"
CHUNK = 1 << 20


def home() -> Path:
    return Path(os.environ.get(HOME_ENV) or Path.home() / "splitclip")


def _said(cue: dict[str, Any]) -> bool:
    return bool(str(cue.get("text", "")).strip() or str(cue.get("translation", "")).strip())


def build_spec(project: dict[str, Any]) -> dict[str, Any]:
    """Turn an editor project into a clip spec."""
    layout, shots, total = project.get("layout", "fit"), [], 0.0
    for segment in project["segments"]:
        start, end = float(segment["start"]), float(segment["end"])
        subs: list[dict[str, Any]] = []
        cues = sorted((c for c in project["cues"] if _said(c)), key=lambda c: c["start"])
        for cue, after in zip_longest(cues, cues[1:]):
            # Where two lines overlap, the later one takes over, so none of them disappears.
            until = after["start"] if after and after["start"] > cue["start"] else cue["end"]
            a = max(cue["start"] - start, subs[-1]["end"] if subs else 0.0)
            b = min(cue["end"], until, end) - start
            text, translation = str(cue.get("text", "")).strip(), str(cue.get("translation", "")).strip()
            if project.get("swap") and translation:
                text, translation = translation, text
            if b - a < 0.05 or not (text or translation):
                continue
            # A cut through the edge of a line would only flash it.
            if b - a < 0.3 and b - a < (cue["end"] - cue["start"]) / 2:
                continue
            sub = {"start": round(a, 3), "end": round(b, 3), "text": text or translation}
            if text and translation:
                sub["translation"] = translation
            if cue.get("emphasis", "normal") != "normal":
                sub["emphasis"] = cue["emphasis"]
            subs.append(sub)
        shot: dict[str, Any] = {"start": start, "end": end, "subs": subs}
        if layout == "split":
            shot |= {"cam_crop": project.get("cam_crop"), "scr_crop": project.get("scr_crop")}
        shots.append(shot)
        total += end - start
    spec: dict[str, Any] = {"id": project["id"], "src": project["video"], "layout": layout, "shots": shots}
    if project.get("cover_at") is not None:
        spec["cover_at"] = project["cover_at"]
    if total > DEFAULT_MAX_DURATION:  # the page already warns about long clips
        spec["max_duration"] = int(total) + 1
    return spec


def _default_boxes(width: int, height: int) -> dict[str, list[int]]:
    """A camera in the bottom left corner and the rest as the screen: a common stream layout."""
    cam_w, cam_h = width // 4, height // 3
    return {
        "cam_crop": [0, height - cam_h, cam_w, cam_h],
        "scr_crop": [cam_w, 0, width - cam_w, height],
    }


class Studio:
    """Projects on disk and the background jobs that work on them."""

    def __init__(self, root: Path):
        self.root = root
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.stops: dict[str, threading.Event] = {}
        self.heavy = threading.Lock()  # one transcription or render at a time

    def folder(self, pid: str) -> Path:
        if safe_id(pid) != pid or not (self.root / pid / "project.json").is_file():
            raise SplitclipError(f"No project called {pid!r}")
        return self.root / pid

    def load(self, pid: str) -> dict[str, Any]:
        return json.loads((self.folder(pid) / "project.json").read_text(encoding="utf-8"))

    def save(self, project: dict[str, Any]) -> None:
        path = self.root / project["id"] / "project.json"
        temp = path.with_suffix(f".{threading.get_ident()}.tmp")
        temp.write_text(json.dumps(project, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(path)

    def update(
        self, pid: str, changes: dict[str, Any], allowed: tuple[str, ...] = EDITABLE,
        base: dict[str, int] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Save some fields. `base` holds the revision of each field that the change was made on."""
        with self.lock:
            project = self.load(pid)
            changes = {k: v for k, v in changes.items() if k in allowed}
            revs = project.setdefault("revs", {})
            if base is not None and any(revs.get(k, 0) != base.get(k, 0) for k in changes):
                raise Conflict("This project was changed in another tab. Reload the page to see the newer version.")
            project |= changes
            revs |= {k: revs.get(k, 0) + 1 for k in changes}
            self.save(project)
        return project

    def delete(self, pid: str) -> None:
        """Remove a project, its copy of the video and its exports. An original elsewhere stays."""
        folder = self.folder(pid)
        with self.lock:
            if self.jobs.get(pid, {}).get("state") == "running":
                raise SplitclipError("Still working on the previous step. Please wait for it to finish.")
            shutil.rmtree(folder)

    def new_folder(self, name: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        base = safe_id(name[:60])
        for n in range(1, 10_000):
            folder = self.root / (base if n == 1 else f"{base}-{n}")
            try:
                folder.mkdir()
                return folder
            except FileExistsError:
                continue
        raise SplitclipError("Too many projects with the same name")

    def create(self, folder: Path, video: Path, name: str, **extra: Any) -> dict[str, Any]:
        info = probe(video)
        if info.duration <= 0:
            raise SplitclipError(f"Could not read the length of {video.name}")
        project = {
            "id": folder.name,
            "name": name,
            "video": str(video),
            "width": info.width,
            "height": info.height,
            "duration": info.duration,
            "has_audio": info.has_audio,
            "cues": [],
            "segments": [{"start": 0.0, "end": round(min(info.duration, 30.0), 2)}],
            "layout": "fit",
            "formats": ["9:16"],
            "swap": False,
            "language": "auto",
            "outputs": [],
            **_default_boxes(info.width, info.height),
            **extra,
        }
        self.save(project)
        return project

    def open_path(self, raw: str) -> dict[str, Any]:
        video = Path(raw.strip().strip("'\"")).expanduser().resolve()
        probe(video)  # fail before making a folder
        return self.create(self.new_folder(video.stem), video, video.name)

    def open_demo(self) -> dict[str, Any]:
        with contextlib.suppress(SplitclipError, ValueError):
            if (project := self.load("demo")).get("name") == DEMO:
                return project
        folder = self.new_folder("demo")
        demo.write_demo(folder)
        cues = [
            {
                "start": round(shot["start"] + s["start"], 3),
                "end": round(shot["start"] + s["end"], 3),
                "text": s["text"],
                "translation": s["translation"],
                "emphasis": s.get("emphasis", "normal"),
            }
            for shot in demo.SPEC["shots"]
            for s in shot["subs"]
        ]
        return self.create(
            folder, folder / demo.SPEC["src"], DEMO, cues=cues, layout="split",
            segments=[{"start": 0.0, "end": 7.5}], cam_crop=list(demo.CAM_BOX), scr_crop=[485, 130, 1000, 818],
        )  # fmt: skip

    def projects(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(self.root.glob("*/project.json"), key=lambda p: -p.stat().st_mtime):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                folder = path.parent
                found.append(
                    {
                        "id": data["id"], "name": data["name"], "duration": data["duration"],
                        "changed": path.stat().st_mtime,
                        "size": sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()),
                    }
                )  # fmt: skip
            except (ValueError, KeyError, OSError):
                continue  # a damaged project must not hide the others
        return found

    # Background jobs

    def start(self, key: str, work: Callable[[Callable[[str], None]], Any]) -> None:
        with self.lock:
            if self.jobs.get(key, {}).get("state") == "running":
                raise SplitclipError("Still working on the previous step. Please wait for it to finish.")
            job = self.jobs[key] = {"state": "running", "message": "", "error": "", "result": None}
            stop = self.stops[key] = threading.Event()

        def body() -> None:
            cancel_with(stop)
            try:
                if not self.heavy.acquire(blocking=False):
                    job["message"] = "waiting for another job"
                    while not self.heavy.acquire(timeout=0.3):
                        check_cancelled()
                try:
                    job["result"] = work(lambda m: job.update(message=m))
                finally:
                    self.heavy.release()
                job["state"] = "done"
            except Cancelled:
                job.update(state="cancelled", error="Stopped")
            except SplitclipError as e:
                job.update(state="failed", error=str(e))
            except Exception as e:  # show it in the page instead of losing it with the thread
                traceback.print_exc()
                job.update(state="failed", error=f"{type(e).__name__}: {e}")

        threading.Thread(target=body, daemon=True).start()

    def transcribe(self, pid: str, language: str) -> None:
        project = self.load(pid)
        before = project.get("revs", {}).get("cues", 0)

        def work(log: Callable[[str], None]) -> dict[str, Any]:
            cues = speech.transcribe(Path(project["video"]), language=language, log=log)
            rows = [
                {"start": c.start, "end": c.end, "text": " ".join(c.lines), "translation": "", "emphasis": "normal"}
                for c in cues
            ]
            try:
                self.update(pid, {"cues": rows}, base={"cues": before})
            except Conflict:  # somebody typed meanwhile: let the page ask which one to keep
                return {"cues": rows, "saved": False}
            return {"cues": rows, "saved": True}

        self.start(pid, work)

    def preview(self, pid: str) -> None:
        """Make a copy the browser can play, for formats it can't, such as MKV or ProRes."""
        project, folder = self.load(pid), self.folder(pid)

        def work(log: Callable[[str], None]) -> str:
            log("making a preview the browser can play")
            temp, info = folder / "preview.part.mp4", probe(Path(project["video"]))
            look = ",".join([*upright(info, folder), "scale=-2:'2*trunc(min(720,ih)/2)'"])
            ffmpeg(
                "-i", project["video"], "-filter_complex", f"[0:v:{info.stream}]{look}[v]",
                "-map", "[v]", "-map", f"0:a:{info.audio}?", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "26", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", temp, cwd=folder,
            )  # fmt: skip
            temp.replace(folder / "preview.mp4")
            return "preview.mp4"

        self.start(pid, work)

    def export(self, pid: str) -> None:
        project, folder = self.load(pid), self.folder(pid)
        ratios = list(dict.fromkeys(resolve(f) for f in project["formats"]))
        if not ratios:
            raise SplitclipError("Choose at least one platform")
        data = build_spec(project)
        spec = parse_spec(data, folder)
        (folder / "spec.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        def work(log: Callable[[str], None]) -> list[dict[str, Any]]:
            outputs = []
            for i, ratio in enumerate(ratios, 1):
                prefix = f"{ratio} ({i}/{len(ratios)}) " if len(ratios) > 1 else ""
                name = f"{pid}-{ratio.replace(':', 'x')}"
                done = render(spec, folder / "out", lambda m, p=prefix: log(p + m), ratio, name)
                log(prefix + "checking the result")
                problems = audit(done.video).problems
                if not any(shot.subs for shot in spec.shots):  # a clip without words is a choice
                    problems.remove("subtitle file has no cues")
                outputs.append(
                    {
                        "ratio": ratio,
                        "video": done.video.name,
                        "srt": done.srt.name,
                        "cover": done.cover.name,
                        "duration": round(done.duration, 2),
                        "problems": problems,
                        "words": any(shot.subs for shot in spec.shots),
                    }
                )
            self.update(pid, {"outputs": outputs}, ("outputs",))
            return outputs

        self.start(pid, work)

    def fetch(self, url: str) -> str:
        """Download a link in the background; the job result is the new project's id."""
        if not re.match(r"https?://", url):
            raise SplitclipError("That is not a web link")
        key = "download"

        def work(log: Callable[[str], None]) -> str:
            log("downloading")
            folder = self.new_folder(name_of(url))
            try:
                download(url, folder / "source.mp4")
                return self.create(folder, folder / "source.mp4", url)["id"]
            except BaseException:
                shutil.rmtree(folder, ignore_errors=True)
                raise

        self.start(key, work)
        return key

    def reveal(self, pid: str) -> None:
        folder = self.folder(pid) / "out"
        folder.mkdir(exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def log_message(self, *args: Any) -> None:
        pass

    # Plumbing

    def _send(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str) -> None:
        self.close_connection = True  # an unread request body would corrupt the next request
        self._json({"error": message}, status)

    def _allowed(self, path: str, query: dict[str, str]) -> bool:
        """Only this page may talk to the server: other sites can reach localhost too."""
        host = self.headers.get("Host", "")
        if host not in self.server.hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            return False
        # Not a cookie: browsers send those to every port of this computer.
        given = self.headers.get(KEY_HEADER) or (query.get("key", "") if path.startswith("/media/") else "")
        return secrets.compare_digest(given.encode(), self.server.token.encode())

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_JSON:
            raise SplitclipError("Request is too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise SplitclipError("Expected a JSON object")
        return data

    def _handle(self, route: Callable[[str, dict[str, str]], None]) -> None:
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if self.headers.get("Host", "") in self.server.hosts and url.path == "/":
                return self._page()  # the page itself holds nothing private
            if not self._allowed(url.path, query):
                return self._fail(403, "Open splitclip again from the terminal to get a fresh link.")
            self.server.last_seen = time.monotonic()
            route(unquote(url.path), query)
        except Conflict as e:
            self._fail(409, str(e))
        except SplitclipError as e:
            self._fail(400, str(e))
        except (ValueError, KeyError, TypeError) as e:
            self._fail(400, f"Bad request: {e}")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # the browser seeks by dropping connections
        except OSError as e:
            self._fail(500, f"{e.strerror or e}: {e.filename or ''}".rstrip(": "))

    def do_GET(self) -> None:
        self._handle(self._get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._handle(self._post)

    def do_PUT(self) -> None:
        self._handle(self._put)

    def _page(self) -> None:
        page = files("splitclip").joinpath("editor.html").read_bytes()
        policy = (
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
            "media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        self._send(200, page, "text/html; charset=utf-8", Content_Security_Policy=policy)

    # Routes

    def _get(self, path: str, query: dict[str, str]) -> None:
        studio = self.server.studio
        parts = path.strip("/").split("/")
        if path == "/api/state":
            tools = {name: {"ok": ok, "detail": detail} for name, _, ok, detail in doctor()}
            self._json(
                {
                    "version": __version__, "projects": studio.projects(), "tools": tools,
                    "platforms": PLATFORMS, "sizes": SIZES, "home": str(studio.root),
                    "free": shutil.disk_usage(studio.root if studio.root.exists() else Path.home()).free,
                }
            )  # fmt: skip
        elif path == "/api/ping":
            self._json({"ok": True})
        elif parts[:2] == ["api", "project"] and len(parts) == 3:
            self._json(studio.load(parts[2]))
        elif parts[:2] == ["api", "job"] and len(parts) == 3:
            self._json(studio.jobs.get(parts[2]) or {"state": "idle"})
        elif parts[0] == "media" and len(parts) == 3 and parts[2] == "source":
            folder = studio.folder(parts[1])
            preview = folder / "preview.mp4"
            self._file(preview if preview.is_file() else Path(studio.load(parts[1])["video"]))
        elif parts[0] == "media" and len(parts) == 4 and parts[2] == "out":
            if Path(parts[3]).name != parts[3] or parts[3].startswith("."):
                raise SplitclipError("Bad file name")
            self._file(studio.folder(parts[1]) / "out" / parts[3], query.get("download", ""))
        else:
            self._fail(404, "Not found")

    def _post(self, path: str, query: dict[str, str]) -> None:
        studio, data = self.server.studio, self._body()
        parts = path.strip("/").split("/")
        if path == "/api/open":
            if data.get("url"):
                self._json({"job": studio.fetch(str(data["url"]).strip())})
            elif data.get("demo"):
                self._json(studio.open_demo())
            else:
                self._json(studio.open_path(str(data["path"])))
        elif parts[:2] == ["api", "job"] and len(parts) == 4 and parts[3] == "cancel":
            if stop := studio.stops.get(parts[2]):
                stop.set()
            self._json({"ok": True})
        elif parts[:2] == ["api", "project"] and len(parts) == 4:
            pid, action = parts[2], parts[3]
            if action == "save":
                base = data.get("base")
                saved = studio.update(pid, data, base=base if isinstance(base, dict) else None)
                return self._json({"revs": saved["revs"]})
            elif action == "delete":
                studio.delete(pid)
            elif action == "transcribe":
                studio.transcribe(pid, str(data.get("language") or "auto"))
            elif action == "preview":
                studio.preview(pid)
            elif action == "export":
                studio.export(pid)
            elif action == "reveal":
                studio.reveal(pid)
            elif action == "srt":
                cues = [c for c in srt.parse(str(data["text"])) if c.lines]
                if not cues:
                    raise SplitclipError("No subtitles found in that file")
                two = srt.two_languages(cues)
                rows = [
                    {"start": c.start, "end": c.end, "text": c.lines[0] if two else srt.join(c.lines),
                     "translation": srt.join(c.lines[1:]) if two else "", "emphasis": "normal"}
                    for c in cues
                ]  # fmt: skip
                studio.folder(pid)
                return self._json({"cues": rows})
            else:
                return self._fail(404, "Not found")
            self._json({"ok": True})
        else:
            self._fail(404, "Not found")

    def _put(self, path: str, query: dict[str, str]) -> None:
        if path != "/api/upload":
            return self._fail(404, "Not found")
        name = Path(query.get("name", "video.mp4").replace("\\", "/")).name
        left = int(self.headers.get("Content-Length") or 0)
        studio = self.server.studio
        studio.root.mkdir(parents=True, exist_ok=True)
        if left > shutil.disk_usage(studio.root).free - (1 << 30):
            raise SplitclipError("Not enough free disk space for this video")
        folder = studio.new_folder(Path(name).stem)
        try:
            target = folder / f"source{re.sub(r'[^.A-Za-z0-9]', '', Path(name).suffix) or '.mp4'}"
            with target.open("wb") as out:
                while left:
                    chunk = self.rfile.read(min(CHUNK, left))
                    if not chunk:
                        raise SplitclipError("The upload was interrupted")
                    out.write(chunk)
                    left -= len(chunk)
            self._json(studio.create(folder, target, name))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def _file(self, path: Path, save_as: str = "") -> None:
        if not path.is_file():
            return self._fail(404, f"{path.name} is missing. Was it moved or deleted?")
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if wanted and any(wanted.groups()):
            first, last = wanted.groups()
            start = int(first) if first else max(0, size - int(last))
            end = min(int(last), size - 1) if first and last else size - 1
            if start > end:
                return self._send(416, b"", "text/plain", Content_Range=f"bytes */{size}")
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if save_as:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(save_as, safe='')}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left and (chunk := f.read(min(CHUNK, left))):
                self.wfile.write(chunk)
                left -= len(chunk)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root: Path, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.studio = Studio(root)
        self.token = secrets.token_urlsafe(24)
        self.last_seen = time.monotonic()
        port = self.server_address[1]
        self.hosts = (f"127.0.0.1:{port}", f"localhost:{port}")

    @property
    def url(self) -> str:
        # After the #, so the browser never sends it anywhere.
        return f"http://{self.hosts[0]}/#key={self.token}"

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # browsers drop connections all the time
            super().handle_error(request, client_address)

    def stop_when_idle(self, minutes: float) -> None:
        while True:
            time.sleep(min(5.0, minutes * 30))
            busy = any(job["state"] == "running" for job in list(self.studio.jobs.values()))
            if not busy and time.monotonic() - self.last_seen > minutes * 60:
                return self.shutdown()


def serve(
    video: str = "", port: int = 0, browser: bool = True, idle: float = 0, announce: Callable[[str], None] = print
) -> None:
    server = Server(home(), port)
    link = server.url
    if video:
        project = server.studio.open_path(video)
        link += f"&project={project['id']}"
    announce(link)
    if browser:
        threading.Thread(target=webbrowser.open, args=(link,), daemon=True).start()
    if idle:
        threading.Thread(target=server.stop_when_idle, args=(idle,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
