import json
import os
import plistlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from splitclip import icon
from splitclip.app import KEY_HEADER, Server
from splitclip.errors import SplitclipError
from splitclip.media import APP_ENV

UVX = 'uvx --python 3.12 "splitclip[all]"'
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="it runs the script, which is made for a Mac")


def pretend(monkeypatch, platform):
    monkeypatch.setattr(icon, "sys", SimpleNamespace(platform=platform, executable=sys.executable))


@pytest.fixture(autouse=True)
def desktop(tmp_path, monkeypatch):
    """A Mac with a home folder of its own: no test may touch the real Desktop."""
    folder = tmp_path / "me" / "Desktop"
    folder.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: folder.parent)
    pretend(monkeypatch, "darwin")
    for name in (icon.ICON_ENV, APP_ENV, "UV", "HF_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return folder


def program(app):
    return app / "Contents" / "MacOS" / "splitclip"


@pytest.mark.parametrize(("chinese", "name"), [(True, "一剪"), (False, "splitclip")])
def test_the_icon_is_an_app(desktop, tmp_path, chinese, name):
    root = tmp_path / "projects"
    assert icon.make(root, "splitclip", chinese) == name
    assert [f.name for f in desktop.iterdir()] == [f"{name}.app"]  # nothing half-done is left beside it
    app = desktop / f"{name}.app"
    about = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert program(app).name == about["CFBundleExecutable"] and about["CFBundleName"] == name
    assert os.name == "nt" or os.access(program(app), os.X_OK)
    text = program(app).read_bytes().decode()
    assert text.startswith("#!/bin/sh\n") and "\r" not in text and name in text
    with Image.open(app / "Contents" / "Resources" / f"{about['CFBundleIconFile']}.icns") as picture:
        assert (512, 512, 2) in picture.info["sizes"]
    assert icon.found(root) == name
    app.rename(desktop / "moved.app")
    assert icon.found(root) == ""


def test_only_an_icon_that_was_made_here_is_replaced(desktop, tmp_path):
    icon.make(tmp_path, "splitclip", True)
    program(desktop / "一剪.app").write_text("old")
    icon.make(tmp_path, "splitclip", True)
    assert program(desktop / "一剪.app").read_text(encoding="utf-8").startswith("#!")
    mine = desktop / "splitclip.app"
    mine.mkdir()
    (mine / "mine.txt").write_text("mine")
    with pytest.raises(SplitclipError, match="another “splitclip”"):
        icon.make(tmp_path, "splitclip", False)
    assert sorted(f.name for f in desktop.rglob("*.txt")) == ["mine.txt"] and len(list(desktop.iterdir())) == 2


def test_a_refusal_says_so(tmp_path, monkeypatch):
    def refuse(**_):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(icon.tempfile, "TemporaryDirectory", refuse)
    with pytest.raises(SplitclipError, match="did not let"):
        icon.make(tmp_path, "splitclip", True)
    assert not (tmp_path / icon.NOTE).exists()


def test_it_starts_the_same_way(monkeypatch):
    monkeypatch.setenv("UV", os.path.abspath("/my tools/uv"))
    script = icon.script(UVX, True).replace("\\", "/")
    assert "/my tools/uv' tool run --python 3.12 'splitclip[all]' ui --idle 60" in script
    plain = icon.script("splitclip", True)
    assert " -m splitclip ui --idle 60" in plain and "UV_OFFLINE" not in plain


def test_no_password_gets_onto_the_desktop(monkeypatch):
    for name in ("HF_TOKEN", "UV_PUBLISH_TOKEN", "UV_INDEX_X_PASSWORD", "GITHUB_TOKEN"):
        monkeypatch.setenv(name, "s3cret")
    monkeypatch.setenv("https_proxy", "http://me:s3cret@example.com:8080")
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://pypi.example.com/simple")
    text = icon.script(UVX, True)
    assert "s3cret" not in text and "export UV_DEFAULT_INDEX=https://pypi.example.com/simple\n" in text


@pytest.mark.skipif(os.name != "posix", reason="needs sh")
def test_nothing_in_a_path_runs(monkeypatch, tmp_path):
    nasty = f"/x/it's $(touch {tmp_path}/ran) `touch {tmp_path}/ran` \"; touch {tmp_path}/ran\nend {{run}}"
    monkeypatch.setenv("SPLITCLIP_HOME", nasty)
    monkeypatch.setenv("UV", nasty)
    text = icon.script(UVX, True)
    start = text[: text.index(f"export {icon.ICON_ENV}=")] + 'printf %s "$SPLITCLIP_HOME"'
    assert subprocess.run(["sh", "-c", start], capture_output=True, text=True).stdout == nasty
    assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
    assert not (tmp_path / "ran").exists()


@pytest.fixture
def click(desktop, tmp_path, monkeypatch):
    """Runs the script of an icon with stand-ins for uv and for the program that shows messages."""

    def run(uv):
        for name, text in (("uv", uv), ("osascript", f'printf "%s\\n" "$@" >>"{tmp_path}/said"; exec sleep 5')):
            (tmp_path / name).write_text(f"#!/bin/sh\n{text}\n")
            (tmp_path / name).chmod(0o755)
        monkeypatch.setenv("UV", str(tmp_path / "uv"))
        monkeypatch.setattr(icon, "SLOW", 1)
        icon.make(tmp_path, UVX, True)
        file = program(desktop / "一剪.app")
        file.write_text(file.read_text().replace("/usr/bin/osascript", str(tmp_path / "osascript")))
        return subprocess.Popen([file], env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path)})

    return run


def wait_for(what):
    for _ in range(100):
        if what():
            return
        time.sleep(0.05)
    raise AssertionError("it did not happen")


@mac_only
def test_the_script_leaves_the_editor_running(click, tmp_path):
    said, ran = tmp_path / "said", tmp_path / "ran"
    ready = f'echo "splitclip is open at http://127.0.0.1:1/#key=k"; sleep 1; echo "$SPLITCLIP_ICON" >"{ran}"'
    app = click(f'case "$*" in *--version) exit 1;; esac; [ "$UV_OFFLINE" ] && exit 1; sleep 0.8; {ready}')
    wait_for(lambda: list(tmp_path.glob("splitclip.*")))
    assert app.wait(5) == 0 and not ran.exists()  # so that a second double-click opens the page again
    assert "正在打开一剪" in said.read_text(encoding="utf-8")
    wait_for(ran.exists)
    wait_for(lambda: ran.read_text().strip().endswith("Desktop/一剪.app"))
    assert not list(tmp_path.glob("splitclip.*"))  # the address opens the projects, so it does not stay in a file


@mac_only
def test_a_start_that_fails_says_what_to_do(click, tmp_path):
    here = '[ "$UV_OFFLINE" ] || exit 3; case "$*" in *--version) exit 0;; esac'
    app = click(here + '; echo "error: no \\"net\\""; exit 2')
    said = tmp_path / "said"
    wait_for(lambda: said.exists() and "splitclip[all]" in said.read_text(encoding="utf-8"))
    text = said.read_text(encoding="utf-8")
    assert "没能打开" in text and 'error: no "net"\n' in text and UVX in text
    app.kill()


def test_only_the_page_can_ask_for_it(desktop, tmp_path, monkeypatch):
    server = Server(tmp_path / "home")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(path, body=None, **headers):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(server.url.split("#")[0] + path, data, {KEY_HEADER: server.token} | headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            return e.code

    try:
        pretend(monkeypatch, "linux")
        assert ask("api/state")["icon"] is None and ask("api/icon", {"zh": True}) == 404
        pretend(monkeypatch, "darwin")
        assert ask("api/icon", {"zh": True}, **{KEY_HEADER: ""}) == 403
        assert ask("api/icon", {"zh": True}, Origin="https://evil.example") == 403
        assert ask("api/state")["icon"] == "" and not list(desktop.iterdir())
        assert ask("api/icon", {"zh": True}) == {"icon": "一剪"} and ask("api/state")["icon"] == "一剪"
        monkeypatch.setenv(APP_ENV, "1")
        assert ask("api/state")["icon"] is None
    finally:
        server.shutdown()
        server.server_close()
