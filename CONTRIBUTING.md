# Contributing

Thanks for helping. For anything bigger than a small fix, please open an issue first so we can agree on the approach.

## Setup

You need Python 3.10+ and a Chinese-capable font.

```bash
git clone https://github.com/hgcsama-ctrl/splitclip
cd splitclip
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
splitclip doctor
```

On Windows, activate with `.venv\Scripts\activate`. Add `speech` to the extras to work on speech recognition or on finding faces: `pip install -e ".[dev,speech]"`.

## Before you open a pull request

```bash
ruff check .
ruff format --check .
pytest
```

`pytest -m "not ffmpeg"` runs only the fast tests, and `pytest -n auto` uses all of your processor.

- Add a test for each bug fix or new behaviour.
- If you change the spec, update `spec.py`, `docs/spec.md` and `docs/spec.schema.json` together.
- If you change what `brief` prints or `cut` reads, update `skills/splitclip/SKILL.md` too.
- If you change how clips look, run `splitclip demo` and attach the new `demo.sheet.jpg`.
- Add a line to `CHANGELOG.md` under "Unreleased".

## Media

Don't commit footage, music, sound effects, emotes or fonts you don't own. Tests and docs use the video drawn by `splitclip demo`.

## Where things are

| File | Job |
| --- | --- |
| `brief.py` | The short path for agents: `brief` and `cut` |
| `spec.py` | Parse and validate specs |
| `render.py` | Layouts and ffmpeg filter graphs |
| `overlay.py`, `fonts.py` | Draw subtitles and tags |
| `media.py` | Everything that calls ffmpeg: probing, colours, rotation, frames |
| `formats.py` | Output shapes and platform names |
| `app.py`, `editor.html` | The editor: local web server and its one page |
| `icon.py` | The icon on the Desktop of a Mac |
| `speech.py` | Speech to subtitles |
| `faces.py`, `yunet.onnx` | Find the streamer's camera window, or the one person in a picture |
| `srt.py` | Read and write subtitle files |
| `ingest.py` | Download, transcribe, write a starter spec |
| `audit.py` | Check finished clips and the local setup |
| `demo.py` | Draw the sample video |
| `cli.py`, `errors.py` | Commands, output and errors |
| `skill.py`, `skills/splitclip/SKILL.md` | The skill for coding agents |
| `.codex-plugin/` | Plugin for Codex and the ChatGPT desktop app. The ZIP for [OpenAI's plugin directory](https://platform.openai.com/plugins) is `git archive --prefix=splitclip/ -o splitclip-plugin.zip HEAD .codex-plugin skills docs/assets/icon.png LICENSE` |
| `integrations/orca/` | Orca plugin. Test it with `orca plugin test .` and `orca plugin check .` |

## Releasing (maintainer)

1. Set the new version in `src/splitclip/__init__.py`, `orca-plugin.json`, `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json`, and date its section in `CHANGELOG.md`. If agents need the new version, raise the minimum in `skills/splitclip/SKILL.md` and `integrations/orca/worker.ts` too. Merge to `main`.
2. Publish a GitHub release with the tag `v<version>`. The Release workflow builds the package, installs and tests it, and uploads it to PyPI.

Links in `README.md` must be absolute, because PyPI shows the same file.
