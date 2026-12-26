"""Reading and writing SRT subtitles."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .spec import FPS, Spec

# WebVTT may leave out the hours.
_ONE = r"(?:(\d+):)?(\d+):(\d+)[,.](\d{1,3})"
_TIME = re.compile(rf"{_ONE}\s*-->\s*{_ONE}")

# Styling some programs write: <i>, <font color=...>, {\\an8}.
_TAGS = re.compile(r"</?[a-zA-Z][^>]*>|\{\\[^}]*\}")
_EAST_ASIAN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    lines: tuple[str, ...]


def timestamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _seconds(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def parse(text: str) -> list[Cue]:
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").lstrip("\ufeff").strip()):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            if m := _TIME.search(line):
                g = m.groups()
                body = tuple(x for y in lines[i + 1 :] if (x := _TAGS.sub("", y).strip()))
                cues.append(Cue(_seconds(*g[:4]), _seconds(*g[4:]), body))
                break
    return cues


def two_languages(cues: list[Cue]) -> bool:
    """Whether second lines are translations, rather than the rest of a long line."""
    pairs = [c.lines for c in cues if len(c.lines) == 2]
    mixed = sum(bool(_EAST_ASIAN.search(a)) != bool(_EAST_ASIAN.search(b)) for a, b in pairs)
    return bool(pairs) and mixed * 2 > len(pairs)


def join(lines: tuple[str, ...]) -> str:
    """Put a wrapped line back together."""
    text = ""
    for line in lines:
        close = text and _EAST_ASIAN.search(text[-1]) and _EAST_ASIAN.search(line[:1])
        text += line if close or not text else " " + line
    return text


def dump(cues: list[Cue]) -> str:
    return "\n".join(
        f"{i}\n{timestamp(c.start)} --> {timestamp(c.end)}\n" + "\n".join(c.lines) + "\n" for i, c in enumerate(cues, 1)
    )


def speaker_prefix(speaker: str, text: str) -> str:
    """Full-width colon before CJK text, a normal one before everything else."""
    if not speaker:
        return ""
    return f"{speaker}：" if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text) else f"{speaker}: "


def from_spec(spec: Spec) -> list[Cue]:
    cues: list[Cue] = []
    offset = 0.0
    for before, shot in zip([None, *spec.shots], spec.shots, strict=False):
        goes_on = before and before.src == shot.src and abs(before.start + before.duration - shot.start) < 1 / FPS
        last = cues[-1] if cues and goes_on else None
        for s in shot.subs:
            lines = [speaker_prefix(s.speaker, s.text) + s.text]
            if s.translation:
                lines.append(s.translation)
            cue = Cue(offset + s.start, offset + min(s.end, shot.duration), tuple(lines))
            if last and last.lines == cue.lines and cue.start - last.end < 1 / FPS:  # only the boxes change there
                cue = Cue(cues.pop().start, cue.end, cue.lines)
            cues.append(cue)
            last = None
        offset += shot.duration
    return cues
