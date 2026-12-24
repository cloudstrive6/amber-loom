"""Stands in for Claude Code. PP_FAKE names a folder with plan.json: a list of answers used in order, each
{"say": object} | {"quota": true} | {"error": text} | {"tools": [...]} | {"files": {...}, "say": {}} | {"hang": seconds}.
It records what it was given in calls.jsonl."""
import json
import os
import sys
import time
from pathlib import Path

box = Path(sys.argv[1])
args = sys.argv[2:]
asked = sys.stdin.readline()
n = len((box / "calls.jsonl").read_text(encoding="utf-8").splitlines()) if (box / "calls.jsonl").exists() else 0
tools = args[args.index("--tools") + 1]
with open(box / "calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"tools": tools, "env": sorted(os.environ), "images": asked.count('"type": "image"'),
                        "ask": json.loads(asked)["message"]["content"][0]["text"]}) + "\n")
plan = json.loads((box / "plan.json").read_text(encoding="utf-8"))
a = plan[n] if n < len(plan) else {"error": "the test expected no more calls"}
live = a.get("tools", [t for t in tools.split(",") if t] + ["StructuredOutput"])
out = lambda o: print(json.dumps(o), flush=True)
out({"type": "system", "subtype": "init", "tools": live, "mcp_servers": []})
if a.get("hang"):
    time.sleep(a["hang"])
for name, text in a.get("files", {}).items():
    Path(name).write_text(text, encoding="utf-8")
if a.get("quota"):
    out({"type": "result", "is_error": True, "result": "You've hit your weekly limit \u00b7 resets 3am"})
    sys.exit(1)
if a.get("error"):
    out({"type": "result", "is_error": True, "result": a["error"]})
    sys.exit(1)
out({"type": "result", "is_error": False, "result": "", "structured_output": a.get("say", {})})
