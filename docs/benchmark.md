# What a clip costs an agent

Version 0.3 added `brief` and `cut` so that a coding agent reads one compact transcript and one or two pictures, instead of the spec, the raw transcript and many frames. This page shows what that changed.

## Task

One prompt, given to a fresh Claude Code session with only the splitclip skill installed:

> 用 splitclip 把 stream.mp4 剪成 25 秒左右，配中文字幕，抖音和 B站都要。成片放 out 文件夹，不要发布。
>
> (Cut stream.mp4 to about 25 seconds with Chinese subtitles, for Douyin and Bilibili. Put the clips in the out folder, don't publish.)

The video is a 49 second parody livestream in English with a camera in the corner. Each model ran twice with 0.2.0 and twice with 0.3.0, on 25 December 2026.

## Results

| Model | Version | Cost (USD) | Tokens processed | Largest context | Turns | Pictures |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Opus 5.6 | 0.2.0 | 0.398, 0.397 | 216k, 248k | 48k, 47k | 17, 17 | 7, 7 |
| | 0.3.0 | 0.206, 0.201 | 172k, 169k | 28k, 27k | 9, 9 | 2, 2 |
| Claude Sonnet 5.6 | 0.2.0 | 0.212, 0.221 | 382k, 391k | 44k, 45k | 20, 23 | 8, 7 |
| | 0.3.0 | 0.091, 0.107 | 141k, 173k | 27k, 28k | 8, 9 | 2, 2 |
| Claude Haiku 5.5 | 0.2.0 | 0.017, 0.016 | 579k, 565k | 45k, 45k | 23, 18 | 5, 3 |
| | 0.3.0 | 0.007, 0.007 | 148k, 174k | 28k, 29k | 7, 8 | 2, 2 |

All twelve sessions produced both shapes, between 24 and 27 seconds long.

- **Cost** is what Claude Code reports for the session at API prices.
- **Tokens processed** adds input, cached input and output over all turns. Most of it is cached input, which is cheap, so cost falls less than tokens in some rows.
- **Largest context** is the most the model held at once. It includes about 20k tokens of Claude Code's own instructions.

## Limits

Two runs per row show the direction, not a precise average. It is one short video and one agent program. Longer videos save more, because `brief` prints an overview first: for a 59 minute talk, the first page was 12 KB and the full subtitle file 113 KB. Choosing a moment in it takes a few more pages.
