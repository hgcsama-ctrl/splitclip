# splitclip

**在自己的电脑上，把长视频剪成带双语字幕的短视频。**

[English](README.md) | 简体中文

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/hgcsama)

<img src="docs/assets/demo.gif" width="270" alt="竖屏短片：上面是主播镜头，中间是中英双语字幕，下面是屏幕画面">

选片段、改字幕、选画面、做成视频，一共四步。视频不离开你的电脑，不用注册，没有水印，也不需要 API key。

<img src="docs/assets/editor.zh-CN.png" width="820" alt="编辑器：分四步，左边随时能看到成片的样子，右边一次只做一件事">

## 从这里开始

1. 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，一个免费小工具，其余的东西它会自动装好。

   macOS 和 Linux：

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   Windows，在 PowerShell 里：

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

2. **新开**一个终端窗口，启动 splitclip：

   ```bash
   uvx --python 3.12 "splitclip[all]"
   ```

浏览器会自动打开编辑器。选一个视频，或者先点**用示例试试**。用的时候别关终端，用完在终端里按 Ctrl+C 退出。

- 第一次自动生成字幕会下载约 500 MB 的语音模型，之后可以离线使用。
- 项目都存在用户目录下的 `splitclip` 文件夹里。想换地方，设置 `SPLITCLIP_HOME`。
- 不需要自己装 ffmpeg。Linux 要装一款中文字体：`sudo apt install fonts-noto-cjk`。
- 要更新，运行一次 `uvx --python 3.12 "splitclip[all]@latest"`。

<details>
<summary><b>遇到问题</b></summary>

| 现象 | 怎么办 |
| --- | --- |
| 提示找不到 `uvx` | 新开一个终端窗口，旧窗口还不认识刚装好的 uv。 |
| 浏览器没有打开 | 把终端里 splitclip is open at 后面的地址复制到浏览器。 |
| 语音模型下载失败 | 多半是打不开 huggingface.co。在同一个终端里设置镜像，再重新启动 splitclip。macOS、Linux：`export HF_ENDPOINT=https://hf-mirror.com`；PowerShell：`$env:HF_ENDPOINT = "https://hf-mirror.com"`。这是第三方镜像，也可以换成你信任的其他地址。 |
| 字幕错得很多 | 在第 2 步「改字幕」里点「更多」，把「自动识别」改成具体的语言，再点「重新听写」。也可以换大一点的模型：启动前把 `SPLITCLIP_WHISPER_MODEL` 设成 `medium`。 |
| 提示 No Chinese-capable font found | 安装 Noto Sans CJK，或者把 `SPLITCLIP_FONT` 设成一个字体文件。 |
| 其他问题 | 运行 `uvx --python 3.12 "splitclip[all]" doctor`，把输出贴到 [issue](https://github.com/hgcsama-ctrl/splitclip/issues/new/choose) 里，中文就行。 |

</details>

## 能做什么

- **自动字幕**，在本机识别视频里说的话。
- **双语排版。** 主字幕加译文，重点变色。长句先缩小，再换行。
- **让 AI 帮忙，不用 API key。** 把提示词复制给任何一个 AI 聊天工具，再把回答粘贴回来，译文和推荐片段就都有了。
- **上面人脸、下面屏幕**，适合直播和教程；其他视频用完整画面。
- **剪一次，出多种尺寸。** 可以同时导出给几个平台。
- **自己检查成片。** 每次导出都会查黑屏、画面定格、静音、响度异常和字幕重叠。

| 尺寸 | 适合 |
| --- | --- |
| 9:16 | 抖音、视频号、快手、TikTok、YouTube Shorts、Instagram Reels |
| 3:4 | 小红书 |
| 1:1 | Instagram |
| 16:9 | B站、YouTube、X |

支持 macOS、Windows 和 Linux，Python 3.10 以上。splitclip 只负责做出文件，发布由你自己来。

## 让编程 Agent 来剪

Claude Code、Codex、Gemini CLI、Cursor、OpenCode 等支持 skill 的 Agent 都能用，在 T3 Code 这类工具里运行它们也一样。装一次就行：

```bash
npx skills add hgcsama-ctrl/splitclip
```

没有 Node 的话，用这条，效果一样：

```bash
uvx --python 3.12 --from "splitclip[all]" splitclip skill --install
```

也可以当插件装。Claude Code 里用 `/plugin marketplace add hgcsama-ctrl/splitclip`，再 `/plugin install splitclip@splitclip`。Codex 和 ChatGPT 桌面版用这两条：

```bash
codex plugin marketplace add hgcsama-ctrl/splitclip
codex plugin add splitclip@splitclip
```

第一次用时 Codex 会请你批准，因为要下载约 600 MB，大头是语音模型。

在放视频的文件夹里打开你的 Agent，直接说：「把 talk.mp4 剪成 40 秒，配中文字幕，发抖音和 B 站用。」

**专门为省 token 设计。** 听写、剪辑、检查都在你的电脑上完成，Agent 只读一份精简文字稿和一两张图，再回答几行字。同一个任务（剪一条 25 秒的片子，出两种尺寸），改进前后对比：

| 模型 | 0.2 版花费 | 0.3 版花费 | |
| --- | --- | --- | --- |
| Claude Opus 5.6 | $0.40 | $0.20 | −49% |
| Claude Sonnet 5.6 | $0.22 | $0.10 | −54% |
| Claude Haiku 5.5 | $0.017 | $0.007 | −58% |
| GPT-6.3-Astra（Codex） | $0.33 | $0.14 | −57% |
| GPT-6.2-Sol（Codex） | $0.11 | $0.05 | −56% |

每格是两次的平均值。最小的模型便宜，但更容易剪错。[测法和原始数据](docs/benchmark.md)（英文）。

**Orca：** 这个仓库同时是一个 [Orca](https://github.com/stablyai/orca) 插件。在「设置 → 插件 → 添加插件 → 从 Git URL…」里填 `https://github.com/hgcsama-ctrl/splitclip`，侧边面板可以启动编辑器，也可以把活交给 Agent。

## 在命令行里用

```bash
uv tool install --python 3.12 "splitclip[all]"
```

简单的走法只有两步。`brief` 听完视频，打印带编号的文字稿；你或者 Agent 用几行字回答，`cut` 就把成片做出来：

```bash
splitclip brief talk.mp4
splitclip cut clips/talk answer.txt --for douyin --for bilibili
```

```text
CUT 332.0-337.7
41|这是个网页小游戏？
42*|我要的是3A大作！
```

想控制每个细节，就用完整的走法，所有设置都在一个 JSON 文件里，字段见 [spec 说明](docs/spec.md)（英文）：

```bash
splitclip ingest talk.mp4
splitclip validate clips/talk/spec.json
splitclip render clips/talk/spec.json --for douyin --for bilibili
splitclip audit out/talk-9x16.mp4
```

两种走法都会在 `out/` 里生成视频、`.srt`、封面和预览图。剪切点都落在整帧上，拼多少段字幕都不会漂移。每个命令都支持 `--json`，用 `splitclip <命令> --help` 查看选项。

想用 [whisper.cpp](https://github.com/ggml-org/whisper.cpp) 代替自带的语音引擎，先装好它的 `whisper-cli` 并下载模型，再加 `--model path/to/ggml-small.bin`。

## 它不做什么

- 不会自己决定挑哪段、怎么翻译。这些由你，或你常用的 AI 聊天工具和 Agent 来定。
- 不追踪人脸。镜头框和屏幕框放在哪，就一直在哪。
- 不登录平台，也不代发。

## 素材版权

请使用自己拥有或已获授权的视频，注明原作者，并遵守下载平台和发布平台的规则。

## 参与贡献

欢迎提 issue 和 pull request，环境搭建和测试见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 支持作者

splitclip 免费开源，由一个人维护。如果它帮你省下了一晚上的剪辑时间，欢迎[请我喝杯咖啡 ☕](https://buymeacoffee.com/hgcsama)。点个 star 或提个 bug 也是很大的帮助。

同一作者的另一个项目：[xqcworld.com](https://xqcworld.com/zh)，记录 xQc 用 AI 做游戏的非官方粉丝站。

## 许可证

[MIT](LICENSE)
