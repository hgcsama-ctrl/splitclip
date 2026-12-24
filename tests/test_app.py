import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from splitclip import srt
from splitclip.app import KEY_HEADER, Server, build_spec
from splitclip.errors import SplitclipError
from splitclip.media import ffmpeg, probe
from splitclip.skill import install_skill, skill_text
from splitclip.spec import parse_spec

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


def test_translation_can_be_the_main_line():
    spec = parse_spec(build_spec(PROJECT | {"swap": True}))
    first, second = spec.shots[0].subs
    assert (first.text, first.translation) == ("你好", "hello")
    assert (second.text, second.translation) == ("again", "")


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
    assert saved["cues"][0]["translation"] == "你好"
    assert saved["video"].endswith("source.mp4")  # the page can't point a project at another file

    client.json(f"/api/project/{pid}/export", {})
    outputs = client.finish(pid)
    assert [(o["ratio"], o["problems"]) for o in outputs] == [("9:16", []), ("16:9", [])]
    folder = client.server.studio.folder(pid) / "out"
    assert probe(folder / outputs[1]["video"]).width == 1920
    assert client(f"/media/{pid}/out/{outputs[0]['srt']}?download=%E8%A7%86.srt")[2]["Content-Disposition"] == (
        "attachment; filename*=UTF-8''%E8%A7%86.srt"
    )
    client.json(f"/api/project/{pid}/delete", {})
    assert not folder.exists() and client.json("/api/state")["projects"] == []


@pytest.fixture
def silent(client, tmp_path):
    video = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=10:d=4", "-f", "lavfi", "-i", "sine=d=4", "-shortest", video)
    return client.json("/api/open", {"path": str(video)})["id"]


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
def test_new_subtitles_do_not_replace_what_was_typed_meanwhile(client, silent, monkeypatch):
    go = threading.Event()
    heard = [srt.Cue(1.0, 2.0, ("heard",))]
    monkeypatch.setattr("splitclip.speech.transcribe", lambda *a, **k: go.wait(20) and heard)
    client.json(f"/api/project/{silent}/transcribe", {})
    client.json(f"/api/project/{silent}/save", {"base": {}, "cues": [CUE]})
    go.set()
    result = client.finish(silent)
    assert result["saved"] is False and result["cues"][0]["text"] == "heard"
    assert client.json(f"/api/project/{silent}")["cues"][0]["text"] == "mine"


@pytest.mark.ffmpeg
def test_a_job_can_be_stopped(client, silent):
    client.server.studio.start(silent, lambda log: ffmpeg("-re", "-f", "lavfi", "-i", "sine=d=60", "-f", "null", "-"))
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


def test_agent_guide_installs(tmp_path):
    paths = install_skill(skill_text(), tmp_path)
    assert len(paths) == 2
    assert all(p.read_text(encoding="utf-8").startswith("---\nname: splitclip\n") for p in paths)
