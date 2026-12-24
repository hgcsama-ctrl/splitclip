# Changelog

This project uses [semantic versioning](https://semver.org). Until 1.0, minor versions may change the spec.

## Unreleased

First public version, 0.1.0:

- `render`: `split` and `fit` layouts, bilingual subtitles, speaker names, emphasis, context tags, stills, black and white, loudness, cover and contact sheet.
- `validate`: reports every problem in a spec at once, including crops and times that don't fit the source video.
- `ingest`: downloads or opens a video, transcribes it with whisper.cpp and writes a starter spec.
- `audit`: finds black, frozen or silent stretches, wrong loudness and subtitle problems.
- `demo` and `doctor`.
- A skill for coding agents.
