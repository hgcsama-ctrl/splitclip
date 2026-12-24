# splitclip

**Turn long videos into short clips with bilingual subtitles, on your own computer.**

English | [简体中文](https://github.com/hgcsama-ctrl/splitclip/blob/main/README.zh-CN.md)

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/hgcsama)

<img src="https://raw.githubusercontent.com/hgcsama-ctrl/splitclip/main/docs/assets/demo.gif" width="270" alt="A vertical clip: streamer camera on top, Chinese and English subtitles in the middle, the screen below">

Pick the good part, fix the subtitles, choose a platform, export. Your video never leaves your computer, and there is no account, watermark or API key.

<img src="https://raw.githubusercontent.com/hgcsama-ctrl/splitclip/main/docs/assets/editor.png" width="820" alt="The editor: video and timeline on the left, bilingual subtitles and platform choices on the right">

## Start here

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), a small free tool that fetches everything else:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh                                      # macOS, Linux
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows
   ```

2. Open a new terminal and start splitclip:

   ```bash
   uvx --python 3.12 "splitclip[all]"
   ```

The editor opens in your browser. Choose a video, or press **Try the sample** to look around first. The first automatic subtitles download a speech model of about 500 MB; after that it works offline.

You don't need ffmpeg. On Linux, add a Chinese font: `apt install fonts-noto-cjk`. If huggingface.co is blocked for you, set `HF_ENDPOINT` to a mirror before you start.

## What it does

- **Automatic subtitles** in the language spoken, made on your machine.
- **Two languages, laid out properly.** Main line and translation, colour emphasis. Long lines shrink, then wrap.
- **AI help without an API key.** Copy a prompt into any AI chat, paste the answer back, and you have a translation and a suggested cut.
- **Camera above, screen below** for streams and tutorials, or the whole picture for anything else.
- **One edit, every shape.** Export for several platforms at once.
- **Checks its own work.** Every export is searched for black frames, frozen picture, silence, wrong loudness and overlapping subtitles.

| Shape | For |
| --- | --- |
| 9:16 | TikTok, YouTube Shorts, Instagram Reels, Douyin, WeChat Channels, Kuaishou |
| 3:4 | Xiaohongshu (RedNote) |
| 1:1 | Instagram |
| 16:9 | Bilibili, YouTube, X |

Runs on macOS, Windows and Linux with Python 3.10 or newer. It makes the files; you post them.

## Use it with a coding agent

Works with Claude Code, Codex, Gemini CLI, Cursor, OpenCode and other agents that read skills, including when you run them from a tool such as T3 Code. Install the skill once:

```bash
npx skills add hgcsama-ctrl/splitclip                             # any agent
uvx --python 3.12 --from "splitclip[all]" splitclip skill --install   # the same without Node
```

In Claude Code you can also use `/plugin marketplace add hgcsama-ctrl/splitclip`, then `/plugin install splitclip@splitclip`.

Then ask: "Make a 40 second clip with Chinese subtitles from talk.mp4, for Douyin and Bilibili."

**Orca:** the repository is also an [Orca](https://github.com/stablyai/orca) plugin. Install it from `https://github.com/hgcsama-ctrl/splitclip` in Settings → Plugins. Its panel starts the editor or hands the job to an agent.

## Use it from the command line

```bash
pip install "splitclip[all]"
splitclip ingest talk.mp4                    # transcribe, write clips/talk/spec.json
splitclip validate clips/talk/spec.json      # list every mistake at once
splitclip render clips/talk/spec.json --for douyin --for bilibili
splitclip audit out/talk-9x16.mp4            # exits 1 if something is wrong
```

Every command takes `--json`. `render` writes the video, an `.srt`, a cover and a contact sheet to `out/`. Cuts land on whole frames, so subtitles stay in sync however many pieces you join.

To use [whisper.cpp](https://github.com/ggml-org/whisper.cpp) instead of the built-in speech engine, pass `--model ggml-small.bin`.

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

## What it doesn't do

- Choose the highlight or translate by itself. You decide, or the AI chat or agent you already use does.
- Track faces. Crops are fixed boxes that you set for each shot.
- Log in to platforms or post for you.

## Your footage, your responsibility

Use videos you own or have permission to use. Credit the creator, and follow the rules of the platform you download from and the one you post to.

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](https://github.com/hgcsama-ctrl/splitclip/blob/main/CONTRIBUTING.md) covers setup and tests.

## Support

splitclip is free, open source and maintained by one person. If it saved you an evening of editing, you can [buy me a coffee ☕](https://buymeacoffee.com/hgcsama). Starring the repo or reporting a bug helps too.

Also by the same maker: [xqcworld.com](https://xqcworld.com), an unofficial fan archive of the games xQc makes with AI.

## License

[MIT](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE)
