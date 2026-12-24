# What a clip costs an agent

Version 0.3 added `brief` and `cut` so that a coding agent reads one compact transcript and one or two pictures, instead of the spec, the raw transcript and many frames. This page shows what that changed.

## Task

One prompt, given to a fresh Claude Code or Codex session with the splitclip skill installed:

> 用 splitclip 把 stream.mp4 剪成 25 秒左右，配中文字幕，抖音和 B站都要。成片放 out 文件夹，不要发布。
>
> (Cut stream.mp4 to about 25 seconds with Chinese subtitles, for Douyin and Bilibili. Put the clips in the out folder, don't publish.)

The video is a 49 second parody livestream in English with a camera in the corner. The Claude models ran twice with 0.2.0 and twice with 0.3.0, the GPT models with 0.2.0 and 0.3.2, all on 25 December 2026.

## Claude Code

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

## Codex

| Model | Version | Cost (USD) | Tokens processed | Largest context | Model calls | Pictures |
| --- | --- | --- | --- | --- | --- | --- |
| GPT-6.3-Astra | 0.2.0 | 0.330, 0.332 | 329k, 316k | 28k, 29k | 15, 14 | 5, 7 |
| | 0.3.2 | 0.139, 0.144 | 135k, 135k | 19k, 19k | 8, 8 | 2, 2 |
| GPT-6.2-Sol | 0.2.0 | 0.111, 0.109 | 485k, 446k | 35k, 33k | 19, 19 | 4, 4 |
| | 0.3.2 | 0.051, 0.045 | 259k, 222k | 21k, 21k | 14, 12 | 2, 2 |
| GPT-6-Luna | 0.2.0 | 0.004, 0.004 | 187k, 235k | 22k, 22k | 11, 13 | 3, 3 |
| | 0.3.2 | 0.002, 0.005, 0.003 | 98k, 281k, 150k | 18k, 20k, 19k | 6, 16, 9 | 2, 2, 2 |

Codex does not report a cost, so it is worked out from the tokens at OpenAI's standard API prices on that day. Don't compare the two tables line by line: the programs count turns differently and load different instructions.

**First use.** On a computer without splitclip, Codex with GPT-6.3-Astra needed 97 seconds from the question to the finished clips, on a fast connection. That includes downloading about 600 MB, and it asked for permission twice.

## Are the clips any good?

Every model picked the same joke, which is the only one in the video. The rest differs:

- **Opus 5.6** and **GPT-6.3-Astra** wrote the most natural Chinese. Opus also noticed that "Wait," was too short to read and joined it to the next line. Since 0.3.2 splitclip keeps such lines on screen longer. One Astra clip lost the left edge of the screen.
- **Sonnet 5.6** and **GPT-6.2-Sol** made no mistakes we noticed. Their Chinese is a little stiffer, Sol's more so.
- **Haiku 5.5** cut well, but both times turned "show me my game" into "show me your game".
- **GPT-6-Luna** is not reliable at this. Three of its five clips with 0.3 lost the punchline, and two of those also showed the wrong part of the picture. Since 0.3.2 splitclip refuses or reports the most common causes, but Luna did not always fix them.

## Limits

Two or three runs per row show the direction, not a precise average. It is one short video, and an AI (Claude) compared the clips, not viewers. Longer videos save more, because `brief` prints an overview first: for a 59 minute talk, the first page was 12 KB and the full subtitle file 113 KB. Choosing a moment in it takes a few more pages.
