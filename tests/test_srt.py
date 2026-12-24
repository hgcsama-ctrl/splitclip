import pytest

from splitclip import srt
from splitclip.audit import check_subtitles
from splitclip.ingest import safe_id, starter_spec
from splitclip.spec import parse_spec


def test_timestamp():
    assert srt.timestamp(3661.0015) == "01:01:01,002"
    assert srt.timestamp(59.9996) == "00:01:00,000"


def test_round_trip():
    cues = [srt.Cue(0.0, 1.5, ("你好", "hi")), srt.Cue(1.5, 2.0, ("bye",))]
    assert srt.parse(srt.dump(cues)) == cues


def test_parse_accepts_bom_crlf_and_junk():
    assert srt.parse("\ufeff1\r\n00:00:01,000 --> 00:00:02.5\r\nhi\r\n\r\nnot a cue\r\n") == [
        srt.Cue(1.0, 2.5, ("hi",))
    ]
    assert srt.parse("") == []


def test_second_shot_is_offset_by_whole_frames():
    shot = {
        "start": 0,
        "end": 1.01,
        "layout": "fit",
        "subs": [{"start": 0, "end": 5, "speaker": "A", "text": "hey"}],
    }
    cues = srt.from_spec(parse_spec({"id": "a", "src": "v.mp4", "shots": [shot, shot]}))
    assert cues[0] == srt.Cue(0.0, 1.0, ("A: hey",))
    assert cues[1].start == pytest.approx(1.0)


def test_speaker_colon_follows_the_text():
    assert srt.speaker_prefix("AI", "做好了") == "AI："
    assert srt.speaker_prefix("AI", "done") == "AI: "
    assert srt.speaker_prefix("", "done") == ""


def test_check_subtitles():
    good = [srt.Cue(0, 1, ("a",)), srt.Cue(1, 2, ("b",))]
    assert check_subtitles(good, 2.0) == []
    assert len(check_subtitles([srt.Cue(0, 2, ("a",)), srt.Cue(1, 9, ())], 3.0)) == 3


def test_starter_spec_is_valid_even_with_overlapping_cues():
    cues = [
        srt.Cue(0, 2, ("a",)),
        srt.Cue(1.5, 3, ("b", "c")),
        srt.Cue(2.0, 2.5, ("x",)),
        srt.Cue(80, 90, ("late",)),
    ]
    data = starter_spec("talk", "talk.mp4", 500, cues)
    spec = parse_spec(data)
    assert [s.text for s in spec.shots[0].subs] == ["a", "b c"]
    assert spec.duration == pytest.approx(60)


def test_safe_id():
    assert safe_id("watch?v=abc 1") == "watch-v-abc-1"
    assert safe_id("视频") == "clip"
