#!/usr/bin/env python3
"""Review a generated transcript against its audio, in the browser, locally.

  python3 tools/review_transcript.py AUDIO TRANSCRIPT [--state FILE] [--port 8780] [--no-open]

TRANSCRIPT is Whisper JSON ({"segments": [...]}) or .srt, and is never modified.
Edits autosave to the state file (default: TRANSCRIPT with .review.json), which is
reopened on the next run. The page also keeps unsaved edits in the browser until they are
on disk, so they survive a stopped server or a closed tab. Export writes .txt and .srt next to the state file.

--publish-to FILE keeps FILE up to date on every save with all lines except unreviewed ones, and
draft.json beside it with the unreviewed ones. Both are tracked by git, so
`git status` shows them as modified whenever the review has something unpublished.
--share-url URL adds a Copy link button, which makes URL?t=START-END links.
"""
import argparse, fcntl, hashlib, json, mimetypes, os, re, shutil, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SPEAKERS = ["黃文楷", "沈正", "傅豐玲", "郭紹箕", "郭明璋", "張忠本", "劉徵茂", "(不確定)"]
STATUSES = {"unreviewed", "inprogress", "speaker", "reviewed", "unsure"}  # speaker: name confirmed, text not checked
LOW = 0.5
TAG = re.compile(r"\(([^\s()：]{1,12})：\)|\(([^\s()：]{1,12}) (?=overlap)")


# ---------- import ----------
def parse_time(s):
    h, m, r = s.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(r)


def parse_srt(text):
    """Cues -> segments. A '(名字：)' tag sets the speaker from there on."""
    out, who = [], ""
    for block in re.split(r"\n\s*\n", text.lstrip("\ufeff").replace("\r\n", "\n").strip()):
        rows = block.split("\n")
        i = next((k for k, r in enumerate(rows) if "-->" in r), None)
        if i is None:
            continue
        a, b = (parse_time(x) for x in rows[i].split("-->"))
        body = " ".join(r.strip() for r in rows[i + 1:]).strip()
        parts, pos = [], 0
        for m in TAG.finditer(body):
            if body[pos:m.start()].strip():
                parts.append((who, body[pos:m.start()].strip()))
            if m[1]:
                who, pos = m[1], m.end()
            else:  # "(名字 overlap，聽不清楚)": a one-off interjection
                end = body.find(")", m.end()) + 1 or len(body)
                parts.append((m[2], "(" + body[m.end():end]))
                pos = end
        if body[pos:].strip():
            parts.append((who, body[pos:].strip()))
        n = len(parts)
        for k, (w, t) in enumerate(parts):
            out.append({"start": a + (b - a) * k / n, "end": a + (b - a) * (k + 1) / n, "text": t, "speaker": w})
    return out


def load_segments(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    return parse_srt(text) if str(path).lower().endswith(".srt") else json.loads(text)["segments"]


def new_state(audio, transcript):
    lines = []
    for s in load_segments(transcript):
        text = s["text"].strip()
        if not text:
            continue
        low = [w["word"].strip() for w in s.get("words", []) if w.get("probability", 1) < LOW and w["word"].strip()]
        lines.append({"id": len(lines) + 1, "start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2),
                      "text": text, "orig": text, "speaker": s.get("speaker", ""), "status": "unreviewed", "low": low})
    if not lines:
        raise SystemExit(f"No transcript lines found in {transcript}")
    speakers = SPEAKERS + sorted({l["speaker"] for l in lines} - set(SPEAKERS) - {""})
    return {"version": 1, "rev": 0, "audio": Path(audio).name, "transcript": Path(transcript).name,
            "speakers": speakers, "lines": lines}


# ---------- export ----------
def to_txt(lines):
    out, prev = [], None
    for l in lines:
        who = l["speaker"] or "(未標示)"
        if who != prev:
            out.append(("" if prev is None else "\n") + who + "：")
            prev = who
        out.append("\t" + l["text"])
    return "\n".join(out) + "\n"


def srt_time(sec):
    return f"{sec // 3600:02}:{sec // 60 % 60:02}:{sec % 60:02},000"


def to_srt(lines):
    out, prev = [], None
    for i, l in enumerate(lines, 1):
        a = int(l["start"] + 0.5)
        b = max(a + 1, int(l["end"] + 0.5))
        tag = ""
        if l["speaker"] != prev:
            tag = f"({l['speaker'] or '未標示'}：) "
            prev = l["speaker"]
        out.append(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{tag}{l['text']}\n")
    return "\n".join(out)


def public_name(speaker):
    """Placeholder voices (聲音A) are not names, so they are published as unnamed."""
    return "" if re.fullmatch(r"聲音[A-Z0-9]+", speaker) else speaker


def official(lines):
    """Every line the owner has worked on, without draft fields. Lines that are not reviewed keep
    their status, so the public page can mark them."""
    return {"version": 1, "lines": [
        {"start": l["start"], "end": l["end"], "speaker": public_name(l["speaker"]), "text": l["text"],
         **({} if l["status"] == "reviewed" else {"status": l["status"]})}
        for l in lines if l["status"] != "unreviewed" and l["text"]]}


def unreviewed(lines):
    """Text and speakers nobody has checked. The public page marks both as 未校對."""
    return {"version": 1, "lines": [{"start": l["start"], "end": l["end"], "speaker": public_name(l["speaker"]), "text": l["text"]}
                                    for l in lines if l["status"] == "unreviewed" and l["text"]]}


def write_lines(path, data):
    rows = ",\n".join(json.dumps(l, ensure_ascii=False) for l in data["lines"])
    text = '{"version": 1, "lines": [\n' + rows + "\n]}\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ---------- storage ----------
class Conflict(Exception):
    pass


class Store:
    def __init__(self, path, audio=None, transcript=None, publish_to=None):
        self.publish_to = publish_to
        self.path, self.lock, self.last_backup = Path(path), threading.Lock(), 0
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(new_state(audio, transcript))
        self.state = json.loads(self.path.read_text(encoding="utf-8"))
        for l in self.state["lines"]:  # edited but not approved
            if l["status"] == "unreviewed" and l["text"] != l["orig"]:
                l["status"] = "inprogress"

    def _write(self, state):
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _backup(self):
        if time.time() - self.last_backup >= 600:
            d = self.path.parent / "history"
            d.mkdir(exist_ok=True)
            shutil.copy2(self.path, d / f"{self.path.stem}-{time.strftime('%Y%m%d-%H%M%S')}.json")
            self.last_backup = time.time()

    def save(self, rev, lines, speakers):
        validate(lines, speakers)
        with self.lock:
            if rev != self.state["rev"]:
                raise Conflict
            self._backup()
            new = {**self.state, "rev": rev + 1, "lines": lines, "speakers": speakers}
            self._write(new)
            self.state = new
        self.refresh_public()
        return new["rev"]

    def refresh_public(self):
        """The review itself is already safe on disk, so a problem here must not fail the save."""
        if self.publish_to:
            try:
                self.publish(self.publish_to)
            except OSError as e:
                print(f"Could not update {self.publish_to}: {e}", file=sys.stderr, flush=True)

    def rescue(self, data):
        """Keep edits that could not be merged cleanly, for a person to look at."""
        p = self.path.parent / f"rescued-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000000:06}.json"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"file": str(p)}

    def publish(self, target):
        with self.lock:
            data, rest = official(self.state["lines"]), unreviewed(self.state["lines"])
            target = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            write_lines(target, data)
            write_lines(target.with_name("draft.json"), rest)
        return {"lines": len(data["lines"]), "open": sum("status" in l for l in data["lines"]), "file": str(target)}

    def export(self):
        with self.lock:
            lines = self.state["lines"]
            open_n = sum(l["status"] != "reviewed" or not l["speaker"] for l in lines)
            base = re.sub(r"\.review$", "", self.path.stem) + (".draft" if open_n else ".final")
            files = []
            for ext, text in ((".txt", to_txt(lines)), (".srt", to_srt(lines))):
                p = self.path.parent / (base + ext)
                p.write_text(text, encoding="utf-8")
                files.append(str(p.resolve()))
            return {"files": files, "open": open_n}


def validate(lines, speakers):
    if not isinstance(lines, list) or not isinstance(speakers, list) or not all(isinstance(s, str) for s in speakers):
        raise ValueError("bad payload")
    ids = set()
    for l in lines:
        if l["status"] not in STATUSES or not isinstance(l["text"], str) or not isinstance(l["speaker"], str):
            raise ValueError("bad line")
        if not (isinstance(l["start"], (int, float)) and isinstance(l["end"], (int, float)) and 0 <= l["start"] <= l["end"]):
            raise ValueError("bad time")
        ids.add(l["id"])
    if len(ids) != len(lines):
        raise ValueError("duplicate ids")


# ---------- server ----------
def parse_range(header, size):
    """-> (start, end) inclusive, None for no usable header, or False when unsatisfiable."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not m or not (m[1] or m[2]):
        return None
    if m[1]:
        a, b = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
    else:
        a, b = max(0, size - int(m[2])), size - 1
    return (a, b) if a <= b else False


def make_handler(store, audio, share_url=None):
    key = hashlib.sha256(str(store.path.resolve()).encode()).hexdigest()[:12]
    app = hashlib.sha256(PAGE.encode()).hexdigest()[:12]

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=()):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), *extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _allowed(self):
            # Only this machine's own page: blocks DNS rebinding and other sites.
            port = self.server.server_address[1]
            ok = self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
            # The page itself holds no transcript data, so a link may open it.
            link = self.command == "GET" and self.path == "/" and self.headers.get("Sec-Fetch-Dest") == "document"
            return ok and (link or self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))

        def do_GET(self):
            if not self._allowed():
                return self._send(403, {"error": "forbidden"})
            if self.path == "/":
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if self.path == "/data":
                return self._send(200, {**store.state, "key": key, "app": app, "share": share_url})
            if self.path == "/ping":
                return self._send(200, {"rev": store.state["rev"], "key": key, "app": app})
            if self.path == "/audio":
                return self._audio()
            self._send(404, {"error": "not found"})

        def _audio(self):
            size = os.path.getsize(audio)
            r = parse_range(self.headers.get("Range"), size)
            if r is False:
                return self._send(416, extra=[("Content-Range", f"bytes */{size}")])
            a, b = r or (0, size - 1)
            self.send_response(206 if r else 200)
            ctype = "audio/mp4" if str(audio).endswith(".m4a") else mimetypes.guess_type(str(audio))[0] or "application/octet-stream"
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(b - a + 1))
            if r:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.end_headers()
            try:
                with open(audio, "rb") as f:
                    f.seek(a)
                    left = b - a + 1
                    while left and (chunk := f.read(min(262144, left))):
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if not self._allowed() or self.headers.get("X-Review") != "1":
                return self._send(403, {"error": "forbidden"})
            try:
                if self.path == "/save":
                    d = json.loads(body)
                    return self._send(200, {"rev": store.save(d["rev"], d["lines"], d["speakers"])})
                if self.path == "/rescue":
                    return self._send(200, store.rescue(json.loads(body)))
                if self.path == "/export":
                    return self._send(200, store.export())
            except Conflict:
                return self._send(409, {"error": "changed elsewhere"})
            except (ValueError, KeyError, TypeError) as e:
                return self._send(400, {"error": str(e)})
            except OSError as e:
                return self._send(500, {"error": str(e)})
            self._send(404, {"error": "not found"})
    return H


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Transcript review</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{color-scheme:light dark;--bg:light-dark(#f7f7f5,#191a1c);--panel:light-dark(#fff,#232528);--ink:light-dark(#1d1f22,#e8e8e6);
--mute:light-dark(#63676d,#a0a4aa);--line:light-dark(#dcdcd8,#3a3d41);--sel:light-dark(#e3edfb,#263650);--acc:light-dark(#1f5fbf,#83b1f5);
--ok:light-dark(#1f7a46,#6cc592);--warn:light-dark(#a05a00,#e9ad55);--bad:light-dark(#b3261e,#f2938c)}
*{box-sizing:border-box}body{margin:0;height:100vh;display:grid;grid-template:auto 1fr/1fr 270px;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,"PingFang TC",sans-serif}
header{grid-column:1/3;background:var(--panel);border-bottom:1px solid var(--line);padding:10px 16px;display:grid;gap:8px}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}audio{flex:1;min-width:280px;height:36px}
button,select,input{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:3px 10px}
button{cursor:pointer}button:hover{border-color:var(--acc)}:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
#warn{background:light-dark(#b3261e,#8c1d18);color:#fff;border-radius:6px;padding:8px 12px;font-weight:600}#warn[hidden]{display:none}#warn.info{background:light-dark(#1f5fbf,#24508f)}#warn button{margin-left:10px;color:light-dark(#1d1f22,#e8e8e6)}
progress{width:160px;accent-color:var(--ok)}#save{margin-left:auto;color:var(--mute)}#save.err{color:var(--bad);font-weight:600}
#list{overflow:auto;padding:8px 16px 50vh;position:relative}
.row{display:grid;grid-template-columns:74px 92px 1fr 104px;gap:10px;align-items:start;padding:5px 8px;border-radius:6px;border-left:3px solid transparent;content-visibility:auto;contain-intrinsic-size:auto 36px}
.row.reviewed{background:light-dark(#e3f3e6,#1d3527)}.row.spk{background:light-dark(#fff3c4,#3b3315)}.row.sel{background:var(--sel)}.row.cur{border-left-color:var(--acc)}.row.playing .t{color:var(--acc);font-weight:600}.row.playing .txt{text-decoration:underline;text-decoration-color:var(--acc);text-decoration-thickness:2px;text-underline-offset:5px}
.t{font-variant-numeric:tabular-nums;color:var(--mute);border:0;background:none;padding:2px 0;text-align:left}
.who{font-size:14px;padding-top:1px}.who.none{color:var(--warn)}.txt{font-size:17px;white-space:pre-wrap;overflow-wrap:anywhere}
textarea{font:inherit;font-size:17px;width:100%;color:inherit;background:var(--panel);border:1px solid var(--acc);border-radius:4px;padding:2px 6px;resize:none;field-sizing:content;min-height:34px}
.hint{font-size:13px;color:var(--mute)}.hint b{color:var(--warn);font-weight:600}
.st{font-size:13px;padding:1px 6px;color:var(--mute)}.st.reviewed{color:var(--ok)}.st.unsure{color:var(--warn)}.st.inprogress{color:var(--acc)}.st.speaker{color:var(--ink)}.row.spk .who::after{content:" ✓";color:var(--ok)}
aside{border-left:1px solid var(--line);background:var(--panel);padding:12px 14px;overflow:auto}h2{font-size:14px;margin:14px 0 6px}h2:first-child{margin-top:0}
.sp{display:grid;grid-template-columns:1fr auto;gap:4px;margin-bottom:4px}.sp>button:first-child{text-align:left}.sp small{color:var(--mute);float:right}
kbd{font:12px ui-monospace,monospace;border:1px solid var(--line);border-radius:4px;padding:0 5px}dl{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;margin:0;font-size:13px}dd{margin:0}
.tm{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px;font-size:13px}.tm input{width:100%;padding:3px 6px;font-variant-numeric:tabular-nums}.acts{display:flex;flex-wrap:wrap;gap:5px}.acts button{font-size:13px;padding:2px 8px}#msg{font-size:13px;overflow-wrap:anywhere}#msg:not(:empty){position:sticky;bottom:-12px;background:var(--panel);border-top:1px solid var(--line);margin:8px -14px;padding:8px 14px}#empty{color:var(--mute);padding:20px}
</style></head><body>
<header><div id="warn" role="alert" hidden></div><div class="bar"><audio id="au" src="/audio" controls preload="metadata"></audio>
<label>Speed <select id="rate"><option>0.5<option>0.75<option selected>1<option>1.25<option>1.5<option>2</select></label>
<label title="Play on without pausing after each line"><input type="checkbox" id="keep"> Keep playing (<kbd>C</kbd>)</label></div>
<div class="bar"><progress id="pg" value="0" max="1" aria-label="Lines reviewed"></progress><span id="cnt"></span>
<label>Show <select id="flt"><option value="all">All lines<option value="unreviewed">Unreviewed<option value="inprogress">In progress<option value="speaker">Speaker OK<option value="unsure">Unsure<option value="nospk">No speaker<option value="low">Low confidence</select></label>
<input id="q" type="search" placeholder="Search text or speaker" aria-label="Search">
<button id="nextun">Next unreviewed</button><button id="exp">Export</button><span id="save" role="status">Loading…</span></div></header>
<main id="list"></main>
<aside><h2>Speakers</h2><div id="sps"></div><button id="addsp">Add speaker</button>
<form id="spform" hidden><input id="spname" aria-label="Speaker name" style="width:100%;margin:6px 0"><button>Save</button> <button type="button" id="spcancel">Cancel</button></form>
<h2>Line</h2><div class="tm"><label>Start <input id="tstart" autocomplete="off" spellcheck="false"></label><label>End <input id="tend" autocomplete="off" spellcheck="false"></label></div><div class="acts"><button data-c="split">Split</button><button data-c="merge">Merge with next</button><button data-c="insert">Insert after</button><button data-c="setstart">Start = now</button><button data-c="setend">End = now</button><button data-c="restore">Restore draft text</button><button data-c="del">Delete</button><button data-c="undo">Undo</button><button data-c="link" id="lnk" hidden>Copy link</button></div>
<p id="msg" role="status"></p>
<h2>Keys</h2><dl>
<dt><kbd>Enter</kbd></dt><dd>Mark reviewed, go to next</dd><dt><kbd>S</kbd></dt><dd>Speaker is right, text not checked (yellow); go to next. Works on several selected lines</dd><dt><kbd>E</kbd></dt><dd>Edit text (<kbd>Esc</kbd> to leave)</dd>
<dt><kbd>1</kbd>–<kbd>9</kbd></dt><dd>Set speaker; <kbd>0</kbd> clears</dd><dt><kbd>P</kbd></dt><dd>Same speaker as line above</dd>
<dt><kbd>Space</kbd></dt><dd>Play / pause</dd><dt><kbd>C</kbd></dt><dd>Keep playing on / off</dd><dt><kbd>G</kbd></dt><dd>Select the line now playing</dd><dt><kbd>R</kbd></dt><dd>Replay line</dd><dt><kbd>←</kbd> <kbd>→</kbd></dt><dd>Back / forward 2 s</dd>
<dt><kbd>↑</kbd> <kbd>↓</kbd></dt><dd>Move; hold <kbd>Shift</kbd> to select several lines, then set their speaker</dd>
<dt><kbd>U</kbd></dt><dd>Mark unsure</dd><dt><kbd>X</kbd></dt><dd>Split at text cursor, or at playback position</dd><dt><kbd>M</kbd></dt><dd>Merge with next</dd><dt><kbd>I</kbd></dt><dd>Insert line after</dd>
<dt><kbd>T</kbd></dt><dd>Type the start / end time: <kbd>Enter</kbd> saves, <kbd>Esc</kbd> cancels, <kbd>↑</kbd> <kbd>↓</kbd> change it by 0.1 s</dd><dt><kbd>[</kbd> <kbd>]</kbd></dt><dd>Set line start / end to now</dd><dt><kbd>Delete</kbd></dt><dd>Delete line</dd><dt><kbd>L</kbd></dt><dd>Copy a public link to the selected lines</dd><dt><kbd>⌘Z</kbd></dt><dd>Undo</dd></dl>
<p class="hint">While typing, hold <kbd>Option</kbd> with any of these keys except Delete.</p></aside>
<script>
const $=i=>document.getElementById(i),au=$('au'),list=$('list');
let S,rev,sel=0,anchor=0,editing=false,undo=[],els=new Map(),base,skey,app,jkey,offline=false,saving=false,timer,playing=-1,share=null,stopAt=null,renaming=null,typed;
const LABEL={unreviewed:'Unreviewed',inprogress:'In progress',speaker:'Speaker OK',reviewed:'Reviewed',unsure:'Unsure'};
const fmt=s=>{s=Math.floor(s);return `${s/3600|0}:${String((s/60|0)%60).padStart(2,'0')}:${String(s%60).padStart(2,'0')}`};
const el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
// a line that isn't approved is in progress once its text differs from the draft
const pending=l=>({...l,status:l.text!==l.orig?'inprogress':'unreviewed'}),named=s=>!!s&&!/^(聲音[A-Z0-9]+|[(（]不確定[)）])$/.test(s),
 // Speaker OK only holds while the line has a real name
 settle=l=>l.status==='unreviewed'||l.status==='inprogress'||l.status==='speaker'&&!named(l.speaker)?pending(l):l;
const cur=()=>S.lines[sel],range=()=>[Math.min(sel,anchor),Math.max(sel,anchor)];
function match(l){const f=$('flt').value,q=$('q').value.trim();
 if(f==='nospk'?l.speaker:f==='low'?!l.low.length:f!=='all'&&l.status!==f)return false;return !q||l.text.includes(q)||l.speaker.includes(q)}
function say(t){$('msg').textContent=t}
function status(t,err){$('save').textContent=t;$('save').classList.toggle('err',!!err)}

function commit(lines,speakers=S.speakers){undo.push({lines:S.lines,speakers:S.speakers,sel});if(undo.length>300)undo.shift();S={...S,lines,speakers};changed()}
function changed(){journal();status('Saving…');clearTimeout(timer);timer=setTimeout(save,600);render()}
function patch(i,p){const a=S.lines.slice();a[i]={...a[i],...p};if('text' in p)a[i]=settle(a[i]);commit(a)}
// ---- keeping edits safe: browser storage first, then disk ----
// `base` is what the disk has. Unsaved work is the difference between base and S.
const FIELDS=['start','end','text','orig','speaker','status','low'],eq=(a,b)=>a===b||JSON.stringify(a)===JSON.stringify(b);
const dirty=()=>S.lines!==base.lines||S.speakers!==base.speakers;
function diff(from,to){const a=new Map(from.map(l=>[l.id,l])),set=[],del=[];
 for(const l of to){const b=a.get(l.id);if(b!==l&&!(b&&eq(b,l)))set.push({before:b||null,after:l});a.delete(l.id)}
 return{set,del:[...a.values()]}}
// Apply edits on top of newer lines, field by field. mine: whether these edits win a real clash.
function merge(lines,ch,mine){const m=new Map(lines.map(l=>[l.id,l]));let clash=0,next=Math.max(0,...lines.map(l=>l.id),...ch.set.map(c=>c.after.id))+1;
 for(const{before:b,after:a}of ch.set){const c=m.get(a.id);
  if(!c){m.set(a.id,a);continue}
  if(!b){if(!eq(c,a)){const id=next++;m.set(id,{...a,id})}continue}
  const n={...c};for(const f of FIELDS){if(eq(a[f],b[f])||eq(c[f],a[f]))continue;if(eq(c[f],b[f]))n[f]=a[f];else{clash++;if(mine)n[f]=a[f]}}
  if(!eq(n,c))m.set(a.id,n)}
 for(const b of ch.del){const c=m.get(b.id);if(!c)continue;if(eq(c,b))m.delete(b.id);else clash++}
 return{lines:[...m.values()].sort((x,y)=>x.start-y.start),clash}}
function mergeSpeakers(now,was,mine,lines){const out=now.filter(s=>!(was.includes(s)&&!mine.includes(s)));for(const s of[...mine.filter(s=>!was.includes(s)),...lines.map(l=>l.speaker)])if(s&&!out.includes(s))out.push(s);return out}
function journal(){if(!jkey)return false;try{if(!dirty()){localStorage.removeItem(jkey);return true}
  localStorage.setItem(jkey,JSON.stringify({at:Date.now(),changes:diff(base.lines,S.lines),was:base.speakers,speakers:S.speakers}));return true}
 catch{warn('This browser is not storing backups of your edits. Keep this tab open until it says saved to disk.');return false}}
const post=(u,d)=>fetch(u,{method:'POST',headers:{'X-Review':'1','Content-Type':'application/json'},body:JSON.stringify(d)});
let warning='';
function warn(t,info,button){const k=t+!!info;if(k===warning)return;warning=k;const w=$('warn');w.hidden=!t;w.classList.toggle('info',!!info);w.textContent=t;if(button){const b=el('button','',button[0]);b.onclick=button[1];w.append(b)}}
function setOffline(v){offline=v;if(v){const n=diff(base.lines,S.lines).set.length;status('Not saved to disk',1);
  warn(`Not connected to the review tool, so nothing is reaching the disk.${n?` ${n} changed line${n>1?'s are':' is'} kept in this browser.`:''} Run tools/review.sh in Terminal and leave this page open: it will save by itself.`)}
 else if(warning.startsWith('Not connected'))warn('')}
function saved(){status('Saved to disk '+new Date().toLocaleTimeString('en-GB'))}
async function save(){clearTimeout(timer);if(saving||!dirty())return;saving=true;const sent={lines:S.lines,speakers:S.speakers};let wait=0;
 try{const r=await post('/save',{rev,...sent});
  if(r.status===409)await sync();
  else if(!r.ok)throw Object.assign(Error((await r.json()).error),{server:true});
  else{rev=(await r.json()).rev;base=sent;journal()}
  setOffline(false);if(dirty())wait=200;else saved()
 }catch(e){wait=3000;if(e.server){status('Not saved to disk',1);warn(`The review tool could not save: ${e.message}. Your edits are kept in this browser.`)}else setOffline(true)}
 saving=false;if(wait)timer=setTimeout(save,wait)}
// The disk has something newer (another tab, or a restart): put this tab's edits on top of it
async function sync(){const r=await fetch('/data');if(!r.ok)throw Error('data');const d=await r.json();flush();
 const id=cur()?.id,ch=diff(base.lines,S.lines),was=base.speakers,m=merge(d.lines,ch,true),edited=dirty();
 if(m.clash)post('/rescue',{reason:'same lines edited in two tabs; this is the version that was replaced',lines:d.lines,speakers:d.speakers}).catch(()=>{});
 base={lines:d.lines,speakers:d.speakers};rev=d.rev;
 S=edited?{...S,lines:m.lines,speakers:mergeSpeakers(d.speakers,was,S.speakers,m.lines)}:{...S,lines:d.lines,speakers:d.speakers};
 if(edited&&!diff(base.lines,S.lines).set.length&&S.lines.length===base.lines.length)S.lines=base.lines;if(eq(S.speakers,base.speakers))S.speakers=base.speakers;
 undo=[];const at=S.lines.findIndex(l=>l.id===id);sel=anchor=at>=0?at:Math.min(sel,S.lines.length-1);playing=-1;journal();render();
 say(edited?'Merged with changes made in another tab.':'Updated with changes made in another tab.')}
// Edits left behind by a tab that closed or crashed before they reached the disk
async function recover(){let held=[];try{held=(await navigator.locks.query()).held.map(l=>l.name)}catch{}
 for(const k of Object.keys(localStorage).filter(k=>k.startsWith(`review:${skey}:`)&&k!==jkey&&!held.includes(k))){let j;try{j=JSON.parse(localStorage.getItem(k))}catch{continue}
  if(!j)continue;flush();const m=merge(S.lines,j.changes,false);let kept=true;
  if(m.clash)try{kept=(await post('/rescue',{reason:'recovered edits that clash with newer ones',...j})).ok}catch{kept=false}
  if(!kept)continue;const m2=merge(S.lines,j.changes,false),n=diff(S.lines,m2.lines),count=n.set.length+n.del.length,sp=mergeSpeakers(S.speakers,j.was,j.speakers,m2.lines);
  if(count||!eq(sp,S.speakers))commit(count?m2.lines:S.lines,eq(sp,S.speakers)?S.speakers:sp);
  if(!dirty()||journal())localStorage.removeItem(k);
  if(count)say(`Recovered ${count} edited line${count>1?'s':''} that had not reached the disk.`);if(m.clash)say(`Some recovered edits clash with newer ones. The newer ones were kept; the others are in _work/review/rescued-….json.`)}}
async function ping(){try{const c=new AbortController(),t=setTimeout(()=>c.abort(),3000),r=await fetch('/ping',{signal:c.signal});clearTimeout(t);if(!r.ok)throw 0;const p=await r.json();
  if(p.key!==skey){status('Not saved to disk',1);warn('This address now has a different review open, so nothing from this page is being saved. Your edits are kept in this browser.');return}
  const back=offline;setOffline(false);
  if(p.app!==app)warn('The review tool was updated.',true,['Reload this page',()=>{flush();save().then(()=>location.reload())}]);
  if(!saving){if(dirty())await save();else if(p.rev!==rev){saving=true;try{await sync()}finally{saving=false}if(dirty())save();else saved()}else if(back)saved()}
  await recover()}catch{setOffline(true)}}
async function heartbeat(){if(S)await ping();setTimeout(heartbeat,4000)}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&S)ping()});
addEventListener('beforeunload',e=>{flush();if(dirty())e.preventDefault()});addEventListener('pagehide',flush);

const norm=v=>v.replace(/\s*\n\s*/g,' ').trim();
function flush(){clearTimeout(typed);const t=editing&&list.querySelector('textarea');if(!t)return;const i=S.lines.findIndex(l=>l.id===+t.dataset.id),v=norm(t.value);if(i>=0&&v!==S.lines[i].text)patch(i,{text:v})}
function leave(){flush();if(editing){editing=false;render()}}

function build(l){let e=els.get(l.id);if(!e){e=el('div','row');e.dataset.id=l.id;els.set(l.id,e)}
 e.classList.toggle('reviewed',l.status==='reviewed');e.classList.toggle('spk',l.status==='speaker');
 const i=e._i,isCur=i===sel,ed=isCur&&editing;
 if(ed&&e._ed){e._line=l;const a=e.querySelector('textarea');if(norm(a.value)!==l.text)a.value=l.text;e.children[1].textContent=l.speaker||'No speaker';e.children[1].className='who'+(l.speaker?'':' none');stat(e.children[3],l);return e}
 e._line=l;e._cur=isCur;e._ed=ed;
 const t=el('button','t',fmt(l.start));t.title='Play this line; double-click to edit its time';t.tabIndex=-1;
 const w=el('div','who'+(l.speaker?'':' none'),l.speaker||'No speaker'),x=el('div','txt');
 if(ed){const a=el('textarea');a.rows=1;a.value=l.text;a.dataset.id=l.id;a.setAttribute('aria-label','Line text');x.append(a);
  a.oninput=ev=>{clearTimeout(typed);if(!ev.isComposing)typed=setTimeout(flush,1200)};a.addEventListener('compositionend',()=>{clearTimeout(typed);typed=setTimeout(flush,1200)})}
 else x.textContent=l.text||'(empty)';
 if(isCur&&(l.text!==l.orig||l.low.length)){const h=el('div','hint');if(l.low.length){h.append('Listen for: ',el('b','',l.low.join(' · ')),' ')}if(l.text!==l.orig)h.append('Draft: '+(l.orig||'(none)'));x.append(h)}
 const s=el('button','st');s.tabIndex=-1;stat(s,l);e.replaceChildren(t,w,x,s);return e}
function stat(s,l){s.className='st '+l.status;s.textContent=LABEL[l.status]}
function render(){const [a,b]=range(),out=[];
 S.lines.forEach((l,i)=>{let e=els.get(l.id);const isCur=i===sel;
  if(!e||e._line!==l||e._cur!==isCur||(isCur&&e._ed!==editing)){if(!e){e=el('div','row');e.dataset.id=l.id;els.set(l.id,e)}e._i=i;build(l)}
  e._i=i;e.classList.toggle('sel',i>=a&&i<=b);e.classList.toggle('cur',isCur);if(isCur||match(l))out.push(e)});
 let same=list.children.length===out.length;if(same)for(let i=0;i<out.length;i++)if(list.children[i]!==out[i]){same=false;break}
 if(!same){const ta=document.activeElement,keep=ta&&ta.tagName==='TEXTAREA',p=keep&&[ta.selectionStart,ta.selectionEnd],y=list.scrollTop;list.replaceChildren(...out);list.scrollTop=y;if(keep&&ta.isConnected){ta.focus({preventScroll:true});ta.setSelectionRange(...p)}}
 const n=S.lines.length,r=S.lines.filter(l=>l.status==='reviewed').length,ns=S.lines.filter(l=>!l.speaker).length,ip=S.lines.filter(l=>l.status==='inprogress').length,ok=S.lines.filter(l=>l.status==='speaker').length;
 $('pg').max=n;$('pg').value=r;$('cnt').textContent=`${r} of ${n} reviewed · ${ok} speaker OK · ${ip} in progress · ${ns} without speaker`;sideRender()}
function sideRender(){for(const[f,k]of[['tstart','start'],['tend','end']])if(document.activeElement!==$(f)&&cur())$(f).value=exact(cur()[k]);
 const c={};S.lines.forEach(l=>c[l.speaker]=(c[l.speaker]||0)+1);
 $('sps').replaceChildren(...S.speakers.map((s,i)=>{const d=el('div','sp'),b=el('button');if(i<9)b.append(el('kbd','',i+1),' ');b.append(s,el('small','',c[s]||0));b.onclick=()=>speaker(s);
  const r=el('button','','Rename');r.setAttribute('aria-label','Rename '+s);r.onclick=()=>openForm(s);d.append(b,r);return d}))}
function openForm(s){leave();renaming=s;$('spform').hidden=false;$('spname').value=s||'';$('spname').focus()}
$('addsp').onclick=()=>openForm(null);$('spcancel').onclick=()=>$('spform').hidden=true;
$('spform').onsubmit=e=>{e.preventDefault();const n=$('spname').value.replace(/[：:]/g,'').trim();if(!n)return;
 const has=S.speakers.includes(n);if(has&&!renaming){say(`${n} is already in the list.`);return}
 let m='';if(renaming&&n!==renaming){m=has?`Merged ${renaming} into ${n}. Undo separates them again.`:'';
  commit(S.lines.map(l=>l.speaker===renaming?settle({...l,speaker:n}):l),has?S.speakers.filter(s=>s!==renaming):S.speakers.map(s=>s===renaming?n:s))}
 else if(!renaming)commit(S.lines,[...S.speakers,n]);
 $('spform').hidden=true;$('spname').blur();say(m)};

function show(){const e=els.get(cur().id);if(e&&e.isConnected)e.scrollIntoView({block:'nearest'});if(editing){const t=e.querySelector('textarea');if(t&&document.activeElement!==t){t.focus({preventScroll:true});t.setSelectionRange(t.value.length,t.value.length)}}}
function go(i,{extend=false,play=false,cue=true}={}){flush();sel=Math.max(0,Math.min(S.lines.length-1,i));if(!extend)anchor=sel;render();show();if(play)playLine();else if(cue&&au.paused)au.currentTime=cur().start}
function step(d,from=sel){for(let i=from+d;i>=0&&i<S.lines.length;i+=d)if(match(S.lines[i]))return i;return -1}
function playLine(){const l=cur();au.currentTime=Math.max(0,l.start-.1);stopAt=$('keep').checked?null:l.end+.15;au.play()}
function toggle(){if(!au.paused)return au.pause();const l=cur(),t=au.currentTime;if($('keep').checked){stopAt=null;au.play()}else if(t>=l.start-.2&&t<l.end-.05){stopAt=l.end+.15;au.play()}else playLine()}
function speaker(s){flush();const [a,b]=range(),n=S.lines.slice();let k=0;for(let i=a;i<=b;i++)if((i===sel||match(n[i]))&&n[i].speaker!==s){n[i]=settle({...n[i],speaker:s});k++}if(k)commit(n);say(b>a?`Set speaker on ${k} lines.`:'');show()}
const uid=()=>Math.max(...S.lines.map(l=>l.id))+1,r2=x=>Math.round(x*100)/100;
const exact=s=>fmt(r2(s)+1e-6)+(r2(s)%1).toFixed(2).slice(1);
function parseTime(v){v=v.trim().replace(/：/g,':').replace(/．/g,'.');if(!/^([0-9]+:){0,2}[0-9]+([.][0-9]*)?$/.test(v))return null;
 const p=v.split(':').map(Number);return p.slice(1).some(x=>x>=60)?null:p.reduce((a,x)=>a*60+x,0)}
// Change one end of a line, keep the lines in time order, and always say what happened
function setTime(id,k,t){const i=S.lines.findIndex(l=>l.id===id),l=S.lines[i],name=k==='start'?'Start':'End';if(!l)return false;t=r2(t);
 if(t<0||au.duration&&t>au.duration){say('That time is outside the recording.');return false}
 if(k==='end'&&t<=l.start){say(`End must be after the start (${exact(l.start)}).`);return false}
 if(t===l[k]){say(`${name} is already ${exact(t)}.`);return true}
 const n={...l,[k]:t},pushed=k==='start'&&t>=l.end;if(pushed)n.end=r2(t+l.end-l.start);
 const a=S.lines.slice(),at=cur().id;a[i]=n;const ok=(x,y)=>!x||!y||x.start<=y.start,moved=!(ok(a[i-1],n)&&ok(n,a[i+1]));if(moved)a.sort((x,y)=>x.start-y.start);
 undo.push({lines:S.lines,speakers:S.speakers,sel});if(undo.length>300)undo.shift();S={...S,lines:a};sel=anchor=a.findIndex(x=>x.id===at);playing=-1;changed();
 if(k==='start'&&au.paused&&at===id)au.currentTime=t;
 say(`${name}: ${exact(l[k])} → ${exact(t)}.${pushed?` End moved too, to ${exact(n.end)}.`:''}${moved?' The line moved to its new place in the list.':''}`);show();return true}
for(const[f,k]of[['tstart','start'],['tend','end']]){const e=$(f);
 const put=()=>{const l=S.lines.find(l=>l.id===e._id);e.value=e._was=l?exact(l[k]):''};
 const apply=()=>{if(e.value===e._was)return;const t=parseTime(e.value);if(t===null)say('Type a time like 1:38:31.5 or 98:31.');else setTime(e._id,k,t);put()};
 e.onfocus=()=>{e._id=cur().id;put();e.select()};e.onblur=()=>{apply();sideRender()};
 e.onkeydown=v=>{if(v.isComposing)return;if(v.key==='Enter'){v.preventDefault();e.blur()}else if(v.key==='Escape'){v.preventDefault();e.value=e._was;e.blur()}
  else if(v.key==='ArrowUp'||v.key==='ArrowDown'){v.preventDefault();const t=parseTime(e.value);if(t!==null){setTime(e._id,k,t+(v.key==='ArrowUp'?.1:-.1));put()}}}}
const C={
 done(){flush();const n=step(1);patch(sel,{status:'reviewed'});if(n>=0)go(n,{play:!($('keep').checked&&!au.paused)});else say('No more lines in this view.')},
 // Confirm who is speaking without approving the text. Never lowers a reviewed line, or an unsure one inside a selection.
 speakerok(){flush();const [a,b]=range(),at=[];for(let i=a;i<=b;i++)if(i===sel||match(S.lines[i]))at.push(i);
  const todo=at.filter(i=>!['reviewed','speaker'].includes(S.lines[i].status)&&(a===b||S.lines[i].status!=='unsure')),bad=todo.find(i=>!named(S.lines[i].speaker));
  if(bad!==undefined)return say(`Set the speaker's name first (line at ${fmt(S.lines[bad].start)}).`);
  const n=step(1,b);if(todo.length){const l=S.lines.slice();for(const i of todo)l[i]={...l[i],status:'speaker'};commit(l)}
  if(n>=0)go(n,{play:!($('keep').checked&&!au.paused)});
  say([b>a?`Speaker confirmed on ${todo.length} of ${at.length} lines.`:!todo.length&&S.lines[a].status==='reviewed'?'That line is already reviewed.':'',n<0?'No more lines in this view.':''].filter(Boolean).join(' '))},
 unsure(){flush();patch(sel,{status:cur().status==='unsure'?pending(cur()).status:'unsure'})},
 same(){if(sel>0)speaker(S.lines[sel-1].speaker)},
 split(){const t=editing&&list.querySelector('textarea');let pos=t?t.selectionStart:null;if(t&&t.value!==t.value.trimStart())pos-=t.value.length-t.value.trimStart().length;flush();const l=cur(),d=l.end-l.start;
  let at;if(pos===null){at=au.currentTime;if(at<=l.start||at>=l.end)return say('Move playback inside this line first, or put the text cursor where you want the split.');pos=Math.round(l.text.length*(at-l.start)/d)}
  if(pos<=0||pos>=l.text.length)return say('Nothing to split at this position.');
  at=at??l.start+d*pos/l.text.length;at=r2(at);const a=S.lines.slice();
  a.splice(sel,1,pending({...l,end:at,text:l.text.slice(0,pos).trim()}),pending({...l,id:uid(),start:at,text:l.text.slice(pos).trim()}));commit(a);say('Split. Both lines need review again.');show()},
 merge(){flush();const l=cur(),m=S.lines[sel+1];if(!m)return;if(l.speaker&&m.speaker&&l.speaker!==m.speaker)return say('These lines have different speakers. Give them the same speaker first.');
  const a=S.lines.slice();const both=l.status==='speaker'&&m.status==='speaker';a.splice(sel,2,(both?x=>x:pending)({...l,end:Math.max(l.end,m.end),text:[l.text,m.text].filter(Boolean).join(' '),orig:l.orig===m.orig?l.orig:[l.orig,m.orig].filter(Boolean).join(' '),low:[...new Set([...l.low,...m.low])],speaker:l.speaker||m.speaker}));const was=editing;editing=false;anchor=sel;commit(a);editing=was;render();say('Merged. The line needs review again.');show()},
 insert(){flush();const l=cur(),n=S.lines[sel+1],a=S.lines.slice();a.splice(sel+1,0,{id:uid(),start:l.end,end:r2(Math.max(l.end+.5,Math.min(l.end+2,n?n.start:l.end+2))),text:'',orig:'',speaker:'',status:'unreviewed',low:[]});commit(a);editing=true;go(sel+1)},
 setstart(){flush();setTime(cur().id,'start',au.currentTime)},
 setend(){flush();setTime(cur().id,'end',au.currentTime)},
 time(){leave();$('tstart').focus()},
 restore(){editing=false;patch(sel,{text:cur().orig})},
 del(){if(S.lines.length<2)return;editing=false;const a=S.lines.slice();a.splice(sel,1);const at=Math.min(sel,a.length-1);undo.push({lines:S.lines,speakers:S.speakers,sel});S={...S,lines:a};sel=anchor=at;changed();say('Line deleted. Undo brings it back.');show()},
 undo(){flush();const u=undo.pop();if(!u)return say('Nothing to undo.');editing=false;S={...S,lines:u.lines,speakers:u.speakers};sel=anchor=Math.min(u.sel,S.lines.length-1);changed();show()},
 async link(){if(!share)return;const [a,b]=range(),u=`${share}?t=${fmt(S.lines[a].start)}-${fmt(Math.ceil(Math.max(...S.lines.slice(a,b+1).map(l=>l.end))))}`;say('Link: '+u);try{await navigator.clipboard.writeText(u);say('Link copied: '+u)}catch{}},
 keep(){$('keep').checked=!$('keep').checked;keepChanged()},
 here(){if(playing>=0){leave();go(playing,{cue:false})}},
 edit(){editing=true;anchor=sel;render();show()},replay:playLine,play:toggle,
 back(){au.currentTime=Math.max(0,au.currentTime-2)},fwd(){au.currentTime+=2}};
document.querySelectorAll('[data-c]').forEach(b=>{b.onmousedown=e=>e.preventDefault();b.onclick=()=>C[b.dataset.c]()});
// e.code, so shortcuts work whichever input method (e.g. Zhuyin) is active
const K={Enter:'done',KeyE:'edit',KeyP:'same',Space:'play',KeyR:'replay',ArrowLeft:'back',ArrowRight:'fwd',KeyU:'unsure',KeyS:'speakerok',KeyT:'time',KeyX:'split',KeyM:'merge',KeyI:'insert',KeyL:'link',KeyC:'keep',KeyG:'here',BracketLeft:'setstart',BracketRight:'setend'};
document.addEventListener('keydown',e=>{if(!S)return;const T=e.target,ta=T.tagName==='TEXTAREA';
 if(e.isComposing||(ta&&e.keyCode===229))return;
 if(!ta&&(T.tagName==='INPUT'&&T.type!=='checkbox'||T.tagName==='SELECT'))return;
 if((e.metaKey||e.ctrlKey)){if(e.code==='KeyZ'&&!e.shiftKey&&!ta){e.preventDefault();C.undo()}return}
 if(ta){if(e.code==='Escape'){e.preventDefault();leave();return}if(e.code!=='Enter'&&!e.altKey)return}
 else if((T.tagName==='BUTTON'||T.type==='checkbox')&&(e.code==='Enter'||e.code==='Space'))return;
 const d=/^(?:Digit|Numpad)(\d)$/.exec(e.code);
 if(d&&!e.shiftKey){e.preventDefault();const s=d[1]==='0'?'':S.speakers[d[1]-1];if(s!=null)speaker(s);return}
 if(e.code==='ArrowUp'||e.code==='ArrowDown'){e.preventDefault();const i=step(e.code==='ArrowUp'?-1:1);if(i>=0)go(i,{extend:e.shiftKey&&!ta});return}
 if(!ta&&(e.code==='Delete'||e.code==='Backspace')){e.preventDefault();if(!e.repeat)C.del();return}
 const c=K[e.code==='NumpadEnter'?'Enter':e.code];if(c){e.preventDefault();if(!e.repeat||c==='back'||c==='fwd')C[c]()}});
list.addEventListener('click',e=>{const r=e.target.closest('.row');if(!r||e.target.tagName==='TEXTAREA')return;const i=S.lines.findIndex(l=>l.id===+r.dataset.id);
 if(e.target.classList.contains('st')){flush();editing=false;go(i);patch(i,{status:cur().status==='reviewed'?pending(cur()).status:'reviewed'});return}
 if(i!==sel)leave();go(i,{extend:e.shiftKey,play:e.target.classList.contains('t')});if(document.activeElement.tagName==='BUTTON')document.activeElement.blur()});
list.addEventListener('mousedown',e=>{if(e.shiftKey&&e.target.tagName!=='TEXTAREA')e.preventDefault()});
list.addEventListener('dblclick',e=>{if(e.target.classList.contains('t')){au.pause();C.time();return}if(e.target.closest('.txt')&&e.target.tagName!=='TEXTAREA')C.edit()});
$('rate').onchange=e=>{au.playbackRate=+e.target.value;e.target.blur()};
function keepChanged(){const k=$('keep').checked;try{localStorage.keepPlaying=k?'1':''}catch{}stopAt=null;if(!k&&!au.paused&&playing>=0){stopAt=S.lines[playing].end+.15;if(!editing)go(playing,{cue:false})}say(k?'Keep playing is on. Enter approves the selected line; the audio carries on.':'Playback stops after each line.')}
$('keep').onchange=e=>{keepChanged();e.target.blur()};try{$('keep').checked=!!localStorage.keepPlaying}catch{}
$('flt').onchange=e=>{leave();e.target.blur();const i=match(cur())?sel:step(1,-1);if(i>=0)go(i);else{render();say('No lines match this view.')}};
$('q').oninput=()=>{leave();render()};$('q').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();e.stopPropagation();e.target.blur();const i=match(cur())?sel:step(1,-1);if(i>=0)go(i);else say('No lines match this search.')}};
$('nextun').onclick=e=>{e.target.blur();const n=S.lines.length;for(let k=1;k<=n;k++){const i=(sel+k)%n;if(S.lines[i].status==='unreviewed'){go(i);return}}say('No unreviewed lines left. Check In progress, Speaker OK and Unsure under Show.')};
async function settled(){flush();clearTimeout(timer);while(saving)await new Promise(r=>setTimeout(r,50));await save();return !dirty()}
$('exp').onclick=async e=>{e.target.blur();if(!await settled())return say('Export stopped because the latest changes are not saved.');
 try{const r=await(await fetch('/export',{method:'POST',headers:{'X-Review':'1'}})).json();if(r.error)throw Error(r.error);say(`Exported${r.open?` as a draft: ${r.open} lines still need review or a speaker`:''}. ${r.files.join('  ')}`)}catch(x){say('Export failed: '+x.message)}};
function tick(){if(!au.paused&&S){const t=au.currentTime;if(stopAt!==null&&t>=stopAt){au.pause();stopAt=null}
 let lo=0,hi=S.lines.length-1,i=-1;while(lo<=hi){const m=lo+hi>>1;if(S.lines[m].start<=t){i=m;lo=m+1}else hi=m-1}
 if(i!==playing){list.querySelector('.playing')?.classList.remove('playing');if(i>=0)els.get(S.lines[i].id)?.classList.add('playing');playing=i;if($('keep').checked&&!editing&&i>=0){const e=els.get(S.lines[i].id);if(e?.isConnected)e.scrollIntoView({block:'nearest'})}}}
 requestAnimationFrame(tick)}
fetch('/data').then(r=>r.json()).then(d=>{S={lines:d.lines,speakers:d.speakers};base={lines:d.lines,speakers:d.speakers};rev=d.rev;skey=d.key;app=d.app;jkey=`review:${skey}:${crypto.randomUUID()}`;try{navigator.locks.request(jkey,()=>new Promise(()=>{}))}catch{}share=d.share;$('lnk').hidden=!share;document.title='Review: '+d.audio;const i=S.lines.findIndex(l=>l.status==='unreviewed');sel=anchor=Math.max(0,i);render();show();
 const cue=()=>au.currentTime=cur().start;au.readyState?cue():au.addEventListener('loadedmetadata',cue,{once:true});saved();tick();recover();setTimeout(heartbeat,4000)}).catch(e=>status('Could not load the transcript: '+e.message,1));
</script></body></html>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audio")
    ap.add_argument("transcript")
    ap.add_argument("--state")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--publish-to")
    ap.add_argument("--share-url")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args(argv)
    for p in (a.audio, a.transcript):
        if not Path(p).is_file():
            sys.exit(f"File not found: {p}")
    state = Path(a.state) if a.state else Path(a.transcript).with_suffix(".review.json")
    if state.resolve() == Path(a.transcript).resolve():
        sys.exit("The state file must be different from the transcript.")
    # Two servers on one review file would overwrite each other's edits
    state.parent.mkdir(parents=True, exist_ok=True)
    lock = open(state.with_name(state.name + ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("This review is already open in another copy of the tool. Use that one, or stop it first.")
    store = Store(state, a.audio, a.transcript, a.publish_to)
    store.refresh_public()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(store, a.audio, a.share_url))
    except OSError:
        sys.exit(f"Port {a.port} is in use. The tool may already be open at http://127.0.0.1:{a.port}/ ; otherwise use --port.")
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Review tool: {url}\nEdits saved in: {state.resolve()}\nPress Ctrl+C to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
