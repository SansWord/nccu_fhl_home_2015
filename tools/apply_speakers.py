#!/usr/bin/env python3
"""Fill in suggested speakers from a diarization file.

  python3 tools/apply_speakers.py DIAR.json STATE.review.json [--apply] [--port 8780]

Only unreviewed lines without a speaker are filled. Voices are named from lines that
already have a speaker; other voices become 聲音A, 聲音B, ... Without --apply, only reports.
"""
import argparse, bisect, collections, json, sys, urllib.error, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from review_transcript import Store

def overlaps(line, turns, starts, longest):
    c = collections.Counter()
    for s, e, k in turns[bisect.bisect_left(starts, line["start"] - longest):bisect.bisect_right(starts, line["end"])]:
        o = min(e, line["end"]) - max(s, line["start"])
        if o > 0:
            c[k] += o
    return c

def voice_of(line, c):
    """The line's voice, or None when it is mostly silence or shared between voices."""
    if not c:
        return None
    k, v = c.most_common(1)[0]
    total = sum(c.values())
    return k if v >= 0.7 * total and total >= 0.3 * (line["end"] - line["start"]) else None

def suggest(lines, turns):
    turns = sorted(turns); starts = [t[0] for t in turns]; longest = max((t[1] - t[0] for t in turns), default=0)
    ov = [overlaps(l, turns, starts, longest) for l in lines]
    voices = [voice_of(l, c) for l, c in zip(lines, ov)]
    votes = collections.defaultdict(collections.Counter)
    for l, c in zip(lines, ov):
        if l["speaker"] and l["speaker"] != "(不確定)":
            for k, v in c.items():
                votes[k][l["speaker"]] += v
    names = {}
    for k, c in votes.items():
        n, v = c.most_common(1)[0]
        if v >= 10 and v >= 0.7 * sum(c.values()):
            names[k] = n
    talk = collections.Counter()
    for s, e, k in turns:
        talk[k] += e - s
    i = 0
    for k, _ in talk.most_common():
        if k not in names:
            names[k] = "聲音" + (chr(65 + i) if i < 26 else str(i + 1)); i += 1
    new = [{**l, "speaker": names[v]} if v and not l["speaker"] and l["status"] == "unreviewed" else l for l, v in zip(lines, voices)]
    return new, names, talk, votes

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("diar"); ap.add_argument("state"); ap.add_argument("--apply", action="store_true"); ap.add_argument("--port", type=int, default=8780)
    a = ap.parse_args(); url = f"http://127.0.0.1:{a.port}"
    try:
        d = json.load(urllib.request.urlopen(url + "/data", timeout=5)); live = True
    except urllib.error.URLError:
        d = json.loads(Path(a.state).read_text(encoding="utf-8")); live = False
    new, names, talk, votes = suggest(d["lines"], json.load(open(a.diar))["exclusive"])
    count = collections.Counter(l["speaker"] for l in new)
    for k, t in talk.most_common():
        print(f"{k} -> {names[k]}: {t / 60:.1f} min, {count[names[k]]} lines; known-line evidence (s): {({n: round(v) for n, v in votes[k].most_common(4)})}")
    print(f"filled {sum(x is not y for x, y in zip(new, d['lines']))}; still without speaker {count['']}; server running: {live}")
    if a.apply:
        used = [n for n in dict.fromkeys(names.values()) if count[n] and n not in d["speakers"]]
        speakers = d["speakers"] + used
        if live:
            req = urllib.request.Request(url + "/save", json.dumps({"rev": d["rev"], "lines": new, "speakers": speakers}).encode(), {"X-Review": "1"})
            urllib.request.urlopen(req, timeout=10).read()
        else:
            Store(a.state).save(d["rev"], new, speakers)
        print("applied")

if __name__ == "__main__":
    main()
