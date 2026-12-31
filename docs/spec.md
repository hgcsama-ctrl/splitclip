# Spec reference

A spec is one JSON file that describes one clip. `splitclip validate` checks it and lists every problem at once. Unknown fields are errors, so typos don't pass silently.

All times are in seconds. All crops are `[x, y, width, height]` in source pixels.

```json
{
  "id": "my-clip",
  "src": "talk.mp4",
  "shots": [
    {
      "start": 332.0,
      "end": 337.7,
      "cam_crop": [0, 734, 438, 346],
      "scr_crop": [440, 60, 1200, 900],
      "subs": [
        { "start": 0.0, "end": 2.8, "text": "这是个网页小游戏？", "translation": "Is this a browser game?" },
        { "start": 2.8, "end": 5.6, "text": "我要的是3A大作！", "translation": "I asked for a AAA game!", "emphasis": "gold" }
      ]
    }
  ]
}
```

For autocomplete in your code editor, point `$schema` at [`spec.schema.json`](spec.schema.json).

One clip can mix three layouts:

| `layout` | Picture | Good for |
| --- | --- | --- |
| `split` (default) | Camera on top, subtitles in the middle, screen below. Needs `cam_crop` and `scr_crop`. | Streams, tutorials, reactions |
| `fit` | The whole frame, subtitles underneath | Interviews, films, anything you don't want to crop |
| `crop` | One part of the frame, as large as it fits, subtitles underneath. Needs `pic_crop`. | One person in a wide video: a square around them fills twice as much of a tall clip as `fit` |

## Top level

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Name of the output files. Letters, digits, dot, dash and underscore. |
| `src` | see note | Source video, relative to the spec file. Each shot can set its own instead. |
| `shots` | yes | List of shots, played in order. |
| `layout` | no | Default layout for all shots: `split` (default), `fit` or `crop`. |
| `format` | no | Shape of the clip: a ratio or a platform from the table below. Default: `9:16`. `render --for` overrides it. |
| `subtitle_size` | no | How big the subtitles are: `normal`, `large` or `huge`. Default: `normal`. Long ones still shrink until they fit. In `16:9` all three are a quarter bigger, for phones held upright. |
| `cover_at` | no | Time in the finished clip to use for the cover. Default: the middle. |
| `max_duration` | no | Longest clip allowed, counted when it is finished. Default: 90. |
| `title` | no | Big words over the start of the clip and on the cover. `\n` starts a new row, otherwise long ones are split for you. At most 3 rows. |
| `title_until` | no | How many seconds of the clip the title stays. Default: 4. With `0` it is only on the cover. |
| `music` | no | Music under the voice, see [below](#music). |
| `hide` | no | List of up to 10 boxes that nobody may read, such as `[[1500, 0, 420, 1080]]` for a chat. They become a few squares of colour, in every shape and on the cover. A box is at least 16x16. |

`render --clean` leaves out the subtitles, the title, the mark on faster shots and the music. Speed and hidden boxes stay.

Hidden boxes stay where they are for the whole shot, so make them clearly larger than the lines of a chat are at one moment. Look at the finished clip: if the chat or the address moves, end the shot there and give the next one its own `hide`. They belong to the source, so in `split` they show in both panels: a box over the camera window hides the face at the top too.

## Formats

| Ratio | Size | Platform names |
| --- | --- | --- |
| `9:16` | 1080x1920 | `tiktok`, `shorts`, `reels`, `douyin`, `channels` (WeChat), `kuaishou` |
| `3:4` | 1080x1440 | `xiaohongshu` |
| `1:1` | 1080x1080 | `instagram` |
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
| `pic_crop` | for `crop` | Box for the part of the picture to show. Any shape works, and nothing is trimmed off. |
| `scr_still_at` | no | `split` only. Show a still from this source time in the bottom panel. |
| `context_tag` | no | Small dark label on the picture. |
| `bw` | no | `true` for black and white. |
| `speed` | no | How many times faster the picture runs, from 1 to 30. Above 1 the shot is silent and gets a small mark such as `×4`. Good for waiting. |
| `hide` | no | Takes the place of the top-level `hide` in this shot. `[]` hides nothing. |
| `subs` | no | List of subtitles. |

`cam_crop` and `scr_crop` are trimmed to the shape of their panel. In `9:16` that is 1080x856 on top and 1080x884 at the bottom. Most of the vertical trim comes off the bottom of the box, because faces usually sit near the top.

Each shot has its own layout and boxes. To change them in the middle of a sentence, end one shot and start the next at the same source time: the sound goes on without a break.

`splitclip faces talk.mp4 --from 332 --to 338 --json` finds the boxes for you. It prints one or more shots with `start`, `end`, `layout` and the boxes that the layout needs, and starts a new one where the camera window moves, grows or goes away.

`pic_crop` is shown whole. A square leaves room for the subtitles below it. A box as tall and narrow as the clip fills it, and the subtitles go on the picture.

## Subtitle

| Field | Required | Meaning |
| --- | --- | --- |
| `start`, `end` | yes | Times **from the start of the shot**, not of the source. In a shot with `speed` they count seconds of the finished clip, as everywhere. |
| `text` | yes | Main line. `zh` also works. |
| `translation` | no | Smaller second line. `en` also works. |
| `speaker` | no | Name shown before the text. |
| `speaker_col` | no | `[red, green, blue]` for the name. Default: light blue. |
| `emphasis` | no | `normal` (white), `gold` or `red`. |

Subtitles in one shot can't overlap. One that runs past the end of the shot is cut off there. A word wider than the picture, such as a long scream or link, gets smaller first and then breaks between its letters. Text too long to stay readable stops the render with an error.

## Music

```json
"music": { "src": "song.mp3", "start": 12.5, "level": "soft" }
```

| Field | Required | Meaning |
| --- | --- | --- |
| `src` | yes | Any file with sound, relative to the spec file. |
| `start` | no | Second of the music to begin with. Default: 0. |
| `level` | no | `soft` (default) or `normal`, which is louder. |

The part that is used is measured first, so quiet and loud songs end up equally loud: about -27 LUFS for `soft` and -22 for `normal`, under a voice at about -15. In a clip without any sound the music gets about -18. It starts again when it is too short, and fades in and out.

Only use music you have the right to use. Many apps can also add music from their own library when you post.

## Fonts

splitclip looks for PingFang, Hiragino Sans GB, Noto Sans CJK and Microsoft YaHei, and switches to another installed font for a line they can't draw, such as Korean. Emoji are left out. Arabic, Hebrew and the scripts of India need the FriBidi library: `brew install fribidi` or `apt install libfribidi0`.

To choose your own font:

```bash
export SPLITCLIP_FONT="/path/to/font.ttf"
```

For the third face in a collection, use `/path/to/collection.ttc#2`.

## Checking a finished clip

`splitclip audit clip.mp4` sees only the video. It reports a long shot with `speed` as silence, because it can't know that the silence is wanted. `cut` and the editor do know.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | `audit`, `cut` or `doctor` found something to look at. The files are still written. |
| 2 | Bad arguments, an invalid spec, or a failed tool |
