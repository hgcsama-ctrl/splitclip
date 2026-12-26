"""An icon on the Desktop of a Mac, so that nobody has to find the Terminal and type a command every time.

It is a small app made of text: a shell script starts the editor the way it was started when the icon was made. It is
made on this same computer, so it has no mark of a download on it, and macOS opens it without a signature.
"""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from . import __version__
from .errors import SplitclipError
from .media import APP_ENV

ICON_ENV = "SPLITCLIP_ICON"  # set by the icon: the editor was started from there
NOTE = ".icon"  # in the projects folder: where the icon is. Looking for it on the Desktop would make macOS ask first
IDENTIFIER = "io.github.hgcsama-ctrl.splitclip"
IDLE = 60  # minutes without a page, because a browser can put a page that nobody looks at to sleep for a while
SLOW = 12  # half seconds until somebody wonders whether anything happens
# A program that was double-clicked knows nothing of what was set in the Terminal.
KEPT = re.compile(
    r"PATH|PYTHONPATH|SPLITCLIP_(?!ICON$)\w+|HF_(ENDPOINT|HOME|HUB_CACHE|HUB_OFFLINE)|(?i:(https?|all|no)_proxy)|"
    r"UV_(CACHE_DIR|DEFAULT_INDEX|INDEX_URL|PYTHON\w*|TOOL_DIR)",
    re.ASCII,
)
PASSWORD = re.compile(r"://[^/\s]*@")  # does not belong in a file on the Desktop
WORDS = {  # it opens slowly, OK, it does not open, copy
    True: (
        "正在打开一剪，这次要多等一会儿，可能在下载需要的文件。一两分钟就好，到时候浏览器会自己打开。",
        "好",
        "一剪没能打开。看看网络通不通，再双击一次图标。\n\n"
        "还是不行，就点「复制命令」，打开「终端」，粘贴进去，按回车：\n{}\n\n电脑是这么说的：",
        "复制命令",
    ),
    False: (
        "splitclip is opening. It takes longer this time, because it may be downloading what it needs. "
        "In a minute or two your browser opens by itself.",
        "OK",
        "splitclip could not start. Check your internet connection and double-click the icon again.\n\n"
        "If that doesn’t help, press “Copy command”, open Terminal, paste it and press Return:\n{}\n\n"
        "This is what the computer said:",
        "Copy command",
    ),
}
SCRIPT = """\
#!/bin/sh
# Opens the splitclip editor without a Terminal window. splitclip made this. To get rid of it, delete the icon.
{kept}export {icon}="${{0%/Contents/MacOS/*}}"
slow() {{
  exec /usr/bin/osascript - {slow} {ok} <<'END'
on run argv
  tell me to activate
  display dialog (item 1 of argv) with title "splitclip" buttons {{item 2 of argv}} default button 1
end run
END
}}
failed() {{
  /usr/bin/osascript - {failed}"
$({{ grep -i -m 1 error "$log"; tail -n 1 "$log"; }} | uniq)" {ok} {copy} {again} <<'END'
on run argv
  tell me to activate
  display dialog (item 1 of argv) with title "splitclip" buttons {{item 3 of argv, item 2 of argv}} default button 2
  if button returned of result is (item 3 of argv) then set the clipboard to (item 4 of argv)
end run
END
}}
{local}log=$(/usr/bin/mktemp "${{TMPDIR:-/tmp}}/splitclip.XXXXXX")
set -m # the editor gets a group of its own, and goes on when this script has ended
{command} ui --idle {idle} >"$log" 2>&1 &
editor=$! dialog= n=0
until grep -q '/#key=' "$log"; do
  if ! kill -0 $editor 2>/dev/null; then
    grep -q '/#key=' "$log" && break # it only opened a page of the editor that was running already
    [ "$dialog" ] && kill $dialog
    failed
    rm -f "$log"
    exit 1
  fi
  n=$((n + 1))
  [ $n = {wait} ] && {{ slow & dialog=$!; }}
  sleep 0.5
done
[ "$dialog" ] && kill $dialog
rm -f "$log" # the address in it opens the projects
"""


# uvx wants to ask the internet for news before it opens what is here, and gives up without an answer.
LOCAL = "UV_OFFLINE=1 {} --version >/dev/null 2>&1 && export UV_OFFLINE=1 # open what is on this Mac, if it is\n"


def found(root: Path) -> str | None:
    """The name of the icon, or "" if there is none yet. None: this is no Mac, or it needs none."""
    if sys.platform != "darwin" or os.environ.get(APP_ENV):
        return None
    note = root / NOTE
    try:
        places = [os.environ.get(ICON_ENV, ""), note.read_text(encoding="utf-8") if note.is_file() else ""]
    except (OSError, ValueError):
        return ""
    return next((Path(place).stem for place in places if place and os.path.isdir(place)), "")


def make(root: Path, again: str, chinese: bool) -> str:
    """Put the icon on the Desktop and say what it is called. `again` is what starts the editor in the Terminal."""
    name = "一剪" if chinese else "splitclip"
    icon = Path.home() / "Desktop" / f"{name}.app"
    try:
        # Finished out of sight first: the Finder would remember an icon without its picture.
        with tempfile.TemporaryDirectory(dir=icon.parent, prefix=".splitclip-") as temp:
            if os.path.lexists(icon) and not _ours(icon):
                raise SplitclipError(f"There is another “{name}” on the Desktop. Give it a new name and try again.")
            new = Path(temp) / icon.name
            _write(new / "Contents", name, script(again, chinese))
            if os.path.lexists(icon):
                icon.rename(Path(temp) / "old")
            new.rename(icon)
    except PermissionError as e:
        raise SplitclipError("The Mac did not let splitclip use the Desktop.") from e
    root.mkdir(parents=True, exist_ok=True)
    (root / NOTE).write_text(str(icon), encoding="utf-8")
    return name


def _ours(icon: Path) -> bool:
    try:
        about = plistlib.loads((icon / "Contents" / "Info.plist").read_bytes())
        return not icon.is_symlink() and about["CFBundleIdentifier"] == IDENTIFIER
    except Exception:  # whatever it is, it was not made here
        return False


def _write(contents: Path, name: str, text: str) -> None:
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    about = {
        "CFBundleIdentifier": IDENTIFIER, "CFBundleName": name, "CFBundleDisplayName": name,
        "CFBundlePackageType": "APPL", "CFBundleExecutable": "splitclip", "CFBundleIconFile": "icon",
        "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
        "LSUIElement": True,  # no place in the Dock: the script has no window and ends at once
        # A script does not say what it was built for, and macOS would ask for Rosetta to run it.
        "LSArchitecturePriority": ["arm64", "x86_64"], "LSRequiresNativeExecution": True,
    }  # fmt: skip
    (contents / "Info.plist").write_bytes(plistlib.dumps(about))
    draw().save(contents / "Resources" / "icon.icns", format="ICNS")
    program = contents / "MacOS" / "splitclip"
    program.write_text(text, encoding="utf-8", newline="\n")
    program.chmod(0o755)


def script(again: str, chinese: bool) -> str:
    command, local = shlex.join([sys.executable, "-m", "splitclip"]), ""
    if again.startswith("uvx ") and (uv := os.environ.get("UV") or shutil.which("uv")):  # it leaves its address there
        command = shlex.join([os.path.abspath(uv), "tool", "run", *shlex.split(again)[1:]])
        local = LOCAL.format(command)
    kept = {k: v for k, v in os.environ.items() if KEPT.fullmatch(k) and not PASSWORD.search(v)}
    slow, ok, failed, copy = WORDS[chinese]
    return SCRIPT.format(
        kept="".join(f"export {k}={shlex.quote(v)}\n" for k, v in sorted(kept.items())),
        icon=ICON_ENV, local=local, command=command, idle=IDLE, wait=SLOW, slow=shlex.quote(slow), ok=shlex.quote(ok),
        failed=shlex.quote(failed.format(again)), copy=shlex.quote(copy), again=shlex.quote(again),
    )  # fmt: skip


def draw() -> Image.Image:
    """The logo of the page, with the margin and the corners that icons have on a Mac."""
    picture = Image.new("RGBA", (2048, 2048))
    pen, unit = ImageDraw.Draw(picture), 2 * 824 / 16
    for x, y, w, h, r, color in (
        (0, 0, 16, 16, 3.6, "#1746e0"), (4, 2.5, 8, 5, 1.2, "#ffe600"), (4, 8.5, 8, 5, 1.2, "#ffffff"),
    ):  # fmt: skip
        box = [200 + round(v * unit) for v in (x, y, x + w, y + h)]
        pen.rounded_rectangle(box, r * unit, color)
    return picture.resize((1024, 1024), Image.Resampling.LANCZOS)
