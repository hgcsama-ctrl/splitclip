from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from splitclip import srt
from splitclip.brief import _overview, brief, check_boxes, grow, read_answer
from splitclip.cli import main
from splitclip.demo import write_demo
from splitclip.errors import SplitclipError

CUES = [srt.Cue(1.0, 2.0, ("Hello there.",)), srt.Cue(2.0, 4.0, ("Full send.",)), srt.Cue(5.0, 6.0, ("Bye.",))]
SPEC = {"id": "talk", "src": "talk.mp4"}


def prepared(tmp_path, cues):
    """A folder as `brief` leaves it, without needing a speech model."""
    data = json.loads(write_demo(tmp_path / "demo").read_text(encoding="utf-8"))
    video = tmp_path / "demo" / data["src"]
    folder = tmp_path / "clips" / "talk"
    folder.mkdir(parents=True)
    (folder / "spec.json").write_text(json.dumps({"id": "talk", "src": str(video)}))
    (folder / "transcript.srt").write_text(srt.dump(cues), encoding="utf-8")
    return folder


def test_answer_becomes_a_project():
    answer = "CUT 1-4\nCUT 5 - 6\nCAM 0,0,100,100\nscreen 100, 0, 200, 200\n1|你好\n2*｜全部拉满|Full SEND.\n3|-\n```"
    p = read_answer(answer, SPEC, CUES)
    assert p["segments"] == [{"start": 1.0, "end": 4.0}, {"start": 5.0, "end": 6.0}]
    assert (p["layout"], p["cam_crop"], p["scr_crop"]) == ("split", [0, 0, 100, 100], [100, 0, 200, 200])
    assert [c["translation"] for c in p["cues"]] == ["你好", "全部拉满", ""]
    assert p["cues"][1]["text"] == "Full SEND." and p["cues"][1]["emphasis"] == "gold"
    assert p["cues"][2]["text"] == ""


def test_every_mistake_is_reported_at_once():
    with pytest.raises(SplitclipError) as e:
        read_answer("9|x\nhello\n1|a|b|c\nCAM 1,2,3,4", SPEC, CUES)
    assert str(e.value).count("  - ") == 5


def test_overview_is_shorter_and_keeps_every_word():
    cues = [srt.Cue(i * 2.0, i * 2.0 + 1.5, (f"word{i}",)) for i in range(100)]
    rows = _overview(cues, 0, 999)
    assert len(rows) == 10
    assert all(f"word{i}" in " ".join(text for _, text in rows).split() for i in range(100))


def test_brief_pages_and_zooms(tmp_path):
    cues = [srt.Cue(i * 0.02, i * 0.02 + 0.01, (f"word{i}",)) for i in range(300)]
    folder = prepared(tmp_path, cues)
    short = str(brief(str(folder), tmp_path, page=100_000))
    assert "1|0.0-0.0|word0" in short and "CUT 12.5-31.0" in short
    long = str(brief(str(folder), tmp_path, page=500))
    assert "This is an overview" in long and "CUT" not in long
    zoom = str(brief(str(folder), tmp_path, first=1, last=5, page=500))
    assert "|word" in zoom and "There is more" in zoom and "--to 5" in zoom
    with Image.open(folder / "look.jpg") as im:
        assert max(im.size) <= 960


def test_cut_renders_checks_and_draws_one_picture(tmp_path, capsys):
    folder = prepared(tmp_path, CUES)
    answer = tmp_path / "answer.txt"
    answer.write_text("CUT 1-4\n1|你好\n2*|全部拉满\n", encoding="utf-8")
    out = tmp_path / "out"
    code = main(["cut", str(folder), str(answer), "-o", str(out), "--for", "douyin", "--for", "bilibili"])
    text = capsys.readouterr().out
    assert code == 0, text
    assert (out / "talk-9x16.mp4").is_file() and (out / "talk-16x9.mp4").is_file()
    assert len(text) < 700
    with Image.open(out / "talk.check.jpg") as im:
        assert im.width == 1080 and im.height < 1000
    spec = json.loads((folder / "cut.json").read_text(encoding="utf-8"))
    assert spec["shots"][0]["subs"][0]["start"] == 0.0  # source time became clip time
    assert spec["shots"][0]["subs"][1]["emphasis"] == "gold"


def test_cut_explains_a_bad_answer(tmp_path, capsys):
    folder = prepared(tmp_path, CUES)
    (tmp_path / "a.txt").write_text("nonsense")
    assert main(["cut", str(folder), str(tmp_path / "a.txt")]) == 2
    assert "CUT" in capsys.readouterr().err


def test_each_video_keeps_its_own_folder(tmp_path, monkeypatch):
    video = Path(json.loads((prepared(tmp_path, CUES) / "spec.json").read_text())["src"])
    heard = []
    monkeypatch.setattr("splitclip.speech.engine", lambda model="": "fake")
    monkeypatch.setattr("splitclip.speech.transcribe", lambda path, *a, **k: heard.append(path) or CUES)
    clips = tmp_path / "clips"
    first = brief(str(video), clips, "talk")
    assert first.folder.name == "talk-2"  # "talk" is a folder of unknown origin
    assert "2|2.0-4.0|Full send." in first.lines
    assert brief(str(video), clips, "talk").folder == first.folder and len(heard) == 1
    other = tmp_path / "other" / video.name
    other.parent.mkdir()
    other.write_bytes(video.read_bytes())
    assert brief(str(other), clips, "talk").folder.name == "talk-3" and len(heard) == 2


def test_a_bad_cut_changes_nothing(tmp_path, capsys):
    folder = prepared(tmp_path, CUES)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    (tmp_path / "a.txt").write_text("CUT 1-9999")
    assert main(["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "out")]) == 2
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert not (tmp_path / "out").exists()


def test_every_command_speaks_json_and_utf8(tmp_path):
    folder = prepared(tmp_path, [srt.Cue(1.0, 2.0, ("你好，世界",))])
    env = os.environ | {"PYTHONIOENCODING": "cp1252"}  # what a pipe on Windows looks like
    for args in (["brief", str(folder)], ["skill"], ["doctor"]):
        done = subprocess.run([sys.executable, "-m", "splitclip", *args, "--json"], capture_output=True, env=env)
        assert done.returncode == 0, done.stderr
        data = json.loads(done.stdout.decode("utf-8"))
        if args[0] == "brief":
            assert data["lines"] == ["1|1.0-2.0|你好，世界"] and data["overview"] is False


def test_slipped_line_numbers_are_mentioned(tmp_path, capsys, monkeypatch):
    folder = prepared(tmp_path, CUES)
    (tmp_path / "a.txt").write_text("CUT 0:01-4\n1|你好\n3|再见\n", encoding="utf-8")
    args = ["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "50%d out")]
    assert main([*args, "--name", "one"]) == 1 and main([*args, "--name", "two"]) == 1
    text = capsys.readouterr().out
    assert "note: no translation for lines 2" in text
    assert "problem: translated, but outside the cut: line 3 at" in text
    assert {p.name for p in (tmp_path / "50%d out").glob("*.mp4")} == {"one-9x16.mp4", "two-9x16.mp4"}


def test_system_errors_are_ordinary_errors(tmp_path, capsys):
    folder = prepared(tmp_path, CUES)
    (tmp_path / "file").write_text("")
    (tmp_path / "a.txt").write_text("CUT 1-2")
    assert main(["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "file"), "--json"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_boxes_measured_on_the_small_picture_are_refused():
    with pytest.raises(SplitclipError, match="CAM 0,680,470,400 and SCREEN 500,60,1372,960"):
        check_boxes([0, 340, 235, 200], [250, 30, 686, 480], 1920, 1080)
    check_boxes([0, 680, 470, 400], [500, 60, 1370, 960], 1920, 1080)
    check_boxes([0, 0, 200, 200], [200, 0, 600, 500], 1000, 600)  # the picture is about as large as the video


def test_boxes_grow_instead_of_losing_their_sides():
    cam = [0, 680, 470, 400]
    assert grow([500, 60, 1370, 960], 1.22, 1920, 1080, cam) == [500, 0, 1370, 1080]
    assert grow([0, 0, 600, 600], 2.0, 1920, 1080, [1000, 600, 100, 100]) == [0, 0, 1200, 600]
    assert grow([480, 700, 400, 380], 2.0, 1920, 1080, cam) == [480, 700, 400, 380]  # would run into the camera
