# CLAUDE.md — nccu_fhl_home_2015

Record of the 2015-03-22 information session (說明會) about 政大信望愛之家: the full recording and its transcript. Overview and file table: [`README.md`](README.md).

## Current state

- Full recording: `raw_audio_files/total.m4a` (about 2h41m).
- Transcribed: **01:38:28–01:51:36** only (13:08), in `成果片段/01_38_28-01_51_36-黃文楷提問與回應/`.
- Not transcribed: 00:00:00–01:38:27 and 01:51:37–02:41:20 (marked 未處理 in `大綱 - timeline`).
- Site: https://sansword.io/nccu_fhl_home_2015/ shows a "coming soon" page (`noindex`) with 傳道書 12:14.

## Review workflow

- A full auto-generated draft (Whisper text, pyannote speakers) covers the whole recording. It is unreviewed, including the segment transcribed earlier.
- `tools/review.sh` opens the local review tool. Drafts and edits live in `_work/` (git-ignored, only on the owner's Mac); never commit them or edit `_work/review/full.review.json` while the tool is running.
- Only the owner changes a line's status. On every save the tool updates two git-tracked files: `listen/transcript.json` (reviewed, speaker-OK, in-progress and unsure lines, the last three marked 文字未校對 / 校對中 / 不確定; speaker OK, stored as `speaker`, means the owner confirmed who speaks but has not checked the text) and `listen/draft.json` (unreviewed lines with their unconfirmed speaker names, shown only around the current playback time, both marked 未校對; 聲音A-style placeholders are published as unnamed). When `git status` shows them as modified, the review has unpublished changes; `tools/publish.sh` shows, commits and pushes them. Don't edit them by hand, and don't commit them unless the owner asks to publish.
- `listen/` is the public read-only page. Share links look like `https://sansword.io/nccu_fhl_home_2015/listen/?t=1:15:57-1:16:05`; keep that format and path working. It is a plain player: `?t=` sets the start, an end time only highlights the passage, and playback never stops by itself.
- Tests: `python3 tools/test_review_transcript.py`.

## Do not move or rename

- `成果片段/01_38_28-01_51_36-黃文楷提問與回應/sansword_q_a.m4a` — a gist (2015_03_22 政大團契之家後續處置之說明會) links to it at `https://sansword.io/nccu_fhl_home_2015/成果片段/01_38_28-01_51_36-黃文楷提問與回應/sansword_q_a.m4a`.
- The repo name — it is the URL path on sansword.io; renaming a repo breaks its Pages URL (no redirect).
- Existing files in `成果片段/` and `raw_audio_files/` — keep original names; add new work alongside them.

## Transcript conventions

Follow the format of `成果片段/…/sansword_q_a.txt`:

```
沈正：
	我想請問您剛剛講的一句話
	您剛剛講很多
黃文楷：
	是 我理解這一點
```

- A speaker line `名字：` (full-width colon), then one tab-indented line per short phrase.
- Spaces instead of punctuation inside a phrase, as spoken (`是 我理解這一點`).
- Notes in half-width parentheses inside the text: inaudible or overlapping speech `(overlap，聽不清楚)`, room reactions `(其他人議論紛紛)`, clarified words `(山上)`, `(產權)`, editor's notes about what happened `(他並沒有要求大家刪除錄音檔)`.
- Keep the speaker's words, including repetitions and filler; don't paraphrase or correct grammar.
- `.srt` files use one-second cues (`00:00:01,000 --> 00:00:02,000`), one phrase per cue, timestamps relative to the segment start.
- A segment folder is named `HH_MM_SS-HH_MM_SS-<description>` with times from the full recording, and holds the segment audio, `.txt`, `.srt`, and a `片段- timeline` listing who speaks when (`MM:SS - MM:SS - 名字回應`).
- When a new segment is done, update the timeline in `大綱 - timeline` and the status in `README.md` and this file.

## Transcribing the rest

- Work from `raw_audio_files/total.m4a`. The 3-minute chunks (`output000.m4a`–`output053.m4a`) were not kept; regenerate them with the command in `README.md` (or `scripts/ffmpeg_time_0.sh`) and don't commit them (about 79 MB of duplicates).
- Cut a segment with `ffmpeg -ss HH:MM:SS -i ./total.m4a -t HH:MM:SS -acodec copy <name>.m4a` (see `scripts/ffmpeg_time_1.sh`).
- Transcribe locally (e.g. Whisper); don't upload the audio to an online service without asking.
- Speaker names: use those listed in `大綱 - timeline`; if unsure who is speaking, write `(不確定)` instead of guessing.

## Sensitive content: ask before publishing

- The organisers said at the session that it was not to be recorded; the transcript records this exchange.
- People named in the transcript are private individuals.
- The owner decides what goes public and how. Ask before: changing `index.html` from "coming soon", removing `noindex`, publishing a new segment on the page, or adding commentary or summaries.
- Transcripts record what was said; keep editorial opinion out of them.

## Publishing

- GitHub Actions (`.github/workflows/pages.yml`) deploys on every push to `main`.
- Everything is published **except** `*.md`, `*.py`, `_notes/` and git/CI files. Audio, `.txt`, `.srt` and `.sh` files are public at `https://sansword.io/nccu_fhl_home_2015/<path>`.
- The repo is public: excluded files are still readable on github.com.
- Put private notes in `_notes/` (not published, still visible on GitHub) or in `CLAUDE.local.md` / anything listed in `.gitignore` (never pushed).

## Related

- Main site repo: `~/Source/github/sansword.github.io` (https://sansword.io). Its `projects.json` has an unlisted entry `nccu_fhl_home_2015` (category `civic`). When the page goes live, set `"listed": true` there and update its `desc`.
- Untouched originals: `~/Documents/old_laptop/personal/desktop/NCCUFHL_2015_03_22/` (includes the original 3-minute chunks); the full recording is also in iCloud Drive (`政大團契之家被賣說明會/`).
- This material used to live at `sansword.github.io/nccu_fhl/` (removed 2026-12-22).
