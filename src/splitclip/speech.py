"""Speech to subtitles, on this computer.

Two engines work: the faster-whisper package, which downloads its model by itself, and
whisper.cpp's `whisper-cli` with a ggml model file that you point to.
"""

from __future__ import annotations

import contextlib
import importlib.util
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import wave
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import srt
from .errors import Cancelled, SplitclipError, not_started
from .media import check_cancelled, ffmpeg, in_step, probe, require, run, sound_missing

MODEL_ENV = "SPLITCLIP_WHISPER_MODEL"
DEVICE_ENV = "SPLITCLIP_WHISPER_DEVICE"  # "mps" for Apple chips, "cuda" for an NVIDIA card with the CUDA libraries
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/tree/main"
DEFAULT_MODEL = "small"
TURBO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
# Downloads a model. It runs in a program of its own: that one can be stopped at once, even while the site is silent.
FETCH = """
import fnmatch, pathlib, sys
from huggingface_hub import HfApi, constants, snapshot_download

repo, size = sys.argv[1:]
constants.DOWNLOAD_CHUNK_SIZE = 1 << 20  # small steps, so that the number moves on a slow line too
wanted = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]
files = HfApi().model_info(repo, files_metadata=True).siblings
files = [f.size or 0 for f in files if any(fnmatch.fnmatch(f.rfilename, w) for w in wanted)]
pathlib.Path(size).write_text(str(sum(files)))
snapshot_download(repo, allow_patterns=wanted)
"""
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
STOPS, COMMAS = "。！？.!?", "，、；,;"
LONGER = 14  # how much wider than usual a line may be to hold the end of a sentence: still two rows of large letters
# English words that belong to the next line.
JOINING = re.compile(
    "a|an|the|and|or|but|of|to|in|on|at|for|with|is|are|was|were|be|my|your|his|her|our|their|its|i|you|he|she|it|"
    "we|they|this|that|i'm|it's|as|if|so|by|from|than|because",
    re.IGNORECASE,
)
# Whisper marks sounds that are not speech, such as [MUSIC] or (applause).
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# Whisper goes on the way it began, so give it a good beginning. Without one it often writes no punctuation,
# and Mandarin in traditional characters.
HINTS = {
    "en": "These are spoken sentences, written with commas, full stops and question marks. Is that clear? Yes, it is.",
    "zh": "以下是普通话的句子，使用简体中文，并带有标点符号。",
    "zh-hant": "以下是普通話的句子，使用繁體中文，並帶有標點符號。",
}
# What it hears in music: such a beginning, or the credits of the videos it has learnt from.
MADE_UP = re.compile(
    r"(?:these are )?spoken sentences\W+written(?: with commas, full stops and question marks)?|"
    r"以下是普通[话話]的句子(?:\W*使用[简簡繁][体體]中文)?|"
    r"(?:[并並]且)?使?用[简簡繁][体體]中文(?:的|\W*[并並]?[带帶]有)(?:[标標][点點])?符[号號]|"
    r"[请請]不吝[点點][赞贊讚](?:\W*(?:[订訂][阅閱]|[转轉][发發]|打[赏賞]|支持|[打开開启啟]{2}小?[铃鈴][铛鐺]|[点點]{2}[栏欄]目?))+|"
    r"(?:打[赏賞])?(?:支持)?明[镜鏡][与與][点點]{2}[栏欄]目|^(?:[点點]{2}[栏欄]目?\W*)+$|"
    r"字幕\W*(?:by|由)?\W*索[兰蘭][娅婭]|^(?:中文)?字幕志[愿願]者[\s:：]+\w{2,4}\W*$|"
    r"(?:subtitles|sous-titres|untertitel|subtítulos|legendas|sottotitoli|字幕)[^.]{0,40}amara\.org(?:.community)?",
    re.IGNORECASE,
)

Word = tuple[float, float, str]  # start, end, text
OnCues = Callable[[list[srt.Cue], float], None]
RATE = 16000  # samples per second, what Whisper needs
# How many seconds to listen to at a time. The first piece is short, so that the first lines come soon.
FIRST, PIECE = 60, 300
OFTEN = 2  # seconds to wait at least before finished lines of a piece are handed on again


def _model(model: str) -> str:
    return model or os.environ.get(MODEL_ENV, "")


def _is_file(model: str) -> bool:
    return model.endswith((".bin", ".gguf")) or os.path.isfile(model)


def engine(model: str = "") -> str:
    """The engine that would be used, or an empty string."""
    if _is_file(_model(model)):
        return "whisper.cpp" if shutil.which("whisper-cli") else ""
    return "faster-whisper" if importlib.util.find_spec("faster_whisper") else ""


def _repo(model: str) -> str:
    """Where a model comes from on huggingface.co, or an empty string for a name we don't know."""
    if "/" in model:
        return model
    if re.fullmatch(r"(tiny|base|small|medium)(\.en)?|large-v[123]", model):
        return f"Systran/faster-whisper-{model}"
    return {"large": "Systran/faster-whisper-large-v3", "turbo": TURBO, "large-v3-turbo": TURBO}.get(model, "")


def ready(model: str = "") -> bool:
    """Whether the speech model is already on this computer, so listening starts without a download."""
    model = _model(model) or DEFAULT_MODEL
    if _is_file(model) or os.path.isdir(model):
        return os.path.exists(model)
    try:
        from huggingface_hub import try_to_load_from_cache

        return isinstance(try_to_load_from_cache(_repo(model), "model.bin"), str)
    except Exception:  # an unknown name or another version of that package: say no, and nothing is lost
        return False


def _width(text: str) -> int:
    """Rough width: a CJK character takes the room of two Latin ones."""
    return len(text) + len(CJK.findall(text))


def _glued(word: str, after: str) -> bool:
    """Whether two words are parts of one, such as 42. and 5%, which Whisper hears apart in Chinese."""
    return bool(re.search(r"\w[.,:]?$", word, re.ASCII) and re.match(r"[\w%]|[.,:]\w", after, re.ASCII))


def _loose(line: list[Word], after: str) -> int:
    """How many words at the end of a full line belong to the next one, such as "of the"."""
    n = 0
    while n < min(3, len(line) - 2):
        word = line[-1 - n][2]
        if not JOINING.fullmatch(word.strip()) and not _glued(word, after):
            break
        n, after = n + 1, word
    return n


def group_words(words: Iterable[Word], width: int = 42, seconds: float = 5.0) -> list[srt.Cue]:
    """Join words into subtitle-sized cues, breaking at pauses, punctuation and long lines."""
    words, cues, line = list(words), [], []

    def full(line: list[Word], more: int = 0) -> bool:
        long = _width("".join(w[2] for w in line)) > width + more
        return long or line[-1][1] - line[0][0] > seconds + more / 10

    def stop(i: int) -> str:
        """What ends after this word: "." for a sentence or before a pause, "," for a part of a sentence."""
        if i == len(words) - 1 or words[i + 1][0] - words[i][1] > 0.6:
            return "."
        mark = "" if _glued(words[i][2], words[i + 1][2]) else words[i][2].rstrip()[-1:]
        return "" if not mark else "." if mark in STOPS else "," if mark in COMMAS else ""

    def soon(i: int, line: list[Word]) -> bool:
        """Whether a line that is only a little longer holds the rest of the sentence or its part."""
        while not full(line := [*line, words[i]], LONGER):
            if stop(i):
                return True
            i += 1
        return False

    def flush(line: list[Word]) -> None:
        text, start, end = "".join(w[2] for w in line).rstrip(), line[0][0], round(line[-1][1], 3)
        last = cues[-1] if cues else None
        # Don't leave a word or two of a sentence alone on screen.
        joins = last and start - last.end < 0.1 and last.lines[0][-1] not in STOPS
        if joins and _width(text) < 10 and _width(last.lines[0] + text) <= width + LONGER:
            cues[-1] = srt.Cue(last.start, end, (last.lines[0] + text,))
        elif text:
            cues.append(srt.Cue(round(start, 3), end, (text.strip(),)))

    for i, word in enumerate(words):
        cut, mark = 0, stop(i - 1) if line else ""
        if mark == "." or (mark == "," and _width("".join(w[2] for w in line)) > width * 0.4):
            cut = len(line)
        elif line and full([*line, word]) and not soon(i, line):
            cut = len(line) - _loose(line, word[2])
        if cut:
            flush(line[:cut])
        line = [*line[cut:], word]
    if line:
        flush(line)
    return cues


def _loudness(sound: Any) -> Any:
    """How loud voices are (200 to 3500 Hz, in dB), 100 times a second."""
    import numpy

    parts = numpy.abs(numpy.fft.rfft(sound[: len(sound) // 160 * 160].reshape(-1, 160), axis=1))[:, 2:35]
    level = 20 * numpy.log10(numpy.sqrt((parts**2).mean(axis=1)) + 1e-6)
    return numpy.convolve(level, numpy.ones(3) / 3, "same")


def _snap(words: Iterable[Word], sound: Any) -> list[Word]:
    """Whisper lets a word after a pause begin before the pause or in it. Move it to where the voice begins."""
    import numpy

    words, out = list(words), []
    level = _loudness(sound) if words else []
    for start, end, text in words:
        first = int(start * 100)
        part = level[first : int(min(end, start + 1.5) * 100)]
        if len(part) > 8:
            silence = numpy.percentile(level[max(0, first - 200) : first + 300], 10)
            voice = numpy.percentile(level[first : first + 200], 80)
            loud = numpy.flatnonzero(part > max(silence + 10, voice - 14))
            quiet = numpy.diff(loud, prepend=-1)  # how long it was quiet before each loud moment
            begins = loud[(quiet > 20) | (loud == loud[:1]) & (quiet > 9)]  # nobody notices less than that
            if len(begins):
                start = round(start + float(begins[-1]) / 100 - 0.05, 3)
        out.append((start, end, text))
    return out


def _readable(
    cues: list[srt.Cue], until: float = float("inf"), seconds: float = 0.8, blink: float = 0.5
) -> list[srt.Cue]:
    """Keep a short word such as "Wait," on screen until it can be read, or until the next line.

    An empty screen for less than half a second looks like a flicker, so then the line stays until the next one.
    """
    out = []
    for c, after in zip(cues, [c.start for c in cues[1:]] + [until], strict=False):
        end = max(c.end, round(min(c.start + seconds, after), 3))
        out.append(srt.Cue(c.start, after if 0 < after - end < blink else end, c.lines))
    return out


def _simplified(text: str) -> str:
    out = text.translate(str.maketrans(SIMPLIFIED[::2], SIMPLIFIED[1::2]))
    # These three are right in some Simplified words too, so only a traditional line changes them.
    odd = "乾(?![坤隆])|瞭(?!望)|(?<![名原专显土巨编译论合卓])著(?![名作者称述书])"
    return text if out == text else re.sub(odd, lambda m: {"乾": "干", "瞭": "了", "著": "着"}[m[0]], out)


def _mandarin(text: str, language: str) -> str:
    """Tidy up a line: the characters that were asked for, full-width marks, no comma at the end."""
    if language == "zh":
        text = _simplified(text)
    full = str.maketrans(",?!:;", "，？！：；")
    han = "[\u3400-\u9fff]"
    text = re.sub(rf"(?<={han})[,?!:;]+ ?|[,?!:;]+ ?(?={han})", lambda m: m[0].strip().translate(full), text)
    text = re.sub(rf"(?<={han})\.(?![.\w]) ?", "。", text, flags=re.ASCII)
    return text.strip().rstrip("，、,")


def _made_up(text: str) -> bool:
    """Whether hardly anything is left of a text without what Whisper hears in music."""
    letters = [len(re.findall(r"\w", part)) for part in (MADE_UP.sub("", text), text)]
    return 3 * letters[0] < letters[1]


def _tidy(cues: list[srt.Cue], language: str) -> list[srt.Cue]:
    """Leave out music and noise marks, and tidy up Mandarin."""
    if language.startswith("zh"):
        cues = [srt.Cue(c.start, c.end, tuple(_mandarin(line, language) for line in c.lines)) for c in cues]
    texts = [" ".join(c.lines) for c in cues]
    return [c for c, x in zip(cues, texts, strict=True) if x and not NOISE.fullmatch(x) and not _made_up(x)]


def _whisper_cpp(wav: Path, model: str, language: str, work: Path) -> list[srt.Cue]:
    if not Path(model).is_file():
        raise SplitclipError(f"Whisper model not found: {model}\nDownload a ggml model from {MODEL_URL}")
    program = [require("whisper-cli"), "-m", model, "-f", str(wav)]
    if language == "auto":  # find it first, because the hint depends on it
        found = re.search(r"detected language: (\w+) \(p = ([\d.]+)", run([*program, "-l", "auto", "-dl"]).stderr)
        language = found[1] if found and float(found[2]) > 0.5 else "auto"
    base = work / "speech"
    # -ml 45 -sow: short segments split on word boundaries, about one subtitle each.
    options = ["-l", language.partition("-")[0], "-ml", "45", "-sow", "-osrt", "-of", str(base), "-np"]
    if language in HINTS:
        options += ["--prompt", HINTS[language]]
    run([*program, *options])
    out = base.with_suffix(".srt")
    if not out.is_file():
        raise SplitclipError("whisper-cli finished without writing a transcript")
    return _tidy(srt.parse(out.read_text(encoding="utf-8-sig", errors="replace")), language)


def _samples(sound: wave.Wave_read, seconds: float) -> Any:
    """Read on in our own 16 kHz mono file. faster-whisper's reader breaks with some PyAV versions."""
    import numpy

    return numpy.frombuffer(sound.readframes(int(seconds * RATE)), dtype="<i2").astype("float32") / 32768


def _piece(sound: wave.Wave_read, seconds: float) -> Any:
    """The next piece of a long recording, cut at the quietest moment of its last quarter."""
    import numpy

    begin, samples = sound.tell(), _samples(sound, seconds)
    if sound.tell() < sound.getnframes():
        late = len(samples) * 3 // 4
        level = numpy.convolve(_loudness(samples[late:]), numpy.ones(50), "valid")  # half a second
        samples = samples[: late + (int(level.argmin()) + 25) * RATE // 100]
        sound.setpos(begin + len(samples))
    return samples


def _language(loaded: Any, sound: wave.Wave_read) -> str:
    """The spoken language. Music and silence would pass for some other one, so the filter leaves them out."""
    if not loaded.model.is_multilingual:
        return "en"
    best = (0.0, "auto")
    while best[0] < 0.5 and len(samples := _samples(sound, 300)):
        check_cancelled()
        name, sure, _ = loaded.detect_language(samples, vad_filter=True)
        best = max(best, (sure, name))
    sound.rewind()
    return best[1]


def _download(model: str, log: Callable[[str], None], endpoint: str) -> None:
    """Fetch a speech model from huggingface.co, or from the address of a copy of that site."""
    from huggingface_hub import constants

    folder = Path(constants.HF_HUB_CACHE) / f"models--{_repo(model).replace('/', '--')}"
    # Its other way of downloading keeps no count in the files.
    env = {**os.environ, "HF_HUB_DISABLE_XET": "1"} | ({"HF_ENDPOINT": endpoint} if endpoint else {})
    shown = 0
    log("downloading the speech model 0%")
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        size = Path(tmp) / "size"

        def watch() -> None:
            nonlocal shown
            with contextlib.suppress(OSError, ValueError):  # a file moved just now, or the size is not known yet
                total = int(size.read_text())
                have = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
                if (percent := min(99, 100 * have // total)) > shown:
                    shown = percent
                    log(f"downloading the speech model {percent}%")

        try:
            done = run([sys.executable, "-c", FETCH, _repo(model), str(size)], check=False, env=env, watch=watch)
        finally:
            for half in folder.glob("blobs/*.incomplete"):  # up to 500 MB that nothing would use or remove
                half.unlink(missing_ok=True)
    if done.returncode:
        raise SplitclipError((done.stderr.strip().splitlines() or ["the download stopped"])[-1])


def _open(model: str, log: Callable[[str], None]) -> Any:
    from faster_whisper import WhisperModel

    # A model that is here needs no network, and some networks answer with an error.
    how = {"compute_type": "auto", "local_files_only": ready(model)}
    # Not "auto": with an NVIDIA card but without NVIDIA's CUDA libraries, that stops the whole program.
    device = os.environ.get(DEVICE_ENV) or "cpu"
    try:
        return WhisperModel(model, device=device, **how)
    except Exception as e:
        if device == "cpu":
            raise
        log(f"cannot listen on {device}, so the processor does it: {e}")
        return WhisperModel(model, device="cpu", **how)


def _faster_whisper(
    wav: Path, model: str, language: str, log: Callable[[str], None], start: float = 0.0,
    on_cues: OnCues | None = None, endpoint: str = "",
) -> list[srt.Cue]:  # fmt: skip
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # onnxruntime would report to Microsoft
    try:
        import ctranslate2
        import faster_whisper  # noqa: F401
        import onnxruntime

        onnxruntime.disable_telemetry_events()  # the same in Windows
    except (ImportError, OSError) as e:  # a file is missing, or something on the computer took it away
        raise not_started("the speech engine", e) from e

    ctranslate2.set_log_level(logging.ERROR)  # it suggests other devices on every run
    try:
        if _repo(model) and not ready(model):
            _download(model, log, endpoint)
        try:
            loaded = _open(model, log)
        except Exception:
            if os.path.isdir(model) or not ready(model):
                raise
            _download(model, log, endpoint)  # some of its files are missing
            loaded = _open(model, log)
    except (Cancelled, MemoryError):
        raise
    except Exception as e:
        if os.path.isdir(model):
            raise SplitclipError(f"Could not open the speech model in {model}: {e}") from e
        raise SplitclipError(
            f"Could not load the speech model {model!r}: {e}\n"
            "The first run downloads it from huggingface.co. If that site is blocked for you, "
            "set HF_ENDPOINT to a mirror and try again."
        ) from e
    with wave.open(str(wav), "rb") as sound:
        return _listen(loaded, sound, language, log, start, on_cues)


def _lines(words: list[Word], samples: Any, language: str, at: float) -> list[srt.Cue]:
    """The lines of a piece that begins at the second `at`."""
    lines = _readable(_tidy(group_words(_snap(words, samples)), language), len(samples) / RATE)
    return [srt.Cue(round(at + c.start, 3), round(at + c.end, 3), c.lines) for c in lines]


def _listen(
    loaded: Any, sound: wave.Wave_read, language: str, log: Callable[[str], None], start: float, on_cues: OnCues | None
) -> list[srt.Cue]:
    """Piece by piece, because the memory Whisper needs grows with the length of the sound."""
    log("listening 0%")
    if language == "auto":  # find it first, because the hint depends on it
        language = _language(loaded, sound)
    cues: list[srt.Cue] = []
    before: list[int] = []  # what was said last, as Whisper's own tokens: without it a piece forgets punctuation
    told = time.monotonic()
    while len(samples := _piece(sound, PIECE if sound.tell() else FIRST)):
        check_cancelled()
        until, seconds, words = sound.tell() / RATE, len(samples) / RATE, []
        segments, _ = loaded.transcribe(
            samples,
            language=None if language == "auto" else language.partition("-")[0],
            word_timestamps=True,
            vad_filter=True,
            initial_prompt=before or HINTS.get(language),
        )
        at = start + until - seconds
        for segment in segments:  # each step of this loop is where the work happens
            done = (until - seconds + segment.end) * RATE / sound.getnframes()
            log(f"listening {min(99, int(100 * done))}%")
            said = [(float(w.start), float(w.end), w.word) for w in segment.words or []]
            if not _made_up("".join(w[2] for w in said)):
                words += said
                # A high temperature means that Whisper was lost. It forgets such text itself.
                before = [] if segment.temperature > 0.5 else [*before, *segment.tokens][-223:]
            if on_cues and time.monotonic() - told > OFTEN:
                lines = _lines(words, samples, language, at)
                if len(lines) > 2:  # the words to come can still change the last two, but none before them
                    on_cues(cues + lines[:-2], lines[-2].start)
                told = time.monotonic()
            check_cancelled()  # only now, so that a stop keeps what was heard until then
        last = words[-150:]
        if sum(w[2].strip()[-1:] in STOPS + COMMAS for w in last) < len(last) / 25:
            before = []  # hardly any punctuation: begin again
        cues += _lines(words, samples, language, at)
        if on_cues:
            on_cues(list(cues), start + until)
    return cues


def _explained(error: Exception) -> SplitclipError:
    if isinstance(error, MemoryError) or re.search("out of memory|bad_alloc", str(error), re.IGNORECASE):
        advice = "Close other programs and try again, or listen to a shorter part of the video."
        return SplitclipError(f"There is not enough free memory to listen to this video.\n{advice}")
    return SplitclipError(f"Listening stopped because of an error: {error}\nTry again, or choose the spoken language.")


def transcribe(
    video: Path,
    model: str = "",
    language: str = "auto",
    log: Callable[[str], None] = lambda _: None,
    start: float = 0.0,
    end: float | None = None,
    on_cues: OnCues | None = None,
    endpoint: str = "",
) -> list[srt.Cue]:
    """Return the speech in a video, or in the part from `start` to `end`, without music and noise marks.

    Mandarin ("zh", or found by "auto") comes in simplified characters; "zh-hant" gives traditional ones.
    `on_cues` gets all finished lines so far, and the second up to which the video has been heard.
    `endpoint` is another address than https://huggingface.co for the first download of the speech model.
    """
    model, language = _model(model), language.lower()
    if not engine(model) and not _is_file(model):
        raise SplitclipError('Automatic subtitles need one more package: pip install "splitclip[speech]"')
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        wav = Path(tmp) / "audio.wav"
        part = ["-ss", f"{start:.3f}"] if start else []
        if end is not None:
            part += ["-t", f"{end - start:.3f}"]
        info, source = probe(video), ["-i", video.resolve()]
        ffmpeg(
            *([*source, *part] if sound_missing(video, info, start, start) else [*part, *source]),
            # The same track the render uses, with silence kept in front when the sound starts late.
            "-map", f"0:a:{info.audio}", "-af", f"aresample={RATE}:async=1:first_pts=0", "-ac", "1",
            "-c:a", "pcm_s16le", wav,
            *in_step(video, f"v:{info.stream}"),
        )  # fmt: skip
        if not _is_file(model):
            log("listening with faster-whisper (the first run downloads a model)")
            try:
                return _faster_whisper(wav, model or DEFAULT_MODEL, language, log, start, on_cues, endpoint)
            except (MemoryError, RuntimeError, ValueError) as e:
                raise _explained(e) from e
        log("listening with whisper.cpp")
        cues = _readable(_whisper_cpp(wav, model, language, Path(tmp)))
        cues = [srt.Cue(round(start + c.start, 3), round(start + c.end, 3), c.lines) for c in cues]
        if on_cues:
            with wave.open(str(wav), "rb") as sound:
                on_cues(cues, start + sound.getnframes() / RATE)
        return cues


# Traditional characters, each followed by the simplified one: the common characters of TSCharacters.txt from OpenCC
# (https://github.com/BYVoid/OpenCC, Apache License 2.0), without those that are right in both, and a few more.
SIMPLIFIED = re.sub(
    r"\s",
    "",
    """
    丟丢並并亂乱亙亘亞亚佇伫佈布佔占併并來来侖仑侶侣侷局係系俠侠倀伥倆俩倉仓個个們们倖幸倫伦偉伟側侧偵侦偽伪傑杰傖伧傘伞
    備备傢家傭佣傯偬傳传債债傷伤傾倾僅仅僑侨僕仆僥侥僱雇價价儀仪儂侬億亿儈侩儉俭儐傧儔俦儕侪儘尽償偿優优儲储儷俪儻傥儼俨
    兇凶兌兑兒儿兗兖內内兩两冊册冑胄冪幂凍冻凜凛凱凯別别刪删則则剋克剎刹剛刚剝剥剴剀創创剷铲劃划劇剧劉刘劊刽劍剑劑剂勁劲
    動动務务勛勋勝胜勞劳勢势勣绩勳勋勵励勸劝勻匀匯汇匱匮區区協协卹恤卻却厭厌厲厉參参叢丛吳吴吶呐呂吕員员唸念問问啞哑啟启
    喚唤喪丧喫吃喬乔單单喲哟嗆呛嗇啬嗎吗嗚呜嗶哔嘆叹嘍喽嘔呕嘖啧嘗尝嘩哗嘮唠嘯啸嘰叽噓嘘噥哝噯嗳噴喷噸吨噹当嚀咛嚇吓嚐尝
    嚕噜嚥咽嚨咙嚮向嚴严嚶嘤囀啭囁嗫囂嚣囈呓囌苏囑嘱囪囱國国圍围園园圓圆圖图團团執执堅坚堊垩堝埚堯尧報报場场塊块塋茔塒埘
    塗涂塚冢塢坞塵尘塹堑墊垫墜坠墮堕墳坟墾垦壇坛壎埙壓压壘垒壙圹壞坏壟垄壢坜壩坝壯壮壺壶壽寿夠够夢梦夾夹奐奂奧奥奩奁奪夺
    奮奋妝妆姍姗姦奸娛娱婁娄婦妇媧娲媼媪媽妈嫗妪嫵妩嫻娴嬈娆嬋婵嬌娇嬤嬷嬪嫔嬰婴嬸婶孃娘孫孙學学孿孪宮宫寢寝實实寧宁審审
    寫写寬宽寵宠寶宝將将專专尋寻對对導导尷尴屆届屍尸屜屉屢屡層层屨屦屬属岡冈峴岘島岛峽峡崑昆崗岗崙仑崢峥嵐岚嶄崭嶇岖嶸嵘
    嶺岭嶼屿嶽岳巒峦巔巅巖岩帥帅師师帳帐帶带幀帧幃帏幗帼幟帜幣币幫帮幹干幾几庫库廁厕廂厢廄厩廈厦廚厨廝厮廟庙廠厂廢废廣广
    廬庐廳厅弒弑弔吊張张強强彆别彈弹彌弥彎弯彙汇彥彦彫雕彿佛徑径從从徠徕復复徹彻恆恒恥耻悅悦悵怅悶闷悽凄惡恶惱恼惻恻愛爱
    愜惬愴怆愷恺愾忾慄栗態态慍愠慘惨慚惭慟恸慣惯慫怂慮虑慶庆慼戚慾欲憂忧憊惫憐怜憑凭憚惮憤愤憫悯憮怃憲宪憶忆懇恳應应懍懔
    懣懑懲惩懶懒懷怀懸悬懺忏懼惧懾慑戀恋戰战戲戏戶户拋抛挾挟捨舍捫扪捲卷掃扫掄抡掙挣掛挂採采揀拣揚扬換换揮挥損损搖摇搗捣
    搶抢摑掴摟搂摯挚摻掺撈捞撐撑撓挠撥拨撫抚撲扑撳揿撻挞撾挝撿捡擁拥擄掳擇择擊击擋挡擔担據据擠挤擬拟擰拧擱搁擲掷擴扩擷撷
    擺摆擻擞擾扰攆撵攏拢攔拦攙搀攜携攝摄攣挛攤摊攪搅攬揽敗败敘叙敵敌數数斂敛斃毙斕斓斬斩斷断時时晉晋晝昼暈晕暉晖暢畅暫暂
    曄晔曆历曇昙曉晓曖暧曠旷曬晒書书會会朧胧朮术東东枴拐柵栅桿杆梔栀條条梟枭棄弃棗枣棟栋棧栈棲栖楊杨楓枫楨桢業业極极榦干
    榮荣構构槍枪槓杠槨椁槳桨樁桩樂乐樅枞樑梁樓楼標标樞枢樣样樸朴樹树樺桦橈桡橋桥機机橢椭橫横檔档檜桧檢检檣樯檯台檳槟檸柠
    檻槛櫃柜櫓橹櫚榈櫛栉櫝椟櫥橱櫬榇櫻樱欄栏權权欖榄欽钦歎叹歐欧歟欤歡欢歲岁歷历歸归歿殁殘残殤殇殮殓殯殡殲歼殺杀殼壳毀毁
    毆殴氈毡氣气氫氢氬氩氳氲汎泛汙污決决沒没沖冲況况洩泄洶汹浹浃涇泾涼凉淒凄淚泪淨净淪沦淵渊淺浅渙涣減减渦涡測测渾浑湊凑
    湧涌湯汤準准溝沟溫温溼湿滄沧滅灭滌涤滬沪滯滞滲渗滷卤滾滚滿满漁渔漢汉漣涟漬渍漲涨漸渐漿浆潑泼潔洁潛潜潤润潯浔潰溃澀涩
    澆浇澗涧澠渑澤泽澱淀濁浊濃浓濕湿濘泞濛蒙濟济濤涛濫滥濰潍濱滨濺溅濾滤瀆渎瀉泻瀋沈瀏浏瀕濒瀘泸瀝沥瀟潇瀨濑瀰弥瀲潋瀾澜
    灑洒灘滩灣湾灤滦災灾為为烏乌無无煉炼煙烟煥焕煩烦煬炀熒荧熱热熾炽燈灯燉炖燒烧燙烫燜焖營营燦灿燬毁燭烛燴烩燻熏燼烬燾焘
    爍烁爐炉爛烂爭争爺爷爾尔牆墙牘牍牴抵牽牵犖荦犛牦犢犊犧牺狀状狹狭狽狈猙狰猶犹獄狱獅狮獎奖獨独獰狞獲获獵猎獷犷獸兽獺獭
    獻献玀猡現现琺珐琿珲瑣琐瑤瑶瑩莹瑪玛璣玑璦瑷環环璽玺璿璇瓊琼瓏珑瓔璎瓚瓒甌瓯甕瓮產产畝亩畢毕畫画異异當当疇畴疊叠痙痉
    痠酸瘋疯瘍疡瘓痪瘡疮瘧疟瘺瘘療疗癆痨癒愈癘疠癟瘪癡痴癢痒癥症癩癞癬癣癮瘾癱瘫癲癫發发皚皑皰疱皺皱盃杯盜盗盞盏盡尽監监
    盤盘盧卢盪荡眾众睏困睜睁睞睐瞞瞒瞼睑矇蒙矚瞩矯矫硃朱硯砚碩硕確确碼码磚砖磧碛磯矶礎础礙碍礦矿礪砺礫砾礬矾祕秘祿禄禍祸
    禎祯禦御禪禅禮礼禱祷禿秃秈籼稅税稈秆稜棱稟禀種种稱称穀谷穌稣積积穎颖穡穑穢秽穩稳穫获窩窝窪洼窮穷窯窑窺窥竄窜竅窍竇窦
    竊窃競竞筆笔筍笋筧笕箇个箋笺箏筝節节範范築筑篤笃篩筛簍篓簑蓑簞箪簡简簣篑簫箫簽签簾帘籃篮籌筹籟籁籠笼籤签籬篱籮箩籲吁
    粵粤糝糁糞粪糧粮糰团糾纠紀纪紂纣約约紅红紆纡紇纥紉纫紋纹納纳紐纽純纯紕纰紗纱紙纸級级紛纷紜纭紡纺紮扎細细紱绂紲绁紳绅
    紹绍紼绋絀绌終终絃弦組组絆绊結结絕绝絛绦絞绞絡络絢绚給给絨绒統统絲丝絳绛絹绢綁绑綏绥綑捆經经綜综綞缍綠绿綢绸綬绶維维
    綰绾綱纲網网綴缀綵彩綸纶綺绮綻绽綽绰綾绫綿绵緇缁緊紧緒绪緘缄緙缂線线緝缉緞缎締缔緣缘編编緩缓緬缅緯纬緲缈練练緹缇緻致
    縈萦縉缙縊缢縐绉縑缣縛缚縝缜縞缟縣县縫缝縮缩縱纵縲缧縴纤縵缦縷缕縹缥總总績绩繃绷繅缫繆缪繒缯織织繕缮繚缭繞绕繡绣繩绳
    繪绘繫系繭茧繳缴繹绎繼继繽缤續续纏缠纓缨纔才纖纤纜缆缽钵罈坛罌罂罰罚罵骂罷罢羅罗羈羁羋芈羨羡義义羶膻習习翹翘聖圣聞闻
    聯联聰聪聲声聳耸聶聂職职聽听聾聋肅肃脅胁脈脉脣唇脫脱脹胀腎肾腦脑腫肿腳脚腸肠膚肤膠胶膩腻膽胆膾脍膿脓臉脸臍脐臏膑臘腊
    臚胪臟脏臥卧臨临臺台與与興兴舉举舊旧艙舱艦舰艱艰艷艳芻刍苧苎茲兹荊荆莊庄莖茎莢荚莧苋華华菴庵萇苌萊莱萬万萵莴葉叶葦苇
    葷荤蒞莅蒼苍蓀荪蓆席蓋盖蓮莲蔔卜蔣蒋蔥葱蔭荫蕩荡蕪芜蕭萧薊蓟薑姜薔蔷薦荐薩萨薺荠藍蓝藝艺藥药藪薮藹蔼藺蔺蘆芦蘇苏蘊蕴
    蘋苹蘚藓蘭兰蘿萝處处虛虚虜虏號号虧亏蛻蜕蜆蚬蝕蚀蝦虾蝨虱蝸蜗螞蚂螢萤螻蝼蟈蝈蟬蝉蟯蛲蟲虫蟻蚁蠅蝇蠍蝎蠔蚝蠟蜡蠣蛎蠱蛊
    蠶蚕蠻蛮術术衛卫衝冲衹只袞衮裊袅補补裝装裡里製制複复褲裤褸褛褻亵襖袄襠裆襤褴襪袜襬摆襯衬襲袭見见規规覓觅視视覦觎親亲
    覬觊覲觐覺觉覽览觀观觴觞觸触訂订訃讣計计訊讯訌讧討讨訐讦訓训訕讪訖讫託托記记訛讹訝讶訟讼訢欣訣诀訥讷訪访設设許许訴诉
    訶诃診诊註注証证詁诂詆诋詐诈詔诏評评詛诅詞词詠咏詢询詣诣試试詩诗詫诧詬诟詭诡詮诠詰诘話话該该詳详詼诙誅诛誇夸誌志認认
    誑诳誕诞誘诱誚诮語语誠诚誡诫誣诬誤误誥诰誦诵誨诲說说誰谁課课誶谇誹诽誼谊調调諂谄諄谆談谈諉诿請请諍诤諒谅論论諛谀諜谍
    諦谛諧谐諫谏諭谕諮咨諱讳諳谙諶谌諷讽諸诸諺谚諼谖諾诺謀谋謁谒謂谓謄誊謊谎謎谜謐谧謗谤謙谦講讲謝谢謠谣謨谟謫谪謬谬謹谨
    譁哗證证譎谲譏讥識识譙谯譚谭譜谱譟噪譫谵譯译議议譴谴護护譽誉讀读變变讒谗讓让讖谶讚赞讜谠豈岂豎竖豐丰豔艳豬猪貍狸貓猫
    貝贝貞贞負负財财貢贡貧贫貨货販贩貪贪貫贯責责貯贮貳贰貴贵貶贬買买貸贷費费貼贴貽贻貿贸賀贺賁贲賂赂賃赁賄贿賅赅資资賈贾
    賊贼賑赈賒赊賓宾賜赐賞赏賠赔賡赓賢贤賣卖賤贱賦赋質质賬账賭赌賴赖賺赚賻赙購购賽赛贅赘贈赠贊赞贍赡贏赢贓赃贖赎贗赝贛赣
    趕赶趙赵趨趋跡迹踐践踴踊蹕跸蹟迹蹣蹒蹤踪蹺跷躉趸躊踌躋跻躍跃躑踯躓踬躡蹑躪躏軀躯車车軋轧軌轨軍军軒轩軔轫軛轭軟软軸轴
    軻轲軼轶軾轼較较載载輊轾輒辄輓挽輔辅輕轻輛辆輜辎輝辉輞辋輟辍輥辊輦辇輩辈輪轮輯辑輳辏輸输輻辐輾辗輿舆轂毂轄辖轅辕轉转
    轍辙轎轿轔辚轟轰轡辔辦办辭辞辮辫辯辩農农迴回逕径這这連连週周進进遊游運运過过達达違违遙遥遜逊遞递遠远適适遲迟遷迁選选
    遺遗遼辽邁迈還还邇迩邊边邏逻邐逦郵邮鄉乡鄒邹鄧邓鄭郑鄰邻鄴邺酈郦醃腌醜丑醞酝醫医醬酱釀酿釁衅釅酽釋释釗钊釘钉釙钋針针
    釣钓釦扣釧钏釩钒釵钗鈉钠鈍钝鈐钤鈑钣鈔钞鈕钮鈞钧鈣钙鈴铃鈷钴鈸钹鈹铍鈽钸鈾铀鈿钿鉀钾鉅巨鉉铉鉍铋鉑铂鉗钳鉚铆鉛铅鉤钩
    鉸铰鉻铬銀银銅铜銑铣銓铨銖铢銘铭銜衔銨铵銬铐銳锐銷销銻锑銼锉鋁铝鋅锌鋇钡鋒锋鋤锄鋪铺鋰锂鋸锯鋼钢錄录錐锥錕锟錘锤錙锱
    錚铮錠锭錢钱錦锦錨锚錫锡錮锢錯错錳锰錶表鍊炼鍋锅鍍镀鍔锷鍛锻鍥锲鍬锹鍰锾鍵键鍾钟鎂镁鎊镑鎖锁鎘镉鎚锤鎢钨鎬镐鎮镇鎰镒
    鎳镍鏃镞鏈链鏍镙鏑镝鏗铿鏘锵鏜镗鏝镘鏟铲鏡镜鏢镖鏤镂鏨錾鏽锈鐃铙鐘钟鐫镌鐮镰鐲镯鐳镭鐵铁鐸铎鐺铛鑄铸鑑鉴鑒鉴鑠铄鑣镳
    鑪炉鑰钥鑲镶鑷镊鑼锣鑽钻鑾銮鑿凿長长門门閂闩閃闪閉闭開开閎闳閏闰閑闲閒闲間间閔闵閘闸閡阂閣阁閤合閥阀閨闺閩闽閭闾閱阅
    閻阎闆板闈闱闊阔闋阕闌阑闐阗闔阖闕阙闖闯關关闡阐闢辟陘陉陝陕陣阵陰阴陳陈陸陆陽阳隊队階阶隕陨際际隨随險险隱隐隴陇隸隶
    隻只雋隽雖虽雙双雛雏雜杂雞鸡離离難难雲云電电霑沾霧雾霽霁靂雳靄霭靈灵靜静靦腼靨靥鞏巩鞦秋韁缰韃鞑韆千韉鞯韋韦韌韧韓韩
    韜韬韻韵響响頁页頂顶頃顷項项順顺須须頊顼頌颂預预頑顽頒颁頓顿頗颇領领頜颌頡颉頤颐頭头頰颊頷颔頸颈頹颓頻频顆颗題题額额
    顎颚顏颜顓颛願愿顛颠類类顥颢顧顾顫颤顯显顰颦顱颅風风颯飒颱台颳刮颶飓颺扬颼飕飄飘飛飞飢饥飩饨飪饪飭饬飯饭飲饮飴饴飼饲
    飽饱飾饰餃饺餅饼餉饷養养餌饵餒馁餓饿餘余餚肴餛馄餞饯餡馅館馆餵喂餾馏餿馊饅馒饉馑饑饥饒饶饗飨饜餍饞馋馬马馭驭馮冯馱驮
    馳驰馴驯駁驳駐驻駑驽駒驹駕驾駙驸駛驶駝驼駟驷駢骈駭骇駱骆駿骏騁骋騎骑騖骛騙骗騫骞騰腾騷骚騾骡驀蓦驃骠驅驱驍骁驕骄驗验
    驚惊驛驿驟骤驢驴驥骥驪骊骯肮髏髅髒脏體体髖髋髮发鬆松鬍胡鬚须鬢鬓鬥斗鬧闹鬨哄鬱郁魎魉魘魇魚鱼魯鲁魷鱿鮑鲍鮪鲔鮫鲛鮭鲑
    鮮鲜鯀鲧鯉鲤鯊鲨鯖鲭鯛鲷鯧鲳鯨鲸鯽鲫鰍鳅鰓鳃鰥鳏鰭鳍鰱鲢鰻鳗鰾鳔鱉鳖鱔鳝鱖鳜鱗鳞鱟鲎鱷鳄鱸鲈鳥鸟鳩鸠鳳凤鳴鸣鳶鸢鴆鸩
    鴉鸦鴕鸵鴛鸳鴣鸪鴦鸯鴨鸭鴻鸿鴿鸽鵑鹃鵝鹅鵠鹄鵡鹉鵪鹌鵬鹏鵲鹊鶉鹑鶯莺鶴鹤鷂鹞鷓鹧鷗鸥鷥鸶鷹鹰鷺鹭鸚鹦鸛鹳鸞鸾鹵卤鹹咸
    鹼碱鹽盐麗丽麥麦麩麸麵面麼么黃黄黌黉點点黨党黴霉黷黩鼕冬鼴鼹齊齐齋斋齒齿齜龇齟龃齡龄齣出齦龈齧啮齪龊齬龉齲龋齷龌龍龙
    龐庞龔龚龜龟後后於于夥伙徵征摺折麽么菸烟囉啰誒诶妳你牠它
    """,
)
