import random
import subprocess
import sys
import threading
import time
import wave
from types import SimpleNamespace

import pytest

from splitclip import media, speech, srt
from splitclip.errors import Cancelled, SplitclipError


@pytest.mark.parametrize(
    ("heard", "line"),
    [
        ("然後他說:這個很乾淨,看著吧,", "然后他说：这个很干净，看着吧"),
        ("乾坤 著名 皇后 一只 瞭望 显著", "乾坤 著名 皇后 一只 瞭望 显著"),
        ("這本著名的書,在乾隆年", "这本著名的书，在乾隆年"),
        ("OK, 我们走. 好?!", "OK，我们走。好？！"),
        ("3,000块,12:30到,www.example.com", "3,000块，12:30到，www.example.com"),
    ],
)
def test_mandarin_is_tidied_up(heard, line):
    assert speech._mandarin(heard, "zh") == line


def test_traditional_characters_stay_when_asked_for():
    assert speech._mandarin("然後他說:這個很乾淨,", "zh-hant") == "然後他說：這個很乾淨"
    cues = [srt.Cue(0, 1, ("係咁樣,",)), srt.Cue(1, 2, ("[音樂]",)), srt.Cue(2, 3, (",",))]
    assert [c.lines for c in speech._tidy(cues, "yue")] == [("係咁樣,",), (",",)]
    assert [c.lines for c in speech._tidy(cues, "zh")] == [("系咁样",)]
    assert len(speech.SIMPLIFIED) % 2 == 0 and not set(speech.SIMPLIFIED[::2]) & set(speech.SIMPLIFIED[1::2])


@pytest.mark.parametrize(
    ("asked", "found", "spoken", "hint"),
    [("auto", "zh (p = 0.98)", "zh", "zh"), ("auto", "en (p = 0.98)", "en", "en"),
     ("auto", "zh (p = 0.01)", "auto", ""), ("zh-hant", "", "zh", "zh-hant"), ("yue", "", "yue", "")],
)  # fmt: skip
def test_whisper_cpp_gets_the_same_hint(monkeypatch, tmp_path, asked, found, spoken, hint):
    (tmp_path / "model.bin").touch()
    used = {}

    def run(cmd):
        if "-dl" not in cmd:
            used.update(zip(cmd, cmd[1:], strict=False))
            (tmp_path / "speech.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n很亂,\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", f"whisper: auto-detected language: {found}\n")

    monkeypatch.setattr(speech, "run", run)
    monkeypatch.setattr(speech, "require", lambda tool: tool)
    cues = speech._whisper_cpp(tmp_path / "a.wav", str(tmp_path / "model.bin"), asked, tmp_path)
    assert used["-l"] == spoken and used.get("--prompt", "") == speech.HINTS.get(hint, "")
    assert cues[0].lines == ({"zh": "很乱", "zh-hant": "很亂"}.get(hint, "很亂,"),)


def test_lines_start_with_the_voice():
    numpy = pytest.importorskip("numpy")
    rate = 16000
    sound = numpy.random.default_rng(1).normal(size=5 * rate) * 0.001
    for start, end in ((1.0, 2.0), (2.6, 4.0)):
        sound[int(start * rate) : int(end * rate)] += numpy.sin(numpy.arange(int((end - start) * rate)) * 0.4) * 0.3
    words = [(0.5, 1.5, "in the pause"), (1.5, 1.9, "fine"), (1.9, 3.2, "before the pause"), (3.2, 4.0, "fine")]
    starts = [w[0] for w in speech._snap(words, sound)]
    assert starts == pytest.approx([0.95, 1.5, 2.55, 3.2], abs=0.03)


def test_no_flicker_between_lines():
    cues = [srt.Cue(0, 1, ("a",)), srt.Cue(1.4, 2, ("b",)), srt.Cue(3, 3.9, ("c",))]
    assert [c.end for c in speech._readable(cues)] == [1.4, 2.2, 3.9]


class Model:
    """Says one sentence in every piece."""

    model = SimpleNamespace(is_multilingual=True)

    def __init__(self, language="en"):
        self.language, self.heard = language, []

    def detect_language(self, samples, vad_filter):
        return self.language, 0.9, []

    def transcribe(self, samples, **options):
        self.heard.append((len(samples) / speech.RATE, options["language"], options["initial_prompt"]))
        word = SimpleNamespace(start=2.0, end=4.0, word=" 你好," if self.language == "zh" else " Hello,")
        return [SimpleNamespace(end=4.0, words=[word], temperature=0.0, tokens=[len(self.heard)])], None


@pytest.fixture
def long_sound(tmp_path, monkeypatch):
    with wave.open(str(tmp_path / "a.wav"), "wb") as f:
        f.setparams((1, 2, speech.RATE, 0, "NONE", ""))
        f.writeframes(bytes(2 * 1000 * speech.RATE))
    # These need the speech package.
    monkeypatch.setattr(speech, "_samples", lambda sound, seconds: sound.readframes(seconds * speech.RATE)[::2])
    monkeypatch.setattr(speech, "_piece", speech._samples)
    monkeypatch.setattr(speech, "_snap", lambda words, samples: words)
    with wave.open(str(tmp_path / "a.wav"), "rb") as f:
        yield f


def test_long_sound_is_heard_piece_by_piece(long_sound):
    model, said, seen = Model("zh"), [], []
    cues = speech._listen(model, long_sound, "auto", said.append, 100.0, lambda c, until: seen.append((c, until)))
    assert model.heard == [(60, "zh", speech.HINTS["zh"])] + [
        (seconds, "zh", list(range(1, n))) for n, seconds in enumerate((300, 300, 300, 40), 2)
    ]
    assert [(c.start, c.end, c.lines) for c in cues] == [(t, t + 2, ("你好",)) for t in (102, 162, 462, 762, 1062)]
    assert seen == [(cues[:n], until) for n, until in enumerate((160, 460, 760, 1060, 1100), 1)]
    assert said == [f"listening {n}%" for n in (0, 0, 6, 36, 66, 96)]


def test_a_long_silence_in_front_does_not_decide_the_language(long_sound):
    guesses = iter([("nn", 0.3, []), ("zh", 0.9, [])])
    model = SimpleNamespace(model=Model.model, detect_language=lambda samples, vad_filter: next(guesses))
    assert speech._language(model, long_sound) == "zh" and long_sound.tell() == 0


@pytest.fixture
def talk(monkeypatch):
    """Says a sentence in every ten seconds of sound: three seconds of waiting, then its two parts come at once."""

    def segments(seconds):
        for at in range(0, seconds, 10):
            talk.waited += 3
            talk.heard += 10
            if talk.heard == 500:
                talk.stop.set()
            for begin, text in ((at, "So you can see"), (at + 4, "it is over there" if at % 30 else "it")):
                said = enumerate(text.split())
                words = [SimpleNamespace(start=begin + i, end=begin + i + 1, word=f" {word}") for i, word in said]
                yield SimpleNamespace(end=words[-1].end, words=words, temperature=0.0, tokens=[])

    talk = Model()
    talk.waited, talk.heard, talk.stop = 0, 0, threading.Event()
    talk.transcribe = lambda samples, **_: (segments(len(samples) // speech.RATE), None)
    monkeypatch.setattr(speech, "time", SimpleNamespace(monotonic=lambda: talk.waited))
    return talk


def test_finished_lines_come_while_a_piece_is_heard(long_sound, talk):
    seen = []
    cues = speech._listen(
        talk, long_sound, "en", lambda _: None, 0.0, lambda c, until: seen.append((talk.heard, until, c))
    )
    assert len(seen) == 95  # not again for the second part, and not while a piece has only one or two lines
    for heard, until, given in seen:
        assert given == cues[: len(given)] and all(c.start >= until for c in cues[len(given) :])
        assert heard - until <= 20 and (not given or given[-1].end <= until)


def test_a_stop_in_a_piece_loses_little(long_sound, talk):
    seen = []
    media.cancel_with(talk.stop)
    try:
        with pytest.raises(Cancelled):
            speech._listen(talk, long_sound, "en", lambda _: None, 0.0, lambda *given: seen.append(given))
    finally:
        media.cancel_with(None)
    cues, until = seen[-1]
    assert talk.heard == 500 and until == 480 and cues[-1].start == 474


def test_words_to_come_change_only_the_last_two_lines():
    chance, vocabulary = random.Random(1), [" the", " of", " I", " wait,", " extraordinarily", " 5", "%", " no."]
    for _ in range(200):
        words, end = [], 0.0
        for _ in range(40):
            start = end + chance.choice([0, 0, 0, 0.2, 0.7])
            end = start + chance.choice([0.1, 0.3, 0.5, 1.5, 2.5])
            words.append((start, end, chance.choice(vocabulary)))
        lines = speech._readable(speech.group_words(words))
        for n in range(1, 40):
            some = speech._readable(speech.group_words(words[:n]))[:-2]
            assert some == lines[: len(some)]


@pytest.mark.parametrize(
    "text",
    [
        "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目",
        "請不吝點贊 訂閱 打開鈴鐺 打開鈴鐺",
        "請不吝點贊 點點欄 點點欄",
        "点点栏目 点点栏目",
        "字幕by索兰娅",
        "中文字幕志愿者 杨栋梁",
        " Subtitles by the Amara.org community",
        "并且使用简体中文的符号。",
        "用简体中文的符号。",
        speech.HINTS["zh-hant"],
        speech.HINTS["en"],
    ],
)
def test_what_whisper_hears_in_music_is_no_subtitle(long_sound, text):
    model = Model("zh")
    said = model.transcribe

    def transcribe(samples, **options):
        segments, info = said(samples, **options)
        word = SimpleNamespace(start=5.0, end=9.0, word=text)
        return [*segments, SimpleNamespace(end=9.0, words=[word], temperature=0.0, tokens=[99])], info

    model.transcribe = transcribe
    cues = speech._listen(model, long_sound, "zh", lambda _: None, 0.0, None)
    assert [c.lines for c in cues] == [("你好",)] * 5
    assert all(99 not in hint for *_, hint in model.heard[1:])


@pytest.mark.parametrize(
    "text",
    [
        "请不吝批评指正。",
        "喜欢的话，请不吝点赞，订阅我的频道，我们下期再见。",
        "你先点点栏目管理。",
        "这里可以选简体中文，还有一个输入符号的按钮。",
        "我们在招字幕志愿者，欢迎报名。",
        "Go to amara.org, and you can write subtitles for it.",
        "Is that clear? Yes, it is.",
    ],
)
def test_what_people_say_stays(text):
    cue = srt.Cue(0.0, 2.0, (text,))
    assert speech._tidy([cue], "en") == [cue] and not speech._made_up(text)


def test_a_piece_without_punctuation_is_no_example_for_the_next_one(long_sound, monkeypatch):
    model = Model("en")
    monkeypatch.setattr(speech, "COMMAS", "")
    speech._listen(model, long_sound, "en", lambda _: None, 0.0, None)
    assert [hint for *_, hint in model.heard] == [speech.HINTS["en"]] * 5


def test_stopping_keeps_what_was_heard(long_sound):
    stop, seen = threading.Event(), []
    media.cancel_with(stop)
    try:
        with pytest.raises(Cancelled):
            speech._listen(Model(), long_sound, "en", lambda _: None, 0.0, lambda c, _: seen.append(c) or stop.set())
    finally:
        media.cancel_with(None)
    assert [c.lines for c in seen[0]] == [("Hello,",)]


def test_pieces_are_cut_where_it_is_quiet(tmp_path):
    numpy = pytest.importorskip("numpy")
    sound = (numpy.sin(numpy.arange(40 * speech.RATE) * 0.4) * 9000).astype("<i2")
    sound[17 * speech.RATE : 18 * speech.RATE] = 0
    with wave.open(str(tmp_path / "a.wav"), "wb") as f:
        f.setparams((1, 2, speech.RATE, 0, "NONE", ""))
        f.writeframes(sound.tobytes())
    with wave.open(str(tmp_path / "a.wav"), "rb") as f:
        first, second = speech._piece(f, 20), speech._piece(f, 60)
    assert 17 < len(first) / speech.RATE < 18 and len(first) + len(second) == len(sound)


def lines(text, seconds=0.2):
    words = [w.replace("_", " ") for w in text.split("|")]
    return [c.lines[0] for c in speech.group_words([(i * seconds, (i + 1) * seconds, w) for i, w in enumerate(words)])]


def test_numbers_and_names_stay_whole():
    assert lines("涨了|42.|5%|了。|看|chat.|com|吧") == ["涨了42.5%了。", "看chat.com吧"]
    assert lines("|".join("今天的收入一共是两百三十一块钱大约") + "|1|2|3|4") == [
        "今天的收入一共是两百三十一块钱大约1234"
    ]
    assert lines(
        "|".join("今天我这一个月的收入加起来一共是两百多块") + "|1,|000|" + "|".join("但是我还没有算上奖金")
    ) == [
        "今天我这一个月的收入加起来一共是两百多块",
        "1,000但是我还没有算上奖金",
    ]


def test_full_lines_break_at_a_good_place():
    text = "_you|_have|_to|_climb|_around|_the|_car|_while|_the|"
    assert lines(text + "_car|_is|_driving|_down|_a|_very|_long|_hill") == [
        "you have to climb around the car while",
        "the car is driving down a very long hill",
    ]
    # Only a little is left: the line may be a bit longer instead.
    assert lines(text + "_car|_drives.") == ["you have to climb around the car while the car drives."]


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A place for models, and a download that gets 37 of 100 bytes and then waits."""
    constants = SimpleNamespace(HF_HUB_CACHE=str(tmp_path))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(constants=constants))
    folder = tmp_path / "models--Systran--faster-whisper-tiny" / "blobs"
    folder.mkdir(parents=True)
    script = """
import os, pathlib, sys, time
if "HF_ENDPOINT" in os.environ:
    sys.exit("no answer from " + os.environ["HF_ENDPOINT"])
pathlib.Path(sys.argv[2]).write_text("100")
pathlib.Path(HALF).write_bytes(bytes(37))
time.sleep(60)
"""
    monkeypatch.setattr(speech, "FETCH", script.replace("HALF", repr(str(folder / "x.incomplete"))))
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    return folder


def test_the_download_tells_how_far_it_is_and_stops_at_once(hub):
    stop, said, begin = threading.Event(), [], time.monotonic()

    def log(message):
        said.append(message)
        if message.endswith("37%"):
            stop.set()

    media.cancel_with(stop)
    try:
        with pytest.raises(Cancelled):
            speech._download("tiny", log, "")
    finally:
        media.cancel_with(None)
    assert said == ["downloading the speech model 0%", "downloading the speech model 37%"]
    assert time.monotonic() - begin < 30 and not list(hub.iterdir())


def test_a_failed_download_and_a_chip_that_cannot_be_used(hub, monkeypatch, tmp_path):
    def whisper(model, device, **_):
        tried.append(device)
        if device != "cpu" or not (tmp_path / "ok").exists():
            raise ValueError(f"no {device}")
        return Model()

    tried, said = [], []
    for name in ("ctranslate2", "onnxruntime"):
        fake = SimpleNamespace(set_log_level=lambda _: None, disable_telemetry_events=lambda: None)
        monkeypatch.setitem(sys.modules, name, fake)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=whisper))
    monkeypatch.setattr(speech, "_listen", lambda *_: "heard")
    with wave.open(str(tmp_path / "a.wav"), "wb") as f:
        f.setparams((1, 2, speech.RATE, 0, "NONE", ""))
    with pytest.raises(SplitclipError, match=r"^Could not load the speech model 'tiny': no answer from http://copy\n"):
        speech._faster_whisper(tmp_path / "a.wav", "tiny", "auto", said.append, endpoint="http://copy")

    (tmp_path / "ok").touch()
    monkeypatch.setenv(speech.DEVICE_ENV, "mps")
    assert speech._faster_whisper(tmp_path / "a.wav", str(tmp_path), "auto", said.append) == "heard"
    assert tried == ["mps", "cpu"] and said[-1] == "cannot listen on mps, so the processor does it: no mps"


@pytest.mark.parametrize(
    ("error", "said"),
    [(MemoryError(), "not enough free memory"), (RuntimeError("MPS backend out of memory"), "not enough free memory"),
     (ValueError("'xx' is not a valid language code"), "stopped because of an error: 'xx' is not")],
)  # fmt: skip
def test_trouble_comes_with_advice(monkeypatch, tmp_path, error, said):
    def fail(*_):
        raise error

    monkeypatch.setattr(speech, "engine", lambda model="": "fake")
    monkeypatch.setattr(speech, "probe", lambda video: SimpleNamespace(audio=0, stream=0))
    monkeypatch.setattr(speech, "ffmpeg", lambda *_: None)
    monkeypatch.setattr(speech, "_faster_whisper", fail)
    with pytest.raises(SplitclipError, match=said):
        speech.transcribe(tmp_path / "v.mp4")
