"""Reads studio.yml and asserts who can see what."""
import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RAW = (ROOT / ".github/workflows/studio.yml").read_text(encoding="utf-8")
W = yaml.safe_load(RAW)
JOBS = W["jobs"]
STORE = {"B2_KEY_ID", "B2_APP_KEY", "B2_BUCKET", "STATE_KEY"}
POST = {"YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "META_PAGE_ID", "META_PAGE_ACCESS_TOKEN"}
TELL = {"TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NOTICE_LABEL"}
AI = {"CLAUDE_CODE_OAUTH_TOKEN", "SUBSCRIPTION_DISPATCH_TOKEN"}


def secrets_in(x):
    s = json.dumps(x)
    got = set(re.findall(r"secrets\.(\w+)", s))
    if "github.token" in s:
        got.add("GITHUB")
    return got


def step(job, name):
    return next(s for s in JOBS[job]["steps"] if s.get("name") == name)


class Workflow(unittest.TestCase):
    def test_exactly_who_holds_what(self):
        want = {"reserve": STORE | {"GITHUB"}, "alert": TELL, "write": AI | {"STATE_KEY"}, "plan": STORE, "voice": {"STATE_KEY"}, "pick": STORE,
                "scene": {"CLAUDE_CODE_OAUTH_TOKEN", "STATE_KEY"}, "stage": STORE, "render": {"STATE_KEY"}, "finish": STORE,
                "judge": AI | {"STATE_KEY"}, "decide": STORE, "book": STORE | POST | TELL | {"GITHUB"}, "book_dry": STORE, "fail": STORE | TELL}
        self.assertEqual({j: secrets_in(v) for j, v in JOBS.items()}, want)

    def test_no_secret_reaches_ai_or_its_code(self):
        self.assertEqual(secrets_in(step("scene", "Build the scene")), {"CLAUDE_CODE_OAUTH_TOKEN"})
        self.assertEqual(secrets_in(step("write", "Write and check the facts")), AI)
        self.assertEqual(secrets_in(step("judge", "Judge")), AI)
        for j in ("voice", "render", "scene", "write", "judge"):
            seen_open = False
            for s in JOBS[j]["steps"]:
                if s.get("name") == "Open the bundle":
                    seen_open = True
                    self.assertEqual(secrets_in(s), {"STATE_KEY"})
                elif s.get("name") not in ("Build the scene", "Write and check the facts", "Judge"):
                    self.assertEqual(secrets_in(s), set(), (j, s.get("name")))
            self.assertTrue(seen_open)
            self.assertFalse(secrets_in({k: v for k, v in JOBS[j].items() if k != "steps"}))
        self.assertFalse(secrets_in(W.get("env", {})))

    def test_ai_code_runs_only_in_the_sandbox(self):
        for ln in step("render", "Build, check and render")["run"].splitlines():
            if "scene-" in ln or "sound.py" in ln:
                self.assertRegex(ln, r'sandbox\.sh run .*>> "\$log" 2>&1 \|\|')       # and its words stay out of the public log
        for j, v in JOBS.items():
            for s in v["steps"]:
                for ln in s.get("run", "").splitlines():
                    if re.search(r"tts-|ears-|voices\.py|venv", ln):
                        self.assertRegex(ln, r"sandbox\.sh (net|run) ", j)
                        self.assertFalse(secrets_in(s))
        for j, v in JOBS.items():
            if j not in ("scene", "render"):
                self.assertNotIn("scene.py", json.dumps(v))

    def test_failures_are_never_hidden_by_a_pipe(self):
        for j, v in JOBS.items():
            for s in v["steps"]:
                self.assertNotRegex(s.get("run", ""), r"\|\s*(grep|tee|tail|head)", (j, s.get("name")))

    def test_permissions_and_checkout(self):
        self.assertEqual(W["permissions"], {})
        for j, v in JOBS.items():
            self.assertEqual(v["permissions"], {"contents": "write" if j in ("reserve", "book") else "read"}, j)
            self.assertTrue(v["timeout-minutes"] <= 350)
            for s in v["steps"]:
                if str(s.get("uses", "")).startswith("actions/checkout"):
                    self.assertIs(s["with"]["persist-credentials"], False)
                self.assertNotIn("cache", str(s.get("uses", "")))
        self.assertNotIn("pull_request", RAW)

    def test_limits_and_names(self):
        self.assertEqual(JOBS["render"]["strategy"]["max-parallel"], 12)
        self.assertEqual(JOBS["voice"]["strategy"]["max-parallel"], 5)
        self.assertIn("[no-post]", W["run-name"])
        self.assertTrue(W["run-name"].strip().startswith("${{ inputs.dry_run && '[no-post] '"))
        self.assertIn("!inputs.dry_run", JOBS["book"]["if"])
        self.assertIs(W["concurrency"]["cancel-in-progress"], False)
        on = W.get("on", W.get(True))
        self.assertEqual(set(on), {"schedule", "workflow_dispatch"})
        self.assertEqual(on["schedule"], [{"cron": "23 * * * *"}])
        self.assertEqual(json.loads((ROOT / "studio.json").read_text()),
                         {"enabled": True, "new_per_day": 3, "waiting_max": 6, "day_minutes": 400, "takes": 5, "render_jobs": 12})

    def test_inputs_never_enter_a_shell_line(self):
        for v in JOBS.values():
            for s in v["steps"]:
                self.assertNotRegex(s.get("run", ""), r"\$\{\{\s*(inputs|github\.event|secrets)")

    def test_every_step_after_an_ai_step_is_sealed_without_a_secret(self):
        for j in ("voice", "render", "scene", "write", "judge"):
            names = [s.get("name") for s in JOBS[j]["steps"]]
            self.assertLess(names.index("Open the bundle"), names.index("Seal the results"))
            self.assertEqual(step(j, "Seal the results")["if"], "always()")
            self.assertRegex(step(j, "Seal the results")["run"], r"^env -i PATH=/usr/bin:/bin \S+ /usr/bin/python3 -I studio/box\.py seal")
            if j in ("voice", "render", "scene"):
                walls = next(i for i, n in enumerate(names) if n and n.startswith("Walls for"))
                self.assertLess(walls, names.index("Open the bundle"))
                self.assertEqual(names.index("Close the sandbox") + 1, names.index("Seal the results"))

    def test_nothing_is_uploaded_without_the_last_look(self):
        n = 0
        for j, v in JOBS.items():
            for i, s in enumerate(v["steps"]):
                if "upload-artifact" in str(s.get("uses", "")):
                    n += 1
                    look = v["steps"][i - 1]
                    self.assertEqual((look["id"], s["with"]["path"]), ("sealed", "out"), j)
                    self.assertIn("-I studio/box.py verify --out out", look["run"])
                    self.assertIn("steps.sealed.outcome == 'success'", s["if"])
                    self.assertNotIn("continue-on-error", look)
        self.assertEqual(n, 10)

    def test_everything_from_outside_is_pinned(self):
        for v in JOBS.values():
            for s in v["steps"]:
                if "uses" in s:
                    self.assertRegex(s["uses"], r"^actions/[\w-]+@[0-9a-f]{40}$")
                if s.get("with", {}).get("python-version"):
                    self.assertEqual(s["with"]["python-version"], "3.11")
                for ln in s.get("run", "").splitlines():
                    if "pip install" in ln:
                        self.assertIn("--require-hashes --only-binary=:all: -r studio/requirements/", ln)
                    self.assertNotRegex(ln, r"apt-get|npm |curl ")

    def test_a_waiting_test_run_is_not_replaced_and_an_early_crash_is_told(self):
        self.assertIn("inputs.dry_run && '-no-post'", W["concurrency"]["group"])
        self.assertIn("always()", JOBS["alert"]["if"])
        self.assertIn("needs.reserve.outputs.num == '' && contains(fromJSON('[\"failure\", \"cancelled\"]'), needs.reserve.result)", JOBS["alert"]["if"])
        self.assertIn("before it had picked a film", step("alert", "Tell the owner")["env"]["ALERT"])

    def test_fail_job_sees_every_job(self):
        self.assertEqual(set(JOBS["fail"]["needs"]), set(JOBS) - {"alert", "fail"})

    def test_the_poster_starts_the_film_maker_with_no_secret(self):
        poster = yaml.safe_load((ROOT / ".github/workflows/social.yml").read_text(encoding="utf-8"))
        self.assertNotIn("env", poster)
        wake = poster["jobs"]["wake"]
        self.assertEqual(wake["permissions"], {"actions": "write"})
        self.assertEqual(secrets_in(wake), {"GITHUB"})
        self.assertNotIn("actions", poster["permissions"])
        self.assertIn("!inputs.dry_run", wake["if"])
        self.assertNotIn("needs", wake)                       # a failed post must not stop the film maker, nor the other way round
        self.assertEqual([s for s in wake["steps"] if "uses" in s], [])
        for s in wake["steps"]:
            self.assertNotRegex(s["run"], r"\$\{\{")


if __name__ == "__main__":
    unittest.main()
