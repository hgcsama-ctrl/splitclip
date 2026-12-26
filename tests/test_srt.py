import pytest

from splitclip import speech, srt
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


def test_webvtt_may_leave_out_the_hours():
    text = "WEBVTT\n\n00:01.500 --> 00:03.000 align:start\nhi\n\n1:00:01.000 --> 1:00:02.000\nlate\n"
    assert [(c.start, c.end) for c in srt.parse(text)] == [(1.5, 3.0), (3601.0, 3602.0)]


def test_wrapped_lines_and_translations_are_told_apart():
    wrapped = srt.parse("1\n00:00:01,000 --> 00:00:02,000\n<i>one long</i>\n{\\an8}sentence\n")
    assert not srt.two_languages(wrapped) and srt.join(wrapped[0].lines) == "one long sentence"
    assert srt.join(("今天天气", "真好")) == "今天天气真好"
    assert srt.two_languages([srt.Cue(0, 1, ("你好", "hello")), srt.Cue(1, 2, ("ok",))])
    assert srt.parse("1\n00:00:01,000 --> 00:00:02,000\n1 < 2 and 3 > 2\n")[0].lines == ("1 < 2 and 3 > 2",)


def test_a_line_over_a_change_of_boxes_is_written_once():
    def cues(second_start, second_text="long"):
        shots = [
            {"start": 0, "end": 2, "layout": "fit", "subs": [{"start": 1, "end": 2, "text": "long"}]},
            {"start": second_start, "end": 5, "layout": "fit", "subs": [{"start": 0, "end": 0.5, "text": second_text}]},
        ]
        return [(c.start, c.end) for c in srt.from_spec(parse_spec({"id": "a", "src": "v.mp4", "shots": shots}))]

    assert cues(2) == [(1.0, 2.5)]
    assert cues(3) == cues(2, "other") == [(1.0, 2.0), (2.0, 2.5)]  # a jump in the video, or another line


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


def test_words_become_readable_cues():
    words = [(0.0, 0.4, " I"), (0.4, 0.9, " asked."), (1.0, 1.4, " Then"), (3.0, 3.4, " silence")]
    assert [c.lines[0] for c in speech.group_words(words)] == ["I asked.", "Then", "silence"]
    orphan = [(0.0, 2.0, " a small tool that does all of the work for"), (2.0, 2.2, " me.")]
    assert [c.lines[0] for c in speech.group_words(orphan)] == ["a small tool that does all of the work for me."]
    clause = [(0.0, 2.0, "我以前剪一条短视频要两个小时，"), (2.0, 4.0, "后来我写了个小工具")]
    assert len(speech.group_words(clause)) == 2
    long = [(i * 0.1, i * 0.1 + 0.1, "字") for i in range(50)]
    assert [len(c.lines[0]) for c in speech.group_words(long)] == [21, 21, 8]


def test_short_words_stay_long_enough_to_read():
    cues = [srt.Cue(1.0, 1.2, ("Wait,",)), srt.Cue(3.0, 3.2, ("no",)), srt.Cue(3.5, 5.0, ("way.",))]
    assert [c.end for c in speech._readable(cues)] == [1.8, 3.5, 5.0]
    assert speech._readable([]) == []


def test_noise_marks():
    assert speech.NOISE.fullmatch("[MUSIC]") and speech.NOISE.fullmatch("(applause)")
    assert not speech.NOISE.fullmatch("No! [laughs]")
