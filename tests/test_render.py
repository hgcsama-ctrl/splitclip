import json
import subprocess

import pytest

from splitclip import overlay
from splitclip.audit import audit
from splitclip.cli import main
from splitclip.errors import SplitclipError
from splitclip.media import probe
from splitclip.render import CAM, W, aspect_crop
from splitclip.spec import Sub


@pytest.mark.parametrize("box", [(0, 734, 438, 346), (440, 60, 1200, 900), (100, 0, 200, 1000)])
def test_aspect_crop_stays_inside_the_box_and_matches_the_panel(box):
    x, y, w, h = aspect_crop(box, W, CAM.height)
    assert box[0] <= x and x + w <= box[0] + box[2]
    assert box[1] <= y and y + h <= box[1] + box[3]
    assert w / h == pytest.approx(W / CAM.height, rel=0.02)


@pytest.mark.ffmpeg
def test_wrap_keeps_words_whole_and_loses_nothing():
    text = "Buddy, we are making a REAL game out here"
    lines = overlay.wrap(text, 50, 400)
    assert len(lines) > 1 and " ".join(lines) == text
    zh = "这是一句很长很长的中文字幕，需要自动换行，才能放得下。"
    lines = overlay.wrap(zh, 50, 400)
    assert "".join(lines) == zh
    assert not any(line[0] in "，。" for line in lines)


@pytest.mark.ffmpeg
@pytest.mark.parametrize("length", [5, 30, 60])
def test_subtitles_never_touch_the_edges(length):
    img = overlay.subtitle(Sub(0, 1, "字" * length, "word " * length, "AI"), 1080, 180)
    left, top, right, bottom = img.getbbox()
    assert left > 0 and top > 0 and right < 1080 and bottom < 180


@pytest.mark.ffmpeg
def test_unreadably_long_subtitles_are_refused():
    with pytest.raises(SplitclipError, match="too long"):
        overlay.subtitle(Sub(0, 1, "字" * 200, "word " * 200), 1080, 180)


@pytest.mark.ffmpeg
def test_demo_renders_and_passes_the_audit(demo_dir, tmp_path, capsys):
    assert main(["render", str(demo_dir / "demo.json"), "-o", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    info = probe(tmp_path / "demo.mp4")
    assert (info.width, info.height, info.has_audio) == (1080, 1920, True)
    assert info.duration == pytest.approx(10.5, abs=0.05)
    assert all((tmp_path / f"demo.{ext}").stat().st_size for ext in ("srt", "cover.jpg", "sheet.jpg"))
    assert result["video"].endswith("demo.mp4")
    assert audit(tmp_path / "demo.mp4").problems == []


@pytest.mark.ffmpeg
def test_silent_still_source(tmp_path):
    """No audio track, a still in the bottom panel, and an odd size."""
    src = tmp_path / "in.mp4"
    cmd = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1278x718:r=25:d=3"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(src)], check=True)
    shot = {"start": 0.5, "end": 2.5, "cam_crop": [0, 0, 400, 300], "scr_crop": [100, 100, 900, 600]}
    spec = tmp_path / "s.json"
    spec.write_text(json.dumps({"id": "s", "src": "in.mp4", "shots": [{**shot, "scr_still_at": 1}]}))
    assert main(["render", str(spec), "-o", str(tmp_path)]) == 0
    info = probe(tmp_path / "s.mp4")
    assert info.has_audio and info.duration == pytest.approx(2.0, abs=0.05)
    found = "\n".join(audit(tmp_path / "s.mp4").problems)
    assert "silence" in found and "no cues" in found


@pytest.mark.ffmpeg
def test_ingest_writes_a_spec_that_renders(demo_dir, tmp_path, monkeypatch):
    monkeypatch.delenv("SPLITCLIP_WHISPER_MODEL", raising=False)
    args = ["ingest", str(demo_dir / "demo-source.mp4"), "-o", str(tmp_path), "--id", "x"]
    assert main(args) == 0
    assert main(["validate", str(tmp_path / "x/spec.json")]) == 0
    assert main(args) == 2, "an edited spec must not be overwritten"
    assert main([*args, "--force"]) == 0


def test_errors_are_json_when_asked(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"id": "a", "shots": []}')
    assert main(["validate", str(bad), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["problems"]
    assert main(["validate", str(tmp_path / "missing.json")]) == 2
