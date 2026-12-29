"""The cross-poster on made-up platforms: a lost answer, a clear no or a failed save never puts a Short up twice."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import social  # noqa: E402

PAST = "2026-01-01T00:00:00+00:00"


class Platform:
    """Post for Me as it behaves: `answer` is what the caller gets, `made` says whether the post exists anyway."""

    def __init__(self):
        self.posts, self.answer, self.made, self.ok, self.listed, self.wild = [], None, True, True, True, False

    def __call__(self, method, path, body=None):
        if path == "/media/create-upload-url":
            return {"upload_url": "http://127.0.0.1:9/x", "media_url": "m"}
        if method == "POST":
            if self.made:
                self.posts.append({"id": f"sp{len(self.posts) + 1}", "external_id": body.get("external_id")})
            if self.answer:
                raise self.answer
            return dict(self.posts[-1])
        if path.startswith("/social-posts?external_id="):
            return {"data": [x for x in self.posts if self.listed and (self.wild or x["external_id"] == path.split("=")[1])]}
        return {"data": [{"success": self.ok, "error": "no", "platform_data": {"id": "t", "url": "u"}}]}


class Social(unittest.TestCase):
    def setUp(self):
        self.state, self.told, self.saves, self.pfm = {}, [], [], Platform()
        self.save_ok = True

        def gh(*a):
            (Path(a[a.index("--dir") + 1]) / "video.mp4").write_bytes(b"film")

        def save(*a):
            self.saves.append(__import__("copy").deepcopy(self.state))
            return self.save_ok
        for name, new in {"load_state": lambda: self.state, "save": save, "gh": gh, "pfm": self.pfm, "alarm": lambda *a: None,
                          "telegram": lambda x: self.told.append(x) or True, "tiktok_account": lambda: {"id": "a"},
                          "due_posts": lambda: [{"id": "c1", "tag": "t", "at": PAST, "title": "T", "caption": "c"}],
                          "instagram_reel": lambda v, c, st: {"id": "1", "url": None}}.items():
            p = mock.patch.object(social, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(social.urllib.request, "urlopen", mock.MagicMock())
        p.start()
        self.addCleanup(p.stop)

    def go(self, runs=1):
        for _ in range(runs):
            self.state.get("c1", {}).pop("tiktok_next", None)
            social.run()
        return self.state["c1"]

    def test_normal_success_posts_once(self):
        st = self.go(3)
        self.assertEqual((len(self.pfm.posts), st["tiktok"]["id"]), (1, "t"))

    def test_a_refused_reel_is_due_again_at_the_next_half_hourly_run(self):
        began = social.dt.datetime.now(social.dt.timezone.utc)
        with mock.patch.object(social, "instagram_reel", mock.Mock(side_effect=RuntimeError("HTTP 400 from x"))):
            st = self.go()
        after = lambda m: social.backoff_ok(st, "instagram", began + social.dt.timedelta(minutes=m))
        self.assertEqual((st["instagram_tries"], after(20), after(29.5)), (1, False, True))

    def test_the_mark_is_saved_before_the_post_is_asked_for(self):
        seen = []
        real = self.pfm.__call__
        with mock.patch.object(social, "pfm", lambda m, p, b=None: (seen.append(self.saves[-1]["c1"].get("tt_sent") == b.get("external_id", "none")) if p == "/social-posts" else None) or real(m, p, b)):
            self.go()
        self.assertEqual(seen, [True])

    def test_a_lost_answer_is_looked_up_and_never_asked_again(self):
        for error in (TimeoutError("cut off"), RuntimeError("HTTP 500 from x"), RuntimeError("HTTP 408 from x")):
            with self.subTest(str(error)):
                self.state.clear(); self.pfm.posts.clear()
                self.pfm.answer = error
                self.assertNotIn("tiktok", self.go())
                self.pfm.answer = None
                self.assertEqual(self.go(3)["tiktok"]["id"], "t")
                self.assertEqual(len(self.pfm.posts), 1)

    def test_a_lost_post_that_is_not_listed_asks_a_person_once(self):
        for wild in (False, True):          # wild: a list that ignores the filter must not hand over another Short's post
            with self.subTest(wild=wild):
                self.state.clear(); self.told.clear()
                self.pfm.posts[:] = [{"id": "other", "external_id": "else"}]
                self.pfm.answer, self.pfm.made, self.pfm.wild = TimeoutError("cut off"), False, wild
                self.go()
                self.pfm.answer, self.pfm.made = None, True
                st = self.go(12)
                self.assertEqual(len(self.pfm.posts), 1)
                self.assertNotIn("tiktok", st)
                self.assertEqual(sum("Look at the TikTok account" in x for x in self.told), 1)

    def test_a_second_loss_after_a_person_reset_it_is_told_too(self):
        self.pfm.answer, self.pfm.made = TimeoutError("cut off"), False
        self.go(3)
        for k in ("tt_sent", "tiktok_tries", "tiktok_next"):
            self.state["c1"].pop(k, None)
        self.go(3)
        self.assertEqual(sum("Look at the TikTok account" in x for x in self.told), 2)

    def test_a_loss_on_the_last_try_is_still_looked_up(self):
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.state.clear(); self.told.clear(); self.pfm.posts.clear()
                self.pfm.answer, self.pfm.made = RuntimeError("HTTP 400 from x"), False
                self.go(social.MAX_TRIES - 1)
                self.pfm.answer, self.pfm.made, self.pfm.listed = TimeoutError("cut off"), True, listed
                self.go()
                self.pfm.answer = None
                self.assertEqual("tiktok" in self.go(4), listed)
                self.assertEqual((len(self.pfm.posts), sum("Look at the TikTok account" in x for x in self.told)), (1, 0 if listed else 1))

    def test_what_the_person_is_told_when_the_tries_run_out(self):
        for case in ("lost", "lookup breaks", "result is slow"):
            with self.subTest(case):
                self.state.clear(); self.told.clear(); self.pfm.posts.clear()
                self.state["c1"] = {"tiktok_tries": social.MAX_TRIES - 1}
                self.pfm.answer, self.pfm.listed = TimeoutError("cut off"), case != "lost"
                self.go()
                self.assertIn("next try", self.told[-1])               # there really is one: it looks the post up
                self.pfm.answer = None

                def pfm(m, p, b=None):
                    if case == "lookup breaks" and "external_id" in p:
                        raise RuntimeError("HTTP 500 from x")
                    return {"data": []} if case == "result is slow" and "results" in p else self.pfm(m, p, b)
                with mock.patch.object(social, "pfm", pfm), mock.patch.object(social.time, "sleep", lambda s: None):
                    self.go(5)
                self.assertNotIn("next try", self.told[-1])
                self.assertIn("ook at the", self.told[-1])
                self.assertIn("account", self.told[-1])
                self.assertEqual((len(self.pfm.posts), "tiktok" in self.state["c1"]), (1, False))

    def test_a_cut_line_while_sending_keeps_the_mark(self):
        for why in (TimeoutError(), ConnectionResetError()):
            with self.subTest(type(why).__name__):
                self.state.clear(); self.pfm.posts.clear()
                self.pfm.answer = social.urllib.error.URLError(why)
                self.assertIn("tt_sent", self.go())
                self.pfm.answer = None
                self.assertIn("tiktok", self.go())
                self.assertEqual(len(self.pfm.posts), 1)

    def test_a_request_that_never_left_is_tried_again(self):
        for why in (ConnectionRefusedError(), social.socket.gaierror()):
            with self.subTest(type(why).__name__):
                self.state.clear(); self.pfm.posts.clear()
                self.pfm.answer, self.pfm.made = social.urllib.error.URLError(why), False
                self.assertNotIn("tt_sent", self.go())
                self.pfm.answer, self.pfm.made = None, True
                self.assertIn("tiktok", self.go())
                self.assertEqual(len(self.pfm.posts), 1)

    def test_a_clear_no_is_tried_again(self):
        self.pfm.answer, self.pfm.made = RuntimeError("HTTP 400 from x"), False
        self.assertNotIn("tt_sent", self.go())
        self.pfm.answer, self.pfm.made = None, True
        self.assertIn("tiktok", self.go())
        self.assertEqual(len(self.pfm.posts), 1)

    def test_a_post_tiktok_refused_gets_a_new_reference(self):
        self.pfm.ok = False
        self.go()
        self.pfm.ok = True
        self.assertIn("tiktok", self.go())
        self.assertEqual(len({x["external_id"] for x in self.pfm.posts}), 2)

    def test_a_save_that_breaks_leaves_no_mark(self):
        with mock.patch.object(social, "must_save", mock.Mock(side_effect=OSError("disk"))):
            self.assertNotIn("tt_sent", self.go())
        self.assertEqual(self.pfm.posts, [])

    def test_no_saved_mark_no_post(self):
        self.save_ok = False
        self.assertNotIn("tt_sent", self.go())
        self.assertEqual(self.pfm.posts, [])
        self.save_ok = True
        self.go(2)
        self.assertEqual(len(self.pfm.posts), 1)


class Instagram(unittest.TestCase):
    def test_an_unsaved_container_is_not_published(self):
        asked = []

        def req(url, data=None, **k):
            asked.append(url)
            return {"id": "9", "uri": "http://127.0.0.1:9/x", "status_code": "FINISHED"}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(social, "req", req), mock.patch.object(social, "env", lambda k: "x"):
            v = Path(t) / "v.mp4"
            v.write_bytes(b"x")
            with mock.patch.object(social, "save", lambda *a: False):
                self.assertRaises(RuntimeError, social.instagram_reel, v, "c", {})
            self.assertFalse([u for u in asked if "media_publish" in u])
            with mock.patch.object(social, "save", lambda *a: True):
                social.instagram_reel(v, "c", {})
            self.assertEqual(len([u for u in asked if "media_publish" in u]), 1)


class Save(unittest.TestCase):
    def test_says_whether_the_push_went_through(self):
        for bad, want in ((None, True), ("add", False), ("commit", False), ("push", False), ("diff", False)):
            def git(a, **k):              # a commit that failed leaves nothing for the pull to replay, so git refuses there
                step = next(x for x in ("add", "diff", "commit", "pull", "push") if x in a)
                return mock.Mock(returncode=(0 if bad == "diff" else 1) if step == "diff" else int(step == bad or (bad == "commit" and step == "pull")))
            with self.subTest(bad), tempfile.TemporaryDirectory() as t, mock.patch.dict(social.os.environ, {"GITHUB_ACTIONS": "true"}), \
                    mock.patch.object(social, "STATE", Path(t) / "s"), mock.patch.object(social, "_crypt", lambda b, d: b), mock.patch.object(social, "_LAST", ""), \
                    mock.patch.object(social, "S", {"a": 1}), mock.patch.object(social.subprocess, "run", git), mock.patch.object(social.time, "sleep", lambda s: None):
                self.assertIs(social.save(), want)


if __name__ == "__main__":
    unittest.main()
