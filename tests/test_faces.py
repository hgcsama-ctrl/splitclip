"""Finding the camera window, with drawn pictures and a made-up detector. Real videos are not in this repo."""

from __future__ import annotations

import hashlib
import json
import math
from importlib.resources import files
from pathlib import Path

import pytest

from splitclip import faces
from splitclip.brief import brief, read_answer
from splitclip.cli import main
from splitclip.demo import CAM_BOX
from splitclip.errors import SplitclipError
from splitclip.media import MediaInfo, ffmpeg, probe

STREAM = MediaInfo(1920, 1080, 60.0, True)
STREAMER, STRANGER = (250, 1, 2), (3, 250, 4)  # colours that `find` takes for a face
SPLIT = {"start": 1.0, "end": 31.234, "layout": "split", "cam_crop": [0, 0, 430, 340], "scr_crop": [440, 6, 1238, 1014]}
FIT = {"start": 31.234, "end": 40.0, "layout": "fit"}


def find(picture):
    """The detector: one row for each colour above."""
    import numpy as np

    rows = []
    for colour in (STREAMER, STRANGER):
        y, x = np.nonzero((picture == colour).all(axis=2))
        if len(x):
            rows.append((0.9, x.min(), y.min(), x.max() + 1 - x.min(), y.max() + 1 - y.min()))
    return np.array(rows).reshape(-1, 5)


def play(monkeypatch, windows, stranger=False, person=None, columns=(), rooms=()):
    """Pretend that a video shows a changing game and, from one second to another, a camera in some place."""
    np = pytest.importorskip("numpy")
    y, x = np.mgrid[:360, :640]

    def draw(n):
        waves = [100 + 60 * np.sin((x * a + y * b) / 30 + n / 9) for a, b in ((1, 1), (2, -1), (-1, 2))]
        picture = np.stack(waves, axis=2).astype(np.uint8)
        sway = math.sin(n / 17)
        if person:
            picture[:] = 90
        for i, (start, end, (x0, y0, x1, y1)) in enumerate(windows):
            if start * 30 <= n < end * 30:
                picture[y0:y1, x0:x1] = rooms[i] if rooms else 225
                w, h = (x1 - x0) // 6, (y1 - y0) // 3
                left, top = int((x0 + x1 - w) / 2 + sway * w), y0 + h // 2
                picture[top : top + h, left : left + w] = STRANGER if i % 2 else STREAMER
        if stranger:
            left = int(330 + 60 * sway)
            picture[150:230, left : left + 60] = STRANGER
        if person:
            left = int(person + 10 * sway)
            picture[60:150, left : left + 70] = STREAMER
        for x0, y0, x1, y1 in columns:
            picture[y0:y1, x0:x1] = 20
        return picture

    def pictures(video, info, start, end, every):
        return np.stack([draw(n) for n in range(round(start * 30), round(end * 30), every)])

    monkeypatch.setattr(faces, "_pictures", pictures)


def near(box, wanted, by=7):
    return all(abs(a - b) <= by for a, b in zip(box, wanted, strict=True))


def test_the_camera_is_found_beside_another_face(monkeypatch):
    play(monkeypatch, [(0, 60, (494, 244, 640, 360))], stranger=True)
    [look] = faces.looks(Path("v"), STREAM, [(3.0, 21.5)], find=find)  # one look, although both faces move
    assert (look["start"], look["end"], look["layout"]) == (3.0, 21.5, "split")
    x, y, w, h = look["cam_crop"]
    assert x >= 494 * 3 and y >= 244 * 3 and x + w <= 1920 and y + h <= 1080  # nothing of the game
    assert abs(w / h - 1080 / 856) < 0.02 and h > 300
    x, y, w, h = look["scr_crop"]
    assert x + w <= 494 * 3 and w > 900 and h > 700


def test_the_chat_below_the_camera_is_not_part_of_it(monkeypatch):
    play(monkeypatch, [(0, 60, (0, 0, 146, 115))], columns=[(0, 115, 146, 360)])
    [look] = faces.looks(Path("v"), STREAM, [(0, 15)], find=find)
    x, y, w, h = look["cam_crop"]
    assert x + w <= 146 * 3 and y + h <= 115 * 3 and h > 300


def test_a_new_look_begins_where_the_window_changes(monkeypatch):
    small, large, moved = (0, 0, 146, 115), (0, 0, 320, 250), (494, 244, 640, 360)
    play(monkeypatch, [(0, 6.2, small), (6.2, 11.4, large), (11.4, 15.1, moved)])
    seen = faces.looks(Path("v"), STREAM, [(0, 20)], find=find)
    assert [look["layout"] for look in seen] == ["split", "split", "split", "fit"]
    assert [look["end"] for look in seen] == [6.2, 11.4, 15.1, 20]
    assert [look["start"] for look in seen[1:]] == [look["end"] for look in seen[:-1]]
    assert seen[1]["cam_crop"][2] > 1.8 * seen[0]["cam_crop"][2] and seen[2]["cam_crop"][0] > 1400
    assert "cam_crop" not in seen[3]


def test_no_look_is_shorter_than_a_second(monkeypatch):
    corner = (0, 0, 146, 115)
    play(monkeypatch, [(0, 8.1, corner), (8.9, 20, corner)])
    [look] = faces.looks(Path("v"), STREAM, [(0, 20)], find=find)
    assert look["layout"] == "split" and look["end"] == 20


def test_the_first_and_the_last_frames_have_their_own_window(monkeypatch):
    small, large = (0, 0, 146, 115), (0, 0, 320, 250)
    play(monkeypatch, [(0, 6.2, large), (6.2, 16.0, small), (16.0, 40, large)])
    seen = faces.looks(Path("v"), STREAM, [(6.0, 16.2)], find=find)  # what is around it tells that this is no mistake
    assert [(look["start"], look["end"]) for look in seen] == [(6.0, 6.2), (6.2, 16.0), (16.0, 16.2)]
    assert [look["cam_crop"][2] > 600 for look in seen] == [True, False, True]
    play(monkeypatch, [(0, 5.8, small), (6.3, 40, small)])  # gone for a moment is not a look
    [look] = faces.looks(Path("v"), STREAM, [(6.0, 16.2)], find=find)
    assert look["layout"] == "split" and look["start"] == 6.0


def test_a_change_at_the_very_edge_of_a_part_leaves_no_gap(monkeypatch):
    play(monkeypatch, [(0, 10.0, (0, 0, 146, 115)), (10.0, 40, (0, 0, 320, 250))])
    parts = [(5.0, 10.01), (12.0, 16.0), (20.0, 25.0)]
    seen = faces.looks(Path("v"), STREAM, parts, find=find)
    assert [(look["start"], look["end"]) for look in seen] == parts
    [look] = faces.looks(Path("v"), STREAM, [(9.99, 16.0)], find=find)
    assert (look["start"], look["end"]) == (9.99, 16.0) and look["cam_crop"][2] > 600


def test_every_part_is_covered_with_the_same_box(monkeypatch):
    play(monkeypatch, [(0, 60, (0, 0, 146, 115))])
    parts = [(1.0, 2.5), (30.0, 38.0), (50.2, 50.8)]  # the last one is shorter than a second already
    seen = faces.looks(Path("v"), STREAM, parts, find=find)
    assert [(look["start"], look["end"]) for look in seen] == parts
    assert len({str(look["cam_crop"]) for look in seen}) == 1


def test_one_person_or_nobody(monkeypatch):
    play(monkeypatch, [], person=400)
    [look] = faces.looks(Path("v"), STREAM, [(0, 15)], find=find)
    assert look["layout"] == "crop" and near(look["pic_crop"], (3 * 435 - 540, 0, 1080, 1080), 40)
    play(monkeypatch, [])
    assert faces.looks(Path("v"), STREAM, [(0, 15)], find=find) == [{"start": 0, "end": 15, "layout": "fit"}]


def test_two_cameras_at_once_are_not_guessed(monkeypatch):
    play(monkeypatch, [(0, 60, (0, 0, 146, 115)), (0, 60, (494, 244, 640, 360))])
    [look] = faces.looks(Path("v"), STREAM, [(0, 15)], find=find)
    assert look["layout"] == "fit"


def test_the_camera_moves_and_another_one_takes_its_place(monkeypatch):
    corner, below = (0, 0, 146, 115), (0, 130, 146, 245)
    # The second one holds a stranger in another room.
    play(monkeypatch, [(0, 8.0, corner), (8.0, 40, corner), (8.0, 40, below)], rooms=[225, (40, 60, 200), 225])
    seen = faces.looks(Path("v"), STREAM, [(0, 20)], find=find)
    assert [(look["end"], look["cam_crop"][1] > 380) for look in seen] == [(8.0, False), (20, True)]


def test_a_portrait_in_the_game_is_no_camera(monkeypatch):
    play(monkeypatch, [(0, 60, (0, 0, 640, 40))])  # a bar
    assert [look["layout"] for look in faces.looks(Path("v"), STREAM, [(0, 15)], find=find)] == ["fit"]
    play(monkeypatch, [(0, 60, (560, 250, 610, 290))])  # a small picture
    assert [look["layout"] for look in faces.looks(Path("v"), STREAM, [(0, 15)], find=find)] == ["fit"]
    play(monkeypatch, [(3, 4.6, (250, 100, 420, 230))])  # a frame that the game shows for a moment
    assert [look["layout"] for look in faces.looks(Path("v"), STREAM, [(0, 40)], find=find)] == ["fit"]


def test_a_picture_that_fits_is_not_even_opened():
    whole = [{"start": 1, "end": 2, "layout": "fit"}]
    assert faces.looks(Path("missing"), STREAM, [(1, 2)], "16:9") == whole
    assert faces.looks(Path("missing"), MediaInfo(1080, 1920, 60.0, True), [(1, 2)]) == whole


@pytest.mark.ffmpeg
def test_pictures_come_from_the_right_moment(tmp_path):
    pytest.importorskip("numpy")
    video = tmp_path / "v.mp4"
    both = [x for c in ("black", "white") for x in ("-f", "lavfi", "-i", f"color={c}:s=320x180:r=25:d=4")]
    ffmpeg(*both, "-filter_complex", "concat=n=2", "-pix_fmt", "yuv420p", video)
    seen = faces._pictures(video, probe(video), 3.5, 9.0, 15)
    assert seen.shape == (11, 360, 640, 3)  # and the last picture stays when the video is over
    assert [int(p.mean()) > 128 for p in seen] == [False] + [True] * 10


def test_the_model_is_in_the_package():
    model = (files("splitclip") / faces.MODEL).read_bytes()
    assert hashlib.sha256(model).hexdigest() == "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


@pytest.mark.ffmpeg
def test_the_real_model_finds_the_camera_of_the_demo(demo_dir):
    pytest.importorskip("onnxruntime")
    video = next(demo_dir.glob("*.mp4"))
    said: list[str] = []
    [look] = faces.looks(video, probe(video), [(1.0, 9.0)], log=said.append)
    assert look["layout"] == "split" and near(look["cam_crop"], CAM_BOX) and near(look["cam_crop"][:2], CAM_BOX[:2], 4)
    assert look["scr_crop"][0] >= CAM_BOX[2] and said[0] == "looking for the face 0%"


def test_the_command_prints_what_cut_reads(monkeypatch, demo_dir, capsys):
    video = next(demo_dir.glob("*.mp4"))
    monkeypatch.setattr(faces, "ready", lambda: True)
    monkeypatch.setattr(faces, "looks", lambda *a: [SPLIT | {"end": 2.0}, FIT] if a[3] == "3:4" else [])
    assert main(["faces", str(video), "--from", "1", "--to", "3", "--for", "xiaohongshu"]) == 0
    text = capsys.readouterr().out
    assert text == "CUT 1.0-2.0 CAM 0,0,430,340 SCREEN 440,6,1238,1014\nCUT 31.234-40.0 FIT\n"
    first, second = read_answer(text, {"id": "a", "src": "a.mp4"}, [])["segments"]
    assert first == SPLIT | {"end": 2.0} and second["layout"] == "fit"
    assert main(["faces", str(video), "--json", "--for", "3:4"]) == 0
    assert json.loads(capsys.readouterr().out)[1] == FIT
    assert main(["faces", str(video), "--from", "999"]) == 2
    monkeypatch.setattr(faces, "ready", lambda: False)
    assert main(["faces", str(video)]) == 2 and "splitclip[all]" in capsys.readouterr().err


@pytest.mark.ffmpeg
def test_brief_ends_with_the_boxes(monkeypatch, demo_dir, tmp_path):
    video = next(demo_dir.glob("*.mp4"))
    (tmp_path / "spec.json").write_text(json.dumps({"id": "talk", "src": str(video)}))
    (tmp_path / "transcript.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello.\n", encoding="utf-8")

    def ending(ready, *found):
        def looks(*_):
            if not found:
                raise SplitclipError("no")
            return list(found)

        monkeypatch.setattr(faces, "ready", lambda: ready)
        monkeypatch.setattr(faces, "looks", looks)
        return str(brief(str(tmp_path), tmp_path, first=1, last=3)).split("(second of the clip)")[1].splitlines()

    assert ending(True, SPLIT)[2:] == ["CAM 0,0,430,340 SCREEN 440,6,1238,1014"]  # for any CUT, so without times
    assert ending(True, SPLIT, FIT)[3:] == ["CUT 31.234-40.0 FIT"]
    assert ending(True, FIT) == ending(False, SPLIT) == ending(True) == []
