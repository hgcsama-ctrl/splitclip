"""Draw subtitles and tags as transparent PNGs.

Drawing with Pillow rather than ffmpeg's `subtitles` or `drawtext` filters means any
ffmpeg build works, including Homebrew's default one, which ships without libass.
"""

from __future__ import annotations

import math
import re

from PIL import Image, ImageDraw, ImageFont

from . import fonts
from .errors import SplitclipError
from .spec import TITLE_ROWS, Sub
from .srt import speaker_prefix

COLOURS = {"normal": (255, 255, 255), "gold": (255, 224, 92), "red": (255, 92, 92)}
TRANSLATION = (160, 170, 188)
MARGIN = 45
SMALLEST = 18
INK, YELLOW = (20, 20, 20), (255, 221, 0)
# A word stays whole in writing with spaces, from Latin to Korean, and so does a number with its unit, like 128块.
# Any other character may start a new line.
_LETTER = r"[!-~\u00a1-\u058f\u1e00-\u1fff\u2018-\u201d\uac00-\ud7a3]"
_TOKENS = re.compile(
    rf"{_LETTER}*[0-9][\u4e00-\u9fff]\s*|{_LETTER}+\s*|[零〇一二两三四五六七八九十百千万亿]{{2,}}|\s+|.", re.S
)
_NO_LINE_START = set("，。！？、；：”’）》」』…,.!?;:)")
# Up to a mark, or a space in Chinese. A dot inside a number is not a mark.
_PHRASES = re.compile(r".+?(?:[，。！？、；：…]+|[,.!?;:]+(?=\s|$)|(?<=[\u3400-\u9fff])(?=\s)|$)")
_ACCENTED = re.compile(r".[\u0300-\u036f]*", re.S)


def _parts(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """What stays together in a row: words, but only letters of a word that is wider than the row, like NOOOO."""
    words = _TOKENS.findall(text)
    return [x for w in words for x in (_ACCENTED.findall(w) if font.getlength(w.rstrip()) > width else [w])]


def wrap(text: str, size: int, width: int, face: fonts.Face | None = None) -> list[str]:
    font = fonts.load(size, face)
    lines, line = [], ""
    for token in _parts(text, font, width):
        # One or two marks may stick out at the end of a row, but not twenty of them.
        room = width + 2 * size if token[0] in _NO_LINE_START else width
        if line and font.getlength((line + token).rstrip()) > room:
            lines.append(line.rstrip())
            line = ""
        line += token
    return [*lines, line.rstrip()]


def fit(text: str, width: int, size: int, smallest: int, face: fonts.Face | None = None) -> tuple[int, list[str]]:
    """Shrink to one line if that stays readable, otherwise wrap at a middle size."""
    for s in range(size, smallest - 1, -1):
        if fonts.load(s, face).getlength(text) <= width:
            return s, [text]
    font, rows = fonts.load(smallest, face), wrap(text, smallest, width, face)
    if len(rows) == 2:
        even = halves(text, smallest, width, face, _parts(text, font, width))
        if max(map(font.getlength, even)) <= width + 2 * smallest:  # not so after a long row of marks
            rows = even
    return smallest, rows


def halves(
    text: str, size: int, width: int, face: fonts.Face | None = None, tokens: list[str] | None = None
) -> list[str]:
    """Break a line in two rows: after a punctuation mark or as evenly as possible.

    The mark wins if both rows fit and the longer one is less than 1.5 times as wide as in the even version.
    """
    font, tokens = fonts.load(size, face), tokens or _TOKENS.findall(text)
    best, least = [text], math.inf
    for i in range(1, len(tokens)):
        if tokens[i][0] in _NO_LINE_START:
            continue
        rows = ["".join(tokens[:i]).rstrip(), "".join(tokens[i:]).strip()]
        longest = max(map(font.getlength, rows))
        # Many people write Chinese subtitles with a space in place of a comma.
        if longest <= width and (tokens[i - 1].isspace() or rows[0][-1:] in _NO_LINE_START):
            longest /= 1.5
        if longest < least:
            best, least = rows, longest
    return best


def subtitle(sub: Sub, width: int, height: int, outline: bool = False, scale: float = 1.0) -> Image.Image:
    """A subtitle block, centred in a transparent width x height image.

    `outline` adds a dark edge, for text that sits on the picture instead of a black bar.
    `scale` makes the letters bigger, as long as the whole subtitle still fits.
    """
    prefix = speaker_prefix(sub.speaker, sub.text)
    main, face = fonts.pick(prefix + sub.text)
    if not main.startswith(prefix):
        prefix = ""
    second, second_face = fonts.pick(sub.translation) if sub.translation else ("", None)
    if second and second_face and not main:  # nothing but emoji, which can't be drawn
        main, face, second = second, second_face, ""
    inner = width - 2 * MARGIN
    biggest, second_size, second_least, big = 50, 32, 24, False
    if scale > 1:  # two even rows of big letters read better than one row of small ones
        biggest, second_size, second_least, big = (round(n * scale) for n in (50, 32, 24, 1))
    while True:
        if big and biggest < 40:  # too much text for that
            biggest, second_size, second_least, big = 50, 32, 24, False
        if big:
            size, lines = biggest, [main]
            if fonts.load(size, face).getlength(main) > inner:
                lines = halves(main, size, inner, face)
        else:
            size, lines = fit(main, inner, biggest, min(biggest, 36), face)
        small, small_lines = (0, [])
        if second:
            small, small_lines = fit(second, inner, min(second_size, biggest), min(second_least, biggest), second_face)
        lead, small_lead = round(size * 1.25), round(small * 1.35)
        gap = 8 if small_lines else 0
        total = lead * len(lines) + gap + small_lead * len(small_lines)
        if total <= height - 4 and (not big or all(fonts.load(size, face).getlength(x) <= inner for x in lines)):
            break
        biggest -= 2 if big else 4
        if biggest < SMALLEST:
            raise SplitclipError(f"Subtitle is too long to read on screen, split it up: {sub.text[:40]!r}...")

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    edge = {"stroke_width": 4, "stroke_fill": (0, 0, 0, 230)} if outline else {}
    y = (height - total) / 2
    font = fonts.load(size, face)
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
        font = fonts.load(small, second_face)
        draw.text((width / 2, y + small_lead / 2), line, font=font, fill=colour, anchor="mm", **edge)
        y += small_lead
    return img


def tag(text: str, max_width: int) -> Image.Image:
    """A small dark label for context, such as what is on screen."""
    text, face = fonts.pick(text)
    size, lines = fit(text, max_width - 28, 26, 18, face)
    font = fonts.load(size, face)
    lead = round(size * 1.3)
    width = round(max(font.getlength(line) for line in lines)) + 28
    height = lead * len(lines) + 14
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), 8, fill=(0, 0, 0, 185), outline=(255, 255, 255, 60))
    for i, line in enumerate(lines):
        draw.text((14, 7 + lead * (i + 0.5)), line, font=font, fill=(240, 244, 250), anchor="lm")
    return img


def _even(text: str, size: int, width: int, face: fonts.Face, most: int) -> list[str]:
    """As few rows as possible, all about as long. Better three that end with a pause than two that cut a word."""
    font = fonts.load(size, face)
    if font.getlength(text) <= width:
        return [text]
    two = halves(text, size, width, face)
    if len(two) == 2 and max(map(font.getlength, two)) <= width:
        phrases = [words.strip() for words in _PHRASES.findall(text)]
        pauses = {len("".join(phrases[:n]).replace(" ", "")) for n in range(len(phrases))}
        if len(two[0].replace(" ", "")) in pauses or not 2 < len(phrases) <= most:
            return two
        return phrases if max(map(font.getlength, phrases)) <= width else two
    rows = wrap(text, size, width, face)
    for narrower in range(width - size // 2, width // 2, -size // 2):
        closer = wrap(text, size, narrower, face)
        if len(closer) > len(rows):
            break
        rows = closer
    return rows


def title(text: str, width: int, scale: float = 1.0) -> Image.Image | None:
    """Big words for the start of a clip: a yellow block for each row. None if there is nothing but emoji."""
    parts = [(words, face) for words, face in map(fonts.pick, text.split("\n")) if words]
    if not parts:
        return None
    most = TITLE_ROWS + 1 - len(parts)
    for size in range(round(64 * scale), round(40 * scale) - 1, -2):
        pad = round(size * 0.4)
        broken = [(_even(words, size, width - 2 * pad, face, most), fonts.load(size, face)) for words, face in parts]
        rows = [(row, font) for part, font in broken for row in part]
        widths = [round(font.getlength(row)) + 2 * pad for row, font in rows]
        if len(rows) <= TITLE_ROWS and max(widths) <= width:  # a mark at the end of a row may stick out
            break
    else:
        raise SplitclipError(f"`title` does not fit in {TITLE_ROWS} rows, make it shorter: {text[:40]!r}...")
    height, gap = round(size * 1.42), round(size * 0.15)
    img = Image.new("RGBA", (max(widths), (height + gap) * len(rows) - gap), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for i, ((row, font), wide) in enumerate(zip(rows, widths, strict=True)):
        x, y = (img.width - wide) / 2, i * (height + gap)
        draw.rounded_rectangle((x, y, x + wide - 1, y + height - 1), round(size * 0.19), fill=YELLOW)
        draw.text((img.width / 2, y + height / 2), row, font=font, fill=INK, anchor="mm")
    return img


def speed_mark(speed: float, scale: float = 1.0) -> Image.Image:
    """Two triangles and how many times faster the picture runs."""
    size, big = round(40 * scale), 4
    text, face = fonts.pick(f"×{speed:.3g}")
    font = fonts.load(size, face)
    side, pad = round(size * 0.62), round(size * 0.4)
    width, height = round(font.getlength(text)) + 2 * side + round(2.6 * pad), round(size * 1.5)
    img = Image.new("RGBA", (width * big, height * big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)  # in large first, so that slanted edges come out smooth
    draw.rounded_rectangle((0, 0, width * big - 1, height * big - 1), 8 * big, fill=(0, 0, 0, 185))
    for x in (pad, pad + side):
        top, low = (height - side * 1.15) / 2, (height + side * 1.15) / 2
        draw.polygon([(a * big, b * big) for a, b in ((x, top), (x + side, height / 2), (x, low))], fill=YELLOW)
    img = img.resize((width, height), Image.Resampling.LANCZOS)
    at = pad * 1.6 + 2 * side, height / 2
    ImageDraw.Draw(img).text(at, text, font=font, fill=COLOURS["normal"], anchor="lm")
    return img


def stack(images: list[Image.Image]) -> Image.Image:
    """Labels below each other."""
    img = Image.new("RGBA", (max(i.width for i in images), sum(i.height + 8 for i in images) - 8), (0, 0, 0, 0))
    y = 0
    for image in images:
        img.paste(image, (0, y))
        y += image.height + 8
    return img
