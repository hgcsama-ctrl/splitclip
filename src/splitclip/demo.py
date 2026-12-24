"""Draw a small fake livestream, so the demo ships no one else's footage."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import fonts
from .errors import SplitclipError
from .media import require

SIZE = (1920, 1080)
SECONDS = 11
RATE = 15
CAM_BOX = (0, 734, 438, 346)
CODE = (
    ("def build_game():", (198, 160, 246)),
    ('    engine = "the good one"', (238, 212, 159)),
    ("    agents = spawn(53)", (138, 173, 244)),
    ("    while agents:", (198, 160, 246)),
    ('        agents.work("faster")', (138, 173, 244)),
    ("        budget -= 8240", (237, 135, 150)),
    ("    return browser_game", (166, 218, 149)),
)

SPEC = {
    "id": "demo",
    "src": "demo-source.mp4",
    "cover_at": 5.0,
    "shots": [
        {
            "sid": "01_hook",
            "start": 0.0,
            "end": 4.0,
            "cam_crop": list(CAM_BOX),
            "scr_crop": [485, 130, 1000, 818],
            "context_tag": "53 agents, one budget",
            "subs": [
                {"start": 0.0, "end": 2.0, "text": "我让53个AI一起做游戏", "translation": "I put 53 AIs on one game"},
                {
                    "start": 2.0, "end": 3.9, "text": "预算？什么预算？", "translation": "Budget? What budget?",
                    "emphasis": "gold",
                },
            ],
        },
        {
            "sid": "02_reveal",
            "start": 4.0,
            "end": 7.5,
            "cam_crop": list(CAM_BOX),
            "scr_crop": [485, 130, 1000, 818],
            "subs": [
                {"start": 0.1, "end": 1.7, "speaker": "AI", "text": "做好了", "translation": "It's done"},
                {
                    "start": 1.7, "end": 3.4, "speaker": "AI", "text": "是个网页小游戏",
                    "translation": "It's a browser game", "emphasis": "red",
                },
            ],
        },
        {
            "sid": "03_fit",
            "layout": "fit",
            "start": 7.5,
            "end": 10.5,
            "bw": True,
            "subs": [{"start": 0.2, "end": 2.8, "text": "钱呢？", "translation": "Where did the money go?"}],
        },
    ],
}  # fmt: skip


def _frame(t: float) -> Image.Image:
    img = Image.new("RGB", SIZE, (24, 25, 38))
    d = ImageDraw.Draw(img)
    # Editor window, typed out over the first seconds.
    d.rounded_rectangle((470, 60, 1880, 1020), 18, fill=(36, 39, 58))
    for i, c in enumerate(((237, 135, 150), (238, 212, 159), (166, 218, 149))):
        d.ellipse((500 + i * 36, 86, 522 + i * 36, 108), fill=c)
    d.text((640, 97), "game.py", font=fonts.load(26), fill=(165, 173, 203), anchor="lm")
    left = 40 + int(t * 22)
    for i, (line, colour) in enumerate(CODE):
        shown, left = line[:left], max(0, left - len(line))
        indent = len(line) - len(line.lstrip())
        d.text((510 + indent * 20, 250 + i * 84), shown.lstrip(), font=fonts.load(48), fill=colour, anchor="lm")
    d.rounded_rectangle((510, 850, 1440, 878), 14, fill=(54, 58, 79))
    d.rounded_rectangle((510, 850, 510 + int(930 * min(1, 0.05 + t / SECONDS)), 878), 14, fill=(138, 173, 244))
    # Camera: a cartoon streamer who nods, blinks and talks.
    left, top, width, height = CAM_BOX
    cam = Image.new("RGB", (width, height), (73, 61, 120))
    d = ImageDraw.Draw(cam)
    d.ellipse((260, -60, 540, 220), fill=(98, 82, 158))
    cx, cy = 219 + 8 * math.sin(t * 2.3), 165 + 7 * math.sin(t * 5)
    d.ellipse((cx - 150, cy + 90, cx + 150, cy + 390), fill=(30, 32, 48))
    d.ellipse((cx - 78, cy - 98, cx + 78, cy + 102), fill=(245, 206, 170))
    d.pieslice((cx - 84, cy - 112, cx + 84, cy + 60), 180, 360, fill=(74, 48, 38))
    d.arc((cx - 98, cy - 118, cx + 98, cy + 80), 180, 360, fill=(20, 20, 30), width=14)
    for side in (-1, 1):
        d.rounded_rectangle((cx + side * 92 - 16, cy - 38, cx + side * 92 + 16, cy + 30), 12, fill=(237, 135, 150))
        eye = 2 if 1.2 < t % 2.6 < 1.34 else 10
        d.ellipse((cx + side * 32 - 9, cy - eye, cx + side * 32 + 9, cy + eye), fill=(30, 32, 48))
    mouth = 4 + 16 * abs(math.sin(t * 9))
    d.ellipse((cx - 24, cy + 52 - mouth / 2, cx + 24, cy + 52 + mouth / 2), fill=(140, 40, 50))
    img.paste(cam, (left, top))
    return img


def write_demo(folder: Path) -> Path:
    """Write demo-source.mp4 and demo.json into `folder`; return the spec path."""
    folder.mkdir(parents=True, exist_ok=True)
    # A soft wobbling tone stands in for speech.
    tone = f"aevalsrc=0.2*sin(2*PI*(180+40*sin(5*t))*t)*(0.6+0.4*sin(18*t)):s=48000:d={SECONDS}"
    cmd = [
        require("ffmpeg"), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}", "-r", str(RATE), "-i", "-",
        "-f", "lavfi", "-i", tone,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(folder / SPEC["src"]),
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin
    try:
        for i in range(SECONDS * RATE):
            proc.stdin.write(_frame(i / RATE).tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass  # ffmpeg stopped early and has printed why
    if proc.wait() != 0:
        raise SplitclipError("ffmpeg could not write the demo video")
    path = folder / "demo.json"
    path.write_text(json.dumps(SPEC, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
