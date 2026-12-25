import subprocess

import pytest

from splitclip import speech, srt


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
    [("auto", "zh (p = 0.98)", "zh", "zh"), ("auto", "en (p = 0.98)", "en", ""), ("auto", "zh (p = 0.01)", "auto", ""),
     ("zh-hant", "", "zh", "zh-hant"), ("yue", "", "yue", "")],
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
