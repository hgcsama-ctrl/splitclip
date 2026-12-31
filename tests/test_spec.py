import copy
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from PIL import Image

from splitclip import __version__
from splitclip.demo import SPEC
from splitclip.formats import CHOICES
from splitclip.media import MediaInfo
from splitclip.spec import Music, SpecError, check_sources, load_spec, parse_spec

SCHEMA = json.loads((Path(__file__).parent.parent / "docs/spec.schema.json").read_text(encoding="utf-8"))


def minimal(**shot):
    return {"id": "a", "src": "v.mp4", "shots": [{"start": 1, "end": 3, "layout": "fit", **shot}]}


def problems(data):
    with pytest.raises(SpecError) as e:
        parse_spec(data)
    return "\n".join(e.value.problems)


def test_demo_spec_is_valid_and_matches_the_schema():
    Draft202012Validator.check_schema(SCHEMA)
    Draft202012Validator(SCHEMA).validate(SPEC)
    spec = parse_spec(SPEC)
    assert spec.duration == pytest.approx(10.5)
    assert [s.layout for s in spec.shots] == ["split", "split", "fit"]


def test_src_is_relative_to_the_spec_file():
    assert parse_spec(minimal(), Path("/clips")).shots[0].src == Path("/clips/v.mp4")


def test_one_part_of_the_picture_needs_its_box():
    spec = minimal(layout="crop", pic_crop=[10, 20, 300, 300])
    Draft202012Validator(SCHEMA).validate(spec)
    assert parse_spec(spec).shots[0].pic_crop == (10, 20, 300, 300)
    assert "`pic_crop` must be" in problems(minimal(layout="crop"))
    with pytest.raises(SpecError, match="`pic_crop` .* does not fit"):
        check_sources(parse_spec(spec), lambda _: MediaInfo(300, 400, 9.0, True))


def test_what_a_clip_can_have_besides():
    plain = parse_spec(minimal())
    assert (plain.title, plain.music, plain.shots[0].speed, plain.shots[0].hide) == ("", None, 1, ())
    data = minimal(speed=4) | {"title": " Big  words \n\n here", "title_until": 9, "hide": [[1, 2, 30, 40]]}
    data["music"] = {"src": "song.mp3", "start": 5, "level": "normal"}
    data["shots"] += [{"start": 1, "end": 3, "layout": "fit", "hide": []}]
    Draft202012Validator(SCHEMA).validate(data)
    spec = parse_spec(data, Path("/clips"))
    assert (spec.title, spec.title_until, spec.music) == (
        "Big words\nhere",
        9,
        Music(Path("/clips/song.mp3"), 5, "normal"),
    )
    assert [shot.hide for shot in spec.shots] == [((1, 2, 30, 40),), ()]
    assert [shot.duration for shot in spec.shots] == [0.5, 2] and spec.silent() == [(0, 0.5)]
    with pytest.raises(SpecError, match=r"shots\[0\]: `hide` \[1, 2, 30, 40\] does not fit.*\n.*file not found"):
        check_sources(spec, lambda _: MediaInfo(20, 400, 9.0, True))


def test_a_shot_that_runs_faster_ends_where_it_should():
    """It lasts whole frames too, and at 30 times the speed half a frame would be half a second of the source."""
    for speed, end in ((30, 100.4), (7, 60.123), (1.5, 11.01), (30, 10.2)):
        shot = parse_spec(minimal(start=10, end=end, speed=speed)).shots[0]
        assert shot.until == end and shot.start + shot.duration * shot.pace == pytest.approx(end)


def test_zh_and_en_are_aliases():
    sub = parse_spec(minimal(subs=[{"start": 0, "end": 1, "zh": "你好", "en": "hi"}])).shots[0].subs[0]
    assert (sub.text, sub.translation) == ("你好", "hi")


def test_all_problems_are_reported_at_once():
    data = copy.deepcopy(SPEC)
    data["shots"][0]["cam_crop"] = [0, 0, 10]
    data["shots"][1]["end"] = 1
    data["shots"][2]["subs"][0]["emphasis"] = "blue"
    data["colour"] = 1
    text = problems(data)
    for expected in (
        "shots[0]: `cam_crop`",
        "shots[1]: `end`",
        "shots[2].subs[0]: `emphasis`",
        "field `colour`",
    ):
        assert expected in text


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ([], "must be a JSON object"),
        ({"id": "a", "shots": []}, "at least one shot"),
        ({**minimal(), "id": "../x"}, "`id`"),
        ({"id": "a", "shots": [{"start": 0, "end": 1, "layout": "fit"}]}, "`src` is required"),
        (minimal(start="1"), "`start` must be a number"),
        (minimal(start=float("nan")), "`start` must be a number"),
        (minimal(bw="yes"), "`bw`"),
        (minimal(layout="split"), "`scr_crop`"),
        (minimal(end=200), "over the 90s limit"),
        ({**minimal(), "cover_at": 2}, "`cover_at`"),
        (minimal(subs=[{"start": 0, "end": 1, "text": " "}]), "`text` is required"),
        (minimal(speed=0.5), "shots[0]: `speed` must be a number from 1 to 30"),
        (minimal(speed="4"), "`speed` must be"),
        (minimal(speed=4, subs=[{"start": 0.6, "end": 1, "text": "a"}]), "only 0.50s long"),
        ({**minimal(), "title": "a\nb\nc\nd"}, "`title` can have at most 3 rows (got 4)"),
        ({**minimal(), "title": ["a"]}, "`title` must be text"),
        ({**minimal(), "title_until": -1}, "`title_until`"),
        ({**minimal(), "hide": [[1, 2, 3]]}, "spec: `hide[0]` must be [x, y, width, height]"),
        (minimal(hide=[1, 2, 30, 40]), "shots[0]: `hide` must be a list of at most 10 boxes, such as [["),
        ({**minimal(), "hide": [[0, 0, 99, 99]] * 11}, "at most 10 boxes"),
        ({**minimal(), "music": "song.mp3"}, 'music: must be an object like {"src": "song.mp3"}'),
        ({**minimal(), "music": {"level": "loud", "volume": 3}}, "unknown field `volume`"),
        ({**minimal(), "music": {"level": "loud"}}, "music: `src` is required"),
        ({**minimal(), "music": {"src": "a.mp3", "level": "loud"}}, "`level` must be one of soft, normal"),
        (minimal(subs=[{"start": 5, "end": 6, "text": "a"}]), "count from the shot start"),
        (
            minimal(subs=[{"start": 0, "end": 1, "text": "a"}, {"start": 0.5, "end": 2, "text": "b"}]),
            "overlap",
        ),
    ],
)
def test_mistakes_are_explained(data, expected):
    assert expected in problems(data)


def test_max_duration_can_be_raised():
    assert parse_spec({**minimal(end=200), "max_duration": 300}).duration == pytest.approx(199)


def test_sources_are_checked_against_the_real_video():
    spec = parse_spec(SPEC)
    check_sources(spec, lambda _: MediaInfo(1920, 1080, 11.0, True))
    with pytest.raises(SpecError) as e:
        check_sources(spec, lambda _: MediaInfo(1280, 720, 5.0, True))
    text = str(e.value)
    assert "`cam_crop`" in text and "is 5.00s long" in text


def test_src_can_start_from_another_folder(tmp_path):
    path = tmp_path / "specs" / "a.json"
    path.parent.mkdir()
    path.write_text(json.dumps(SPEC), encoding="utf-8")
    assert load_spec(path).shots[0].src == path.parent.resolve() / SPEC["src"]
    assert load_spec(path, tmp_path).shots[0].src == tmp_path.resolve() / SPEC["src"]


def test_versions_agree():
    root = Path(__file__).parent.parent
    for name in ("orca-plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
        assert json.loads((root / name).read_text(encoding="utf-8"))["version"] == __version__
    # Agents and the Orca plugin ask for the newest minor version, so they never meet an unknown command.
    minor = __version__.rpartition(".")[0]
    for name, times in (("skills/splitclip/SKILL.md", 3), ("integrations/orca/worker.ts", 1)):
        text = (root / name).read_text(encoding="utf-8")
        assert re.findall(r"(?:>=|older than )([\d.]+\d)", text) == [minor] * times, name


def test_plugin_listing_fits_the_openai_directory():
    """Its upload form only says so after the fact: developers.openai.com/plugins/deploy/submission-errors"""
    root = Path(__file__).parent.parent
    listing = json.loads((root / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["interface"]
    assert len(listing["displayName"]) <= 30
    assert len(listing["shortDescription"]) <= 30
    assert len(listing["longDescription"]) <= 4000
    assert len(listing["defaultPrompt"]) <= 3
    assert all(len(prompt) <= 128 and "\n" not in prompt for prompt in listing["defaultPrompt"])
    for name in ("logo", "composerIcon"):
        with Image.open(root / listing[name]) as icon:
            assert icon.width == icon.height >= 48


def test_docs_can_be_pasted():
    """A comment after a command breaks in zsh, the default shell on macOS."""
    root = Path(__file__).parent.parent
    for name in ("README.md", "README.zh-CN.md", "CONTRIBUTING.md", "docs/spec.md"):
        blocks = re.findall(r"```(?:bash|powershell)\n(.*?)```", (root / name).read_text(encoding="utf-8"), re.S)
        assert blocks or name == "docs/spec.md"
        assert not [line for block in blocks for line in block.splitlines() if re.search(r"(^|\s)#", line)]


def test_schema_knows_every_format():
    schema = json.loads((Path(__file__).parent.parent / "docs/spec.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["format"]["enum"] == list(CHOICES)
