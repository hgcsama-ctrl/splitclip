from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from splitclip import srt
from splitclip.app import build_spec
from splitclip.audit import checkup
from splitclip.brief import (
    _in_video,
    _overview,
    box_changes,
    brief,
    check_boxes,
    for_editor,
    grow,
    moments,
    read_answer,
)
from splitclip.cli import main
from splitclip.demo import write_demo
from splitclip.errors import SplitclipError
from splitclip.ingest import _why, file_name
from splitclip.media import ffmpeg, probe
from splitclip.spec import Shot, parse_spec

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


def test_a_part_can_have_its_own_picture():
    answer = "CAM 0,0,100,100\nSCREEN 100,0,200,200\nCUT 1-2\nCUT 2-3 fit\nCUT 3-4 CAM 5,5,50,50\nCUT 4-5 BOX 9,9,90,90"
    shots = build_spec(read_answer(answer, SPEC, CUES))["shots"]
    assert [s.get("layout", "split") for s in shots] == ["split", "fit", "split", "crop"]
    assert shots[2]["cam_crop"] == [5, 5, 50, 50] and shots[2]["scr_crop"] == [100, 0, 200, 200]
    assert shots[3]["pic_crop"] == [9, 9, 90, 90] and "cam_crop" not in shots[1]
    for wrong in ("CUT 1-2 SCREEN 1,2,30,40", "CUT 1-2\nBOX 1,2,30,40\nCAM 1,2,30,40", "CUT 1-2 CAM 1,2"):
        with pytest.raises(SplitclipError):
            read_answer(wrong, SPEC, CUES)


def test_an_answer_can_ask_for_more(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    answer = "TITLE 大字：\nTITLE 24/7 | x3\nCUT 0-2.5\nCUT 2.5-4.5 x4\nCUT 4.5-7 FIT ×1.5\nHIDE 1,2,30,40\n"
    more = "hide 5, 6, 70, 80\nMUSIC my songs/a b.mp3 Normal"
    project = read_answer(answer + more, SPEC, CUES)
    assert project["segments"][1:] == [
        {"start": 2.5, "end": 4.5, "speed": 4}, {"start": 4.5, "end": 7.0, "speed": 1.5, "layout": "fit"},
    ]  # fmt: skip
    spec = parse_spec(build_spec(project))
    assert spec.title == "大字：\n24/7 | x3" and spec.shots[0].hide == ((1, 2, 30, 40), (5, 6, 70, 80))
    assert spec.music.src == tmp_path.resolve() / "my songs" / "a b.mp3" and spec.music.level == "normal"
    assert [len(shot.subs) for shot in spec.shots] == [2, 0, 0]
    assert read_answer("CUT 1-2\nMUSIC 'x.mp3'", SPEC, CUES)["music"]["level"] == "soft"
    with pytest.raises(SplitclipError, match="cannot read 'HIDE 1,2'"):
        read_answer("CUT 1-2\nHIDE 1,2", SPEC, CUES)


def test_size_and_languages():
    def first(answer):
        spec = build_spec(read_answer("CUT 1-4\n1|你好\n" + answer, SPEC, CUES))
        return spec["subtitle_size"], spec["shots"][0]["subs"][0]

    assert first("") == ("large", {"start": 0.0, "end": 1.0, "text": "你好", "translation": "Hello there."})
    assert first("SIZE huge\nONLY translation") == ("huge", {"start": 0.0, "end": 1.0, "text": "你好"})
    assert first("ONLY original")[1]["text"] == "Hello there." and "translation" not in first("ONLY original")[1]
    assert first("TOP original")[1]["text"] == "Hello there."


@pytest.mark.parametrize(
    ("heard", "answer", "text"),
    [
        ("我用减硬作视频", "1|我用剪映做视频", "我用剪映做视频"),
        ("I bought it for tree fiddy", "1|I bought it for three fifty", "I bought it for three fifty"),
        ("我用减硬作视频", "1||我用剪映做视频", "我用剪映做视频"),
        ("Vamos a la playa mañana", "1|Vamos à praia amanhã", "Vamos à praia amanhã / Vamos a la playa mañana"),
        ("これは私の本です", "1|这是我的书", "这是我的书 / これは私の本です"),
        ("我用减硬作视频", "TOP translation\n1|我用剪映做视频", "我用剪映做视频 / 我用减硬作视频"),
    ],
)
def test_a_corrected_line_replaces_the_wrong_one(heard, answer, text):
    spec = build_spec(read_answer(f"CUT 1-2\n{answer}", SPEC, [srt.Cue(1.0, 2.0, (heard,))]))
    sub = spec["shots"][0]["subs"][0]
    assert " / ".join(filter(None, (sub["text"], sub.get("translation")))) == text


def test_the_check_shows_every_part_and_every_gold_line():
    answer = "CUT 0-4\nCUT 5-6\nCUT 10-30\n1!|x\n2*|y"
    spec = parse_spec(build_spec(read_answer(answer, SPEC, CUES)))
    times = moments(spec, [7.0])
    assert {1.5, 3.0, 4.5, 7.0} <= set(times)  # line 1, line 2, the short part, and a moment somebody asked for
    assert len(times) % 6 == 0 and max(b - a for a, b in zip([0, *times], [*times, 25], strict=True)) < 8


def test_the_check_shows_the_big_words_and_the_right_second():
    spec = parse_spec(build_spec(read_answer("TITLE a\nCUT 0-20\nCUT 20-60 x10\nCUT 60-70", SPEC, CUES)))
    times = moments(spec, [])
    assert 2.0 in times and 22.0 in times and [_in_video(spec, at) for at in (5, 22, 25)] == [5, 40, 61]


def test_a_box_that_loses_its_picture_is_found(tmp_path):
    parts = ("testsrc=s=320x240:r=30:d=1", "testsrc=s=320x240:r=30:d=1", "smptebars=s=320x240:r=30:d=1")
    inputs = [x for part in parts for x in ("-f", "lavfi", "-i", part)]
    video = tmp_path / "v.mp4"
    ffmpeg(*inputs, "-filter_complex", "concat=n=3", "-pix_fmt", "yuv420p", video)
    changes = box_changes(Shot("1", video, 0.0, 3.0, "crop", pic_crop=(0, 0, 160, 160)), probe(video))
    assert changes == [2.0]  # and nothing at 1.0, where the same picture starts again
    fast = Shot("1", video, 0.0, 3.0, "crop", pic_crop=(0, 0, 160, 160), speed=3.0)
    assert box_changes(fast, probe(video)) == [2.0]


def test_a_box_in_a_recording_that_stores_only_changes(tmp_path):
    video = tmp_path / "slides.mkv"
    slides = "color=black:s=320x180:r=10:d=40,negate=enable='gte(t,20)',select='lt(mod(t,20),0.35)'"
    ffmpeg("-f", "lavfi", "-i", slides, "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", video)
    shot = Shot("1", video, 12.0, 26.0, "crop", pic_crop=(0, 0, 160, 160))
    assert box_changes(shot, probe(video)) == [pytest.approx(8.0, abs=0.1)]


def test_every_mistake_is_reported_at_once():
    with pytest.raises(SplitclipError) as e:
        read_answer("9|x\nhello\n1|a|b|c\nCAM 1,2,3,4", SPEC, CUES)
    assert str(e.value).count("  - ") == 5


def test_overview_is_shorter_and_keeps_every_word():
    cues = [srt.Cue(i * 2.0, i * 2.0 + 1.5, (f"word{i}",)) for i in range(100)]
    rows = _overview(cues, 0, 999)
    assert len(rows) == 10
    assert all(f"word{i}" in " ".join(text for _, text in rows).split() for i in range(100))


def test_brief_pages_and_zooms(tmp_path, monkeypatch):
    cues = [srt.Cue(i * 0.02, i * 0.02 + 0.01, (f"word{i}",)) for i in range(300)]
    folder = prepared(tmp_path, cues)
    short = str(brief(str(folder), tmp_path, page=100_000))
    assert "1|0.0-0.0|word0" in short and "CUT 12.5-31.0" in short
    long = str(brief(str(folder), tmp_path, page=500))
    assert "Choose a part" in long and "CUT" not in long and "picture:" not in long
    zoom = str(brief(str(folder), tmp_path, first=1, last=5, page=500))
    assert "|word" in zoom and "There is more" in zoom and "--to 5" in zoom and "look-1-5.jpg" in zoom
    with Image.open(folder / "look.jpg") as im:
        assert max(im.size) <= 960
    monkeypatch.setattr("splitclip.brief.CALM", 5)  # in a longer video the whole says too little about a part
    calm = str(brief(str(folder), tmp_path, page=100_000))
    assert "1|0.0-0.0|word0" in calm and "Choose a part" in calm and "picture:" not in calm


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
    assert spec["subtitle_size"] == "large" and spec["cover_at"] < 1  # the first words, as in the editor
    # The same command takes the edited file and makes the same clip again, without a second one beside it.
    spec["shots"].append(spec["shots"][0] | {"start": 3, "subs": []})
    (folder / "cut.json").write_text(json.dumps(spec), encoding="utf-8")
    assert main(["cut", str(folder), str(folder / "cut.json"), "-o", str(out), "--for", "douyin"]) == 0
    assert "note: 3.0-4.0 is in the clip twice" in capsys.readouterr().out
    assert len(list(out.glob("*.mp4"))) == 2 and probe(out / "talk-9x16.mp4").duration > 3.9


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
    assert main(["validate", str(first.folder / "spec.json")]) == 0  # as the README says: no `ingest` after `brief`
    assert brief(str(video), clips, "talk").folder == first.folder and len(heard) == 1
    other = tmp_path / "other" / video.name
    other.parent.mkdir()
    other.write_bytes(video.read_bytes())
    assert brief(str(other), clips, "talk").folder.name == "talk-3" and len(heard) == 2


def test_listening_prints_few_lines_for_an_agent(tmp_path, monkeypatch, capsys):
    video = json.loads((prepared(tmp_path, CUES) / "spec.json").read_text())["src"]

    def listen(path, model, language, log):
        for n in range(400):
            log(f"listening {n // 4}%")
        return CUES

    monkeypatch.setattr("splitclip.speech.engine", lambda model="": "fake")
    monkeypatch.setattr("splitclip.speech.transcribe", listen)
    assert main(["brief", video, "-o", str(tmp_path / "a")]) == 0
    assert capsys.readouterr().err.splitlines() == [f"listening {n}%" for n in range(0, 100, 10)]
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert main(["brief", video, "-o", str(tmp_path / "b")]) == 0
    assert len(capsys.readouterr().err.splitlines()) == 100  # somebody is watching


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
    assert "problem: your answer has words for line 3 at 5.0-6.0, outside the cut" in text
    assert {p.name for p in (tmp_path / "50%d out").glob("*.mp4")} == {"one-9x16.mp4", "two-9x16.mp4"}


def test_a_clip_that_only_runs_by_quickly(tmp_path, capsys):
    folder = prepared(tmp_path, [*CUES, srt.Cue(7.0, 7.0, ("um",))])  # Whisper sometimes writes such lines
    (tmp_path / "a.txt").write_text("CUT 1.5-8 x3\n1|你好", encoding="utf-8")
    main(["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "out")])
    said = capsys.readouterr().out
    assert "Parts that run faster have no words" in said
    assert "no translation" not in said and "loudness" not in said and "silence" not in said


def test_system_errors_are_ordinary_errors(tmp_path, capsys):
    folder = prepared(tmp_path, CUES)
    (tmp_path / "file").write_text("")
    (tmp_path / "a.txt").write_text("CUT 1-2")
    assert main(["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "file"), "--json"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("spec", ["{", "{}", "[1]", '{"src": 5}'])
def test_a_damaged_spec_is_an_ordinary_error(tmp_path, capsys, spec):
    folder = prepared(tmp_path, CUES)
    (folder / "spec.json").write_text(spec)
    assert main(["brief", str(folder)]) == 2
    assert "splitclip brief <video>" in capsys.readouterr().err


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


def test_names_keep_the_letters_of_every_language():
    assert file_name("打工") != file_name("离谱")
    assert file_name(" 给AI打工：第1集/a?.mp4 ") == "给AI打工-第1集-a-.mp4"
    assert file_name("Cafe\u0301") == "Café" and file_name("part-2") == "part-2" and file_name("con") == "clip-con"
    with pytest.raises(SplitclipError, match="part-2"):
        file_name("？！")


def test_the_editor_goes_on_with_the_answer_of_an_agent(tmp_path, monkeypatch, capsys):
    folder = prepared(tmp_path, CUES)
    (tmp_path / "a.txt").write_text("CUT 1-2 BOX 10,10,300,300\nCUT 2-4\n1|你好\n3|-\n", encoding="utf-8")
    assert main(["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "out"), "--name", "打工"]) == 0
    assert (tmp_path / "out" / "打工-9x16.mp4").is_file()
    monkeypatch.setenv("SPLITCLIP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("splitclip.app.serve", lambda v, port, browser, idle, tell, pid="": tell(f"[{v}]/{pid}", True))
    capsys.readouterr()
    assert main([str(folder), "--no-browser", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "[]/talk"
    project = json.loads((tmp_path / "home" / "talk" / "project.json").read_text(encoding="utf-8"))
    assert [(c["text"], c["translation"]) for c in project["cues"]] == [("Hello there.", "你好"), ("Full send.", "")]
    assert project["segments"][0] == {"start": 1.0, "end": 2.0, "layout": "crop", "pic_crop": [10, 10, 300, 300]}
    assert project["swap"] and project["picked"] and Path(project["video"]).is_file()
    assert main([str(folder), "--no-browser", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "[]/talk"  # the same project, with what was changed in it
    (tmp_path / "b.txt").write_text("CUT 2-4\n", encoding="utf-8")
    assert main(["cut", str(folder), str(tmp_path / "b.txt"), "-o", str(tmp_path / "out")]) == 0
    capsys.readouterr()
    assert main([str(folder), "--no-browser", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "[]/talk-2"  # another answer, another clip


def opened(tmp_path, monkeypatch, capsys, path):
    """What `splitclip path` opens: the project, what a new export of it would contain, and what the terminal says."""
    monkeypatch.setenv("SPLITCLIP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("splitclip.app.serve", lambda v, port, browser, idle, tell, pid="": tell(pid, True))
    capsys.readouterr()
    assert main([str(path), "--no-browser", "--json"]) == 0
    said = capsys.readouterr()
    folder = tmp_path / "home" / json.loads(said.out)["url"]
    project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    return project, parse_spec(build_spec(project)), said.err


@pytest.mark.parametrize("name", ["___.cut.json", "长" * 300 + ".cut.json"])
def test_a_name_that_no_clip_can_have_is_only_not_found(tmp_path, capsys, name):
    assert main(["cut", str(tmp_path), str(tmp_path / name)]) == 2
    assert capsys.readouterr().err.startswith("error: ")


def test_the_editor_opens_the_clip_made_last_and_names_the_others(tmp_path, monkeypatch, capsys):
    folder = prepared(tmp_path, CUES)
    for name, answer, shapes in (("", "CUT 1-2", ["1:1"]), ("打工 人", "CUT 2-4\n2|全部拉满", ["x", "9:16"])):
        (tmp_path / "a.txt").write_text(answer, encoding="utf-8")
        args = ["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "out"), "--name", name]
        assert main([*args, *(x for shape in shapes for x in ("--for", shape))]) == 0
    os.utime(folder / "cut.json")  # somebody saved it again, but it was not made again
    project, _, said = opened(tmp_path, monkeypatch, capsys, folder)
    assert (project["segments"][0]["start"], project["formats"]) == (2.0, ["16:9", "9:16"])
    assert project["name"].startswith("打工-人 (") and "This is 打工-人, the clip made last" in said
    assert said.splitlines()[1:] == [f"  splitclip {folder / 'cut.json'}"]
    project, _, said = opened(tmp_path, monkeypatch, capsys, folder / "cut.json")
    assert (project["segments"][0]["start"], project["formats"], said) == (1.0, ["1:1"], "")
    project, _, _ = opened(tmp_path, monkeypatch, capsys, folder / "打工 人.cut.json")  # the name as it was given
    assert project["segments"][0]["start"] == 2.0


def test_the_editor_opens_an_edited_clip_as_it_was_made(tmp_path, monkeypatch, capsys):
    folder = prepared(tmp_path, CUES)
    answer = "CUT 1-3 BOX 0,0,300,300\nCUT 3-6 CAM 0,0,400,400 SCREEN 500,0,1400,900\n1|你好\n2*|全部拉满\n3|再见"
    (tmp_path / "a.txt").write_text(answer, encoding="utf-8")
    args = ["cut", str(folder), str(tmp_path / "a.txt"), "-o", str(tmp_path / "out"), "--for", "1:1"]
    assert main([*args, "--name", "打工"]) == 0
    clip = folder / "打工.cut.json"
    data = json.loads(clip.read_text(encoding="utf-8"))
    first, second = (shot["subs"] for shot in data["shots"])
    first[0] |= {"text": "人工改过的字幕", "speaker": "Ann"}
    first[1]["emphasis"] = second[0]["emphasis"] = "red"
    second[1] = {"start": 1.5, "end": 2.5, "text": "只有这句"}
    data["shots"][0] |= {"context_tag": "Before", "layout": "fit"}
    data |= {"subtitle_size": "huge", "cover_at": 3.0}
    clip.write_text(json.dumps(data), encoding="utf-8")
    assert main(["cut", str(folder), str(clip), *args[3:]]) == 0
    assert [p.name for p in (tmp_path / "out").glob("*.mp4")] == ["打工-1x1.mp4"]  # the same clip, not a second one

    project, spec, said = opened(tmp_path, monkeypatch, capsys, folder)
    assert "speaker names" in said and "context tags" in said and "changes" not in said and said.count("\n") == 1
    del first[0]["speaker"], data["shots"][0]["context_tag"]
    made = parse_spec(data)
    assert [shot.subs for shot in spec.shots] == [shot.subs for shot in made.shots]
    assert [(shot.layout, shot.cam_crop, shot.scr_crop) for shot in spec.shots] == [
        ("fit", None, None), ("split", (0, 0, 400, 400), (500, 0, 1400, 900)),
    ]  # fmt: skip
    assert (spec.subtitle_size, spec.cover_at, project["formats"]) == ("huge", 3.0, ["1:1"])
    assert project["swap"] and project["cues"][0]["text"] == "Hello there."  # the words of the video are below


def test_the_editor_takes_over_title_music_speed_and_hidden_boxes(tmp_path, monkeypatch, capsys):
    folder = prepared(tmp_path, CUES)
    ffmpeg("-f", "lavfi", "-i", "sine=d=2", tmp_path / "song.wav")
    answer = f"TITLE 大字\nMUSIC {tmp_path / 'song.wav'}\nHIDE 0,0,99,99\nCUT 1-2.5\nCUT 2.5-4.5 x4\nCUT 4.5-7\n1|你好"
    (tmp_path / "a.txt").write_text(answer, encoding="utf-8")
    out = ["-o", str(tmp_path / "out"), "--name", "all"]
    assert main(["cut", str(folder), str(tmp_path / "a.txt"), *out]) == 0, capsys.readouterr()
    clip = folder / "all.cut.json"
    data = json.loads(clip.read_text(encoding="utf-8"))
    data["shots"][2]["hide"] = [[5, 5, 50, 50]]
    data["shots"][1]["subs"] = [{"start": 0.1, "end": 0.4, "text": "wait"}]
    (folder / "own.cut.json").write_text(json.dumps(data | {"title_until": 2}), encoding="utf-8")
    for name, boxes, missing in (("all", 1, []), ("own", 2, ["big words stay", "changes to the subtitles"])):
        project, spec, said = opened(tmp_path, monkeypatch, capsys, folder / f"{name}.cut.json")
        assert (project["bigwords"], len(project["hide"]), project["segments"][1]["speed"]) == ("大字", boxes, 4)
        kept = tmp_path / "home" / project["id"] / project["music"]["file"]
        assert kept.read_bytes() == (tmp_path / "song.wav").read_bytes() and project["music"]["name"] == "song.wav"
        assert [shot.speed for shot in spec.shots] == [1, 4, 1] and not spec.shots[1].subs
        assert all(words in said for words in missing) and bool(said) == bool(missing)
    (tmp_path / "song.wav").unlink()
    for name in ("all", "own"):  # as it was made, and edited
        project, _, said = opened(tmp_path, monkeypatch, capsys, folder / f"{name}.cut.json")
        assert project["music"] is None and "the music" in said
    projects = set((tmp_path / "home").iterdir())
    (tmp_path / "song.wav").write_bytes(b"no sound")
    clip.write_text(json.dumps(data | {"title": "x"}), encoding="utf-8")
    assert main([str(clip), "--no-browser"]) == 2
    assert set((tmp_path / "home").iterdir()) == projects


def test_an_edited_clip_keeps_which_language_is_on_top(tmp_path):
    folder = prepared(tmp_path, CUES)
    src = json.loads((folder / "spec.json").read_text())["src"]
    for answer, top in (("TOP original\n1|你好", "text"), ("ONLY translation\n1|你好", "translation"), ("", "text")):
        project = read_answer(f"CUT 1-4\n{answer}", SPEC, CUES)
        data = build_spec(project)
        data["shots"][0]["subs"][0]["text"] = "changed"
        (folder / "answer.txt").write_text(f"CUT 1-4\n{answer}", encoding="utf-8")
        (folder / "cut.json").write_text(json.dumps(data | {"src": src}))
        _, fields, lost = for_editor(folder, folder / "cut.json")
        assert not lost and fields["cues"][0][top] == "changed" and fields["single"] == ("ONLY" in answer)
        assert build_spec(project | fields)["shots"] == data["shots"]


def test_the_editor_shows_as_much_of_the_screen_as_the_clip(tmp_path):
    folder = prepared(tmp_path, CUES)
    answer = "CUT 1-2\nCUT 2-3 CAM 0,600,400,400\nCUT 3-4 FIT\nCAM 0,680,470,400\nSCREEN 500,60,1370,960"
    src = json.loads((folder / "spec.json").read_text())["src"]
    data = build_spec(read_answer(answer, SPEC | {"src": src}, CUES))
    (folder / "answer.txt").write_text(answer)
    (folder / "cut.json").write_text(json.dumps(data))
    for shapes, box in (("1:1 9:16", [500, 0, 1370, 1080]), ("16:9", [500, 60, 1370, 960])):
        (folder / "shapes.txt").write_text(shapes)
        _, fields, _ = for_editor(folder, folder / "cut.json")
        shots = build_spec({"id": "talk", "video": src} | fields)["shots"]
        assert [shot.get("scr_crop") for shot in shots] == [box, box, None]


def test_a_line_shown_twice_with_different_words_is_mentioned(tmp_path):
    folder = prepared(tmp_path, CUES)
    data = build_spec(read_answer("CUT 1-2\nCUT 1-4", SPEC, CUES))
    data["shots"][1]["subs"][0]["text"] = "changed"
    src = json.loads((folder / "spec.json").read_text())["src"]
    (folder / "cut.json").write_text(json.dumps(data | {"src": src}))
    _, fields, lost = for_editor(folder, folder / "cut.json")
    assert fields["cues"][0]["text"] == "Hello there." and "changes to the subtitles" in lost[0]


@pytest.mark.parametrize(
    ("said", "help_"),
    [
        ("ERROR: [Instagram] ab: empty response. Use --cookies-from-browser or --cookies for login", "wants a login"),
        ("ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed", "wants a login"),
        ("WARNING: x\nERROR: [generic] Unable to download: <urlopen error getaddrinfo failed>", "Check your internet"),
        ("ERROR: Unsupported URL: https://example.com/", "no video that splitclip can open"),
        ("ERROR: [BiliBili] 1: HTTP Error 412: Precondition Failed", "did not give out this video"),
    ],
)
def test_a_failed_download_says_what_to_do(said, help_):
    text = _why(said)
    assert help_ in text and "--cookies" not in text and text.count("\n") == 1


def test_doctor_notices_an_ffmpeg_that_lacks_something(monkeypatch):
    rows = {name: (ok, detail) for name, _, ok, detail in checkup()}
    assert rows["ffmpeg"][0] and rows["splitclip"][0] and "GB free" in rows["disk"][1]
    monkeypatch.setattr("splitclip.audit.TRIAL", "color=s=64x64,no_such_filter[v];sine[s]")
    rows = {name: (ok, detail) for name, _, ok, detail in checkup()}
    assert not rows["ffmpeg"][0] and "no_such_filter" in rows["ffmpeg"][1]


def test_a_second_try_after_a_failed_download_uses_the_same_folder(tmp_path, monkeypatch):
    video = Path(json.loads((prepared(tmp_path, CUES) / "spec.json").read_text())["src"])
    monkeypatch.setattr("splitclip.speech.engine", lambda model="": "fake")
    monkeypatch.setattr("splitclip.speech.transcribe", lambda *a, **k: CUES)

    def offline(url, dest):
        raise SplitclipError("offline")

    monkeypatch.setattr("splitclip.ingest.download", offline)
    with pytest.raises(SplitclipError, match="offline"):
        brief("https://example.com/abc", tmp_path / "new")
    monkeypatch.setattr("splitclip.ingest.download", lambda url, dest: dest.write_bytes(video.read_bytes()))
    assert brief("https://example.com/abc", tmp_path / "new").folder == tmp_path / "new" / "abc"
