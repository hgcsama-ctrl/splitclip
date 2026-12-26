# Privacy

splitclip runs on your computer. It has no account, no server of its own, no analytics and no ads. It never sends your videos, transcripts or usage to its maintainer. The speech engine it uses, onnxruntime, would report usage to Microsoft; splitclip turns that off.

**What it keeps.** A copy of the video or a note of where it is, the transcript, preview pictures, settings and finished clips, until you delete them: in the folder you work in, or for the editor in the `splitclip` folder in your home folder. The speech model stays in your user cache folder.

**Faces.** To place the boxes, it looks for faces in small pictures of your video, on your computer. It finds where a face is, not whose it is, and it keeps nothing about them except the boxes and the times when these change.

**The icon on a Mac.** If you ask for it, splitclip puts a small app on your Desktop, and notes where it is in the file `.icon` in the folder with your projects. The app holds the paths of programs and folders on your computer and the settings that splitclip was started with, such as a mirror or a proxy. It leaves out every setting with a login in a web address. Don't pass the icon on to others. To get rid of it, delete it.

**When it goes online:**

- To install: your package manager downloads splitclip and the packages it needs from PyPI. If you start splitclip with `uvx`, that also asks PyPI for new versions, unless it did so in the last few minutes. The icon on a Mac doesn't ask while everything it needs is there.
- The first time it listens to a video: it downloads the speech model (the Windows app already contains it) from Hugging Face, or from another address if you set one in `HF_ENDPOINT`, or from hf-mirror.com, which is run by somebody else, if you press “Try the mirror site” after a failed download.
- When you give it a link: it asks that website for the video.
- When you press "Stuck?" and choose GitHub: the report you see on the page is put into the address of the form, so GitHub receives it when the page opens. It holds the version, your system and the last error, without file names or subtitles, and you can change it first. Nothing is posted until you press the button there.

These sites receive what every download sends, such as your IP address. splitclip does not send them your video files.

**When an AI uses it.** ChatGPT, Codex, Claude Code and other agents read the transcript and a few still pictures from your video, to choose the moment, translate it and check the result. Their provider receives and keeps that under its own privacy policy. Deleting files on your computer does not delete the provider's copy. Don't give an agent a recording that shows passwords, bank details or other people's private information.

**Without an AI.** Open the editor yourself by running `splitclip`, and write the translation yourself. Then nothing about your video leaves your computer. The editor's AI button only shows you text to copy.

Questions: [open an issue](https://github.com/hgcsama-ctrl/splitclip/issues). Issues are public, so leave out private material. Report security problems [privately](https://github.com/hgcsama-ctrl/splitclip/security/advisories/new).
