import http.client, json, sys, tempfile, threading, unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import review_transcript as rt
from apply_speakers import suggest

SRT = ("\ufeff1\n00:00:01,000 --> 00:00:02,000\n(沈正：) 你好\n\n2\n00:00:02,000 --> 00:00:04,000\n謝謝 (黃文楷：) 是\n\n"
       "3\n00:00:04,000 --> 00:00:06,000\n(傅豐玲 overlap，聽不清楚)(郭紹箕：) 不是\n")

class Pure(unittest.TestCase):
    def test_srt_speakers(self):
        self.assertEqual([(s["speaker"], s["text"]) for s in rt.parse_srt(SRT)],
            [("沈正", "你好"), ("沈正", "謝謝"), ("黃文楷", "是"), ("傅豐玲", "(overlap，聽不清楚)"), ("郭紹箕", "不是")])
    def test_range(self):
        self.assertEqual(rt.parse_range("bytes=0-", 10), (0, 9))
        self.assertEqual(rt.parse_range("bytes=2-99", 10), (2, 9))
        self.assertEqual(rt.parse_range("bytes=-3", 10), (7, 9))
        self.assertIs(rt.parse_range("bytes=10-", 10), False)
        self.assertIsNone(rt.parse_range(None, 10))
    def test_export(self):
        L = [dict(start=3599.6, end=3599.9, text="甲", speaker="沈正"), dict(start=3601, end=3603, text="乙", speaker="沈正"), dict(start=3603, end=3604, text="丙", speaker="")]
        self.assertEqual(rt.to_txt(L), "沈正：\n\t甲\n\t乙\n\n(未標示)：\n\t丙\n")
        self.assertIn("1\n01:00:00,000 --> 01:00:01,000\n(沈正：) 甲\n\n2\n01:00:01,000 --> 01:00:03,000\n乙\n", rt.to_srt(L))

class Publish(unittest.TestCase):
    def test_skips_unreviewed_and_draft_fields(self):
        def L(text, who, st): return dict(id=1, start=1, end=2, text=text, orig="draft", low=["x"], speaker=who, status=st)
        with tempfile.TemporaryDirectory() as t:
            (Path(t)/"a.json").write_text('{"segments":[{"start":0,"end":1,"text":"x"}]}')
            st = rt.Store(Path(t)/"s.json", "a", Path(t)/"a.json"); out = Path(t)/"pub"/"transcript.json"
            self.assertEqual(st.publish(out)["lines"], 0); self.assertEqual(json.loads(out.read_text())["lines"], [])
            st.state["lines"] = [L("甲", "沈正", "reviewed"), L("乙", "沈正", "unreviewed"), L("丙", "沈正", "unsure"), L("丁", "聲音A", "reviewed"), L("", "沈正", "reviewed")]
            st.publish(out)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["lines"],
                [dict(start=1, end=2, speaker="沈正", text="甲"), dict(start=1, end=2, speaker="沈正", text="丙", status="unsure"), dict(start=1, end=2, speaker="", text="丁")])
            self.assertEqual(json.loads((out.parent/"draft.json").read_text(encoding="utf-8"))["lines"], [dict(start=1, end=2, speaker="沈正", text="乙")])

class PublicFiles(unittest.TestCase):
    def test_follow_every_save_and_never_block_it(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t); (t/"a.json").write_text('{"segments":[{"start":0,"end":1,"text":"x"}]}')
            st = rt.Store(t/"s.json", "a", t/"a.json", t/"pub"/"transcript.json"); st.refresh_public()
            read = lambda f: json.loads((t/"pub"/f).read_text(encoding="utf-8"))["lines"]
            self.assertEqual((len(read("transcript.json")), len(read("draft.json"))), (0, 1))
            st.save(0, [{**st.state["lines"][0], "status": "reviewed"}], [])
            self.assertEqual((len(read("transcript.json")), len(read("draft.json"))), (1, 0))
            before = (t/"pub"/"transcript.json").stat().st_mtime_ns
            st.save(1, st.state["lines"], ["甲"])
            self.assertEqual((t/"pub"/"transcript.json").stat().st_mtime_ns, before)
            (t/"file").write_text(""); st.publish_to = t/"file"/"transcript.json"
            self.assertEqual(st.save(2, st.state["lines"], []), 3)

class InProgress(unittest.TestCase):
    def test_edited_lines_become_in_progress(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"s.json"
            L = [dict(id=i, start=i, end=i+1, text=x, orig="a", low=[], speaker="", status=st) for i, (x, st) in enumerate([("a", "unreviewed"), ("b", "unreviewed"), ("b", "reviewed"), ("b", "unsure")])]
            p.write_text(json.dumps(dict(rev=3, speakers=[], lines=L)))
            st = rt.Store(p)
            self.assertEqual([l["status"] for l in st.state["lines"]], ["unreviewed", "inprogress", "reviewed", "unsure"])
            self.assertEqual(st.save(3, st.state["lines"], []), 4)
            r = st.publish(Path(t)/"pub.json")
            self.assertEqual((r["lines"], r["open"]), (3, 2))

class Speakers(unittest.TestCase):
    def test_only_fills_untouched_lines(self):
        def L(a, b, who="", st="unreviewed"): return dict(start=a, end=b, speaker=who, status=st)
        lines = [L(0, 20, "沈正"), L(20, 22), L(22, 24, "", "reviewed"), L(30, 32), L(32, 34, "郭明璋"), L(39, 41), L(50, 52)]
        turns = [[0, 25, "S0"], [30, 40, "S1"], [40, 45, "S0"]]
        new = suggest(lines, turns)[0]
        self.assertEqual([l["speaker"] for l in new], ["沈正", "沈正", "", "聲音A", "郭明璋", "", ""])

class Server(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); d = Path(self.t.name)
        (d/"a.m4a").write_bytes(bytes(range(100)))
        self.src = json.dumps({"segments": [{"start": 0, "end": 1, "text": " 一 ", "words": [{"word": "一", "probability": .2}]}, {"start": 1, "end": 2, "text": "二"}]})
        (d/"t.json").write_text(self.src); self.d = d
        self.store = rt.Store(d/"t.review.json", d/"a.m4a", d/"t.json")
        self.s = ThreadingHTTPServer(("127.0.0.1", 0), rt.make_handler(self.store, d/"a.m4a")); self.s.daemon_threads = True
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
    def tearDown(self):
        self.s.shutdown(); self.s.server_close(); self.t.cleanup()
    def req(self, m, p, body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.s.server_address[1], timeout=5)
        c.request(m, p, json.dumps(body) if body is not None else None, {k.replace("_", "-"): v for k, v in h.items()})
        r = c.getresponse(); b = r.read(); c.close(); return r.status, b
    def test_starts_unreviewed(self):
        L = json.loads(self.req("GET", "/data")[1])["lines"]
        self.assertEqual([(l["text"], l["status"], l["low"]) for l in L], [("一", "unreviewed", ["一"]), ("二", "unreviewed", [])])
    def test_save_conflict_reload_and_source_untouched(self):
        s = self.store.state; L = [dict(l) for l in s["lines"]]; L[0].update(text="改", speaker="沈正", status="reviewed")
        body = dict(rev=0, lines=L, speakers=s["speakers"])
        self.assertEqual(self.req("POST", "/save", body, X_Review="1")[0], 200)
        self.assertEqual(self.req("POST", "/save", body, X_Review="1")[0], 409)
        self.assertEqual(rt.Store(self.d/"t.review.json", self.d/"a.m4a", self.d/"t.json").state["lines"][0]["text"], "改")
        self.assertEqual((self.d/"t.json").read_text(), self.src)
        self.assertEqual(len(list((self.d/"history").iterdir())), 1)
    def test_speaker_confirmed_text_unchecked(self):
        L = [dict(l) for l in self.store.state["lines"]]; L[0].update(speaker="沈正", status="speaker")
        self.store.save(self.store.state["rev"], L, ["沈正"])
        self.assertEqual([(l["speaker"], l["status"]) for l in rt.official(self.store.state["lines"])["lines"]], [("沈正", "speaker")])
        self.assertNotIn(L[0]["text"], [l["text"] for l in rt.unreviewed(self.store.state["lines"])["lines"]])
    def test_rejects_bad_and_foreign(self):
        self.assertEqual(self.req("GET", "/data", Host="evil.example")[0], 403)
        self.assertEqual(self.req("GET", "/audio", Sec_Fetch_Site="cross-site")[0], 403)
        self.assertEqual(self.req("POST", "/export")[0], 403)
        link = dict(Sec_Fetch_Site="cross-site", Sec_Fetch_Dest="document")
        self.assertEqual(self.req("GET", "/", **link)[0], 200)
        self.assertEqual(self.req("GET", "/data", **link)[0], 403)
        self.assertEqual(self.req("POST", "/save", dict(rev=0, lines=[{}], speakers=[]), X_Review="1")[0], 400)
    def test_ping_and_rescue(self):
        p = json.loads(self.req("GET", "/ping")[1]); d = json.loads(self.req("GET", "/data")[1])
        self.assertEqual((p["rev"], p["key"], p["app"]), (0, d["key"], d["app"]))
        f = json.loads(self.req("POST", "/rescue", {"x": "甲"}, X_Review="1")[1])["file"]
        self.assertEqual(json.loads(Path(f).read_text(encoding="utf-8")), {"x": "甲"})
    def test_audio_range(self):
        self.assertEqual(self.req("GET", "/audio", Range="bytes=5-7"), (206, bytes([5, 6, 7])))
        self.assertEqual(self.req("GET", "/audio", Range="bytes=100-")[0], 416)
    def test_export_named_draft_until_done(self):
        r = json.loads(self.req("POST", "/export", X_Review="1")[1]); self.assertEqual(r["open"], 2); self.assertTrue(r["files"][0].endswith("t.draft.txt"))

if __name__ == "__main__":
    unittest.main()
