# 一剪 splitclip

**在自己的电脑上，把长视频剪成带双语字幕的短视频。** 不用注册，没有水印，也不需要 API key。

[English](README.md) | 简体中文

**[⬇ 下载 Windows 版](https://github.com/hgcsama-ctrl/splitclip/releases/latest/download/splitclip-windows.zip)**（约 560 MB，解压双击就能用） · [Mac 和 Linux](#mac-和-linux) · [让 Agent 来剪](#让编程-agent-来剪) · [看演示视频](https://www.bilibili.com/video/BV18MSYzSEx2/) · [切片小抄](docs/cheatsheet.zh-CN.md) · [☕ 支持作者](#支持作者)

<a href="https://www.bilibili.com/video/BV18MSYzSEx2/"><img src="docs/assets/before-after.gif" width="820" alt="左边是横屏原视频，框出了人脸和屏幕；右边是剪好的竖屏短片，中间有中英双语字幕"></a>

一共四步：选片段、改字幕、选画面、做成视频。挑片段和翻译可以让 AI 帮忙，主播的人脸会自动框好。视频一直在你的电脑里，不会上传。

<img src="docs/assets/editor.zh-CN.png" width="820" alt="编辑器：分四步，左边随时能看到成片的样子，右边一次只做一件事">

「一剪」读起来像「易剪」，剪起来容易。「一」也是个小心愿：想做到第一。

## 从这里开始

### Windows

1. 下载 **[splitclip-windows.zip](https://github.com/hgcsama-ctrl/splitclip/releases/latest/download/splitclip-windows.zip)**。Python、ffmpeg 和语音模型都在里面，不用另外装东西。
2. 右键压缩包，点「全部解压缩」。
3. 打开解压出来的文件夹，双击「双击打开一剪」。

浏览器会自动打开编辑器。旁边的黑色窗口用的时候别关。以后不想要了，删掉文件夹就行。

如果出现「Windows 已保护你的电脑」，点「更多信息」，再点「仍要运行」：这个包没有买签名证书，所以 Windows 会多问一句。它由 [GitHub 用公开的代码自动打包](.github/workflows/windows-app.yml)，每次发布前都会在一台干净的 Windows 上试用一遍，再用微软的杀毒软件扫一遍。

### Mac 和 Linux

1. 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，一个免费小工具，其余的东西它会自动装好。打开终端，运行：

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. **新开**一个终端窗口，启动一剪：

   ```bash
   uvx --python 3.12 "splitclip[all]"
   ```

第一次要下载约 120 MB，等一两分钟，浏览器会自动打开编辑器。用的时候别关终端，用完在终端里按 Ctrl+C 退出。第一次自动生成字幕，还会下载约 500 MB 的语音模型。

**下次怎么打开？** Mac 上点一下首页的「在桌面放个图标」，以后双击图标就行，不用开终端，没网也能打开。用完关掉网页就好。Linux 上再运行一次第 2 步的命令。

- 要更新，在终端运行一次 `uvx --python 3.12 "splitclip[all]@latest"`，图标打开的也会变成新版。
- 不需要自己装 ffmpeg。Linux 要装一款中文字体：`sudo apt install fonts-noto-cjk`。
- Windows 也可以这样用，先在 PowerShell 里装 uv：`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

### 打开以后

选一个视频，或者点**先用示例试试**。项目都存在用户目录下的 `splitclip` 文件夹里，想换地方就设置 `SPLITCLIP_HOME`。

装不上，或者卡住了？到 [B 站视频的评论区](https://www.bilibili.com/video/BV18MSYzSEx2/)说一声，不用 GitHub 账号。

<details>
<summary><b>遇到问题</b></summary>

| 现象 | 怎么办 |
| --- | --- |
| Windows 说「智能应用控制」拦住了，没有运行按钮 | 右键下载来的压缩包，点「属性」，勾上「解除锁定」，再重新解压。还是不行，说明这台电脑只让运行它信任的程序，换一台试试。 |
| 提示找不到 `uvx` | 新开一个终端窗口，旧窗口还不认识刚装好的 uv。 |
| 第 2 步的命令一直下不动，或者报错 Request failed | 多半是连不上 GitHub 或 PyPI。先在同一个终端里运行这两行，换成国内镜像，再运行第 2 步的命令：<br>`export UV_PYTHON_INSTALL_MIRROR=https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone`<br>`export UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple`<br>这是南京大学和清华大学的镜像，不是我们维护的。 |
| 浏览器没有打开 | 把终端（黑色窗口）里 splitclip is open at 后面的地址复制到浏览器。 |
| 语音模型下载失败 | 点错误提示旁边的「换镜像网站再下载」，它会改从 hf-mirror.com 下载。那是第三方镜像，不是我们维护的。想用别的地址，就在启动前设好环境变量 `HF_ENDPOINT`。 |
| 字幕错得很多 | 只有几个错字，在第 2 步点「帮我改错别字」，让 AI 一次改完。整段都不对，就在第 2 步「改字幕」里点「更多」，把「自动识别」改成具体的语言，再点「重新听写」。也可以换大一点的模型：启动前把 `SPLITCLIP_WHISPER_MODEL` 设成 `medium`。Windows 版这样设：按 Win+R，运行 `setx SPLITCLIP_WHISPER_MODEL medium`，再重新打开一剪。它会下载约 1.5 GB，只下一次，要能打开 huggingface.co。 |
| 提示 No Chinese-capable font found | 安装 Noto Sans CJK，或者把 `SPLITCLIP_FONT` 设成一个字体文件。 |
| Mac 上不想要了 | 先把做好的视频存到别处，再删掉桌面上的图标和用户目录下的 `splitclip` 文件夹。然后在终端运行 `uv cache clean`，删掉下载来的程序；再删掉 `~/.cache/huggingface`，那是语音模型。后两步会影响其他用到 uv 或 Hugging Face 的软件。 |
| 其他问题 | 点编辑器右上角的「卡住了？」，把里面的文字发给作者。编辑器打不开，就到 [B 站视频的评论区](https://www.bilibili.com/video/BV18MSYzSEx2/)说一声，写上黑色窗口里最后几行字。有 GitHub 账号的，也可以[在这里说](https://github.com/hgcsama-ctrl/splitclip/issues/new?template=stuck.yml)。 |

</details>

## 能做什么

- **自动字幕**，在本机识别视频里说的话，听好一句出来一句。视频很长的话，可以先选好片段，只给那一段配。中文直接写成简体，也可以选繁體。
- **双语排版。** 主字幕加译文，重点变色。长句先缩小，再换行。
- **让 AI 帮忙，不用 API key。** 把提示词复制给任何一个 AI 聊天工具，再把回答粘贴回来。它一次最多挑三段，每段都有标题、理由和译文，用哪段你来点。听错的字也能让它一次改完。
- **自动框出主播。** 人脸在上，屏幕在下，适合直播和教程。主播的小窗换了大小或位置，框也跟着换。没框准，拖一下就好。也可以放完整画面，或者只放大一块，比如一个人。
- **等太久的地方可以快进。** 干等的那一截，可以剪掉，也可以点一下改成快进，大约 3 秒就放完。
- **还能加点别的，不加也行。** 开头放一句大字，封面上也有；说话声下面垫一首你自己的音乐；聊天、名字、地址，用框遮住。
- **剪一次，出多种尺寸。** 可以同时导出给几个平台。
- **一个视频剪好几条。** 每条都单独留着。剪下一个视频时，点「和上次一样」，就沿用上次的设置。
- **想换软件也行。** 一键导出没有字幕的视频，加上每种语言一个 `.srt`，拖进剪映、CapCut 或 Premiere 接着改。
- **自己检查成片。** 每次导出都会查黑屏、画面定格、静音、响度异常和字幕重叠。

| 尺寸 | 适合 |
| --- | --- |
| 9:16 | 抖音、视频号、快手、TikTok、YouTube Shorts、Instagram Reels |
| 3:4 | 小红书 |
| 1:1 | Instagram |
| 16:9 | B站、YouTube、X |

支持 macOS、Windows 和 Linux，Python 3.10 以上。

## 让编程 Agent 来剪

Claude Code、Codex、Gemini CLI、Cursor、OpenCode 等支持 skill 的 Agent 都能用，在 T3 Code 这类工具里运行它们也一样。装一次就行：

```bash
npx skills add hgcsama-ctrl/splitclip -g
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

剪完想自己再改，用编辑器打开它做的片子就行：`uvx --python 3.12 "splitclip[all]" clips/talk`。

**专门为省 token 设计。** 听写、剪辑、检查都在你的电脑上完成，Agent 只读一份精简文字稿和一两张图，再回答几行字。从 0.3 版起，同一个任务，试过的六种模型里有五种只花原来的一半左右。最小的模型便宜，但更容易剪错。[测法和原始数据](docs/benchmark.md)（英文）。

**Orca：** 这个仓库同时是一个 [Orca](https://github.com/stablyai/orca) 插件。在「设置 → 插件 → 添加插件 → 从 Git URL…」里填 `https://github.com/hgcsama-ctrl/splitclip`，侧边面板可以启动编辑器，也可以把活交给 Agent。

## 在命令行里用

```bash
uv tool install --python 3.12 "splitclip[all]"
```

更新用 `uv tool upgrade splitclip`。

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

加上 `--from` 和 `--to` 只看一段（十分钟以内），`brief` 还会给出人脸和屏幕的框，抄进回答就行。只想要框，用 `splitclip faces talk.mp4 --from 332 --to 338`。

想控制每个细节，就用完整的走法，所有设置都在一个 JSON 文件里，字段见 [spec 说明](docs/spec.md)（英文）：

```bash
splitclip ingest talk.mp4
splitclip validate clips/talk/spec.json
splitclip render clips/talk/spec.json --for douyin --for bilibili
splitclip audit out/talk-9x16.mp4
```

前面已经对这个视频用过 `brief` 的话，`clips/talk/spec.json` 就已经有了，跳过 `ingest` 这一步。

加上 `render --clean`，会改为导出没有字幕的视频和每种语言一个 `.srt`，方便到别的软件里接着剪。

两种走法都会在 `out/` 里生成视频、`.srt`、封面和预览图。剪切点都落在整帧上，拼多少段字幕都不会漂移。每个命令都支持 `--json`，用 `splitclip <命令> --help` 查看选项。

想用 [whisper.cpp](https://github.com/ggml-org/whisper.cpp) 代替自带的语音引擎，先装好它的 `whisper-cli` 并下载模型，再加 `--model path/to/ggml-small.bin`。

## 它不做什么

- 不会自己决定挑哪段、怎么翻译。这些由你，或你常用的 AI 聊天工具和 Agent 来定。
- 不跟着人走动。主播的小窗换了地方，框会跟着换；人在画面里走来走去，框不动。
- 不登录平台，也不代发。

## 素材版权

请使用自己拥有或已获授权的视频，注明原作者，并遵守下载平台和发布平台的规则。

## 参与贡献

[![CI](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml/badge.svg)](https://github.com/hgcsama-ctrl/splitclip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

欢迎提 issue 和 pull request，环境搭建和测试见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 支持作者

一剪免费开源，由一个人维护。如果它帮你省下了一晚上的剪辑时间，欢迎[请我喝杯咖啡 ☕](https://buymeacoffee.com/hgcsama)。点个 star 或提个 bug 也是很大的帮助。

同一作者的另一个项目：[xqcworld.com](https://xqcworld.com/zh)，记录 xQc 用 AI 做游戏的非官方粉丝站。

## 许可证

[MIT](LICENSE)。简繁对照表来自 [OpenCC](https://github.com/BYVoid/OpenCC)（Apache 2.0），找人脸用的模型是 [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)（MIT）。Windows 版里还有 ffmpeg 等其他软件，各有各的许可证，见压缩包里的 `app/NOTICE.txt`。
