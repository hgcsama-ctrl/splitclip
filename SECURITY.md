# Security

Please report vulnerabilities through [private vulnerability reporting](https://github.com/hgcsama-ctrl/splitclip/security/advisories/new), not in a public issue. Only the latest release gets fixes.

splitclip passes the videos you give it to ffmpeg, whisper.cpp and yt-dlp. Keep those tools up to date, and be careful with files from people you don't trust.

The editor is a web server on 127.0.0.1. It accepts only requests that carry the random key in the link it prints, and it refuses other host names and origins. A way around that is a vulnerability, so please report it.
