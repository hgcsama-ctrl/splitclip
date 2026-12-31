# Changelog

This project uses [semantic versioning](https://semver.org). Until 1.0, minor versions may change the spec.

## 0.8.0 - 2026-12-31

**More for your clip, if you want it**

- **Waiting can run by quickly.** Where you leave something out between two parts, step 1 says how much. “Fast-forward instead” plays it without sound in about 3 seconds, marked `×6` or whatever it is, and − and + change the speed. If you took single lines out of a long wait, one click speeds up all of it.
- **Big words at the start.** One line in step 3 stands over the first 4 seconds and on the cover. If an AI picked the moment, it suggests the words too, and a click takes them.
- **Music under the voice.** Choose a file of your own, softer or louder, and press play to hear it. The voice stays on top.
- **Cover something up.** Up to four boxes hide a chat, a name or an address. They stay where they are, so watch the finished video once.
- Every clip from a video keeps its own words, music and boxes. “Same as last time” also brings back the music, and the boxes when both videos have the same size.
- The prompt asks the AI to read on for a few lines before it fixes the end, so that a twist or a comeback is not cut off.
- None of this is on by itself, and clips that you made before stay as they are.

**Also new**

- The page with the finished video says how to support the project: a star, or a coffee.

**For agents and the command line**

- A spec can have a `title` (big words over the start and on the cover), `music` under the voice and boxes to `hide`, such as a chat. A shot can have a `speed` from 1 to 30: it is silent and marked `×4`. All of it is optional, and a spec without these fields gives the same video as before. See the [spec reference](docs/spec.md).
- Answers for `cut` can ask for the same: `TITLE`, `MUSIC` and `HIDE` lines, and `CUT 44-92 x12`.
- The skill asks agents to read on before they fix the end, so that a twist or a comeback is not cut off.
- In some clips the time stamps of the sound had a gap of up to 0.1 seconds, about 3 seconds before the end. It is gone.

## 0.7.1 - 2026-12-26

The same as 0.7.0, which never reached PyPI: one of its tests needs a file that was missing in the source package. The file is there now, and the source package is tested with every change instead of at the release.

## 0.7.0 - 2026-12-26

**The streamer is framed for you**

- **Step 3 finds the camera window by itself**, and puts the face above and the screen below. When the window grows, shrinks, moves or fills the picture during the clip, the boxes change with it. If one person fills a wide picture, it suggests to show that person large. “Find the streamer” does it again, and you can still drag every box. A video that you start before the search is done waits for it.
- This happens on your computer, with a model of 0.2 MB inside the package (YuNet, MIT licence). It finds where a face is, not whose it is.
- How sure is it? In 89 shots with a small camera window, nearly all of one streamer, it chose the right face every time, and in 77 of them its box was almost the same as the one these clips were first made with. In 28 pieces from other channels, 35 seconds each, the box was right about 75% of the time. For 15% it was not sure and showed the whole picture, and for 10% the box was wrong. Many of these videos were also used to improve it, so expect a little less, and look at the preview. Where the camera fills the picture it is less sure too: in 6 of 16 shots it showed the whole picture instead of the person.

**Several clips from one video**

- **The AI suggests up to three moments, each with a title and a reason**, and you choose with a click. The others stay in a list in step 1, so the next clip is one click away.
- **Every clip keeps its own files, its cover, its boxes and its layout.** Before, the next clip from the same video replaced the one before. Now only a small change of the same part does. A finished clip can be deleted without deleting the project.
- The editor understands more ways in which AI chats write their answers, such as tables, headings and full-width signs. A table can also be copied with the mouse.

**Easier to come back to**

- **splitclip has a Chinese name: 一剪** (yī jiǎn, “one cut”). The Chinese editor uses it, and the Windows app now starts with `双击打开一剪.bat`. The command, the package and the folders keep their name.
- **An icon for the Desktop of a Mac.** Press the button on the first page once. After that a double-click opens the editor, without the Terminal and without a connection.
- **“Same as last time”** in step 3 brings back the shapes, the layout and the letters of the last clip you made, and its boxes when both videos have the same size.
- New here? The first page has a link to a short video in Chinese, and to the README in English.
- When Orca started the editor and no page is open, it no longer stops right after a long job.
- When parts of a clip have boxes of their own and one of them gets another layout, the others keep theirs in the finished video too. Before, only the preview showed it.
- A double-click on “Delete” no longer deletes without asking. A finished video that was moved away no longer throws you out of the editor.

**For agents and the command line**

- `splitclip faces VIDEO --from A --to B` prints ready `CUT` lines with the boxes, and `brief` ends with the boxes for a part of up to ten minutes. The boxes need `splitclip[all]`.

## 0.6.0 - 2026-12-26

**Long videos**

- **No more waiting.** Subtitles appear line by line while splitclip listens, a stop keeps them, and you can go on later. If you mark a part first, it listens to just that part.
- The download of the speech model shows how far it is and can be stopped. If it fails, one button tries a mirror site.
- A video of many hours no longer fills the memory of the computer.

**Better subtitles**

- **Chinese comes in simplified characters with proper punctuation**, also when the language is found automatically. Before, some videos came out in traditional characters or without commas. “Chinese, traditional” is a choice of its own.
- In Chinese videos, music no longer turns into subtitles that nobody said, such as 请不吝点赞订阅.
- Lines start with the voice, and no longer blink between two sentences.
- Two rows break after a comma or another pause where they can, and never inside an English word or a number such as 128块. A long translation no longer leaves one word alone in the second row.
- Letters are bigger in 16:9, so they can be read on a phone held upright.
- **An AI can correct misheard words.** The lines it changed are marked, with the old words and a way back.

**A better picture**

- **A third way to place the picture: one part of it, shown large.** For one person in a wide picture, or one corner of the screen.
- **The picture can change during the clip.** Six small pictures in step 3 show how it looks from start to end. Click one that is wrong and press “Use other boxes from here on”. From there on it has boxes and a layout of its own, and the sound goes on without a gap.
- **Making a video takes a quarter to a half less time**, because the picture is encoded once instead of twice. It also looks slightly better, and files are about 10% larger.
- **Screen recordings show the right slide.** Some store a picture only when it changes. Clips and covers from them showed the next slide, or nothing after the last one, and some clips had no sound.
- A video that was trimmed without encoding it again keeps the sound of its first seconds.
- A very long word, such as a scream or a link, stays inside the picture.
- Colours are right for more kinds of video, such as old ones in low resolution, some from phones and some screen recordings.
- Sound stays exactly in step in clips with many cuts. Before, it could run about 14 ms early. Subtitles and stills of .ts recordings are in step too.

**Working with an AI chat**

- The message is a third shorter, so a video of up to about an hour fits into one message of the chats with a limit. A longer one is sent in parts.
- The AI also suggests a title for your post. It waits beside the finished video, with a button to copy it.
- When an AI numbers its translations wrongly, the editor says so instead of filling in the wrong lines, and has a message ready to send back.
- The translation becomes the big line for every chosen part. Before, that failed for parts after the 40th subtitle.

**Working with an agent**

- **`splitclip clips/<name>` opens a clip that an agent made in the editor**, with its subtitles, cuts, boxes and shapes, also after its `cut.json` was edited.
- Clips get large subtitles and a cover with the first words. Each part can have its own picture, and an agent can correct misheard words or show only one language.
- The check picture shows every part and every highlighted line, and splitclip warns when a camera box suddenly holds something else.
- While it listens, `brief` prints one line for each 10 percent instead of hundreds, so an agent reads less.
- Clip names keep Chinese and other letters, so two clips no longer replace each other.

**When something goes wrong**

- Starting splitclip a second time opens the editor that is already running. Two copies on one project no longer damage each other's videos.
- When the program has stopped, the page says that changes are not saved any more, and shows the command that starts it again.
- A full disk, too little memory, a damaged video and a link that can't be downloaded are explained in plain words, with what to do next.
- A graphics card that can't be used no longer stops the subtitles.
- An old ffmpeg on the computer, such as the one in Ubuntu 22.04, no longer breaks splitclip. It uses its own.
- `splitclip doctor` really tries ffmpeg, and shows the version, the speech model and the free disk space.

## 0.5.0 - 2026-12-26

- **An app for Windows: unzip it and double-click.** Python, ffmpeg and the speech model are inside, so there is nothing to install and nothing more to download. GitHub builds it from this code and tries it on a clean Windows computer before every release.
- **Stuck? One button collects what a helper needs to know**: the version, your system and the last error, without file names, links or subtitles. You read it first, then copy it or take it to a short form in Chinese and English. Nothing is sent by itself.
- **Go on in CapCut, Jianying or Premiere.** The last step can also make the clip without subtitles in the picture, plus one `.srt` file for each language. On the command line, that is `splitclip render --clean`.
- The start page leads to the newest version and says how to update.
- When the speech engine or ffmpeg can't start, the message gives the real reason. Before, it always blamed the download.
- No usage reports to Microsoft: onnxruntime, a part of the speech engine, sends them unless it is told not to. splitclip now tells it.
- A speech model that is already on your computer is used without asking the network first.
- With an NVIDIA card but without NVIDIA's CUDA libraries, automatic subtitles no longer stop the program. Set `SPLITCLIP_WHISPER_DEVICE` to `cuda` to use the card.
- Links work when yt-dlp is installed as a Python package without its own program.
- `splitclip skill --install` ends with two sentences you can say to your agent.

## 0.4.0 - 2026-12-25

- **A new editor, made for people who have never cut a video.** Four steps, one at a time, with one big button that always leads on: pick the part, fix the subtitles, choose the look, make the video.
- **You see the finished picture while you work**, in the shape of your platform, with the subtitles where they will be.
- **Pick by reading.** Click a line to hear it, start or end the clip there, untick a line to cut it out, or let a strong line play first. The time bar shows small pictures and has handles to drag.
- Subtitles start by themselves after you open a video of less than 20 minutes, once the speech model is on your computer.
- Asking an AI chat takes one click to copy and open it and one to paste the answer. The message is in Chinese on the Chinese page, and the editor says what it recognised before anything changes.
- **Undo and redo cover every change**, one step each. Before, undoing a trim could remove all translations.
- **Bigger subtitles**, in three sizes, and the translation can be the only line on screen. In a spec, `subtitle_size` does the same.
- **A better cover**: the first subtitle instead of the middle of the clip. Any other moment is one click away.
- A subtitle that is too long for the screen is found before the video is made, and can be split in two.
- Errors and progress are written in plain words in English too, not only in Chinese.
- AI answers with tables, numbered reasons or changed dashes are read correctly, and a translation always lands on its own line.
- Everything can be reached with the keyboard, and the page works down to the width of a phone.
- Finished videos play in the page, and are marked when you have changed something since. Making them again replaces the old files only when every new one is ready.
- Two tabs with the same project can't overwrite each other's work.
- Emoji and signs that the font lacks are left out instead of stopping the video.

## 0.3.2 - 2026-12-25

- **A plugin for Codex and the ChatGPT desktop app**, installed with two commands. See the README.
- `cut` refuses camera and screen boxes that were measured on the small preview picture, and suggests the right numbers. Before, the clip showed the wrong part of the video.
- `cut` reports a problem when a translated line falls outside the clip, such as a punchline just after the end.
- Very short lines such as "Wait," stay on screen long enough to read.
- A privacy page says what stays on your computer and what an AI sees.

## 0.3.1 - 2026-12-25

- Asking an AI chat for a translation keeps the parts you already marked. Before, the AI's suggestion replaced them unless you changed the choice.
- The editor explains how to skip something in the middle, and what to do when no page opens or the speech model can't be downloaded.

## 0.3.0 - 2026-12-25

- **Agents read far less.** `splitclip brief` prints one compact transcript and one picture, and `splitclip cut` turns a few lines of answer into finished clips. The same job costs about half as much: see `docs/benchmark.md`.
- **The editor** saves as you type and tells you when it can't, has undo, times for every line, zoom, and buttons to stop a job or delete a project. It reads subtitle files in more encodings. Its messages are translated.
- **More recordings work**: HDR and rotated phone videos, several audio tracks, uneven frame rates, stretched pixels, cover art, unknown lengths and long files. A vertical video now fills a vertical clip.
- **More languages**: Korean, Thai and others get a font that can draw them. Text that would come out wrong stops with an explanation.
- **Joined shots stay in sync** in every tested format, checked with a flash and a beep.
- `instagram` is a platform name. `audit` accepts 720p.
- An unfinished render no longer leaves a broken video behind.

## 0.2.2 - 2026-12-25

- `render` stops with an error, before writing anything, when an output file would overwrite a source video.

## 0.2.1 - 2026-12-25

- `render --for` accepts platform names in any case, such as `Bilibili`.

## 0.2.0 - 2026-12-25

- **An editor.** Run `splitclip` with no arguments, or `splitclip talk.mp4`, and cut in your browser: mark parts, fix subtitles, drag the camera and screen boxes, export. English and Chinese. It only listens on your own computer.
- **More platforms.** `format` in the spec, or `render --for douyin --for bilibili`, makes 9:16, 3:4, 1:1 and 16:9 clips from the same edit.
- **Nothing else to install.** splitclip brings its own ffmpeg, and `splitclip[all]` adds speech recognition and link downloads.
- **AI help without an API key.** The editor writes a prompt for any AI chat and reads the answer back.
- **Agents.** `splitclip skill --install`, a Claude Code plugin marketplace, and an Orca plugin.
- `--base` for `validate` and `render`: the folder that `src` paths start from.
- `ingest` transcribes by default when a speech engine is installed. `--model` now also takes a faster-whisper model name.
- Windows is tested.

## 0.1.1 - 2026-12-25

- Available on PyPI: `pip install splitclip`.

## 0.1.0 - 2026-12-24

First public version:

- `render`: `split` and `fit` layouts, bilingual subtitles, speaker names, emphasis, context tags, stills, black and white, loudness, cover and contact sheet.
- `validate`: reports every problem in a spec at once, including crops and times that don't fit the source video.
- `ingest`: downloads or opens a video, transcribes it with whisper.cpp and writes a starter spec.
- `audit`: finds black, frozen or silent stretches, wrong loudness and subtitle problems.
- `demo` and `doctor`.
- A skill for coding agents.
