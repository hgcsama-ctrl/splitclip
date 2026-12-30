import array
import json
import math
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from splitclip import fonts, overlay, srt
from splitclip.audit import audit
from splitclip.cli import build_parser, main
from splitclip.errors import SplitclipError
from splitclip.formats import SIZES
from splitclip.media import MediaInfo, _probe_with_ffmpeg, ffmpeg, probe, require
from splitclip.render import (
    Canvas,
    _signs,
    aspect_crop,
    check_text,
    close_gaps,
    follows,
    goes_on,
    render,
    render_clean,
    save_cover,
    shown,
)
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


def _rows(picture, colour=overlay.YELLOW):
    """Where a colour begins and ends in a picture, from top to bottom, beside two big letters in the middle."""
    x = picture.width // 2 - (97 if picture.width == 1920 else 78)  # a wide picture has bigger ones
    near = [
        max(abs(a - b) for a, b in zip(picture.getpixel((x, y))[:3], colour, strict=True)) < 40
        for y in range(picture.height)
    ]
    edges = [y for y in range(1, len(near)) if near[y] != near[y - 1]]
    return [(a, b) for a, b in zip(edges[::2], edges[1::2], strict=False) if b - a > 5]


def test_big_words_have_a_block_for_each_row():
    def rows(text, width=990, scale=1.0):
        image = overlay.title(text, width, scale)
        assert image.width <= width
        clear = [image.getpixel((image.width // 2, y))[3] < 128 for y in range(image.height)]
        return 1 + sum(a < b for a, b in zip(clear, clear[1:], strict=False)), image

    one, small = rows("短短的")
    assert (one, small.height) == (1, 91) and small.getpixel((small.width // 2, 3)) == (*overlay.YELLOW, 255)
    assert [rows(text)[0] for text in ("第一行\n第二行", "a\nb\nc", "这是很长的一行字，再长一点就要分成两行了")] == [
        2,
        3,
        2,
    ]
    assert rows("短短的", 1830, 1.25)[1].height > 91  # a wide clip
    assert rows("字" * 60)[0] == 3 and rows("字" * 60)[1].height < 3 * 91  # smaller letters
    assert rows("O" * 60)[0] <= 3
    assert rows("弹幕！当场笑疯了最后！一遍！！怎么三国王又有两个又当场这说好的错的最后棋盘顶得住了吗他")[0] == 3
    assert overlay.title("😂", 990) is None and rows("好😂\n😂")[0] == 1
    with pytest.raises(SplitclipError, match="does not fit in 3 rows"):
        overlay.title("字" * 99, 990)
    spec = parse_spec(
        {"id": "a", "src": "v.mp4", "title": "字" * 99, "shots": [{"start": 0, "end": 1, "layout": "fit"}]}
    )
    with pytest.raises(SplitclipError, match="does not fit in 3 rows"):
        check_text(spec, "9:16")


def test_big_words_break_at_a_pause():
    face = fonts.find_font()
    for rows in (
        ["第一句话说完了：", "第二句话要长一点点，", "第三句话也不算短"],
        ["第一句话说完了，后面这句", "没有停顿也放不下的话很长很长"],
        ["It costs 3.50 dollars,", "but that is not a lot"],
        ["One. Two. Three.", "And then a longer one"],
    ):
        text = ("" if rows[0][-1] > "z" else " ").join(rows)
        found = overlay._even(text, 64, 938, face, 3)
        assert "".join(found) == "".join(rows) and (rows[0][-1] not in "：,." or found == rows)


@pytest.fixture(scope="module")
def counting(tmp_path_factory):
    """12 seconds that get brighter all the time, on both sides of a box full of letters, with a click every second."""
    video = tmp_path_factory.mktemp("counting") / "count.mp4"
    words = video.with_name("words.png")
    image = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(image).multiline_text((5, 5), "\n".join(["secret words 123"] * 8), "black", font=fonts.load(28))
    image.save(words)
    ffmpeg(
        "-f", "lavfi", "-i", "color=white:s=1280x720:r=30:d=12",
        "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,1),0.01),0.5,0.02*sin(2*PI*440*t))':s=48000:d=12",
        "-i", words, "-filter_complex", "[0]fade=in:0:360[a];[a][2]overlay=600:200,format=yuv420p[v]",
        "-map", "[v]", "-map", "1:a", video,
    )  # fmt: skip
    return video


def _picture(video, at, out):
    """The frame that comes at `at`, or the one after it."""
    ffmpeg("-ss", f"{max(0, at - 0.004):.3f}", "-i", video, "-frames:v", "1", "-update", "1", out)
    with Image.open(out) as image:
        return image.convert("RGB")


def _sound(video):
    read = [require("ffmpeg"), "-v", "error", "-i", str(video), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]
    return array.array("h", subprocess.run(read, capture_output=True, check=True).stdout)


@pytest.mark.ffmpeg
def test_a_part_runs_faster_and_the_rest_stays_in_step(counting, tmp_path):
    shots = [
        {"start": 0.5, "end": 2.3, "subs": [{"start": 1, "end": 1.5, "text": "one"}]},
        {"start": 2.3, "end": 9.62, "speed": 7, "subs": [{"start": 0.5, "end": 0.9, "text": "wait"}]},
        {"start": 9.62, "end": 11.5, "subs": [{"start": 0.38, "end": 1, "text": "two"}]},
    ]
    spec = parse_spec({"id": "a", "src": str(counting), "layout": "fit", "shots": shots})
    assert [shot.start for shot in close_gaps(spec).shots] == [0.5, 2.3, 9.62]
    made = render(spec, tmp_path)
    frames = [54, 31, 56]
    assert [shot.frames for shot in spec.shots] == frames
    info, sound = probe(made.video), _sound(made.video)
    assert info.duration == pytest.approx(sum(frames) / 30, abs=0.02)
    assert len(sound) == pytest.approx(sum(frames) * 1600, abs=1024)
    # The picture: each second of the source is brighter by 1/12.
    for at, second in (
        (0, 0.5),
        (1.7, 2.2),
        (1.8, 2.3),
        (2.3, 2.3 + 0.5 * 7.0839),
        (2.8, 9.38),
        (2.84, 9.627),
        (4, 10.787),
    ):
        shade = _picture(made.video, at, tmp_path / "at.png").getpixel((60, 960))[1]
        assert shade / 255 * 12 == pytest.approx(second, abs=0.13), at
    # The sound: a click at every whole second, nothing at all in the fast part.
    limit = max(sound) / 2
    loud = [i for i, x in enumerate(sound) if x > limit]
    clicks = [b / 48000 for a, b in zip([-9999, *loud], loud, strict=False) if b - a > 2000]
    after = 85 / 30
    assert clicks == pytest.approx([0.5, 1.5, after + 0.38, after + 1.38], abs=0.002)
    assert max(map(abs, sound[round(1.85 * 48000) : round((after - 0.05) * 48000)])) < 4
    cues = srt.parse(made.srt.read_text(encoding="utf-8"))
    assert [c.start for c in cues] == pytest.approx([1, 2.3, after + 0.38], abs=0.001)
    assert "silence" not in " ".join(audit(made.video, silent=spec.silent()).problems)
    # Two triangles and ×7 tell that it runs faster.
    corners = [_picture(made.video, at, tmp_path / "at.png").crop((28, 680, 180, 760)).tobytes() for at in (2, 1)]
    yellow = [sum(r > 150 and b < 90 for r, b in zip(rgb[::3], rgb[2::3], strict=True)) for rgb in corners]
    assert yellow[0] > 200 and yellow[1] == 0


@pytest.mark.ffmpeg
def test_big_words_go_on_over_other_layouts_and_are_on_the_cover_once(counting, tmp_path):
    boxes = {"layout": "split", "cam_crop": [0, 0, 600, 480], "scr_crop": [600, 0, 600, 480]}
    shots = [{"start": 0, "end": 1, **boxes, "context_tag": "a long label that is as wide as the big words"}]
    shots += [{"start": 1, "end": 2, "layout": "fit"}, {"start": 2, "end": 3, **boxes, "context_tag": "label"}]
    data = {"id": "a", "src": str(counting), "title": "两行\n大字", "title_until": 1.5, "shots": shots, "cover_at": 0.3}
    spec = parse_spec(data)
    made = render(spec, tmp_path)

    def rows(at):
        return _rows(_picture(made.video, at, tmp_path / "at.png"))

    screen = Canvas.of("9:16").split()[2].y
    first, second, gone = rows(0.9), rows(1.45), rows(1.52)
    assert len(first) == len(second) == 2 and not gone and not rows(2.5)
    assert screen < first[0][0] < screen + 40 and first[-1][1] < screen + 300
    assert second[0][0] > 300 and second[-1][1] < 660  # in the black, over a picture that starts at 656
    # The cover has them once, at any moment. There a label may already be in their place.
    for at in (0.3, 1.45, 1.499, 1.5, 1.52, 2.5):
        save_cover(spec, "9:16", made.video, at, tmp_path / "cover.jpg", {counting: probe(counting)})
        with Image.open(tmp_path / "cover.jpg") as cover:
            found = _rows(cover)
            assert len(found) == 2 and found[1][0] - found[0][0] == pytest.approx(101, abs=3), at
    with Image.open(made.cover) as cover:
        assert len(_rows(cover)) == 2
    # Without them there is nothing to see in a version for another editor.
    [clean, *_] = render_clean(spec, tmp_path / "clean")
    assert not _rows(_picture(clean, 0.5, tmp_path / "at.png"))
    for ratio in ("16:9", "3:4"):
        video = render(spec, tmp_path, ratio=ratio, name=ratio.replace(":", "x")).video
        assert len(_rows(_picture(video, 1.45, tmp_path / "at.png"))) == 2 and probe(video).width == SIZES[ratio][0]


@pytest.mark.ffmpeg
def test_nobody_can_read_what_is_hidden(counting, tmp_path):
    box = [600, 200, 400, 300]
    boxes = {"layout": "split", "cam_crop": [600, 200, 400, 300], "scr_crop": [600, 180, 400, 330]}
    looks = [
        {"layout": "fit"},
        {"layout": "crop", "pic_crop": [500, 100, 600, 600]},
        boxes,
        {**boxes, "scr_still_at": 9},
    ]
    shots = [{"start": 6, "end": 6.1, **look} for look in looks]
    pictures = {}
    for name, hide in (("open", []), ("hidden", [box])):
        spec = parse_spec({"id": name, "src": str(counting), "shots": shots, "hide": hide})
        for ratio in ("9:16", "16:9"):
            video = render(spec, tmp_path, ratio=ratio, name=f"{name}-{ratio[-1]}").video
            pictures[name, ratio] = [_picture(video, at / 10 + 0.02, tmp_path / "at.png") for at in range(len(looks))]

    def edges(picture, x0, y0, x1, y1):
        """How many steps from dark to light there are along the rows of a box."""
        part = picture.convert("L").crop((x0, y0, x1, y1))
        data, w = part.tobytes(), part.width
        return sum(abs(data[i] - data[i - 2]) > 60 for i in range(2, len(data)) if i % w > 1) / part.height

    for ratio, places in (
        ("9:16", [(520, 835, 830, 1070), (190, 610, 880, 1100), (100, 100, 980, 750), (100, 1150, 980, 1850)]),
        ("16:9", [(910, 310, 1490, 740)] * 2),
    ):
        order = [0, 1, 2, 3] if ratio == "9:16" else [0, 3]
        for n, place in zip(order, places, strict=True):
            assert edges(pictures["open", ratio][n], *place) > 3, (ratio, n)
            assert edges(pictures["hidden", ratio][n], *place) < 0.5, (ratio, n)
    # Beside the box nothing changes.
    before, after = (pictures[name, "16:9"][0].crop((0, 0, 800, 1080)).tobytes() for name in ("open", "hidden"))
    assert max(abs(a - b) for a, b in zip(before[::97], after[::97], strict=True)) < 6


@pytest.mark.ffmpeg
def test_music_is_as_long_and_as_loud_as_it_should_be(counting, tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=f=330:d=2.013", "-af", "volume=0.5", tmp_path / "song.wav")
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=8", tmp_path / "silent.mp4")
    data = {"id": "alone", "src": "silent.mp4", "layout": "fit", "shots": [{"start": 0, "end": 8}]}
    data["music"] = {"src": "song.wav", "start": 0.5}
    alone = render(parse_spec(data, tmp_path), tmp_path).video
    sound = _sound(alone)
    assert len(sound) == pytest.approx(8 * 48000, abs=1024)
    assert audit(alone).loudness == pytest.approx(-18, abs=1) and "silence" not in " ".join(audit(alone).problems)
    steps = [abs(a - b) for a, b in zip(sound, sound[1:], strict=False)]
    assert max(steps) < 1.1 * sorted(steps)[len(steps) * 999 // 1000]  # it starts again four times without a click
    loud = [max(map(abs, sound[round(at * 48000) :][:2400])) for at in (0, 4, 7.2, 7.94)]
    assert loud[0] < loud[1] / 2 and loud[2] < loud[1] and loud[3] < loud[1] / 10

    shots = [{"start": 0, "end": 3}, {"start": 3, "end": 9, "speed": 4}, {"start": 9, "end": 12}]
    data = {"id": "talk", "src": str(counting), "layout": "fit", "shots": shots, "music": {"src": "song.wav"}}
    for level, target in (("soft", -27), ("normal", -22)):
        data["music"]["level"] = level
        made = render(parse_spec(data, tmp_path), tmp_path).video
        only = _sound(made)[round(3.1 * 48000) : round(4.4 * 48000)]  # where nobody can be heard
        rms = 20 * math.log10(math.hypot(*only) / math.sqrt(len(only)) / 32768)
        assert rms == pytest.approx(target - 2.4, abs=1)  # LUFS adds up both sides, and this tone is a low one
    log = subprocess.run(
        [require("ffmpeg"), "-hide_banner", "-i", str(made), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
    ).stderr
    assert float(log.rsplit("Peak:", 1)[1].split()[0]) < -1
    [clean] = render_clean(parse_spec(data, tmp_path), tmp_path)
    assert max(map(abs, _sound(clean)[round(3.1 * 48000) : round(4.4 * 48000)])) < 4


@pytest.mark.ffmpeg
def test_music_that_cannot_be_used_is_explained(tmp_path, capsys):
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=1", tmp_path / "v.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=d=1", tmp_path / "a.wav")
    (tmp_path / "notes.txt").write_text("la la la")
    spec = {"id": "a", "src": "v.mp4", "layout": "fit", "shots": [{"start": 0, "end": 1}]}
    for music, words in (
        ({"src": "b.wav"}, "file not found"), ({"src": "v.mp4"}, "no sound in v.mp4"),
        ({"src": "notes.txt"}, "no sound in notes.txt"), ({"src": "a.wav", "start": 2}, "but a.wav is 1.00s long"),
    ):  # fmt: skip
        (tmp_path / "spec.json").write_text(json.dumps(spec | {"music": music}))
        assert main(["validate", str(tmp_path / "spec.json")]) == 2
        assert words in capsys.readouterr().err
    ffmpeg("-i", tmp_path / "a.wav", "-f", "mp4", tmp_path / "a.mp4")
    (tmp_path / "spec.json").write_text(json.dumps(spec | {"music": {"src": "a.mp4"}}))
    before = (tmp_path / "a.mp4").read_bytes()
    assert main(["render", str(tmp_path / "spec.json"), "-o", str(tmp_path)]) == 2
    assert "would overwrite the music" in capsys.readouterr().err and (tmp_path / "a.mp4").read_bytes() == before


@pytest.mark.ffmpeg
def test_the_sound_has_no_gap_before_the_end(counting, tmp_path):
    """loudnorm leaves one of up to 0.1 s there, if the loudness changes much and the length is not a multiple of it."""
    shots = [{"start": 0.5, "end": 5.5 + 1 / 30, "layout": "fit"}]
    video = render(parse_spec({"id": "a", "src": str(counting), "shots": shots}), tmp_path).video
    read = [require("ffmpeg"), "-v", "error", "-i", str(video), "-map", "0:a", "-c", "copy", "-f", "framecrc", "-"]
    lines = subprocess.run(read, capture_output=True, text=True, check=True).stdout.splitlines()
    times = [int(line.split(",")[2]) for line in lines if line[0] != "#"]
    assert {b - a for a, b in zip(times, times[1:], strict=False)} == {1024}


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
    fast = replace(talk[1], speed=2.0)  # the picture goes on there, the sound does not
    assert follows(talk[0], fast) and not goes_on(talk[0], fast) and goes_on(talk[0], talk[1])


def test_labels_make_room_for_big_words():
    info, canvas, title = MediaInfo(1920, 1080, 60.0, True), Canvas.of("9:16"), overlay.title("大字", 990)
    split = Shot("a", Path("v.mp4"), 0, 8, cam_crop=(0, 0, 90, 90), scr_crop=(0, 0, 90, 90), context_tag="long " * 9)
    top = canvas.split()[2].y + 24

    def places(shot, until, title=title, clean=False):
        return [place for _, place in _signs(shot, info, canvas, 1, title, until, clean)]

    below, middle = top + title.height + 12, (1080 - title.width) // 2
    assert places(split, 0) == places(split, 9, None) == [f"28:{top}"]
    assert places(split, 240) == [f"28:{below}", f"{middle}:{top}"]
    assert places(split, 60) == [f"28:'if(lt(n,60),{below},{top})'", f"{middle}:{top}:enable='lt(n,60)'"]
    fast = replace(split, speed=8, context_tag="")
    assert places(fast, 60)[0] == f"28:{top}"  # there is room beside the title
    assert places(fast, 60, None, True) == [] and len(places(replace(fast, context_tag="a"), 0, None)) == 1
    [label, words] = places(replace(split, layout="fit"), 240)
    assert label == "28:680" and words == f"{middle}:{656 - 24 - title.height}"  # in the black above the picture
    [*_, words] = places(replace(split, layout="crop", pic_crop=(0, 0, 600, 1066)), 240)
    assert words == f"{middle}:134"  # on the picture, but not where phones show their buttons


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
