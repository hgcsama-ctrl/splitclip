# splitclip

**写一个 JSON 文件，把长视频剪成带双语字幕的 9:16 竖屏短片。**

[English](README.md) | 简体中文

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/hgcsama)

<img src="docs/assets/demo.gif" width="270" alt="竖屏短片：上面是主播镜头，中间是中英双语字幕，下面是屏幕画面">

留哪几秒、字幕写什么，由你（或你的编程 Agent）决定。剪切、裁剪、烧字幕、统一响度、出封面和质检，都由 splitclip 在本机完成。

- **随便哪个 ffmpeg 都能用。** 字幕用 Pillow 画，不需要带 libass 或 `drawtext` 的版本。Homebrew 默认的 ffmpeg 两个都没有。
- **双语排版。** 主字幕加译文，支持说话人名字和重点变色。长句先缩小，再换行。
- **字幕不漂移。** 每个剪切点都落在整帧上，`.srt` 和画面用同一套时间。
- **适合 Agent 和脚本。** 输入一个 JSON，加 `--json` 得到机器可读的输出；校验会一次列出所有错误。
- **能查出坏片。** `audit` 检查黑屏、画面定格、静音、响度异常和字幕重叠。

## 快速开始

需要 Python 3.10 以上、ffmpeg 和一款中文字体（macOS 自带；Debian 或 Ubuntu 运行 `apt install ffmpeg fonts-noto-cjk`）。

```bash
pip install splitclip
splitclip doctor   # 检查 ffmpeg 和字体
splitclip demo     # 画一段示例视频，并渲染出上面的短片
```

打开 `splitclip-demo/demo.mp4` 看效果，改一改 `splitclip-demo/demo.json` 再渲染：

```bash
splitclip render splitclip-demo/demo.json -o splitclip-demo
```

## 剪你自己的视频

```bash
# 1. 转写视频，生成一份初始 spec
splitclip ingest talk.mp4 --model ggml-small.bin

# 2. 编辑 clips/talk/spec.json：选镜头、改字幕、补译文

# 3. 校验、渲染、质检
splitclip validate clips/talk/spec.json
splitclip render clips/talk/spec.json
splitclip audit out/talk.mp4
```

转写需要 [whisper.cpp](https://github.com/ggml-org/whisper.cpp)（`brew install whisper-cpp`）和一个 [ggml 模型](https://huggingface.co/ggerganov/whisper.cpp/tree/main)。不加 `--model` 也能生成 spec，只是没有字幕。装了 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 的话，`ingest` 也接受网址。splitclip 不做翻译，`translation` 由你或 Agent 填写。

`render` 会在 `out/` 里生成四个文件：

| 文件 | 内容 |
| --- | --- |
| `<id>.mp4` | 1080x1920、30 帧、H.264 + AAC，响度统一到约 -15 LUFS |
| `<id>.srt` | 同一份字幕的独立文件 |
| `<id>.cover.jpg` | 封面，取自 `cover_at` 那一帧 |
| `<id>.sheet.jpg` | 四帧拼图，方便快速看一眼 |

## Spec 格式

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

有两种版式，同一条短片里可以混用：

| `layout` | 画面 | 适合 |
| --- | --- | --- |
| `split`（默认） | 上面镜头，中间字幕，下面屏幕 | 直播、教程、反应视频 |
| `fit` | 保留完整画面，字幕在下方 | 访谈、影视，以及不想裁剪的内容 |

全部字段见 [spec 说明](docs/spec.md)（英文）。想在编辑器里自动补全，把 `$schema` 指向 [`docs/spec.schema.json`](docs/spec.schema.json)。

## 配合编程 Agent 使用

[`skills/splitclip`](skills/splitclip/SKILL.md) 把整套流程教给 Claude Code 等支持 skill 的 Agent。Claude Code 的装法：

```bash
git clone https://github.com/hgcsama-ctrl/splitclip
cp -r splitclip/skills/splitclip ~/.claude/skills/
```

然后直接说「把 talk.mp4 剪成 40 秒、带中文字幕的短片」。

## 它不做什么

- 不挑高光，也不翻译，这些由你或 Agent 决定。
- 不追踪人脸。每个镜头的裁剪框是固定的，由你设置。
- 不登录平台，也不代发。

## 素材版权

请使用自己拥有或已获授权的视频，注明原作者，并遵守下载平台和发布平台的规则。

## 参与贡献

欢迎提 issue 和 pull request，环境搭建和测试见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 支持作者

splitclip 免费开源，由一个人维护。如果它帮你省下了一晚上的剪辑时间，欢迎[请我喝杯咖啡 ☕](https://buymeacoffee.com/hgcsama)。点个 star 或提个 bug 也是很大的帮助。

## 许可证

[MIT](LICENSE)
