# Contributing

Thanks for helping. For anything bigger than a small fix, please open an issue first so we can agree on the approach.

## Setup

You need Python 3.10+ and a Chinese-capable font.

```bash
git clone https://github.com/hgcsama-ctrl/splitclip
cd splitclip
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
splitclip doctor
```

## Before you open a pull request

```bash
ruff check .
ruff format --check .
pytest                  # everything, needs ffmpeg
pytest -m "not ffmpeg"  # only the fast tests
```

- Add a test for each bug fix or new behaviour.
- If you change the spec, update `spec.py`, `docs/spec.md` and `docs/spec.schema.json` together.
- If you change how clips look, run `splitclip demo` and attach the new `demo.sheet.jpg`.
- Add a line to `CHANGELOG.md` under "Unreleased".

## Media

Don't commit footage, music, sound effects, emotes or fonts you don't own. Tests and docs use the video drawn by `splitclip demo`.

## Where things are

| File | Job |
| --- | --- |
| `spec.py` | Parse and validate specs |
| `render.py` | Layouts and ffmpeg filter graphs |
| `overlay.py`, `fonts.py` | Draw subtitles and tags |
| `formats.py` | Output shapes and platform names |
| `app.py`, `editor.html` | The editor: local web server and its one page |
| `speech.py` | Speech to subtitles |
| `ingest.py` | Download, transcribe, write a starter spec |
| `audit.py` | Check finished clips and the local setup |
| `demo.py` | Draw the sample video |
| `cli.py` | Commands and output |
| `integrations/orca/` | Orca plugin. Test it with `orca plugin test .` and `orca plugin check .` |

## Releasing (maintainer)

1. Set the new version in `src/splitclip/__init__.py`, `orca-plugin.json` and `.claude-plugin/plugin.json`, and date its section in `CHANGELOG.md`. Merge to `main`.
2. Publish a GitHub release with the tag `v<version>`. The Release workflow builds the package and uploads it to PyPI.

Links in `README.md` must be absolute, because PyPI shows the same file.
