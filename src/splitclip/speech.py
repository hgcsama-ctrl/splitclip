"""Speech to subtitles, on this computer.

Two engines work: the faster-whisper package, which downloads its model by itself, and
whisper.cpp's `whisper-cli` with a ggml model file that you point to.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import shutil
import tempfile
import wave
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import srt
from .errors import SplitclipError, not_started
from .media import check_cancelled, ffmpeg, probe, require, run

MODEL_ENV = "SPLITCLIP_WHISPER_MODEL"
DEVICE_ENV = "SPLITCLIP_WHISPER_DEVICE"  # "cuda" for an NVIDIA card with the CUDA libraries installed
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/tree/main"
DEFAULT_MODEL = "small"
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
STOPS, COMMAS = "。！？.!?", "，、；,;"
# Whisper marks sounds that are not speech, such as [MUSIC] or (applause).
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)")


def _model(model: str) -> str:
    return model or os.environ.get(MODEL_ENV, "")


def _is_file(model: str) -> bool:
    return model.endswith((".bin", ".gguf")) or os.path.isfile(model)


def engine(model: str = "") -> str:
    """The engine that would be used, or an empty string."""
    if _is_file(_model(model)):
        return "whisper.cpp" if shutil.which("whisper-cli") else ""
    return "faster-whisper" if importlib.util.find_spec("faster_whisper") else ""


def ready(model: str = "") -> bool:
    """Whether the speech model is already on this computer, so listening starts without a download."""
    model = _model(model) or DEFAULT_MODEL
    if _is_file(model) or os.path.isdir(model):
        return os.path.exists(model)
    try:
        from huggingface_hub import try_to_load_from_cache

        repo = model if "/" in model else f"Systran/faster-whisper-{model}"
        return isinstance(try_to_load_from_cache(repo, "model.bin"), str)
    except Exception:  # an unknown name or another version of that package: say no, and nothing is lost
        return False


def _width(text: str) -> int:
    """Rough width: a CJK character takes the room of two Latin ones."""
    return len(text) + len(CJK.findall(text))


def group_words(words: Iterable[tuple[float, float, str]], width: int = 42, seconds: float = 5.0) -> list[srt.Cue]:
    """Join words into subtitle-sized cues, breaking at pauses, punctuation and long lines."""
    cues: list[srt.Cue] = []
    text, start, end = "", 0.0, 0.0

    def flush() -> None:
        line = text.strip()
        last = cues[-1] if cues else None
        # Don't leave a word or two of a sentence alone on screen.
        if last and _width(line) < 10 and start - last.end < 0.1 and last.lines[0][-1] not in STOPS:
            space = " " if text.startswith(" ") else ""
            cues[-1] = srt.Cue(last.start, round(end, 3), (last.lines[0] + space + line,))
        elif line:
            cues.append(srt.Cue(round(start, 3), round(end, 3), (line,)))

    for w_start, w_end, word in words:
        mark = text.rstrip()[-1:]
        full = _width(text + word) > width or w_end - start > seconds
        pause = w_start - end > 0.6 or (mark and mark in STOPS)
        clause = mark and mark in COMMAS and _width(text) > width * 0.4
        if text and (full or pause or clause):
            flush()
            text = ""
        if not text:
            start = w_start
        text, end = text + word, w_end
    if text:
        flush()
    return cues


def _readable(cues: list[srt.Cue], seconds: float = 0.8) -> list[srt.Cue]:
    """Keep a short word such as "Wait," on screen until it can be read, or until the next line."""
    until = [c.start for c in cues[1:]] + [float("inf")]
    return [
        srt.Cue(c.start, max(c.end, round(min(c.start + seconds, end), 3)), c.lines)
        for c, end in zip(cues, until, strict=False)
    ]


def _whisper_cpp(wav: Path, model: str, language: str, work: Path) -> list[srt.Cue]:
    if not Path(model).is_file():
        raise SplitclipError(f"Whisper model not found: {model}\nDownload a ggml model from {MODEL_URL}")
    base = work / "speech"
    # -ml 45 -sow: short segments split on word boundaries, about one subtitle each.
    options = ["-l", language, "-ml", "45", "-sow", "-osrt", "-of", str(base), "-np"]
    run([require("whisper-cli"), "-m", model, "-f", str(wav), *options])
    out = base.with_suffix(".srt")
    if not out.is_file():
        raise SplitclipError("whisper-cli finished without writing a transcript")
    return srt.parse(out.read_text(encoding="utf-8-sig", errors="replace"))


def _samples(wav: Path) -> Any:
    """Read our own 16 kHz mono file. faster-whisper's reader breaks with some PyAV versions."""
    import numpy

    with wave.open(str(wav), "rb") as f:
        data = f.readframes(f.getnframes())
    return numpy.frombuffer(data, dtype="<i2").astype("float32") / 32768


def _faster_whisper(wav: Path, model: str, language: str, log: Callable[[str], None]) -> list[srt.Cue]:
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # onnxruntime would report to Microsoft
    try:
        import ctranslate2
        import onnxruntime
        from faster_whisper import WhisperModel

        onnxruntime.disable_telemetry_events()  # the same in Windows
    except (ImportError, OSError) as e:  # a file is missing, or something on the computer took it away
        raise not_started("the speech engine", e) from e

    ctranslate2.set_log_level(logging.ERROR)  # it suggests other devices on every run
    try:
        # Not "auto": with an NVIDIA card but without NVIDIA's CUDA libraries, that stops the whole program.
        how = {"device": os.environ.get(DEVICE_ENV) or "cpu", "compute_type": "auto"}
        try:  # a model that is here needs no network, and some networks answer with an error
            loaded = WhisperModel(model, **how, local_files_only=ready(model))
        except Exception:
            if os.path.isdir(model) or not ready(model):
                raise
            loaded = WhisperModel(model, **how)  # some of its files are missing
    except Exception as e:
        if os.path.isdir(model):
            raise SplitclipError(f"Could not open the speech model in {model}: {e}") from e
        raise SplitclipError(
            f"Could not load the speech model {model!r}: {e}\n"
            "The first run downloads it from huggingface.co. If that site is blocked for you, "
            "set HF_ENDPOINT to a mirror and try again."
        ) from e
    segments, about = loaded.transcribe(
        _samples(wav),
        language=None if language == "auto" else language,
        word_timestamps=True,
        vad_filter=True,
        # Without a hint Whisper often writes Mandarin in traditional characters, unpunctuated.
        initial_prompt="以下是普通话的句子。" if language == "zh" else None,
    )

    def words() -> Iterable[tuple[float, float, str]]:
        for segment in segments:  # each step of this loop is where the work happens
            check_cancelled()
            log(f"listening {min(99, int(100 * segment.end / max(about.duration, 1)))}%")
            yield from ((w.start, w.end, w.word) for w in segment.words or [])

    return group_words(words())


def transcribe(
    video: Path, model: str = "", language: str = "auto", log: Callable[[str], None] = lambda _: None
) -> list[srt.Cue]:
    """Return the speech in a video as subtitles, without music and noise marks."""
    model = _model(model)
    if not engine(model) and not _is_file(model):
        raise SplitclipError('Automatic subtitles need one more package: pip install "splitclip[speech]"')
    with tempfile.TemporaryDirectory(prefix="splitclip-") as tmp:
        wav = Path(tmp) / "audio.wav"
        # The same track the render uses, with silence kept in front when the sound starts late.
        line = "aresample=16000:async=1:first_pts=0"
        ffmpeg(
            "-i",
            video.resolve(),
            "-map",
            f"0:a:{probe(video).audio}",
            "-af",
            line,
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            wav,
        )
        if _is_file(model):
            log("listening with whisper.cpp")
            cues = _whisper_cpp(wav, model, language, Path(tmp))
        else:
            log("listening with faster-whisper (the first run downloads a model)")
            cues = _faster_whisper(wav, model or DEFAULT_MODEL, language, log)
    return _readable([c for c in cues if c.lines and not NOISE.fullmatch(" ".join(c.lines))])
