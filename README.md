# 政大信望愛之家變賣爭議 - 說明會逐字稿

> 因為人所做的事，連一切隱藏的事，無論是善是惡，神都必審問。
>
> — 傳道書 第 12 章 14 節

This project keeps a record of the information session (說明會) on what to do with 政大信望愛之家 (the NCCU fellowship house), held on **2015-03-22** at the house: the recording of the session and its transcript.

Site: https://sansword.io/nccu_fhl_home_2015/ (currently a "coming soon" page)

## Status

- The full session (about 2h41m) is recorded.
- One segment is transcribed: **01:38:28–01:51:36**, my question and the replies (13:08).
- The rest of the recording is not transcribed yet.

## Contents

| Path | What it is |
|---|---|
| `index.html` | The published page ("coming soon") |
| `大綱 - timeline` | Outline: date, place, people mentioned, and a timeline of the whole recording |
| `raw_audio_files/total.m4a` | Full recording of the session (76 MB, 2h41m) |
| `raw_audio_files/output033.srt`, `output033.txt` | Early transcription draft of one 3-minute chunk |
| `成果片段/01_38_28-01_51_36-黃文楷提問與回應/` | The transcribed segment |
| ↳ `sansword_q_a.m4a` | Audio of the segment |
| ↳ `sansword_q_a.txt` | Transcript with speakers marked |
| ↳ `sansword_q_a.txt.bak` | Earlier transcript version, speakers inline |
| ↳ `sansword_q_a.srt` | Subtitles for the segment (timestamped) |
| ↳ `片段- timeline` | Who speaks when within the segment |
| `listen/` | Public read-only listening page: an audio player that can start at a linked time (`?t=1:15:57`) and shows the published transcript |
| ↳ `transcript.json` | The published transcript: reviewed lines, plus lines with only the speaker confirmed, in-progress and unsure lines, marked as such |
| ↳ `draft.json` | Text and speakers that are still unreviewed; shown only around the current playback time, marked 未校對 |
| `tools/publish.sh` | Publishes the saved review: updates and pushes the two files above |
| `tools/review.sh` | Starts the local review tool (macOS); drafts stay in `_work/`, which git ignores |
| `scripts/` | ffmpeg commands used to cut the recording |
| `post_templates/post_templates.txt` | Draft of the social post that shared the segment |

The recording was split into 3-minute chunks (`output000.m4a`–`output053.m4a`) for transcription. They aren't kept here; `scripts/ffmpeg_time_0.sh` regenerates them from `total.m4a`:

```sh
cd raw_audio_files
ffmpeg -i ./total.m4a -map 0 -f segment -segment_time 180 -reset_timestamps 1 -c copy output%03d.m4a
```

## Related

- [政大團契，一段在校生的冒險旅程](https://medium.com/@sansword/nccu-fhl-2019-homecoming-89886f857e78) (Medium, 2019-10-27, by SansWord): written before the fellowship's 2019 「契友回娘家」 homecoming. It recalls how students first bought the house, and how, when selling it seemed the only option about thirty years later, the students at the time worked out the gift tax and proposed raising the money. An appendix quotes a proposal for a 政大基督徒團契協會.

## To do

- [ ] Transcribe the rest of the recording (00:00:00–01:38:27 and 01:51:37–02:41:20)
- [ ] Build the transcript page in `index.html`

## Publishing

GitHub Actions (`.github/workflows/pages.yml`) deploys `main` to https://sansword.io/nccu_fhl_home_2015/ on every push. Everything is published except `*.md`, `*.py`, `_notes/` and git/CI files, so the audio, transcripts and subtitles are served at `https://sansword.io/nccu_fhl_home_2015/<path>`. The repo is public, so excluded files are still readable on GitHub.
