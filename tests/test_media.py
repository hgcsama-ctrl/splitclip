"""Footage that is not a tidy 16:9 file: phones, screen recorders, DVDs, HDR."""

from __future__ import annotations

import wave
from array import array

import pytest
from PIL import Image

from splitclip import fonts, media, speech
from splitclip.brief import box_changes
from splitclip.errors import SplitclipError
from splitclip.ingest import name_of, safe_id
from splitclip.media import _probe_with_ffmpeg, ffmpeg, grab_frame, probe, write_sdr_lut
from splitclip.render import render
from splitclip.spec import parse_spec

pytestmark = pytest.mark.ffmpeg


def pixel(path, x=0.5, y=0.5):
    with Image.open(path) as im:
        return im.convert("RGB").getpixel((int(im.width * x), int(im.height * y)))


def clip(video, start, end, out, **extra):
    return render(parse_spec({"id": "c", "src": str(video), "layout": "fit",
                              "shots": [{"start": start, "end": end, **extra}]}), out)  # fmt: skip


def test_a_cut_shows_what_was_on_screen_not_what_comes_next(tmp_path):
    """Red until 2 s, held as a single long frame as screen recorders do, then blue."""
    video = tmp_path / "vfr.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:r=10:d=2,format=yuv420p",
           "-f", "lavfi", "-i", "color=blue:s=320x180:r=10:d=2,format=yuv420p",
           "-filter_complex", "[0]select='lt(t,0.35)'[a];[1]setpts=PTS+2/TB[b];[a][b]interleave[v]",
           "-map", "[v]", "-fps_mode", "vfr", "-c:v", "ffv1", video)  # fmt: skip
    done = clip(video, 1.1, 1.6, tmp_path / "out")
    red, _, blue = pixel(done.cover)
    assert red > 150 and blue < 80
    grab_frame(video, 1.5, tmp_path / "f.jpg")
    assert pixel(tmp_path / "f.jpg")[0] > 150


@pytest.mark.parametrize("kind", ["mp4", "mkv"])
@pytest.mark.parametrize("gap", [3, 14, 40, 200])
def test_a_slide_stays_until_the_next_one(tmp_path, gap, kind):
    """A recording that stores a few frames when the slide changes, and then none for up to minutes."""
    video, still = tmp_path / f"slides.{kind}", tmp_path / "f.jpg"
    # The mp4 has a whole picture at each change. ffmpeg then enters it too late, at the next slide.
    whole = ["-force_key_frames", f"expr:gte(t,n_forced*{gap})"] if kind == "mp4" else []
    slides = f"color=red:s=320x180:r=10:d={3 * gap},hue=h='120*floor(t/{gap})',select='lt(mod(t,{gap}),0.35)'"
    ffmpeg("-f", "lavfi", "-i", slides, "-f", "lavfi", "-i", f"sine=d={3 * gap}", "-fps_mode", "vfr",
           "-c:v", "libx264", *whole, "-c:a", "aac", video)  # fmt: skip
    for slide in range(3):
        at = round(gap * (slide + 0.7), 1)
        grab_frame(video, at, still)
        for picture in (still, clip(video, at, at + 0.2, tmp_path / "out").cover):
            shown = pixel(picture)
            assert shown.index(max(shown)) == slide  # red, green, blue


def test_the_first_seconds_of_a_recording_with_one_whole_picture(tmp_path):
    """Its sound starts a little before 0, so there is nothing before the place where a clip begins."""
    video = tmp_path / "screen.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:r=10:d=42,select='lt(t,0.35)'", "-f", "lavfi", "-i", "sine=d=42",
           "-fps_mode", "vfr", "-c:v", "libx264", "-c:a", "aac", video)  # fmt: skip
    for start in (0, 0.01, 0.4, 7.51):
        assert pixel(clip(video, start, start + 0.4, tmp_path / "out").cover)[0] > 150
        shots = [{"start": start, "end": start + 0.4}]
        shot = parse_spec({"id": "c", "src": str(video), "layout": "fit", "shots": shots}).shots[0]
        assert box_changes(shot, probe(video)) == []


def test_a_recording_that_holds_its_pictures_back_has_sound(tmp_path, heard):
    """An encoder keeps some pictures until it has more of them. If they are few, the sound is stored long before."""
    video = tmp_path / "slides.mkv"
    slides = "color=red:s=320x180:r=10:d=60,hue=h='120*floor(t/20)',select='not(mod(n,200))'"
    ffmpeg("-f", "lavfi", "-i", slides, "-f", "lavfi", "-i", "sine=300:d=60", "-fps_mode", "vfr",
           "-c:v", "libx264", "-c:a", "aac", video)  # fmt: skip
    done = clip(video, 25, 27, tmp_path / "out")
    ffmpeg("-i", done.video, "-ac", "1", "-ar", "3000", "-f", "s16le", tmp_path / "a.raw")
    sound = array("h", (tmp_path / "a.raw").read_bytes())
    assert min(max(map(abs, sound[i : i + 300])) for i in range(300, 5700, 300)) > 1500
    red, green, blue = pixel(done.cover)
    assert green > max(red, blue)
    speech.transcribe(video, start=25, end=27)
    assert heard == [[0.0, 2.0, 2.0]]


@pytest.mark.parametrize("kind", ["mp4", "mkv"])
def test_a_video_that_was_trimmed_without_encoding_it_again(tmp_path, kind):
    """Its sound begins at once, its picture seconds later. The clip has both, as in a player."""
    whole, video, raw = tmp_path / "whole.mp4", tmp_path / f"trimmed.{kind}", tmp_path / "a.raw"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:r=10:d=20", "-f", "lavfi", "-i", "sine=d=20", "-c:v", "libx264",
           "-g", "50", "-c:a", "aac", whole)  # fmt: skip
    ffmpeg("-i", whole, "-ss", "7", "-c", "copy", video)
    done = clip(video, 0, 5, tmp_path / "out")
    assert pixel(done.cover)[0] > 150
    ffmpeg("-i", done.video, "-ac", "1", "-ar", "1000", "-f", "s16le", raw)
    assert max(map(abs, array("h", raw.read_bytes())[500:1500])) > 1500


def test_a_still_from_a_recording_that_is_hard_to_enter(tmp_path):
    """A whole picture only every eight seconds, and no index: a search ends after the last one."""
    video, still = tmp_path / "long.ts", tmp_path / "f.jpg"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=25:d=30,format=yuv420p,geq=lum='40+6*floor(T)':cb=128:cr=128",
           "-c:v", "libx264", "-g", "200", "-sc_threshold", "0", video)  # fmt: skip
    seen = []
    for at in (3.5, 13.5, 21.5, 28.5):  # one after the other into the same file
        grab_frame(video, at, still)
        seen.append(pixel(still)[0])
    steps = [b - a for a, b in zip(seen, seen[1:], strict=False)]
    assert steps == pytest.approx([60 * 1.16, 48 * 1.16, 42 * 1.16], abs=4)


def test_a_still_from_before_the_first_picture(tmp_path):
    video, still = tmp_path / "late.mkv", tmp_path / "f.jpg"
    ffmpeg("-f", "lavfi", "-i", "sine=d=6", "-itsoffset", "4", "-f", "lavfi", "-i", "color=red:s=320x180:r=10:d=2",
           "-c:v", "libx264", "-c:a", "aac", video)  # fmt: skip
    for at in (0.5, 3):
        grab_frame(video, at, still)
        assert pixel(still)[0] > 150


def beats(video, tmp_path):
    """When the picture flashes and when the sound beeps, in frames of 1/30 s."""
    raw, wav = tmp_path / "v.raw", tmp_path / "a.raw"
    ffmpeg("-i", video, "-vf", "crop=iw/4:ih/8:iw*3/8:ih*7/16,scale=1:1,format=gray", "-f", "rawvideo", raw,
           "-ac", "1", "-ar", "3000", "-f", "s16le", wav)  # fmt: skip
    light = [b > 128 for b in raw.read_bytes()]
    sound = array("h", wav.read_bytes())
    loud = [max(map(abs, sound[i : i + 100]), default=0) > 1500 for i in range(0, len(sound), 100)]
    return tuple([i for i in range(len(x)) if x[i] and not any(x[max(0, i - 5) : i])] for x in (light, loud))


@pytest.mark.parametrize("kind", ["plain.mp4", "uneven.mkv", "stream.ts", "late-sound.mkv"])
def test_sound_and_picture_stay_together(tmp_path, kind):
    """A flash and a beep every two seconds, at 1.0, 3.0, 5.0..."""
    base = tmp_path / "base.mkv"
    flash = "color=navy:s=320x180:r=30:d=12,drawbox=c=white:t=fill:enable='between(mod(t,2),1,1.1)'"
    ffmpeg("-f", "lavfi", "-i", flash,
           "-f", "lavfi", "-i", "aevalsrc='0.5*sin(6283*t)*between(mod(t,2),1,1.1)':s=48000:d=12",
           "-c:v", "libx264", "-g", "150", "-sc_threshold", "0", "-c:a", "pcm_s16le", base)  # fmt: skip
    extra = {
        "plain.mp4": ["-c:v", "copy", "-c:a", "aac"],
        "uneven.mkv": ["-vf", "select='if(lt(mod(t,2),0.95),not(mod(n,20)),1)'", "-fps_mode", "vfr", "-c:a", "copy"],
        "stream.ts": ["-c:v", "copy", "-c:a", "aac"],
        "late-sound.mkv": ["-c:v", "copy", "-af", "atrim=start=2.5", "-c:a", "pcm_s16le"],
    }[kind]
    video = tmp_path / kind
    ffmpeg("-i", base, *extra, video)
    flashes, beeps = beats(clip(video, 7.5, 10.5, tmp_path / "out").video, tmp_path)
    assert len(flashes) == len(beeps) == 2 or len(flashes) == len(beeps) == 1
    for flash, beep in zip(flashes, beeps, strict=True):
        assert abs(flash - beep) <= 2
    assert abs(flashes[0] - 45) <= 2  # 9.0 s in the source


def test_a_recording_without_a_length(tmp_path):
    video = tmp_path / "browser.webm"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x90:d=3:r=10", "-c:v", "libvpx", "-pix_fmt", "yuv420p", "-live", "1",
           "-f", "webm", video)  # fmt: skip
    assert abs(probe(video).duration - 3) < 0.3


def test_every_writing_system_is_drawn_or_refused():
    from splitclip import fonts, overlay
    from splitclip.errors import SplitclipError
    from splitclip.spec import Sub

    for text in ("你好", "Привет", "안녕하세요", "こんにちは", "สวัสดี"):
        try:
            assert overlay.subtitle(Sub(0, 1, text), 1080, 180).getbbox()
            shown, face = fonts.pick(text)
            assert not fonts.missing(shown, face)
        except SplitclipError as e:
            assert "No font here can draw" in str(e)
    assert fonts.pick("好耶 🎉")[0] in ("好耶", "好耶 🎉")


def test_words_matter_more_than_signs():
    from splitclip import fonts, overlay
    from splitclip.spec import Sub

    lacks = fonts.undrawable()
    for text in ("go ⭐⏰ now ❤️", "1️⃣ go", "👨‍👩‍👧 family", "🇨🇳 ok"):
        shown, face = fonts.pick(text)  # signs that no font draws never stop a video
        assert not fonts.missing(shown, face) and not set(shown) & set(lacks)
    assert "→" in lacks or fonts.pick("a → b ⭐")[0].startswith("a → b")  # those that can be drawn stay
    # A line of nothing but emoji shows its translation.
    assert overlay.subtitle(Sub(0, 1, "🎉", "好"), 1080, 180).getbbox()


def test_every_step_uses_the_first_audio_track(tmp_path, monkeypatch):
    video, heard = tmp_path / "two.mkv", {}
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=10:d=1", "-f", "lavfi", "-i", "sine=300:d=1",
           "-f", "lavfi", "-i", "anullsrc=cl=5.1:d=1", "-map", "0", "-map", "1", "-map", "2",
           "-c:v", "ffv1", "-c:a", "flac", "-shortest", video)  # fmt: skip
    monkeypatch.setattr(speech, "engine", lambda model="": "fake")

    def listen(wav, *_):
        with wave.open(str(wav), "rb") as f:
            heard["peak"] = max(array("h", f.readframes(f.getnframes())))
        return []

    monkeypatch.setattr(speech, "_faster_whisper", listen)
    speech.transcribe(video)
    assert heard["peak"] > 1000  # the second track is silent


@pytest.mark.parametrize("reader", [probe, _probe_with_ffmpeg])
def test_a_damaged_file_and_one_without_a_picture_are_told_apart(tmp_path, reader):
    (tmp_path / "bad.mp4").write_bytes(b"only words" * 100)
    with pytest.raises(SplitclipError, match=r"^ff(mpeg|probe) failed with exit code \d+:\n[\s\S]*Invalid data"):
        reader(tmp_path / "bad.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=300:d=1", tmp_path / "sound.wav")
    with pytest.raises(SplitclipError, match="^No video stream in "):
        reader(tmp_path / "sound.wav")


@pytest.fixture
def heard(monkeypatch):
    """When the sound that Whisper gets begins and ends, and its length."""
    heard = []

    def listen(wav, *_):
        with wave.open(str(wav), "rb") as f:
            loud = [i for i, v in enumerate(array("h", f.readframes(f.getnframes()))) if abs(v) > 500]
            heard.append([round(n / speech.RATE, 1) for n in (loud[0], loud[-1], f.getnframes())])
        return []

    monkeypatch.setattr(speech, "engine", lambda model="": "fake")
    monkeypatch.setattr(speech, "_faster_whisper", listen)
    return heard


@pytest.mark.parametrize("kind", ["mkv", "ts"])
def test_only_the_chosen_part_is_heard(tmp_path, heard, kind):
    video, codecs = tmp_path / f"beep.{kind}", ["ffv1", "flac"] if kind == "mkv" else ["libx264", "aac"]
    # The sound starts one second after the picture, with a tone from second 4 to 5.
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=10:d=8", "-itsoffset", "1", "-f", "lavfi", "-i",
           "sine=300:d=7,volume=0:enable='not(between(t,3,4))'", "-c:v", codecs[0], "-c:a", codecs[1],
           video)  # fmt: skip
    speech.transcribe(video)
    speech.transcribe(video, start=0.5, end=5.5)
    speech.transcribe(video, start=3.0)
    assert heard == [[4.0, 5.0, 8.0], [3.5, 4.5, 5.0], [1.0, 2.0, 5.0]]


@pytest.mark.parametrize("reader", [probe, _probe_with_ffmpeg])
def test_stretched_pixels_and_odd_sizes(tmp_path, reader, monkeypatch):
    video = tmp_path / "dvd.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=green:s=241x321:r=10:d=1,setsar=2/1,format=yuv444p", "-c:v", "ffv1", video)
    info = reader(video)
    assert (info.width, info.height, info.sar) == (482, 321, 2.0)
    monkeypatch.setattr("splitclip.render.probe", reader)
    grab_frame(video, 0, tmp_path / "f.png", info=info)
    with Image.open(tmp_path / "f.png") as im:
        assert im.size == (482, 321)
    assert clip(video, 0, 0.5, tmp_path / "out").video.is_file()


def test_hdr_becomes_ordinary_colour(tmp_path):
    for transfer in ("pq", "hlg"):
        write_sdr_lut(tmp_path / "t.cube", transfer)
        rows = [tuple(map(float, r.split())) for r in (tmp_path / "t.cube").read_text().splitlines()[1:]]
        greys = [rows[i * (1 + 33 + 33 * 33)] for i in range(33)]
        assert all(max(g) - min(g) < 0.02 for g in greys)  # grey stays grey
        light = [g[1] for g in greys]
        assert light == sorted(light) and light[0] < 0.01 and light[-1] > 0.98
    video = tmp_path / "hdr.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=0x949494:s=320x180:r=10:d=1", "-vf",
           "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
           "-c:v", "ffv1", "-color_trc", "smpte2084", "-color_primaries", "bt2020", "-colorspace", "bt2020nc",
           video)  # fmt: skip
    assert probe(video).transfer == _probe_with_ffmpeg(video).transfer == "pq"
    done = clip(video, 0, 0.5, tmp_path / "out")
    r, g, b = pixel(done.cover)
    assert min(r, g, b) > 200 and max(r, g, b) - min(r, g, b) < 12  # 203 nits is ordinary white


def test_hundreds_of_subtitles_fit_in_one_command(tmp_path, monkeypatch):
    video = tmp_path / "v.mkv"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=12", "-c:v", "ffv1", video)
    longest = []
    real = media.run
    monkeypatch.setattr(media, "run", lambda cmd, *a, **k: longest.append(len(" ".join(cmd))) or real(cmd, *a, **k))
    subs = [{"start": i / 10, "end": i / 10 + 0.1, "text": str(i)} for i in range(120)]
    done = clip(video, 0, 12, tmp_path / "out", subs=subs)
    assert max(longest) < 3000
    assert abs(probe(done.video).duration - 12) < 0.1


def test_file_names_keep_their_spaces(tmp_path):
    spec = parse_spec({"id": "c", "src": "A  B.mp4", "layout": "fit", "shots": [{"start": 0, "end": 1}]}, tmp_path)
    assert spec.shots[0].src == tmp_path / "A  B.mp4"


def test_names():
    long = safe_id("a" * 79 + " more")
    assert safe_id(long) == long and safe_id("CON") == "clip-CON" and safe_id("视频") == "clip"
    assert name_of("https://x.com/v/talk.mp4?sig=SECRET") == "talk.mp4"
    assert name_of("https://www.youtube.com/watch?v=abc123&t=3") == "abc123"


def test_letters_that_need_joining_are_refused_without_the_library(monkeypatch):
    monkeypatch.setattr(fonts.features, "check", lambda name: False)
    fonts.pick.cache_clear()
    for text in ("مرحبا", "שלום", "नमस्ते"):
        with pytest.raises(SplitclipError, match="FriBidi"):
            fonts.pick(text)
    fonts.pick.cache_clear()
