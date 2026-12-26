"""Use splitclip-windows.zip the way a new user does, on a Windows computer:

    python packaging/windows/test.py dist/splitclip-windows.zip

The folder has a Chinese name with a space, nothing else is on PATH, and the network is out of reach.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

LOADED = """
import ctypes, ctypes.wintypes as w, sys
import av, ctranslate2, faster_whisper, numpy, onnxruntime, PIL.ImageFont, yt_dlp
sys.stdout.reconfigure(encoding="utf-8")
k, p = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
k.GetCurrentProcess.restype = w.HANDLE
p.EnumProcessModules.argtypes = w.HANDLE, ctypes.POINTER(w.HMODULE), w.DWORD, w.LPDWORD
k.GetModuleFileNameW.argtypes = w.HMODULE, w.LPWSTR, w.DWORD
found, size = (w.HMODULE * 2000)(), w.DWORD()
p.EnumProcessModules(k.GetCurrentProcess(), found, ctypes.sizeof(found), size)
name = ctypes.create_unicode_buffer(1000)
for m in found[: size.value // ctypes.sizeof(w.HMODULE)]:
    k.GetModuleFileNameW(m, name, 1000)
    print(name.value)
"""
SPEAK = """
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SetOutputToWaveFile($args[0])
$voice.Speak('The kitchen is on the second floor. Please bring twenty apples tomorrow morning.')
$voice.Dispose()
"""


def main(archive: Path) -> None:
    work = Path(tempfile.mkdtemp(prefix="splitclip-")) / "我的 下载"
    with zipfile.ZipFile(archive) as z:
        z.extractall(work)
    folder = work / "splitclip-app"
    [start] = folder.glob("*.bat")
    system = os.environ["SYSTEMROOT"]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "PIP", "HF_"))} | {
        "PATH": rf"{system}\System32;{system};{system}\System32\WindowsPowerShell\v1.0",
        "SPLITCLIP_HOME": str(work / "项目"),
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
    }

    def run(*args: str | Path, code: int = 0) -> str:
        """Start it with cmd, as a double-click does, from some other folder."""
        line = subprocess.list2cmdline(["call", str(start), *map(str, args)])
        done = subprocess.run(f'cmd /d /s /c "{line}"', cwd=system, env=env, capture_output=True, timeout=600)
        out = done.stdout.decode("utf-8", "replace")
        print(f"$ {' '.join(map(str, args))}\n{out}{done.stderr.decode('utf-8', 'replace')}", flush=True)
        assert done.returncode == code, f"exit code {done.returncode}"
        return out

    assert run("--version").startswith("splitclip ")
    rows = {row["name"]: row for row in json.loads(run("doctor", "--json"))}
    assert all(row["ok"] for row in rows.values()), rows
    assert str(folder) in rows["ffmpeg"]["detail"], "this is not the ffmpeg from the zip"

    # Whatever a new computer lacks must come from the zip and not from this one.
    python = folder / "app" / "python" / "python.exe"
    loaded = subprocess.run([python, "-c", LOADED], env=env, capture_output=True, text=True, encoding="utf-8")
    assert loaded.returncode == 0, loaded.stderr
    runtime = ("msvcp", "vcruntime", "concrt", "vcomp", "libomp", "libiomp", "python")
    names = [Path(line) for line in loaded.stdout.splitlines()]
    # msvcp_win.dll is a part of Windows itself, whatever its name suggests.
    shared = [p for p in names if p.name.lower().startswith(runtime) and p.name.lower() != "msvcp_win.dll"]
    print(*shared, sep="\n")
    assert any(p.name.lower() == "msvcp140.dll" for p in shared)
    foreign = [p for p in shared if folder not in p.parents]
    assert not foreign, foreign

    run("demo", "-o", work / "示例")
    run("audit", work / "示例" / "demo.mp4")

    # Words in, subtitles out, without a download.
    script, sound, video = work / "speak.ps1", work / "speech.wav", work / "说话.mp4"
    script.write_text(SPEAK, encoding="ascii")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, sound], check=True)
    ffmpeg = rows["ffmpeg"]["detail"]
    picture = ["-f", "lavfi", "-i", "color=c=navy:s=640x360:r=25"]
    subprocess.run([ffmpeg, "-loglevel", "error", *picture, "-i", sound, "-shortest", video], check=True)
    text = run("brief", video, "-o", work / "clips").lower()
    assert "kitchen" in text and "apples" in text

    # The editor itself.
    line = subprocess.list2cmdline(["call", str(start), "ui", "--no-browser", "--json", "--idle", "1"])
    server = subprocess.Popen(f'cmd /d /s /c "{line}"', cwd=system, env=env, stdout=subprocess.PIPE)
    try:
        assert server.stdout
        url, _, key = json.loads(server.stdout.readline())["url"].partition("#key=")
        page = urllib.request.urlopen(url, timeout=20).read().decode()
        assert "<title>splitclip" in page
        ask = urllib.request.Request(url + "api/state", headers={"X-Splitclip-Key": key})
        state = json.load(urllib.request.urlopen(ask, timeout=20))
        assert state["model"] and all(tool["ok"] for tool in state["tools"].values()), state
    finally:
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(server.pid)], capture_output=True)

    # Started from inside the zip, where Windows copies out nothing but the .bat: it must say so and stop.
    alone = work / "Temp1_splitclip-windows.zip"
    alone.mkdir()
    shutil.copy(start, alone)
    popup = subprocess.Popen(f'cmd /d /s /c "call "{alone / start.name}""', env=env, cwd=system)
    title = ""
    for _ in range(40):
        show = "Get-Process powershell | ForEach-Object MainWindowTitle"
        show = ["powershell", "-NoProfile", "-Command", show]
        title = subprocess.run(show, capture_output=True, text=True, errors="replace").stdout
        if "splitclip" in title or popup.poll() is not None:
            break
        time.sleep(0.5)
    subprocess.run(["taskkill", "/f", "/t", "/pid", str(popup.pid)], capture_output=True)
    print("message shown:", title.split())
    print("the Windows app works")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
