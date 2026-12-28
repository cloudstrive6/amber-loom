"""Whole runs with stand-ins for Claude, the platforms and the slow tools. No network, no keys.
Run: python -m unittest discover -s studio/tests"""
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import kitlib as K  # noqa: E402
import agent  # noqa: E402
import book  # noqa: E402
import box  # noqa: E402
import checks as C  # noqa: E402
import pipe  # noqa: E402
import store as S  # noqa: E402

PNG = None


def frame():
    global PNG
    if PNG is None:
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (1080, 1920), "navy").save(b, "PNG")
        PNG = b.getvalue()
    return PNG


def fake_master(folder, k, name, script, film, look):
    (folder / f"{name}.mp4").write_bytes(b"film 1080 " + os.urandom(8))
    (folder / f"{name}_yt1440.mp4").write_bytes(b"film 1440 " + os.urandom(8))
    a, b = S.sha256(folder / f"{name}.mp4"), S.sha256(folder / f"{name}_yt1440.mp4")
    pipe.wj(folder / "gates.json", {"file": "x", "sha256": a, "errors": []})
    from PIL import Image
    look.mkdir()
    for n in ("whole00.jpg", "fast00.jpg", "pops00.jpg"):
        Image.new("RGB", (90, 160)).save(look / n)
    pipe.wj(look / "index.json", {"whole": [{"file": "whole00.jpg", "frames": [1, 99], "count": 9}], "fast": [{"file": "fast00.jpg", "frames": [5, 9], "count": 5}], "pops": [{"file": "pops00.jpg", "frames": [12, 40], "count": 6}]})
    return {"duration": 27.4, "sound": {"lufs": -14}, "sha256": a, "sha256_yt": b, "transcript": [], "pops": K.POPS}, []


class FakePlatforms:
    """Remembers what each platform holds. lose = names of calls whose answer gets lost after they worked."""
    world = None

    def __init__(self):
        self.w = FakePlatforms.world

    @staticmethod
    def fresh(**kw):
        FakePlatforms.world = {"yt": [], "fb": {}, "releases": {}, "lose": set(), "name": "Test Harbour", "calls": [], "fb_times": [], **kw}
        return FakePlatforms.world

    def _lost(self, n):
        self.w["calls"].append(n)
        if n in self.w["lose"]:
            self.w["lose"].discard(n)
            raise ConnectionError("the answer was lost")

    def channel_name(self):
        return self.w["name"]

    def page_name(self):
        return "Test Harbour"

    def uploads(self):
        return [dict(v) for v in self.w["yt"]]

    def yt_insert(self, file, copy, at, cfg):
        v = {"id": f"vid{len(self.w['yt'])}", "title": copy["title"], "uploaded": book.now().replace(microsecond=0), "publish_at": at}
        self.w["yt"].insert(0, v)
        for other in self.w.pop("race", []):
            self.w["yt"].append({"id": "other", "title": "Another", "uploaded": book.now(), "publish_at": at})
        self._lost("yt_insert")
        return v["id"]

    def yt_set(self, vid, at):
        next(v for v in self.w["yt"] if v["id"] == vid)["publish_at"] = at
        self._lost("yt_set")

    def yt_status(self, vid):
        v = next(v for v in self.w["yt"] if v["id"] == vid)
        return {"privacyStatus": "private", "publishAt": book.stamp(v["publish_at"]), "madeForKids": self.w.get("kids", False), "selfDeclaredMadeForKids": False}

    def fb_scheduled(self):
        return self.w["fb_times"]

    def fb_start(self):
        i = f"reel{len(self.w['fb'])}"
        self.w["fb"][i] = "started"
        self._lost("fb_start")
        return i

    def fb_upload(self, vid, file):
        self._lost("fb_upload")

    def fb_finish(self, vid, caption, at):
        if self.w["fb"][vid] == "scheduled":
            raise AssertionError("finished twice")
        self.w["fb"][vid] = "scheduled"
        self._lost("fb_finish")

    def fb_published(self, vid):
        return self.w["fb"][vid] == "scheduled"

    def release(self, tag, title, video, post):
        self.w["releases"][tag] = json.loads(Path(post).read_text(encoding="utf-8"))
        self._lost("release")

    def release_posts(self):
        return [(p["id"], book.when(p["at"])) for p in self.w["releases"].values()]


class Flow(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        self.run_id = 0
        self.root = self.d / "store"
        self.set = {"enabled": True, "new_per_day": 5, "waiting_max": 3, "takes": 2, "render_jobs": 3}
        (self.d / "fake").mkdir()
        pipe.wj(self.d / "studio.json", self.set)
        env = {"PP_STORE": f"dir:{self.root}", "PP_SOCK": '["127.0.0.1", 0]', "STATE_KEY": "a test key that is long enough for a box", "PP_SETTINGS": str(self.d / "studio.json"),
               "PP_CLAUDE_CMD": json.dumps([sys.executable, str(HERE / "fake_claude.py"), str(self.d / "fake")]),
               "CLAUDE_CODE_OAUTH_TOKEN": "test-login", "PP_NOTICE_FILE": str(self.d / "notices.txt"), "PP_SANDBOX_AI": json.dumps([sys.executable, str(HERE / "in_film.py"), str(self.d / "w-scene")]),
               "PP_SANDBOX_RUN": json.dumps([sys.executable, "-c", "pass"]), "PP_DRY": "", "PP_FORCE": "", "GITHUB_OUTPUT": "", "GITHUB_REPOSITORY": "x/y",
               "SUBSCRIPTION_DISPATCH_TOKEN": "", "PYTHONDONTWRITEBYTECODE": "1"}
        self.p = [mock.patch.dict(os.environ, env), mock.patch.object(pipe, "listen", self.listen), mock.patch.object(pipe, "master", fake_master), mock.patch.object(pipe, "FPS", 4),
                  mock.patch.object(book, "PLATFORMS", FakePlatforms), mock.patch.object(book, "_seconds", lambda f: 27.4),
                  mock.patch.object(C, "png", lambda p, w=0, h=0: None), mock.patch.object(book.time, "sleep", lambda s: None),
                  mock.patch.object(book, "release_posts", lambda: FakePlatforms().release_posts())]
        for x in self.p:
            x.start()
        self.st = S.open_store()
        os.environ["KIT_SHA"] = K.make_kit(self.d / "kit", self.st)
        FakePlatforms.fresh()
        self.heard = {}
        self.log = ""

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.t.cleanup()

    def listen(self, path):
        lid = Path(path).name.split(".")[0]
        return self.heard.get(Path(path).name) or K.LINES[int(lid[1:]) - 1][1]

    # ---- one workflow run, job by job, with the same conditions as studio.yml
    def ai(self, *answers):
        (self.d / "fake" / "plan.json").write_text(json.dumps(answers), encoding="utf-8")
        (self.d / "fake" / "calls.jsonl").write_text("", encoding="utf-8")

    def calls(self):
        return [json.loads(x) for x in (self.d / "fake" / "calls.jsonl").read_text(encoding="utf-8").splitlines()]

    def cmd(self, *args):
        buf, outf = io.StringIO(), self.r / "gh"
        outf.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(outf)}), contextlib.redirect_stdout(buf):
            rc = pipe.main([str(a) for a in args])
        self.log += buf.getvalue()
        return rc, dict(x.split("=", 1) for x in outf.read_text(encoding="utf-8").splitlines())

    def sealed(self, stage, work, take, part=""):
        self.cmd("seal", "--stage", stage, "--part", part, "--work", work, "--key", self.r / "key" / (stage + part), "--out", self.r / "in" / f"out-{stage}{part}", "--take", *take)

    def opened(self, stage, work, part=""):
        self.cmd("open", "--stage", stage, "--part", part, "--box", self.r / f"in-{stage}", "--work", work, "--key", self.r / "key" / (stage + part), "--out", self.r / "in" / f"out-{stage}{part}")

    def go(self, stop_after=None, break_render=(), tamper=None, dry=False, slow=None):
        self.run_id += 1
        self.r = self.d / f"run{self.run_id}"
        (self.r / "in").mkdir(parents=True)
        os.environ["GITHUB_RUN_ID"] = str(1000 + self.run_id)
        res, inn = {}, self.r / "in"
        rc, o = self.cmd("reserve", "--out", self.r / "in-write")
        res["reserve"], stage, num = rc, o.get("stage", ""), o.get("num")
        os.environ["PP_NUM"] = num or ""
        self.stage = stage
        T = lambda name, *x: self.cmd(name, "--num", num, "--box", inn, *x)
        ok = lambda j: res.get(j) == 0
        out = {}
        if stage == "write" and ok("reserve") and stop_after != "reserve":
            w = self.r / "w-write"
            self.opened("write", w)
            res["write"] = self.cmd("write", "--work", w)[0]
            self.sealed("write", w, ["result=."])
        if (ok("write") or stage == "voice") and stop_after != "write":
            res["plan"], out = T("plan", "--out", self.r / "in-voice")
        if ok("plan") and stop_after != "plan":
            res["voice"] = 0
            for i in json.loads(out["parts"]):
                w = self.r / f"w-voice{i}"
                self.opened("voice", w, f"-{i}")
                job = pipe.rj(w / f"part{i}" / "job.json")
                (w / "takes").mkdir()
                for ln in job["lines"]:
                    for k in range(job["takes"]):
                        K.tone(w / "takes" / f"{ln['id']}.cand{k}.wav", K.F0[ln["who"]] * (1 + .02 * k), seconds=len(ln["text"]) / 18)
                self.sealed("voice", w, ["takes=."], f"-{i}")
        if (ok("plan") and "voice" in res) or stage == "scene":
            if stop_after != "voice":
                res["pick"], _ = T("pick", "--out", self.r / "in-scene")
        if ok("pick") and stop_after != "pick":
            w = self.d / "w-scene"
            if w.exists():
                shutil.rmtree(w)
            self.opened("scene", w)
            self.scene_folder = w
            res["scene"] = self.cmd("scene", "--work", w)[0]
            self.sealed("scene", w, ["result=."] + [f"film/{n}={n}" for n in pipe.WIP])
        if (ok("scene") or stage == "render") and stop_after != "scene":
            res["stage"], out = T("stage", "--out", self.r / "in-render")
        if ok("stage") and stop_after != "stage":
            res["render"] = 0
            for i in json.loads(out["ranges"]):
                w = self.r / f"w-render{i}"
                self.opened("render", w, f"-{i}")
                rg = self.cmd("range", "--work", w, "--part", f"-{i}")[1]
                if i in break_render:
                    res["render"] = 1
                    continue
                (w / "film" / "frames").mkdir(exist_ok=True)
                for f in (slow or range)(int(rg["first"]), int(rg["last"]) + 1):
                    (w / "film" / "frames" / f"f_{f:04d}.png").write_bytes(b"png")
                pipe.wj(w / "film" / "film.json", {"pass": True, "end": 111, "fast": [[10, 20]], "cuts": [1, 90], "rules": {}})
                K.tone(w / "film" / "mix.wav", seconds=27.4)
                self.sealed("render", w, ["film/frames=frames", "film/film.json=film.json", "film/mix.wav=mix.wav"], f"-{i}")
                if tamper:
                    tamper(i, inn / f"out-render-{i}")
        if (ok("stage") and "render" in res) or stage in ("finish", "judge"):
            if stop_after != "render":
                res["finish"], out = T("finish", "--out", self.r / "in-judge")
        if ok("finish") and out.get("go") == "judge" and stop_after != "finish":
            w = self.r / "w-judge"
            self.opened("judge", w)
            res["judge"] = self.cmd("judge", "--work", w)[0]
            self.sealed("judge", w, ["result=."])
        if (ok("judge") or stage == "decide") and stop_after != "judge":
            res["decide"], out = T("decide")
        if ((ok("decide") and out.get("ready") == "yes") or stage == "book") and stop_after != "decide":
            if dry:
                res["book_dry"], _ = T("book", "--rehearse")
            else:
                res["book"], _ = T("book")
        self.res = {k: ("success" if v == 0 else "failure") for k, v in res.items()}
        if num and "failure" in self.res.values() and stop_after is None:
            with mock.patch.dict(os.environ, {"NEEDS": json.dumps({k: {"result": v} for k, v in self.res.items()})}):
                self.assertEqual(T("fail")[0], 0)
        return self.state()

    def state(self, num=None):
        a = pipe.items(self.st)
        return a[-1] if a and num is None else next((x for x in a if x["num"] == num), None)

    def notices(self):
        f = self.d / "notices.txt"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def scene(self, **change):
        lines = change.pop("lines", None) or C.lines_json(K.script(), K.CFG)
        return {"files": K.scene_files(lines, **change), "say": {}}

    def good(self, **kw):
        return [{"say": K.script()}, {"say": K.FACT}, self.scene(), {"say": K.panel()}, {"say": K.craft()}]

    def later(self, hours):
        t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours)
        return mock.patch.object(pipe, "now", lambda: t), mock.patch.object(book, "now", lambda: t)

    # ---- the tests
    def test_idea_to_booked(self):
        self.ai(*self.good())
        s = self.go()
        self.assertEqual(s["step"], "booked", s["log"])
        self.assertEqual(s["ai_calls"], 5)
        w = FakePlatforms.world
        self.assertEqual((len(w["yt"]), list(w["fb"].values()), list(w["releases"])), (1, ["scheduled"], ["pp-c0001"]))
        at = w["yt"][0]["publish_at"]
        from zoneinfo import ZoneInfo
        self.assertIn(at.astimezone(ZoneInfo("America/Chicago")).hour, (6, 10, 14))
        self.assertGreaterEqual(at - book.now(), dt.timedelta(hours=2))
        self.assertEqual(book.when(w["releases"]["pp-c0001"]["at"]), at)
        self.assertEqual(s["approved"]["result"], "OVERRIDE")          # 80 of 85: a low score never holds it
        keys = self.st.list("", raw=True)
        self.assertTrue(any(k.startswith("shorts/") and k.endswith("c0001.mp4") for k in keys))
        self.assertTrue(any(k.startswith("shorts-youtube-1440/") for k in keys))
        self.assertIn("booked for", self.notices())

    def test_logs_say_nothing_private(self):
        self.ai(*self.good())
        s = self.go()
        for word in (s["title"], "beats a boat", "4.3", "80", "lower", "test-login", "keep it short", "Harbour"):
            self.assertNotIn(word, self.log)

    def test_what_each_ai_step_can_see_and_use(self):
        self.ai(*self.good())
        self.go()
        c = self.calls()
        self.assertEqual([x["tools"] for x in c], ["WebSearch,WebFetch"] * 2 + ["Bash,Read,Write,Edit,Glob,Grep", "", ""])
        for x in c:
            self.assertFalse({"STATE_KEY", "KIT_SHA", "PP_STORE", "SUBSCRIPTION_DISPATCH_TOKEN"} & set(x["env"]), x["env"])
        self.assertIn("Why Did Bo Paint the Lighthouse", c[0]["ask"])
        self.assertIn("Why Did Zed Eat a Cactus", c[0]["ask"])
        self.assertEqual((c[3]["images"], c[4]["images"]), (1, 3))     # the craft review gets every fast frame too
        self.assertNotIn("weight", c[3]["ask"])

    def test_resume_at_every_stage_repeats_nothing(self):
        g = self.good()
        for stop, want, answers in (("plan", "written", g[:2]), ("pick", "voiced", []), ("stage", "scened", g[2:3]),
                                    ("finish", "finished", []), ("judge", "finished", g[3:5]), ("decide", "ready", g[3:5]), (None, "booked", [])):
            with self.subTest(stop=stop):
                self.ai(*answers)
                s = self.go(stop_after=stop)
                self.assertEqual(s["step"], want, s["log"])
                self.assertEqual(len(self.calls()), len(answers))
        self.assertEqual(len(pipe.items(self.st)), 1)
        self.assertEqual(len(FakePlatforms.world["yt"]), 1)

    def test_resume_after_a_run_that_died_at_once(self):
        self.ai()
        s = self.go(stop_after="reserve")
        self.assertEqual((s["step"], s["ai_calls"]), ("reserved", 6))       # what a lost run used is unknown, so it counts in full
        self.ai(*self.good())
        s = self.go()
        self.assertEqual((s["step"], s["num"], s["ai_calls"]), ("booked", 1, 11))

    def test_quota_at_every_ai_step_pauses_and_goes_on(self):
        g, q = self.good(), {"quota": True}
        for n, stage in enumerate(("write", "write", "scene", "judge", "judge")):
            with self.subTest(call=n):
                self.tearDown(); self.setUp()
                self.ai(*g[:n], q)
                s = self.go()
                self.assertEqual(pipe.NEXT[s["step"]], stage, s["log"])
                self.assertEqual(s["attempts"], {})
                self.assertTrue(s["wait_until"])
                self.assertEqual(self.notices().count("waits at"), 1)
                self.assertEqual(self.go(), s)                       # still waiting: nothing runs
                self.assertEqual(self.stage, "none")
                a, b = self.later(4)
                first = {"write": 0, "scene": 2, "judge": 3}[stage]
                self.ai(*g[first:])
                with a, b:
                    s = self.go()
                self.assertEqual(s["step"], "booked", s["log"])

    def test_quota_hands_json_steps_to_the_backup_but_never_scene_or_craft(self):
        q = {"quota": True}
        answers = [K.script(), K.FACT, K.panel()]
        self.ai(q, self.scene(), q, {"say": K.craft()})      # the refused job asks Claude no second time
        os.environ["SUBSCRIPTION_DISPATCH_TOKEN"] = "x"
        with mock.patch.object(agent, "backup", side_effect=answers) as b:
            s = self.go()
        self.assertEqual((s["step"], b.call_count), ("booked", 3), s["log"])
        self.assertTrue(b.call_args_list[0][0][3])                      # the writer may search
        self.assertEqual(s["ai_calls"], 7)                              # both refusals count

    def test_all_providers_unavailable_pauses(self):
        self.ai({"quota": True})
        os.environ["SUBSCRIPTION_DISPATCH_TOKEN"] = "x"
        with mock.patch.object(agent, "backup", side_effect=RuntimeError("all down")):
            s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("reserved", {}))
        self.assertTrue(s["wait_until"])

    def test_other_errors_count_and_never_reach_the_backup(self):
        os.environ["SUBSCRIPTION_DISPATCH_TOKEN"] = "x"
        for text in ("API Error: 429 rate_limit", "authentication failed", "You've hit your rate limit", "context limit reached"):
            with self.subTest(text=text), mock.patch.object(agent, "backup") as b:
                self.tearDown(); self.setUp()
                self.ai({"error": text})
                s = self.go()
                self.assertEqual((s["step"], s["attempts"]), ("reserved", {"write": 1}))
                self.assertFalse(b.called)
                self.assertEqual(self.notices(), "")
                self.ai({"error": text})
                self.assertEqual(self.go()["step"], "skipped")           # two tries, then skipped, told once
                self.assertEqual(self.notices().count("was skipped"), 1)

    def test_a_live_extra_tool_stops_the_step(self):
        self.ai({"tools": ["WebSearch", "Bash"], "say": K.script()})
        s = self.go()
        self.assertEqual(s["attempts"], {"write": 1})
        self.assertIn("tool lock", s["log"][-1])

    def test_failed_fact_check_goes_back_to_the_writer(self):
        bad = {**K.FACT, "verdict": "FAIL", "fixes": ["say forty, not fifty"]}
        self.ai({"say": K.script()}, {"say": bad}, {"say": K.script()}, {"say": bad}, {"say": K.script()})
        s = self.go()
        self.assertEqual((s["step"], s["attempts"], s["ai_calls"]), ("reserved", {"write": 1}, 5))
        self.assertIn("say forty", self.calls()[2]["ask"])

    def test_fact_check_must_open_a_primary_page(self):
        bad = {**K.FACT, "checked": [{**x, "url": "https://blog.example/x"} for x in K.FACT["checked"]]}
        self.ai({"say": K.script()}, {"say": bad}, {"say": K.script()}, {"say": K.FACT}, self.scene(), {"say": K.panel()}, {"say": K.craft()})
        self.assertEqual(self.go()["step"], "booked")

    def test_ai_call_cap(self):
        self.ai({"error": "x"})
        self.go()
        s = self.state()
        s["ai_calls"] = pipe.AI_CALLS - 1
        pipe.save(self.st, s)
        self.ai()
        s = self.go()
        self.assertEqual((s["step"], self.calls()), ("skipped", []))

    def set_calls(self, n):
        s = self.state()
        s["ai_calls"] = n
        pipe.save(self.st, s)

    def test_a_finished_film_is_judged_with_the_last_two_calls(self):
        # c0004, 2026-12-26: repaired, rendered and measured, then dropped unseen for want of a spare third call
        self.ai(*self.good()[:3])
        self.go(stop_after="finish")
        self.set_calls(pipe.AI_CALLS - 2)
        self.ai({"say": K.panel()}, {"say": K.craft()})
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"]), ("booked", pipe.AI_CALLS), s["log"])

    def test_one_call_left_is_not_enough_to_judge(self):
        self.ai(*self.good()[:3])
        self.go(stop_after="finish")
        self.set_calls(pipe.AI_CALLS - 1)
        self.ai()
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"], self.calls(), FakePlatforms.world["yt"]), ("skipped", pipe.AI_CALLS - 1, [], []))

    def test_no_fix_round_that_could_not_be_judged(self):
        # after its two judges a film may be sent back only when 3 calls are left: one scene, two judges
        for left, step in ((5, "voiced"), (4, "skipped")):
            with self.subTest(left=left):
                self.ai(*self.good()[:3])
                self.go(stop_after="finish")
                self.set_calls(pipe.AI_CALLS - left)
                self.ai({"say": K.panel()}, {"say": K.craft(4.4, [K.fault()])})
                s = self.go()
                self.assertEqual((s["step"], s["ai_calls"], FakePlatforms.world["yt"]), (step, pipe.AI_CALLS - left + 2, []), s["log"])
                self.tearDown(); self.setUp()

    def test_a_wrong_title_near_the_cap(self):
        new = "Why Did Bo Follow Ada Onto Thin Harbour Water?"
        for left, step in ((4, "finished"), (3, "skipped")):
            with self.subTest(left=left):
                self.ai(*self.good()[:3])
                self.go(stop_after="finish")
                self.set_calls(pipe.AI_CALLS - left)
                self.ai({"say": K.panel()}, self.wrong_copy(new, "Would you have followed her?"))
                s = self.go()
                self.assertEqual((s["step"], FakePlatforms.world["yt"]), (step, []), s["log"])
                self.tearDown(); self.setUp()

    def test_only_a_low_score_near_the_cap_goes_out_and_teaches(self):
        self.ai(*self.good()[:3])
        self.go(stop_after="finish")
        self.set_calls(pipe.AI_CALLS - 4)
        self.ai({"say": K.panel()}, {"say": K.craft(3.9, honest=4.2)})
        s = self.go()
        self.assertEqual((s["step"], s["fix_rounds"]), ("booked", 0), s["log"])
        self.assertTrue(s["approved"]["craft_override"])

    def low_then(self, left_calls=None, minutes=None):
        """A film with only a low score goes to its fix round, near a cap."""
        self.ai(*self.good()[:3])
        self.go(stop_after="finish")
        s = self.state()
        s.update({k: v for k, v in (("ai_calls", left_calls), ("ai_minutes", minutes)) if v is not None})
        pipe.save(self.st, s)
        self.ai({"say": K.panel()}, {"say": K.craft(3.9, honest=4.2)})
        return self.go()

    def test_a_scene_try_never_takes_the_calls_of_the_judges(self):
        s = self.low_then(pipe.AI_CALLS - 5)
        self.assertEqual((s["step"], s["scene_v"], s["ai_calls"]), ("voiced", 2, pipe.AI_CALLS - 3), s["log"])
        self.ai({"error": "x"})                         # the new scene fails once: a second try would leave one call for two judges
        self.go()
        self.ai()
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"]), ("judged", 1), s["log"])      # the first film is back
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"], self.calls()), ("booked", pipe.AI_CALLS - 2, []), s["log"])     # the first film goes out

    def test_a_usage_limit_in_the_fix_round_near_the_cap(self):
        self.low_then(pipe.AI_CALLS - 5)
        self.ai({"files": self.scene()["files"], "quota": True})
        s = self.go()
        self.assertNotEqual(s["step"], "skipped", s["log"])
        self.assertNotIn("waits at scene", self.notices())
        self.ai()
        s = self.go()
        self.assertEqual(s["step"], "booked", s["log"])

    def test_a_scene_leaves_minutes_for_its_judges(self):
        s = self.low_then(minutes=pipe.AI_MINUTES - 170)
        self.assertEqual(s["step"], "voiced", s["log"])
        self.assertEqual(pipe.budget_left(s, "scene")[1], pipe.AI_MINUTES - s["ai_minutes"] - pipe.LEAST_MINUTES)
        got = pipe.charge(self.st, s, "scene")
        self.assertGreaterEqual(pipe.AI_MINUTES - s["ai_minutes"], pipe.LEAST_MINUTES)
        self.assertLessEqual(got["minutes"], 170 - pipe.LEAST_MINUTES)
        self.tearDown(); self.setUp()
        s = self.low_then(minutes=pipe.AI_MINUTES - 50)              # room to judge, none for a scene and its judges
        self.assertEqual((s["step"], s["fix_rounds"]), ("booked", 0), s["log"])

    def test_a_usage_limit_with_only_two_calls_left_says_so_at_once(self):
        self.ai(*self.good()[:3])
        self.go(stop_after="finish")
        self.set_calls(pipe.AI_CALLS - 2)
        self.ai({"quota": True})
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"], FakePlatforms.world["yt"]), ("skipped", pipe.AI_CALLS - 1, []), s["log"])
        self.assertNotIn("waits at judge", self.notices())

    def test_a_job_cannot_report_more_than_it_was_given(self):
        s = {"ai_calls": 14, "ai_minutes": 100, "charged": 2, "charged_minutes": 30}
        pipe.settle(s, {"calls": 3, "minutes": 1}, "judge")
        self.assertEqual((s["ai_calls"], s["ai_minutes"]), (14, 100))

    def test_voice_without_a_good_take_fails_clearly(self):
        self.ai(*self.good()[:2])
        self.heard = {"l03.cand0.wav": "something else", "l03.cand1.wav": "other words"}
        s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("written", {"voice": 1}))
        self.assertIn("l03", s["log"][-1])
        self.heard = {}
        self.ai(*self.good()[2:])
        self.assertEqual(self.go()["step"], "booked")
        job = pipe.rj(self.d / "run2" / "w-voice0" / "part0" / "job.json")
        self.assertEqual((job["seed"], len(job["lines"])), (1700, 2))     # new seeds, two lines a machine

    def test_picker_takes_shorter_takes_when_the_film_would_run_long(self):
        import picker
        lines, refs = [], {"bo": self.d / "kit/cast/ref_bo.wav"}
        for i in range(10):
            lines.append({"id": f"l{i + 1:02d}", "who": "bo", "text": "Nothing here ever beats a boat out on the open water"})
            for k, sec in enumerate((3.2, 3.1, 2.6)):
                K.tone(self.d / "tk" / f"l{i + 1:02d}.cand{k}.wav", K.F0["bo"] * (1 + .03 * k), seconds=sec)
        p = picker.choose(self.d / "tk", lines, refs, lambda f: lines[0]["text"], "In Blockland", self.d / "pk")
        self.assertLess(sum(x["s"] for x in p.values()), 28.0)
        self.assertLessEqual(picker.tempo_for(sum(x["s"] for x in p.values()), 10), 1.12)

    def test_scene_pause_keeps_its_files(self):
        files = self.scene()["files"]
        self.ai(*self.good()[:2], {"files": files, "quota": True})
        self.assertEqual(self.go()["step"], "voiced")
        a, b = self.later(4)
        self.ai({"say": {}}, *self.good()[3:])
        with a, b:
            s = self.go()
        self.assertEqual(s["step"], "booked", s["log"])                    # the second visit wrote nothing new and passed
        self.assertIn("unfinished work", (self.scene_folder / "notes.md").read_text())

    def test_scene_that_changes_words_is_refused(self):
        lines = C.lines_json(K.script(), K.CFG)
        lines["lines"][0]["text"] = "Buy my hat!"
        self.ai(*self.good()[:2], self.scene(lines=lines))
        s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("voiced", {"scene@1": 1}))
        self.assertIn("other words", s["scene_problem"])
        self.ai(*self.good()[2:])
        self.assertEqual(self.go()["step"], "booked")
        self.assertIn("other words", (self.scene_folder / "notes.md").read_text())

    def test_scene_that_fails_its_own_checks_is_a_try(self):
        self.ai(*self.good()[:3])
        os.environ["PP_SANDBOX_RUN"] = json.dumps([sys.executable, "-c", "print('RULE arms never whirl FAIL 812'); raise SystemExit(1)"])
        s = self.go()
        self.assertEqual(s["attempts"], {"scene@1": 1})
        self.assertIn("812", s["scene_problem"])

    def test_lost_render_machine_only_repeats_its_frames(self):
        self.ai(*self.good()[:3])
        s = self.go(break_render=(1,))
        self.assertEqual((s["step"], s["attempts"]), ("scened", {"render@1": 1}))
        self.assertEqual(len(pipe.frames_of(self.st, s)), 2)
        self.ai(*self.good()[3:])
        s = self.go()
        self.assertEqual((s["step"], s["renders"]), ("booked", {"v1": 2}))
        a = pipe.rj(self.r / "w-render0" / "ranges.json")
        self.assertEqual((a[0][0], a[-1][1]), (38, 74))

    def test_a_slow_render_machine_keeps_what_it_finished(self):
        self.ai(*self.good()[:3])
        s = self.go(slow=lambda a, b: range(a, a + 30))
        self.assertEqual((s["step"], s["attempts"]), ("scened", {"render@1": 1}))
        self.assertEqual(sorted(pipe.frames_of(self.st, s)), [(1, 30), (38, 67), (75, 104)])
        self.ai(*self.good()[3:])
        self.assertEqual(self.go()["step"], "booked")
        a = pipe.rj(self.r / "w-render0" / "ranges.json")
        self.assertEqual(a, [[31, 37], [68, 74], [105, 111]])

    def test_frames_with_a_hole_or_beyond_the_range_are_not_used(self):
        for slow in (lambda a, b: [a, a + 2], lambda a, b: range(a + 1, b), lambda a, b: range(a, b + 1), lambda a, b: []):
            self.ai(*self.good()[:3])
            s = self.go(slow=slow)
            self.assertEqual(pipe.frames_of(self.st, s), {})
            for k in self.st.list("", raw=True):
                self.st.delete(k)

    def test_many_gaps_still_give_every_frame_a_machine(self):
        for n, step in ((12, 200), (12, 300), (8, 300)):
            have = {(a, a + 9): "" for a in range(100, 1700, step)}
            with mock.patch.object(pipe, "frames_of", lambda *a: have), mock.patch.object(pipe, "settings", lambda: {"render_jobs": n}):
                got = pipe.missing(None, {"end": 1716})
            asked = [f for a, b in [*got, *have] for f in range(a, b + 1)]
            self.assertLessEqual(len(got), n)
            self.assertEqual(sorted(asked), list(range(1, 1717)))      # each frame once

    def test_render_cap(self):
        self.ai(*self.good()[:3])
        self.go(break_render=(0, 1, 2))
        s = self.go(break_render=(0, 1, 2))
        self.assertEqual(s["step"], "skipped")
        self.assertEqual(s["renders"], {"v1": 2})

    def test_tampered_or_bad_render_bundles_are_not_used(self):
        def flip(i, folder):
            b = bytearray((folder / "out.box").read_bytes())
            b[len(b) // 2] ^= 1
            (folder / "out.box").write_bytes(bytes(b))
        self.ai(*self.good()[:3])
        s = self.go(tamper=flip)
        self.assertEqual((s["step"], s["attempts"]), ("scened", {"render@1": 1}))
        self.assertEqual(pipe.frames_of(self.st, s), {})

    def test_fix_round_then_booked_as_version_two(self):
        self.ai(*self.good()[:4], {"say": K.craft(4.4, [K.fault()])})
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"], s["fix_rounds"]), ("voiced", 2, 1), s["log"])
        self.assertEqual(FakePlatforms.world["yt"], [])
        self.ai(*self.good()[2:])
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"]), ("booked", 8))
        self.assertIn("whirls", (self.scene_folder / "notes.md").read_text())

    def test_second_blocker_skips_the_short(self):
        for _ in range(2):
            s = self.state()
            self.ai(*(self.good()[:4] if s is None else self.good()[2:4]), {"say": K.craft(4.4, [K.fault("unsafe")])})
            s = self.go()
        self.assertEqual(s["step"], "skipped")
        self.assertEqual((FakePlatforms.world["yt"], self.notices().count("was skipped")), ([], 1))

    def test_low_craft_score_needs_a_fix_and_words_cannot_be_mended(self):
        self.ai(*self.good()[:4], {"say": K.craft(3.9)})
        self.assertEqual(self.go()["step"], "voiced")
        self.tearDown(); self.setUp()
        self.ai(*self.good()[:4], {"say": K.craft(4.6, [K.fault("wrong_fact", "words")])})
        self.assertEqual(self.go()["step"], "skipped")

    def wrong_copy(self, title="", caption="", score=4.4, more=(), **kw):
        c = K.craft(score, [K.fault("misleading", "copy"), *more], **kw)
        c["gates"]["not_misleading"] = False
        return {"say": {**c, "new_copy": {"title": title, "caption": caption}}}

    def test_a_wrong_title_is_mended_and_judged_again(self):
        new = "Why Did Bo Follow Ada Onto Thin Harbour Water?"
        self.ai(*self.good()[:4], self.wrong_copy(new, "Would you have followed her?"))
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"], s["fix_rounds"], s["title"]), ("finished", 1, 1, new), s["log"])
        copy = S.get_json(self.st, pipe.wk(s, "copy.json"))
        self.assertEqual(copy["title"], new)
        self.assertTrue(copy["caption"].startswith("Would you have followed her? #"))
        self.assertIn(K.CFG["disclaimer"], copy["description"])
        self.assertEqual(FakePlatforms.world["yt"], [])                       # never booked on the old verdict
        self.ai({"say": K.panel()}, {"say": K.craft()})
        s = self.go()
        self.assertEqual((s["step"], s["ai_calls"], FakePlatforms.world["yt"][0]["title"]), ("booked", 7, new), s["log"])
        self.assertIn(new, self.calls()[0]["ask"])                            # the new judges read the new words

    def test_a_mended_title_never_brings_back_another_film(self):
        # a low score with a wrong title: the film goes to a new scene, and no copy of it is kept as "the good one"
        self.ai(*self.good()[:4], self.wrong_copy("Why Did Bo Follow Ada Onto Thin Harbour Water?", score=3.9, honest=4.2))
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"], s.get("fallback")), ("voiced", 2, None), s["log"])
        self.ai(self.scene(), {"say": K.panel()}, {"say": K.craft(4.5, [K.fault()])})
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])

    def test_a_wrong_title_never_hides_another_no(self):
        new = "Why Did Bo Follow Ada Onto Thin Harbour Water?"
        yes = K.panel()["gates"]
        for name, panel, craft in (("safe", K.panel(gates={**yes, "safe": False}), {}), ("copied", K.panel(gates={**yes, "not_copied": False}), {}),
                                   ("pop", K.panel(), {"pops": [{"frame": f, "fault": f == 12, "what": "the arm jumps away"} for f in K.POPS]}),
                                   ("issues", K.panel(trust_issues=["the title is not what happens", "the count looks false to me"]),
                                    {"answers": [{"id": i, "real": True, "why": "it is false as it stands"} for i in ("T1", "T2")]})):
            with self.subTest(name):
                self.tearDown(); self.setUp()
                self.ai(*self.good()[:3], {"say": panel}, self.wrong_copy(new, **craft))
                s = self.go()
                self.assertEqual((s["step"], s["scene_v"]), ("voiced", 2), s["log"])      # a new scene, never the same film again

    def test_a_verdict_from_before_new_copy_still_counts(self):
        self.ai(*self.good())
        s = self.go(stop_after="judge")
        with mock.patch.object(pipe, "rj_store", side_effect=lambda st, s, n, f=pipe.rj_store: {k: v for k, v in f(st, s, n).items() if k != "new_copy"}):
            rc, _ = self.cmd("decide", "--num", s["num"], "--box", self.r / "in")
        self.assertEqual((rc, self.state()["step"]), (0, "ready"))

    def test_a_title_that_is_wrong_twice_ends_the_short(self):
        self.ai(*self.good()[:4], self.wrong_copy("Why Did Bo Follow Ada Onto Thin Harbour Water?"))
        self.go()
        self.ai({"say": K.panel()}, self.wrong_copy("Why Did Bo Shout At The Lighthouse Keeper?"))
        self.assertEqual((self.go()["step"], FakePlatforms.world["yt"]), ("skipped", []))

    def test_a_wrong_title_and_a_wrong_picture_are_both_mended(self):
        new = "Why Did Bo Follow Ada Onto Thin Harbour Water?"
        self.ai(*self.good()[:4], self.wrong_copy(new, more=[K.fault("misleading")], honest=3.6))
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"], s["fix_rounds"], s["title"]), ("voiced", 2, 1, new), s["log"])
        notes = " ".join(S.get_json(self.st, pipe.wk(s, "notes.json")))
        self.assertIn("misleading, picture", notes)
        self.assertNotIn("misleading, copy", notes)
        self.ai(*self.good()[2:])
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"][0]["title"]), ("booked", new), s["log"])

    def test_a_new_title_must_pass_the_rules(self):
        for title, caption, more in (("", "", ()), ("Why Did Ada Sail 300 Blocks Of Ice?", "", ()), ("Why Did Bo Follow Ada " + chr(0x2014) + " Twice?", "", ()),
                                     ("", "Look #here please, would you?", ()), ("Why Did Bo Sail Twice As Fast?", "", ()), ("Why Did Bo Follow Ada Out There?", "", [K.fault("wrong_fact", "words")])):
            with self.subTest(title=title, caption=caption):
                self.tearDown(); self.setUp()
                self.ai(*self.good()[:4], self.wrong_copy(title, caption, more=list(more)))
                s = self.go()
                self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])
                self.assertEqual(s["title"], K.script()["title"])

    def test_a_raised_issue_must_be_answered(self):
        self.ai(*self.good()[:3], {"say": K.panel(trust_issues=["the count looks false to me"])}, {"say": K.craft()})
        s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("finished", {"judge@1": 1}))

    def test_every_one_frame_change_must_be_looked_at(self):
        saw = [{"frame": f, "fault": False, "what": "a splash of water"} for f in K.POPS]
        for pops, fixes in ((saw[:1], []), (saw + saw[:1], []), ([saw[0], {**saw[1], "fault": True}], [])):
            self.assertTrue(C.craft_answers(K.craft(4.4, fixes, pops=pops), [], K.POPS))
        self.assertEqual(C.craft_answers(K.craft(4.4), [], K.POPS), "")
        self.ai(*self.good()[:4], {"say": K.craft(4.4, pops=saw[:1])})
        s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("finished", {"judge@1": 1}))
        self.ai({"say": K.panel()}, {"say": K.craft(4.4, [K.fault()], pops=[saw[0], {**saw[1], "fault": True}])})
        self.assertEqual(self.go()["scene_v"], 2)

    def test_machine_check_failure_goes_back_before_any_judge(self):
        self.ai(*self.good()[:3])
        with mock.patch.object(pipe, "master", lambda *a: ({"duration": 30}, ["measured check failed: length"])):
            s = self.go()
        self.assertEqual((s["step"], s["scene_v"], len(self.calls())), ("voiced", 2, 3))

    def test_off_switch_daily_cap_and_waiting_cap(self):
        pipe.wj(self.d / "studio.json", {**self.set, "enabled": False})
        self.go()
        self.assertEqual((self.stage, pipe.items(self.st)), ("none", []))
        os.environ["PP_FORCE"] = "1"
        self.go(stop_after="reserve")
        self.assertEqual(self.stage, "write")
        os.environ["PP_FORCE"] = ""
        self.tearDown(); self.setUp()
        pipe.wj(self.d / "studio.json", {**self.set, "new_per_day": 1})
        self.ai(*self.good())
        self.go()
        self.go()
        self.assertEqual((self.stage, len(pipe.items(self.st))), ("none", 1))
        self.tearDown(); self.setUp()
        t = book.now() + dt.timedelta(days=1)
        FakePlatforms.fresh(releases={f"pp-p{i}": {"id": f"p{i}", "at": t.isoformat()} for i in range(3)})
        self.go()
        self.assertEqual((self.stage, pipe.items(self.st)), ("none", []))   # the other publisher's bookings count too

    def test_day_minutes_stop_new_shorts_only(self):
        pipe.wj(self.d / "studio.json", {**self.set, "day_minutes": 100})
        self.ai(*self.good())
        self.go()
        s = pipe.items(self.st)[0]
        self.assertEqual(s["step"], "booked")
        s["ai_minutes"] = 100
        pipe.save(self.st, s)
        self.go(stop_after="reserve")
        self.assertEqual((self.stage, len(pipe.items(self.st))), ("none", 1))
        s["step"] = "ready"                                                 # work already begun is always finished
        pipe.save(self.st, s)
        self.go(stop_after="reserve")
        self.assertEqual(self.stage, "book")
        s["step"], s["created"] = "booked", (book.now() - dt.timedelta(hours=25)).isoformat()
        pipe.save(self.st, s)
        self.go(stop_after="reserve")
        self.assertEqual((self.stage, len(pipe.items(self.st))), ("write", 2))

    def test_unreadable_settings_mean_off(self):
        (self.d / "studio.json").write_text("{", encoding="utf-8")
        self.go()
        self.assertEqual(self.stage, "none")

    def test_tampered_or_unpinned_kit_is_refused(self):
        sha = os.environ["KIT_SHA"]
        f = self.root / f"cloud/kit/{sha}.tar"
        f.write_bytes(f.read_bytes() + b"x")
        self.ai()
        self.go()
        self.assertEqual(self.res, {"reserve": "failure"})
        self.assertEqual(self.state()["attempts"], {"write": 1})
        self.assertEqual(self.calls(), [])
        os.environ["KIT_SHA"] = ""
        with self.assertRaises(pipe.Problem):
            pipe.kit(self.st, self.d / "k2")

    def test_stall_alert_once(self):
        self.ai({"error": "x"})
        self.go()
        a, b = self.later(30)
        with a, b:
            _, o = self.cmd("reserve", "--out", self.d / "o1")
            self.assertIn("has been open", o["alert"])
            _, o = self.cmd("reserve", "--out", self.d / "o2")
        self.assertEqual(o["alert"], "")

    # ---- booking
    def ready(self):
        self.ai(*self.good())
        s = self.go(stop_after="decide")
        self.assertEqual(s["step"], "ready", s["log"])
        return s

    def test_lost_answer_at_each_platform_never_posts_twice(self):
        for call in ("yt_insert", "yt_set", "fb_upload", "fb_finish", "release"):
            with self.subTest(call=call):
                self.tearDown(); self.setUp()
                self.ready()
                FakePlatforms.world["lose"] = {call}
                self.go()
                self.assertEqual(self.state()["step"], "ready")
                s = self.go()
                w = FakePlatforms.world
                self.assertEqual(s["step"], "booked", s["log"])
                self.assertEqual((len(w["yt"]), len(w["fb"]), len(w["releases"])), (1, 1, 1))
                self.assertEqual(s["rec"]["yt"], "vid0")

    def test_upload_that_never_arrived_waits_then_tries_once_more(self):
        self.ready()
        with mock.patch.object(FakePlatforms, "yt_insert", side_effect=ConnectionError("cut off")):
            self.go()
        s = self.go()
        self.assertTrue(s["wait_until"])                                  # not found yet: no second upload for two hours
        self.assertEqual((FakePlatforms.world["yt"], s["attempts"]), ([], {"book@1": 1}))
        a, b = self.later(3)
        with a, b:
            s = self.go()
        self.assertEqual((s["step"], len(FakePlatforms.world["yt"])), ("booked", 1), s["log"])

    def test_taken_slots_from_every_side(self):
        s = self.ready()
        first = book.next_slot(book.now(), set(), K.CFG)
        second = book.next_slot(book.now(), {first}, K.CFG)
        third = book.next_slot(book.now(), {first, second}, K.CFG)
        w = FakePlatforms.fresh(yt=[{"id": "o1", "title": "Another", "uploaded": book.now(), "publish_at": first}],
                                releases={"pp-p1": {"id": "p1", "at": second.isoformat()}}, fb_times=[third])
        self.go()
        got = next(v for v in w["yt"] if v["id"] != "o1")["publish_at"]
        self.assertNotIn(got, (first, second, third))

    def test_slot_taken_during_the_upload_moves_ours(self):
        self.ready()
        FakePlatforms.world["race"] = [1]
        s = self.go()
        ours, other = [next(v for v in FakePlatforms.world["yt"] if (v["id"] == "other") == x)["publish_at"] for x in (False, True)]
        self.assertNotEqual(ours, other)
        self.assertEqual(book.when(s["rec"]["at"]), ours)

    def test_unreadable_platform_schedule_books_nothing(self):
        self.ready()
        with mock.patch.object(FakePlatforms, "release_posts", side_effect=RuntimeError("no list")):
            self.go()
        self.assertEqual(FakePlatforms.world["yt"], [])

    def test_changed_file_after_approval_is_never_posted(self):
        s = self.ready()
        self.st.put(pipe.wk(s, "final_yt.mp4"), b"another film")
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["calls"]), ("held", []))
        self.assertIn("on hold", self.notices())

    def test_wrong_channel_and_made_for_kids(self):
        self.ready()
        FakePlatforms.world["name"] = "Somebody Else"
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("held", []))
        self.tearDown(); self.setUp()
        self.ready()
        FakePlatforms.world["kids"] = True
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["fb"]), ("ready", {}))   # nothing else goes out before the read-back
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["fb"]), ("ready", {}))
        a, b = self.later(100)                                                    # its slot has gone by
        with a, b, mock.patch.object(FakePlatforms, "fb_start", side_effect=RuntimeError("down")):
            s = self.go()
        self.assertEqual((s["step"], len(FakePlatforms.world["yt"])), ("held", 1))
        self.assertEqual(self.notices().count("Already up: YouTube"), 2)

    def test_slot_that_passed_is_never_set_back_to_private(self):
        self.ready()
        FakePlatforms.world["lose"] = {"yt_set"}
        self.go()
        a, b = self.later(60)
        FakePlatforms.world["calls"].clear()
        with a, b:
            s = self.go()
        self.assertEqual(s["step"], "booked")
        self.assertNotIn("yt_set", FakePlatforms.world["calls"])

    def test_dry_run_posts_nothing_and_stays_apart(self):
        self.ai(*self.good())
        with mock.patch.dict(os.environ, {"PP_DRY": "1"}), mock.patch.object(S, "PREFIX", "cloud/dry/"):
            pipe.wj(self.d / "studio.json", {**self.set, "enabled": False})
            s = self.go(dry=True)
            self.assertEqual((s["step"], s["id"]), ("booked", "d0001"), s["log"])
        self.assertEqual((FakePlatforms.world["calls"], FakePlatforms.world["yt"]), ([], []))
        self.assertEqual(pipe.items(self.st), [])                         # real work never sees it
        self.assertIn("NO POST", self.log)

    # ---- what a review of the posting logic found; each of these failed before its fix
    def test_usage_limits_cannot_restart_the_builder_for_ever(self):
        q = {"files": self.scene()["files"], "quota": True}
        self.ai(*self.good()[:2], q)
        self.go()
        builds = 1
        for i in range(1, 12):
            a, b = self.later(4 * i)
            self.ai(q)
            with a, b:
                s = self.go()
            builds += len(self.calls())
            if s["step"] == "skipped":
                break
        self.assertEqual((s["step"], builds, s["pauses"]), ("skipped", pipe.PAUSES + 1, {"scene": pipe.PAUSES}))
        self.assertEqual(s["ai_calls"], 2 + builds)                       # not one is given back
        self.assertEqual((self.notices().count("waits at"), self.notices().count("was skipped")), (pipe.PAUSES, 1))

    def test_model_minutes_have_a_cap(self):
        self.ai(*self.good()[:2])
        s = self.go(stop_after="write")
        self.assertEqual(s["ai_minutes"], pipe.STAGE_MINUTES["write"])   # a lost run counts in full
        s["ai_minutes"] = pipe.AI_MINUTES - 40
        pipe.save(self.st, s)
        self.ai()
        self.assertEqual(pipe.charge(self.st, s, "write")["minutes"], 40)
        with self.assertRaises(pipe.Stop):
            pipe.charge(self.st, s, "write")
        agent.reset(calls=5, minutes=0.02)
        self.ai({"hang": 30})
        self.assertIn("timed out", agent.claude("x", {"type": "object"})[1])
        with self.assertRaises(agent.Failed):
            agent.claude("x", {"type": "object"})
        agent.reset()

    def test_one_no_blocks_whatever_the_average(self):
        no = lambda d, g: {**d, "gates": {**K.YES, g: False}}
        for name, panel, craft in (("honest", K.panel(), K.craft(5, honest=1)), ("just under", K.panel(), K.craft(5, honest=3.9)),
                                   ("panel", no(K.panel(), "safe"), K.craft(5)), ("craft", K.panel(), no(K.craft(5), "facts_true"))):
            with self.subTest(name):
                self.tearDown(); self.setUp()
                self.ai(*self.good()[:3], {"say": panel}, {"say": craft})
                self.assertEqual(self.go()["step"], "voiced")
                self.ai(self.scene(), {"say": panel}, {"say": craft})
                s = self.go()
                self.assertEqual((s["step"], FakePlatforms.world["calls"]), ("skipped", []), s["log"])

    def test_a_missing_or_strange_score_is_a_no(self):
        good = K.craft(5)
        for bad in (None, "5", True, float("nan"), float("inf")):
            c = {**good, "scores": {**good["scores"], "honest": bad}}
            self.assertTrue(C.verdict_faults(K.panel(), c), bad)
            with self.assertRaises(agent.Failed):
                agent.check(c, C.craft_schema())
        with self.assertRaises(agent.Failed):
            agent.check({**good, "scores": {k: v for k, v in good["scores"].items() if k != "honest"}}, C.craft_schema())
        self.assertTrue(C.verdict_faults({**K.panel(), "gates": {}}, good))
        self.assertEqual(C.verdict_faults(K.panel(), good), [])

    def test_an_old_verdict_never_approves_another_film(self):
        for changed in ("final.mp4", "final_yt.mp4", "script.json", "copy.json"):
            with self.subTest(changed):
                self.tearDown(); self.setUp()
                self.ai(*self.good())
                s = self.go(stop_after="judge")
                new = b"a new film" if "mp4" in changed else json.dumps({**S.get_json(self.st, pipe.wk(s, changed)), "title": "Why Did Bo Sink The Pier?"}).encode()
                self.st.put(pipe.wk(s, changed), new)
                t = S.get_json(self.st, pipe.wk(s, "technical.json"))
                for n, k in (("final.mp4", "sha256"), ("final_yt.mp4", "sha256_yt")):
                    t[k] = S.hashlib.sha256(self.st.get(pipe.wk(s, n))).hexdigest()
                S.put_json(self.st, pipe.wk(s, "technical.json"), t)
                rc, _ = self.cmd("decide", "--num", s["num"], "--box", self.r / "in")
                self.assertEqual((rc, self.state()["step"]), (1, "finished"))

    def test_a_change_between_approval_and_upload_is_never_posted(self):
        s = self.ready()
        real = book.slots_taken

        def late(*a):                                       # while the slots are being read
            self.st.put(pipe.wk(s, "copy.json"), json.dumps({**S.get_json(self.st, pipe.wk(s, "copy.json")), "title": "Other"}).encode())
            return real(*a)
        with mock.patch.object(book, "slots_taken", late):
            s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("held", []))

    def test_a_low_score_alone_is_booked_after_its_fix_round(self):
        self.ai(*self.good()[:4], {"say": K.craft(3.9)})
        self.assertEqual(self.go()["step"], "voiced")
        self.ai(self.scene(), {"say": K.panel()}, {"say": K.craft(3.8, honest=4)})
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"], len(FakePlatforms.world["yt"])), ("booked", 2, 1), s["log"])
        self.assertEqual(s["approved"]["craft_override"], "schedule it and learn")
        self.assertTrue(any("Craft score 3.8" in x for x in S.get_json(self.st, "lessons.json")))

    def test_a_fix_round_that_breaks_the_film_gives_the_first_one_back(self):
        self.ai(*self.good()[:4], {"say": K.craft(3.9, honest=4.2)})
        s = self.go()
        first = self.st.get(pipe.wk(s, "low/final.mp4"))
        self.ai({"error": "x"})
        self.go()
        self.ai({"error": "x"})
        s = self.go()
        self.assertEqual((s["step"], s["scene_v"]), ("judged", 1), s["log"])
        self.ai()
        s = self.go()
        self.assertEqual((s["step"], self.st.get(pipe.wk(s, "final.mp4"))), ("booked", first), s["log"])
        self.assertNotIn("was skipped", self.notices())
        # not when the second look finds something wrong with the story itself: that holds for the first film too
        self.tearDown(); self.setUp()
        self.ai(*self.good()[:4], {"say": K.craft(3.9, honest=4.2)})
        self.go()
        self.ai(self.scene(), {"say": K.panel()}, {"say": K.craft(4.5, [K.fault("wrong_fact", "words")])})
        self.assertEqual((self.go()["step"], FakePlatforms.world["yt"]), ("skipped", []))

    def test_judges_that_do_not_finish_never_bring_the_first_film_back(self):
        self.ai(*self.good()[:4], {"say": K.craft(3.9, honest=4.2)})
        self.assertEqual(self.go()["fallback"], 1)
        no = K.panel()
        no["gates"] = {**no["gates"], "facts_true": False}
        half = {k: v for k, v in K.craft(4.5).items() if k != "must_fix"}
        self.ai(self.scene(), {"say": no}, {"say": half}, {"say": half})
        s = self.go()
        for _ in range(4):
            if s["step"] in ("skipped", "booked"):
                break
            self.ai({"say": no}, {"say": half}, {"say": half})
            s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])

    def test_a_no_from_judges_that_never_ended_ends_the_short(self):
        no = K.panel()
        no["gates"] = {**no["gates"], "facts_true": False}
        ok, q = {"say": K.panel()}, {"quota": True}
        part = lambda **kw: {"say": {**K.craft(4.5, pops=[]), **kw}}       # pops=[]: listed frames without an answer
        cases = {"panel no, then the limit": [{"say": no}, q],
                 "craft gate": [ok, part(gates={**K.craft()["gates"], "safe": False})],
                 "honesty": [ok, part(scores={**K.craft(4.5)["scores"], "honest": 2})],
                 "wrong fact in the words": [ok, part(must_fix=[K.fault("wrong_fact", "words")])],
                 "issue is real, not in the list": [{"say": K.panel(trust_issues=["The caption says more than the film."])},
                                                    {"say": K.craft(4.5, answers=[{"id": "T1", "real": True, "why": "it does say more"}])}],
                 "one-frame fault, not in the list": [ok, {"say": K.craft(4.5, pops=[{"frame": f, "fault": True, "what": "an arm snaps"} for f in K.POPS])}]}
        for name, judges in cases.items():
            with self.subTest(name):
                self.tearDown(); self.setUp()
                self.ai(*self.good()[:3], *judges)
                s = self.go()
                self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])
                self.assertIn("never ended", self.notices())
        with self.subTest("on the second version, with a first one in hand"):
            self.tearDown(); self.setUp()
            self.ai(*self.good()[:4], {"say": K.craft(3.9, honest=4.2)})
            self.assertEqual(self.go()["fallback"], 1)
            self.ai(self.scene(), {"say": no}, q)
            s = self.go()
            self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])

    def test_a_no_counts_when_the_next_job_never_started(self):
        no = K.panel()
        no["gates"] = {**no["gates"], "facts_true": False}
        for judge, step in ((no, "skipped"), (K.panel(), "finished")):
            self.tearDown(); self.setUp()
            self.ai(*self.good()[:3], {"say": judge}, {"say": K.craft()})
            self.go(stop_after="judge")
            needs = {k: {"result": v} for k, v in {**self.res, "decide": "failure"}.items()}
            with mock.patch.dict(os.environ, {"NEEDS": json.dumps(needs)}):
                self.cmd("fail", "--num", self.state()["num"], "--box", self.r / "in")
            self.assertEqual(self.state()["step"], step, self.state()["log"])

    def test_a_clean_pause_at_the_judges_goes_on(self):
        self.ai(*self.good()[:3], {"say": K.panel()}, {"quota": True})
        self.assertEqual(self.go()["step"], "finished")
        a, b = self.later(30)
        with a, b:
            self.ai({"say": K.panel()}, {"say": K.craft()})
            s = self.go()
        self.assertEqual(s["step"], "booked", s["log"])

    def test_judges_who_vanished_never_bring_the_first_film_back(self):
        self.ai(*self.good()[:4], {"say": K.craft(3.9, honest=4.2)})
        self.go()
        self.ai(self.scene(), {"say": K.panel()}, {"say": K.craft()})
        self.assertEqual(self.go(stop_after="judge")["fallback"], 1)       # the run and its fail job are lost
        self.ai({"say": K.panel()}, {"say": K.craft(4.5, [K.fault("broken", "picture")])})
        s = self.go()
        self.assertEqual((s["step"], FakePlatforms.world["yt"]), ("skipped", []), s["log"])

    def test_the_last_half_hour_of_model_time_is_not_started(self):
        self.go(stop_after="reserve")
        s = pipe.load(self.st, 1)
        for left, fine in ((29, False), (30, True)):
            s.update(ai_calls=0, ai_minutes=pipe.AI_MINUTES - left)
            if fine:
                self.assertEqual(pipe.charge(self.st, s, "judge")["minutes"], 30)
            else:
                self.assertRaises(pipe.Stop, pipe.charge, self.st, s, "judge")

    def test_no_slot_before_the_first_one_that_is_ours(self):
        cfg = {"slots": {"zone": "Europe/Paris", "hours": [6], "lead_hours": 2, "not_before": "2026-12-28T06:00:00+01:00"}}
        at = lambda x: book.when(x)
        self.assertEqual(book.next_slot(at("2026-12-25T20:00:00+01:00"), set(), cfg), at("2026-12-28T06:00:00+01:00"))
        self.assertEqual(book.next_slot(at("2026-12-25T20:00:00+01:00"), {at("2026-12-28T06:00:00+01:00")}, cfg), at("2026-12-29T06:00:00+01:00"))
        self.assertEqual(book.next_slot(at("2027-01-05T05:00:00+01:00"), set(), cfg), at("2027-01-06T06:00:00+01:00"))

    def test_half_a_booking_is_finished_before_its_slot(self):
        self.ready()
        down = mock.patch.object(FakePlatforms, "fb_upload", side_effect=RuntimeError("Facebook answered 500"))
        with down:
            self.go()
            s = self.go()
        self.assertEqual(s["step"], "ready", s["log"])
        self.assertIn("only partly booked", self.notices())
        w = FakePlatforms.world
        slot = w["yt"][0]["publish_at"]
        w["calls"].clear()
        with mock.patch.object(pipe, "now", lambda: slot - dt.timedelta(hours=1)), mock.patch.object(book, "now", lambda: slot - dt.timedelta(hours=1)):
            s = self.go()
        self.assertEqual((s["step"], len(w["yt"]), len(w["fb"]), len(w["releases"])), ("booked", 1, 1, 1), s["log"])
        self.assertFalse({"yt_insert", "yt_set", "fb_start"} & set(w["calls"]))

    def test_held_shorts_that_stop_the_studio_are_told(self):
        for i in range(3):
            pipe.save(self.st, {"num": i + 1, "id": f"c000{i + 1}", "step": "held", "created": "2020-01-01T00:00:00+00:00"})
        _, o = self.cmd_reserve()
        self.assertEqual(o["stage"], "none")
        self.assertIn("on hold", o["alert"])
        self.assertEqual(self.cmd_reserve()[1]["alert"], "")               # once a day
        a, b = self.later(25)
        with a, b:
            self.assertIn("c0002", self.cmd_reserve()[1]["alert"])

    def cmd_reserve(self):
        self.r = self.d / "rr"
        self.r.mkdir(exist_ok=True)
        return self.cmd("reserve", "--out", self.r / "o")

    def test_every_claim_needs_its_own_source(self):
        p, ok = K.script(), K.FACT["checked"]
        ids = [i for i, _ in C.claims(p)]
        self.assertEqual(ids, ["F1", "R1", "R2", "BUST", "SCIENCE", "FIX", "DESCRIPTION", "L4", "L7"])
        self.assertEqual(C.fact_errors(p, K.FACT, K.CFG), [])
        swap = lambda i, **kw: [{**x, **kw} if n == i else x for n, x in enumerate(ok)]
        for bad in ([{**ok[0], "id": "the moon is far away"}], ok[1:], ok + ok[:1], swap(0, id="F2"), swap(1, working=""), swap(1, quote=""),
                    swap(1, working="nine a second"), swap(3, holds=False), swap(8, url="https://blog.example/x")):
            self.assertTrue(C.fact_errors(p, {**K.FACT, "checked": bad}, K.CFG), bad)
        long = C.fact_errors(p, {**K.FACT, "checked": swap(0, quote=ok[0]["quote"] + " word" * 31)}, K.CFG)
        self.assertEqual(len(long), 1)
        self.assertRegex(long[0], "are 3[0-9]+, and 1 to 25 are allowed, so split this claim")
        fill = lambda q, n: q + " word" * (n - len(C.words(q)))
        for n, bad in ((25, 0), (26, 0), (30, 0), (31, 1)):
            self.assertEqual(len(C.fact_errors(p, {**K.FACT, "checked": swap(0, quote=fill(ok[0]["quote"], n))}, K.CFG)), bad, n)
        for n, bad in ((14, []), (18, []), (19, ["fact 1: its quote has 19 words; keep each quote to 14"])):
            q = K.script()
            q["facts"][0]["quote"] = fill(q["facts"][0]["quote"], n)
            self.assertEqual(C.script_errors(q, K.CFG, []), bad, n)
        self.ai(*[{"say": x} for _ in range(3) for x in (p, {**K.FACT, "checked": ok[:1]})][:5])
        self.assertEqual((self.go()["step"], self.state()["attempts"]), ("reserved", {"write": 1}))

    def test_a_number_on_a_card_must_be_a_checked_one(self):
        cards = json.loads(json.dumps(K.OVERLAYS))
        C.card_numbers(cards, K.script())
        cards["cards"][0]["sub"] = "ninety times faster"
        with self.assertRaises(C.Bad):
            C.card_numbers(cards, K.script())
        self.ai(*self.good()[:2], self.scene(**{"overlays.json": json.dumps(cards)}))
        s = self.go()
        self.assertEqual((s["step"], s["attempts"]), ("voiced", {"scene@1": 1}))

    def test_only_true_means_on(self):
        for x in ("false", "true", 1, [1], None):
            pipe.wj(self.d / "studio.json", {**self.set, "enabled": x})
            self.assertIs(pipe.settings()["enabled"], False)
        pipe.wj(self.d / "studio.json", self.set)
        self.assertIs(pipe.settings()["enabled"], True)

    def test_the_owners_exceptions_are_not_for_the_cloud(self):
        p = K.script()
        p["lines"][0]["text"] = "Does nothing beat a boat? Nothing ever does!"
        self.assertTrue(any("question" in x for x in C.script_errors(p, K.CFG, [])))
        old = C.lines_json(K.script(), K.CFG)
        new = json.loads(K.scene_files(old)["lines.json"])
        new["template"].update(question_opening_ok="because", reveal_from=2)
        with self.assertRaisesRegex(C.Bad, "question_opening_ok, reveal_from"):
            C.timing(old, {**new, "question_opening_ok": 2, "reveal_from": 2})
        out = json.dumps(C.timing(old, new))
        self.assertNotIn("question_opening_ok", out)
        self.assertNotIn("reveal_from", out)
        new["events"]["reveal_start"] = new["template"]["reveal"]["t0"] = 5.0
        self.ai(*self.good()[:2], self.scene(**{"lines.json": json.dumps(new)}))
        s = self.go()
        self.assertEqual(s["step"], "voiced")
        self.assertIn("the reveal starts at 5.00 s", s["scene_problem"])

    # ---- hostile or broken bundles
    def test_boxes(self):
        os.environ["GITHUB_RUN_ID"] = "7"
        a = self.d / "a"
        a.mkdir()
        (a / "x.txt").write_text("hello")
        box.send(a, self.d / "h", "scene")
        raw = (self.d / "h" / "in.box").read_bytes()
        self.assertNotIn(b"hello", raw)
        got = lambda **k: box.receive(self.d / "h", self.d / "b", k.get("stage", "scene"), self.d / "k", self.d / "o")
        self.assertEqual(got(), ["x.txt"])
        with self.assertRaises(box.BadBox):
            got(stage="judge")                                            # sealed for another job
        os.environ["GITHUB_RUN_ID"] = "8"
        with self.assertRaises(box.BadBox):
            got()                                                         # or another run
        os.environ["GITHUB_RUN_ID"] = "7"
        for bad in (raw[:-9], raw[:30] + bytes([raw[30] ^ 1]) + raw[31:], b"", b"zip"):
            (self.d / "h" / "in.box").write_bytes(bad)
            with self.assertRaises(box.BadBox):
                got()

    def test_hostile_archives(self):
        import tarfile

        def tar(name, kind=tarfile.REGTYPE, size=1, link=""):
            b = io.BytesIO()
            with tarfile.open(fileobj=b, mode="w") as tf:
                m = tarfile.TarInfo(name)
                m.type, m.size, m.linkname = kind, size if kind == tarfile.REGTYPE else 0, link
                tf.addfile(m, io.BytesIO(b"x" * size) if kind == tarfile.REGTYPE else None)
            return b.getvalue()
        for t in (tar("../evil"), tar("/etc/x"), tar("a/../../b"), tar("C:/x"), tar("lnk", tarfile.SYMTYPE, link="/etc/passwd"),
                  tar("dev", tarfile.CHRTYPE), tar(".hidden"), tar("a\\b"), b"not a tar at all" * 99):
            with self.assertRaises(box.BadBox):
                box.unpack(t, self.d / "u")
        with self.assertRaises(box.BadBox):
            box.unpack(tar("big", size=2000), self.d / "u", max_bytes=1000)

    def test_ai_files_are_data(self):
        for text in ("[1", "[" * 200000, '{"a": NaN}'):
            f = self.d / "x.json"
            f.write_text(text)
            with self.assertRaises(C.Bad):
                C.json_file(f)
        L = C.lines_json(K.script(), K.CFG)
        (self.d / "o.json").write_text(json.dumps({"cards": "all of them"}))
        for film in ({"pass": True, "end": 99, "fast": [], "cuts": [1]}, {"pass": False, "end": 111, "fast": [], "cuts": [1]},
                     {"pass": True, "end": 111, "fast": [[5, 9999]], "cuts": [1]}, {"pass": True, "end": 111, "fast": [["a", 1]], "cuts": [1]}, []):
            with self.assertRaises(C.Bad):
                C.spans(film, 111)

    def test_script_rules(self):
        ok = K.script()
        self.assertEqual(C.script_errors(ok, K.CFG, []), [])
        L = ok["lines"]
        for change in ({"title": "Why Did Bo Paint the Lighthouse"}, {"hashtags": [f"#t{i}" for i in range(6)]}, {"caption": "A line " + chr(0x2014) + " and more?"},
                       {"description": "This is fan-made, not affiliated with anyone at all, just for fun."}, {"lines": L[:5]},
                       {"lines": [{**L[0], "who": "Zed"}] + L[1:]}, {"facts": [{**ok["facts"][0], "url": "https://blog.example/x"}]}):
            with self.subTest(change=list(change)):
                try:
                    agent.check({**ok, **change}, C.script_schema(K.CFG))
                    bad = C.script_errors({**ok, **change}, K.CFG, ["Why Did Bo Paint the Lighthouse"])
                except agent.Failed as e:
                    bad = [str(e)]
                self.assertTrue(bad)


if __name__ == "__main__":
    unittest.main()
