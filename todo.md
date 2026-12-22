# To do

## Later: AI-friendly transcript download

**Start when:** most of the transcript is reviewed. On 2026-12-22 it was 1,012 of 3,975 lines.

**Goal:** a Markdown file anyone can download and summarize with AI, which never falls behind the published transcript.

**Proposed design** (not yet approved):

- [ ] Generate `listen/transcript.md` during the GitHub Pages deploy (`.github/workflows/pages.yml`) from `listen/transcript.json` and `listen/draft.json`. Every publish then updates it, and there is no second copy in the repo to maintain.
  - The deploy leaves out `*.md`, so write the file into `_site/` after the copy step.
- [ ] Start the file with the publish date, how many lines are reviewed, the address of the latest version, and a warning about unchecked lines. Downloaded copies do go stale, so they need this.
- [ ] Show each speaker once per turn with a timecode, for example `## [1:38:32] 黃文楷`.
- [ ] Mark lines that are not fully reviewed: 未校對, 文字未校對, 校對中, 不確定.
- [ ] Add a download link to the listening page.

**Decide then:** include everything with unchecked lines marked, or reviewed lines only. AI tools may ignore the marks and attribute a wrong line to a real person.
