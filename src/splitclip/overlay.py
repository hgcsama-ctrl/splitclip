"""Draw subtitles and tags as transparent PNGs.

Drawing with Pillow rather than ffmpeg's `subtitles` or `drawtext` filters means any
ffmpeg build works, including Homebrew's default one, which ships without libass.
"""

from __future__ import annotations

import re

from PIL import Image, ImageDraw

from . import fonts
from .errors import SplitclipError
from .spec import Sub
from .srt import speaker_prefix

COLOURS = {"normal": (255, 255, 255), "gold": (255, 224, 92), "red": (255, 92, 92)}
TRANSLATION = (160, 170, 188)
MARGIN = 45
SMALLEST = 18
# A Latin word stays whole; any other character may start a new line.
_TOKENS = re.compile(r"[!-~\u00a1-\u024f]+\s*|\s+|.", re.S)
_NO_LINE_START = set("，。！？、；：”’）》」』…,.!?;:)")


def wrap(text: str, size: int, width: int) -> list[str]:
    font = fonts.load(size)
    lines, line = [], ""
    for token in _TOKENS.findall(text):
        if line and token[0] not in _NO_LINE_START and font.getlength((line + token).rstrip()) > width:
            lines.append(line.rstrip())
            line = ""
        line += token
    return [*lines, line.rstrip()]


def fit(text: str, width: int, size: int, smallest: int) -> tuple[int, list[str]]:
    """Shrink to one line if that stays readable, otherwise wrap at a middle size."""
    for s in range(size, smallest - 1, -1):
        if fonts.load(s).getlength(text) <= width:
            return s, [text]
    return smallest, wrap(text, smallest, width)


def subtitle(sub: Sub, width: int, height: int, outline: bool = False) -> Image.Image:
    """A subtitle block, centred in a transparent width x height image.

    `outline` adds a dark edge, for text that sits on the picture instead of a black bar.
    """
    prefix = speaker_prefix(sub.speaker, sub.text)
    inner = width - 2 * MARGIN
    biggest = 50
    while True:
        size, lines = fit(prefix + sub.text, inner, biggest, min(biggest, 36))
        small, small_lines = (0, [])
        if sub.translation:
            small, small_lines = fit(sub.translation, inner, min(32, biggest), min(24, biggest))
        lead, small_lead = round(size * 1.25), round(small * 1.35)
        gap = 8 if small_lines else 0
        total = lead * len(lines) + gap + small_lead * len(small_lines)
        if total <= height - 4:
            break
        biggest -= 4
        if biggest < SMALLEST:
            raise SplitclipError(f"Subtitle is too long to read on screen, split it up: {sub.text[:40]!r}...")

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    edge = {"stroke_width": 4, "stroke_fill": (0, 0, 0, 230)} if outline else {}
    y = (height - total) / 2
    font = fonts.load(size)
    for i, line in enumerate(lines):
        x = (width - font.getlength(line)) / 2
        mid = y + lead / 2
        if i == 0 and prefix and line.startswith(prefix.rstrip()):
            head = line[: len(prefix)]
            draw.text((x, mid), head, font=font, fill=sub.speaker_col, anchor="lm", **edge)
            x += font.getlength(head)
            line = line[len(prefix) :]
        draw.text((x, mid), line, font=font, fill=COLOURS[sub.emphasis], anchor="lm", **edge)
        y += lead
    y += gap
    for line in small_lines:
        colour = (235, 238, 245) if outline else TRANSLATION
        draw.text((width / 2, y + small_lead / 2), line, font=fonts.load(small), fill=colour, anchor="mm", **edge)
        y += small_lead
    return img


def tag(text: str, max_width: int) -> Image.Image:
    """A small dark label for context, such as what is on screen."""
    size, lines = fit(text, max_width - 28, 26, 18)
    font = fonts.load(size)
    lead = round(size * 1.3)
    width = round(max(font.getlength(line) for line in lines)) + 28
    height = lead * len(lines) + 14
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), 8, fill=(0, 0, 0, 185), outline=(255, 255, 255, 60))
    for i, line in enumerate(lines):
        draw.text((14, 7 + lead * (i + 0.5)), line, font=font, fill=(240, 244, 250), anchor="lm")
    return img
