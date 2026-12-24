---
name: splitclip
description: Cut a long video into a 9:16 clip with bilingual subtitles using the splitclip CLI. Use when the user wants a vertical clip, short, reel or subtitled highlight from a video file or URL.
---

# splitclip

Run `splitclip doctor` once. If something required is missing, tell the user what to install.

## Workflow

1. `splitclip ingest <file or URL> --model <ggml model> --json`. Read the transcript it writes, and look at `sheet.jpg` to see where the camera and screen are. Only download videos the user has the right to use.
2. Choose the moment. Open on the strongest line, keep one topic, and aim for 20 to 60 seconds unless the user asked for another length.
3. Edit `spec.json`:
   - Add one shot per continuous piece. Leave out dead air.
   - Subtitle times count from the start of **their shot**, so subtract the shot's `start` from the transcript time.
   - Fix transcription errors. Put the viewer's language in `text` and the other language in `translation`. Translate the meaning, not word for word, and never invent a quote.
   - Use `split` when there is a camera box and a screen, and `fit` otherwise. Measure crops on a full-size frame: `ffmpeg -ss <t> -i <video> -frames:v 1 frame.png`.
   - Keep `gold` and `red` for one or two key lines.
4. `splitclip validate <spec> --json`. Fix everything in `problems`, then run it again.
5. `splitclip render <spec> -o out --json`. Look at the `sheet` image: faces whole, subtitles readable, screen showing what the line is about.
6. `splitclip audit <video> --json`. Fix real problems. A long freeze or silence can be intended; if so, say so.
7. Give the user the paths to the video, subtitles and cover. Do not publish anything unless they ask.

Field details are in the project's `docs/spec.md`.
