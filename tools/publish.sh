#!/bin/bash
# Publish your saved review: rebuild listen/transcript.json from the draft in _work/,
# show what changed, then commit and push only that and draft.json.
#
#   tools/publish.sh          show changes, ask, then publish
#   tools/publish.sh --check  only show changes
#   tools/publish.sh --yes    publish without asking
#
# Reviewed, speaker-OK, in-progress and unsure lines form the transcript (transcript.json). Unreviewed
# lines go to draft.json; the page marks them 未校對 and shows them only around the current playback time.
# Works whether or not the review tool is open.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
OUT=listen/transcript.json
DRAFT=listen/draft.json
SITE=https://sansword.io/nccu_fhl_home_2015/listen
MODE=${1:-ask}
case "$MODE" in ask|--check|--yes) ;; *) echo "Usage: tools/publish.sh [--check | --yes]"; exit 2;; esac

TMP=$(mktemp -d); NEW=$TMP/transcript.json; trap 'rm -rf "$TMP"' EXIT
git fetch -q origin main
[ "$(git branch --show-current)" = main ] || { echo "Switch to the main branch first."; exit 1; }
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || {
  echo "Your local main and GitHub's main differ, so nothing was published."
  echo "Run 'git status' to see whether you need to push or pull first."; exit 1; }

curl -s --max-time 2 http://127.0.0.1:8780/ping >/dev/null ||
  echo "Note: the review tool isn't running. Edits in an open review page aren't on disk until you run tools/review.sh."

# Compare the saved review with what is on GitHub now
CHANGED=0
python3 - "$NEW" "$OUT" "$DRAFT" <<'PY' || CHANGED=$?
import json, os, subprocess, sys, time
sys.path.insert(0, "tools")
from review_transcript import Store
new, out, draft = sys.argv[1:]
state = "_work/review/full.review.json"
Store(state).publish(new)
print("Saved review: last written to disk at", time.strftime("%H:%M:%S on %Y-%m-%d", time.localtime(os.path.getmtime(state))))
def live(path):
    r = subprocess.run(["git", "show", "origin/main:" + path], capture_output=True, text=True, encoding="utf-8")
    return json.loads(r.stdout)["lines"] if r.returncode == 0 else []
A, DA = live(out), live(draft)
DB = json.load(open(new.replace("transcript.json", "draft.json"), encoding="utf-8"))["lines"]
B = json.load(open(new, encoding="utf-8"))["lines"]
key = lambda l: (l["start"], l["end"])
a, b = {key(l): l for l in A}, {key(l): l for l in B}
hms = lambda t: f"{int(t // 3600)}:{int(t // 60 % 60):02}:{int(t % 60):02}"
name = {"inprogress": " [in progress]", "unsure": " [unsure]", "speaker": " [speaker OK, text not checked]"}
show = lambda l: f"{hms(l['start'])} {l['speaker'] or '(no name)'}: {l['text']}{name.get(l.get('status'), '')}"
added = [b[k] for k in b if k not in a]
gone = [a[k] for k in a if k not in b]
edited = [(a[k], b[k]) for k in b if k in a and a[k] != b[k]]
def section(title, rows):
    if rows:
        print(f"\n{title}: {len(rows)}")
        print("\n".join("  " + r for r in rows[:15]))
        if len(rows) > 15:
            print(f"  ... and {len(rows) - 15} more")
section("New lines", [show(l) for l in added])
section("Changed lines", [f"{show(x)}\n    -> {show(y)}" for x, y in edited])
section("Lines REMOVED from the public page", [show(l) for l in gone])
open_n = sum("status" in l for l in B)
print(f"\nPublic transcript after this: {len(B)} lines ({len(B) - open_n} reviewed, {open_n} speaker OK, in progress or unsure).")
old = {json.dumps(l, sort_keys=True) for l in DA}
DB = [json.dumps(l, sort_keys=True) for l in DB]; DA = [json.dumps(l, sort_keys=True) for l in DA]
print(f"Unreviewed automatic text, shown only around the playback time: {len(DB)} lines" + (f", {sum(l not in old for l in DB)} new or changed." if DA != DB else "."))
sys.exit(10 if A != B or DA != DB else 0)
PY
case $CHANGED in
  0) echo "Already up to date, nothing to publish."; exit 0;;
  10) ;;
  *) echo "Could not read the saved review, so nothing was published."; exit 1;;
esac
[ "$MODE" = --check ] && exit 0
if [ "$MODE" = ask ]; then
  read -r -p "Publish this to the public site? [y/N] " a
  [[ "$a" =~ ^[Yy] ]] || { echo "Not published."; exit 0; }
fi

cat "$NEW" > "$OUT"
cat "$TMP/draft.json" > "$DRAFT"
git add -- "$OUT" "$DRAFT"
git commit -q -m "Update published transcript" -- "$OUT" "$DRAFT"
git push -q origin main || { echo "Committed on this Mac, but the push failed. Try: git push origin main"; exit 1; }
echo "Pushed. Waiting for the site to update..."
for _ in $(seq 36); do
  if curl -fsS -m 10 "$SITE/transcript.json?v=$(date +%s)" 2>/dev/null | cmp -s - "$OUT" &&
     curl -fsS -m 10 "$SITE/draft.json?v=$(date +%s)" 2>/dev/null | cmp -s - "$DRAFT"; then echo "Live: $SITE/"; exit 0; fi
  sleep 5
done
echo "Pushed, but the site hasn't updated yet. Check: https://github.com/SansWord/nccu_fhl_home_2015/actions"
