import array
import json
import math
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from splitclip import fonts, overlay, srt
from splitclip.audit import audit
from splitclip.cli import build_parser, main
from splitclip.errors import SplitclipError
from splitclip.formats import SIZES
from splitclip.media import MediaInfo, _probe_with_ffmpeg, ffmpeg, probe, require
from splitclip.render import Canvas, aspect_crop, check_text, close_gaps, follows, render, shown
from splitclip.spec import TEXT_SIZES, Shot, Sub, parse_spec


@pytest.mark.parametrize("box", [(0, 734, 438, 346), (440, 60, 1200, 900), (100, 0, 200, 1000)])
def test_aspect_crop_stays_inside_the_box_and_matches_the_panel(box):
    x, y, w, h = aspect_crop(box, 1080, 856)
    assert box[0] <= x and x + w <= box[0] + box[2]
    assert box[1] <= y and y + h <= box[1] + box[3]
    assert w / h == pytest.approx(1080 / 856, rel=0.02)


@pytest.mark.ffmpeg
def test_wrap_keeps_words_whole_and_loses_nothing():
    text = "Buddy, we are making a REAL game out here"
    lines = overlay.wrap(text, 50, 400)
    assert len(lines) > 1 and " ".join(lines) == text
    zh = "这是一句很长很长的中文字幕，需要自动换行，才能放得下。"
    lines = overlay.wrap(zh, 50, 400)
    assert "".join(lines) == zh
    assert not any(line[0] in "，。" for line in lines)


@pytest.mark.ffmpeg
@pytest.mark.parametrize("length", [5, 30, 60])
def test_subtitles_never_touch_the_edges(length):
    img = overlay.subtitle(Sub(0, 1, "字" * length, "word " * length, "AI"), 1080, 180)
    left, top, right, bottom = img.getbbox()
    assert left > 0 and top > 0 and right < 1080 and bottom < 180


LONG_WORDS = [
    "N" + "O" * 42,
    "ha" * 30,
    "https://www.example.com/watch?v=dQw4w9WgXcQ&list=PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf",
    "NOOOO" + "!" * 90,
    "啊" * 20 + "！" * 20,
    "My dog said w" + "o" * 50 + "f and left",
]


@pytest.mark.parametrize("word", LONG_WORDS)
def test_a_word_wider_than_the_row_stays_inside_the_picture(word):
    for width in (1080, 1920):
        for scale in (1, 1.3, 1.6):
            for sub in (Sub(0, 1, word, "short"), Sub(0, 1, "短", word), Sub(0, 1, word * 2, word, "AI")):
                left, _, right, _ = overlay.subtitle(sub, width, 200, True, scale).getbbox()
                assert left > 0 and right < width
    assert overlay.tag(word, 1024).width <= 1080 - 28
    size, rows = overlay.fit(word, 990, 50, 36)
    assert (size, "".join(rows).replace(" ", "")) == (36, word.replace(" ", "")) and len(rows) > 1


def test_a_long_word_shrinks_before_it_breaks():
    size, rows = overlay.fit("N" + "O" * 25, 990, 50, 36)
    assert 36 < size < 50 and len(rows) == 1
    _, rows = overlay.fit("N" + "O" * 42, 990, 50, 36)
    assert abs(len(rows[0]) - len(rows[1])) <= 1  # two even rows
    assert all(row[0] != "\u0301" for row in overlay.wrap("e\u0301" * 60, 36, 300))  # an accent stays on its letter


@pytest.mark.ffmpeg
def test_unreadably_long_subtitles_are_refused():
    with pytest.raises(SplitclipError, match="too long"):
        overlay.subtitle(Sub(0, 1, "字" * 200, "word " * 200), 1080, 180)


def test_wide_clips_have_bigger_letters():
    text = Sub(0, 1, "字幕", "a translation")
    heights = []
    for ratio in ("9:16", "16:9"):
        canvas = Canvas.of(ratio)
        for scale in map(canvas.text_scale, TEXT_SIZES):
            room = canvas.fit(1920, 1080, scale)[3].height
            box = overlay.subtitle(text, canvas.width, room, scale=scale).getbbox()
            heights.append(box[3] - box[1])
    tall, wide = heights[:3], heights[3:]
    assert all(w == pytest.approx(1.25 * t, rel=0.06) for t, w in zip(tall, wide, strict=True))


@pytest.mark.ffmpeg
def test_text_is_checked_against_the_panel_it_gets(tmp_path):
    src, info = tmp_path / "wide.mp4", MediaInfo(1920, 1080, 60, True)
    src.touch()
    words = "Buddy we are making a real game out here and it is going to be so good. " * 5
    shot = {"src": str(src), "start": 0, "end": 5, "layout": "fit"}
    shot["subs"] = [{"start": 0, "end": 5, "text": words}]
    for size, scale in TEXT_SIZES.items():
        spec = {"id": "x", "subtitle_size": size, "shots": [shot]}
        spec = parse_spec(spec)
        try:
            room = Canvas.of("9:16").fit(info.width, info.height, scale)[3].height
            overlay.subtitle(spec.shots[0].subs[0], 1080, room, scale=scale)
        except SplitclipError:
            with pytest.raises(SplitclipError, match="too long"):
                check_text(spec, "9:16", {src: info})
        else:
            check_text(spec, "9:16", {src: info})


def test_big_letters_break_into_two_even_rows():
    rows = overlay.halves("one two three four five six", 40, 400)
    assert rows == ["one two three", "four five six"]
    assert "".join(overlay.halves("这句话，要分成两行才好看", 40, 400)) == "这句话，要分成两行才好看"
    assert overlay.halves("Supercalifragilistic", 40, 400) == ["Supercalifragilistic"]


@pytest.mark.parametrize(
    ("rows", "width"),
    [
        (["我们先说结论，", "这个东西一共花了三百块"], 990),
        (["我们先说结论 ", "这个东西一共花了三百块"], 990),  # a space in place of the comma
        (["我们先说结论，这个", "东西一共花了三百块"], 520),  # after the comma, the second row would be too long
        (["好，这个东西", "一共花了三百块"], 990),  # and here the first one very short
        (["Give me a second, ", "I will open the door for you"], 990),
    ],
)
def test_two_rows_break_at_a_pause(rows, width):
    assert overlay.halves("".join(rows), 50, width) == [row.strip() for row in rows]


def test_rows_never_break_inside_a_word_or_number():
    for text in ("Я совсем не знаю что делать", "오늘은 정말 좋은 날씨라서 갔어요", "I said we don’t need any of it"):
        _, face = fonts.pick(text)
        longest = math.ceil(max(map(fonts.load(40, face).getlength, text.split())))
        for width in range(longest, 600, 30):
            assert " ".join(overlay.wrap(text, 40, width, face)) == text
        assert " ".join(overlay.halves(text, 40, 990, face)) == text
    for number in ("1280块", "42.5%", "一百二十八"):
        for before in range(3, 12):
            text = "这一整套设备大概要花掉"[:before] + number + "左右才能买到"
            assert any(number in row for row in overlay.halves(text, 40, 990))


def test_small_letters_do_not_leave_one_word_alone():
    size, rows = overlay.fit("We should go to the store before it closes, because there is no milk", 600, 32, 24)
    assert (size, rows) == (24, ["We should go to the store before it closes,", "because there is no milk"])


def test_bigger_letters_still_fit_their_panel():
    def height(text, scale, room=180):
        box = overlay.subtitle(Sub(0, 1, text, "a translation"), 1080, room, scale=scale).getbbox()
        return box[3] - box[1]

    assert height("字幕", 1.0) < height("字幕", 1.3) < height("字幕", 1.6)
    assert height("很长的一句字幕" * 8, 1.6) <= 180
    source = MediaInfo(1920, 1080, 10.0, True)
    for ratio in SIZES:
        canvas = Canvas.of(ratio)
        for scale in map(canvas.text_scale, TEXT_SIZES):
            w, h, top, panel, on_picture = canvas.fit(source.width, source.height, scale)
            assert top >= 0 and panel.y + panel.height <= canvas.height
            assert on_picture or panel.y >= top + h


@pytest.mark.ffmpeg
def test_demo_renders_and_passes_the_audit(demo_dir, tmp_path, capsys):
    assert main(["render", str(demo_dir / "demo.json"), "-o", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    info = probe(tmp_path / "demo.mp4")
    assert (info.width, info.height, info.has_audio) == (1080, 1920, True)
    assert info.duration == pytest.approx(10.5, abs=0.05)
    assert all((tmp_path / f"demo.{ext}").stat().st_size for ext in ("srt", "cover.jpg", "sheet.jpg"))
    assert result["video"].endswith("demo.mp4")
    assert audit(tmp_path / "demo.mp4").problems == []


@pytest.mark.ffmpeg
def test_a_clip_without_words_for_another_editor(demo_dir, tmp_path, capsys):
    spec = json.loads((demo_dir / "demo.json").read_text(encoding="utf-8"))
    assert main(["render", str(demo_dir / "demo.json"), "-o", str(tmp_path), "--clean", "--json"]) == 0
    video, first, second = files = [Path(f) for f in json.loads(capsys.readouterr().out)]
    assert sorted(files) == sorted(tmp_path.iterdir())
    assert probe(video).duration == pytest.approx(sum(s["end"] - s["start"] for s in spec["shots"]), abs=0.1)
    cues = [srt.parse(f.read_text(encoding="utf-8")) for f in (first, second)]
    assert all(len(cue.lines) == 1 for language in cues for cue in language)
    pairs = [(sub["text"], sub.get("translation")) for shot in spec["shots"] for sub in shot["subs"]]
    assert [c.lines[0].split("：")[-1] for c in cues[0]] == [text for text, _ in pairs]  # some name the speaker
    assert [c.lines[0] for c in cues[1]] == [other for _, other in pairs if other]

    # Where the words would be, there is nothing.
    main(["render", str(demo_dir / "demo.json"), "-o", str(tmp_path / "words")])
    at = str(cues[0][0].start + 0.3)
    pictures = [
        subprocess.run(
            [require("ffmpeg"), "-v", "error", "-ss", at, "-i", f, "-frames:v", "1", "-f", "rawvideo", "-"],
            capture_output=True,
            check=True,
        ).stdout
        for f in (video, tmp_path / "words" / "demo.mp4")
    ]
    changed = sum(abs(a - b) > 90 for a, b in zip(*pictures, strict=True)) / len(pictures[0])
    assert 0.002 < changed < 0.1


@pytest.mark.ffmpeg
def test_very_short_shots_join_without_a_wrong_time(tmp_path):
    """The shots are joined without a second encode, so every one has to begin where the last one ended."""
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=60:d=2", "-f", "lavfi", "-i", "sine=d=2", tmp_path / "a.mkv")
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:r=24:d=2", tmp_path / "silent.mkv")
    looks = [{"layout": "fit"}, {"layout": "crop", "pic_crop": [0, 0, 100, 100], "bw": True}]
    looks.append({"layout": "split", "cam_crop": [0, 0, 60, 60], "scr_crop": [60, 0, 100, 120]})
    lengths = [1, 4, 2, 1, 7, 3]
    shots = [
        {"src": ("a.mkv", "silent.mkv")[i % 2], "start": i / 10, "end": round(i / 10 + n / 30, 4), **looks[i % 3]}
        for i, n in enumerate(lengths)
    ]
    video = render(parse_spec({"id": "a", "shots": shots}, tmp_path), tmp_path).video
    read = [require("ffmpeg"), "-v", "warning", "-i", str(video)]
    copied = subprocess.run([*read, "-c", "copy", "-f", "framecrc", "-"], capture_output=True, text=True, check=True)
    packets = [line.split(",") for line in copied.stdout.splitlines() if line[0] != "#"]
    times = [(int(dts), int(pts)) for stream, dts, pts, *_ in packets if int(stream) == 0]
    step = times[1][0]
    assert times == [(i * step, i * step) for i in range(sum(lengths))]
    decoded = subprocess.run([*read, "-f", "null", "-"], capture_output=True, text=True, check=True)
    assert not copied.stderr and not decoded.stderr


@pytest.mark.ffmpeg
def test_all_sources_get_the_same_kind_of_colours(tmp_path):
    """One red, written in the ways that files from phones, old cameras and screen recorders have it."""
    ways = {"new": ("bt709", "tv", "bt709"), "old": ("bt601", "tv", "smpte170m"), "full": ("bt601", "pc", "bt470bg")}
    ways["unlabelled"] = ("bt709", "tv", "unknown")
    for name, (matrix, levels, label) in ways.items():
        ffmpeg("-f", "lavfi", "-i", "color=0xC83C3C:s=1280x720:r=10:d=1", "-vf",
               f"format=gbrp,scale=out_color_matrix={matrix}:out_range={levels},format=yuv420p,"
               f"setparams=colorspace={label}:range={levels}", "-c:v", "libx264", tmp_path / f"{name}.mp4")  # fmt: skip
    ffmpeg("-f", "lavfi", "-i", "color=0xC83C3C:s=1280x720:r=10:d=1,format=bgr0", "-c:v", "ffv1", tmp_path / "rgb.mkv")
    files = [*(f"{name}.mp4" for name in ways), "rgb.mkv"]
    shots = [{"src": f, "start": 0, "end": 0.1, "layout": "fit"} for f in files]
    video = render(parse_spec({"id": "a", "format": "16:9", "shots": shots}, tmp_path), tmp_path).video
    read = [require("ffmpeg"), "-v", "error", "-i", str(video)]
    raw = subprocess.run([*read, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    size = 1920 * 1080
    for at in range(0, len(raw), size * 3 // 2):
        assert [raw[at + i] for i in (0, size, size * 5 // 4)] == pytest.approx([92, 114, 189], abs=3)
    stream = [*read, "-c", "copy", "-bsf:v", "h264_mp4toannexb", "-an", "-f", "h264", "-"]
    units = subprocess.run(stream, capture_output=True, check=True).stdout.split(b"\0\0\1")[1:]
    assert len({unit.rstrip(b"\0") for unit in units if unit[0] & 31 in (7, 8)}) == 2  # one description for all


def test_shots_that_touch_meet_exactly():
    cuts = [1, 1.703, 2.411, 3.09, 3.8, 4.533]
    shots = [{"src": "a.mp4", "start": a, "end": b, "layout": "fit"} for a, b in zip(cuts, cuts[1:], strict=False)]
    shots += [{**shots[0], "start": 9, "end": 10}, {**shots[0], "src": "b.mp4", "start": 10, "end": 11}]
    *talk, jump, other = close_gaps(parse_spec({"id": "a", "shots": shots})).shots
    assert all(b.start == pytest.approx(a.start + a.duration) for a, b in zip(talk, talk[1:], strict=False))
    assert all(abs(shot.start - cut) <= 0.5 / 30 + 1e-6 for shot, cut in zip(talk, cuts, strict=False))
    assert (jump.start, other.start) == (9, 10)
    assert not follows(talk[-1], jump) and not follows(jump, other)


@pytest.mark.ffmpeg
def test_the_sound_dips_at_a_cut_but_not_where_shots_touch(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "color=s=160x90:r=30:d=5", "-f", "lavfi", "-i", "sine=f=300:d=5", tmp_path / "a.mp4")
    shots = [{"start": a, "end": b, "layout": "fit"} for a, b in ((0.5, 1.21), (1.21, 2), (3, 4))]
    video = render(parse_spec({"id": "b", "src": "a.mp4", "shots": shots}, tmp_path), tmp_path).video
    read = [require("ffmpeg"), "-v", "error", "-i", str(video), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]
    sound = array.array("h", subprocess.run(read, capture_output=True, check=True).stdout)

    def loud(at: float) -> float:
        return math.hypot(*sound[round(at * 48000) - 240 : round(at * 48000) + 240])

    touch, cut = 21 / 30, 45 / 30
    assert loud(touch) > 0.8 * loud(touch - 0.2)
    assert loud(cut) < 0.5 * loud(cut - 0.2)


@pytest.mark.ffmpeg
def test_silent_still_source(tmp_path):
    """No audio track, a still in the bottom panel, and an odd size."""
    src = tmp_path / "in.mp4"
    cmd = [require("ffmpeg"), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1278x718:r=25:d=3"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(src)], check=True)
    shot = {"start": 0.5, "end": 2.5, "cam_crop": [0, 0, 400, 300], "scr_crop": [100, 100, 900, 600]}
    spec = tmp_path / "s.json"
    spec.write_text(json.dumps({"id": "s", "src": "in.mp4", "shots": [{**shot, "scr_still_at": 1}]}))
    assert main(["render", str(spec), "-o", str(tmp_path)]) == 0
    info = probe(tmp_path / "s.mp4")
    assert info.has_audio and info.duration == pytest.approx(2.0, abs=0.05)
    found = "\n".join(audit(tmp_path / "s.mp4").problems)
    assert "silence" in found and "no cues" in found


@pytest.mark.ffmpeg
def test_ingest_writes_a_spec_that_renders(demo_dir, tmp_path, monkeypatch):
    monkeypatch.delenv("SPLITCLIP_WHISPER_MODEL", raising=False)
    args = ["ingest", str(demo_dir / "demo-source.mp4"), "-o", str(tmp_path), "--id", "x"]
    assert main(args) == 0
    assert main(["validate", str(tmp_path / "x/spec.json")]) == 0
    assert main(args) == 2, "an edited spec must not be overwritten"
    assert main([*args, "--force"]) == 0


def _render_beside_source(folder, src, *extra):
    spec = folder / "talk.json"
    spec.write_text(json.dumps({"id": "talk", "src": src, "shots": [{"start": 0, "end": 1, "layout": "fit"}]}))
    return main(["render", str(spec), "-o", ".", *extra])


@pytest.mark.parametrize(
    ("src", "extra"),
    [
        ("talk.mp4", []),
        ("talk.srt", []),
        ("talk.cover.jpg", []),
        ("talk.sheet.jpg", []),
        ("talk-16x9.mp4", ["--for", "tiktok", "--for", "bilibili"]),
    ],
)
def test_render_never_overwrites_a_source(tmp_path, monkeypatch, capsys, src, extra):
    monkeypatch.chdir(tmp_path)
    (tmp_path / src).write_bytes(b"original")
    assert _render_beside_source(tmp_path, src, *extra) == 2
    assert "would overwrite the source video" in capsys.readouterr().err
    assert (tmp_path / src).read_bytes() == b"original"
    assert {p.name for p in tmp_path.iterdir()} == {src, "talk.json"}


@pytest.mark.parametrize(("link", "target"), [("talk.mp4", "original.mp4"), ("original.mp4", "talk.mp4")])
def test_render_never_overwrites_a_source_through_a_symlink(tmp_path, monkeypatch, capsys, link, target):
    monkeypatch.chdir(tmp_path)
    (tmp_path / target).write_bytes(b"original")
    try:
        (tmp_path / link).symlink_to(tmp_path / target)
    except OSError:
        pytest.skip("this system does not allow symlinks")
    assert _render_beside_source(tmp_path, "original.mp4") == 2
    assert "would overwrite the source video" in capsys.readouterr().err
    assert (tmp_path / target).read_bytes() == b"original"


def test_errors_are_json_when_asked(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"id": "a", "shots": []}')
    assert main(["validate", str(bad), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["problems"]
    assert main(["validate", str(tmp_path / "missing.json")]) == 2


def test_every_canvas_adds_up():
    info = MediaInfo(1920, 1080, 1.0, True)
    assert [(p.y, p.height) for p in Canvas.of("9:16").split()] == [(0, 856), (856, 180), (1036, 884)]
    for ratio in SIZES:
        canvas = Canvas.of(ratio)
        cam, bar, screen = canvas.split()
        assert cam.height + bar.height + screen.height == canvas.height
        assert cam.height % 2 == screen.height % 2 == 0
        for source in (info, MediaInfo(1080, 1920, 1.0, True), MediaInfo(640, 480, 1.0, True)):
            w, h, top, subs, over = canvas.fit(source.width, source.height)
            assert top >= 0 and top + h <= canvas.height and w <= canvas.width
            assert subs.y + subs.height <= canvas.height


@pytest.mark.parametrize("box", [(420, 0, 1080, 1080), (656, 0, 608, 1080), (100, 501, 1701, 61), (801, 100, 107, 901)])
def test_a_part_of_the_picture_is_shown_whole(box):
    info = MediaInfo(1920, 1080, 1.0, True)
    for ratio in SIZES:
        canvas, shot = Canvas.of(ratio), Shot("a", Path("v.mp4"), 0, 1, "crop", pic_crop=box)
        x, y, w, h = shown(shot, info, canvas)
        assert (x, y, w, h) == ((0, 0, 1920, 1080) if canvas.wide else (*box[:2], box[2] // 2 * 2, box[3] // 2 * 2))
        width, height, top, words, on_picture = canvas.fit(w, h, 1.3)
        assert width / height == pytest.approx(w / h, rel=0.03)
        assert canvas.width - width < 2 or canvas.height - height < 3  # as large as it fits
        assert top >= 0 and top + height <= canvas.height
        assert on_picture or words.y >= top + height


@pytest.mark.ffmpeg
def test_a_part_of_a_stretched_picture(tmp_path):
    """The box counts in the pixels people see: here the right half, which is blue."""
    left, right = "color=red:s=320x360:r=10:d=1", "color=blue:s=320x360:r=10:d=1"
    ffmpeg("-f", "lavfi", "-i", left, "-f", "lavfi", "-i", right, "-filter_complex", "hstack,setsar=2/1",
           "-c:v", "ffv1", tmp_path / "in.mkv")  # fmt: skip
    shot = {"start": 0, "end": 0.5, "layout": "crop", "pic_crop": [640, 0, 360, 360]}
    spec = parse_spec({"id": "a", "src": "in.mkv", "shots": [shot]}, tmp_path)
    with Image.open(render(spec, tmp_path).cover) as cover:
        above, *picture, below = (cover.getpixel((x, y)) for x, y in ((540, 400), (20, 440), (1060, 1480), (540, 1520)))
    assert max(*above, *below) < 20
    assert all(blue > 200 and red < 40 for red, _, blue in picture)


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("name", "size"), [("xiaohongshu", (1080, 1440)), ("bilibili", (1920, 1080)), ("1:1", (1080, 1080))]
)
def test_one_spec_renders_for_other_platforms(demo_dir, tmp_path, name, size):
    assert main(["render", str(demo_dir / "demo.json"), "-o", str(tmp_path), "--for", name]) == 0
    info = probe(tmp_path / "demo.mp4")
    assert (info.width, info.height) == size
    assert audit(tmp_path / "demo.mp4").problems == []


def test_platform_names_can_be_capitalised():
    args = build_parser().parse_args(["render", "demo.json", "--for", "Bilibili", "--for", "TikTok"])
    assert args.formats == ["bilibili", "tiktok"]


@pytest.mark.ffmpeg
def test_probe_without_ffprobe(demo_dir):
    video = demo_dir / "demo-source.mp4"
    a, b = probe(video), _probe_with_ffmpeg(video)
    assert (a.width, a.height, a.has_audio) == (b.width, b.height, b.has_audio)
    assert a.duration == pytest.approx(b.duration, abs=0.05)
