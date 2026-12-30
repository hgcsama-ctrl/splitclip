import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace

import pytest

from splitclip import __version__, media, speech, srt
from splitclip.app import (
    ASIDE,
    DEMO,
    EDITABLE,
    HOME_ENV,
    KEY_HEADER,
    MIRROR,
    RUNNING,
    Server,
    Studio,
    _already_open,
    _ask,
    _first_words,
    _fresh,
    _replace,
    _shared,
    build_spec,
    serve,
)  # fmt: skip
from splitclip.demo import CAM_BOX
from splitclip.errors import Conflict, SplitclipError
from splitclip.media import ffmpeg, probe
from splitclip.skill import install_skill, skill_text
from splitclip.spec import FASTEST, TITLE_SECONDS, parse_spec

PROJECT = {
    "id": "p",
    "video": "v.mp4",
    "layout": "fit",
    "cues": [
        {"start": 9.0, "end": 11.0, "text": "hello", "translation": "你好", "emphasis": "gold"},
        {"start": 10.9, "end": 12.0, "text": "again", "translation": ""},
        {"start": 40.0, "end": 41.0, "text": "outside", "translation": ""},
        {"start": 13.0, "end": 14.0, "text": " ", "translation": ""},
    ],
    "segments": [{"start": 10.0, "end": 15.0}, {"start": 0.0, "end": 9.5}],
}


def test_subtitles_follow_their_segment():
    spec = parse_spec(build_spec(PROJECT))
    assert [[(s.start, s.end, s.text) for s in shot.subs] for shot in spec.shots] == [
        [(0.0, 0.9, "hello"), (0.9, 2.0, "again")],  # the later line takes over
        [(9.0, 9.5, "hello")],
    ]
    assert spec.shots[0].subs[0].emphasis == "gold"


def test_a_line_inside_another_is_not_lost():
    cues = [{"start": 0.0, "end": 5.0, "text": "long"}, {"start": 1.0, "end": 3.0, "text": "inside"}]
    spec = parse_spec(build_spec(PROJECT | {"cues": cues, "segments": [{"start": 0, "end": 5}]}))
    assert [(s.start, s.end, s.text) for s in spec.shots[0].subs] == [(0, 1, "long"), (1, 3, "inside")]


def test_a_line_goes_on_where_only_the_boxes_change():
    cues = [{"start": 1.0, "end": 5.2, "text": "over it"}, {"start": 6.0, "end": 7.0, "text": "next"}]
    parts = [{"start": 0.0, "end": 5.0}, {"start": 5.0, "end": 8.0, "layout": "split"}]

    def lines(*parts):
        project = PROJECT | {"cam_crop": [0, 0, 64, 64], "scr_crop": [9, 9, 64, 64], "cues": cues, "segments": parts}
        return [[(s.start, s.end, s.text) for s in shot.subs] for shot in parse_spec(build_spec(project)).shots]

    assert lines(*parts) == [[(1, 5, "over it")], [(0, 0.2, "over it"), (1, 2, "next")]]
    assert lines(parts[0], parts[1] | {"start": 5.01}) == [[(1, 5, "over it")], [(0.99, 1.99, "next")]]  # a flash
    # The boxes change a few frames after the start: the first picture of the clip has its words already.
    assert lines({"start": 0.85, "end": 0.95}, {"start": 0.95, "end": 5}) == [
        [(0, 0.1, "over it")],
        [(0, 4.05, "over it")],
    ]


def test_translation_can_be_the_main_line():
    spec = parse_spec(build_spec(PROJECT | {"swap": True}))
    first, second = spec.shots[0].subs
    assert (first.text, first.translation) == ("你好", "hello")
    assert (second.text, second.translation) == ("again", "")


def test_one_language_can_be_left_out():
    for swap, words in ((True, ["你好", "again"]), (False, ["hello", "again"])):
        spec = parse_spec(build_spec(PROJECT | {"swap": swap, "single": True}))
        assert [(s.text, s.translation) for s in spec.shots[0].subs] == [(w, "") for w in words]


def test_the_cover_shows_the_first_words():
    spec = parse_spec(build_spec(PROJECT | {"segments": [{"start": 20, "end": 25}, {"start": 8, "end": 15}]}))
    assert _first_words(spec) == 6.95  # halfway through the line on screen from 6 to 7.9
    assert _first_words(parse_spec(build_spec(PROJECT | {"cues": []}))) is None


def test_a_cover_outside_a_shorter_clip_is_forgotten():
    assert build_spec(PROJECT | {"cover_at": 9.0})["cover_at"] == 9.0
    assert "cover_at" not in build_spec(PROJECT | {"cover_at": 9.5 + 5})
    assert build_spec(PROJECT | {"cover_at": 9.5 + 4.99})["cover_at"] < 9.5 + 4.9  # the last picture comes before


def test_a_chosen_cover_follows_its_picture():
    two = [{"start": 20, "end": 25}, {"start": 8, "end": 15}]
    chosen = PROJECT | {"segments": two, "cover_from": 10.0}
    assert build_spec(chosen)["cover_at"] == 7.0
    assert build_spec(chosen | {"segments": two[::-1]})["cover_at"] == 2.0
    assert "cover_at" not in build_spec(chosen | {"segments": two[:1]})  # another clip gets a cover of its own


def test_words_that_start_at_the_cut_are_in_the_first_picture():
    cue = {"start": 8.2, "end": 10, "text": "hi", "translation": "", "emphasis": "normal"}
    project = PROJECT | {"segments": [{"start": 8, "end": 15}], "cues": [cue]}
    assert build_spec(project)["shots"][0]["subs"][0]["start"] == 0
    late = project | {"cues": [cue | {"start": 8.5}]}
    assert build_spec(late)["shots"][0]["subs"][0]["start"] == 0.5


def test_a_part_that_runs_faster():
    parts = [{"start": 8, "end": 10.5}, {"start": 10.5, "end": 38.5, "speed": 14}, {"start": 38.5, "end": 42}]
    project = PROJECT | {"segments": parts}
    data = build_spec(project)
    spec = parse_spec(data)
    assert [shot.get("speed") for shot in data["shots"]] == [None, 14, None]
    assert [shot.duration for shot in spec.shots] == [2.5, 2, 3.5]
    # "again" is only said in the fast part. "hello" ends at the cut, and does not go on behind it.
    assert [[s.text for s in shot.subs] for shot in spec.shots] == [["hello"], [], ["outside"]]
    assert build_spec(project | {"cover_from": 24.5})["cover_at"] == 3.5
    assert build_spec(project | {"cover_from": 40.5})["cover_at"] == 6.5
    assert "max_duration" not in build_spec(PROJECT | {"segments": [{"start": 0, "end": 900, "speed": 30}]})
    assert build_spec(PROJECT | {"segments": [parts[0] | {"speed": 1}]}) == build_spec(
        PROJECT | {"segments": parts[:1]}
    )


def test_big_words_music_and_hidden_boxes_are_left_out_by_default():
    plain = build_spec(PROJECT)
    assert not {"title", "music", "hide"} & set(plain)
    assert build_spec(PROJECT | {"bigwords": " ", "music": None, "hide": []}) == plain
    more = {
        "bigwords": "大字\n两行 ",
        "music": {"file": "music-0.mp3", "name": "Song", "seconds": 9},
        "hide": [[0, 0, 99, 99]],
    }
    spec = parse_spec(build_spec(PROJECT | more), Path("/p"))
    assert (spec.title, spec.music.src, spec.music.level) == ("大字\n两行", Path("/p/music-0.mp3"), "soft")
    assert all(shot.hide == ((0, 0, 99, 99),) for shot in spec.shots)


def test_the_page_says_everything_in_both_languages():
    page = files("splitclip").joinpath("editor.html").read_text(encoding="utf-8")
    table = page[page.index("const T={") : page.index("const PLATFORM")]
    en, zh = re.sub(r"`[^`]*`|'[^']*'", "''", table).split("zh:{")
    keys = [set(re.findall(r"[{,\n](\w+):", part)) for part in ("{" + en.split("en:{")[1], "{" + zh)]
    assert keys[0] == keys[1] and len(keys[0]) > 100
    assert set(re.findall(r'data-t="(\w+)"', page)) | set(re.findall(r"\bt\('(\w+)'\)", page)) <= keys[0]


def test_the_page_saves_what_the_program_knows():
    page = files("splitclip").joinpath("editor.html").read_text(encoding="utf-8")
    [fields] = re.findall(r"^const FIELDS=(\[.+?\])", page, re.M)
    fields = set(json.loads(fields.replace("'", '"')))
    assert {"bigwords", "music", "hide"} <= fields - set(ASIDE) and fields <= set(EDITABLE)
    [speeds] = re.findall(r"^const SPEEDS=(\[.+?\])", page, re.M)
    [seconds] = re.findall(r"^const BIGFOR=(\d+)", page, re.M)
    assert max(json.loads(speeds)) == FASTEST and int(seconds) == TITLE_SECONDS


def test_a_missing_speech_model_is_noticed(monkeypatch, tmp_path):
    monkeypatch.delenv(speech.MODEL_ENV, raising=False)
    assert not speech.ready("no-such-model") and not speech.ready(str(tmp_path / "model.bin"))
    (tmp_path / "model.bin").touch()
    assert speech.ready(str(tmp_path / "model.bin")) and speech.ready(str(tmp_path))


def test_a_program_that_cannot_start_says_why(monkeypatch, tmp_path):
    refused = OSError("[WinError 4551] An Application Control policy has blocked this file")

    def refuse(*_, **__):
        raise refused

    monkeypatch.setattr(media.subprocess, "Popen", refuse)
    with pytest.raises(SplitclipError, match="^Windows blocked ffmpeg.exe: "):
        media.run(["C:/ffmpeg.exe" if os.name == "nt" else "/x/ffmpeg.exe", "-version"])
    refused = OSError("DLL load failed while importing _ext: 应用程序控制策略已阻止此文件。")
    with pytest.raises(SplitclipError, match="^Windows blocked ffmpeg: "):
        media.run(["ffmpeg"])
    refused = FileNotFoundError(2, "No such file or directory")
    with pytest.raises(SplitclipError, match="^Could not start ffmpeg: "):
        media.run(["ffmpeg"])

    monkeypatch.setitem(sys.modules, "ctranslate2", None)  # as if its files were gone
    with pytest.raises(SplitclipError, match="^Could not start the speech engine: "):
        speech._faster_whisper(tmp_path / "a.wav", "small", "auto", print)


@pytest.mark.parametrize(
    ("said", "usable"),
    [
        (b"ffmpeg version 4.4.2-0ubuntu0.22.04.1 Copyright (c)", False),
        (b"ffmpeg version 6.0 Copyright (c)", False),
        (b"ffprobe version n7.1 Copyright (c)", True),
        (b"ffmpeg version N-117-g0123456789 Copyright (c)", True),
        (None, False),
    ],
)
def test_an_ffmpeg_that_is_too_old_is_left_alone(monkeypatch, said, usable):
    def run(cmd, **k):
        if said is None:
            raise OSError("Library not loaded")
        return media.subprocess.CompletedProcess(cmd, 0, said, b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    assert media._usable.__wrapped__("/usr/bin/ffmpeg") is usable


def test_the_windows_app_brings_its_own_tools(monkeypatch):
    monkeypatch.setattr(media.shutil, "which", lambda name, path=None: None if path else f"/system/{name}")
    monkeypatch.setattr(media, "_usable", lambda path: True)
    assert media.find_ffmpeg() == "/system/ffmpeg"
    assert media.downloader() == ["/system/yt-dlp"]
    monkeypatch.setenv(media.APP_ENV, "1")
    imageio_ffmpeg = pytest.importorskip("imageio_ffmpeg")
    monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", lambda: "the one in the package")
    assert media.find_ffmpeg() == "the one in the package"
    if there := list(Path(imageio_ffmpeg.__file__).parent.glob("binaries/ffmpeg-*")):

        def refuse():
            raise RuntimeError("No ffmpeg exe could be found")

        monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", refuse)
        assert media.find_ffmpeg() == str(there[0])  # so that running it tells why it doesn't start
    monkeypatch.setattr(media.shutil, "which", lambda name, path=None: None)
    monkeypatch.setattr(media.importlib.util, "find_spec", lambda name: name == "yt_dlp")
    assert media.downloader() == [sys.executable, "-m", "yt_dlp"]


def test_long_clips_are_allowed_in_the_editor():
    parse_spec(build_spec(PROJECT | {"segments": [{"start": 0, "end": 200.5}]}))


class Client:
    def __init__(self, server):
        self.server, self.base = server, f"http://{server.hosts[0]}"

    def __call__(self, path, body=None, method=None, **headers):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data, {KEY_HEADER: self.server.token} | headers, method=method
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), response.headers

    def json(self, path, body=None):
        return json.loads(self(path, body)[1])

    def fails(self, path, body=None, method=None, **headers):
        with pytest.raises(urllib.error.HTTPError) as e:
            self(path, body, method, **headers)
        with e.value as response:
            return response.code

    def finish(self, job):
        for _ in range(600):
            state = self.json(f"/api/job/{job}")
            if state["state"] != "running":
                assert state["state"] == "done", state["error"]
                return state["result"]
            time.sleep(0.1)
        raise AssertionError("job did not finish")


@pytest.fixture
def client(tmp_path):
    server = Server(tmp_path / "home")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Client(server)
    server.shutdown()
    server.server_close()


def test_only_the_page_itself_gets_in(client):
    for key in ("", "wrong"):
        assert client.fails("/api/state", **{KEY_HEADER: key}) == 403
        assert client.fails(f"/media/x/source?key={key}", **{KEY_HEADER: key}) == 403
    assert client.fails(f"/api/state?key={client.server.token}", **{KEY_HEADER: ""}) == 403
    assert (
        client.fails(f"/media/x/source?key={client.server.token}", **{KEY_HEADER: ""}) == 400
    )  # let in, no such project
    assert client.fails("/api/state", Host="evil.example") == 403
    assert client.fails("/api/open", {"demo": True}, Origin="https://evil.example") == 403
    status, page, headers = client("/", **{KEY_HEADER: ""})
    assert status == 200 and b"splitclip" in page and client.server.token.encode() not in page
    assert "Set-Cookie" not in headers and "default-src 'none'" in headers["Content-Security-Policy"]


def test_paths_stay_inside_the_project_folder(client):
    for path in ("/api/project/..", "/api/project/%2e%2e%2fx", "/media/../source", "/media/x/out/..%2f..%2fsecret"):
        assert client.fails(path) in (400, 404)
    with pytest.raises(SplitclipError):
        client.server.studio.folder("../home")


@pytest.mark.ffmpeg
def test_upload_edit_and_export(client, demo_dir):
    video = (demo_dir / "demo-source.mp4").read_bytes()
    project = json.loads(client("/api/upload?name=my%20talk.mp4", video, "PUT")[1])
    pid = project["id"]
    assert (pid, project["width"], project["layout"]) == ("my-talk", 1920, "fit")
    assert client.fails("/api/upload?name=bad.mp4", b"not a video", "PUT") == 400
    assert [p["id"] for p in client.json("/api/state")["projects"]] == [pid]

    status, part, headers = client(f"/media/{pid}/source", Range="bytes=10-19")
    assert (status, part) == (206, video[10:20])
    assert headers["Content-Range"] == f"bytes 10-19/{len(video)}"
    assert client.fails(f"/media/{pid}/source", Range=f"bytes={len(video)}-") == 416

    cues = client.json(f"/api/project/{pid}/srt", {"text": "1\n00:00:01,000 --> 00:00:02,000\nhi\n你好\n"})["cues"]
    edits = {
        "cues": cues,
        "segments": [{"start": 0.5, "end": 3}],
        "formats": ["9:16", "bilibili"],
        "video": "/etc/passwd",
    }
    client.json(f"/api/project/{pid}/save", edits)
    saved = client.json(f"/api/project/{pid}")
    stale = {"base": saved["revs"] | {"cues": 0}}
    assert client.fails(f"/api/project/{pid}/export", stale) == 409  # a tab that shows older words
    assert saved["cues"][0]["translation"] == "你好"
    assert saved["video"].endswith("source.mp4")  # the page can't point a project at another file

    client.json(f"/api/project/{pid}/export", {"base": saved["revs"]})
    assert client.json(f"/api/job/{pid}")["kind"] == "export"
    outputs = client.finish(pid)
    # The files are out of date after a change, and up to date again when it is undone.
    assert client.json(f"/api/project/{pid}")["fresh"]
    assert not client.json(f"/api/project/{pid}/save", {"segments": [{"start": 0.6, "end": 3}]})["fresh"]
    assert client.json(f"/api/project/{pid}/save", {"segments": edits["segments"]})["fresh"]
    studio = client.server.studio
    old = studio.load(pid)
    for key in ("made", "clips", "clip"):  # a project from before 0.4
        del old[key]
    studio.save(old)
    assert client.json(f"/api/project/{pid}")["fresh"]
    assert not client.json(f"/api/project/{pid}/save", {"size": "huge"})["fresh"]
    assert [(o["ratio"], o["problems"]) for o in outputs] == [("9:16", []), ("16:9", [])]
    folder = client.server.studio.folder(pid) / "out"
    assert probe(folder / outputs[1]["video"]).width == 1920
    assert client(f"/media/{pid}/out/{outputs[0]['srt']}?download=%E8%A7%86.srt")[2]["Content-Disposition"] == (
        "attachment; filename*=UTF-8''%E8%A7%86.srt"
    )
    client.json(f"/api/project/{pid}/delete", {})
    assert not folder.exists() and client.json("/api/state")["projects"] == []


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A project of 200 seconds, and a stand-in for ffmpeg that writes down what it was asked for."""

    def write(spec, out, log, ratio, name):
        out.mkdir(parents=True, exist_ok=True)
        made = {"video": out / f"{name}.mp4", "srt": out / f"{name}.srt", "cover": out / f"{name}.jpg"}
        for file in made.values():
            file.write_text(f"{spec.shots[0].start:g}", encoding="utf-8")
        return SimpleNamespace(**made, duration=spec.duration)

    monkeypatch.setattr("splitclip.app.render", write)
    monkeypatch.setattr("splitclip.app.render_clean", lambda *a: [write(*a).video])
    monkeypatch.setattr("splitclip.app.audit", lambda *_, **__: SimpleNamespace(problems=["subtitle file has no cues"]))
    studio = Studio(tmp_path)
    (tmp_path / "talk").mkdir()
    video = {"width": 1920, "height": 1080, "duration": 200.0, "has_audio": True}
    more = {"id": "talk", "formats": ["9:16"], "outputs": [], "segments": [{"start": 10.0, "end": 40.0}]}
    studio.save(PROJECT | video | more)
    return studio


def make(studio, job="export", **changes):
    studio.update("talk", changes)
    getattr(studio, job)("talk")
    return finished(studio)


def finished(studio):
    while studio.job("talk")["state"] == "running":
        time.sleep(0.01)
    assert studio.job("talk")["state"] == "done", studio.job("talk")["error"]
    return studio.load("talk")


def test_every_moment_of_a_video_keeps_its_finished_clip(studio):
    out = studio.root / "talk" / "out"
    second = {"segments": [{"start": 100.0, "end": 130.0}], "idea": 1, "title": "B", "title_for": [100, 130]}
    first = {"segments": [{"start": 10.0, "end": 40.0}], "idea": 0, "title": "A", "title_for": [10, 40]}
    make(studio, **first)
    make(studio, "clean")
    chosen = studio.update("talk", second)
    assert (chosen["outputs"], chosen["clip"], _fresh(chosen)) == ([], 0, True)  # nothing was made from this one yet
    with pytest.raises(SplitclipError, match="not been made"):
        studio.clean("talk")
    both = make(studio)
    assert [(c["n"], c["idea"], c["title"], c["outputs"][0]["video"]) for c in both["clips"]] == [
        (1, 0, "A", "talk-9x16.mp4"),
        (2, 1, "B", "talk-2-9x16.mp4"),
    ]
    make(studio, "clean")
    words = {f.relative_to(out).as_posix(): f.read_text(encoding="utf-8") for f in out.rglob("*.mp4")}
    assert words == {
        "talk-9x16.mp4": "10", "talk-2-9x16.mp4": "100",
        "clean/talk-9x16.mp4": "10", "clean-2/talk-2-9x16.mp4": "100",
    }  # fmt: skip

    # Back at the first one, its clip is there as it was. With other ends it is the same clip in a new version.
    back = studio.update("talk", first)
    assert (back["outputs"][0]["video"], back["takes"], _fresh(back)) == ("talk-9x16.mp4", 1, True)
    longer = studio.update("talk", {"segments": [{"start": 8.0, "end": 50.0}]})
    assert longer["clip"] == 1 and not _fresh(longer)
    again = make(studio)
    assert [(c["n"], c["takes"], c["parts"][0]["start"]) for c in again["clips"]] == [(1, 2, 8.0), (2, 1, 100.0)]
    assert (out / "talk-9x16.mp4").read_text() == "8" and (out / "talk-2-9x16.mp4").read_text() == "100"
    assert not (out / "clean").exists() and (out / "clean-2").exists()  # only what was made from the old version

    # Two suggestions that share most of their time are still two clips.
    assert studio.update("talk", {"segments": [{"start": 20.0, "end": 60.0}], "idea": 2})["clip"] == 0


def test_only_a_small_change_replaces_a_finished_clip(studio):
    def choose(*parts):
        return studio.update("talk", {"segments": [{"start": float(a), "end": float(b)} for a, b in parts]})["clip"]

    # Two clips, one part with both of them, a highlight out of the first, and that first one with another moment.
    for parts in ([(10, 40)], [(45, 70)], [(10, 70)], [(18, 28)], [(10, 40), (100, 125)]):
        assert choose(*parts) == 0
        make(studio)
    # All are still there, and with slightly other ends it is the nearest one that gets a new version.
    assert [choose((12, 40)), choose((44, 70)), choose((10, 68)), choose((18, 27))] == [1, 2, 3, 4]
    assert choose((20, 50)) == 0 and choose((10, 55)) == 3


def test_a_clip_that_is_done_while_another_moment_is_chosen(studio, monkeypatch):
    go = threading.Event()
    render = sys.modules["splitclip.app"].render
    monkeypatch.setattr("splitclip.app.render", lambda *a: go.wait(5) and render(*a))
    studio.export("talk")
    studio.update("talk", {"segments": [{"start": 100.0, "end": 130.0}]})
    go.set()
    now = finished(studio)
    assert now["outputs"] == [] and [c["n"] for c in now["clips"]] == [1]  # kept, but not shown as made from this one


def test_suggestions_do_not_make_a_clip_old(studio):
    assert _fresh(make(studio))
    ideas = [{"title": "A", "why": "B", "parts": [{"start": 60.0, "end": 90.0}]}]
    saved = studio.update("talk", {"ideas": ideas, "title": "C"}, by="one")
    assert _fresh(saved) and saved["ideas"] == ideas and len(saved["outputs"]) == 1
    with pytest.raises(Conflict):  # another tab does not know them yet
        studio.update("talk", {"ideas": []}, base={"ideas": 0}, by="two")


def test_a_project_from_before_there_were_several_clips(studio):
    old = make(studio)
    for key in ("clips", "clip"):
        del old[key]
    studio.save(old)
    assert _fresh(studio.load("talk")) and len(studio.load("talk")["clips"]) == 1
    studio.update("talk", {"segments": [{"start": 100.0, "end": 130.0}]})
    assert [c["outputs"][0]["video"] for c in make(studio)["clips"]] == ["talk-9x16.mp4", "talk-2-9x16.mp4"]
    # Another part was already chosen in the older version: the finished clip is not made from that.
    studio.save(old | {"segments": [{"start": 60.0, "end": 90.0}]})
    assert (studio.load("talk")["clip"], studio.load("talk")["outputs"]) == (0, [])
    assert [c["parts"][0]["start"] for c in make(studio)["clips"]] == [10.0, 60.0]


def test_each_clip_keeps_the_cover_that_was_chosen_for_it(studio, monkeypatch):
    monkeypatch.setattr("splitclip.app.save_cover", lambda *_: None)
    first, second = ({"segments": [{"start": s, "end": s + 30}], "idea": n} for n, s in enumerate((10.0, 25.0)))

    def cover_of(name):
        return json.loads((studio.root / "talk" / f"{name}.json").read_text(encoding="utf-8")).get("cover_at")

    make(studio, **first)
    studio.cover("talk", 20.0)
    make(studio, **second)
    assert cover_of("spec-2") != 5.0  # that moment is in both clips, but it was chosen for the other one
    studio.cover("talk", 7.0)
    make(studio, **first, size="huge")
    make(studio, **second)
    assert (cover_of("spec"), cover_of("spec-2")) == (20.0, 7.0)
    # A project from 0.6 has one clip, and its cover belongs to that.
    old = studio.update("talk", first)
    for key in ("clips", "clip"):
        del old[key]
    studio.save(old)
    studio.update("talk", second | {"idea": None})
    make(studio, **first | {"idea": None})
    assert cover_of("spec") == 20.0


def test_a_finished_clip_can_be_deleted(studio):
    out, first, second = studio.root / "talk" / "out", {"start": 10.0, "end": 40.0}, {"start": 100.0, "end": 130.0}
    for part in (first, second):
        make(studio, segments=[part])
        make(studio, "clean")
    make(studio, segments=[first], formats=["9:16", "3:4"])
    make(studio, formats=["9:16"])  # the file in the other shape is still there
    assert [c["n"] for c in studio.discard("talk", 2)] == [1]
    assert not [f for f in studio.root.rglob("*-2*")] and studio.load("talk")["clip"] == 1
    assert studio.discard("talk", 1) == [] and not list(out.rglob("*")) and not list(studio.root.glob("*/spec*"))
    assert (studio.load("talk")["outputs"], studio.load("talk")["clip"]) == ([], 0)
    assert make(studio)["clips"][0]["n"] == 1


def test_how_much_two_choices_share():
    def share(a, b):
        return _shared(*([{"start": s, "end": e} for s, e in parts] for parts in (a, b)))

    assert share([(0, 10)], [(10, 20)]) == 0
    assert share([(0, 10)], [(2, 4)]) == 0.2  # one inside the other
    assert share([(0, 10), (20, 30)], [(5, 25)]) == 0.5
    talk = [{"start": 0, "end": 10}, {"start": 70, "end": 80}]
    wait = {"start": 10, "end": 70, "speed": 20}  # it takes 3 seconds of the clip, so this is still the same one
    assert _shared(talk, [talk[0], wait, talk[1]]) == _shared([talk[0], wait, talk[1]], talk) == pytest.approx(20 / 23)
    assert _shared([wait], [wait]) == 1


@pytest.fixture
def song(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=f=330:d=2", tmp_path / "song.wav")
    return (tmp_path / "song.wav").read_bytes()


@pytest.mark.ffmpeg
def test_a_clip_with_everything(client, demo_dir, song):
    pid = json.loads(client("/api/upload?name=talk.mp4", (demo_dir / "demo-source.mp4").read_bytes(), "PUT")[1])["id"]
    music = json.loads(client(f"/api/music?project={pid}&name=My%20Song.WAV", song, "PUT")[1])
    assert music == music | {"name": "My Song.WAV", "seconds": 2.0, "start": 0, "level": "soft"}
    assert client(f"/media/{pid}/music/{music['file']}?key={client.server.token}")[1] == song
    assert json.loads(client(f"/api/music?project={pid}&name=a.wav", song, "PUT")[1])["file"] == music["file"]
    parts = [{"start": 0.5, "end": 2.0}, {"start": 2.0, "end": 8.0, "speed": 3}, {"start": 8.0, "end": 9.0}]
    edits = {"segments": parts, "bigwords": "大字", "music": music, "hide": [[485, 130, 600, 400]], "by": "a"}
    saved = client.json(f"/api/project/{pid}/save", edits)
    assert saved["revs"]["music"] == saved["revs"]["bigwords"] == saved["revs"]["hide"] == 1
    client.json(f"/api/project/{pid}/export", {"base": saved["revs"]})
    [made] = client.finish(pid)
    assert made["duration"] == 4.5 and made["problems"] == []
    project, folder = client.json(f"/api/project/{pid}"), client.server.studio.folder(pid)
    assert project["fresh"] and project["clips"][0]["parts"] == parts
    client.json(f"/api/project/{pid}/cover", {"at": 3.0})
    assert client.json(f"/api/project/{pid}")["clips"][0]["cover_from"] == 6.5  # 1.5 s into the part that runs faster
    (folder / "source.mp4").rename(folder / "away.mp4")  # another cover needs only the finished clip
    client.json(f"/api/project/{pid}/cover", {"at": 4.3})  # the big words have left the screen by then
    (folder / "away.mp4").rename(folder / "source.mp4")
    client.json(f"/api/project/{pid}/clean", {})
    assert client.finish(pid) == [f"{pid}-9x16.clean.mp4"]
    report = client.json("/api/report", {"project": pid})["text"]
    assert "with 1 faster parts, 1 hidden boxes, big words, music" in report and "Song" not in report
    for change in ({"bigwords": "别的"}, {"music": None}, {"music": music | {"level": "normal"}}, {"hide": []}):
        assert not client.json(f"/api/project/{pid}/save", change)["fresh"]
        back = {k: edits[k] for k in change}
        assert client.json(f"/api/project/{pid}/save", back)["fresh"]
    client.json(f"/api/project/{pid}/save", {"music": None})  # the file stays for a while, so this can be undone
    assert client.json(f"/api/project/{pid}/save", {"music": music})["fresh"] and (folder / music["file"]).is_file()


@pytest.mark.ffmpeg
def test_music_stays_inside_its_project(client, talk, song, tmp_path):
    folder = client.server.studio.folder("talk")
    (folder / "music-000000000000.mp3").write_bytes(b"old")
    (folder / "music-111111111111.mp3").write_bytes(b"replaced a minute ago")
    (folder / "music-222222222222.mp3").write_bytes(b"of the clip that was finished before this one")
    (folder / "new-music1").mkdir()  # an upload that the computer did not survive
    for name in ("music-000000000000.mp3", "music-222222222222.mp3", "new-music1"):
        os.utime(folder / name, (1, 1))
    client.json(f"{talk}/save", {"ideas": [{"title": "a", "look": {"music": {"file": "music-222222222222.mp3"}}}]})
    put = "/api/music?project=talk&name=..%2F..%2Fa.b%2Fsong.w%2Fav"
    kept = json.loads(client(put, song, "PUT")[1])["file"]
    assert {f.name for f in folder.glob("*music*")} == {"music-111111111111.mp3", "music-222222222222.mp3", kept}
    (folder / kept).write_bytes(song[:99])  # the disk was full the first time
    client(put, song, "PUT")
    assert (folder / kept).read_bytes() == song
    assert client.fails("/api/music?project=talk&name=a.mp3", b"no music at all", "PUT") == 400
    assert client.fails("/api/music?project=nobody&name=a.mp3", song, "PUT") == 400
    assert not list(folder.glob("new-music*"))
    for name in ("project.json", "..%2Ftalk%2Fproject.json", "music-1.mp3"):
        assert client.fails(f"/media/talk/music/{name}") in (400, 404)
        assert client.fails(f"{talk}/save", {"music": {"file": name, "name": "a"}}) == 400
    assert client.fails(f"{talk}/save", {"music": {"file": "/etc/passwd", "name": "a"}}) == 400
    assert client.fails(f"/media/talk/music/{kept}", **{KEY_HEADER: ""}) == 403


@pytest.mark.ffmpeg
def test_a_clip_can_go_to_another_editor(client, demo_dir, monkeypatch):
    pid = json.loads(client("/api/upload?name=talk.mp4", (demo_dir / "demo-source.mp4").read_bytes(), "PUT")[1])["id"]
    lines = "1\n00:00:01,000 --> 00:00:02,000\nhi\n你好\n"
    edits = client.json(f"/api/project/{pid}/srt", {"text": lines}) | {"segments": [{"start": 0.5, "end": 3}]}
    saved = client.json(f"/api/project/{pid}/save", edits)
    client.json(f"/api/project/{pid}/export", {"base": saved["revs"]})
    client.finish(pid)
    client.json(f"/api/project/{pid}/clean", {})
    files = client.finish(pid)
    folder = client.server.studio.folder(pid) / "out" / "clean"
    assert files == sorted(p.name for p in folder.iterdir()) and len(files) == 3
    assert client.json(f"/api/project/{pid}")["fresh"]

    # An attempt that failed changes nothing about the clip that is there.
    spec = client.server.studio.folder(pid) / "spec.json"
    before = spec.read_bytes()
    revs = client.json(f"/api/project/{pid}/save", {"segments": [{"start": 0.5, "end": 3.5}]})["revs"]

    def fail(*_):
        raise SplitclipError("no")

    with monkeypatch.context() as m:
        m.setattr("splitclip.app.render", fail)
        client.json(f"/api/project/{pid}/export", {"base": revs})
        with pytest.raises(AssertionError, match="no"):
            client.finish(pid)
    assert spec.read_bytes() == before and folder.exists()
    client.json(f"/api/project/{pid}/export", {"base": revs})
    client.finish(pid)
    assert spec.read_bytes() != before
    assert not folder.exists()  # it showed the clip that was just replaced


def test_a_report_keeps_names_and_links_out(client, tmp_path):
    def report(**about):
        return client.json("/api/report", about)["text"]

    assert "Last error" not in report()
    assert client.fails("/api/upload?name=my%20secret.mp4", b"not a video", "PUT") == 400
    text = report()
    assert "Last error" in text and ("Invalid data" in text or "No video stream" in text)  # with and without ffprobe
    assert "secret" not in text and str(tmp_path) not in text
    assert client.fails("/api/project/anna-s-secret") == 400
    assert report(project="anna-s-secret").splitlines()[-1] == "project: No project called [video]"
    assert "On screen: 找不到视频：[video]" in report(seen=["找不到视频：/x/Anna's secret.mp4"])

    home = tmp_path / "home"
    for trouble, left in (
        ("ERROR: [generic] SECRET?token=secret: Unable to download", "ERROR: [generic] [video]: Unable to download"),
        ("WARNING: [youtube] SECRET: This is old", "WARNING: [youtube] [video]: This is old"),
        ("ERROR: [generic] Unable to open it: HTTP 403", "ERROR: [generic] Unable to open it: HTTP 403"),
        ("See https://me:secret@example.com/watch?v=secret for more", "See https://example.com/… for more"),
        (r"C:\Users\secret\clips\a.json: Permission denied", r"C:\Users\…\clips\a.json: Permission denied"),
        ("Error opening /Volumes/My Disk/Anna's secret.mov", "Error opening [file].mov"),
        (f"Can't open {home / 'secret' / 'project.json'}", f"Can't open {Path('[projects]', '…', 'project.json')}"),
        ("Subtitle is too long to read on screen, split it up: 'my secret'...", None),
        ("- spec: `title` does not fit in 3 rows, make it shorter: 'my secret'...", None),
        ("This text needs the FriBidi library to be drawn correctly: 'secret'. Install it", None),
        ("No font here can draw 'secret'. Set a font", None),
    ):
        client.server.studio.note(trouble)
        last = report().splitlines()[-1]
        assert "secret" not in last.lower() and left in (last, None), last


@pytest.mark.ffmpeg
def test_a_report_knows_every_project(client, tmp_path):
    video = tmp_path / "Anna's plan B.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=2", video)
    project = client.json("/api/open", {"path": str(video)})
    client.server.studio.note(f"shots[0]: ends at 4.9s but {video.name} is 2.00s long, see {project['id']}")
    for about in ({}, {"project": project["id"]}):
        text = client.json("/api/report", about)["text"]
        assert text.endswith("shots[0]: ends at 4.9s but [video] is 2.00s long, see [project]")
        assert ("320x180" in text) == bool(about)


@pytest.fixture
def silent(client, tmp_path):
    video = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=10:d=4", "-f", "lavfi", "-i", "sine=d=4", "-shortest", video)
    return client.json("/api/open", {"path": str(video)})["id"]


@pytest.mark.ffmpeg
def test_a_silent_video_is_not_called_quiet_and_can_get_another_cover(client, tmp_path):
    video = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=4", video)
    pid = client.json("/api/open", {"path": str(video)})["id"]
    client.json(f"/api/project/{pid}/save", {"cues": [CUE], "formats": ["1:1"], "size": "huge"})
    client.json(f"/api/project/{pid}/export", {})
    (done,) = client.finish(pid)
    assert done["problems"] == []
    cover = client.server.studio.folder(pid) / "out" / done["cover"]
    first = cover.read_bytes()
    client.json(f"/api/project/{pid}/cover", {"at": 3.0})
    assert cover.read_bytes() != first and client.json(f"/api/project/{pid}")["cover_from"] == 3.0
    client.json(f"/api/project/{pid}/cover", {"at": 99})  # past the end: the last picture


CUE = {"start": 0, "end": 1, "text": "mine", "translation": "", "emphasis": "normal"}


@pytest.mark.ffmpeg
def test_two_tabs_cannot_undo_each_other(client, silent):
    save = f"/api/project/{silent}/save"
    revs = client.json(save, {"base": {}, "cues": [CUE]})["revs"]
    assert client.fails(save, {"base": {}, "cues": []}) == 409  # a tab that never saw the first change
    client.json(save, {"base": {}, "layout": "split"})  # other fields are no conflict
    client.json(save, {"base": revs, "cues": [CUE, CUE | {"start": 2, "end": 3}]})
    assert len(client.json(f"/api/project/{silent}")["cues"]) == 2


@pytest.mark.ffmpeg
def test_one_page_cannot_clash_with_itself(client, silent):
    save = f"/api/project/{silent}/save"
    client.json(save, {"by": "a", "base": {}, "cues": [CUE]})
    client.json(save, {"by": "a", "base": {}, "cues": []})  # its first answer got lost on the way
    assert client.fails(save, {"by": "b", "base": {}, "cues": [CUE]}) == 409
    revs = client.json(f"/api/project/{silent}")["revs"]
    client.json(save, {"by": "b", "base": revs, "cues": [CUE]})
    assert client.fails(save, {"by": "a", "base": revs, "cues": []}) == 409  # now somebody else was here


@pytest.mark.ffmpeg
def test_a_failed_job_leaves_the_old_files_alone(client, silent, monkeypatch):
    from splitclip import app

    def export(formats, start):
        edits = {"formats": formats, "segments": [{"start": start, "end": start + 1}]}
        client.json(f"/api/project/{silent}/save", edits)
        client.json(f"/api/project/{silent}/export", {})

    export(["16:9", "9:16"], 0)
    client.finish(silent)
    folder = client.server.studio.folder(silent)
    before = {f: f.read_bytes() for f in (folder / "out").iterdir()}
    real = app.render

    def render(spec, out, log, ratio, name):
        if ratio == "9:16":
            raise SplitclipError("no space left")
        return real(spec, out, log, ratio, name)

    monkeypatch.setattr(app, "render", render)
    export(["16:9", "9:16"], 0.5)
    while client.json(f"/api/job/{silent}")["state"] == "running":
        time.sleep(0.1)
    assert client.json(f"/api/job/{silent}")["error"] == "no space left"
    assert before and before == {f: f.read_bytes() for f in (folder / "out").iterdir()}
    assert not list(folder.glob("out.new*"))


class Listener:
    """Stands in for speech.transcribe: says one line a second, and waits before each piece."""

    def __init__(self, *pieces):
        self.pieces, self.asked, self.go = pieces, [], threading.Semaphore(0)

    def __call__(self, video, language="auto", log=print, start=0.0, end=None, on_cues=None, endpoint=""):
        self.asked.append((start, end, endpoint))
        cues = []
        for until in (*(p for p in self.pieces if start < p < (end or 1e9)), end or 100.0):
            while not self.go.acquire(timeout=0.02):
                media.check_cancelled()
            at = cues[-1].end if cues else start
            while at < min(until, 100.0):
                cues.append(srt.Cue(at, min(at + 1, until), (f"line {at:g}",)))
                at += 1
            on_cues(list(cues), until)
            log(f"listening {100 * (until - start) / ((end or 100.0) - start):.0f}%")
        return cues


@pytest.fixture
def listener(monkeypatch):
    listener = Listener(10.0, 20.0)
    monkeypatch.setattr("splitclip.speech.transcribe", listener)
    return listener


@pytest.fixture
def talk(client):
    """A project with 100 seconds to listen to. The video itself is never opened."""
    folder = client.server.studio.new_folder("talk")
    segments = [{"start": 40.0, "end": 44.0}]
    client.server.studio.save({"id": "talk", "name": "t", "video": str(folder / "v.mp4"), "duration": 100.0,
                               "cues": [], "segments": segments, "formats": ["9:16"], "has_audio": True})  # fmt: skip
    return "/api/project/talk"


def until(what):
    for _ in range(200):
        if value := what():
            return value
        time.sleep(0.02)
    raise AssertionError("it never happened")


def test_lines_come_while_listening_and_stay_after_a_stop(client, talk, listener):
    run = client.json(f"{talk}/transcribe", {"by": "a"})["run"]
    assert client.json("/api/job/talk?seen=0")["rows"] == []
    listener.go.release()
    rows = until(lambda: client.json("/api/job/talk?seen=0")["rows"])
    assert [r["text"] for r in rows] == [f"line {i}" for i in range(10)]
    assert len(client.json("/api/job/talk?seen=7")["rows"]) == 3 and client.json("/api/job/talk")["rows"] == []
    saved = client.json(talk)
    assert (len(saved["cues"]), saved["heard"], saved["seen"]) == (10, [[0.0, 10.0]], {run: 10})

    client.json("/api/job/talk/cancel", {})
    assert until(lambda: client.json("/api/job/talk")["state"] == "cancelled")
    assert len(client.json(talk)["cues"]) == 10
    # The next time it goes on from there.
    client.json(f"{talk}/transcribe", {"by": "a"})
    listener.go.release(9)
    client.finish("talk")
    assert listener.asked == [(0.0, None, ""), (10.0, None, "")]
    saved = client.json(talk)
    assert [c["text"] for c in saved["cues"]] == [f"line {i}" for i in range(100)]
    assert saved["heard"] == [[0.0, 100.0]]
    assert client.fails(f"{talk}/transcribe", {}) == 400  # nothing is left


def test_words_changed_while_listening_are_kept(client, talk, listener):
    run = client.json(f"{talk}/transcribe", {"by": "a"})["run"]
    listener.go.release()
    rows = until(lambda: client.json("/api/job/talk?seen=0")["rows"])
    listener.go.release()
    until(lambda: len(client.json(talk)["cues"]) == 20)
    # This page has seen the first ten lines only. It changed one of them and took another one out.
    mine = [rows[0] | {"text": "mine"}, *rows[2:]]
    client.json(f"{talk}/save", {"by": "a", "base": {}, "cues": mine, "seen": {run: 10}})
    assert client.fails(f"{talk}/save", {"by": "b", "base": {}, "cues": [], "seen": {}}) == 409  # an older tab
    listener.go.release()
    client.finish("talk")
    texts = [c["text"] for c in client.json(talk)["cues"]]
    assert texts == ["mine", *(f"line {i}" for i in range(2, 100))]
    client.json(f"{talk}/save", {"by": "a", "cues": mine, "seen": {run: 100}})
    assert len(client.json(talk)["cues"]) == 9  # a page that knows them all may take lines out


def test_going_back_while_listening_stops_new_lines(client, talk, listener):
    run = client.json(f"{talk}/transcribe", {"by": "a"})["run"]
    listener.go.release()
    until(lambda: client.json(talk)["cues"])
    client.json(f"{talk}/save", {"by": "a", "cues": [CUE], "heard": [], "seen": {run: 1e9}})
    listener.go.release(9)
    client.finish("talk")
    saved = client.json(talk)
    assert (saved["cues"], saved["heard"]) == ([CUE], [])


def test_only_the_chosen_part_is_listened_to(client, talk, listener):
    client.json(f"{talk}/transcribe", {"parts": [[40, 44], [47.5, 50]], "mirror": True})
    listener.go.release(9)
    assert client.finish("talk") == 18
    assert listener.asked == [(35.0, 55.0, MIRROR)]
    saved = client.json(talk)
    # The first and the last sentence may have been cut through, so they wait for another time.
    assert (saved["cues"][0]["start"], saved["cues"][-1]["end"], saved["heard"]) == (36.0, 54.0, [[36.0, 54.0]])
    client.json(f"{talk}/transcribe", {"parts": [[56, 57]]})
    listener.go.release(9)
    client.finish("talk")
    client.json(f"{talk}/transcribe", {})
    listener.go.release(20)
    client.finish("talk")
    assert [a[:2] for a in listener.asked[1:]] == [(54.0, 62.0), (0.0, 36.0), (61.0, None)]
    saved = client.json(talk)
    assert [c["start"] for c in saved["cues"]] == [float(i) for i in range(100)]
    assert saved["heard"] == [[0.0, 100.0]]


class Finder:
    """A stand-in for faces.looks that waits until it is told to go on."""

    def __init__(self):
        self.go, self.asked = threading.Semaphore(0), []

    def __call__(self, video, info, parts, ratio, log):
        self.asked.append((parts, ratio))
        log("looking for the face 40%")
        while not self.go.acquire(timeout=0.02):
            media.check_cancelled()
        media.check_cancelled()
        return [{"start": a, "end": b, "layout": "fit"} for a, b in parts]


@pytest.fixture
def finder(monkeypatch):
    finder = Finder()
    monkeypatch.setattr("splitclip.faces.looks", finder)
    monkeypatch.setattr("splitclip.app.probe", lambda _: None)
    return finder


def test_the_streamer_is_found_beside_other_work(client, talk, listener, finder):
    client.json(f"{talk}/transcribe", {})  # goes on all the time, and holds the lock for heavy work
    revs = client.json(talk).get("revs")
    ask = {"parts": [[1, 2.5]], "ratio": "9:16", "about": "first"}
    assert client.json(f"{talk}/faces", ask) == {"job": "talk+faces"}
    until(lambda: client.json("/api/job/talk%2Bfaces")["message"] == "looking for the face 40%")
    finder.go.release()
    looks = [{"start": 1.0, "end": 2.5, "layout": "fit"}]
    assert client.finish("talk%2Bfaces") == {"first": looks}
    assert client.json("/api/job/talk")["state"] == "running"
    saved = client.json(talk)
    assert (saved["found"], saved.get("revs")) == ({"first": looks}, revs)  # it is no change that a tab has to know
    listener.go.release(99)
    client.finish("talk")
    assert client.json(talk)["found"] == {"first": looks}


def test_only_the_last_question_about_the_streamer_counts(client, talk, finder):
    for n in range(3):
        client.json(f"{talk}/faces", {"parts": [[n, n + 1]], "ratio": "3:4", "about": f"question {n}"})
        until(lambda n=n: len(finder.asked) == n + 1)
    finder.go.release(3)
    assert [*client.finish("talk%2Bfaces")] == ["question 2"] and [*client.json(talk)["found"]] == ["question 2"]
    finder.go.release(99)
    for n in range(20):  # the answers for other moments stay, but not for ever
        client.json(f"{talk}/faces", {"parts": [[n, n + 1]], "ratio": "3:4", "about": str(n)})
        client.finish("talk%2Bfaces")
    assert [*client.json(talk)["found"]] == [str(n) for n in range(8, 20)]


def test_a_project_can_be_deleted_while_it_looks_for_the_streamer(client, talk, finder):
    client.json(f"{talk}/faces", {"parts": [[1, 2]], "ratio": "9:16", "about": "x"})
    until(lambda: finder.asked)
    client.json(f"{talk}/delete", {})
    assert client.json("/api/job/talk%2Bfaces")["state"] == "cancelled"
    assert not (client.server.studio.root / "talk").exists()


def test_a_search_that_fails_is_only_in_the_report(client, talk, monkeypatch):
    def looks(*_):
        raise RuntimeError("no such model")

    monkeypatch.setattr("splitclip.faces.looks", looks)
    monkeypatch.setattr("splitclip.app.probe", lambda _: None)
    client.json(f"{talk}/faces", {"parts": [[1, 2]], "ratio": "9:16", "about": "x"})
    until(lambda: client.json("/api/job/talk%2Bfaces")["state"] == "failed")
    assert "no such model" in client.json("/api/report", {})["text"]
    assert "found" not in client.json(talk)
    client.json(f"{talk}/save", {"layout": "crop"})  # the project works as before


def test_boxes_from_before_the_streamer_was_found_are_left_alone(client, talk):
    studio, size = client.server.studio, {"width": 1920, "height": 1080}
    first = {"cam_crop": [0, 720, 480, 360], "scr_crop": [480, 0, 1440, 1080], "pic_crop": [420, 0, 1080, 1080]}
    old = studio.load("talk") | size | first | {"layout": "fit"}

    def opened(**changes):
        (studio.root / "talk" / "project.json").write_text(json.dumps(old | changes), encoding="utf-8")
        project = studio.load("talk")
        return project.get("boxed"), project.get("chosen")

    assert opened() == (None, None)
    assert opened(layout="split") == (None, True)  # only a picture was chosen
    assert opened(layout="split", cam_crop=[0, 700, 480, 360]) == ("own", True)
    assert opened(segments=[{"start": 0, "end": 5}, {"start": 5, "end": 9, "look": 1, "layout": "crop"}])[0] == "own"
    assert opened(cam_crop=[0, 700, 480, 360], boxed="9:16 [[0,9]]") == ("9:16 [[0,9]]", None)  # from this version


@pytest.mark.ffmpeg
@pytest.mark.parametrize("ready", [True, False])
def test_the_sample_shows_the_trick_where_it_works(client, demo_dir, monkeypatch, ready):
    monkeypatch.setattr("splitclip.faces.ready", lambda: ready)
    monkeypatch.setattr("splitclip.demo.write_demo", lambda to: shutil.copytree(demo_dir, to, dirs_exist_ok=True))
    assert client.json("/api/state")["faces"] is ready
    project = client.json(f"/api/project/{client.json('/api/open', {'demo': True})['id']}")
    assert (project["layout"], project.get("boxed")) == (("fit", None) if ready else ("split", "own"))
    assert (project["cam_crop"] == list(CAM_BOX)) != ready


def test_a_second_start_opens_the_editor_that_is_running(tmp_path, monkeypatch):
    opened, told = [], []
    monkeypatch.setenv(HOME_ENV, str(tmp_path))
    monkeypatch.setattr("webbrowser.open", opened.append)
    first = threading.Thread(target=serve, kwargs={"announce": lambda *a: told.append(a), "idle": 0.05}, daemon=True)
    first.start()
    until(lambda: opened)
    note = tmp_path / RUNNING
    assert os.name == "nt" or note.stat().st_mode & 0o077 == 0  # it holds the key
    serve(announce=lambda *a: told.append(a))
    assert opened == [told[0][0]] * 2 and [new for _, new in told] == [True, False]
    first.join(timeout=15)
    assert not first.is_alive() and not note.exists()
    # An address that nobody answers any more is ignored.
    note.write_text(json.dumps({"url": told[0][0], "version": __version__}))
    again = threading.Thread(target=serve, kwargs={"announce": lambda *a: told.append(a), "idle": 0.02}, daemon=True)
    again.start()
    until(lambda: len(opened) == 3)
    assert told[-1][1] is True
    again.join(timeout=15)


@pytest.mark.ffmpeg
def test_a_job_can_be_stopped(client, silent):
    client.server.studio.start(
        silent, "test", lambda log: ffmpeg("-re", "-f", "lavfi", "-i", "sine=d=60", "-f", "null", "-")
    )
    assert client.fails(f"/api/project/{silent}/delete", {}) == 400
    client.json(f"/api/job/{silent}/cancel", {})
    for _ in range(100):
        if (state := client.json(f"/api/job/{silent}")["state"]) != "running":
            break
        time.sleep(0.1)
    assert state == "cancelled"


def test_idle_server_stops_but_a_visited_one_does_not(tmp_path):
    server = Server(tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    threading.Thread(target=server.stop_when_idle, args=(0.02,), daemon=True).start()
    client = Client(server)
    for _ in range(8):  # longer than the 1.2 s limit in total
        assert client.json("/api/ping") == {"ok": True}
        time.sleep(0.25)
    thread.join(timeout=10)
    assert not thread.is_alive()
    server.server_close()


def test_the_editor_does_not_stop_while_it_works_or_right_after(tmp_path):
    server = Server(tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    begin = time.monotonic()
    server.studio.start("x", "test", lambda log: time.sleep(1.5))
    server.stop_when_idle(0.01)  # 0.6 s, looked at every 0.3 s
    assert server.last_seen > begin + 1
    assert time.monotonic() > server.last_seen + 0.6
    thread.join(timeout=10)
    server.server_close()


def test_the_look_of_the_last_clip_is_offered(client, song):
    root = client.server.studio.root
    ages = iter(range(100))

    def finished(pid, text=None, **about):  # each one is older than the one before
        (root / pid).mkdir(parents=True)
        project = PROJECT | {"id": pid, "name": f"{pid}.mp4", "width": 1920, "height": 1080, "formats": ["9:16"]}
        project |= {"outputs": [{}], "pic_crop": [420, 0, 1080, 1080]} | about
        (root / pid / "project.json").write_text(text or json.dumps(project), encoding="utf-8")
        (root / pid / "spec.json").write_text("{}")
        when = time.time() - 60 * next(ages)
        os.utime(root / pid / "spec.json", (when, when))

    def last():
        return client.json("/api/project/new/last")

    finished("new")
    assert last() == {}  # its own look is no news
    finished("sample", name=DEMO)
    finished("unfinished", outputs=[])
    finished("cut-off", '{"id": "cut-off", "na')
    for n, text in enumerate(("[]", "null", "{}", "7")):
        finished(f"strange-{n}", text)
    for n, wrong in enumerate((
        {"layout": "round"}, {"formats": []}, {"formats": ["5:4"]}, {"segments": []}, {"size": "tiny"},
        {"layout": "crop", "pic_crop": [1, 2]}, {"layout": "crop", "pic_crop": [0, 0, 1921, 9]}, {"layout": "split"},
    )):  # fmt: skip
        finished(f"damaged-{n}", **wrong)
    assert last() == {}
    # From version 0.3, without all the fields of today.
    finished("old", layout="crop", formats=["douyin", "bilibili"])
    look = {"layout": "crop", "size": "normal", "swap": False, "single": False, "formats": ["9:16", "16:9"]}
    assert last() == look | {"pic_crop": [420, 0, 1080, 1080]}
    client.json("/api/project/new/save", {"by": "a"})  # a change is not a finished clip: the order stays
    parts = [{"start": 0, "end": 3}, {"start": 3, "end": 9, "layout": "split", "cam_crop": [1, 2, 3, 4]}]
    ages = iter([0])
    finished("parts", segments=parts, scr_crop=[5, 6, 7, 8], size="huge", swap=True, width=1280, height=720)
    assert last() == look | {"layout": "split", "size": "huge", "swap": True, "formats": ["9:16"]}  # no boxes
    ages = iter([-1])
    finished("same", segments=parts, scr_crop=[5, 6, 7, 8], single=True)
    boxes = {"cam_crop": [1, 2, 3, 4], "scr_crop": [5, 6, 7, 8]}
    assert last() == look | {"layout": "split", "single": True, "formats": ["9:16"]} | boxes
    # Hidden boxes only fit a video of the same size. Music is copied from the project that has it.
    hide, name = [[0, 0, 300, 200]], "music-0123456789ab.wav"
    music = {"file": name, "name": "Song.wav", "seconds": 2.0, "start": 1, "level": "normal"}
    ages = iter([-2, -3])
    finished("extra", hide=hide, music=music, bigwords="not this")
    assert last()["hide"] == hide and "music" not in last() and "bigwords" not in last()  # its file is gone
    (root / "extra" / name).write_bytes(song)
    assert last()["music"] == music | {"from": "extra"}
    copied = client.json("/api/project/new/music", {"from": "extra"})
    assert copied == music | {"file": copied["file"]} and (root / "new" / copied["file"]).read_bytes() == song
    assert client.fails("/api/project/new/music", {"from": "old"}) == 400
    finished("small", hide=hide, width=1280, height=720)
    assert "hide" not in last()
    for pid in ("extra", "small"):
        shutil.rmtree(root / pid)
    # The second clip of a video counts, also when the next moment is chosen there already.
    os.utime(root / "old" / "spec.json", (1, 1))
    (root / "old" / "spec-2.json").write_text("{}")
    os.utime(root / "old" / "spec-2.json", (time.time() + 99,) * 2)
    old = json.loads((root / "old" / "project.json").read_text(encoding="utf-8"))
    (root / "old" / "project.json").write_text(json.dumps(old | {"outputs": [], "clips": [{}, {}]}))
    assert last()["layout"] == "crop"


def test_the_chinese_name_is_the_same_everywhere():
    page = files("splitclip").joinpath("editor.html").read_text(encoding="utf-8")
    rest = page.replace("一剪 splitclip", "")
    assert not re.search(r"[\u4e00-\u9fff「，。] ?splitclip|splitclip ?[\u4e00-\u9fff」，。]", rest)
    assert f"const SAMPLE='{DEMO}'" in page
    windows = Path(__file__).parents[1] / "packaging" / "windows"
    [start] = re.findall(r'^START = "(.+)\.bat"', (windows / "build.py").read_text(encoding="utf-8"), re.M)
    unzip = re.sub(r"\\u(\w{4})", lambda m: chr(int(m[1], 16)), (windows / "start.bat").read_text(encoding="ascii"))
    for text in (page, (windows / "readme.txt").read_text(encoding="utf-8"), unzip):
        assert f"「{start}」" in text


def test_agent_guide_installs(tmp_path):
    paths = install_skill(skill_text(), tmp_path)
    assert len(paths) == 2
    assert all(p.read_text(encoding="utf-8").startswith("---\nname: splitclip\n") for p in paths)


def test_a_tab_with_old_lines_cannot_start_to_listen(client, talk, listener):
    """It would take over the newest revisions, and save its old lines on top of the new ones."""
    old = client.json(f"{talk}/save", {"by": "a", "base": {}, "segments": [{"start": 1, "end": 9}]})["revs"]
    mine = {"cues": [{"start": 2, "end": 3, "text": "by hand"}], "heard": [[0, 5]]}
    client.json(f"{talk}/save", {"by": "b", "base": old, **mine})
    assert client.fails(f"{talk}/transcribe", {"by": "a", "base": old}) == 409
    assert "speech" not in [job["kind"] for job in client.server.studio.jobs.values()]


def test_a_tab_that_shows_another_clip_cannot_change_the_cover_of_this_one(client, talk):
    old = client.json(f"{talk}/save", {"by": "a", "base": {}, "segments": [{"start": 1, "end": 9}]})["revs"]
    client.json(f"{talk}/save", {"by": "b", "base": old, "segments": [{"start": 50, "end": 60}], "idea": 1})
    for action in ("cover", "clean"):
        assert client.fails(f"{talk}/{action}", {"at": 1, "by": "a", "base": old}) == 409


def test_lines_that_are_there_already_are_not_added_again(client, talk, listener):
    """Version 0.5 can listen to all of a project from 0.6 without noting it."""
    lines = [{"start": float(at), "end": at + 1.0, "text": f"line {at}"} for at in range(100)]
    client.json(f"{talk}/save", {"cues": lines, "heard": [[5, 19]]})
    listener.go.release(9)
    client.json(f"{talk}/transcribe", {})
    until(lambda: client.json("/api/job/talk")["state"] == "done")
    assert len(client.json(talk)["cues"]) == 100


def test_a_file_that_is_still_open_is_replaced_a_little_later(tmp_path, monkeypatch):
    (tmp_path / "new").write_text("new")
    tries, waited, replace = [], [], Path.replace

    def refuse(self, to):
        tries.append(to)
        if len(tries) < limit:
            raise PermissionError(13, "Access is denied")
        return replace(self, to)

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr("splitclip.app.time.sleep", waited.append)
    limit = 4
    _replace(tmp_path / "new", tmp_path / "old.mp4")
    assert (tmp_path / "old.mp4").read_text() == "new" and len(waited) == 3
    limit = 1000
    with pytest.raises(SplitclipError, match=r"old\.mp4 is open in another program"):
        _replace(tmp_path / "old.mp4", tmp_path / "old.mp4")
    assert sum(waited) < 40


@pytest.mark.parametrize("answer", [b"SSH-2.0-OpenSSH_9.9\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n{"])
def test_another_program_on_the_old_port_does_not_matter(tmp_path, answer):
    with socket.create_server(("127.0.0.1", 0)) as other:

        def talk():
            with other.accept()[0] as line:
                line.recv(1000)
                line.sendall(answer)

        threading.Thread(target=talk, daemon=True).start()
        url = f"http://127.0.0.1:{other.getsockname()[1]}/#key=k"
        (tmp_path / RUNNING).write_text(json.dumps({"url": url, "version": __version__}))
        assert _already_open(tmp_path) == ""


def test_a_second_start_says_why_a_file_cannot_be_opened(client, tmp_path):
    (tmp_path / "bad.mp4").write_bytes(b"only words" * 100)
    address, key = client.server.url.split("/#key=")
    with pytest.raises(SplitclipError, match="failed with exit code"):
        _ask(address, key, "/api/open", {"path": str(tmp_path / "bad.mp4")})
