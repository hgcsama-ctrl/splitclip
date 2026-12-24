# splitclip

**Turn long videos into 9:16 clips with bilingual subtitles, from one JSON file.**

English | [简体中文](https://github.com/hgcsama-ctrl/splitclip/blob/main/README.zh-CN.md)

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/hgcsama)

<img src="https://raw.githubusercontent.com/hgcsama-ctrl/splitclip/main/docs/assets/demo.gif" width="270" alt="A vertical clip: streamer camera on top, Chinese and English subtitles in the middle, the screen below">

You write (or your coding agent writes) which seconds to keep and what the subtitles say. splitclip does the cutting, cropping, subtitles, loudness, cover and checks on your own machine.

- **Works with any ffmpeg.** Subtitles are drawn with Pillow, so you don't need a build with libass or `drawtext`. Homebrew's default ffmpeg has neither.
- **Two languages, laid out properly.** Main line and translation, speaker names, colour emphasis. Long lines shrink, then wrap.
- **Subtitles stay in sync.** Every cut lands on a whole frame, and the `.srt` uses the same timing as the picture.
- **Made for agents and scripts.** One JSON file in, `--json` out, and validation that lists every mistake at once.
- **Catches bad renders.** `audit` finds black frames, frozen picture, silence, wrong loudness and overlapping subtitles.

## Quick start

You need Python 3.10+, ffmpeg and a Chinese-capable font (macOS has one; on Debian or Ubuntu, `apt install ffmpeg fonts-noto-cjk`).

```bash
pip install splitclip
splitclip doctor   # checks ffmpeg and fonts
splitclip demo     # draws a sample video and renders the clip above
```

Open `splitclip-demo/demo.mp4`, then edit `splitclip-demo/demo.json` and render it again:

```bash
splitclip render splitclip-demo/demo.json -o splitclip-demo
```

## Clip your own video

```bash
# 1. Transcribe the video and write a starter spec
splitclip ingest talk.mp4 --model ggml-small.bin

# 2. Edit clips/talk/spec.json: pick the shots, fix the text, add translations

# 3. Check, render, check the result
splitclip validate clips/talk/spec.json
splitclip render clips/talk/spec.json
splitclip audit out/talk.mp4
```

Transcripts need [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (`brew install whisper-cpp`) and one of its [ggml models](https://huggingface.co/ggerganov/whisper.cpp/tree/main). Without `--model`, `ingest` still writes a spec, just with no subtitles. It also accepts a URL if [yt-dlp](https://github.com/yt-dlp/yt-dlp) is installed. splitclip does not translate; you or your agent fill in `translation`.

`render` writes four files to `out/`:

| File | What it is |
| --- | --- |
| `<id>.mp4` | 1080x1920, 30 fps, H.264 and AAC, normalised to about -15 LUFS |
| `<id>.srt` | The same subtitles as a separate file |
| `<id>.cover.jpg` | Cover frame, taken at `cover_at` |
| `<id>.sheet.jpg` | Four frames side by side for a quick look |

## The spec

```json
{
  "id": "my-clip",
  "src": "talk.mp4",
  "shots": [
    {
      "start": 332.0,
      "end": 337.7,
      "cam_crop": [0, 734, 438, 346],
      "scr_crop": [440, 60, 1200, 900],
      "subs": [
        { "start": 0.0, "end": 2.8, "text": "这是个网页小游戏？", "translation": "Is this a browser game?" },
        { "start": 2.8, "end": 5.6, "text": "我要的是3A大作！", "translation": "I asked for a AAA game!", "emphasis": "gold" }
      ]
    }
  ]
}
```

Two layouts are available, and one clip can mix them:

| `layout` | Picture | Good for |
| --- | --- | --- |
| `split` (default) | Camera on top, subtitles in the middle, screen below | Streams, tutorials, reactions |
| `fit` | The whole frame, subtitles underneath | Interviews, films, anything you don't want to crop |

All fields are in the [spec reference](https://github.com/hgcsama-ctrl/splitclip/blob/main/docs/spec.md). For autocomplete in your editor, point `$schema` at [`docs/spec.schema.json`](https://github.com/hgcsama-ctrl/splitclip/blob/main/docs/spec.schema.json).

## Use it with a coding agent

[`skills/splitclip`](https://github.com/hgcsama-ctrl/splitclip/blob/main/skills/splitclip/SKILL.md) teaches Claude Code and other agents that support skills the whole workflow. For Claude Code:

```bash
git clone https://github.com/hgcsama-ctrl/splitclip
cp -r splitclip/skills/splitclip ~/.claude/skills/
```

Then ask for something like "make a 40 second clip with Chinese subtitles from talk.mp4".

## What it doesn't do

- Pick the highlights or translate. That is your call, or your agent's.
- Track faces. Crops are fixed boxes that you set for each shot.
- Log in to platforms or post for you.

## Your footage, your responsibility

Use videos you own or have permission to use. Credit the creator, and follow the rules of the platform you download from and the one you post to.

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](https://github.com/hgcsama-ctrl/splitclip/blob/main/CONTRIBUTING.md) covers setup and tests.

## Support

splitclip is free, open source and maintained by one person. If it saved you an evening of editing, you can [buy me a coffee ☕](https://buymeacoffee.com/hgcsama). Starring the repo or reporting a bug helps too.

## License

[MIT](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE)
