# splitclip

**Turn long videos into short clips with bilingual subtitles, on your own computer.** No account, no watermark, no API key.

English | [简体中文](https://github.com/hgcsama-ctrl/splitclip/blob/main/README.zh-CN.md)

**[⬇ Download for Windows](https://github.com/hgcsama-ctrl/splitclip/releases/latest/download/splitclip-windows.zip)** (about 560 MB, unzip and double-click) · [Mac and Linux](#mac-and-linux) · [Use it with a coding agent](#use-it-with-a-coding-agent) · [☕ Support](#support)

<img src="https://raw.githubusercontent.com/hgcsama-ctrl/splitclip/main/docs/assets/before-after.gif" width="820" alt="On the left the wide original with boxes around the camera and the screen, on the right the finished vertical clip with Chinese and English subtitles">

Four steps: pick the part, fix the subtitles, choose the look, make the video. An AI can help you pick and translate, and the streamer's face is framed by itself. Your video never leaves your computer.

<img src="https://raw.githubusercontent.com/hgcsama-ctrl/splitclip/main/docs/assets/editor.png" width="820" alt="The editor: four steps, with the finished picture on the left and one thing to do on the right">

The Chinese name is 一剪 (yī jiǎn, "one cut").

## Start here

### Windows

1. Download **[splitclip-windows.zip](https://github.com/hgcsama-ctrl/splitclip/releases/latest/download/splitclip-windows.zip)**. Python, ffmpeg and the speech model are in it, so there is nothing else to install.
2. Right-click the file and choose **Extract All**.
3. Open the new folder and double-click **双击打开一剪**, which means "double-click to open splitclip".

The editor opens in your browser. Keep the black window open while you work. To remove splitclip, delete the folder.

If you see "Windows protected your PC", choose **More info**, then **Run anyway**. Windows asks because the package has no paid certificate. [GitHub builds it from the public code](https://github.com/hgcsama-ctrl/splitclip/blob/main/.github/workflows/windows-app.yml), tries it on a clean Windows computer and scans it with Microsoft Defender before every release.

### Mac and Linux

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), a small free tool that fetches everything else. In a terminal:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Open a **new** terminal window and start splitclip:

   ```bash
   uvx --python 3.12 "splitclip[all]"
   ```

The first start downloads about 120 MB. Then the editor opens in your browser. Keep the terminal open while you work; press Ctrl+C there to stop. The first automatic subtitles download a speech model of about 500 MB.

**Next time:** on a Mac, press **Put an icon on the Desktop** on the first page. From then on a double-click opens the editor, without a terminal or a connection. Close the page when you are done. On Linux, run the command from step 2 again.

- To update, run `uvx --python 3.12 "splitclip[all]@latest"` in the terminal once. The icon then opens the new version too.
- You don't need to install ffmpeg. On Linux, add a Chinese font: `sudo apt install fonts-noto-cjk`.
- This works on Windows too. Install uv in PowerShell first: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

### Then

Choose a video, or press **Try the sample** to look around first. Your projects are in the `splitclip` folder in your home folder. Set `SPLITCLIP_HOME` to use another one.

<details>
<summary><b>Something doesn't work</b></summary>

| What you see | What to do |
| --- | --- |
| Smart App Control in Windows blocks it, with no button to run it | Right-click the zip you downloaded, choose Properties, tick Unblock and unzip it again. If that doesn't help, this computer only runs programs it knows: try another one. |
| `uvx` is not found | Open a new terminal window. The old one doesn't know about uv yet. |
| No page opens | Copy the address after "splitclip is open at" from the terminal, or the black window, into your browser. |
| The speech model doesn't download | If huggingface.co is blocked for you, press “Try the mirror site” beside the error. It downloads from hf-mirror.com, which is run by somebody else. For another address, set the environment variable `HF_ENDPOINT` before you start splitclip. |
| Subtitles are full of mistakes | If only a few words are wrong, press "Correct them for me" in step 2 and let an AI correct them all at once. If whole sentences are wrong, open "More" in step 2, choose the spoken language instead of "Detect it for me", and press "Listen again". A larger model helps too: set `SPLITCLIP_WHISPER_MODEL` to `medium` before you start. For the Windows app, press Win+R, run `setx SPLITCLIP_WHISPER_MODEL medium` and open splitclip again. It downloads about 1.5 GB once. |
| "No Chinese-capable font found" | Install Noto Sans CJK, or set `SPLITCLIP_FONT` to a font file. |
| You want to remove it from a Mac | Save your finished clips somewhere else, then delete the icon on the Desktop and the `splitclip` folder in your home folder. Run `uv cache clean` to delete the program, and delete `~/.cache/huggingface`, the speech model. The last two also affect other tools that use uv or Hugging Face. |
| Anything else | Press "Stuck?" at the top of the editor and send the text to the author. If the editor doesn't open, [tell us here](https://github.com/hgcsama-ctrl/splitclip/issues/new?template=stuck.yml). |

</details>

## What it does

- **Automatic subtitles** in the language spoken, made on your machine. Lines appear while it listens. For a long video, pick a part first and listen to just that.
- **Two languages, laid out properly.** Main line and translation, colour emphasis. Long lines shrink, then wrap.
- **AI help without an API key.** Copy a prompt into any AI chat and paste the answer back. It suggests up to three moments at a time, each with a title, a reason and the translation, and you click one. It can correct misheard words too.
- **Finds the streamer for you.** The face goes above and the screen below, for streams and tutorials. When the camera window moves or changes size, the boxes do too. If one is off, drag it. Or show the whole picture, or one part of it large, such as one person.
- **Waiting runs by quickly.** Cut out a dull stretch, or let it play in about 3 seconds with one click.
- **Extras, if you want them.** Big words over the start and on the cover, your own music under the voice, and boxes that hide a chat, a name or an address.
- **One edit, every shape.** Export for several platforms at once.
- **Many clips from one video.** Each one is kept. For your next video, "Same as last time" brings back your settings.
- **Go on in another editor.** Export the clip without subtitles plus one `.srt` for each language, for CapCut, Jianying or Premiere.
- **Checks its own work.** Every export is searched for black frames, frozen picture, silence, wrong loudness and overlapping subtitles.

| Shape | For |
| --- | --- |
| 9:16 | TikTok, YouTube Shorts, Instagram Reels, Douyin, WeChat Channels, Kuaishou |
| 3:4 | Xiaohongshu (RedNote) |
| 1:1 | Instagram |
| 16:9 | Bilibili, YouTube, X |

Runs on macOS, Windows and Linux with Python 3.10 or newer.

## Use it with a coding agent

Works with Claude Code, Codex, Gemini CLI, Cursor, OpenCode and other agents that read skills, including when you run them from a tool such as T3 Code. Install the skill once:

```bash
npx skills add hgcsama-ctrl/splitclip -g
```

Without Node, this does the same:

```bash
uvx --python 3.12 --from "splitclip[all]" splitclip skill --install
```

It is a plugin too. In Claude Code, use `/plugin marketplace add hgcsama-ctrl/splitclip`, then `/plugin install splitclip@splitclip`. For Codex and the ChatGPT desktop app:

```bash
codex plugin marketplace add hgcsama-ctrl/splitclip
codex plugin add splitclip@splitclip
```

Codex asks for permission the first time, because splitclip downloads about 600 MB, most of it the speech model.

Open your agent in the folder with the video, then ask: "Make a 40 second clip with Chinese subtitles from talk.mp4, for Douyin and Bilibili."

To change something yourself afterwards, open the result in the editor: `uvx --python 3.12 "splitclip[all]" clips/talk`.

**It is made to use few tokens.** splitclip does the listening, cutting and checking on your computer. The agent reads a compact transcript and one or two pictures, then answers in a few lines. Version 0.3 halved the cost of the same job with five of the six models we tried. The smallest models are cheap but make more mistakes. [Method and raw numbers](https://github.com/hgcsama-ctrl/splitclip/blob/main/docs/benchmark.md).

**Orca:** the repository is also an [Orca](https://github.com/stablyai/orca) plugin. In Settings → Plugins, add a plugin from a Git URL and paste `https://github.com/hgcsama-ctrl/splitclip`. Its panel starts the editor or hands the job to an agent.

## Use it from the command line

```bash
uv tool install --python 3.12 "splitclip[all]"
```

To update, run `uv tool upgrade splitclip`.

The short way has two steps. `brief` listens to the video and prints a numbered transcript. You, or an agent, answer in a few lines, and `cut` makes the clips:

```bash
splitclip brief talk.mp4
splitclip cut clips/talk answer.txt --for douyin --for bilibili
```

```text
CUT 332.0-337.7
41|这是个网页小游戏？
42*|我要的是3A大作！
```

With `--from` and `--to`, for a part of up to ten minutes, `brief` also prints the boxes for the face and the screen: copy them into the answer. For just the boxes, run `splitclip faces talk.mp4 --from 332 --to 338`.

The full way gives you a JSON file with every setting, described in the [spec reference](https://github.com/hgcsama-ctrl/splitclip/blob/main/docs/spec.md):

```bash
splitclip ingest talk.mp4
splitclip validate clips/talk/spec.json
splitclip render clips/talk/spec.json --for douyin --for bilibili
splitclip audit out/talk-9x16.mp4
```

If you ran `brief` on the video before, `clips/talk/spec.json` is already there: skip `ingest`.

With `render --clean` you get the video without subtitles and one `.srt` for each language instead, to go on in another editor.

Both write the videos, an `.srt`, a cover and a contact sheet to `out/`. Cuts land on whole frames, so subtitles stay in sync however many pieces you join. Every command takes `--json`, and `splitclip <command> --help` lists its options.

To use [whisper.cpp](https://github.com/ggml-org/whisper.cpp) instead of the built-in speech engine, install its `whisper-cli`, download a model, and pass `--model path/to/ggml-small.bin`.

## What it doesn't do

- Choose the highlight or translate by itself. You decide, or the AI chat or agent you already use does.
- Follow a person around. The boxes move with the camera window, not with somebody who walks through the picture.
- Log in to platforms or post for you.

## Your footage, your responsibility

Use videos you own or have permission to use. Credit the creator, and follow the rules of the platform you download from and the one you post to.

## Contributing

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

Bug reports and pull requests are welcome. [CONTRIBUTING.md](https://github.com/hgcsama-ctrl/splitclip/blob/main/CONTRIBUTING.md) covers setup and tests.

## Support

splitclip is free, open source and maintained by one person. If it saved you an evening of editing, you can [buy me a coffee ☕](https://buymeacoffee.com/hgcsama). Starring the repo or reporting a bug helps too.

Also by the same maker: [xqcworld.com](https://xqcworld.com), an unofficial fan archive of the games xQc makes with AI.

## License

[MIT](https://github.com/hgcsama-ctrl/splitclip/blob/main/LICENSE). One table of Chinese characters comes from [OpenCC](https://github.com/BYVoid/OpenCC) (Apache 2.0), and the model that finds faces is [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (MIT). The Windows app also contains ffmpeg and other programs under their own licences, listed in its `app/NOTICE.txt`.
