"""One Short, from idea to booked, in the cloud. Each command is one job or step of .github/workflows/studio.yml.

Trusted jobs (reserve, plan, pick, stage, finish, decide, book, fail) hold the private store's keys and never run anything
an AI wrote. AI and render jobs (write, voice, scene, render, judge) hold at most the Claude login; they get a sealed bundle
and give a sealed bundle back, and what comes back is untrusted data (checks.py). See box.py for the seals.

State of each Short: work/<num>/state.json. Steps:
  reserved > written > voiced > scened > framed > finished > judged > ready > booked      (or skipped, or held)
Every tick resumes the oldest open Short from its last finished step. A step gets two tries; a confirmed usage limit is not
a try, but it may stop a stage only PAUSES times. A low score alone never drops a Short; anything wrong, unsafe, misleading,
copied or broken always does, whatever its average. Nothing private is ever printed: scripts, scores, prompts and reasons go to the store and to the private notice.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import io
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import agent  # noqa: E402
import box  # noqa: E402
import checks as C  # noqa: E402
import store as S  # noqa: E402

ATTEMPTS = 2            # tries per step
AI_CALLS = 14           # AI calls per Short, hard cap (a normal Short needs 5); a call that met the usage limit counts too
AI_MINUTES = 720        # minutes of model time per Short, hard cap
PAUSES = 3              # waits for a usage limit per stage; at the next one the Short is dropped
BOOK_TRIES = 8          # tries to finish a booking once YouTube has the film, while its slot is still ahead
RENDERS = 2             # render runs per scene version
FIX_ROUNDS = 1          # trips back to the scene builder per Short
WRITE_ROUNDS = 3        # writer answers per write job, at most
CHECK_ROUNDS = 2        # fact-check answers per write job, at most
STAGE_CALLS = {"write": WRITE_ROUNDS + CHECK_ROUNDS + 1, "scene": 1, "judge": 3}      # the extra one: Claude's refusal before a hand-over
LEAST_CALLS = {**STAGE_CALLS, "judge": 2}       # judging needs its two answers; the spare one for a hand-over may be missing near the cap
LEAST_MINUTES = 30      # no AI stage starts with less
STAGE_MINUTES = {"write": 170, "scene": 280, "judge": 110}
VIEWERS = 12
FPS = 60
CRAFT_PASS = 4.0
PAUSE_HOURS = 3         # after a confirmed usage limit
STALL_HOURS = 24
NEW_COPY = ("`new_copy`: when a must-fix has `where` copy, give the whole corrected title and caption here, true to what the film shows "
            "and to the checked facts, in the same style, with no new claim, no number that is not already there, no hashtag and no dash. "
            "Leave a text that is right as an empty string, and leave both empty when no must-fix has `where` copy. They stand now as: ")
WHO_IS_THERE = ("\n\n## Who is in the picture proves the rule\nPut in each shot only the characters its plan names. When the film says a place is "
                "empty, far away or unloaded, nobody stands there, not even the one who explains it, and no clock or count on screen may "
                "do the opposite of what is being said.\n\n## Four files leave this folder\nOnly scene.py, sound.py, overlays.json and "
                "lines.json go to the machines that render. Any other file you make is gone there, so keep every helper inside scene.py or "
                "sound.py, and let sound.py read only what was given to you or what scene.py writes while it builds. kit/lib is fresh there too. `scene-check` "
                "sets your other files aside while it runs, so let it finish before you do anything else.\n")
WHO_DOES_IT = ("\n\n## Before you answer\nRead the title and the caption against `shots`: each action in them must be done by the character "
               "who does it on screen. A film whose title credits the wrong character is refused.")
NEXT = {"reserved": "write", "written": "voice", "voiced": "scene", "scened": "render", "framed": "finish",
        "finished": "judge", "judged": "decide", "ready": "book"}
SCORE_ERRORS = [
    r"^Virality Score \d+(\.\d+)? below pass \d+(\.\d+)?$",
    r"^brain-system sub-score below \d+(\.\d+)?: [\w -]+ \d+(\.\d+)?(, [\w -]+ \d+(\.\d+)?)*$",
    r"^below floor \d+(\.\d+)?: [\w-]+(, [\w-]+)*$",
    r"^fix round must not score lower: .*$",
    r"^score must rise: \d+(\.\d+)? is below the channel bar .*$",
]


class Stop(Exception):
    """This Short cannot go on: skip it now, another try cannot help."""


class Problem(Exception):
    """A counted failure."""


def now():
    return dt.datetime.now(dt.timezone.utc)


def rj(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def wj(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def out_var(**kw):
    gh = os.environ.get("GITHUB_OUTPUT")
    for k, v in kw.items():
        print(f"{k}={v}")
        if gh:
            with open(gh, "a", encoding="utf-8") as f:
                f.write(f"{k}={v}\n")


def settings():
    d = {"enabled": False, "new_per_day": 1, "waiting_max": 3, "day_minutes": 400, "takes": 5, "render_jobs": 12}
    try:
        d.update(json.loads((Path(os.environ.get("PP_SETTINGS") or REPO / "studio.json")).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        print("studio.json cannot be read, so the studio stays off")
        d["enabled"] = False
    if d["enabled"] is not True:                # only the word true, never "true", "false" or 1
        d["enabled"] = False
    d["render_jobs"] = max(1, min(12, int(d["render_jobs"])))
    d["takes"] = max(1, min(8, int(d["takes"])))
    return d


def dry():
    return os.environ.get("PP_DRY") == "1"


# ------------------------------------------------------------------ state
def wk(s, name):
    return f"work/{s['num']:04d}/{name}"


def items(st):
    return sorted((S.get_json(st, k) for k in st.list("work/") if re.fullmatch(r"work/\d{4,}/state\.json", k)),
                  key=lambda x: x["num"])


def save(st, s):
    s["updated"] = now().isoformat()
    S.put_json(st, wk(s, "state.json"), s)


def load(st, num):
    s = S.get_json(st, f"work/{int(num):04d}/state.json")
    if not s:
        raise Problem("this Short is not in the store")
    return s


def log(s, text):
    s["log"] = (s.get("log") or [])[-60:] + [f"{now().isoformat(timespec='seconds')} {text[:400]}"]


def cur():
    return os.environ.get("PP_NUM", "")


def forget(st, s, prefix):
    """Remove large work files that are not needed any more. Never stops the work."""
    for k in st.list(wk(s, prefix)):
        try:
            st.delete(k)
        except Exception as e:
            print("could not remove an old work file:", type(e).__name__)


# ------------------------------------------------------------------ the private kit
def kit(st, dest) -> Path:
    """The kit, only if it is exactly the one pinned in the repo variable KIT_SHA."""
    want = os.environ.get("KIT_SHA", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        raise Problem("KIT_SHA is not set")
    f = Path(dest).with_suffix(".tar")
    raw = S.PREFIX
    try:
        S.PREFIX = S.KIT_PREFIX          # dry runs use the same kit
        ok = st.download(f"kit/{want}.tar", f)
    finally:
        S.PREFIX = raw
    if not ok:
        raise Problem("the pinned kit is not in the store")
    if S.sha256(f) != want:
        raise Problem("the kit is not the pinned one; refusing to use it")
    box.unpack(f.read_bytes(), dest)
    f.unlink()
    return Path(dest)


def cfg_of(k):
    return rj(Path(k) / "config.json")


def put_tree(src, dst, names=None):
    src, dst = Path(src), Path(dst)
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src).as_posix()
        if p.is_file() and (names is None or any(rel == n or rel.startswith(n + "/") for n in names)):
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dst / rel)


# ------------------------------------------------------------------ hand-outs: what each AI or render job gets
def lib_sums(folder):
    """sha256sum's own format for every file of the kit's library. Blender leaves __pycache__ behind; that is not counted."""
    links = [p.name for p in Path(folder).rglob("*") if p.is_symlink() or not (p.is_file() or p.is_dir())]
    if links:          # never followed: the builder could point one anywhere
        raise agent.Failed(f"kit/lib holds something that is not a plain file: {links[0]}")
    return "".join(f"{S.sha256(p)}  {p.relative_to(folder).as_posix()}\n" for p in sorted(Path(folder).rglob("*"))
                   if p.is_file() and "__pycache__" not in p.parts)


def budget_left(s, stage):
    """The AI calls and minutes this stage may use. A scene leaves what judging it takes, at every try: a film that nobody
    could judge is not worth building."""
    calls, minutes = AI_CALLS - s["ai_calls"], AI_MINUTES - s.get("ai_minutes", 0)
    return (calls - LEAST_CALLS["judge"], minutes - LEAST_MINUTES) if stage == "scene" else (calls, minutes)


def affords(s, stage):
    calls, minutes = budget_left(s, stage)
    return calls >= LEAST_CALLS[stage] and minutes >= LEAST_MINUTES


def can_mend(s, stage="scene"):
    """Is there a fix round left, and enough AI calls and minutes to do it and to judge what comes out of it?"""
    return s["fix_rounds"] < FIX_ROUNDS and affords(s, stage)


def charge(st, s, stage):
    """Take the stage's AI calls and minutes out of the Short's budget before the job starts; settle() gives back what it did
    not use. Returns what the job may use."""
    calls, left = budget_left(s, stage)
    need = min(STAGE_CALLS[stage], calls)
    if need < LEAST_CALLS[stage]:
        raise Stop(f"the cap of {AI_CALLS} AI calls would be passed")
    if left < LEAST_MINUTES:
        raise Stop(f"the cap of {AI_MINUTES} minutes of model time is reached")
    minutes = min(STAGE_MINUTES[stage], left)
    s["ai_calls"] += need
    s["ai_minutes"] = s.get("ai_minutes", 0) + minutes
    s["charged"], s["charged_minutes"] = need, minutes
    save(st, s)
    return {"calls": need, "minutes": minutes}


def settle(s, status, stage):
    used = status.get("calls") if isinstance(status, dict) else None
    if isinstance(used, int) and not isinstance(used, bool) and 0 <= used <= s.get("charged", 0) and s.get("charged"):
        s["ai_calls"] -= s["charged"] - used
        took_ = status.get("minutes")
        if isinstance(took_, int) and not isinstance(took_, bool) and 0 <= took_ <= s.get("charged_minutes", 0):
            s["ai_minutes"] -= s["charged_minutes"] - took_
    s["charged"] = s["charged_minutes"] = 0


def digest(b):
    return hashlib.sha256(b or b"").hexdigest()


def subject(st, s, mp4, yt):
    """What a verdict is about: both films, the script and the post's words, as they are now."""
    return {"film": S.sha256(mp4), "film_yt": S.sha256(yt), "script": digest(st.get(wk(s, "script.json"))), "copy": digest(st.get(wk(s, "copy.json")))}


def films(st, s, tmp):
    mp4, yt = Path(tmp) / f"{s['id']}.mp4", Path(tmp) / f"{s['id']}_yt1440.mp4"
    if not st.download(wk(s, "final.mp4"), mp4) or not st.download(wk(s, "final_yt.mp4"), yt):
        raise Stop("a finished film is missing")
    return mp4, yt


def give(st, s, stage, out, tmp):
    """Build and seal the bundle for a stage."""
    tmp = Path(tmp)
    k = kit(st, tmp / "kit")
    cfg = cfg_of(k)
    b = tmp / "bundle"
    b.mkdir()
    if stage == "write":
        wj(b / "budget.json", charge(st, s, stage))
        past = rj(k / "history.json")
        done = [x["title"] for x in items(st) if x.get("title")] + [x["topic"] for x in items(st) if x.get("topic")]
        wj(b / "ctx.json", {"id": s["id"], "past": past["own"] + done, "reference": past["reference"],
                            "lessons": (S.get_json(st, "lessons.json", None) or rj(k / "lessons.json"))[-15:]})
        wj(b / "config.json", cfg)
        put_tree(k / "prompts", b / "prompts", ["write.md", "factcheck.md"])
    elif stage == "voice":
        lines = S.get_json(st, wk(s, "lines.json"))["lines"]
        per = max(2, -(-len(lines) // 5))              # two lines a machine, five machines at most
        parts = [lines[i:i + per] for i in range(0, len(lines), per)]
        tries = s["attempts"].get(key(s, "voice"), 0)
        for i, p in enumerate(parts):
            wj(b / f"part{i}" / "job.json", {"lines": [{x: ln[x] for x in ("id", "who", "style", "text")} for ln in p],
                                             "takes": settings()["takes"], "seed": 700 + 1000 * tries, "minutes": 70})
            for w in {ln["who"] for ln in p}:
                (b / f"part{i}" / "cast").mkdir(exist_ok=True)
                shutil.copyfile(k / "cast" / f"ref_{w}.wav", b / f"part{i}" / "cast" / f"ref_{w}.wav")
        out_var(parts=json.dumps(list(range(len(parts)))))
    elif stage == "scene":
        wj(b / "budget.json", charge(st, s, stage))
        put_tree(k, b / "kit", ["lib", "examples", "brief.md", "bible.md"])
        put_tree(k / "prompts", b, ["scene.md"])
        (b / "kit.sum").write_text(lib_sums(b / "kit/lib"), encoding="utf-8", newline="\n")        # scene-check compares, and cmd_scene again
        film(st, s, b / "film")
        st.download(wk(s, "lines.json"), b / "given.json")      # what scene-check compares with; ours decides again later
        wip = st.get(wk(s, "wip.tar"))
        if wip:                                        # the last try stopped half way: carry on from its files
            box.unpack(wip, b / "film", allow=lambda n: n in WIP)
        notes = S.get_json(st, wk(s, "notes.json"), None)
        text = []
        if notes:
            text.append("# Fix these first (from the review of the last version)\n" + "\n".join("- " + x for x in notes))
        if s.get("scene_problem"):
            text.append("# Your last version was not accepted by the checks\n- " + s["scene_problem"])
        if wip:
            text.append("# Your earlier work\nThe files in film/ are your own unfinished work. Continue from them.")
        if text:
            (b / "notes.md").write_text("\n\n".join(text) + "\n", encoding="utf-8")
    elif stage == "render":
        ranges = missing(st, s)
        if not ranges:
            raise Problem("nothing is left to render")
        k_ = f"v{s['scene_v']}"
        s["renders"][k_] = s["renders"].get(k_, 0) + 1
        if s["renders"][k_] > RENDERS:
            raise Stop(f"the cap of {RENDERS} render runs is reached")
        save(st, s)
        put_tree(k / "lib", b / "kit" / "lib")
        film(st, s, b / "film")
        wj(b / "ranges.json", ranges)
        out_var(ranges=json.dumps(list(range(len(ranges)))))
    elif stage == "judge":
        if s.get("judge_open") == s["scene_v"]:         # an earlier round of these judges never ended: nobody knows what they saw
            s.pop("fallback", None)
        s["judge_open"] = s["scene_v"]
        wj(b / "budget.json", charge(st, s, stage))
        look = tmp / "look.tar"
        if not st.download(wk(s, "look.tar"), look):
            raise Problem("the review pictures are missing")
        box.unpack(look.read_bytes(), b / "look")
        script = S.get_json(st, wk(s, "script.json"))
        copy = S.get_json(st, wk(s, "copy.json"))
        tech = S.get_json(st, wk(s, "technical.json"))
        areas = [{"area": c["id"], "name": c.get("name", c["id"]), "anchors": c.get("anchors")}
                 for c in rj(k / "vault/skills/global/virality-team/rubric.json")["criteria"]]   # never the weights
        wj(b / "ctx.json", {"subject": subject(st, s, *films(st, s, tmp / "films")), "copy": copy, "areas": areas, "facts": script["facts"], "reveal": script["reveal"],
                            "shots": script["shots"], "transcript": tech["transcript"], "sound": tech["sound"],
                            "duration": tech["duration"], "pops": tech["pops"], "bare": {x: script[x] for x in ("title", "caption")}})
        put_tree(k / "prompts", b / "prompts", ["panel.md", "craft.md"])
    else:
        raise Problem("unknown stage")
    box.send(b, out, stage)


WIP = {"scene.py", "sound.py", "overlays.json", "lines.json"}


def film(st, s, dest):
    """The film folder: our own copies from the store."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for n in ("script.json", "lines.json", "timeline.json", "voice.wav", "scene.py", "sound.py", "overlays.json"):
        st.download(wk(s, n), dest / n)
    for key_ in st.list(wk(s, "voices/")):
        st.download(key_, dest / "voices" / Path(key_).name)


def key(s, stage):
    return stage if stage in ("write", "voice") else f"{stage}@{s['scene_v']}"


def frames_of(st, s):
    return {tuple(map(int, m.groups())): k for k in st.list(wk(s, f"frames/v{s['scene_v']}/"))
            for m in [re.search(r"/(\d+)-(\d+)\.tar$", k)] if m}


def missing(st, s):
    """Frame ranges still to render, split over the allowed machines."""
    end = s["end"]
    have = set()
    for a, b in frames_of(st, s):
        have.update(range(a, b + 1))
    left = [f for f in range(1, end + 1) if f not in have]
    n = settings()["render_jobs"]
    size = max(24, -(-len(left) // n))
    while True:         # gaps make extra pieces: bigger pieces until every frame has a machine
        out = []
        for f in left:
            if out and f == out[-1][1] + 1 and out[-1][1] - out[-1][0] + 1 < size:
                out[-1][1] = f
            else:
                out.append([f, f])
        if len(out) <= n or size >= end:
            return out[:n]
        size += 1


# ------------------------------------------------------------------ reserve
def cmd_reserve(a):
    cfg = settings()
    if not (cfg["enabled"] or dry() or os.environ.get("PP_FORCE") == "1"):
        out_var(stage="none")
        print("the studio is off (studio.json)")
        return 0
    st = S.open_store()
    all_ = items(st)
    t = now()
    open_ = [s for s in all_ if s["step"] in NEXT and (not s.get("wait_until") or dt.datetime.fromisoformat(s["wait_until"]) <= t)]
    waiting = [s for s in all_ if s["step"] in NEXT]
    # finish what is nearly done first
    open_.sort(key=lambda s: (-list(NEXT).index(s["step"]), s["num"]))
    s = open_[0] if open_ else None
    if s is None:
        if waiting:
            out_var(stage="none")
            print("work is open but waits for its pause to end")
            return 0
        if sum(1 for x in all_ if x["created"][:10] == t.date().isoformat()) >= int(cfg["new_per_day"]):
            out_var(stage="none")
            print("today's number of new Shorts is reached")
            return 0
        # the Claude plan is shared: Shorts begun in the last 24 hours may not have used more than this before another begins
        if sum(x.get("ai_minutes", 0) for x in all_ if t - dt.datetime.fromisoformat(x["created"]) < dt.timedelta(hours=24)) >= int(cfg["day_minutes"]):
            out_var(stage="none")
            print("the day's model time is used")
            return 0
        import book
        ahead = 0 if dry() else book.waiting(all_, t)
        if ahead >= int(cfg["waiting_max"]):
            held, told = [x["id"] for x in all_ if x["step"] == "held"], S.get_json(st, "held_told.json", {})
            alert = ""
            if held and told.get("day") != t.date().isoformat():        # once a day, for as long as it lasts
                S.put_json(st, "held_told.json", {"day": t.date().isoformat()})
                alert = f"No new Short is started: {ahead} already wait and {len(held)} of them are on hold ({', '.join(held)}). Finish or drop those by hand."
            out_var(stage="none", alert=alert)
            print(f"{ahead} booked Shorts already wait")
            return 0
        n = 1 + max([x["num"] for x in all_] + [S.get_json(st, "counter.json", {"last": 0})["last"]])
        S.put_json(st, "counter.json", {"last": n})
        s = {"num": n, "id": f"{'d' if dry() else 'c'}{n:04d}", "step": "reserved", "attempts": {}, "ai_calls": 0,
             "renders": {}, "scene_v": 1, "fix_rounds": 0, "created": t.isoformat(), "log": []}
        save(st, s)
    stage = NEXT[s["step"]]
    age = (t - dt.datetime.fromisoformat(s["created"])).total_seconds() / 3600
    alert = ""
    if age > STALL_HOURS and not s.get("stall_alerted"):
        s["stall_alerted"] = True
        save(st, s)
        alert = f"{s['id']} has been open for {age:.0f} h and is at {stage}"
    out_var(stage=stage, num=s["num"], alert=alert)
    if stage == "write":
        try:
            with tempfile.TemporaryDirectory() as tmp:
                give(st, s, "write", a.out, tmp)
        except Exception as e:                  # a wrong kit, for example: counted and told once, like any failure
            return stopped(st, s, "write", e)
    print(f"{s['id']}: {stage}")
    return 0


def stopped(st, s, stage, e):
    """Leave the reason in the private store for the fail job, and end this job as failed."""
    S.put_json(st, wk(s, "last_error.json"), {
        "stage": stage, "result": "blocked" if isinstance(e, Stop) else "paused" if isinstance(e, Later) else "failed",
        "reason": f"{type(e).__name__}: {e}"[:1500], "run": os.environ.get("GITHUB_RUN_ID", "")})
    print(f"::error::{stage} stopped ({type(e).__name__}); the reason is in the private store")
    return 1


class Later(Exception):
    """Not a failure: try again after a while."""


def trusted(stage):
    """Run a trusted job's work: any error is recorded privately and never printed."""
    def wrap(fn):
        def run(a):
            st = S.open_store()
            s = load(st, a.num)
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    return fn(a, st, s, Path(tmp)) or 0
            except Exception as e:
                return stopped(st, s, stage, e)
        return run
    return wrap


def took(a, stage, dest, part="", **limits):
    """Open what a job gave back; its status must say ok."""
    names = box.take_back(Path(a.box) / f"out-{stage}{part}", dest, stage + part, **limits)
    status = C.json_file(Path(dest) / "status.json", 1 << 16) if "status.json" in names else {}
    return names, status if isinstance(status, dict) else {}


def unfinished_nos(got):
    """What the judges of a round that never ended (a usage limit, a crash, an incomplete answer) had already found. Any of it
    ends the Short: later judges must not get to pass a film that somebody has said no to."""
    nos = []
    for who, name in (("the audience panel", "panel.json"), ("the craft reviewer", "craft.json")):
        if not (Path(got) / name).is_file():
            continue
        try:
            x = C.json_file(Path(got) / name)
            if name == "craft.json":
                agent.check(x, C.craft_schema())
            nos += [f"{who}: {w}" for w in C.any_no(x)]
        except (agent.Failed, C.Bad, AttributeError, TypeError, KeyError):
            nos.append(f"{who} gave an answer that cannot be read")
    return nos


# ------------------------------------------------------------------ write (AI, web search only)
def ai_job(stage):
    """Run an AI job's work and always leave a status for the trusted side."""
    def wrap(fn):
        def run(a):
            work = Path(a.work)
            res = Path(a.result) if a.result else work / "result"
            res.mkdir(parents=True, exist_ok=True)
            result, why, rc = "ok", "", 0
            try:
                agent.reset(**(rj(work / "budget.json") if (work / "budget.json").is_file() else {}))
                fn(a, work, res)
            except agent.Paused as e:
                result, why, rc = "paused", str(e), 75
            except (agent.Failed, C.Bad) as e:
                result, why, rc = "failed", str(e), 1
            except Exception as e:
                result, why, rc = "failed", f"{type(e).__name__}: {e}", 1
            wj(res / "status.json", {"stage": stage, "result": result, "reason": why[:1500], "calls": agent.CALLS["n"],
                                       "minutes": -int(-agent.CALLS["seconds"] // 60)})
            print(f"{stage}: {result}")
            return rc
        return run
    return wrap


def prompt(folder, name, **kw):
    t = (Path(folder) / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    for k, v in kw.items():
        t = t.replace("{" + k + "}", v)
    return t


import creative_guidance

STORY_CHOICE = """\n\nPer-video creative selection v1. Optional treatments [For a misconception, show a counterexample then explain why. For a mystery, plant a visible clue then revisit its meaning. For scale, establish a familiar landmark then match framing across the change. For atmosphere, follow a quiet action then hold for its effect. When motion helps a spoken reveal, land the camera reveal on the key word then hold for clarity. When an object carries the story, show it clearly on the decisive beat then check that hands and captions leave the detail visible. When the outcome raises a useful question, show the verified result first then explain only supported causes without delaying warnings.] Keep all format, safety and approval rules. Story check v2. Where useful, show who cares and why, invite a fair guess, then answer it with evidence, a choice or a consequence. Let the answer cause the next question or stop. In longer work give each chapter a result that advances or complicates the central question and room to absorb it. Check that available material earns the runtime. Keep warnings and direct fixes immediate. Respect locked work and the required output. Within the required format and channel rules, compare two ways to tell this
specific story before drafting. Choose for the audience's starting knowledge, purpose, available evidence,
runtime and payoff. Prefer comparable audience results when supplied. For example, compare a visible mistake
followed by its correction with a demonstration that explains a surprising result. Keep every claim grounded
in checked sources. Combine the strongest compatible opening, cause and effect, pacing, visual action, sound
and ending. Show the promise immediately, renew attention with meaningful new information and deliver the
payoff when earned. Reject invented stakes, copied staging and filler. Check the choice against this material
and fix weak beats. Keep the comparison internal and return only the required output."""

SCENE_CHOICE = """\n\nPer-video creative selection v1. Optional treatments [For a misconception, show a counterexample then explain why. For a mystery, plant a visible clue then revisit its meaning. For scale, establish a familiar landmark then match framing across the change. For atmosphere, follow a quiet action then hold for its effect. When motion helps a spoken reveal, land the camera reveal on the key word then hold for clarity. When an object carries the story, show it clearly on the decisive beat then check that hands and captions leave the detail visible. When the outcome raises a useful question, show the verified result first then explain only supported causes without delaying warnings.] Keep all format, safety and approval rules. Story check v2. Where useful, show who cares and why, invite a fair guess, then answer it with evidence, a choice or a consequence. Let the answer cause the next question or stop. In longer work give each chapter a result that advances or complicates the central question and room to absorb it. Check that available material earns the runtime. Keep warnings and direct fixes immediate. Respect locked work and the required output. Preserve the locked script, timing, look and required output. Compare two
original ways to stage the key change, such as a continuous action and an evidence cut. Use the clearest
option for this audience and the available assets. Show cause before reaction, let the eye find the clue, and
time movement and sound to the payoff. Apply relevant prior results if supplied. Keep the comparison internal."""


@ai_job("write")
def cmd_write(a, work, res):
    ctx, cfg = rj(work / "ctx.json"), rj(work / "config.json")
    schema = C.script_schema(cfg)
    base = (prompt(work, "write") + creative_guidance.refresh(STORY_CHOICE, offline=__name__ != "__main__") + "\n\n## Lessons from earlier films\n" + "\n".join("- " + x for x in ctx["lessons"]) +
            "\n\n## Titles and topics already used (never repeat one, or its mechanic)\n" +
            "\n".join("- " + x for x in ctx["past"]) +
            "\n\n## Another channel's titles (never come close to one)\n" + "\n".join("- " + x for x in ctx["reference"]) + WHO_DOES_IT)
    past = ctx["past"] + ctx["reference"]
    note, script, checks_ = "", None, 0
    web = ("WebSearch", "WebFetch")
    for _ in range(WRITE_ROUNDS):
        ask = base + (f"\n\n## Fix this draft\nProblems:\n{note}\n\nDraft:\n{json.dumps(script, ensure_ascii=False)}" if note else "")
        script, _who = agent.run("write", ask, schema, tools=web, search=True, turns=80, timeout=2700)
        errs = C.script_errors(script, cfg, past)
        if errs:
            note = "\n".join("- " + x for x in errs)
            continue
        if checks_ >= CHECK_ROUNDS:
            break
        checks_ += 1
        fact, _who = agent.run("factcheck", prompt(work, "factcheck") + "\n\nThe Short:\n" + json.dumps(script, ensure_ascii=False) +
                               "\n\nThe claims. Answer each one by its id, once, with its own page and quote:\n" +
                               "\n".join(f"{i}: {t}" for i, t in C.claims(script)), C.FACT_SCHEMA, tools=web, search=True, turns=80, timeout=2700)
        errs = C.fact_errors(script, fact, cfg)
        if not errs:
            wj(res / "script.json", script)
            wj(res / "facts.json", fact)
            return
        note = "\n".join("- " + x for x in errs)
    raise agent.Failed("no script passed the checks: " + note[:900])


# ------------------------------------------------------------------ plan: accept the script, hand out the voices
@trusted("plan")
def cmd_plan(a, st, s, tmp):
    if s["step"] == "reserved":
        names, status = took(a, "write", tmp / "got", allow=lambda n: n in ("status.json", "script.json", "facts.json"))
        settle(s, status, "write")
        save(st, s)
        if status.get("result") != "ok":
            raise Problem("the writer gave no script")
        k = kit(st, tmp / "k")
        cfg = cfg_of(k)
        script = C.json_file(tmp / "got" / "script.json")
        fact = C.json_file(tmp / "got" / "facts.json")
        agent.check(script, C.script_schema(cfg))
        agent.check(fact, C.FACT_SCHEMA)
        past = rj(k / "history.json")
        errs = C.script_errors(script, cfg, past["own"] + past["reference"] + [x["title"] for x in items(st) if x.get("title")])
        errs += C.fact_errors(script, fact, cfg)
        if errs:
            raise Problem("the script does not pass the trusted checks: " + "; ".join(errs))
        S.put_json(st, wk(s, "script.json"), script)
        S.put_json(st, wk(s, "facts.json"), fact)
        S.put_json(st, wk(s, "copy.json"), C.copy_of(script, cfg, s["id"]))
        S.put_json(st, wk(s, "lines.json"), C.lines_json(script, cfg))
        s.update(step="written", title=script["title"], topic=script["topic"])
        log(s, "script accepted")
        save(st, s)
    if s["step"] != "written":
        raise Problem(f"unexpected step {s['step']}")
    (tmp / "g").mkdir()
    give(st, s, "voice", a.out, tmp / "g")


# ------------------------------------------------------------------ pick: choose takes, lay the real timeline
def tool(args, cwd=None, env=None, timeout=1800):
    """A trusted program. Returns (exit code, output). The output is never printed."""
    r = subprocess.run([str(x) for x in args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd,
                       env=env, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def must(args, what, **kw):
    rc, out = tool(args, **kw)
    if rc:
        raise Problem(f"{what} failed (exit code {rc}): {out[-1200:]}")
    return out


_WHISPER = {}


def hear(paths):
    """What Whisper hears in these files, kept in _HEARD. In the cloud the package and its model run as the sandbox user in
    PP_EARS's walls, because this job holds the store's keys."""
    d = Path("/box/hear")
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    names = []
    for i, p in enumerate(paths):
        names.append(str(d / f"{i:03d}{Path(p).suffix}"))
        shutil.copyfile(p, names[-1])
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LANG", "PP_BOX_USER", "pythonLocation") if k in os.environ}
    env["PP_BOX_SECONDS"] = "2640"
    cage = lambda *x, **kw: subprocess.run(["bash", str(HERE / "sandbox.sh"), *map(str, x)], env=env, capture_output=True, **kw)
    if cage("lend", d).returncode:
        raise Problem("the listening folder could not be lent")
    try:
        rc = cage("run", d, "ears-listen", d / "out.json", *names, timeout=2700).returncode
    finally:
        back = cage("done", d).returncode
    if rc or back:
        raise Problem("Whisper did not finish")
    try:
        got = json.loads(no_link(d / "out.json", 1 << 20))
    except ValueError:
        raise Problem("Whisper's answer cannot be read") from None
    if not isinstance(got, list) or len(got) != len(names) or not all(isinstance(x, str) for x in got):
        raise Problem("Whisper's answer has the wrong shape")
    _HEARD.update(zip((str(Path(p).resolve()) for p in paths), got))
    shutil.rmtree(d, ignore_errors=True)


_HEARD = {}


def listen(path):
    if os.environ.get("PP_EARS"):
        k = str(Path(path).resolve())
        if k not in _HEARD:
            hear([path])
        return _HEARD[k]
    if "m" not in _WHISPER:                 # on the PC
        import whisper
        _WHISPER["m"] = whisper.load_model("small", device="cpu")
    return _WHISPER["m"].transcribe(str(path), language="en", fp16=False)["text"]


@trusted("pick")
def cmd_pick(a, st, s, tmp):
    import picker
    if s["step"] == "written":
        lines = S.get_json(st, wk(s, "lines.json"))
        takes = tmp / "takes"
        for d in sorted(Path(a.box).glob("out-voice-*")):
            m = re.fullmatch(r"out-voice(-\d+)", d.name)
            try:
                took(a, "voice", tmp / d.name, part=m[1], allow=lambda n: bool(re.fullmatch(r"l\d\d\.cand\d\.wav", n)) or n == "log/voice.txt",
                     max_files=100, max_bytes=300 << 20)
                said = tmp / d.name / "log/voice.txt"
                if said.is_file():                      # never in the public log; kept here for the owner
                    st.put(wk(s, f"logs/voice{m[1]}.txt"), said.read_bytes()[-200_000:])
                    said.unlink()
                put_tree(tmp / d.name, takes)
            except (box.BadBox, TypeError):
                print("one voice bundle could not be used")
        k = kit(st, tmp / "k")
        cfg = cfg_of(k)
        folder = tmp / "film"
        if os.environ.get("PP_EARS"):
            want = {x["id"] for x in lines["lines"]}
            hear([p for p in sorted(takes.glob("*.wav")) if p.name.split(".")[0] in want and p.stat().st_size < 20 << 20][:200])
        try:
            picks = picker.choose(takes, lines["lines"], {ln["who"]: k / "cast" / f"ref_{ln['who']}.wav" for ln in lines["lines"]},
                                  listen, cfg["reveal_start"], folder / "voices")
            lines["tempo"] = picker.tempo_for(sum(p["s"] for p in picks.values()), len(lines["lines"]))
        except picker.NoTake as e:
            raise Problem(str(e))
        wj(folder / "lines.json", lines)
        must([sys.executable, k / "lib/timeline.py", folder], "timeline")
        for p in sorted((folder / "voices").glob("l??.wav")):
            st.upload(p, wk(s, f"voices/{p.name}"))
        for n in ("lines.json", "timeline.json", "voice.wav"):
            st.upload(folder / n, wk(s, n))
        S.put_json(st, wk(s, "picks.json"), picks)
        s["step"] = "voiced"
        log(s, f"voices picked, tempo {lines['tempo']}")
        save(st, s)
    if s["step"] != "voiced":
        raise Problem(f"unexpected step {s['step']}")
    (tmp / "g").mkdir()
    give(st, s, "scene", a.out, tmp / "g")


# ------------------------------------------------------------------ scene (AI with files and a shell, in the sandbox)
@ai_job("scene")
def cmd_scene(a, work, res):
    box = ["bash", str(HERE / "sandbox.sh")]
    lib = lib_sums(work / "kit/lib")
    prefix = json.loads(os.environ.get("PP_SANDBOX_AI", "[]")) or [*box, "ai", str(work)]
    agent.build((work / "scene.md").read_text(encoding="utf-8") + WHO_IS_THERE + creative_guidance.refresh(SCENE_CHOICE, offline=__name__ != "__main__"), HERE, prefix=prefix, turns=600,
                timeout=int(os.environ.get("PP_SCENE_SECONDS", 4.5 * 3600)),
                sock=json.loads(os.environ.get("PP_SOCK", '"/box/proxy/sock"')), halt=() if os.environ.get("PP_SANDBOX_AI") else [*box, "stop"])
    if lib_sums(work / "kit/lib") != lib or (work / "kit.sum").read_text(encoding="utf-8") != lib:
        raise agent.Failed("kit/lib was changed. The machines that render get a fresh one: undo it and put helper code inside scene.py.")
    # the machine checks again, without the login: the builder's own word is not enough
    for what, cmd in (("scene-check", ["scene-check", "final"]), ("sound.py", ["py-kit", "film/sound.py"])):
        plain = json.loads(os.environ.get("PP_SANDBOX_RUN", "[]")) or [*box, "run", str(work)]
        clean = {k: v for k, v in os.environ.items() if k in agent.KEEP_ENV and k != "CLAUDE_CODE_OAUTH_TOKEN"}
        clean["PP_BOX_SECONDS"] = "2340"           # the sandbox stops itself; the timeout below is the second lock
        r = subprocess.run([*plain, *cmd], env=clean, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2400)
        if r.returncode:
            lines = [x for x in (r.stdout + r.stderr).splitlines() if re.search(r"FAIL|rror", x)]
            raise agent.Failed(f"{what} does not pass: " + " | ".join(lines or [(r.stdout + r.stderr)[-400:]])[:1200])


# ------------------------------------------------------------------ stage: accept the scene, hand out the frames
def no_link(p, limit):
    p = Path(p)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > limit:
        raise C.Bad(f"{p.name} is missing or too large")
    return p.read_bytes()


@trusted("stage")
def cmd_stage(a, st, s, tmp):
    if s["step"] == "voiced":
        got = tmp / "got"
        names, status = took(a, "scene", got, allow=lambda n: n in WIP | {"status.json"}, skip_unknown=True)
        settle(s, status, "scene")
        save(st, s)
        if status.get("result") != "ok":
            raise Problem("the scene builder did not finish")
        k = kit(st, tmp / "k")
        folder = tmp / "film"
        film(st, s, folder)
        try:
            scene, sound, new, cards = C.accept(got, S.get_json(st, wk(s, "lines.json")), S.get_json(st, wk(s, "script.json")))
            (folder / "scene.py").write_bytes(scene)
            (folder / "sound.py").write_bytes(sound)
            wj(folder / "overlays.json", cards)
            wj(folder / "lines.json", new)
            must([sys.executable, k / "lib/timeline.py", folder], "timeline")
            must([sys.executable, k / "lib/template_check.py", folder], "template check")
            laid = rj(folder / "timeline.json")
            total = laid["total"]
            C.accept_times(new, laid)
        except (C.Bad, Problem) as e:
            s["scene_problem"] = str(e)[:1200]
            keep_wip(st, s, got)
            save(st, s)
            raise Problem(str(e))
        for n in ("scene.py", "sound.py", "overlays.json", "lines.json", "timeline.json", "voice.wav"):
            st.upload(folder / n, wk(s, n))
        s.update(step="scened", end=int(round(total * FPS)) + 1, scene_problem=None)
        log(s, f"scene version {s['scene_v']} accepted, {s['end']} frames")
        save(st, s)
    if s["step"] != "scened":
        raise Problem(f"unexpected step {s['step']}")
    (tmp / "g").mkdir()
    give(st, s, "render", a.out, tmp / "g")


def keep_wip(st, s, folder):
    data = box.pack(folder, only=lambda n: n in WIP)
    if 0 < len(data) < 8 << 20:
        st.put(wk(s, "wip.tar"), data)


# ------------------------------------------------------------------ finish: join, master, measure, make the review pictures
FRAME = re.compile(r"frames/f_(\d{4})\.png")


def accept_frames(a, st, s, tmp):
    """Check each render machine's bundle and keep the good ranges in the store."""
    want = missing(st, s)
    good = 0
    for d in sorted(Path(a.box).glob("out-render-*")):
        m = re.fullmatch(r"out-render(-(\d+))", d.name)
        if not m or int(m[2]) >= len(want):
            continue
        lo, hi = want[int(m[2])]
        here = tmp / d.name
        try:
            names, _ = took(a, "render", here, part=m[1], max_files=hi - lo + 20, max_bytes=3 << 30,
                            allow=lambda n: bool(FRAME.fullmatch(n)) or n in ("film.json", "mix.wav", "log/build.txt"), skip_unknown=True)
            if "log/build.txt" in names:                # never in the public log; kept here for the owner
                st.put(wk(s, f"logs/v{s['scene_v']}-{lo}.txt"), (here / "log/build.txt").read_bytes()[-200_000:])
                names.remove("log/build.txt")
            got = sorted(int(FRAME.fullmatch(n)[1]) for n in names if FRAME.fullmatch(n))
            if not got or got != list(range(lo, got[-1] + 1)) or got[-1] > hi:
                raise C.Bad("frames are missing")
            if got[-1] < hi:            # out of time: what it finished is kept
                log(s, f"render part {m[2]} finished {len(got)} of {hi - lo + 1} frames")
            for n in names:
                if FRAME.fullmatch(n):
                    C.png(here / n)
            report = C.json_file(here / "film.json")
            C.spans(report, s["end"])
            C.wav(here / "mix.wav", rj_store(st, s, "timeline.json")["total"])
        except (box.BadBox, C.Bad, OSError) as e:
            log(s, f"render part {m[2]} not used: {e}")
            continue
        tar = tmp / "part.tar"
        tar.write_bytes(box.pack(here / "frames"))
        st.upload(tar, wk(s, f"frames/v{s['scene_v']}/{lo}-{got[-1]}.tar"))
        tar.unlink()
        if not st.get(wk(s, f"frames/v{s['scene_v']}/film.json")):
            S.put_json(st, wk(s, f"frames/v{s['scene_v']}/film.json"), report)
            st.upload(here / "mix.wav", wk(s, f"frames/v{s['scene_v']}/mix.wav"))
        shutil.rmtree(here)
        good += 1
    save(st, s)
    return good


def rj_store(st, s, name):
    v = S.get_json(st, wk(s, name))
    if v is None:
        raise Problem(f"{name} is missing from the store")
    return v


@trusted("finish")
def cmd_finish(a, st, s, tmp):
    if s["step"] == "scened":
        accept_frames(a, st, s, tmp)
        if missing(st, s):
            raise Problem("some frames are still missing")
        s["step"] = "framed"
        log(s, "all frames are in")
        save(st, s)
    if s["step"] == "framed":
        k = kit(st, tmp / "k")
        folder = tmp / "film"
        film(st, s, folder)
        for (lo, hi), key_ in sorted(frames_of(st, s).items()):
            t = tmp / "part.tar"
            st.download(key_, t)
            box.unpack(t.read_bytes(), folder / "frames", allow=lambda n: bool(re.fullmatch(r"f_\d{4}\.png", n)))
            t.unlink()
        v = f"frames/v{s['scene_v']}/"
        st.download(wk(s, v + "mix.wav"), folder / "mix.wav")
        script = rj_store(st, s, "script.json")
        tech, problems = master(folder, k, s["id"], script, rj_store(st, s, v + "film.json"), tmp / "look")
        S.put_json(st, wk(s, f"technical-v{s['scene_v']}.json"), {**tech, "problems": problems})
        if problems:
            S.put_json(st, wk(s, "technical.json"), tech)
            back_to_scene(st, s, ["The machine checks failed: " + p for p in problems])
            out_var(go="none")
            return 0
        st.upload(folder / f"{s['id']}.mp4", wk(s, "final.mp4"))
        st.upload(folder / f"{s['id']}_yt1440.mp4", wk(s, "final_yt.mp4"))
        st.put(wk(s, "look.tar"), box.pack(tmp / "look"))
        S.put_json(st, wk(s, "gates.json"), rj(folder / "gates.json"))
        S.put_json(st, wk(s, "technical.json"), tech)
        s["step"] = "finished"
        log(s, "finished film passed the machine checks")
        save(st, s)
        forget(st, s, "frames/")
    if s["step"] != "finished":
        raise Problem(f"unexpected step {s['step']}")
    (tmp / "g").mkdir()
    give(st, s, "judge", a.out, tmp / "g")
    out_var(go="judge")


def master(folder, k, name, script, film_report, look):
    """The kit's finishing tool, then every check. Returns (technical facts, problems)."""
    import picker
    folder, look = Path(folder), Path(look)
    tl = rj(folder / "timeline.json")
    env = {x: v for x, v in os.environ.items() if x.upper() in
           ("PATH", "HOME", "LANG", "TEMP", "TMP", "TMPDIR", "SYSTEMROOT", "SYSTEMDRIVE", "USERPROFILE", "PP_FONT", "COMSPEC", "PATHEXT")}
    tools, problems = Path(k) / "vault/tools", []
    must([sys.executable, Path(k) / "lib/finish.py", folder, name], "finishing", env=env, timeout=3600)
    mp4, yt = folder / f"{name}.mp4", folder / f"{name}_yt1440.mp4"
    if not mp4.is_file() or not yt.is_file():
        raise Problem("the finishing tool made no film")
    qc = rj(folder / "qc.json")
    problems += [f"measured check failed: {n}" for n, ok in qc["checks"].items() if ok is not True]
    if "youtube copy 1440x2560, same length" not in qc["checks"]:
        problems.append("the 1440 copy was not checked")
    rc, out = tool([sys.executable, "-I", tools / "virality_gates.py", mp4, "--json"], env=env)
    try:
        gates = json.loads(out[out.index("{"):out.rindex("}") + 1])
    except ValueError:
        raise Problem("the attention gates gave no report: " + out[-600:])
    wj(folder / "gates.json", gates)
    if rc or gates.get("errors"):
        problems += [f"attention gate: {x}" for x in gates.get("errors") or ["exit code " + str(rc)]]
    pops = one_frame_changes(k, mp4, folder, film_report["end"], env)
    for what, args in (("card gap check", [Path(k) / "lib/card_gap_check.py", folder]),
                       ("template check", [Path(k) / "lib/template_check.py", folder, "--gates", folder / "gates.json"]),
                       ("picture check", [tools / "visual_qc.py", mp4, "--size", "1080x1920", "--fps", "60", "--outdir", folder / "vqc"]),
                       ("sound check", [tools / "voice_qa.py", mp4, "--final"])):
        iso = [] if "lib" in Path(args[0]).parts else ["-I"]
        rc, out = tool([sys.executable, *iso, *args], env=env)
        if rc:
            keep = [x for x in out.splitlines() if re.search(r"FAIL|GAP|ERROR|error", x)]
            problems.append(f"{what}: " + ("; ".join(keep)[:600] or out[-300:]))
    heard = listen(mp4)
    said = " ".join(x["text"] for x in tl["lines"])
    from difflib import SequenceMatcher
    match = SequenceMatcher(None, picker.norm(heard), picker.norm(said), autojunk=False).ratio()
    if match < 0.85:
        problems.append(f"the words heard in the finished film match the script only {match:.2f}")
    sound = {"loudness_lufs": qc["integrated_lufs"], "true_peak_db": qc["true_peak_dbtp"], "first_sound_s": qc["first_sound_s"],
             "words_heard_match": round(match, 3), "voice_over_the_rest_db": margins(folder, tl)}
    if min(sound["voice_over_the_rest_db"].values()) < 4:
        problems.append("a line is buried under music or effects: " + json.dumps(sound["voice_over_the_rest_db"]))
    if not problems:
        sheets(mp4, tl, film_report, look, pops)
    return {"pops": [f for f, *_ in pops], "duration": qc["duration_s"], "sound": sound, "sha256": S.sha256(mp4), "sha256_yt": S.sha256(yt),
            "transcript": [{"at": x["s"], "to": x["e"], "who": x["who"], "words": x["text"]} for x in tl["lines"]]}, problems


def margins(folder, tl):
    """How far each line stands above everything else in the mix, in dB."""
    import numpy as np
    import soundfile as sf
    v, sr = sf.read(str(folder / "voice.wav"), dtype="float64")
    m, _ = sf.read(str(folder / "mix.wav"), dtype="float64")
    m = m if m.ndim == 1 else m.mean(1)
    n = min(len(v), len(m))
    v, m = v[:n], m[:n]
    rest = m - v * (float(v @ m) / (float(v @ v) + 1e-12))
    out = {}
    for x in tl["lines"]:
        a, b = int(x["s"] * sr), int(x["e"] * sr)
        gain = float(v @ m) / (float(v @ v) + 1e-12)
        out[x["id"]] = round(20 * float(np.log10((gain * np.sqrt((v[a:b] ** 2).mean()) + 1e-9) /
                                                 (np.sqrt((rest[a:b] ** 2).mean()) + 1e-9))), 1)
    return out


def one_frame_changes(k, mp4, folder, end, env):
    """[(frame, x, y)] where a patch of the film changes for one frame only. Splashes do that too, so this list never blocks:
    the reviewer must look at each frame of it. The strongest C.POPS are kept."""
    must([sys.executable, Path(k) / "lib/pop_check.py", mp4, "--json", folder / "pops.json"], "one-frame change list", env=env, timeout=1200)
    hits = sorted(rj(folder / "pops.json")["pops"], key=lambda h: -h["level"] * h["patches"])[:C.POPS]
    return sorted((h["frame"] + 1, h["x"], h["y"]) for h in hits if 1 < h["frame"] + 1 < end)      # it counts from 0, films from 1


def sheets(mp4, tl, film_report, look, pops=()):
    """Review pictures from the finished film: even steps, every frame of every fast movement, then each one-frame change
    between its two neighbours."""
    from PIL import Image, ImageDraw
    look.mkdir(parents=True)
    fps, end = tl["fps"], film_report["end"]
    fast = [f for a, b in C.spans(film_report, end) for f in range(a, b + 1)]
    for c in film_report.get("cuts", []):                       # and both sides of every cut
        if isinstance(c, int):
            fast += [f for f in range(c - 3, c + 4) if 1 <= f <= end]
    fast = sorted(set(fast))
    even = sorted({1, 6, end} | set(range(1, end + 1, max(1, fps // 2))))
    tw, th, cols, rows = (180, 320, 8, 5) if len(fast) <= 1200 else (135, 240, 10, 7)
    with tempfile.TemporaryDirectory() as t:
        must(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vf", "scale=270:480", "-q:v", "3", "-start_number", "1",
              Path(t) / "%05d.jpg"], "review pictures")
        index = {"whole": [], "fast": [], "pops": []}

        def lay(name, frames, w, h, c, r):
            for i in range(0, len(frames), c * r):
                part = [f for f in frames[i:i + c * r] if (Path(t) / f"{f:05d}.jpg").is_file()]
                sheet = Image.new("RGB", (c * w, r * h), "black")
                for j, f in enumerate(part):
                    im = Image.open(Path(t) / f"{f:05d}.jpg").resize((w, h))
                    d = ImageDraw.Draw(im)
                    d.rectangle([0, 0, 78, 13], fill="black")
                    d.text((2, 1), f"{f} {(f - 1) / fps:.2f}s", fill="yellow")
                    sheet.paste(im, ((j % c) * w, (j // c) * h))
                fn = f"{name}{i // (c * r):02d}.jpg"
                sheet.save(look / fn, quality=82)
                index[name].append({"file": fn, "frames": [part[0], part[-1]], "count": len(part)})
        lay("whole", even, 270, 480, 5, 2)
        lay("fast", fast, tw, th, cols, rows)
        for i in range(0, len(pops), 15):                       # 3 changes a row, each as before, itself, after
            part = pops[i:i + 15]
            sheet = Image.new("RGB", (3 * 556, 5 * 324), "white")
            for j, (f, x, y) in enumerate(part):
                for n in (-1, 0, 1):
                    im = Image.open(Path(t) / f"{f + n:05d}.jpg").resize((180, 320))
                    d = ImageDraw.Draw(im)
                    d.rectangle([0, 0, 130 if n == 0 else 40, 13], fill="black")
                    d.text((2, 1), f"{f} at {x:.2f}, {y:.2f}" if n == 0 else str(f + n), fill="yellow")
                    sheet.paste(im, ((j % 3) * 556 + (n + 1) * 182, (j // 3) * 324))
            fn = f"pops{i // 15:02d}.jpg"
            sheet.save(look / fn, quality=85)
            index["pops"].append({"file": fn, "frames": [part[0][0], part[-1][0]], "count": 3 * len(part)})
    wj(look / "index.json", index)


def back_to_scene(st, s, notes):
    """The one fix round. After it, the Short is skipped."""
    if s["fix_rounds"] >= FIX_ROUNDS:
        raise Stop("still not good enough after its fix round: " + "; ".join(notes)[:900])
    if not can_mend(s):
        raise Stop("it needs a fix round, but its cap of AI calls or minutes leaves no room to do it and judge it again: " + "; ".join(notes)[:800])
    s["fix_rounds"] += 1
    st.put(wk(s, "wip.tar"), box.pack(_scene_files(st, s)))
    S.put_json(st, wk(s, "notes.json"), notes)
    forget(st, s, "frames/")
    s.update(step="voiced", scene_v=s["scene_v"] + 1, scene_problem=None)
    log(s, "sent back for its fix round")
    save(st, s)


def _scene_files(st, s):
    d = Path(tempfile.mkdtemp())
    for n in WIP:
        st.download(wk(s, n), d / n)
    return d


# ------------------------------------------------------------------ judge (AI, no tools)
@ai_job("judge")
def cmd_judge(a, work, res):
    ctx, look = rj(work / "ctx.json"), work / "look"
    index = rj(look / "index.json")
    post = {"title": ctx["copy"]["title"], "caption": ctx["copy"]["caption"]}
    seen = json.dumps({"post": post, "seconds": ctx["duration"], "spoken": ctx["transcript"]}, ensure_ascii=False)
    whole = [look / x["file"] for x in index["whole"]]
    key_ = lambda part: "\n".join(f"- image {i + 1}: frames {x['frames'][0]} to {x['frames'][1]} ({x['count']} tiles)" for i, x in enumerate(part))
    areas = [x["area"] for x in ctx["areas"]]
    panel, _ = agent.run("panel", prompt(work, "panel", viewers=str(VIEWERS)) + "\n\nAreas and what 1, 3 and 5 mean:\n" +
                         json.dumps(ctx["areas"], ensure_ascii=False) + "\n\nPicture sheets, in order:\n" + key_(index["whole"]) +
                         "\n\nWhat a viewer hears and reads:\n" + seen, C.panel_schema(areas, VIEWERS), images=whole, turns=4, timeout=1800,
                         handover=agent.CALLS["max_calls"] >= STAGE_CALLS["judge"])      # near the cap a hand-over would leave none for the craft review
    wj(res / "panel.json", panel)
    issues = [{"id": f"T{i + 1}", "issue": x} for i, x in enumerate(panel["trust_issues"])]
    every = index["whole"] + index["fast"] + index["pops"]
    # this review decides whether a visible fault goes out, so it needs the real pictures: no hand-over to the backup worker
    craft, _ = agent.run("craft", prompt(work, "craft") + "\n\nSheets, in order (the first " + str(len(whole)) +
                         " are the whole film, then every frame of the fast movements and cuts, then the " + str(len(index["pops"])) +
                         " pops sheets: each listed frame between its two neighbours):\n" + key_(every) + "\n\nThe film:\n" + seen +
                         "\n\nDescription:\n" + ctx["copy"]["description"] + "\n\nChecked facts:\n" +
                         json.dumps({"facts": ctx["facts"], "reveal": ctx["reveal"], "planned_shots": ctx["shots"]}, ensure_ascii=False) +
                         "\n\nMeasured sound:\n" + json.dumps(ctx["sound"]) + "\n\nRaised issues to answer, each by its id:\n" +
                         json.dumps(issues, ensure_ascii=False) + "\n\nOne-frame changes to answer, each by its frame number:\n" +
                         json.dumps(ctx["pops"]) + "\n\n" + NEW_COPY + json.dumps(ctx["bare"], ensure_ascii=False), C.craft_schema(), images=[look / x["file"] for x in every], turns=4,
                         timeout=2700, handover=False)
    wj(res / "craft.json", craft)               # before the check below: a fault in it counts even if the review is not complete
    wrong = C.craft_answers(craft, [x["id"] for x in issues], ctx["pops"])
    if wrong:
        raise agent.Failed("the craft review is not complete: " + wrong)
    wj(res / "subject.json", ctx["subject"])


# ------------------------------------------------------------------ decide (no AI)
@trusted("decide")
def cmd_decide(a, st, s, tmp):
    k = kit(st, tmp / "k")
    rubric = rj(k / "vault/skills/global/virality-team/rubric.json")
    areas = [c["id"] for c in rubric["criteria"]]
    v = s["scene_v"]
    mp4, yt = films(st, s, tmp)
    about = subject(st, s, mp4, yt)
    if s["step"] == "finished":
        got = tmp / "got"
        names, status = took(a, "judge", got, allow=lambda n: n in ("status.json", "panel.json", "craft.json", "subject.json"))
        settle(s, status, "judge")
        save(st, s)
        if status.get("result") != "ok":
            raise Problem("the judges gave no verdict")
        panel = agent.check(C.json_file(got / "panel.json"), C.panel_schema(areas, VIEWERS))
        craft = agent.check(C.json_file(got / "craft.json"), C.craft_schema())
        wrong = C.craft_answers(craft, [f"T{i + 1}" for i in range(len(panel["trust_issues"]))], rj_store(st, s, "technical.json")["pops"])
        if wrong:
            raise Problem("the craft review is not complete: " + wrong)
        if "subject.json" not in names or C.json_file(got / "subject.json", 1 << 16) != about:
            raise Problem("the verdict is about another film, script or post")
        S.put_json(st, wk(s, f"panel-v{v}.json"), panel)
        S.put_json(st, wk(s, f"craft-v{v}.json"), craft)
        S.put_json(st, wk(s, f"subject-v{v}.json"), about)
        s["step"] = "judged"
        s.pop("judge_open", None)
        save(st, s)
    if s["step"] != "judged":
        raise Problem(f"unexpected step {s['step']}")
    if S.get_json(st, wk(s, f"subject-v{v}.json")) != about:
        s["step"] = "finished"                  # judge what is there now
        save(st, s)
        raise Problem("the film, the script or the post changed after its verdict")
    panel = agent.check(rj_store(st, s, f"panel-v{v}.json"), C.panel_schema(areas, VIEWERS))
    craft = agent.check({"new_copy": {"title": "", "caption": ""}, **rj_store(st, s, f"craft-v{v}.json")}, C.craft_schema())   # older verdicts have none
    if not s.get("lessons_v") == v:
        base = S.get_json(st, "lessons.json", None) or rj(k / "lessons.json")
        S.put_json(st, "lessons.json", (base + [f"{x} ({s['id']})" for x in panel["lessons"]])[-40:])
        s["lessons_v"] = v
        save(st, s)
    score = round(sum(craft["scores"][x] for x in C.CRAFT_AREAS) / len(C.CRAFT_AREAS), 2)
    block = [x for x in craft["must_fix"] if x["kind"] in C.BLOCKING]
    if C.beyond_the_picture(panel, craft) and s.pop("fallback", None):      # that holds for the earlier version of it too
        save(st, s)
    if any(x["where"] == "words" for x in block):               # the spoken words are fixed by now
        raise Stop("a blocking fault that a new scene cannot mend: " + "; ".join(x["problem"] for x in block)[:900])
    faults = C.verdict_faults(panel, craft)
    if any(x["where"] == "copy" for x in block):
        if s["fix_rounds"] >= FIX_ROUNDS:
            raise Stop("the title or caption is still wrong after the fix round: " + "; ".join(x["problem"] for x in block)[:900])
        if not can_mend(s, "judge"):
            raise Stop("the title or caption is wrong, but its cap of AI calls or minutes leaves no room to judge it again: " + "; ".join(x["problem"] for x in block)[:800])
        past = rj(k / "history.json")
        try:
            script = C.mend_copy(rj_store(st, s, "script.json"), craft["new_copy"], cfg_of(k),
                                 past["own"] + past["reference"] + [x["title"] for x in items(st) if x.get("title") and x["num"] != s["num"]])
            agent.check(script, C.script_schema(cfg_of(k)))
        except (C.Bad, agent.Failed) as e:
            raise Stop(f"{e}. The fault: " + "; ".join(x["problem"] for x in block)[:600])
        S.put_json(st, wk(s, "script.json"), script)
        S.put_json(st, wk(s, "copy.json"), C.copy_of(script, cfg_of(k), s["id"]))
        s["title"] = script["title"]
        s.pop("fallback", None)                 # no earlier film was judged with these words
        log(s, "the title or caption was wrong and is replaced")
        save(st, s)
        if score >= CRAFT_PASS and C.only_the_copy(panel, craft):
            s["fix_rounds"] += 1                # the film itself is right: new judges see it with the new words
            s["step"] = "finished"
            save(st, s)
            out_var(ready="no")
            return 0
        faults = [f"[{x['kind']}, {x['where']}, frames {x['frames']}] {x['problem']} Change: {x['change']}" for x in block if x["where"] != "copy"] + \
                 [x for x in faults if not x.startswith("[")] + ["The title and the caption were wrong too; they are already corrected."]
    low = [f"Craft score {score}, {CRAFT_PASS} needed. {n}: {craft['evidence'][n]}" for n in C.CRAFT_AREAS if craft["scores"][n] < CRAFT_PASS]
    if faults or (score < CRAFT_PASS and can_mend(s)):
        if not faults:                          # nothing is wrong with it: if the fix round comes to nothing, this one goes out
            keep_fallback(st, s, tmp)
        back_to_scene(st, s, faults + ([f"said by the panel: {x}" for x in panel["trust_issues"]] if faults else []) + low +
                      [f"[quality, {x['where']}, frames {x['frames']}] {x['problem']} Change: {x['change']}"
                       for x in craft["must_fix"] if x["kind"] == "quality"])
        out_var(ready="no")
        return 0
    tech = rj_store(st, s, "technical.json")
    row = virality(st, s, k, panel, tech, tmp, mp4, yt)
    s["approved"] = {"subject": about, "sha256": tech["sha256"], "sha256_yt": tech["sha256_yt"], "craft": score,
                     "honest": craft["scores"]["honest"], "virality": row.get("vscore"), "result": row["result"], "at": now().isoformat()}
    if score < CRAFT_PASS:                      # a low score alone never holds a film: the same standing words, and its lessons
        s["approved"]["craft_override"] = (k / "override_words.txt").read_text(encoding="utf-8").strip()
        old = S.get_json(st, "lessons.json", None) or rj(k / "lessons.json")
        S.put_json(st, "lessons.json", (old + [f"{x[:380]} ({s['id']})" for x in low[:3]])[-40:])
    s["step"] = "ready"
    log(s, f"approved, craft {score}, {row['result']}")
    save(st, s)
    out_var(ready="yes")


FALLBACK = ("final.mp4", "final_yt.mp4", "technical.json", "gates.json")


def keep_fallback(st, s, tmp):
    for n in FALLBACK:
        st.download(wk(s, n), Path(tmp) / "keep")
        st.upload(Path(tmp) / "keep", wk(s, "low/" + n))
    s["fallback"] = s["scene_v"]


def use_fallback(st, s):
    """The fix round of a film whose only fault was a low score came to nothing: go back to that film and its verdict."""
    with tempfile.TemporaryDirectory() as tmp:
        for n in FALLBACK:
            if not st.download(wk(s, "low/" + n), Path(tmp) / "keep"):
                return False
            st.upload(Path(tmp) / "keep", wk(s, n))
    s.update(step="judged", scene_v=s.pop("fallback"), scene_problem=None)
    log(s, "the fix round came to nothing; the first film had only a low score, so it is used")
    return True


def virality(st, s, k, panel, tech, tmp, mp4, yt):
    """Score with the kit's own tool on the private ledger copy. A low score never holds a Short: the owner's standing words are
    recorded as the override. Any other error does hold it."""
    cfg = cfg_of(k)
    ch, ver = cfg["virality_channel"], f"v{s['scene_v']}"
    if S.sha256(mp4) != tech["sha256"] or S.sha256(yt) != tech["sha256_yt"]:
        raise Stop("a finished file changed after its checks")
    ledger = tmp / "ledger.jsonl"
    if not st.download("ledger.jsonl", ledger):
        shutil.copyfile(k / "ledger.jsonl", ledger)
    gates = rj_store(st, s, "gates.json")
    gates["file"] = str(mp4.resolve())
    wj(tmp / "gates.json", gates)
    p = panel["prediction"]["p"]
    total = sum(p.values())
    if total <= 0:
        raise Problem("the prediction has no chances")
    wj(tmp / "card.json", {
        "channel": ch, "video": s["id"], "version": ver, "format": "short", "genre": cfg["genre"], "stage": "final",
        "scorer": f"cloud panel of {VIEWERS} simulated viewers, one agent without tools", "title": s["title"], "trust_gate": "pass",
        "prediction": {**panel["prediction"], "p": {x: v / total for x, v in p.items()}},
        "inputs": ["picture sheets", "transcript", "title and caption"], "scores": panel["scores"], "notes": panel["notes"]})
    env = {**{x: v for x, v in os.environ.items() if x.upper() in ("PATH", "HOME", "LANG", "TEMP", "TMP", "SYSTEMROOT", "USERPROFILE")},
           "VIRALITY_LEDGER": str(ledger)}
    run = lambda *x: tool([sys.executable, "-I", k / "vault/tools/virality_score.py", *x], env=env)
    mine = lambda: [r for r in (json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip())
                    if (r.get("channel"), r.get("video"), r.get("version")) == (ch, s["id"], ver)]
    if not mine():
        rc, out = run("score", tmp / "card.json", "--record", "--gates-json", tmp / "gates.json", "--also", yt)
        if len(mine()) != 1:
            raise Problem("the scoring tool recorded nothing: " + out[-600:])
    row = mine()[-1]
    if (row.get("gates") or {}).get("sha256") != tech["sha256"]:
        raise Problem("the score belongs to another file")
    if row["result"] == "FAIL":
        errs = row.get("errors")
        if not errs or not all(any(re.match(x, e) for x in SCORE_ERRORS) for e in errs):
            raise Problem("the score has errors that are not about the score: " + json.dumps(errs))
        rc, out = run("override", "--channel", ch, "--video", s["id"], "--version", ver, "--words",
                      (k / "override_words.txt").read_text(encoding="utf-8").strip(), "--lessons",
                      f"cloud lessons {now().date()}: " + "; ".join(panel["lessons"])[:600])
        row = mine()[-1]
        if rc or row["result"] != "OVERRIDE":
            raise Problem("the standing override was not recorded: " + out[-600:])
    for f in (mp4, yt):
        rc, out = run("check", "--channel", ch, "--video", s["id"], "--version", ver, "--file", f)
        if rc:
            raise Problem("the publishing check refused a file: " + out[-600:])
    st.upload(ledger, "ledger.jsonl")
    S.put_json(st, wk(s, "score.json"), row)
    return row


# ------------------------------------------------------------------ book
def cmd_book(a):
    import book
    st = S.open_store()
    s = load(st, a.num)
    try:
        if s["step"] != "ready":
            raise Problem(f"unexpected step {s['step']}")
        with tempfile.TemporaryDirectory() as tmp:
            k = kit(st, Path(tmp) / "k")
            book.run(st, s, cfg_of(k), Path(tmp), items(st), rehearse=a.rehearse)
        return 0
    except book.Wait as e:
        return stopped(st, s, "book", Later(str(e)))
    except Exception as e:
        return stopped(st, s, "book", e)


# ------------------------------------------------------------------ fail (no AI)
ORDER = ("reserve", "write", "plan", "voice", "pick", "scene", "stage", "render", "finish", "judge", "decide", "book", "book_dry")


def cmd_fail(a):
    """Count a failed try, keep unfinished scene work, skip after the cap, and tell the owner once."""
    st = S.open_store()
    s = load(st, a.num)
    needs = json.loads(os.environ.get("NEEDS", "{}"))
    res = {j: (needs.get(j) or {}).get("result") for j in ORDER}
    # some machines of a matrix may fail while the job after it still had enough to go on
    after = {"voice": "pick", "render": "finish"}
    broke = [j for j in ORDER if res[j] in ("failure", "cancelled") and res.get(after.get(j)) not in ("success", "failure")]
    if not broke:
        return 0
    job = broke[0]
    err = S.get_json(st, wk(s, "last_error.json"), None) or {}
    if err.get("run") != os.environ.get("GITHUB_RUN_ID", ""):
        err = {}
    result, why = err.get("result", "failed"), err.get("reason", "the job stopped (time limit or crash)")
    if job in STAGE_CALLS and not err:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                names, status = took(a, job, Path(tmp) / "got", skip_unknown=True,
                                     allow=lambda n: n == "status.json" or (job == "scene" and n in WIP))
                if status.get("result") in ("paused", "failed"):
                    result, why = status["result"], str(status.get("reason", ""))[:900]
                settle(s, status, job)
                if job == "scene":
                    keep_wip(st, s, Path(tmp) / "got")
            except (box.BadBox, C.Bad):
                pass
    if s["step"] not in NEXT:
        return 0
    stage = NEXT[s["step"]]
    if stage == "judge" and job in ("judge", "decide"):         # no verdict was taken in, whichever job broke
        with tempfile.TemporaryDirectory() as tmp:
            try:
                took(a, "judge", Path(tmp) / "got", skip_unknown=True, allow=lambda n: n in ("status.json", "panel.json", "craft.json"))
            except (box.BadBox, C.Bad):
                pass
            nos = unfinished_nos(Path(tmp) / "got")
        if nos:
            result, why = "blocked", "its judging never ended, but a judge had already found: " + "; ".join(nos)
    if job == "scene" and result == "failed":
        s["scene_problem"] = why[:1200]
    if result == "paused" and stage in STAGE_CALLS:
        n = s.setdefault("pauses", {}).get(stage, 0)
        if n >= PAUSES:
            result, why = "blocked", f"the usage limit was met {n + 1} times at this step; that is the cap. {why}"
        elif not affords(s, stage):             # waiting would not help: say so now
            result, why = "blocked", f"the usage limit was met and the cap of AI calls or minutes leaves no room for another try. {why}"
        else:
            s["pauses"][stage] = n + 1
    if result == "paused":
        hours = 1 if stage == "book" else PAUSE_HOURS
        s["wait_until"] = (now() + dt.timedelta(hours=hours)).isoformat()
        log(s, f"paused at {stage}: {why}")
        save(st, s)
        notice(f"{s['id']} waits at {stage} for {hours} h and goes on by itself. {why[:300]}")
        return 0
    k = key(s, stage)
    s["attempts"][k] = s["attempts"].get(k, 0) + 1
    log(s, f"failed at {stage} ({s['attempts'][k]} of {ATTEMPTS}): {why}")
    told, n = None, s["attempts"][k]
    if stage == "judge":        # its judges may have seen something that holds for the earlier film too: never go back to that one
        s.pop("fallback", None)
    rec = s.get("rec") or {}
    ahead = dt.datetime.fromisoformat(rec["at"].replace("Z", "+00:00")) - now() if rec.get("yt_vid") and rec.get("at") else dt.timedelta(0)
    if stage == "book" and result == "failed" and ahead > dt.timedelta(0) and n < BOOK_TRIES:
        # YouTube has the film and will publish it at its slot: keep trying, only for what is missing
        if n >= ATTEMPTS and ahead > dt.timedelta(hours=2):
            s["wait_until"] = (now() + dt.timedelta(hours=1)).isoformat()
        if n == ATTEMPTS:
            told = (f"{s['id']} ({s.get('title', 'untitled')}) is only partly booked. {started(s)} The rest is tried again every hour or so, "
                    f"{BOOK_TRIES} tries in all. Its slot is {rec['at']}. {why[:400]}")
    elif stage not in ("judge", "book") and s.get("fallback") and (result == "blocked" or n >= ATTEMPTS) and use_fallback(st, s):
        pass
    elif result == "blocked" or n >= ATTEMPTS:
        if stage == "book" or s["step"] == "ready":     # an approved or half-booked Short is never thrown away
            s["step"] = "held"
            told = (f"{s['id']} ({s.get('title', 'untitled')}) is approved but could not be booked, so it is on hold. {started(s)} "
                    + ("YouTube still publishes it at its slot; the other platforms need a hand. " if rec.get("yt_vid") else "") + why[:400])
        else:
            s["step"] = "skipped"
            told = f"{s['id']} ({s.get('title', 'untitled')}) was skipped at {stage}. {why[:500]}"
            lessons = S.get_json(st, "lessons.json", None)
            if lessons is not None and result == "blocked":
                S.put_json(st, "lessons.json", (lessons + [f"Blocked: {why[:300]} ({s['id']})"])[-40:])
            save(st, s)
            forget(st, s, "frames/")
    s["charged"] = s["charged_minutes"] = 0
    save(st, s)
    if told:
        notice(told)
    return 0


def started(s):
    r = s.get("rec") or {}
    up = [n for n, k in (("YouTube", "yt_vid"), ("Facebook", "fb_session"), ("release", "cloud")) if r.get(k)]
    return "Already up: " + ", ".join(up) + "." if up else "Nothing was uploaded."


def notice(text):
    """The private notice (Telegram). Never stops the work; never printed."""
    label = os.environ.get("NOTICE_LABEL", "Studio") + (" [no-post test]" if dry() else "")
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    text = f"{label}: {text} {os.environ.get('RUN_URL', '')}".strip()[:3500]
    if os.environ.get("PP_NOTICE_FILE"):
        with open(os.environ["PP_NOTICE_FILE"], "a", encoding="utf-8") as f:
            f.write(text + "\n")
        return
    if not tok or not chat:
        print("no notice is set up")
        return
    import urllib.parse
    import urllib.request
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=40).read()
    except Exception as e:
        print("the notice was not sent:", type(e).__name__)


def cmd_alert(a):
    notice(os.environ.get("ALERT", "")[:300])
    return 0


# ------------------------------------------------------------------ the sealed bundles, for AI and render jobs
def cmd_open(a):
    return box.main(["open", "--stage", a.stage, "--part=" + a.part, "--box", a.box, "--work", a.work, "--key", a.key, "--out", a.out])


def cmd_seal(a):
    return box.main(["seal", "--stage", a.stage, "--part=" + a.part, "--work", a.work, "--key", a.key, "--out", a.out, "--take", *a.take])


def cmd_range(a):
    r = rj(Path(a.work) / "ranges.json")[int(a.part.lstrip("-"))]
    out_var(first=int(r[0]), last=int(r[1]))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("reserve", "plan", "pick", "stage", "finish", "decide", "book", "fail", "alert"):
        q = sub.add_parser(name)
        q.add_argument("--num", default=cur() or "0")
        q.add_argument("--box", default="in")
        q.add_argument("--out", default="out")
        q.add_argument("--rehearse", action="store_true")
    for name in ("write", "scene", "judge", "open", "seal", "range"):
        q = sub.add_parser(name)
        q.add_argument("--work", required=True)
        q.add_argument("--stage", default="")
        q.add_argument("--part", default="")
        q.add_argument("--box", default="in")
        q.add_argument("--out", default="out")
        q.add_argument("--key", default="")
        q.add_argument("--result", default="")
        q.add_argument("--take", nargs="*", default=[])
    a = p.parse_args(argv)
    return globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    import pipe          # one copy of the module, so book.py and this file share the same exceptions
    sys.exit(pipe.main())
