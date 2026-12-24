import os

import pytest

from splitclip import fonts
from splitclip.demo import write_demo
from splitclip.errors import SplitclipError
from splitclip.media import find_ffmpeg


def _missing() -> str:
    if not find_ffmpeg():
        return "ffmpeg is not installed"
    try:
        fonts.find_font()
    except SplitclipError as e:
        return str(e)
    return ""


def pytest_collection_modifyitems(items):
    reason = _missing()
    if not reason or os.environ.get("SPLITCLIP_REQUIRE_FFMPEG"):
        return
    for item in items:
        if "ffmpeg" in item.keywords:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def demo_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    write_demo(folder)
    return folder
