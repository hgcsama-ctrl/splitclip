# Spec reference

A spec is one JSON file that describes one clip. `splitclip validate` checks it and lists every problem at once. Unknown fields are errors, so typos don't pass silently.

All times are in seconds. All crops are `[x, y, width, height]` in source pixels.

## Top level

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Name of the output files. Letters, digits, dot, dash and underscore. |
| `src` | see note | Source video, relative to the spec file. Each shot can set its own instead. |
| `shots` | yes | List of shots, played in order. |
| `layout` | no | Default layout for all shots: `split` (default) or `fit`. |
| `format` | no | Shape of the clip: a ratio or a platform from the table below. Default: `9:16`. `render --for` overrides it. |
| `cover_at` | no | Time in the finished clip to use for the cover. Default: the middle. |
| `max_duration` | no | Longest clip allowed. Default: 90. |

## Formats

| Ratio | Size | Platform names |
| --- | --- | --- |
| `9:16` | 1080x1920 | `tiktok`, `shorts`, `reels`, `douyin`, `channels` (WeChat), `kuaishou` |
| `3:4` | 1080x1440 | `xiaohongshu` |
| `1:1` | 1080x1080 | |
| `16:9` | 1920x1080 | `bilibili`, `youtube`, `x` |

`splitclip render clip.json --for douyin --for bilibili` makes both. With more than one shape, the ratio is added to the file names, as in `clip-16x9.mp4`.

In `16:9` every shot shows the whole picture with subtitles on top of it, because two stacked panels don't fit a wide frame.

## Shot

| Field | Required | Meaning |
| --- | --- | --- |
| `start`, `end` | yes | Which part of the source to keep. |
| `sid` | no | Label shown while rendering. |
| `src` | no | Overrides the top-level `src`. |
| `layout` | no | Overrides the top-level `layout`. |
| `cam_crop` | for `split` | Box for the top panel, usually the camera. |
| `scr_crop` | for `split` | Box for the bottom panel, usually the screen. |
| `scr_still_at` | no | `split` only. Show a still from this source time in the bottom panel. |
| `context_tag` | no | Small dark label on the picture. |
| `bw` | no | `true` for black and white. |
| `subs` | no | List of subtitles. |

Boxes are trimmed to the shape of their panel. In `9:16` that is 1080x856 on top and 1080x884 at the bottom. Most of the vertical trim comes off the bottom of the box, because faces usually sit near the top.

## Subtitle

| Field | Required | Meaning |
| --- | --- | --- |
| `start`, `end` | yes | Times **from the start of the shot**, not of the source. |
| `text` | yes | Main line. `zh` also works. |
| `translation` | no | Smaller second line. `en` also works. |
| `speaker` | no | Name shown before the text. |
| `speaker_col` | no | `[red, green, blue]` for the name. Default: light blue. |
| `emphasis` | no | `normal` (white), `gold` or `red`. |

Subtitles in one shot can't overlap. One that runs past the end of the shot is cut off there. Text too long to stay readable stops the render with an error.

## Fonts

splitclip looks for PingFang, Hiragino Sans GB, Noto Sans CJK and Microsoft YaHei. To choose your own:

```bash
export SPLITCLIP_FONT="/path/to/font.ttf"
export SPLITCLIP_FONT="/path/to/collection.ttc#2"   # third face in a collection
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | `audit` or `doctor` found a problem |
| 2 | Bad arguments, an invalid spec, or a failed tool |
