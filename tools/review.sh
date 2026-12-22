#!/bin/bash
# Start the transcript review tool. Ctrl+C stops it.
# Usage: tools/review.sh [extra options, e.g. --port 8790]
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

URL=http://127.0.0.1:8780/
if [ $# -eq 0 ] && curl -s --max-time 2 "$URL" | grep -q '<title>Transcript review</title>'; then
  echo "Already running: $URL"
  [ -n "${NO_OPEN:-}" ] || open "$URL"
  exit 0
fi

exec python3 tools/review_transcript.py raw_audio_files/total.m4a _work/full/draft.json \
  --state _work/review/full.review.json --publish-to listen/transcript.json \
  --share-url https://sansword.io/nccu_fhl_home_2015/listen/ "$@"
