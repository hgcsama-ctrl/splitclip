@echo off
rem Starts the editor with the Python in the app folder. Nothing is installed.
title splitclip
rem Not cd: it cannot open a folder on the network.
pushd "%~dp0"
if not exist "app\python\python.exe" goto zipped
set "SPLITCLIP_APP=1"
rem The model in this package needs no network. Somebody who chose another one gets that.
if defined SPLITCLIP_WHISPER_MODEL goto start
set "SPLITCLIP_WHISPER_MODEL=app\model"
set "HF_HUB_OFFLINE=1"

:start
"app\python\python.exe" -m splitclip %*
set "code=%errorlevel%"
rem Keep the window open after a problem, so that the message can be read.
if not "%code%"=="0" if "%~1"=="" pause
popd
exit /b %code%

:zipped
rem Double-clicked inside the zip: Windows copied only this file out. The message is Chinese and English.
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show([regex]::Unescape('\u8bf7\u5148\u89e3\u538b\uff1a\u53f3\u952e\u70b9\u8fd9\u4e2a\u538b\u7f29\u5305\uff0c\u9009\u300c\u5168\u90e8\u89e3\u538b\u7f29\u300d\uff0c\u518d\u6253\u5f00\u89e3\u538b\u51fa\u6765\u7684\u6587\u4ef6\u5939\uff0c\u53cc\u51fb\u91cc\u9762\u7684\u300c\u53cc\u51fb\u6253\u5f00\u4e00\u526a\u300d\u3002\n\nPlease unzip the whole file first, then start splitclip from the new folder.'), [regex]::Unescape('\u4e00\u526a splitclip'))"
exit /b 1
