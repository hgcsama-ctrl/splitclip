# Changelog

This project uses [semantic versioning](https://semver.org). Until 1.0, minor versions may change the spec.

## 0.3.2 - 2026-12-25

- **A plugin for Codex and the ChatGPT desktop app**, installed with two commands. See the README.
- `cut` refuses camera and screen boxes that were measured on the small preview picture, and suggests the right numbers. Before, the clip showed the wrong part of the video.
- `cut` reports a problem when a translated line falls outside the clip, such as a punchline just after the end.
- Very short lines such as "Wait," stay on screen long enough to read.
- A privacy page says what stays on your computer and what an AI sees.

## 0.3.1 - 2026-12-25

- Asking an AI chat for a translation keeps the parts you already marked. Before, the AI's suggestion replaced them unless you changed the choice.
- The editor explains how to skip something in the middle, and what to do when no page opens or the speech model can't be downloaded.

## 0.3.0 - 2026-12-25

- **Agents read far less.** `splitclip brief` prints one compact transcript and one picture, and `splitclip cut` turns a few lines of answer into finished clips. The same job costs about half as much: see `docs/benchmark.md`.
- **The editor** saves as you type and tells you when it can't, has undo, times for every line, zoom, and buttons to stop a job or delete a project. It reads subtitle files in more encodings. Its messages are translated.
- **More recordings work**: HDR and rotated phone videos, several audio tracks, uneven frame rates, stretched pixels, cover art, unknown lengths and long files. A vertical video now fills a vertical clip.
- **More languages**: Korean, Thai and others get a font that can draw them. Text that would come out wrong stops with an explanation.
- **Joined shots stay in sync** in every tested format, checked with a flash and a beep.
- `instagram` is a platform name. `audit` accepts 720p.
- An unfinished render no longer leaves a broken video behind.

## 0.2.2 - 2026-12-25

- `render` stops with an error, before writing anything, when an output file would overwrite a source video.

## 0.2.1 - 2026-12-25

- `render --for` accepts platform names in any case, such as `Bilibili`.

## 0.2.0 - 2026-12-25

- **An editor.** Run `splitclip` with no arguments, or `splitclip talk.mp4`, and cut in your browser: mark parts, fix subtitles, drag the camera and screen boxes, export. English and Chinese. It only listens on your own computer.
- **More platforms.** `format` in the spec, or `render --for douyin --for bilibili`, makes 9:16, 3:4, 1:1 and 16:9 clips from the same edit.
- **Nothing else to install.** splitclip brings its own ffmpeg, and `splitclip[all]` adds speech recognition and link downloads.
- **AI help without an API key.** The editor writes a prompt for any AI chat and reads the answer back.
- **Agents.** `splitclip skill --install`, a Claude Code plugin marketplace, and an Orca plugin.
- `--base` for `validate` and `render`: the folder that `src` paths start from.
- `ingest` transcribes by default when a speech engine is installed. `--model` now also takes a faster-whisper model name.
- Windows is tested.

## 0.1.1 - 2026-12-25

- Available on PyPI: `pip install splitclip`.

## 0.1.0 - 2026-12-24

First public version:

- `render`: `split` and `fit` layouts, bilingual subtitles, speaker names, emphasis, context tags, stills, black and white, loudness, cover and contact sheet.
- `validate`: reports every problem in a spec at once, including crops and times that don't fit the source video.
- `ingest`: downloads or opens a video, transcribes it with whisper.cpp and writes a starter spec.
- `audit`: finds black, frozen or silent stretches, wrong loudness and subtitle problems.
- `demo` and `doctor`.
- A skill for coding agents.
