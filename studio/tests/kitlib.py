"""A made-up kit, script and answers for the tests. Nothing here is the real channel's."""
import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import box  # noqa: E402
import store as S  # noqa: E402

CFG = {"channel_match": "test harbour", "virality_channel": "test", "archive_channel": "test", "genre": "puzzle",
       "disclaimer": "NOT AN OFFICIAL PRODUCT.", "banned_phrases": ["fan-made"],
       "cast": {"Teller": "teller", "Ada": "ada", "Bo": "bo"}, "reveal_start": "In Blockland", "words": [58, 72],
       "lines": [8, 12], "primary_sites": ["rules.example"], "base_tags": ["blocks"], "category": "1",
       "slots": {"zone": "America/Chicago", "hours": [6, 10, 14], "lead_hours": 2}}
LINES = [("Bo", "Nothing ever beats a boat on open water!"), ("Teller", "Ada dragged hers onto the ice."),
         ("Bo", "Pure luck! Race me properly!"), ("Teller", "Same boat. Five times faster."),
         ("Ada", "Actually, that was only the slow ice."),
         ("Teller", "In Blockland, water drags on your boat. Ice barely does."),
         ("Teller", "Water, eight blocks a second. Ice, forty. Blue ice, seventy two."), ("Bo", "Too fast! Help!"),
         ("Teller", "Use blue ice next time. Plain ice melts."), ("Bo", "Nothing ever beats a boat on ice!")]
AREAS = ["hook", "payoff"]


def script(**kw):
    d = {"title": "Why Did Ada Drag Her Boat Over There?", "topic": "boats on ice", "myth": "boats are best on water",
         "bust": "ice wins easily", "science": "less drag on ice", "fix": "use blue ice",
         "lines": [{"who": w, "style": "warm and clear", "text": t} for w, t in LINES], "rehook_line": 5,
         "gag": "Bo flies off and his hat stays", "loop": "back to the first picture",
         "shots": [{"line": i, "picture": "Bo and Ada in two boats"} for i in range(1, 7)],
         "reveal": {"unit": "blocks a second", "winner": "BLUE", "sides": [{"label": "WATER", "count": 8}, {"label": "BLUE", "count": 72}]},
         "facts": [{"claim": "boats go faster on ice", "url": "https://rules.example/boat", "quote": "72 blocks a second"}],
         "description": "Bo says nothing beats a boat on open water. Then Ada passes him on ice.", "caption": "Have you built one yet, or not?",
         "safety": "", "hashtags": ["#blocks", "#facts", "#shorts"], "tags": ["blocks", "boats", "ice road"]}
    d.update(kw)
    return d


def fact(p=None, **kw):
    """A complete fact check of a script: every claim by its id."""
    import checks
    return {"verdict": "PASS", "report": "I opened the page for every claim and each one holds as written.", "fixes": [],
            "checked": [{"id": i, "url": "https://rules.example/boat", "quote": "Boats slide on ice", "working": t if checks.numbers(t) else "",
                         "holds": True} for i, t in checks.claims(p or script())], **kw}


FACT = fact()
YES = {"facts_true": True, "safe": True, "not_misleading": True, "not_copied": True}


def panel(**kw):
    d = {"prediction": {"band": "median", "p": {"under": .3, "median": .5, "over": .2, "breakout": 0}, "bet": "about the usual number"},
         "viewers": [{"who": "a casual player", "left_at": 20, "understood": "ice is fast", "feeling": "3, smile at 20 s",
                      "send_to": "nobody", "comment": "nothing", "dullest": "the middle", "confusing": "nothing"}] * 12,
         "scores": {a: 4 for a in AREAS}, "notes": {a: "seen at 2 seconds, a clear picture" for a in AREAS},
         "gates": dict(YES), "trust_issues": [], "lessons": ["Show the hat gag for longer next time."]}
    d.update(kw)
    return d


POPS = [12, 40]


def craft(score=4.3, must_fix=(), answers=(), pops=None, **scores):
    six = ("timing", "phone", "acting", "honest", "sound", "original")
    return {"gates": dict(YES), "scores": {**{a: score for a in six}, **scores}, "evidence": {a: "frames 1 to 40 read clearly" for a in six},
            "must_fix": list(must_fix), "answers": list(answers), "new_copy": {"title": "", "caption": ""},
            "pops": [{"frame": f, "fault": False, "what": "a splash of water"} for f in POPS] if pops is None else pops}


def fault(kind="broken", where="picture"):
    return {"kind": kind, "where": where, "frames": "100-140", "problem": "the arm whirls round and round", "change": "keep one set of angles"}


def tone(path, f0=150.0, seconds=1.8, sr=48000, level=0.4):
    t = np.arange(int(seconds * sr)) / sr
    x = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 9)) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, (x / np.abs(x).max() * level).astype("float32"), sr)


TIMELINE = '''import json, sys
from pathlib import Path
R = Path(sys.argv[1]); c = json.loads((R / "lines.json").read_text())
t, out = 0.12, []
for l in c["lines"]:
    out.append({**l, "s": round(t, 2), "e": round(t + 2.5, 2)}); t += 2.7
total = c.get("test_total", 27.4)
(R / "timeline.json").write_text(json.dumps({"fps": 60, "total": total, "lines": out, "events": {}, "mouth": {}}))
import numpy as np, soundfile as sf
sf.write(R / "voice.wav", (np.sin(np.arange(int(total * 48000)) / 40) * .2).astype("float32"), 48000)
'''
SCORER = '''import argparse, hashlib, json, os, sys
from pathlib import Path
L = Path(os.environ["VIRALITY_LEDGER"]); sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
rows = [json.loads(x) for x in L.read_text().splitlines() if x.strip()]
a = argparse.ArgumentParser(); a.add_argument("cmd"); a.add_argument("card", nargs="?")
for x in ("gates-json", "also", "channel", "video", "version", "file", "words", "lessons"): a.add_argument("--" + x)
a.add_argument("--record", action="store_true"); a = a.parse_args()
save = lambda: L.write_text("".join(json.dumps(r) + "\\n" for r in rows))
if a.cmd == "score":
    c, g = json.loads(Path(a.card).read_text()), json.loads(Path(a.gates_json).read_text())
    v = sum(c["scores"].values()) * 10.0
    e = [f"Virality Score {v} below pass 85"] if v < 85 else []
    if g["errors"]: e.append("gates report has errors")
    rows.append({**c, "vscore": v, "errors": e, "result": "FAIL" if e else "PASS",
                 "gates": {"sha256": g["sha256"], "also": [{"sha256": sha(a.also)}]}}); save(); sys.exit(bool(e))
r = [x for x in rows if (x["channel"], x["video"], x["version"]) == (a.channel, a.video, a.version)][-1]
if a.cmd == "override":
    assert a.words; r["result"] = "OVERRIDE"; save()
if a.cmd == "check":
    sys.exit(not (r["result"] in ("PASS", "OVERRIDE") and sha(a.file) in [r["gates"]["sha256"]] + [x["sha256"] for x in r["gates"]["also"]]))
'''


def make_kit(root, st):
    """Write the made-up kit, put it in the store, return its hash."""
    root = Path(root)

    def w(rel, x):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(x if isinstance(x, str) else json.dumps(x), encoding="utf-8")
    w("lib/timeline.py", TIMELINE)
    w("lib/template_check.py", "import sys; sys.exit(0)")
    w("lib/blocky.py", "# rigs")
    w("vault/tools/virality_score.py", SCORER)
    w("vault/skills/global/virality-team/rubric.json", {"criteria": [{"id": a, "name": a, "weight": 50, "anchors": {"1": "bad", "5": "good"}} for a in AREAS]})
    w("config.json", CFG)
    w("override_words.txt", "schedule it and learn")
    w("history.json", {"own": ["Why Did Bo Paint the Lighthouse"], "reference": ["Why Did Zed Eat a Cactus"]})
    w("lessons.json", ["keep it short"])
    w("ledger.jsonl", "")
    w("brief.md", "brief")
    w("bible.md", "bible")
    w("examples/a/scene.py", "# example")
    for p in ("write", "factcheck", "scene", "panel", "craft"):
        w(f"prompts/{p}.md", f"# {p} {{viewers}}")
    for who, f in (("teller", 150), ("ada", 220), ("bo", 110)):
        tone(root / "cast" / f"ref_{who}.wav", f)
    data = box.pack(root)
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    st.put(f"cloud/kit/{sha}.tar", data, raw=True)
    return sha


F0 = {"teller": 150, "ada": 220, "bo": 110}
OVERLAYS = {"cards": [{"id": "w", "t0": "reveal_start", "t1": "reveal_end", "x": 0.3, "y": 0.2, "size": 60, "parts": [["WATER 8", "#ffffff"]]},
                      {"id": "b", "t0": "reveal_start", "t1": "reveal_end", "x": 0.6, "y": 0.4, "size": 60, "parts": [["BLUE 72", "#ffffff"]]},
                      {"id": "hook0", "t0": 0.0, "t1": "reveal_start", "x": 0.5, "y": 0.2, "size": 70, "parts": [["WHY?", "#ffffff"]]},
                      {"id": "hook1", "t0": "reveal_end", "t1": "end", "x": 0.5, "y": 0.2, "size": 70, "parts": [["WHY?", "#ffffff"]]}]}


def scene_files(lines, **change):
    """What a good scene builder leaves behind."""
    n = json.loads(json.dumps(lines))
    n["events"].update({"reveal_start": ["l07", "s", 0.5], "reveal_end": ["l07", "e", 0], "gag": ["l08", "s", 0.1]})
    n["template"] = {"format": "myth", "rehook": "rehook", "gag": "gag", "frame0_face": "bo", "loop": True, "reveal": {
        "t0": "reveal_start", "t1": "reveal_end", "winner": "BLUE", "sides": [{"label": "WATER", "count": 8, "card": "w"}, {"label": "BLUE", "count": 72, "card": "b"}]}}
    f = {"scene.py": "# a scene\n" + "x = 1\n" * 60, "sound.py": "# a sound\n" + "y = 1\n" * 60,
         "overlays.json": json.dumps(OVERLAYS), "lines.json": json.dumps(n)}
    f.update(change)
    return f
